"""The server routes of the home-screen web app (manifest, icons, offline shell), the signed-in sessions in the
sign-in settings with their remove endpoint, ``serve --no-offline-shell`` and the ``sessions`` command's
registration.

The manifest, icons and worker answer without a session (phones fetch them without cookies), but only to the
configured addresses, before the catch-all page route, and without counting as use of the server.
"""

from __future__ import annotations

import dataclasses
import json
import socket
import struct
import threading
import time
import warnings
from types import SimpleNamespace

import httpx
import pytest
from argon2 import PasswordHasher, Type
from conftest import run_cli, run_cli_json, site_settings
from softauthn import SoftAuthenticator

from easyui import auth, cli, passkeys, server, sessions, webapp
from easyui.errors import UsageError
from easyui.webauthn import ES256

warnings.filterwarnings("ignore", message=".*httpx.*", category=DeprecationWarning)
with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from starlette.testclient import TestClient

PW = "correct horse battery staple"
LOCAL = "http://localhost:8765"
NAME = "box.example.ts.net"
SITE = f"https://{NAME}"
PUBLIC = ["/manifest.webmanifest", "/app-icon-180.png", "/app-icon-192.png", "/app-icon-512.png",
          "/app-icon-maskable-512.png", "/sw.js"]


@pytest.fixture(autouse=True)
def fast_hash(monkeypatch):
    monkeypatch.setattr(auth, "_hasher", PasswordHasher(time_cost=1, memory_cost=8, parallelism=1, hash_len=16,
                                                        salt_len=16, type=Type.ID))


