"""The browser side of zooming and of links between dashboards: the arithmetic (run with Node.js when it is
installed) and the rules the code keeps (a plain wheel scrolls the page, links are built only from checked
values, nothing becomes markup)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ASSETS = Path(__file__).resolve().parents[1] / "src" / "easyui" / "web" / "assets"
NODE = shutil.which("node")

RUNNER = """
import { pathToFileURL } from "node:url";
const m = await import(pathToFileURL(process.argv[2]).href);
const links = await import(pathToFileURL(process.argv[3]).href);
const out = {};
const stamp = (t) => new Date(t).toISOString().slice(0, 19).replace("T", " ");
const day = Array.from({ length: 1440 }, (_, i) => stamp(Date.UTC(2026, 2, 14, 0, i)));  // a day, every minute
const ticks = (xs, w, off = 0) => { const t = m.timeTicks(xs, w, 6.6, off); return t && { unit: t.unit, labels: [...t.labels] }; };
out.dayWhole = ticks(day, 900);
out.dayZoomed = ticks(day.slice(600, 621), 900, 600);  // 10:00 to 10:20
const ride = Array.from({ length: 10801 }, (_, i) => stamp(Date.UTC(2026, 3, 30, 7, 0, i)));  // 3 h, every second
out.rideZoomed = ticks(ride.slice(3600, 3661), 900, 3600);  // one minute
out.clock = ticks(["23:50", "23:55", "00:00", "00:05", "00:10", "00:15", "00:20", "00:25"], 900);
out.clockMs = m.timeValues(["23:59", "00:01"]).ms;
out.notTimes = [m.timeValues(["run", "walk"]), m.timeValues(["2026-03-14", "2026-03-15"]), m.timeValues(["25:00"])];
out.days = ticks(Array.from({ length: 24 * 21 }, (_, i) => stamp(Date.UTC(2026, 2, 1, i))), 800);
const b = { min: 0, max: 100 };
out.zoomIn = m.zoomWindow({ lo: 0, hi: 100 }, 25, 0.5, b, 4);
out.zoomOut = m.zoomWindow({ lo: 40, hi: 60 }, 50, 100, b, 4);
out.least = m.zoomWindow({ lo: 40, hi: 60 }, 50, 0.001, b, 4);
out.panLeft = m.panWindow({ lo: 10, hi: 30 }, -50, b);
out.panRight = m.panWindow({ lo: 10, hi: 30 }, 500, b);
out.clamp = m.clampWindow(-20, 10, 0, 100, 4);
out.whole = [m.isWhole({ lo: 0, hi: 100 }, b), m.isWhole({ lo: 0, hi: 99 }, b)];
const int = { kind: "integer" };
const text = { kind: "text", max_length: 8 };
out.ids = [links.idText(int, "42"), links.idText(int, 42), links.idText(int, "4 2"), links.idText(int, "1 OR 1=1"),
  links.idText(int, "١٢"), links.idText(int, "9".repeat(17)), links.idText(int, 1.5), links.idText(int, null),
  links.idText(text, "a-b.c:d"), links.idText(text, "<b>x</b>"), links.idText(text, "x".repeat(9)), links.idText(text, ["a"])];
const link = { dashboard: "workout", set: { activity: "id" } };
out.hrefs = [
  links.linkHref(link, ["id", "day"], [123, "2026-03-14"]),
  links.linkHref(link, ["id"], ["<img src=x onerror=alert(1)>"]),
  links.linkHref(link, ["id"], ["a&b=c#d"]),
  links.linkHref(link, ["id"], [null]),
  links.linkHref(link, ["day"], ["2026-03-14"]),
  links.linkHref({ dashboard: "javascript:alert(1)", set: { a: "id" } }, ["id"], [1]),
  links.linkHref({ dashboard: "../x", set: { a: "id" } }, ["id"], [1]),
  links.linkHref({ dashboard: "two", set: { a: "x", b: "y" } }, ["x", "y"], [1, "z z"]),
  links.linkHref(link, ["id"], [{ toString: () => "1" }]),
];
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_zoom_arithmetic_time_labels_and_link_addresses(tmp_path):
    runner = tmp_path / "zoom.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    proc = subprocess.run([NODE, str(runner), str(ASSETS / "chartmath.js"), str(ASSETS / "links.js")],
                          capture_output=True, text=True, timeout=60, check=False)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    # A whole day is labelled by hours; zoomed to 20 minutes, by minutes; one minute of a ride, by seconds.
    assert out["dayWhole"]["unit"] == "hours" and out["dayWhole"]["labels"][0] == [0, "00:00"]
    assert out["dayZoomed"]["unit"] == "minutes"
    texts = [t for _, t in out["dayZoomed"]["labels"]]
    assert texts[0] == "10:00" and "10:10" in texts and all(len(t) == 5 for t in texts)
    assert all(600 <= i <= 620 for i, _ in out["dayZoomed"]["labels"])  # counted on the whole axis
    assert out["rideZoomed"]["unit"] == "seconds" and out["rideZoomed"]["labels"][0] == [3600, "08:00:00"]
    # Times of day without a date pass midnight into the next day.
    assert out["clock"]["labels"][0] == [0, "23:50"] and out["clockMs"][1] - out["clockMs"][0] == 120000
    assert out["notTimes"] == [None, None, None]
    # Three weeks of hours: labelled by day.
    assert out["days"]["labels"][0][1] == "1 Mar" and out["days"]["unit"] in ("day", "2 days", "week")
    assert out["zoomIn"] == {"lo": 12.5, "hi": 62.5}  # the point under the pointer stays where it is
    assert out["zoomOut"] == {"lo": 0, "hi": 100}
    assert out["least"]["hi"] - out["least"]["lo"] == 4
    assert out["panLeft"] == {"lo": 0, "hi": 20} and out["panRight"] == {"lo": 80, "hi": 100}
    assert out["clamp"] == {"lo": 0, "hi": 30}
    assert out["whole"] == [True, False]
    assert out["ids"] == ["42", "42", None, None, None, None, None, None, "a-b.c:d", None, None, None]
    hrefs = out["hrefs"]
    assert hrefs[0] == "#/d/workout?activity=123"
    assert hrefs[1] == "#/d/workout?activity=%3Cimg+src%3Dx+onerror%3Dalert%281%29%3E"
    assert hrefs[2] == "#/d/workout?activity=a%26b%3Dc%23d"
    assert hrefs[3] is None and hrefs[4] is None and hrefs[5] is None and hrefs[6] is None
    assert hrefs[7] == "#/d/two?a=1&b=z+z"
    assert hrefs[8] is None


