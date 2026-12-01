"""easyui.webapp: the home-screen manifest, the icons and the offline-shell service worker (not the routes)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import easyui
from easyui import appicon, webapp
from easyui.appconfig import AppConfig
from easyui.styles import StyleSet
from easyui.theme import Theme, check_theme
from test_appicon import decode, rgb

NODE = shutil.which("node")
WEB_DIR = Path(easyui.__file__).resolve().parent / "web"


def config(title="My fitness", accent=None, name="demo", dashboards=("training-plans", "sleep")) -> AppConfig:
    return AppConfig(name=name, title=title, app_dir=Path("app"), manifest=Path("app/project.toml"),
                     accent=accent, dashboards=dashboards)


def themed(colors: dict | None = None, dark: dict | None = None) -> StyleSet:
    data = {}
    if colors is not None:
        data["colors"] = colors
    if dark is not None:
        data["dark"] = dark
    return StyleSet(theme=Theme(data=data))


# ---------------------------------------------------------------- manifest


def test_manifest_default_content():
    assert webapp.manifest(config(), None) == {
        "id": "./",
        "name": "My fitness",
        "short_name": "My fitness",
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#f3f5f7",
        "theme_color": "#f3f5f7",
        "lang": "en",
        "icons": [
            {"src": "app-icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "app-icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "app-icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    assert webapp.MANIFEST_TYPE == "application/manifest+json"


def test_manifest_holds_no_dashboard_names_and_no_accent_free_text():
    text = json.dumps(webapp.manifest(config(dashboards=("secret-diet", "blood-tests")), themed({"accent": "#123456"})))
    assert "secret-diet" not in text and "blood-tests" not in text
    assert "description" not in text and "shortcuts" not in text


def test_manifest_uses_the_published_theme_background():
    m = webapp.manifest(config(), themed({"background": "#FAF7F0", "accent": "#2a7f62"}, dark={"background": "#000"}))
    assert m["background_color"] == m["theme_color"] == "#faf7f0"


def test_manifest_falls_back_when_the_theme_has_no_background():
    for published in (None, StyleSet(), themed({"accent": "#2a7f62"}), themed({"background": "nonsense"})):
        assert webapp.manifest(config(), published)["background_color"] == "#f3f5f7"


def test_manifest_from_a_checked_theme_file():
    theme, errors, _ = check_theme('colors:\n  background: "#eef2ea"\n  accent: "#2a7f62"\n')
    assert not errors
    assert webapp.manifest(config(), StyleSet(theme=theme))["background_color"] == "#eef2ea"


@pytest.mark.parametrize("title,short", [
    ("My fitness", "My fitness"),
    ("Twelve chars", "Twelve chars"),
    ("My fitness archive", "My fitness"),
    ("Sleep and training log", "Sleep and"),
    ("Supercalifragilistic", "Supercalifra"),
    ("Home, sweet home", "Home, sweet"),
    ("Home, sweetie pie", "Home"),
    ("  My   fitness  ", "My fitness"),
])
def test_short_name_cut_at_a_word_boundary(title, short):
    assert webapp.short_name(title) == short
    assert len(webapp.short_name(title)) <= 12


def test_manifest_short_name_and_name():
    m = webapp.manifest(config(title="My fitness archive"), None)
    assert m["name"] == "My fitness archive"
    assert m["short_name"] == "My fitness"


# ---------------------------------------------------------------- icons


def test_icons_are_the_four_fixed_ones():
    assert webapp.ICONS == {"app-icon-180.png": (180, False), "app-icon-192.png": (192, False),
                            "app-icon-512.png": (512, False), "app-icon-maskable-512.png": (512, True)}
    for size, maskable in webapp.ICONS.values():
        width, _, _, _ = decode(webapp.icon(size, maskable, config(accent="#2a7f62"), None))
        assert width == size


@pytest.mark.parametrize("size,maskable", [(180, True), (192, True), (256, False), (1024, False), (64, False)])
def test_icon_refuses_other_sizes(size, maskable):
    with pytest.raises(ValueError):
        webapp.icon(size, maskable, config(), None)


def test_icon_colour_order_theme_then_project_then_default():
    def corner(cfg, published):
        _, _, rows, _ = decode(webapp.icon(180, False, cfg, published))
        return rows[0][0]

    assert corner(config(), None) == rgb(appicon.DEFAULT_ACCENT)
    assert corner(config(accent="#2a7f62"), None) == rgb("#2a7f62")
    assert corner(config(accent="#2a7f62"), themed({"accent": "#a8321f"})) == rgb("#a8321f")
    assert corner(config(accent="#2a7f62"), themed({"background": "#ffffff"})) == rgb("#2a7f62")


def test_icon_low_contrast_mark_uses_the_theme_text_colour():
    _, _, rows, _ = decode(webapp.icon(192, False, config(), themed({"accent": "#f2d64b", "text": "#222222"})))
    assert {px for row in rows for px in row} == {rgb("#f2d64b"), rgb("#222222")}


def test_icon_matches_render_png():
    cfg = config(accent="#2a7f62")
    assert webapp.icon(512, True, cfg, None) == appicon.render_png(512, accent="#2a7f62", maskable=True)


def test_colours_for_the_icon_cache_key():
    assert webapp.colours(config(accent="#2a7f62"), None) == {"accent": "#2a7f62", "ink": "#1a212b",
                                                              "background": "#f3f5f7"}


# ---------------------------------------------------------------- the service worker


def _asset_files(web_dir: Path) -> list[str]:
    return sorted(p.relative_to(web_dir).as_posix() for p in (web_dir / "assets").rglob("*")
                  if p.is_file() and not p.name.startswith(".") and "__pycache__" not in p.parts)


def _shell_of(js: str) -> list[str]:
    line = next(ln for ln in js.splitlines() if ln.startswith("const SHELL = "))
    return json.loads(line[len("const SHELL = "):].rstrip(";"))


def _version_of(js: str) -> str:
    line = next(ln for ln in js.splitlines() if ln.startswith("const VERSION = "))
    return json.loads(line[len("const VERSION = "):].rstrip(";"))


def test_worker_lists_every_asset_and_nothing_else():
    js = webapp.service_worker(WEB_DIR, True).decode()
    shell = _shell_of(js)
    assert shell[0] == "./"
    assert shell[1:] == _asset_files(Path(WEB_DIR))
    assert "assets/app.js" in shell and "assets/style.css" in shell
    assert any(p.startswith("assets/vendor/") for p in shell)
    assert not any(p.startswith(("api/", "ui/", "/")) or "manifest" in p or "app-icon" in p or p == "sw.js"
                   for p in shell)
    assert js.count("easyui-shell-") >= 1
    assert webapp.SERVICE_WORKER_TYPE.startswith("text/javascript")


def test_worker_is_deterministic_and_carries_no_project_input():
    a = webapp.service_worker(WEB_DIR, True)
    assert a == webapp.service_worker(WEB_DIR, True)
    assert len(_version_of(a.decode())) == 16


@pytest.fixture
def web_copy(tmp_path) -> Path:
    dst = tmp_path / "web"
    shutil.copytree(WEB_DIR, dst, ignore=shutil.ignore_patterns("__pycache__"))
    return dst


def test_version_changes_when_an_asset_or_the_page_changes(web_copy):
    v0 = _version_of(webapp.service_worker(web_copy, True).decode())
    (web_copy / "assets" / "app.js").write_bytes((web_copy / "assets" / "app.js").read_bytes() + b"\n")
    v1 = _version_of(webapp.service_worker(web_copy, True).decode())
    assert v1 != v0
    (web_copy / "index.html").write_bytes((web_copy / "index.html").read_bytes() + b"\n")
    assert _version_of(webapp.service_worker(web_copy, True).decode()) not in (v0, v1)


def test_new_asset_joins_the_shell_and_hidden_files_and_links_do_not(web_copy):
    (web_copy / "assets" / "extra.js").write_text("// extra\n")
    (web_copy / "assets" / ".DS_Store").write_bytes(b"x")
    os.symlink("/etc/hosts", web_copy / "assets" / "linked.txt")
    shell = _shell_of(webapp.service_worker(web_copy, True).decode())
    assert "assets/extra.js" in shell
    assert "assets/.DS_Store" not in shell and "assets/linked.txt" not in shell
    v = webapp.shell_version(web_copy)
    (web_copy / "assets" / ".DS_Store").write_bytes(b"y")
    assert webapp.shell_version(web_copy) == v


def test_switched_off_worker_removes_itself():
    js = webapp.service_worker(WEB_DIR, False).decode()
    assert "unregister()" in js and "caches.delete" in js
    assert '"easyui-shell-"' in js
    assert "fetch" not in js and "SHELL" not in js


# ---------------------------------------------------------------- the worker's behaviour, in Node with fakes

HARNESS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const scenario = JSON.parse(process.argv[3]);
const handlers = {};
const store = new Map();            // cache name -> Map(url -> body)
const log = { fetched: [], unregistered: false, deleted: [] };
const cacheApi = (name) => ({
  async put(url, res) { store.get(name).set(String(url), await res.text()); },
  async match(url) {
    const b = store.get(name).get(String(url));
    return b === undefined ? undefined : new Response(b);
  },
  async addAll(reqs) { for (const r of reqs) { const res = await doFetch(r); this.put(r.url, res); } },
});
globalThis.caches = {
  async open(n) { if (!store.has(n)) store.set(n, new Map()); return cacheApi(n); },
  async keys() { return [...store.keys()]; },
  async delete(n) { log.deleted.push(n); return store.delete(n); },
};
function makeResponse(url, status, body) {
  const r = new Response(body, { status });
  Object.defineProperty(r, "type", { value: "basic" });
  Object.defineProperty(r, "url", { value: url });
  return r;
}
async function doFetch(req) {
  const url = typeof req === "string" ? req : req.url;
  log.fetched.push(url);
  if (scenario.network === "down") throw new TypeError("network down");
  const status = scenario.status || 200;
  return makeResponse(url, status, "fresh " + (status === 200 ? "" : status + " ") + new URL(url).pathname);
}
globalThis.fetch = doFetch;
globalThis.self = {
  registration: { scope: scenario.scope, unregister: async () => { log.unregistered = true; return true; } },
  addEventListener: (t, fn) => { handlers[t] = fn; },
  skipWaiting: async () => {},
  clients: { claim: async () => {} },
};
(async () => {
  for (const name of scenario.old_caches || []) store.set(name, new Map([["x", "old"]]));
  (0, eval)(src);
  const life = async (type) => {
    if (!handlers[type]) return;
    let p = Promise.resolve();
    handlers[type]({ waitUntil: (x) => { p = x; } });
    await p;
  };
  await life("install");
  await life("activate");
  if (scenario.status_after_install) scenario.status = scenario.status_after_install;
  const out = [];
  for (const req of scenario.requests || []) {
    let answer = null;
    const event = { request: { url: new URL(req.path, scenario.scope).href, method: req.method || "GET",
                               mode: req.mode || "cors" },
                    respondWith: (p) => { answer = p; } };
    if (handlers.fetch) handlers.fetch(event);
    if (answer === null) { out.push(null); continue; }
    const res = await answer;
    out.push(res.type === "error" ? "error" : await res.text());
    if (scenario.after_first) scenario.network = scenario.after_first;
  }
  console.log(JSON.stringify({ out, caches: Object.fromEntries([...store].map(([k, v]) => [k, [...v.keys()]])),
                               unregistered: log.unregistered, deleted: log.deleted }));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def run_worker(tmp_path: Path, js: bytes, scenario: dict) -> dict:
    sw = tmp_path / "sw.js"
    sw.write_bytes(js)
    harness = tmp_path / "harness.cjs"
    harness.write_text(HARNESS)
    done = subprocess.run([NODE, str(harness), str(sw), json.dumps(scenario)], capture_output=True, text=True,
                          timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


SCOPE = "https://dashboards.example.test/"
needs_node = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


@needs_node
def test_worker_parses_in_node():
    for enabled in (True, False):
        js = webapp.service_worker(WEB_DIR, enabled)
        done = subprocess.run([NODE, "--check", "-"], input=js, capture_output=True)
        assert done.returncode == 0, done.stderr


@needs_node
def test_worker_installs_the_shell_and_never_answers_private_paths(tmp_path):
    js = webapp.service_worker(WEB_DIR, True)
    version = _version_of(js.decode())
    got = run_worker(tmp_path, js, {"scope": SCOPE, "old_caches": ["easyui-shell-0000", "someone-else"], "requests": [
        {"path": "api/session"}, {"path": "api/session", "mode": "navigate"}, {"path": "ui/theme.css"},
        {"path": "manifest.webmanifest"}, {"path": "app-icon-180.png"}, {"path": "sw.js"},
        {"path": "assets/app.js", "method": "POST"}, {"path": "https://elsewhere.example.test/assets/app.js"},
        {"path": "assets/app.js"},
    ]})
    assert got["out"][:8] == [None] * 8
    assert got["out"][8] == "fresh /assets/app.js"
    cache = "easyui-shell-" + version
    assert sorted(got["caches"]) == sorted([cache, "someone-else"])  # the old shell is gone, others untouched
    assert got["deleted"] == ["easyui-shell-0000"]
    kept = {u[len(SCOPE):] or "./" for u in got["caches"][cache]}
    assert kept == set(_shell_of(js.decode()))


@needs_node
def test_worker_falls_back_to_the_shell_when_the_server_cannot_be_reached(tmp_path):
    js = webapp.service_worker(WEB_DIR, True)
    got = run_worker(tmp_path, js, {"scope": SCOPE, "after_first": "down", "requests": [
        {"path": "./", "mode": "navigate"},
        {"path": "overview", "mode": "navigate"}, {"path": "assets/style.css"},
        {"path": "api/dashboards"}, {"path": "assets/not-a-shell-file.js"},
    ]})
    assert got["out"][0] == "fresh /"
    assert got["out"][1] == "fresh /"   # the page code kept for "./"
    assert got["out"][2] == "fresh /assets/style.css"
    assert got["out"][3] is None        # the API is never answered from a copy
    assert got["out"][4] == "error"


@needs_node
def test_worker_uses_the_shell_on_a_server_error(tmp_path):
    js = webapp.service_worker(WEB_DIR, True)
    got = run_worker(tmp_path, js, {"scope": SCOPE, "status_after_install": 502, "requests": [
        {"path": "./", "mode": "navigate"}, {"path": "assets/app.js"},
    ]})
    assert got["out"][0] == "fresh /"  # the copy kept at install, not the 502 page
    assert got["out"][1] == "fresh 502 /assets/app.js"  # assets: whatever the server answers, when it answers


@needs_node
def test_worker_keeps_only_200_answers(tmp_path):
    js = webapp.service_worker(WEB_DIR, True)
    got = run_worker(tmp_path, js, {"scope": SCOPE, "status_after_install": 404, "after_first": "down", "requests": [
        {"path": "./", "mode": "navigate"}, {"path": "./", "mode": "navigate"},
    ]})
    assert got["out"] == ["fresh 404 /", "fresh /"]


@needs_node
def test_worker_never_keeps_an_address_with_a_one_time_code_or_a_page_of_its_own(tmp_path):
    """A sign-in link (``?token=``, ``?code=``) and a dashboard's own address are fetched and never kept: the
    cache holds the shell's fixed addresses and nothing a request named."""
    js = webapp.service_worker(WEB_DIR, True)
    got = run_worker(tmp_path, js, {"scope": SCOPE, "requests": [
        {"path": "./?token=one-time-secret", "mode": "navigate"},
        {"path": "app-sign-in?code=one-time-secret", "mode": "navigate"},
        {"path": "app-sign-in/", "mode": "navigate"},
        {"path": "overview", "mode": "navigate"},
        {"path": "assets/app.js?v=one-time-secret"},
        {"path": "assets/../api/session"},
    ]})
    assert got["out"][:4] == ["fresh /", "fresh /app-sign-in", "fresh /app-sign-in/", "fresh /overview"]
    assert got["out"][5] is None                     # resolves to api/session: never answered by the worker
    (kept,) = got["caches"].values()
    assert sorted(u[len(SCOPE):] or "./" for u in kept) == sorted(_shell_of(js.decode()))
    assert not any("secret" in u or "?" in u or "sign-in" in u or "overview" in u for u in kept)


@needs_node
def test_worker_under_a_path_scope(tmp_path):
    js = webapp.service_worker(WEB_DIR, True)
    got = run_worker(tmp_path, js, {"scope": "https://dashboards.example.test/fit/", "requests": [
        {"path": "api/session"}, {"path": "assets/app.js"}, {"path": "/other/assets/app.js"},
    ]})
    assert got["out"] == [None, "fresh /fit/assets/app.js", None]


@needs_node
def test_switched_off_worker_deletes_its_caches_and_unregisters(tmp_path):
    got = run_worker(tmp_path, webapp.service_worker(WEB_DIR, False), {
        "scope": SCOPE, "old_caches": ["easyui-shell-abc", "someone-else"],
        "requests": [{"path": "./", "mode": "navigate"}, {"path": "assets/app.js"}]})
    assert got["unregistered"] is True
    assert sorted(got["caches"]) == ["someone-else"]
    assert got["out"] == [None, None]