class Clock:
    def __init__(self, t: float = 1_800_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


class Source:
    """Published dashboards whose names must never reach the public manifest, and a look with colours."""

    def __init__(self, accent: str | None = None, background: str | None = None) -> None:
        self.colors: dict = {}
        if accent:
            self.colors["accent"] = accent
        if background:
            self.colors["background"] = background

    def list(self):
        return [{"slug": "secret-weights", "title": "Private weight log", "description": "Do not show"}]

    def rev(self):
        return "r"

    def styles(self):
        return SimpleNamespace(theme=SimpleNamespace(data={"colors": dict(self.colors)}))


class Env:
    def __init__(self, cfg, web_dir):
        self.cfg, self.web_dir = cfg, web_dir
        self.clock, self.mono = Clock(), Clock(1000.0)
        self.source = Source()
        self.apps: dict = {}

    def app(self, **settings):
        key = json.dumps(settings, sort_keys=True, default=str)
        if key not in self.apps:  # one server process per configuration (challenges live in the process)
            settings.setdefault("web_dir", self.web_dir)
            self.apps[key] = server.create_app(self.cfg, server.ServerSettings(**settings), source=self.source,
                                               clock=self.clock, monotonic=self.mono)
        return self.apps[key]

    def client(self, base=LOCAL, **settings):
        if not settings:
            settings = site_settings(base, {})
        return TestClient(self.app(**settings), base_url=base, client=("127.0.0.1", 50000))


def write_web(w):
    (w / "assets").mkdir(parents=True)
    (w / "index.html").write_text("<!doctype html><title>x</title>")
    (w / "assets" / "app.js").write_text("console.log(1);\n")
    (w / "assets" / "style.css").write_text("body{}\n")
    return w


@pytest.fixture
def env(built_app, tmp_path):
    cfg = built_app.config()
    auth.set_password(cfg.state.auth, PW)
    return Env(cfg, write_web(tmp_path / "web"))


def origin_of(c):
    return str(c.base_url).rstrip("/")


def post(c, path, body=None, *, origin=None):
    return c.post(path, json=body if body is not None else {}, headers={"origin": origin or origin_of(c)})


def login_pw(c):
    r = post(c, "/api/login", {"password": PW})
    assert r.status_code == 200, r.text
    return r


def png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR"
    return struct.unpack(">II", data[16:24])


# ---------------------------------------------------------------- the manifest


def test_manifest_needs_no_session_and_names_no_dashboard(env):
    c = env.client()
    r = c.get("/manifest.webmanifest")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/manifest+json"
    assert r.headers["cache-control"] == "no-cache" and r.headers["etag"].startswith('"')
    m = r.json()
    assert m == webapp.manifest(env.cfg, env.source.styles())
    assert m["name"] == env.cfg.title and m["start_url"] == "./" and m["display"] == "standalone"
    assert [i["src"] for i in m["icons"]] == ["app-icon-192.png", "app-icon-512.png", "app-icon-maskable-512.png"]
    for secret in ("secret-weights", "Private weight log", "Do not show"):
        assert secret not in r.text
    assert "set-cookie" not in r.headers


def _accent(c, accent=None, **changes):
    """The project's [ui] accent (or title) changes (a publish of the app's settings): the public answers
    follow it."""
    st = c.app.easyui
    st.config = dataclasses.replace(st.config, **({"accent": accent} if accent else {}), **changes)


def test_the_public_files_hold_only_the_title_and_accent_and_never_read_the_published_look(env, monkeypatch):
    env.source.colors.update(background="#101820", accent="#ff00ff", text="#123456")
    read = []
    monkeypatch.setattr(env.source, "styles", lambda: read.append(1))
    c = env.client()
    m = c.get("/manifest.webmanifest").json()
    assert m["background_color"] == m["theme_color"] == webapp.DEFAULT_BACKGROUND
    assert m == webapp.manifest(SimpleNamespace(**env.cfg.public()), None)
    for path in webapp.ICONS:
        r = c.get("/" + path)
        assert r.content == webapp.icon(*webapp.ICONS[path], SimpleNamespace(**env.cfg.public()), None)
    assert read == []                                   # the published look is not public, and never read here


def test_the_manifest_is_made_once_and_kept(env, monkeypatch):
    made = []
    real = webapp.manifest
    monkeypatch.setattr(webapp, "manifest", lambda cfg, published: made.append(1) or real(cfg, published))
    c = env.client()
    for _ in range(5):
        assert c.get("/manifest.webmanifest").status_code == 200
    assert len(made) == 1
    _accent(c, title="Another title")
    assert c.get("/manifest.webmanifest").status_code == 200 and len(made) == 2


def test_public_routes_are_rate_bound_together(env):
    c = env.client()
    codes = [c.get(p).status_code for p in ["/manifest.webmanifest", "/sw.js", "/app-icon-192.png"] * 30]
    assert codes[:server.PUBLIC_BURST] == [200] * server.PUBLIC_BURST
    assert set(codes[server.PUBLIC_BURST:]) == {429}
    r = c.get("/manifest.webmanifest")
    assert r.status_code == 429 and r.headers["retry-after"] == "1"
    env.mono.advance(1.0)                                 # PUBLIC_RATE more a second
    got = [c.get("/app-icon-192.png").status_code for _ in range(int(server.PUBLIC_RATE) + 5)]
    assert got.count(200) == int(server.PUBLIC_RATE)


def test_the_page_folder_is_not_read_on_every_request(env, monkeypatch):
    walks = []
    real = server._web_fingerprint
    monkeypatch.setattr(server, "_web_fingerprint", lambda d: walks.append(1) or real(d))
    c = env.client()
    for _ in range(10):
        assert c.get("/sw.js").status_code == 200
    assert len(walks) == 1
    env.mono.advance(server.WORKER_RECHECK_SECONDS)
    assert c.get("/sw.js").status_code == 200 and len(walks) == 2


def test_manifest_survives_a_damaged_published_look(env, monkeypatch):
    from easyui.errors import EasyUIError

    def broken():
        raise EasyUIError("The published look is damaged.", hint="Publish again.")

    monkeypatch.setattr(env.source, "styles", broken)
    r = env.client().get("/manifest.webmanifest")
    assert r.status_code == 200 and r.json()["background_color"] == webapp.DEFAULT_BACKGROUND


def test_manifest_etag_gives_304(env):
    c = env.client()
    r = c.get("/manifest.webmanifest")
    again = c.get("/manifest.webmanifest", headers={"if-none-match": r.headers["etag"]})
    assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == r.headers["etag"]
    _accent(c, title="Another title")
    changed = c.get("/manifest.webmanifest", headers={"if-none-match": r.headers["etag"]})
    assert changed.status_code == 200 and changed.headers["etag"] != r.headers["etag"]


# ---------------------------------------------------------------- icons


@pytest.mark.parametrize("path, size", [("/app-icon-180.png", 180), ("/app-icon-192.png", 192),
                                        ("/app-icon-512.png", 512), ("/app-icon-maskable-512.png", 512)])
def test_each_icon_is_a_png_of_its_size(env, path, size):
    r = env.client().get(path)
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png" and r.headers["cache-control"] == "no-cache"
    assert png_size(r.content) == (size, size)
    maskable = "maskable" in path
    assert r.content == webapp.icon(size, maskable, env.cfg, env.source.styles())


@pytest.mark.parametrize("path", ["/app-icon-64.png", "/app-icon-1024.png", "/app-icon-180.png/x",
                                  "/app-icon-maskable-192.png", "/app-icon-180.PNG"])
def test_no_other_icon_size_exists(env, path):
    r = env.client().get(path)
    assert r.status_code == 404
    assert r.headers.get("content-type", "").startswith("text/plain")


def test_icons_are_kept_at_most_four_and_made_again_when_the_accent_changes(env, monkeypatch):
    made = []
    real = webapp.icon

    def counting(size, maskable, config, published):
        made.append((size, maskable))
        return real(size, maskable, config, published)

    monkeypatch.setattr(webapp, "icon", counting)
    c = env.client()
    st = c.app.easyui
    for _ in range(3):
        for path in webapp.ICONS:
            assert c.get("/" + path).status_code == 200
    assert len(made) == 4 and len(st.icons) == 4
    first = c.get("/app-icon-192.png")
    _accent(c, "#8a3ffc")
    second = c.get("/app-icon-192.png", headers={"if-none-match": first.headers["etag"]})
    assert second.status_code == 200 and second.content != first.content
    assert len(made) == 5 and len(st.icons) == 1  # the old colours' icons were dropped
    assert c.get("/app-icon-192.png", headers={"if-none-match": second.headers["etag"]}).status_code == 304


def test_icon_cache_refuses_any_other_path():
    cache = server.IconCache()
    with pytest.raises(KeyError):
        cache.get("app-icon-64.png", ("c",), lambda: b"x")
    assert len(cache) == 0


# ---------------------------------------------------------------- the offline shell


def test_service_worker_lists_the_page_code_and_nothing_signed_in(env):
    r = env.client().get("/sw.js")
    assert r.status_code == 200
    assert r.headers["content-type"] == "text/javascript; charset=utf-8" and r.headers["cache-control"] == "no-cache"
    assert r.content == webapp.service_worker(env.web_dir, True)
    assert json.dumps(["./", "assets/app.js", "assets/style.css"]) in r.text
    assert webapp.shell_version(env.web_dir) in r.text


def test_service_worker_is_made_again_when_the_page_code_changes(env):
    c = env.client()
    first = c.get("/sw.js")
    assert c.get("/sw.js", headers={"if-none-match": first.headers["etag"]}).status_code == 304
    (env.web_dir / "assets" / "app.js").write_text("console.log('a newer page');\n")
    (env.web_dir / "assets" / "theme.js").write_text("// one more file\n")
    env.mono.advance(server.WORKER_RECHECK_SECONDS)       # the folder is looked at again at most this often
    second = c.get("/sw.js", headers={"if-none-match": first.headers["etag"]})
    assert second.status_code == 200 and second.headers["etag"] != first.headers["etag"]
    assert "assets/theme.js" in second.text and webapp.shell_version(env.web_dir) in second.text


def test_offline_shell_off_serves_the_worker_that_removes_itself(env):
    assert server.ServerSettings().offline_shell is True
    r = env.client(local_port=8765, offline_shell=False).get("/sw.js")
    assert r.status_code == 200
    assert r.content == webapp.service_worker(env.web_dir, False)
    assert "unregister()" in r.text and "assets/app.js" not in r.text


# ---------------------------------------------------------------- shared rules of the public routes


@pytest.mark.parametrize("path", PUBLIC)
def test_public_routes_answer_head(env, path):
    c = env.client()
    got, head = c.get(path), c.head(path)
    assert head.status_code == 200 and head.content == b""
    assert head.headers["etag"] == got.headers["etag"]
    assert head.headers["content-type"] == got.headers["content-type"]


@pytest.mark.parametrize("path", PUBLIC)
def test_public_routes_win_over_the_catch_all(env, path):
    (env.web_dir / path.lstrip("/")).write_bytes(b"a planted file the catch-all would have served")
    r = env.client().get(path)
    assert r.status_code == 200 and b"planted" not in r.content


@pytest.mark.parametrize("path", PUBLIC)
def test_public_routes_keep_the_security_headers_and_refuse_posts(env, path):
    c = env.client()
    r = c.get(path)
    assert r.headers["content-security-policy"] and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert post(c, path).status_code == 405


@pytest.mark.parametrize("path", PUBLIC)
def test_public_routes_do_not_count_as_use(env, path):
    c = env.client()
    st = c.app.easyui
    before = st.activity.last
    env.mono.advance(60)
    assert c.get(path).status_code == 200
    assert st.activity.last == before and st.activity.idle_for() == 60


@pytest.mark.parametrize("path", PUBLIC)
def test_public_routes_answer_only_to_the_configured_address_over_tcp(env, path):
    good = env.client(base=SITE, origins=(SITE,))
    assert good.get(path).status_code == 200
    other = TestClient(env.app(origins=(SITE,)), base_url="https://evil.example.net", client=("127.0.0.1", 50000))
    r = other.get(path)
    assert r.status_code in (400, 403, 421) and "error" in r.json()


@pytest.mark.parametrize("path", PUBLIC)
def test_public_routes_check_the_forwarded_host_on_a_local_socket(env, path):
    app = env.app(origins=(SITE,), unix_socket=True)
    c = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))
    assert c.get(path, headers={"x-forwarded-host": NAME}).status_code == 200
    for bad in ("evil.example.net", f"{NAME}, evil.example.net"):
        r = c.get(path, headers={"x-forwarded-host": bad})
        assert r.status_code in (400, 403, 421), bad
        assert r.content and "error" in r.json()
    assert c.get(path).status_code in (400, 403, 421)  # no forwarded host: Host is "localhost", not configured


