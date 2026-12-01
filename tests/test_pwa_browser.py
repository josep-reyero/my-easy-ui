"""The home-screen web app in a real (headless) Chromium: manifest, offline shell, standalone layout.

The server runs over https on 127.0.0.1 with a throwaway self-signed certificate, and the browser reaches it
by a made-up name (``HOST``, mapped to 127.0.0.1, its certificate accepted), as a phone reaches a server by
its tailnet name: the page registers its offline shell only on https. Skipped without a Chromium-based
browser or without ``openssl``. What only a real phone proves (the home-screen name, icon, status bar and
top inset, Tailscale switched off) is listed in the phones design, section 10.
"""

from __future__ import annotations

import base64
import contextlib
import json
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import warnings
from pathlib import Path

import pytest
from argon2 import PasswordHasher
from argon2.low_level import Type

from easyui import auth, publish, screenshot, server

warnings.filterwarnings("ignore", message=".*httpx.*", category=DeprecationWarning)

PW = "correct horse battery staple"
HOST = "dash.example.test"
BROWSER = screenshot.find_browser()
OPENSSL = shutil.which("openssl")
pytestmark = pytest.mark.skipif(not (BROWSER and OPENSSL), reason="needs a Chromium-based browser and openssl")


@pytest.fixture(autouse=True)
def fast_hash(monkeypatch):
    monkeypatch.setattr(auth, "_hasher", PasswordHasher(time_cost=1, memory_cost=8, parallelism=1, hash_len=16,
                                                        salt_len=16, type=Type.ID))


def _certificate(folder: Path) -> tuple[Path, Path]:
    key, cert = folder / "key.pem", folder / "cert.pem"
    subprocess.run(
        [OPENSSL, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
         "-keyout", str(key), "-out", str(cert), "-days", "1", "-subj", f"/CN={HOST}",
         "-addext", f"subjectAltName=DNS:{HOST}"],
        check=True, capture_output=True, timeout=30,
    )
    return key, cert


@contextlib.contextmanager
def _serving(cfg, folder: Path):
    import uvicorn

    key, cert = _certificate(folder)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    origin = f"https://{HOST}:{port}"
    app = server.create_app(cfg, server.settings_for_listener(sock, "tcp", (origin,), idle_seconds=0))
    srv = uvicorn.Server(server.uvicorn_config(app, log_config=None, ssl_keyfile=str(key), ssl_certfile=str(cert)))
    t = threading.Thread(target=srv.run, kwargs={"sockets": [sock]}, daemon=True)
    t.start()
    t0 = time.monotonic()
    while not srv.started and time.monotonic() - t0 < 10:
        time.sleep(0.02)
    assert srv.started, "the test server did not start"
    stopped = False

    def stop() -> None:
        nonlocal stopped
        if not stopped:
            stopped = True
            srv.should_exit = True
            t.join(10)
            sock.close()

    try:
        yield origin, stop
    finally:
        stop()


class Page:
    def __init__(self, pipe: screenshot.Pipe, session: str) -> None:
        self.pipe, self.session = pipe, session

    def call(self, method: str, params: dict | None = None) -> dict:
        return self.pipe.call(method, params or {}, self.session)

    def js(self, expression: str):
        res = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in res:
            raise AssertionError(res["exceptionDetails"])
        return res.get("result", {}).get("value")

    def wait(self, expression: str, what: str, timeout: float = 15.0):
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            value = self.js(expression)
            if value:
                return value
            time.sleep(0.1)
        raise AssertionError(f"timed out waiting for {what}: {self.js('document.body.innerText')!r}")


