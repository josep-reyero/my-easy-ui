"""Static checks on the browser renderer in src/easyui/web.

No server and no browser: these read the files. They make sure that
- the page has no inline script or style, and declares a strict CSP;
- our own JavaScript never turns text into markup or code;
- nothing loads from another site;
- every file the page or a module refers to exists, and no module is orphaned;
- the vendored ECharts file matches the hash recorded in vendor/MANIFEST.json;
- the JavaScript formats give exactly the texts of the Python reference
  (easyui.formats), when Node.js is installed.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

from easyui import formats

WEB = Path(__file__).resolve().parents[1] / "src" / "easyui" / "web"
ASSETS = WEB / "assets"
VENDOR = ASSETS / "vendor"
OUR_JS = sorted(p for p in ASSETS.rglob("*.js") if VENDOR not in p.parents)
OUR_CSS = sorted(p for p in ASSETS.rglob("*.css") if VENDOR not in p.parents)
HTML_FILES = sorted(WEB.rglob("*.html"))


# ---- HTML -------------------------------------------------------------------


class _Collect(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.script_text: list[str] = []
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self._in_script = tag == "script"

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False

    def handle_data(self, data):
        if self._in_script and data.strip():
            self.script_text.append(data)


def _parse(path: Path) -> _Collect:
    p = _Collect()
    p.feed(path.read_text(encoding="utf-8"))
    return p


def test_files_exist():
    assert (WEB / "index.html").is_file()
    assert (ASSETS / "app.js").is_file()
    assert (ASSETS / "style.css").is_file()
    assert OUR_JS, "no JavaScript found"


@pytest.mark.parametrize("path", HTML_FILES, ids=lambda p: p.name)
def test_html_has_no_inline_script_or_style(path):
    page = _parse(path)
    assert not page.script_text, "inline script found"
    for tag, attrs in page.tags:
        assert tag != "style", "a <style> element is inline style"
        assert "style" not in attrs, f"<{tag} style=...> is inline style"
        for name in attrs:
            assert not name.startswith("on"), f"<{tag} {name}=...> is an inline event handler"
        if tag == "script":
            assert attrs.get("src"), "every script must load from a file"
        for name in ("href", "src"):
            value = attrs.get(name) or ""
            assert not value.lower().startswith(("javascript:", "data:", "http:", "//")), f"{tag} {name}={value}"


def test_index_declares_strict_csp():
    page = _parse(WEB / "index.html")
    csp = [a.get("content") or "" for t, a in page.tags if t == "meta" and (a.get("http-equiv") or "").lower() == "content-security-policy"]
    assert len(csp) == 1
    policy = csp[0]
    assert "script-src 'self'" in policy
    assert "style-src 'self'" in policy
    assert "default-src 'none'" in policy
    assert "connect-src 'self'" in policy
    assert "unsafe-inline" not in policy and "unsafe-eval" not in policy
    lang = [a.get("lang") for t, a in page.tags if t == "html"]
    assert lang == ["en"]


def test_server_csp_header_matches_the_page_policy():
    """The server's header is the main policy: it must be exactly the meta policy (plus frame-ancestors)."""
    from easyui import security

    page = _parse(WEB / "index.html")
    meta = next(a.get("content") for t, a in page.tags if t == "meta" and (a.get("http-equiv") or "").lower() == "content-security-policy")

    def directives(policy: str) -> dict[str, str]:
        out = {}
        for part in policy.split(";"):
            name, _, value = part.strip().partition(" ")
            if name:
                out[name] = value.strip()
        return out

    header = directives(security.CSP)
    assert header.pop("frame-ancestors") == "'none'"
    assert header == directives(meta)


# ---- our JavaScript -----------------------------------------------------------

FORBIDDEN = {
    "innerHTML": re.compile(r"\binnerHTML\b"),
    "outerHTML": re.compile(r"\bouterHTML\b"),
    "insertAdjacentHTML": re.compile(r"\binsertAdjacentHTML\b"),
    "document.write": re.compile(r"\bdocument\s*\.\s*write(ln)?\b"),
    "eval": re.compile(r"(?<![\w.])eval\s*\("),
    "new Function": re.compile(r"\bnew\s+Function\b"),
    "Function(": re.compile(r"(?<![\w.])Function\s*\("),
    "string timer": re.compile(r"\bset(Timeout|Interval)\s*\(\s*[\"'`]"),
    "createContextualFragment": re.compile(r"createContextualFragment"),
    "DOMParser": re.compile(r"\bDOMParser\b"),
    "srcdoc": re.compile(r"\bsrcdoc\b"),
    "style attribute": re.compile(r"setAttribute\(\s*[\"']style[\"']"),
    "cssText": re.compile(r"\bcssText\b"),
    "javascript: URL": re.compile(r"javascript:", re.I),
    "import from URL": re.compile(r"""\bimport\s*\(?\s*["'](https?:)?//"""),
    "localStorage": re.compile(r"\b(local|session)Storage\b"),
}


# pwa.js remembers one thing, that the "Add to Home Screen" hint was shown (test_pwa_storage_is_one_flag).
STORAGE_ALLOWED = {"pwa.js"}


@pytest.mark.parametrize("path", OUR_JS, ids=lambda p: p.name)
def test_js_uses_no_markup_or_code_from_text(path):
    text = path.read_text(encoding="utf-8")
    found = [name for name, rx in FORBIDDEN.items() if rx.search(text)]
    if path.name in STORAGE_ALLOWED:
        found.remove("localStorage")
    # A locked export keeps its link key in the script only: no storage of any kind, in any other file.
    assert not found, f"{path.name} uses {found}"


def test_pwa_storage_is_one_flag():
    """The only browser storage: the hint's "shown" flag, read and written in try/catch, never in a shared copy."""
    text = (ASSETS / "pwa.js").read_text(encoding="utf-8")
    assert "sessionStorage" not in text
    uses = re.findall(r"localStorage\.(\w+)\(([^)]*)\)", text)
    assert uses == [("getItem", "HINT_KEY"), ("setItem", 'HINT_KEY, "1"')]
    assert 'const HINT_KEY = "easyui-install-hint";' in text
    for fn in ("hintShown", "rememberHint"):
        body = re.search(rf"function {fn}\(\) \{{(.*?)\n\}}", text, re.S).group(1)
        assert body.strip().startswith("try {") and "catch" in body
    offer = re.search(r"export function maybeOfferInstall\(.*?\n\}", text, re.S).group(0)
    assert "if (exported || preview || !root || standalone() || !iosSafari() || hintShown()) return null;" in offer


# The SVG namespace, and http://localhost in text that tells people where passkeys work (never fetched).
ALLOWED_URLS = {"http://www.w3.org/2000/svg", "http://localhost"}


@pytest.mark.parametrize("path", OUR_JS + OUR_CSS + HTML_FILES + [ASSETS / "icon.svg"], ids=lambda p: p.name)
def test_no_requests_to_other_sites(path):
    text = path.read_text(encoding="utf-8")
    urls = set(re.findall(r"""https?://[^\s"'`)<>]+""", text))
    urls |= {m for m in re.findall(r"""["'`(](//[A-Za-z0-9.-]+\.[A-Za-z]{2,}[^\s"'`)]*)""", text)}
    assert urls <= ALLOWED_URLS, f"{path.name} refers to {sorted(urls - ALLOWED_URLS)}"


@pytest.mark.parametrize("path", OUR_CSS, ids=lambda p: p.name)
def test_css_loads_nothing_and_has_no_expressions(path):
    text = path.read_text(encoding="utf-8")
    assert "@import" not in text
    assert not re.search(r"url\(", text), "CSS must not load files"
    assert "expression(" not in text


def test_charts_give_echarts_only_data_and_our_functions():
    text = (ASSETS / "charts.js").read_text(encoding="utf-8")
    # Every formatter is one of our functions, never a template string.
    for m in re.finditer(r"formatter:\s*([^\n]*)", text):
        assert "=>" in m.group(1), f"formatter must be a function: {m.group(0)}"
    assert "rich:" not in text
    # ECharts' own tooltip box (which would render HTML) stays off.
    assert "showContent: false" in text
    assert re.search(r"tooltip:\s*\{", text)