@pytest.fixture
def real_server(env):
    """The real server (uvicorn, easy-ui's settings) on a loopback port, as ``serve`` sets it up."""
    import uvicorn

    sock, url, kind = server.open_listener(port=0)
    settings = server.settings_for_listener(sock, kind, (), idle_seconds=0, web_dir=env.web_dir)
    app = server.create_app(env.cfg, settings, source=env.source)
    srv = uvicorn.Server(server.uvicorn_config(app, log_config=None))
    t = threading.Thread(target=srv.run, kwargs={"sockets": [sock]}, daemon=True)
    t.start()
    t0 = time.monotonic()
    while not srv.started and time.monotonic() - t0 < 10:
        time.sleep(0.02)
    port = sock.getsockname()[1]
    try:
        yield f"http://localhost:{port}"
    finally:
        srv.should_exit = True
        t.join(10)
        sock.close()


def test_head_through_the_real_server_sends_headers_and_no_body(real_server):
    with httpx.Client(base_url=real_server) as h:
        for path in PUBLIC:
            got, head = h.get(path), h.head(path)
            assert got.status_code == head.status_code == 200, path
            assert head.content == b"" and head.headers["content-length"] == str(len(got.content))
            assert head.headers["etag"] == got.headers["etag"]


# ---------------------------------------------------------------- the signed-in sessions in the sign-in settings