@contextlib.contextmanager
def _browser():
    profile = tempfile.mkdtemp(prefix="easyui-pwa-")
    args = [
        "--remote-debugging-pipe", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
        "--disable-extensions", "--disable-sync", "--disable-background-networking", "--disable-component-update",
        "--disable-default-apps", "--hide-scrollbars", "--mute-audio", "--disable-gpu", "--ignore-certificate-errors",
        f"--host-resolver-rules=MAP {HOST} 127.0.0.1", "about:blank",
    ]
    if "headless-shell" not in Path(BROWSER).name:
        args.insert(0, "--headless=new")
    pipe = screenshot.Pipe(BROWSER, args, timeout=90)
    try:
        target = pipe.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        session = pipe.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        page = Page(pipe, session)
        page.call("Page.enable")
        page.call("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True})
        yield page
    finally:
        pipe.close()
        shutil.rmtree(profile, ignore_errors=True)


def test_home_screen_app_in_a_browser(built_app, tmp_path):
    cfg = built_app.config()
    publish.publish(cfg)
    auth.set_password(cfg.state.auth, PW)
    with _serving(cfg, tmp_path) as (origin, stop), _browser() as page:
        page.call("Page.navigate", {"url": origin + "/"})
        page.wait("document.querySelector('.signin, form') !== null", "the sign-in page")

        # The manifest parses with no errors, and names the project.
        manifest = page.call("Page.getAppManifest")
        assert manifest.get("errors") == [], manifest.get("errors")
        assert manifest["url"] == origin + "/manifest.webmanifest"
        data = json.loads(manifest["data"])
        assert data["name"] == cfg.title and data["display"] == "standalone"

        # The offline shell registers (https, the live server) and keeps the page code.
        scope = page.wait("navigator.serviceWorker.ready.then((r) => r.active && r.scope)", "the worker to activate")
        assert scope == origin + "/"
        keys = page.wait("caches.keys().then((k) => k.filter((n) => n.startsWith('easyui-shell-')))", "the shell cache")
        assert len(keys) == 1
        cached = page.js(f"caches.open({json.dumps(keys[0])}).then((c) => c.keys()).then((r) => r.map((x) => new URL(x.url).pathname))")
        assert "/" in cached and "/assets/app.js" in cached and "/assets/pwa.js" in cached
        assert not [p for p in cached if p.startswith(("/api/", "/ui/"))]

        # Sign in, then a picture of the dashboards as a home-screen app (display-mode standalone).
        ok = page.js(f"""fetch("api/login", {{method: "POST", headers: {{"Content-Type": "application/json",
            "X-Requested-With": "easy-ui"}}, body: JSON.stringify({{password: {json.dumps(PW)}}})}}).then((r) => r.ok)""")
        assert ok is True
        page.call("Emulation.setEmulatedMedia", {"features": [
            {"name": "display-mode", "value": "standalone"},
            {"name": "prefers-reduced-motion", "value": "reduce"},
        ]})
        page.call("Page.reload", {"ignoreCache": True})
        page.wait("document.body.dataset.loaded !== undefined", "the first dashboard")
        # The standalone rule is live in the page (whether this Chromium can emulate display-mode or not).
        rule = page.js("""[...document.styleSheets].flatMap((s) => [...s.cssRules])
            .filter((r) => r.media && r.media.mediaText === "(display-mode: standalone)")
            .flatMap((r) => [...r.cssRules]).map((r) => r.cssText).join(" ")""")
        assert ".top { padding-top: env(safe-area-inset-top, 0px); }" in rule
        if page.js("matchMedia('(display-mode: standalone)').matches"):
            assert page.js("getComputedStyle(document.querySelector('.top')).paddingTop") == "0px"  # no notch here
        assert page.js("document.querySelector('.install-hint')") is None  # not Safari on an iPhone
        assert page.js("document.documentElement.scrollWidth <= 390") is True
        shot = base64.b64decode(page.call("Page.captureScreenshot", {"format": "png"})["data"])
        assert shot.startswith(b"\x89PNG") and len(shot) > 5000
        (tmp_path / "standalone-390.png").write_bytes(shot)

        # The server goes away (private network off): the app still opens and says so in plain words.
        stop()
        page.call("Page.reload")
        text = page.wait(
            "document.querySelector('.page-message-title') && document.querySelector('.page-message').innerText",
            "the cannot-be-reached message",
        )
        assert "Your dashboards cannot be reached right now." in text
        assert "Open the Tailscale app" in text and "Try again" in text
