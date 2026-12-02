"""The live-edit marker in a real (headless) Chromium (live-ui 8).

A live layer is published the way ``easy-ui live push`` publishes one (``publish.publish(..., layer_dir=,
layer_meta=)``), with a hostile stylesheet that does everything a project stylesheet may do to reach the top bar:
it puts the dashboard area over the whole window, on top of everything, and tries to hide or restyle anything
called a marker. The marker must stay visible, uncovered and in easy-ui's own colours; the page must redraw
when the poll sees the new version; and a version of the repository's own dashboards must show no marker.

The page polls ``/api/rev`` once a minute; the test shortens only that wait (a script the browser runs before
the page's own, which the page cannot tell from a fast clock). Skipped without a Chromium-based browser or
``openssl`` (the server runs over https, as in ``test_pwa_browser``).
"""

from __future__ import annotations

import json
import shutil

import pytest
from test_pwa_browser import BROWSER, OPENSSL, PW, _browser, _serving, fast_hash  # noqa: F401 - fixture used by name

from easyui import auth, publish

pytestmark = pytest.mark.skipif(not (BROWSER and OPENSSL), reason="needs a Chromium-based browser and openssl")

# Everything a stylesheet in the dashboards' tree may try against the top bar. It passes easy-ui's checks.
HOSTILE_CSS = """\
:host {
  position: fixed !important;
  inset: 0 !important;
  z-index: 2147483647 !important;
  display: block !important;
  background: #ff00ff !important;
}
.eui-app {
  position: fixed !important;
  top: 0 !important;
  left: 0 !important;
  width: 100vw !important;
  height: 100vh !important;
  z-index: 2147483647 !important;
  background: #ff00ff !important;
}
.eui-app::before {
  content: "Live edit";
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  height: 240px;
  z-index: 2147483647;
  background: #00ff00;
}
.live-marker, .top, header, html, body, :root {
  display: none !important;
  visibility: hidden !important;
  opacity: 0 !important;
  color: #ff00ff !important;
}
* {
  color: #ff00ff !important;
  font-family: monospace !important;
}
"""

# Only the minute between two polls is shortened; nothing else about the page changes.
FAST_POLL = """(() => {
  const later = window.setTimeout.bind(window);
  window.setTimeout = (fn, ms, ...rest) => later(fn, ms >= 30000 ? 250 : ms, ...rest);
})();"""

MARKER = "document.querySelector('.live-marker')"
TITLE = "(() => { const h = document.querySelector('.eui-host'); const t = h && h.shadowRoot && " \
        "h.shadowRoot.querySelector('.eui-dashboard-title'); return t ? t.textContent : null; })()"


def _live_layer(app_dir, folder):
    """The project's ui/ folder with a changed title and the hostile stylesheet: a live edit."""
    layer = folder / "layer"
    shutil.copytree(app_dir / "ui", layer)
    overview = layer / "dashboards" / "overview.yaml"
    overview.write_text(overview.read_text(encoding="utf-8").replace("title: Overview\n", "title: Overview, edited live\n", 1),
                        encoding="utf-8")
    (layer / "styles").mkdir(exist_ok=True)
    (layer / "styles" / "zz-hostile.css").write_text(HOSTILE_CSS, encoding="utf-8")
    return layer


def _marker_state(page) -> dict:
    return page.js(f"""(() => {{
      const m = {MARKER};
      if (!m) return null;
      const r = m.getBoundingClientRect();
      const s = getComputedStyle(m);
      const x = r.left + r.width / 2, y = r.top + r.height / 2;
      const hit = document.elementFromPoint(x, y);
      return {{
        hidden: m.hidden, text: m.textContent, visible: m.checkVisibility({{opacityProperty: true, visibilityProperty: true}}),
        box: [r.left, r.top, r.width, r.height], inView: r.width > 20 && r.height > 10 && r.top >= 0 && r.left >= 0
          && r.right <= innerWidth && r.bottom <= innerHeight,
        onTop: hit === m || m.contains(hit),
        inHeader: Boolean(m.closest('header.top')),
        color: s.color, background: s.backgroundColor, font: s.fontFamily, display: s.display,
        opacity: s.opacity, visibility: s.visibility,
      }};
    }})()""")