def test_signin_settings_list_the_sessions_and_mark_this_one(env):
    a, b = env.client(), env.client()
    login_pw(a)
    env.clock.advance(5)
    login_pw(b)
    got = a.get("/api/signin").json()["sessions"]
    assert len(got) == 2
    assert all(set(s) == {"id", "how", "device", "created", "seen", "current"} for s in got)
    assert sum(s["current"] for s in got) == 1
    mine = next(s for s in got if s["current"])
    assert mine["how"] == "password" and mine["device"] in sessions.DEVICE_LABELS
    assert {s["id"] for s in got} == {s["id"] for s in b.get("/api/signin").json()["sessions"]}
    theirs = next(s for s in b.get("/api/signin").json()["sessions"] if s["current"])
    assert theirs["id"] != mine["id"]
    # An id names a session; it is not the cookie and cannot be used as one.
    cookie = a.cookies.get("easyui-demo")
    assert cookie and all(s["id"] not in cookie for s in got)
    stranger = env.client()
    stranger.cookies.set("easyui-demo", mine["id"])
    assert stranger.get("/api/signin").status_code == 401


def test_session_remove_signs_out_another_browser(env):
    a, b = env.client(), env.client()
    login_pw(a)
    login_pw(b)
    theirs = next(s["id"] for s in b.get("/api/signin").json()["sessions"] if s["current"])
    r = post(a, "/api/sessions/remove", {"id": theirs})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["removed"] == theirs and out["signed_in"] is True
    assert [s["current"] for s in out["sessions"]] == [True]
    assert "set-cookie" not in r.headers
    assert b.get("/api/signin").status_code == 401
    assert a.get("/api/signin").status_code == 200