def test_links_only_https():
    dom = (ASSETS / "dom.js").read_text(encoding="utf-8")
    assert 'url.protocol === "https:"' in dom
    # Only safeLink, routeLink and the skip link set an href.
    for path in OUR_JS:
        for line in path.read_text(encoding="utf-8").splitlines():
            if re.search(r"\.href\s*=", line):
                # sheet.href: the project's stylesheets, same-origin addresses built by look.js (ui/...).
                # link.href = SHELL_SIGN_IN and again.href = back: the iPhone app's two fixed addresses (signin.js,
                # test_app_links_are_fixed_and_checked).
                assert any(ok in line for ok in ("a.href = url", "a.href = hash", 'skip.href = "#main"',
                                                 "sheet.href = url", "sheet.href = want", "link.href = SHELL_SIGN_IN;",
                                                 "again.href = back;")), f"{path.name}: {line.strip()}"


# ---- references -----------------------------------------------------------------

IMPORT_RX = re.compile(r"""(?:^|\n)\s*import\s+(?:[^"';]+?\s+from\s+)?["']([^"']+)["']""")
URL_RX = re.compile(r"""new URL\(\s*["']([^"']+)["']\s*,\s*import\.meta\.url\s*\)""")


def _module_refs(path: Path) -> list[Path]:
    text = path.read_text(encoding="utf-8")
    refs = []
    for spec in IMPORT_RX.findall(text) + URL_RX.findall(text):
        assert spec.startswith("./") or not spec.startswith(("/", "http", "//")), f"{path.name}: {spec}"
        refs.append((path.parent / spec).resolve())
    return refs


def _server_made() -> set[str]:
    """The page's links the server makes itself (the home-screen app's manifest and icons), not files."""
    from easyui import webapp

    return {webapp.MANIFEST_PATH, *webapp.ICONS}


def test_every_referenced_asset_exists():
    page = _parse(WEB / "index.html")
    made = _server_made()
    refs = []
    for tag, attrs in page.tags:
        for name in ("href", "src"):
            value = attrs.get(name)
            if value and tag == "link" and value in made:
                continue
            if value and tag in ("link", "script", "img"):
                assert value.startswith("assets/"), f"{tag} {name}={value} must be a relative asset path"
                refs.append((WEB / value).resolve())
    for js in OUR_JS:
        refs.extend(_module_refs(js))
    missing = [str(r.relative_to(WEB)) for r in refs if not r.is_file()]
    assert not missing, f"missing files: {missing}"


def test_no_orphan_modules():
    seen: set[Path] = set()
    # static-api.js replaces api.js in a static export (easy-ui export), so it is a root too.
    todo = [(ASSETS / "app.js").resolve(), (ASSETS / "static-api.js").resolve()]
    while todo:
        p = todo.pop()
        if p in seen or p.suffix != ".js" or VENDOR in p.parents:
            continue
        seen.add(p)
        todo.extend(_module_refs(p))
    orphans = sorted(p.name for p in OUR_JS if p.resolve() not in seen)
    assert not orphans, f"modules nothing imports: {orphans}"


def test_css_tokens_have_light_and_dark_values():
    css = (ASSETS / "style.css").read_text(encoding="utf-8")
    root, _, rest = css.partition("@media (prefers-color-scheme: dark)")
    assert rest, "no dark scheme"
    dark = rest[: rest.index("\n}\n")]
    light_tokens = set(re.findall(r"(--base-[a-z0-9-]+):", root))
    dark_tokens = set(re.findall(r"(--base-[a-z0-9-]+):", dark))
    assert light_tokens and light_tokens == dark_tokens
    assert ":focus-visible" in css
    assert "prefers-reduced-motion" in css
    # theme.js reads these tokens by name.
    theme = (ASSETS / "theme.js").read_text(encoding="utf-8")
    for token in re.findall(r'cssToken\("(--[a-z0-9-]+)"', theme):
        assert token in light_tokens, token


# ---- vendor ---------------------------------------------------------------------


def test_vendor_files_match_manifest():
    manifest = json.loads((VENDOR / "MANIFEST.json").read_text(encoding="utf-8"))
    listed = manifest["files"]
    present = {p.name for p in VENDOR.iterdir() if p.is_file() and p.name != "MANIFEST.json"}
    assert present == set(listed), "every vendor file must be listed, and every listed file present"
    for name, info in listed.items():
        digest = hashlib.sha256((VENDOR / name).read_bytes()).hexdigest()
        assert digest == info["sha256"], f"{name} changed: {digest}"
        assert re.fullmatch(r"\d+\.\d+\.\d+", info["version"]), "versions are pinned exactly"
        assert info["source"].startswith("https://registry.npmjs.org/"), info["source"]
        assert info["version"] in info["source"]
    echarts = listed["echarts.min.js"]
    assert echarts["package"] == "echarts" and echarts["licence"] == "Apache-2.0"
    assert echarts["source_integrity"].startswith("sha512-")
    licence = (VENDOR / "echarts.LICENSE.txt").read_text(encoding="utf-8")
    assert "Apache License" in licence


def test_echarts_loaded_only_from_our_vendor_folder():
    charts = (ASSETS / "charts.js").read_text(encoding="utf-8")
    assert 'new URL("vendor/echarts.min.js", import.meta.url)' in charts
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert "echarts" not in html, "ECharts loads on demand, not on the sign-in page"


# ---- formats: JavaScript against the Python reference ----------------------------

NODE = shutil.which("node")

RUNNER = """
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
const cases = JSON.parse(readFileSync(process.argv[3], "utf8"));
const out = { names: mod.FORMAT_NAMES, null_text: mod.NULL_TEXT, months: mod.MONTHS, bad: [] };
for (const [fmt, value, want] of cases) {
  let got;
  try { got = mod.formatValue(fmt, value); } catch (e) { got = "ERROR " + e.message; }
  if (got !== want) out.bad.push({ fmt, value, want, got });
}
let unknown = false;
try { mod.formatValue("nope", 1); } catch { unknown = true; }
out.unknown_raises = unknown;
console.log(JSON.stringify(out));
"""