def read(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


def test_a_plain_wheel_scrolls_the_page():
    zoom = read("zoom.js")
    # The wheel is taken only with Ctrl or Cmd (a trackpad pinch), or Shift while zoomed; otherwise it returns at
    # once, before preventDefault, and the page scrolls.
    wheel = re.search(r"  wheel\(e\) \{(.*?)\n  \}\n", zoom, re.S).group(1)
    first = [line.strip() for line in wheel.strip().splitlines()[:2]]
    assert first[0] == "const zoomKey = e.ctrlKey || e.metaKey; // a trackpad pinch arrives as a wheel with Ctrl held"
    assert first[1] == "if (!zoomKey && !(e.shiftKey && this.zoomed)) return; // the page scrolls"
    assert wheel.index("return; // the page scrolls") < wheel.index("e.preventDefault()")
    # ECharts' own wheel and drag handling stays off: the window is set by these gestures only.
    charts = read("charts.js")
    dz = re.search(r"out\.dataZoom = \[\{(.*?)\}\];", charts, re.S).group(1)
    for setting in ("disabled: true", "zoomOnMouseWheel: false", "moveOnMouseMove: false", "moveOnMouseWheel: false",
                    "preventDefaultMouseMove: false"):
        assert setting in dz
    # Up and down on a touch screen stays the page's.
    css = read("style.css")
    assert re.search(r"\.chart\.is-zoomable \{\s*touch-action: pan-y;", css)


def test_zoom_controls_are_real_buttons_and_only_shown_while_zoomed():
    zoom = read("zoom.js")
    assert 'h("button", {\n      class: "zoom-reset eui-zoom-reset",\n      type: "button",\n      text: "Reset zoom",' in zoom
    assert '"aria-label": `Reset zoom: show all of ${opts.label || "the chart"}`' in zoom
    assert "hidden: true," in zoom and "this.button.hidden = !zoomed;" in zoom
    assert 'attrs: { "aria-live": "polite" }' in zoom
    # Pictures and copies start unzoomed: nothing remembers a zoom between pages.
    for name in ("zoom.js", "charts.js", "timeline.js"):
        text = read(name)
        assert "localStorage" not in text and "sessionStorage" not in text


def test_few_points_and_zoom_false_offer_no_zoom():
    charts = read("charts.js")
    assert "export const ZOOM_MIN_POINTS = 8;" in charts
    assert "return this.comp.zoom !== false && Boolean(this.data) && this.data.xs.length >= ZOOM_MIN_POINTS;" in charts
    timeline = read("timeline.js")
    assert "this.comp.zoom === false || spans.length < ZOOM_MIN_POINTS" in timeline


def test_long_series_are_thinned_and_drawn_in_bulk():
    charts = read("charts.js")
    assert 'sampling: long ? "lttb" : undefined,' in charts
    assert 'sampling: long ? "average" : undefined,' in charts  # the band's two edges thin alike
    assert 'filterMode: "filter",' in charts
    assert "large: many && !groups," in charts


def test_links_are_built_only_from_checked_values():
    components = read("components.js")
    # Row and column links are <a> elements made by routeLink (which takes only "#/..." addresses), with the
    # address from links.js; the other cells of a linked row are hidden from the keyboard and screen readers.
    assert ".href" not in components
    assert "routeLink(href, h(\"span\", { class: \"cell-text\", text })" in components
    assert 'attrs: first ? null : { tabindex: "-1", "aria-hidden": "true" },' in components
    assert "routeLink(own, text," in components
    links = read("links.js")
    assert "new URLSearchParams()" in links and "innerHTML" not in links
    assert "!SLUG.test(link.dashboard)" in links
    dom = read("dom.js")
    assert 'if (typeof hash !== "string" || !hash.startsWith("#/")) throw new Error("bad route");' in dom
    # The id control's list shows its labels as text only.
    assert 'options.push({ value, label: shown });' in components
    assert 'h("option", { value: o.value, text: o.label })' in components


def test_ids_from_the_address_are_checked_before_use():
    dashboard = read("dashboard.js")
    assert 'case "id":\n      return raw === "" ? null : idText(def, raw);' in dashboard
    links = read("links.js")
    assert 'if (def.kind === "integer") return /^-?\\d{1,16}$/.test(text) ? text : undefined;' in links
    assert "return text.length <= (def.max_length || 64) && ID_TEXT.test(text) ? text : undefined;" in links
    assert "const ID_TEXT = /^[A-Za-z0-9._:-]+$/;" in links


def test_pages_opened_by_links_stay_out_of_the_menu():
    app = read("app.js")
    assert 'return state.dashboards.filter((d) => d.menu !== false);' in app
    assert "const menu = listed();" in app and "listed().map((d) => h(\"li\", null," in app
    # The same dashboard with other values (a link from its own rows, back, forward) shows those values.
    assert "state.view.applyAddress(r.query);" in app