def test_session_remove_of_this_browser_signs_it_out(env):
    a = env.client()
    login_pw(a)
    mine = next(s["id"] for s in a.get("/api/signin").json()["sessions"] if s["current"])
    r = post(a, "/api/sessions/remove", {"id": mine})
    assert r.status_code == 200 and r.json() == {"removed": mine, "signed_in": False}
    assert "easyui-demo=" in r.headers["set-cookie"] and "Max-Age=0" in r.headers["set-cookie"]
    assert a.get("/api/session").json()["signed_in"] is False


def test_session_remove_needs_a_session_and_a_recent_sign_in(env):
    c = env.client()
    r = post(c, "/api/sessions/remove", {"id": "0" * 16})
    assert r.status_code == 401
    login_pw(c)
    other = env.client()
    login_pw(other)
    theirs = next(s["id"] for s in other.get("/api/signin").json()["sessions"] if s["current"])
    env.clock.advance(passkeys.RECENT_SIGN_IN + 1)
    r = post(c, "/api/sessions/remove", {"id": theirs})
    assert r.status_code == 403 and r.json()["error"]["code"] == "sign_in_again"
    assert other.get("/api/signin").status_code == 200  # nothing was signed out


@pytest.mark.parametrize("body, status, code", [
    ({"id": "f" * 16}, 404, "unknown_session"),
    ({"id": "not-an-id"}, 404, "unknown_session"),
    ({"id": 5}, 400, "usage"),
    ({}, 400, "usage"),
    ({"id": "x" * 65}, 400, "usage"),
    ({"id": "0" * 16, "device": "My phone"}, 400, "bad_request"),
])
def test_session_remove_refuses_unknown_or_malformed_ids(env, body, status, code):
    c = env.client()
    login_pw(c)
    r = post(c, "/api/sessions/remove", body)
    assert r.status_code == status, r.text
    err = r.json()["error"]
    assert err["code"] == code and err["message"] and err["hint"]
    assert len(c.get("/api/signin").json()["sessions"]) == 1


def test_session_remove_is_refused_from_another_site(env):
    a, b = env.client(), env.client()
    login_pw(a)
    login_pw(b)
    theirs = next(s["id"] for s in b.get("/api/signin").json()["sessions"] if s["current"])
    r = post(a, "/api/sessions/remove", {"id": theirs}, origin="https://evil.example.net")
    assert r.status_code == 403
    assert b.get("/api/signin").status_code == 200


def confirm_answer(c, a):
    opts = post(c, "/api/passkeys/options", {"purpose": "confirm"})
    assert opts.status_code == 200, opts.text
    return a.login(opts.json(), origin_of(c))


def passkey_login(c, a):
    opts = post(c, "/api/passkeys/options", {"purpose": "login"})
    r = post(c, "/api/passkeys/login", {"credential": a.login(opts.json(), origin_of(c))})
    assert r.status_code == 200, r.text