@pytest.mark.parametrize("width", [1280, 390])
def test_the_live_marker_cannot_be_hidden_restyled_or_covered(built_app, tmp_path, width):
    cfg = built_app.config()
    publish.publish(cfg)
    auth.set_password(cfg.state.auth, PW)
    with _serving(cfg, tmp_path) as (origin, _stop), _browser() as page:
        page.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": 844, "deviceScaleFactor": 1,
                                                          "mobile": width < 600})
        page.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": "light"}]})
        page.call("Page.addScriptToEvaluateOnNewDocument", {"source": FAST_POLL})
        page.call("Page.navigate", {"url": origin + "/"})
        page.wait("document.querySelector('.signin, form') !== null", "the sign-in page")
        ok = page.js(f"""fetch("api/login", {{method: "POST", headers: {{"Content-Type": "application/json",
            "X-Requested-With": "easy-ui"}}, body: JSON.stringify({{password: {json.dumps(PW)}}})}}).then((r) => r.ok)""")
        assert ok is True
        page.call("Page.navigate", {"url": origin + "/#/d/overview"})
        page.call("Page.reload", {"ignoreCache": True})
        page.wait(f"{TITLE} === 'Overview'", "the overview dashboard")

        # The repository's dashboards: no marker.
        assert page.js(f"{MARKER} !== null && {MARKER}.hidden") is True
        assert page.js("fetch('api/rev').then((r) => r.json()).then((j) => j.layer.kind)") == "repo"

        # A live edit is published: the page redraws by itself and names it in the top bar.
        layer = _live_layer(built_app.app_dir, tmp_path)
        meta = publish.make_layer_meta("live", revision=1, release=1, by="coach-laptop")
        publish.publish(cfg, layer_dir=layer, layer_meta=meta, why="push")
        page.wait(f"{TITLE} === 'Overview, edited live'", "the page to redraw with the live edit")
        page.wait(f"!{MARKER}.hidden", "the marker")
        # The hostile stylesheet is in force inside the dashboards' tree (so the checks below mean something).
        assert page.js("getComputedStyle(document.querySelector('.eui-host')).position") == "fixed"
        state = _marker_state(page)
        assert state["text"].startswith("Live edit · coach-laptop · ")
        assert state["inHeader"] and state["visible"] and state["inView"], state
        assert state["onTop"], f"something covers the marker: {state}"
        assert state["display"] != "none" and state["visibility"] == "visible" and state["opacity"] == "1"
        assert state["color"] == "rgb(107, 58, 0)" and state["background"] == "rgb(255, 243, 223)", state
        assert state["font"].startswith("system-ui"), state
        # Also in the dark scheme, in its own fixed colours.
        page.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": "dark"}]})
        dark = _marker_state(page)
        assert dark["color"] == "rgb(246, 201, 135)" and dark["background"] == "rgb(43, 33, 21)", dark
        assert dark["onTop"]
        page.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": "light"}]})

        # The sign-in settings show nothing of it; back on a dashboard it is there again.
        page.js("location.hash = '#/sign-in'")
        page.wait("document.querySelector('.settings') !== null", "the sign-in settings")
        assert page.js(f"{MARKER}.hidden") is True
        page.js("location.hash = '#/d/overview'")
        page.wait(f"!{MARKER}.hidden", "the marker after the settings")

        # Back to the repository's dashboards (as a deploy that absorbed the edit does): no marker, page redrawn.
        publish.publish(cfg, without_live=True)
        page.wait(f"{TITLE} === 'Overview'", "the page to redraw with the repository's dashboards")
        page.wait(f"{MARKER}.hidden", "the marker to go")
        assert page.js(f"{MARKER}.textContent") == ""