def _cases() -> list[list]:
    cases: list[list] = []
    for name, info in formats.FORMATS.items():
        for value, text in info["examples"]:
            cases.append([name, value, text])
    rng = random.Random(11)
    values: list = [
        0, -0.0, 0.5, -0.5, 1.5, 2.5, -2.5, 0.005, 0.015, 0.125, 1e-7, 999.5, 999.4999, 1e15,
        123456789.125, 2.675, 1.005, 0.0285, 0.0005, -0.0004, 59.5, 3599.5, 86399.9, 1e12, -1e12,
        "12.5", " 7 ", "-3", "00042", "abc", "", "2026-03-14", "2026-02-29", "2024-02-29",
        "0000-01-01", "2026-03-14 07:05", "2026-03-14T23:59:59Z", "x2026", 1700000000, 1700000000.9,
        -1, 253402300799,
    ]
    for _ in range(300):
        values.append(round(rng.uniform(-1e6, 1e6), rng.randint(0, 6)))
        values.append(rng.randint(-10**7, 10**7))
        values.append(rng.random())
    for name in (None, *formats.FORMAT_NAMES):
        for v in values:
            cases.append([name, v, formats.format_value(name, v)])
    # Python shows a float timestamp outside years 1..9999 as str(value), e.g.
    # "1000000000000.0"; JSON cannot tell the browser it was a float, so it
    # shows "1000000000000". Real dates never get there.
    for v in (1e15, 1e12, -1e12):
        for name in ("date", "datetime"):
            cases.remove([name, v, formats.format_value(name, v)])
    return cases


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed; the JavaScript formats are not run")
def test_js_formats_match_python_reference(tmp_path):
    runner = tmp_path / "run.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "cases.json"
    data.write_text(json.dumps(_cases()), encoding="utf-8")
    proc = subprocess.run(
        [NODE, str(runner), str(ASSETS / "format.js"), str(data)],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["names"] == list(formats.FORMAT_NAMES)
    assert out["null_text"] == formats.NULL_TEXT
    assert out["months"] == list(formats.MONTHS)
    assert out["unknown_raises"] is True
    assert not out["bad"], f"{len(out['bad'])} mismatches, first: {out['bad'][:5]}"


STEP_RUNNER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
const cases = [["distance", 65000], ["distance", 850], ["distance", 3400], ["duration", 5400], ["pace", 400],
               ["number", 65000], ["distance", 0], ["distance", 9e9]];
console.log(JSON.stringify(cases.map(([f, m]) => mod.axisStep(f, m))));
"""


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_js_axis_steps_are_round(tmp_path):
    runner = tmp_path / "steps.mjs"
    runner.write_text(STEP_RUNNER, encoding="utf-8")
    proc = subprocess.run([NODE, str(runner), str(ASSETS / "format.js")], capture_output=True, text=True, timeout=60, check=False)
    assert proc.returncode == 0, proc.stderr
    # 20 km lines up to 65 km; 250 m below a kilometre; whole km; 30 min; 2 min; numbers left to the chart.
    assert json.loads(proc.stdout) == [20000, 250, 1000, 1800, 120, None, None, None]


def test_a_rule_on_eui_value_sizes_the_figure():
    """The figure inherits size and font from .eui-value, so `.eui-value { font-size }` works."""
    import re as _re
    from pathlib import Path as _P

    css = (_P(__file__).resolve().parents[1] / "src" / "easyui" / "web" / "assets" / "style.css").read_text()
    fig = _re.search(r"\.stat-figure \.fig,\s*\.readout-value \.fig \{(.*?)\}", css, _re.S).group(1)
    assert "font-size: 1em" in fig and "font-family: inherit" in fig
    value = _re.search(r"\n\.stat-value \{(.*?)\}", css, _re.S).group(1)
    assert "var(--eui-size-figure)" in value and "var(--eui-font-numbers)" in value
    assert not _re.search(r"\.fig \{[^}]*var\(--eui-size-figure\)", css)


# ---- charts: the arithmetic behind them (gaps, axis ranges, date labels, row sharing) ------------------------

CHART_RUNNER = """
import { pathToFileURL } from "node:url";
const m = await import(pathToFileURL(process.argv[2]).href);
const rows = await import(pathToFileURL(process.argv[3]).href);
const days = (from, n, step = 1) => Array.from({ length: n }, (_, i) => new Date(Date.UTC(2026, 0, 1) + (from + i * step) * 864e5).toISOString().slice(0, 10));
const out = {};
// A missing day becomes an empty point; regular weeks too; anything irregular is left alone.
const gappy = ["2026-01-01", "2026-01-02", "2026-01-05", "2026-01-06"];
out.gap = m.fillDateGaps(gappy);
out.weeks = m.fillDateGaps(["2026-01-05", "2026-01-12", "2026-01-26", "2026-02-02"]);
out.none = [m.fillDateGaps(days(0, 10)), m.fillDateGaps(["a", "b", "c"]), m.fillDateGaps(["2026-01-03", "2026-01-02", "2026-01-01"]),
  m.fillDateGaps(["2026-01-01", "2026-01-02", "2026-01-03", "2026-12-31"])];
// Round ends with room above; bars and areas from zero.
out.ranges = [
  m.valueRange({ lo: 48, hi: 62, ticks: 4 }),
  m.valueRange({ lo: 2500, hi: 15800, ticks: 4, zero: true }),
  m.valueRange({ lo: 5.5, hi: 8.5, ticks: 3 }),
  m.valueRange({ lo: -3, hi: 7, ticks: 4, zero: true }),
  m.valueRange({ lo: 7, hi: 7, ticks: 4 }),
  m.valueRange({ lo: 0, hi: 64000, ticks: 4, zero: true, format: "distance" }),
  m.valueRange({ lo: 1, hi: 9, ticks: 4, step: 0.001 }),
  m.valueRange({ lo: null, hi: null }),
];
const ticks = (xs, w) => { const t = m.dateTicks(xs, w, 6.6); return t && { unit: t.unit, labels: [...t.labels] }; };
out.ticks = {
  narrowQuarter: ticks(days(0, 120), 300),
  wideQuarter: ticks(days(0, 120), 1400),
  week: ticks(days(0, 7), 600),
  year: ticks(days(0, 730), 900),
  notDates: m.dateTicks(["run", "ride"], 400),
};
out.cols = [[3, 1200, 304, 24], [3, 640, 304, 24], [6, 1200, 136, 16], [6, 600, 136, 16], [6, 288, 136, 16], [5, 700, 136, 16], [1, 100, 300, 10]]
  .map((a) => rows.columnsFor(...a));
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_chart_math(tmp_path):
    runner = tmp_path / "charts.mjs"
    runner.write_text(CHART_RUNNER, encoding="utf-8")
    proc = subprocess.run([NODE, str(runner), str(ASSETS / "chartmath.js"), str(ASSETS / "rows.js")],
                          capture_output=True, text=True, timeout=60, check=False)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["gap"] == {"xs": ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04", "2026-01-05", "2026-01-06"],
                          "rowOf": [0, 1, -1, -1, 2, 3]}
    assert out["weeks"]["rowOf"] == [0, 1, -1, 2, 3] and out["weeks"]["xs"][2] == "2026-01-19"
    assert out["none"] == [None, None, None, None]
    line, bars, short, negative, flat, km, tiny, empty = out["ranges"]
    assert line == {"min": 45, "max": 65, "interval": 5}  # room above and below, round ends
    assert bars["min"] == 0 and bars["max"] >= 15800 * 1.04 and bars["max"] % bars["interval"] == 0
    assert short["min"] <= 5.5 - 0.2 and short["max"] >= 8.5 + 0.2
    assert negative["min"] < -3 and negative["max"] > 7
    assert flat["min"] < 7 < flat["max"]
    assert km["interval"] in (20000, 25000) and km["min"] == 0  # whole kilometres for distances
    assert tiny["interval"] > 0.001  # a step far too small for the values is replaced
    assert empty is None
    t = out["ticks"]
    assert t["narrowQuarter"]["unit"] in ("month", "quarter") and [x[1] for x in t["narrowQuarter"]["labels"]][:1] == ["Jan"]
    assert t["wideQuarter"]["unit"] in ("week", "2 weeks")
    assert all(text[0].isdigit() for _, text in t["wideQuarter"]["labels"])
    assert t["week"]["unit"] == "day" and len(t["week"]["labels"]) == 7
    years = [text for _, text in t["year"]["labels"]]
    assert "Jan 2026" in years[0] and any("2027" in y for y in years)
    assert t["notDates"] is None
    # Never more than fit, balanced lines: 3 charts in 640 px go 2 + 1, 6 numbers go 6, 3 + 3 or 2 + 2 + 2.
    assert out["cols"] == [3, 2, 6, 3, 2, 3, 1]


def test_charts_are_svg_and_follow_their_box():
    charts = (ASSETS / "charts.js").read_text(encoding="utf-8")
    timeline = (ASSETS / "timeline.js").read_text(encoding="utf-8")
    assert 'export const RENDERER = "svg";' in charts
    assert '"canvas"' not in charts and '"canvas"' not in timeline
    assert "renderer: RENDERER" in charts and "renderer: RENDERER" in timeline
    # Every size change redraws (labels are laid out for the new width).
    assert "new ResizeObserver(() => this.resized())" in charts
    # No style attribute is ever written: values go in through the style object.
    for path in OUR_JS:
        assert 'setAttribute("style"' not in path.read_text(encoding="utf-8"), path.name


def test_layout_uses_the_whole_width_and_container_queries():
    css = (ASSETS / "style.css").read_text(encoding="utf-8")
    shell = re.search(r"\.top-inner,\n\.main \{(.*?)\}", css, re.S).group(1)
    assert "max-width" not in shell and "var(--edge-left)" in shell
    assert re.search(r"\n\.c \{\s*container-type: inline-size;", css)
    assert "@container (max-width: 560px)" in css  # tables become cards by their own width
    assert "@media (max-width: 560px) {\n  .t-cards" not in css
    assert "safe-area-inset-left" in css and "cqi" in css
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert "viewport-fit=cover" in html


# ---- the home-screen web app (phones: manifest links, offline shell, wording, "Signed in on") ------------------


def _head(path: Path = WEB / "index.html") -> list[tuple[str, dict[str, str | None]]]:
    return _parse(path).tags


def test_csp_lets_the_page_register_its_own_worker_only():
    from easyui import security

    page = _parse(WEB / "index.html")
    meta = next(a.get("content") for t, a in page.tags if t == "meta" and (a.get("http-equiv") or "").lower() == "content-security-policy")
    for policy in (meta, security.CSP):
        assert "worker-src 'self'" in policy
        assert "script-src 'self'" in policy and "manifest-src 'self'" in policy
    # The two policies stay one (test_server_csp_header_matches_the_page_policy checks every directive).
    assert security.CSP == meta + "; frame-ancestors 'none'"


def test_index_links_the_manifest_and_touch_icon():
    from easyui import webapp

    tags = _head()
    links = {a.get("rel"): a.get("href") for t, a in tags if t == "link"}
    assert links["manifest"] == webapp.MANIFEST_PATH == "manifest.webmanifest"
    assert links["apple-touch-icon"] == "app-icon-180.png"
    assert webapp.ICONS["app-icon-180.png"] == (180, False)
    metas = [(a.get("name"), a.get("content"), a.get("media")) for t, a in tags if t == "meta" and a.get("name")]
    assert ("theme-color", "#f3f5f7", "(prefers-color-scheme: light)") in metas
    assert ("theme-color", "#161a20", "(prefers-color-scheme: dark)") in metas
    assert [m for m in metas if m[0] == "theme-color"] == [m for m in metas if m[0] == "theme-color" and m[2]]
    assert ("apple-mobile-web-app-capable", "yes", None) in metas
    assert ("mobile-web-app-capable", "yes", None) in metas
    assert ("apple-mobile-web-app-status-bar-style", "default", None) in metas
    # index.html is the same file for every project: no title of its own for the home screen.
    assert not [m for m in metas if m[0] == "apple-mobile-web-app-title"]


def test_theme_colours_follow_the_base_tokens():
    css = (ASSETS / "style.css").read_text(encoding="utf-8")
    root, _, rest = css.partition("@media (prefers-color-scheme: dark)")
    light = re.search(r"--base-paper:\s*(#[0-9a-f]{6})", root).group(1)
    dark = re.search(r"--base-paper:\s*(#[0-9a-f]{6})", rest).group(1)
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert f'content="{light}" media="(prefers-color-scheme: light)"' in html
    assert f'content="{dark}" media="(prefers-color-scheme: dark)"' in html


def test_export_pages_have_no_manifest_or_touch_icon(tmp_path):
    from easyui import export

    pages = [
        export._html("Demo", "{}", locked=False),
        export._single_html("Demo", "{}", "", WEB),
    ]
    for text in pages:
        assert 'rel="manifest"' not in text and "apple-touch-icon" not in text and "worker-src" not in text
        assert "webmanifest" not in text and "app-icon" not in text


def test_export_bundle_carries_the_shell_code_but_never_registers_it():
    """The shared copy's one script holds pwa.js (app.js imports it); it registers nothing there."""
    from easyui import export

    js = export.bundle_js(WEB)
    assert '__m["pwa.js"]' in js
    app = (ASSETS / "app.js").read_text(encoding="utf-8")
    assert "registerShell({ exported: state.exported, preview: state.preview });" in app
    pwa = (ASSETS / "pwa.js").read_text(encoding="utf-8")
    assert "if (exported || preview) return false;" in pwa
    assert 'if (location.protocol !== "https:") return false;' in pwa


def test_standalone_header_clears_the_status_bar():
    css = (ASSETS / "style.css").read_text(encoding="utf-8")
    assert re.search(r"@media \(display-mode: standalone\) \{\s*\.top \{\s*padding-top: env\(safe-area-inset-top, 0px\);", css)


def test_app_registers_the_shell_after_the_session_and_retries_when_back():
    app = (ASSETS / "app.js").read_text(encoding="utf-8")
    boot = re.search(r"async function boot\(\) \{(.*?)\n\}", app, re.S).group(1)
    assert boot.index("session = await api.session();") < boot.index("registerShell(")
    assert 'if (err && err.code === "offline") state.stopWaiting = whenBack(again);' in app
    fatal = re.search(r"function fatal\(err, retry\) \{(.*?)\n\}", app, re.S).group(1)
    assert "tryAgain(err, retry)" in fatal and "on: { click: again }" in fatal
    leave = re.search(r"function leaveView\(\) \{(.*?)\n\}", app, re.S).group(1)
    assert "state.stopWaiting()" in leave
    assert "maybeOfferInstall(root, { before: main, exported: state.exported, preview: state.preview });" in app


def test_api_asks_the_server_to_remove_a_session():
    api = (ASSETS / "api.js").read_text(encoding="utf-8")
    assert 'sessionRemove: (id, confirm) => call("POST", "sessions/remove", confirm ? { id, confirm } : { id }),' in api
    settings = (ASSETS / "settings.js").read_text(encoding="utf-8")
    assert "const out = await api.sessionRemove(s.id, await this.confirmation());" in settings
    assert 'h("h2", { class: "settings-h", text: "Signed in on" })' in settings
    # The current session has no Remove (Sign out does that); others need two steps.
    assert "if (!s.current && this.confirming === key)" in settings and "} else if (!s.current) {" in settings


def _signed_in_and_out(built_app):
    from starlette.testclient import TestClient

    from conftest import site_settings
    from easyui import auth, server

    cfg = built_app.config()
    pw = "correct horse battery staple"
    auth.set_password(cfg.state.auth, pw)
    base = "http://localhost"

    def client():
        asgi = server.create_app(cfg, server.ServerSettings(**site_settings(base, {})))
        return TestClient(asgi, base_url=base)

    out, signed = client(), client()
    r = signed.post("/api/login", json={"password": pw}, headers={"origin": base})
    assert r.status_code == 200, r.text
    assert signed.get("/api/session").json()["signed_in"] is True
    assert out.get("/api/session").json()["signed_in"] is False
    return out, signed


def test_page_code_is_the_same_whoever_asks(built_app, monkeypatch):
    """The offline shell caches index.html and web/assets/: nothing private may ever be in them."""
    from argon2 import PasswordHasher
    from argon2.low_level import Type

    from easyui import auth

    monkeypatch.setattr(auth, "_hasher", PasswordHasher(time_cost=1, memory_cost=8, parallelism=1, hash_len=16,
                                                        salt_len=16, type=Type.ID))
    out, signed = _signed_in_and_out(built_app)
    paths = ["/", "/index.html"] + [f"/assets/{p.relative_to(ASSETS).as_posix()}" for p in sorted(ASSETS.rglob("*"))
                                     if p.is_file() and not p.name.startswith(".")]
    seen = 0
    for path in paths:
        a, b = out.get(path), signed.get(path)
        assert a.status_code == b.status_code, path
        if a.status_code != 200:
            continue
        assert a.content == b.content, f"{path} differs with a session"
        assert "set-cookie" not in a.headers and "set-cookie" not in b.headers, path
        disk = WEB / "index.html" if path in ("/", "/index.html") else ASSETS / path[len("/assets/"):]
        assert a.content == disk.read_bytes(), f"{path} is not the file as it is"
        seen += 1
    assert seen >= len(OUR_JS) + 2


# ---- the same, run in Node.js with a tiny fake browser ------------------------------------------------------

FAKE_BROWSER = r"""
class Node {}
class El extends Node {
  constructor(tag) { super(); this.tag = tag; this.children = []; this.attrs = {}; this.listeners = {}; this.parentNode = null;
    this.className = ""; this.textContent = ""; this.dataset = {}; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  append(...xs) { for (const x of xs) { x.parentNode = this; this.children.push(x); } }
  replaceChildren(...xs) { this.children = []; this.append(...xs); }
  insertBefore(x, ref) { x.parentNode = this; const i = ref ? this.children.indexOf(ref) : -1;
    if (i < 0) this.children.push(x); else this.children.splice(i, 0, x); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((c) => c !== this); this.parentNode = null; }
  click() { for (const fn of this.listeners.click || []) fn({}); }
  text() { return this.textContent + this.children.map((c) => (c.text ? c.text() : c.data || "")).join(""); }
  find(cls) { if (this.className.split(" ").includes(cls)) return this;
    for (const c of this.children) { const f = c.find && c.find(cls); if (f) return f; } return null; }
}
const winListeners = {};
const docListeners = {};
const metas = [new El("meta"), new El("meta")];
metas.forEach((m, i) => m.setAttribute("content", i ? "#161a20" : "#f3f5f7"));
const store = new Map();
globalThis.__fake = { winListeners, docListeners, metas, store, registered: [], storageThrows: false, media: {} };
globalThis.Node = Node;
globalThis.document = {
  baseURI: "https://dash.example.test/",
  visibilityState: "visible",
  createElement: (t) => new El(t),
  createElementNS: (_ns, t) => new El(t),
  createTextNode: (s) => ({ data: s, parentNode: null }),
  addEventListener: (t, fn) => (docListeners[t] ||= []).push(fn),
  removeEventListener: (t, fn) => { docListeners[t] = (docListeners[t] || []).filter((f) => f !== fn); },
  querySelectorAll: (sel) => (sel === 'meta[name="theme-color"]' ? metas : []),
  querySelector: (sel) => (sel === 'meta[name="theme-color"]' ? metas[0] : null),
  documentElement: { dataset: {}, style: { setProperty() {}, removeProperty() {} } },
};
globalThis.location = { protocol: "https:", pathname: "/" };
globalThis.window = globalThis;
window.addEventListener = (t, fn) => (winListeners[t] ||= []).push(fn);
window.removeEventListener = (t, fn) => { winListeners[t] = (winListeners[t] || []).filter((f) => f !== fn); };
window.matchMedia = (q) => ({ matches: Boolean(__fake.media[q]), addEventListener() {} });
Object.defineProperty(globalThis, "localStorage", { configurable: true, get() {
  if (__fake.storageThrows) throw new Error("blocked");
  return { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)) };
} });
const nav = { onLine: true, userAgent: "", maxTouchPoints: 0,
  serviceWorker: { register: async (url, opts) => { __fake.registered.push([url, opts]); return {}; } } };
Object.defineProperty(globalThis, "navigator", { configurable: true, value: nav });
globalThis.fire = (where, type) => { for (const fn of [...(where[type] || [])]) fn({}); };
"""

PWA_RUNNER = FAKE_BROWSER + r"""
import { pathToFileURL } from "node:url";
const pwa = await import(pathToFileURL(process.argv[2]).href);
const out = {};
const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1";
const IPAD = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15";
const CHROME_IOS = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/130.0 Mobile/15E148 Safari/604.1";
const DESKTOP = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36";

// registerShell: only the live server over https, with service workers, not the app sign-in page.
out.allowed = [
  pwa.shellAllowed({}),
  pwa.shellAllowed({ exported: { made: "x" } }),
  pwa.shellAllowed({ preview: true }),
];
location.protocol = "http:"; out.allowed.push(pwa.shellAllowed({})); location.protocol = "https:";
location.pathname = "/app-sign-in"; out.allowed.push(pwa.shellAllowed({})); location.pathname = "/";
const sw = navigator.serviceWorker; delete navigator.serviceWorker; out.allowed.push(pwa.shellAllowed({})); navigator.serviceWorker = sw;
out.registered = [pwa.registerShell({}), pwa.registerShell({ preview: true })];
document.baseURI = "https://dash.example.test/fitness/";
pwa.registerShell({});
document.baseURI = "https://dash.example.test/";
await new Promise((r) => setTimeout(r, 0));
out.calls = __fake.registered;

// iosSafari / standalone
const ua = (s) => { navigator.userAgent = s; };
navigator.maxTouchPoints = 5;
out.safari = [IPHONE, IPAD, CHROME_IOS, DESKTOP].map((s) => { ua(s); return pwa.iosSafari(); });
navigator.maxTouchPoints = 0; ua(IPAD); out.safari.push(pwa.iosSafari());

// maybeOfferInstall: once, on iOS Safari, not standalone, not in a copy or preview.
ua(IPHONE);
const root = document.createElement("div"); const main = document.createElement("main"); root.append(main);
out.offer = [];
out.offer.push(Boolean(pwa.maybeOfferInstall(root, { before: main, preview: true })));
out.offer.push(Boolean(pwa.maybeOfferInstall(root, { before: main, exported: { made: "x" } })));
navigator.standalone = true; out.offer.push(Boolean(pwa.maybeOfferInstall(root, { before: main }))); delete navigator.standalone;
__fake.media["(display-mode: standalone)"] = true; out.offer.push(Boolean(pwa.maybeOfferInstall(root, { before: main })));
__fake.media["(display-mode: standalone)"] = false;
ua(DESKTOP); out.offer.push(Boolean(pwa.maybeOfferInstall(root, { before: main }))); ua(IPHONE);
const hint = pwa.maybeOfferInstall(root, { before: main });
out.hintFirst = root.children[0] === hint && root.children[1] === main;
out.hintText = hint.text();
out.stored = [...__fake.store.entries()];
out.again = Boolean(pwa.maybeOfferInstall(root, { before: main }));
hint.find("btn-secondary").click();
out.afterGotIt = root.children.length;
__fake.store.clear(); __fake.storageThrows = true;
out.blocked = Boolean(pwa.maybeOfferInstall(root, { before: main }));
__fake.storageThrows = false;

// whenBack: once, on online or on coming back to the page; stop() ends the wait.
let n = 0;
pwa.whenBack(() => { n += 1; });
fire(__fake.winListeners, "online"); fire(__fake.winListeners, "online");
out.online = n;
n = 0; pwa.whenBack(() => { n += 1; });
document.visibilityState = "hidden"; fire(__fake.docListeners, "visibilitychange");
out.hidden = n;
document.visibilityState = "visible"; fire(__fake.docListeners, "visibilitychange"); fire(__fake.winListeners, "online");
out.visible = n;
n = 0; const stop = pwa.whenBack(() => { n += 1; }); stop();
fire(__fake.winListeners, "online"); fire(__fake.docListeners, "visibilitychange");
out.stopped = n;
out.left = [(__fake.winListeners.online || []).length, (__fake.docListeners.visibilitychange || []).length];
console.log(JSON.stringify(out));
"""


def _node(tmp_path: Path, name: str, script: str, *args: str) -> dict:
    runner = tmp_path / name
    runner.write_text(script, encoding="utf-8")
    proc = subprocess.run([NODE, str(runner), *args], capture_output=True, text=True, timeout=60, check=False)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_pwa_shell_hint_and_retry(tmp_path):
    out = _node(tmp_path, "pwa.mjs", PWA_RUNNER, str(ASSETS / "pwa.js"))
    # live https / shared copy / preview / http / app sign-in page / no service workers
    assert out["allowed"] == [True, False, False, False, False, False]
    assert out["registered"] == [True, False]
    assert out["calls"] == [
        ["/sw.js", {"scope": "/", "updateViaCache": "none"}],
        ["/fitness/sw.js", {"scope": "/fitness/", "updateViaCache": "none"}],
    ]
    # iPhone Safari, iPad Safari (says Macintosh, has touch), Chrome on iOS, a desktop, a real Mac
    assert out["safari"] == [True, True, False, False, False]
    # preview, shared copy, standalone (iOS), standalone (display mode), not iOS Safari
    assert out["offer"] == [False, False, False, False, False]
    assert out["hintFirst"] is True
    assert out["hintText"] == "Put your dashboards on your Home Screen: tap Share, then Add to Home Screen.Got it"
    assert out["stored"] == [["easyui-install-hint", "1"]]
    assert out["again"] is False  # shown once
    assert out["afterGotIt"] == 1
    assert out["blocked"] is False  # storage blocked: never rather than every time
    assert out["online"] == 1
    assert out["hidden"] == 0 and out["visible"] == 1
    assert out["stopped"] == 0
    assert out["left"] == [0, 0]


API_RUNNER = FAKE_BROWSER + r"""
import { pathToFileURL } from "node:url";
const out = {};
globalThis.fetch = async () => { throw new TypeError("Load failed"); };
const { api } = await import(pathToFileURL(process.argv[2]).href);
const grab = async () => { try { await api.session(); return null; } catch (e) { return [e.code, e.message, e.hint]; } };
navigator.onLine = false; out.phoneOffline = await grab();
navigator.onLine = true; out.privateNetwork = await grab();
globalThis.fetch = async () => ({ ok: false, status: 502, headers: { get: () => null }, json: async () => { throw new Error("html"); } });
out.badGateway = await grab();
console.log(JSON.stringify(out));
"""

API_LOCAL_RUNNER = FAKE_BROWSER + r"""
import { pathToFileURL } from "node:url";
document.baseURI = "http://127.0.0.1:8750/";
globalThis.fetch = async () => { throw new TypeError("Failed to fetch"); };
const { api } = await import(pathToFileURL(process.argv[2]).href);
try { await api.session(); } catch (e) { console.log(JSON.stringify([e.code, e.message, e.hint])); }
"""


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_offline_wording_tells_phone_network_and_server_apart(tmp_path):
    out = _node(tmp_path, "api.mjs", API_RUNNER, str(ASSETS / "api.js"))
    assert out["phoneOffline"] == ["offline", "This phone is offline.", "Connect to Wi-Fi or mobile data, then try again."]
    assert out["privateNetwork"] == [
        "offline",
        "Your dashboards cannot be reached right now.",
        "They are only on your private network. Open the Tailscale app and check that it is connected, then tap Try again.",
    ]
    assert out["badGateway"][0] == "error"
    assert out["badGateway"][1] == "The dashboard server is not answering right now."
    local = _node(tmp_path, "api-local.mjs", API_LOCAL_RUNNER, str(ASSETS / "api.js"))
    assert local[0] == "offline" and "easy-ui serve" in local[2] and "Tailscale" not in local[2]


THEME_RUNNER = FAKE_BROWSER + r"""
import { pathToFileURL } from "node:url";
globalThis.getComputedStyle = () => ({ getPropertyValue: () => "" });
const theme = await import(pathToFileURL(process.argv[2]).href);
theme.setAccent("#2f6fdf");
const light = __fake.metas.map((m) => m.getAttribute("content"));
console.log(JSON.stringify({ light }));
"""


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_theme_updates_every_theme_colour(tmp_path):
    out = _node(tmp_path, "theme.mjs", THEME_RUNNER, str(ASSETS / "theme.js"))
    # Both metas take the page colour (the light page here, tinted with a trace of the accent).
    first, second = out["light"]
    assert first == second and first.startswith("#") and first != "#161a20"


SETTINGS_RUNNER = FAKE_BROWSER + r"""
import { pathToFileURL } from "node:url";
const calls = [];
let sessions = [
  { id: "a".repeat(16), how: "passkey", device: "Browser", created: 0, seen: 0, current: true },
  { id: "b".repeat(16), how: "password", device: "Browser", created: 0, seen: 0, current: false },
];
globalThis.fetch = async (url, init) => {
  const path = new URL(url).pathname;
  calls.push([init.method, path, init.body ? JSON.parse(init.body) : null]);
  let body;
  if (path === "/api/signin") {
    body = { passkeys: [], max_passkeys: 10, passkeys_here: true, password_set: true, password_sign_in: true,
             recovery: { total: 0, left: 0 }, can_change_for: 300, confirm_needed: false, sessions };
  } else if (path === "/api/sessions/remove") {
    sessions = sessions.filter((s) => s.id !== JSON.parse(init.body).id);
    body = { removed: true };
  }
  return { ok: true, status: 200, headers: { get: () => null }, json: async () => body };
};
const mod = await import(pathToFileURL(process.argv[2]).href);
const now = new Date(2026, 11, 1, 15, 0);
const at = (y, m, d, hh = 9) => new Date(y, m, d, hh).getTime() / 1000;
const out = {};
out.when = [at(2026, 11, 1, 1), at(2026, 10, 30, 23), at(2026, 10, 29), at(2025, 11, 1), null].map((s) => mod.when(s, now));
out.lines = [
  mod.sessionLine({ current: true, how: "passkey", device: "Browser", created: at(2026, 11, 1), seen: at(2026, 11, 1) }, now),
  mod.sessionLine({ current: false, how: "app", device: "iPhone app", created: at(2026, 11, 1), seen: at(2026, 11, 1) }, now),
  mod.sessionLine({ current: false, how: "password", device: "Browser", created: at(2026, 10, 20), seen: at(2026, 10, 30) }, now),
  mod.sessionLine({ current: true, how: "app", device: "iPhone app", created: at(2026, 11, 1), seen: at(2026, 11, 1) }, now),
];
const page = new mod.SignInSettings({ app: { name: "demo" }, onSignInAgain() {} });
const tick = () => new Promise((r) => setTimeout(r, 0));
await tick(); await tick();
const section = () => page.el.children[0].children.find((c) => c.text().startsWith("Signed in on"));
out.panel = section().text();
const buttons = (el, acc = []) => { if (el.tag === "button") acc.push(el); for (const c of el.children || []) buttons(c, acc); return acc; };
out.buttons = buttons(section()).map((b) => b.textContent);
buttons(section())[0].click();
out.confirm = buttons(section()).map((b) => b.textContent);
buttons(section()).find((b) => b.textContent === "Remove").click();
await tick(); await tick(); await tick();
out.calls = calls;
out.after = buttons(section()).map((b) => b.textContent);
out.flash = page.el.children[0].children.map((c) => c.text()).find((t) => t.startsWith("Removed"));
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_signed_in_on_lists_and_removes_sessions(tmp_path):
    out = _node(tmp_path, "settings.mjs", SETTINGS_RUNNER, str(ASSETS / "settings.js"))
    assert out["when"] == ["today", "yesterday", "29 Nov", "1 Dec 2025", None]
    assert out["lines"] == [
        {"name": "This browser", "meta": "signed in with a passkey · added today"},
        {"name": "iPhone app", "meta": "added today · last used today"},
        {"name": "Browser", "meta": "signed in with the password · added 20 Nov · last used yesterday"},
        {"name": "This app", "meta": "added today"},
    ]
    assert out["panel"].startswith("Signed in on")
    assert "This browser" in out["panel"]
    assert out["buttons"] == ["Remove"]  # only the other session; this one signs out with Sign out
    assert out["confirm"] == ["Remove", "Keep"]
    assert out["calls"] == [
        ["GET", "/api/signin", None],
        ["POST", "/api/sessions/remove", {"id": "b" * 16}],
        ["GET", "/api/signin", None],
    ]
    assert out["after"] == []
    assert out["flash"].startswith("Removed “Browser”.")


# ---- live edits: the marker in the top bar, and redrawing on a new version (live-ui 8) ---------------------------


def _rule(css: str, selector: str) -> str:
    m = re.search(r"(?:^|\n)" + re.escape(selector) + r" \{(.*?)\n\}", css, re.S)
    assert m, f"no rule {selector}"
    return m.group(1)


def test_live_marker_has_fixed_colours_and_font():
    """No custom property, so neither the theme nor a live edit can restyle it; only fonts no project may take."""
    from easyui import css as csscheck

    css = (ASSETS / "style.css").read_text(encoding="utf-8")
    rule = _rule(css, ".live-marker")
    assert "var(" not in rule
    for prop in ("color", "background", "border"):
        assert re.search(rf"\n  {prop}: [^;]*#[0-9a-f]{{6}};", rule), prop
    for prop in ("opacity: 1;", "visibility: visible;", "white-space: nowrap;"):
        assert prop in rule
    family = re.search(r"\n  font-family: ([^;]+);", rule).group(1)
    names = [n.strip().strip('"').lower() for n in family.split(",")]
    assert names and all(n in csscheck.RESERVED_FONT_NAMES for n in names), names
    dark = re.search(r"@media \(prefers-color-scheme: dark\) \{\s*\.live-marker \{(.*?)\}", css, re.S).group(1)
    assert "var(" not in dark and dark.count("#") == 3
    assert re.search(r"\.live-marker\[hidden\] \{\s*display: none;\s*\}", css)
    # The dashboards' frame keeps whatever a stylesheet draws inside its own box, never over the top bar.
    assert "contain: paint;" in _rule(css, ".eui-frame")


def test_live_marker_is_in_the_top_bar_and_follows_every_answer():
    app = (ASSETS / "app.js").read_text(encoding="utf-8")
    shell = re.search(r"function buildShell\(\) \{(.*?)\n\}", app, re.S).group(1)
    assert 'const marker = h("span", { class: "live-marker", hidden: true });' in shell
    assert re.search(r"nav,\s*marker,\s*end,\s*\]\)\);", shell)  # in the header, beside the preview badge's place
    assert "state.shell = { nav, main, marker };" in shell
    marker = re.search(r"function renderMarker\(\) \{(.*?)\n\}", app, re.S).group(1)
    assert 'parseHash().name === "settings"' in marker  # the sign-in settings show nothing of it
    assert "state.exported || state.preview ? null : markerText(state.live)" in marker
    assert "marker.textContent = text;" in marker  # text only, never markup
    start = re.search(r"async function startApp\(\) \{(.*?)\n\}", app, re.S).group(1)
    assert "version: versionOf(rev)," in start and "onAnswer: showLayer," in start and "onChange: onRevChange," in start
    assert "state.live = liveLayer(rev);" in start
    # The marker is never put inside a dashboard's tree.
    for name in ("dashboard.js", "components.js", "charts.js"):
        assert "live-marker" not in (ASSETS / name).read_text(encoding="utf-8")


REFRESH_RUNNER = FAKE_BROWSER + r"""
import { pathToFileURL } from "node:url";
const answers = [
  { rev: "a", version: 1, layer: { kind: "repo", by: "easy-ui publish", published_at: "2026-12-01T08:00:00Z" } },
  { rev: "a", version: 1, layer: { kind: "repo", by: "easy-ui publish", published_at: "2026-12-01T08:00:00Z" } },
  { rev: "a", version: 2, layer: { kind: "live", by: "coach-laptop", published_at: "2026-12-01T09:14:03Z" } },
  { rev: "b", version: 2, layer: { kind: "live", by: "coach-laptop", published_at: "2026-12-01T09:14:03Z" } },
];
let asked = 0;
globalThis.fetch = async (url) => {
  const body = answers[Math.min(asked, answers.length - 1)];
  asked += 1;
  return { ok: true, status: 200, headers: { get: () => null }, json: async () => body };
};
const r = await import(pathToFileURL(process.argv[2]).href);
const out = {};
const now = new Date(2026, 11, 2, 12, 0);
const local = (y, m, d, hh, mm) => new Date(y, m, d, hh, mm).toISOString();
out.version = [r.versionOf({ version: 3 }), r.versionOf({ version: "3" }), r.versionOf({ version: -1 }), r.versionOf(null), r.versionOf({})];
const live = (layer) => r.liveLayer({ rev: "x", version: 1, layer });
out.layers = [
  live({ kind: "repo", by: "easy-ui publish", published_at: local(2026, 11, 1, 9, 14) }),
  live(null),
  r.liveLayer(null),
  r.liveLayer({ rev: "x" }),
  live({ kind: "LIVE", by: "x" }),
];
out.texts = [
  r.markerText(live({ kind: "live", by: "coach-laptop", published_at: local(2026, 11, 1, 9, 14) }), now),
  r.markerText(live({ kind: "live", by: "deploy of release 12", published_at: local(2025, 0, 5, 18, 3) }), now),
  r.markerText(live({ kind: "live", by: null, published_at: "yesterday" }), now),
  r.markerText(live({ kind: "live", by: "  two\n lines  ", published_at: "2026-12-01T09:14:03+25:00" }), now),
  r.markerText(live({ kind: "live", by: "k".repeat(200), published_at: 1764580443 }), now),
  r.markerText(live({ kind: "live", by: 7 }), now),
  r.markerText(null, now),
];
// The poll: a new version alone redraws, as does a new revision; every answer reaches onAnswer.
const changes = [];
const seen = [];
let stop;
await new Promise((resolve) => {
  stop = r.startRefresh({
    rev: "a", version: 1, interval: 5, idle: 60_000,
    onState: () => {},
    onAnswer: (a) => { seen.push(a.version); if (seen.length >= 6) resolve(); },
    onChange: async (rev, a) => { changes.push([rev, a.version, a.layer.kind]); },
  });
});
stop();
out.changes = changes;
out.seen = seen.slice(0, 5);
// Without onAnswer (older callers) it still works.
asked = 2;
const old = [];
await new Promise((resolve) => {
  const s = r.startRefresh({ rev: "a", interval: 5, onState: () => {}, onChange: async (rev) => { old.push(rev); s(); resolve(); } });
});
out.old = old;
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_marker_words_and_redraw_on_a_new_version(tmp_path):
    out = _node(tmp_path, "refresh.mjs", REFRESH_RUNNER, str(ASSETS / "refresh.js"))
    assert out["version"] == [3, None, None, None, None]
    assert out["layers"] == [None, None, None, None, None]  # only kind "live" is a live edit
    assert out["texts"] == [
        "Live edit · coach-laptop · 1 Dec 09:14",
        "Live edit · deploy of release 12 · 5 Jan 2025 18:03",
        "Live edit",
        "Live edit · two lines",  # a time the server cannot have written is left out
        "Live edit · " + "k" * 59 + "…",
        "Live edit",
        None,
    ]
    assert out["changes"] == [["a", 2, "live"], ["b", 2, "live"]]
    assert out["seen"] == [1, 1, 2, 2, 2]
    assert out["old"] == ["a"]  # version 2 differs from the unknown one: the page redraws once


# ---- the iPhone app: the page inside the app, and /app-sign-in (phones 5.2 step 2, 6.5) -------------------------


def test_app_links_are_fixed_and_checked():
    signin = (ASSETS / "signin.js").read_text(encoding="utf-8")
    assert 'export const SHELL_SIGN_IN = "easyui-shell://sign-in";' in signin
    assert "link.href = SHELL_SIGN_IN;" in signin
    grant = re.search(r"export function renderAppGrant\(.*?\n\}", signin, re.S).group(0)
    assert grant.index("const back = signedInAddress(answer);") < grant.index("again.href = back;")
    assert grant.index("if (!back) {") < grant.index("assign(back);")
    # Links to the same page in Safari are https addresses checked by dom.checkedHttps.
    for name in ("app.js", "settings.js"):
        text = (ASSETS / name).read_text(encoding="utf-8")
        assert 'checkedHttps(new URL("#/sign-in", document.baseURI).href)' in text, name
    app = (ASSETS / "app.js").read_text(encoding="utf-8")
    boot = re.search(r"async function boot\(\) \{(.*?)\n\}", app, re.S).group(1)
    assert "if (APP_SIGN_IN.test(window.location.pathname)) appSignIn();" in boot
    assert "const APP_SIGN_IN = /\\/app-sign-in\\/?$/;" in app
    flow = re.search(r"function appSignIn\(notice\) \{(.*?)\n\}", app, re.S).group(1)
    # Always the sign-in screen first (whatever session this browser has), never the app's one-button screen.
    assert "shell: false," in flow and "signed_in" not in flow
    api = (ASSETS / "api.js").read_text(encoding="utf-8")
    assert 'appGrant: (challenge, state, client) => call("POST", "app/grant", { challenge, state, client }),' in api


SIGNIN_RUNNER = FAKE_BROWSER + r"""
import { pathToFileURL } from "node:url";
Object.getPrototypeOf(document.createElement("x")).focus = function () { __fake.focused = this; };
const calls = [];
let grantAnswer = null;
globalThis.fetch = async (url, init) => {
  const path = new URL(url).pathname;
  calls.push([init.method, path, init.body ? JSON.parse(init.body) : null]);
  if (path === "/api/app/grant") {
    const g = grantAnswer;
    if (g.status !== 200) return { ok: false, status: g.status, headers: { get: () => null }, json: async () => ({ error: g.error }) };
    return { ok: true, status: 200, headers: { get: () => null }, json: async () => g.body };
  }
  return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ signed_in: false }) };
};
const s = await import(pathToFileURL(process.argv[2]).href);
const out = {};
const C = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM";
const S = "af0ifjsldkj-AbCdEf_12";
out.links = [
  `?challenge=${C}&state=${S}&client=ios`,
  `?challenge=${C}&state=${S}`,
  `?challenge=${C}&state=${S}&client=android`,
  `?challenge=${C.slice(1)}&state=${S}&client=ios`,
  `?challenge=${C}=&state=${S}&client=ios`,
  `?challenge=${C}&state=short&client=ios`,
  `?challenge=${C}&state=${"s".repeat(65)}&client=ios`,
  `?challenge=${C}&state=${S}%3Cb%3E&client=ios`,
  "",
  null,
].map((q) => s.appLink(q));
const CODE = "x".repeat(43);
out.redirects = [
  { redirect: `easyui-shell://signed-in?code=${CODE}&state=${S}` },
  { redirect: `https://dash.example.test/?code=${CODE}&state=${S}` },
  { redirect: `easyui-shell://signed-in?code=${CODE}&state=${S}&next=https://elsewhere.test/` },
  { redirect: `easyui-shell://sign-in` },
  { redirect: 5 },
  null,
].map((a) => s.signedInAddress(a));

const walk = (el, acc = []) => { acc.push(el); for (const c of el.children || []) walk(c, acc); return acc; };
const byTag = (root, tag) => walk(root).filter((e) => e.tag === tag);
const tick = () => new Promise((r) => setTimeout(r, 0));
const ways = { password: true, password_set: true, passkeys: false, passkeys_here: true, recovery: true };

// Inside the app: one link to the app's own sign-in window, nothing to type.
document.documentElement.dataset.embed = "ios";
out.inApp = s.inApp();
let root = document.createElement("div");
s.renderSignIn(root, { app: { title: "My fitness" }, ways, onSignedIn() {} });
out.appScreen = { text: root.text(), links: byTag(root, "a").map((a) => [a.href, a.className, a.text()]),
                  inputs: byTag(root, "input").length, buttons: byTag(root, "button").length };
// The app's sign-in window (/app-sign-in) always gets the whole sign-in screen, embed or not.
root = document.createElement("div");
s.renderSignIn(root, { app: { title: "My fitness" }, ways, shell: false, onSignedIn() {} });
out.fullScreen = { inputs: byTag(root, "input").map((i) => i.type), links: byTag(root, "a").length };
delete document.documentElement.dataset.embed;
out.notInApp = s.inApp();

// Allow: asks the server, then goes back to the app (and offers the link).
const link = s.appLink(`?challenge=${C}&state=${S}&client=ios`);
const assigned = [];
const again = [];
const grantPage = () => {
  const r = document.createElement("div");
  s.renderAppGrant(r, { app: { name: "fitness", title: "My fitness" }, link, onSignInAgain: (n) => again.push(n), assign: (u) => assigned.push(u) });
  return r;
};
const press = async (root, text) => { byTag(root, "button").find((b) => b.textContent === text).click(); for (let i = 0; i < 4; i++) await tick(); };
root = grantPage();
out.ask = root.text();
out.title = document.title;
out.focused = __fake.focused && __fake.focused.textContent;
grantAnswer = { status: 200, body: { redirect: `easyui-shell://signed-in?code=${CODE}&state=${S}` } };
await press(root, "Allow");
out.allowed = { assigned: [...assigned], text: root.text(), back: byTag(root, "a").map((a) => a.href), buttons: byTag(root, "button").length };
// A sign-in that is too old: sign in again (the page shows the sign-in screen with that notice).
root = grantPage();
grantAnswer = { status: 403, error: { code: "sign_in_again", message: "Letting the app in needs a sign-in made just now in this window, and this one is not.", hint: "Sign in again from the app." } };
await press(root, "Allow");
out.tooOld = [...again];
// An answer that is not the app's address: nothing is opened.
root = grantPage();
assigned.length = 0;
grantAnswer = { status: 200, body: { redirect: "https://elsewhere.test/" } };
await press(root, "Allow");
out.strange = { assigned: [...assigned], text: root.text(), disabled: byTag(root, "button").map((b) => Boolean(b.disabled)) };
// Another error: said in plain words, and Allow can be tried again.
root = grantPage();
grantAnswer = { status: 400, error: { code: "bad_link", message: "This link is not complete.", hint: "Start again from the app." } };
await press(root, "Allow");
out.badLink = { text: root.text(), disabled: byTag(root, "button").map((b) => Boolean(b.disabled)) };
// Cancel: the sign-in made for the app ends, nothing is shared.
root = grantPage();
calls.length = 0;
await press(root, "Cancel");
out.cancel = { calls: [...calls], text: root.text(), buttons: byTag(root, "button").length };
// A link that cannot be used.
root = document.createElement("div");
s.renderBadAppLink(root);
out.bad = [root.text(), byTag(root, "input").length];
root = document.createElement("div");
s.renderBadAppLink(root, { preview: true });
out.badPreview = root.text();
out.grantCalls = calls;
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_app_sign_in_screens(tmp_path):
    out = _node(tmp_path, "signin.mjs", SIGNIN_RUNNER, str(ASSETS / "signin.js"))
    C, S = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM", "af0ifjsldkj-AbCdEf_12"
    good = {"challenge": C, "state": S, "client": "ios"}
    assert out["links"] == [good, None, None, None, None, None, None, None, None, None]
    code = "x" * 43
    assert out["redirects"] == [f"easyui-shell://signed-in?code={code}&state={S}", None, None, None, None, None]

    assert out["inApp"] is True and out["notInApp"] is False
    assert out["appScreen"]["links"] == [["easyui-shell://sign-in", "btn-primary signin-app-link", "Sign in"]]
    assert out["appScreen"]["inputs"] == 0 and out["appScreen"]["buttons"] == 0
    assert out["appScreen"]["text"].startswith("My fitnessSign in to see your dashboards.")
    assert "password" in out["fullScreen"]["inputs"] and out["fullScreen"]["links"] == 0

    assert out["ask"].startswith("Let the iPhone app in?Let the iPhone app show My fitness on this phone? It stays signed in "
                                 "for up to 30 days, and you can remove it any time under Sign-in.AllowCancel")
    assert out["title"] == "Let the iPhone app in – My fitness"
    assert out["focused"] == "Allow"
    redirect = f"easyui-shell://signed-in?code={code}&state={S}"
    assert out["allowed"]["assigned"] == [redirect]
    assert out["allowed"]["back"] == [redirect]
    assert out["allowed"]["text"] == "Going back to the app…If the app does not open by itself, tap Back to the app.Back to the app"
    assert out["allowed"]["buttons"] == 0
    assert out["tooOld"] == ["That sign-in is too old to let the app in. Sign in again, then tap Allow."]
    assert out["strange"]["assigned"] == []
    assert "The dashboard server sent an answer this page cannot read." in out["strange"]["text"]
    assert out["strange"]["disabled"] == [False, False]
    assert "This link is not complete.Start again from the app." in out["badLink"]["text"]
    assert out["badLink"]["disabled"] == [False, False]
    assert out["cancel"]["calls"] == [["POST", "/api/logout", {}]]
    assert out["cancel"]["text"] == "Nothing was sharedThe iPhone app was not let in. You can close this window."
    assert out["cancel"]["buttons"] == 0
    assert out["bad"] == ["This link is not complete.Start again from the app.", 0]
    assert out["badPreview"].startswith("The app cannot sign in to a preview.")


SETTINGS_APP_RUNNER = FAKE_BROWSER + r"""
import { pathToFileURL } from "node:url";
let how = "app";
globalThis.fetch = async (url) => {
  const body = { passkeys: [{ id: "p1", name: "Phone", created: 0, last_used: null, synced: true, here: true }],
                 max_passkeys: 10, passkeys_here: true, password_set: true, password_sign_in: true,
                 recovery: { total: 0, left: 0 }, can_change_for: 300, confirm_needed: false,
                 sessions: [{ id: "a".repeat(16), how, device: "iPhone app", created: 0, seen: 0, current: true },
                            { id: "b".repeat(16), how: "passkey", device: "Browser", created: 0, seen: 0, current: false }] };
  return { ok: true, status: 200, headers: { get: () => null }, json: async () => body };
};
const mod = await import(pathToFileURL(process.argv[2]).href);
const walk = (el, acc = []) => { acc.push(el); for (const c of el.children || []) walk(c, acc); return acc; };
const tick = () => new Promise((r) => setTimeout(r, 0));
async function look() {
  const page = new mod.SignInSettings({ app: { name: "demo" }, onSignInAgain() {} });
  await tick(); await tick();
  const all = walk(page.el);
  return {
    first: page.el.children[0].children[1].text(),
    buttons: all.filter((e) => e.tag === "button").map((b) => [b.textContent || b.text(), Boolean(b.disabled)]),
    links: all.filter((e) => e.tag === "a").map((a) => [a.text(), a.href, a.target, a.rel]),
  };
}
const out = {};
out.appSession = await look();
how = "passkey";
out.browser = await look();
document.documentElement.dataset.embed = "ios";
out.embedded = await look();
out.viewOnly = [mod.viewOnly(null), mod.viewOnly({ sessions: [] })];
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_sign_in_settings_are_view_only_in_the_app(tmp_path):
    out = _node(tmp_path, "settings-app.mjs", SETTINGS_APP_RUNNER, str(ASSETS / "settings.js"))
    safari = [["Open in Safari", "https://dash.example.test/#/sign-in", "_blank", "noopener noreferrer"]]
    for case in ("appSession", "embedded"):
        got = out[case]
        assert got["first"].startswith("The iPhone app shows your dashboards, but cannot change how you sign in."), case
        assert got["links"] == safari, case
        assert got["buttons"] and all(disabled for _, disabled in got["buttons"]), case
        assert "Sign in again" not in [t for t, _ in got["buttons"]], case  # it would sign the app out
    # In a browser, the same page changes things as before.
    assert out["browser"]["links"] == []
    assert any(not disabled for _, disabled in out["browser"]["buttons"])
    assert not out["browser"]["first"].startswith("The iPhone app")
    assert out["viewOnly"] == [True, True]  # the embed flag is still set here