@pytest.fixture
def owner(env):
    """The owner's passkey, added at http://localhost:8765; then signed out."""
    c = env.client()
    login_pw(c)
    a = SoftAuthenticator(ES256)
    opts = post(c, "/api/passkeys/options", {"purpose": "register"})
    assert post(c, "/api/passkeys/register", {"credential": a.register(opts.json(), origin_of(c))}).status_code == 200
    post(c, "/api/logout")
    return a


def test_a_password_session_must_confirm_with_a_passkey(env, owner):
    victim = env.client()
    passkey_login(victim, owner)
    victim_id = next(s["id"] for s in victim.get("/api/signin").json()["sessions"] if s["current"])
    c = env.client()
    login_pw(c)
    assert c.get("/api/signin").json()["confirm_needed"] is True
    r = post(c, "/api/sessions/remove", {"id": victim_id})
    assert r.status_code == 403 and r.json()["error"]["code"] == "confirm_with_passkey"
    assert victim.get("/api/signin").status_code == 200
    r = post(c, "/api/sessions/remove", {"id": victim_id, "confirm": confirm_answer(c, owner)})
    assert r.status_code == 200, r.text
    assert victim.get("/api/signin").status_code == 401


def test_a_passkey_session_needs_no_confirmation(env, owner):
    other = env.client()
    login_pw(other)
    other_id = next(s["id"] for s in other.get("/api/signin").json()["sessions"] if s["current"])
    c = env.client()
    passkey_login(c, owner)
    r = post(c, "/api/sessions/remove", {"id": other_id})
    assert r.status_code == 200, r.text
    assert other.get("/api/signin").status_code == 401


def test_sessions_are_not_listed_or_removed_in_a_preview(env):
    app = server.create_app(env.cfg, server.ServerSettings(local_port=8765, web_dir=env.web_dir), source=env.source,
                            preview_token="t" * 32, clock=env.clock)
    c = TestClient(app, base_url=LOCAL, client=("127.0.0.1", 50000))
    assert c.get("/?token=" + "t" * 32, follow_redirects=False).status_code == 303
    assert c.get("/api/signin").json()["error"]["code"] == "preview"
    r = post(c, "/api/sessions/remove", {"id": "0" * 16})
    assert r.status_code == 403 and r.json()["error"]["code"] == "preview"


# ---------------------------------------------------------------- command line


def test_sessions_command_is_registered(demo_app):
    assert "easyui.sessionscli" in cli.COMMAND_MODULES and "sessions" in cli.PLANNED_COMMANDS["easyui.sessionscli"]
    parser, problems = cli.build_parser()
    assert problems == []
    code, data = run_cli_json("sessions")
    assert code == 0 and data == {"sessions": []}
    code, data = run_cli_json("sessions", "remove", "0" * 16)
    assert code == 3 and data["error"]["code"] == "unknown_session"


def test_serve_no_offline_shell_reaches_the_server_settings(demo_app, monkeypatch):
    seen = {}

    def fake_listener(**kw):
        return socket.socket(), "http://127.0.0.1:1", "tcp"

    def capture(sock, kind, origins=(), **kw):
        seen.update(kw)
        raise UsageError("stop here, the settings were seen.", hint="none")

    monkeypatch.setattr(server, "open_listener", fake_listener)
    monkeypatch.setattr(server, "settings_for_listener", capture)
    code, _out, _err = run_cli("serve", "--no-offline-shell")
    assert code == 2 and seen["offline_shell"] is False
    seen.clear()
    code, _out, _err = run_cli("serve")
    assert code == 2 and seen["offline_shell"] is True
    code, out, _err = run_cli("serve", "--help")
    assert code == 0 and "--no-offline-shell" in out


def test_listed_device_labels_come_from_the_server(env):
    # A session's label is the server's own, whatever text was stored with it.
    secret, _ = env.client().app.easyui.sessions.create(device="<b>Evil</b>", how="password")
    c = env.client()
    c.cookies.set("easyui-demo", secret)
    got = c.get("/api/signin").json()["sessions"]
    assert [s["device"] for s in got] == [sessions.DEVICE_BROWSER]
    assert "Evil" not in json.dumps(got)
