"""The server's routes for the iPhone app's sign-in (``POST /api/app/grant``, ``POST /api/app/token``), run through
the security middleware, and what an app session may do; the route table and the Content-Security-Policy.

Phones design 5.2: a fresh browser sign-in (at most 120 seconds old, by a passkey, the password or a recovery code)
grants a one-time code and ends itself; the app trades the code and its PKCE verifier for a view-only session set
with exactly the cookie a browser sign-in gets. An ``app`` session is refused, at any age, by every route that needs
a recent sign-in. The token route needs no session, but the same-origin rule of every POST still holds.
"""

from __future__ import annotations

import hashlib
import json
import warnings
from http.cookies import SimpleCookie

import pytest
from argon2 import PasswordHasher, Type

from easyui import applink, auth, security, server
from easyui.webauthn import b64url_encode

warnings.filterwarnings("ignore", message=".*httpx.*", category=DeprecationWarning)
with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from starlette.testclient import TestClient

PW = "correct horse battery staple"
NAME = "box.example.ts.net"
SITE = f"https://{NAME}"
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"  # RFC 7636 appendix B
CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
STATE = "af0ifjsldkj-state-0001"

# Every route of the server: method and path, in the order Starlette tries them (GET routes also answer HEAD).
GOLDEN_ROUTES = [
    "GET /api/session",
    "POST /api/login",
    "POST /api/logout",
    "GET /api/dashboards",
    "GET /api/dashboards/{slug}",
    "POST /api/query",
    "GET /api/rev",
    "GET /api/styles",
    "GET /api/signin",
    "POST /api/signin/password",
    "POST /api/passkeys/options",
    "POST /api/passkeys/login",
    "POST /api/passkeys/register",
    "POST /api/passkeys/remove",
    "POST /api/recovery-codes",
    "POST /api/recovery",
    "POST /api/sessions/remove",
    "POST /api/app/grant",
    "POST /api/app/token",
    "GET /",
    "GET /assets/{path:path}",
    "GET /ui/{path:path}",
    "GET /manifest.webmanifest",
    "GET /app-icon-180.png",
    "GET /app-icon-192.png",
    "GET /app-icon-512.png",
    "GET /app-icon-maskable-512.png",
    "GET /sw.js",
    "GET /{path:path}",
]

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
    "font-src 'self'; manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)


@pytest.fixture(autouse=True)
def fast_hash(monkeypatch):
    monkeypatch.setattr(auth, "_hasher", PasswordHasher(time_cost=1, memory_cost=8, parallelism=1, hash_len=16,
                                                        salt_len=16, type=Type.ID))


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


class Source:
    """Published dashboards (names only; nothing here is read by the sign-in routes)."""

    def list(self):
        return [{"slug": "overview", "title": "Overview", "description": "", "menu": True}]

    def rev(self):
        return "r1"


class Env:
    def __init__(self, cfg, web_dir):
        self.cfg = cfg
        self.clock, self.mono = Clock(1_800_000_000.0), Clock(1000.0)
        self.app = server.create_app(cfg, server.ServerSettings(origins=(SITE,), web_dir=web_dir), source=Source(),
                                     clock=self.clock, monotonic=self.mono)

    def client(self, base=SITE):
        return TestClient(self.app, base_url=base, client=("127.0.0.1", 50000))

    @property
    def state(self) -> server.ServerState:
        return self.app.easyui


@pytest.fixture
def env(built_app, tmp_path):
    cfg = built_app.config()
    auth.set_password(cfg.state.auth, PW)
    web = tmp_path / "web"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("<!doctype html><title>x</title>")
    (web / "assets" / "app.js").write_text("console.log(1);\n")
    return Env(cfg, web)


def post(c, path, body=None, *, origin=SITE, headers=None):
    h = {"origin": origin} if origin else {}
    h.update(headers or {})
    return c.post(path, content=json.dumps(body if body is not None else {}),
                  headers={"content-type": "application/json", **h})


def login(c):
    r = post(c, "/api/login", {"password": PW})
    assert r.status_code == 200, r.text
    return r


def grant(c, challenge=CHALLENGE, state=STATE):
    return post(c, "/api/app/grant", {"challenge": challenge, "state": state, "client": "ios"})


def code_of(redirect: str) -> str:
    assert redirect.startswith(applink.REDIRECT + "?")
    parts = dict(p.split("=", 1) for p in redirect.split("?", 1)[1].split("&"))
    assert parts["state"] == STATE
    return parts["code"]


def session_cookie(resp) -> SimpleCookie:
    """The session cookie a response sets (``__Host-easyui-<app>`` over https)."""
    name = server.cookie_names("demo", True)[0]
    lines = [v for k, v in resp.headers.multi_items() if k == "set-cookie" and v.startswith(name + "=")]
    assert len(lines) == 1, resp.headers.get_list("set-cookie")
    jar = SimpleCookie()
    jar.load(lines[0])
    return jar


def cookie_attributes(resp) -> dict:
    jar = session_cookie(resp)
    morsel = next(iter(jar.values()))
    return {"name": morsel.key, **{k: morsel[k] for k in ("path", "max-age", "secure", "httponly", "samesite")}}


def app_client(env) -> tuple[TestClient, object]:
    """A client holding an app session made through grant and token, as the iPhone app holds it."""
    browser = env.client()
    login(browser)
    code = code_of(grant(browser).json()["redirect"])
    app = env.client()
    r = post(app, "/api/app/token", {"code": code, "verifier": VERIFIER})
    assert r.status_code == 200, r.text
    return app, r


# ---------------------------------------------------------------- the route table and the CSP


def _routes(app) -> list[str]:
    from starlette.routing import Mount, Route

    out = []

    def walk(routes, prefix=""):
        for r in routes:
            if isinstance(r, Mount):
                walk(r.routes, prefix + r.path)
            elif isinstance(r, Route):
                methods = sorted(m for m in r.methods if m != "HEAD")
                out.extend(f"{m} {prefix}{r.path}" for m in methods)

    walk(app.app.routes)
    return out


def test_the_route_table_equals_the_golden_list(env):
    assert _routes(env.app) == GOLDEN_ROUTES


def test_the_content_security_policy_is_unchanged(env):
    assert security.CSP == CSP
    c = env.client()
    for r in (c.get("/"), c.get("/api/session"), c.get("/app-sign-in?challenge=x&state=y&client=ios"),
              post(c, "/api/app/token", {})):
        assert r.headers["content-security-policy"] == CSP


# ---------------------------------------------------------------- the whole sign-in, through the middleware


def test_the_app_sign_in_page_is_the_page_without_a_session_or_cookie(env):
    r = env.client().get(f"/app-sign-in?challenge={CHALLENGE}&state={STATE}&client=ios")
    assert r.status_code == 200 and r.text.startswith("<!doctype html>")
    assert "set-cookie" not in r.headers


def test_grant_then_token_gives_a_view_only_app_session(env):
    browser = env.client()
    signed_in = login(browser)
    g = grant(browser)
    assert g.status_code == 200, g.text
    assert set(g.json()) == {"redirect"}
    code = code_of(g.json()["redirect"])
    # The granting session ended (it lived only in the app's sheet), and its cookie is cleared.
    cleared = cookie_attributes(g)
    assert cleared["max-age"] == "0"
    assert browser.get("/api/rev").status_code == 401
    assert env.state.sessions.list() == []
    assert len(env.state.app_codes) == 1

    app = env.client()
    t = post(app, "/api/app/token", {"code": code, "verifier": VERIFIER})
    assert t.status_code == 200, t.text
    assert t.json() == {"max_age": env.state.sessions.max_age(), "app": env.cfg.public()}
    secret = next(iter(session_cookie(t).values())).value
    assert secret and secret not in t.text                      # the secret is only in the cookie
    # Exactly the cookie a browser sign-in gets: same name, path, lifetime and flags.
    assert cookie_attributes(t) == cookie_attributes(signed_in)
    assert cookie_attributes(t)["name"].startswith("__Host-")
    assert cookie_attributes(t)["secure"] and cookie_attributes(t)["httponly"]
    assert cookie_attributes(t)["samesite"].lower() == "strict"
    listed = env.state.sessions.list()
    assert [(s["how"], s["device"]) for s in listed] == [("app", "iPhone app")]
    assert len(env.state.app_codes) == 0

    # The app reads the dashboards.
    assert app.get("/api/dashboards").status_code == 200
    assert app.get("/api/rev").json()["rev"] == "r1"


def test_the_token_counts_as_use(env):
    browser = env.client()
    login(browser)
    code = code_of(grant(browser).json()["redirect"])
    env.mono.advance(30)
    before = env.state.activity.last
    assert post(env.client(), "/api/app/token", {"code": code, "verifier": VERIFIER}).status_code == 200
    assert env.state.activity.last > before


def test_a_code_works_once(env):
    browser = env.client()
    login(browser)
    code = code_of(grant(browser).json()["redirect"])
    assert post(env.client(), "/api/app/token", {"code": code, "verifier": VERIFIER}).status_code == 200
    again = post(env.client(), "/api/app/token", {"code": code, "verifier": VERIFIER})
    assert again.status_code == 400 and again.json()["error"]["code"] == "bad_code"
    assert "set-cookie" not in again.headers


def test_a_wrong_verifier_is_refused_and_burns_the_code(env):
    browser = env.client()
    login(browser)
    code = code_of(grant(browser).json()["redirect"])
    wrong = post(env.client(), "/api/app/token", {"code": code, "verifier": "x" * 43})
    assert wrong.status_code == 400 and wrong.json()["error"]["code"] == "bad_verifier"
    assert "set-cookie" not in wrong.headers
    right = post(env.client(), "/api/app/token", {"code": code, "verifier": VERIFIER})
    assert right.json()["error"]["code"] == "bad_code"
    assert env.state.sessions.list() == []


def test_an_expired_code_is_refused(env):
    browser = env.client()
    login(browser)
    code = code_of(grant(browser).json()["redirect"])
    env.mono.advance(applink.CODE_SECONDS)
    r = post(env.client(), "/api/app/token", {"code": code, "verifier": VERIFIER})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_code"


def test_token_with_an_empty_body_is_refused_without_a_cookie(env):
    r = post(env.client(), "/api/app/token", {})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_code"
    assert "set-cookie" not in r.headers
    assert r.json()["error"]["hint"] == "Sign in again from the app."


@pytest.mark.parametrize("origin", ["https://evil.example.net", "null", None])
def test_token_without_the_right_origin_is_refused_by_the_middleware(env, origin):
    browser = env.client()
    login(browser)
    code = code_of(grant(browser).json()["redirect"])
    r = post(env.client(), "/api/app/token", {"code": code, "verifier": VERIFIER}, origin=origin,
             headers={} if origin else {"sec-fetch-site": "cross-site"})
    assert r.status_code == 403 and "set-cookie" not in r.headers
    assert len(env.state.app_codes) == 1                       # refused before the route ran
    ok = post(env.client(), "/api/app/token", {"code": code, "verifier": VERIFIER})
    assert ok.status_code == 200


def test_token_needs_a_json_body(env):
    r = env.client().post("/api/app/token", content="code=x&verifier=y",
                          headers={"origin": SITE, "content-type": "application/x-www-form-urlencoded"})
    assert r.status_code == 415 and "set-cookie" not in r.headers


def test_token_refuses_unknown_fields(env):
    r = post(env.client(), "/api/app/token", {"code": "x", "verifier": "y", "session": "z"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"


# ---------------------------------------------------------------- who may grant


def test_grant_needs_a_session(env):
    r = grant(env.client())
    assert r.status_code == 401 and len(env.state.app_codes) == 0


def test_grant_needs_a_sign_in_at_most_120_seconds_old(env):
    browser = env.client()
    login(browser)
    env.clock.advance(applink.GRANT_WITHIN + 1)
    r = grant(browser)
    assert r.status_code == 403 and r.json()["error"]["code"] == "sign_in_again"
    assert len(env.state.app_codes) == 0
    assert browser.get("/api/dashboards").status_code == 200   # the session was not ended


def test_grant_refuses_a_malformed_link(env):
    browser = env.client()
    login(browser)
    r = grant(browser, challenge="short")
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_link"
    r = grant(browser, state="no spaces allowed here")
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_link"
    assert len(env.state.app_codes) == 0


def test_grant_needs_the_right_origin(env):
    browser = env.client()
    login(browser)
    r = post(browser, "/api/app/grant", {"challenge": CHALLENGE, "state": STATE, "client": "ios"},
             origin="https://evil.example.net")
    assert r.status_code == 403 and len(env.state.app_codes) == 0


def test_an_app_session_cannot_grant(env):
    app, _ = app_client(env)
    r = grant(app)
    assert r.status_code == 403 and r.json()["error"]["code"] == "sign_in_again"


# ---------------------------------------------------------------- an app session is view only


@pytest.mark.parametrize("path, body", [
    ("/api/passkeys/options", {"purpose": "register"}),
    ("/api/passkeys/options", {"purpose": "confirm"}),
    ("/api/passkeys/register", {"credential": {}, "name": "x"}),
    ("/api/passkeys/remove", {"id": "x"}),
    ("/api/signin/password", {"on": False}),
    ("/api/recovery-codes", {}),
    ("/api/sessions/remove", {"id": "0123456789abcdef"}),
])
def test_an_app_session_is_refused_wherever_a_recent_sign_in_is_needed_at_age_0(env, path, body):
    app, _ = app_client(env)
    r = post(app, path, body)
    assert r.status_code == 403, r.text
    err = r.json()["error"]
    assert err["code"] == "sign_in_again" and err["hint"] == applink.VIEW_ONLY_HINT


def test_a_browser_session_still_passes_the_recent_check(env):
    browser = env.client()
    login(browser)
    r = post(browser, "/api/recovery-codes", {})
    assert r.status_code == 200 and len(r.json()["codes"]) == 10


def test_an_app_session_signs_itself_out(env):
    app, _ = app_client(env)
    r = post(app, "/api/logout", {})
    assert r.status_code == 200 and r.json() == {"signed_in": False}
    assert env.state.sessions.list() == []
    assert app.get("/api/dashboards").status_code == 401


def test_a_third_app_session_ends_the_oldest(env):
    first, _ = app_client(env)
    env.clock.advance(1)
    app_client(env)
    env.clock.advance(1)
    app_client(env)
    assert [s["how"] for s in env.state.sessions.list()] == ["app", "app"]
    assert first.get("/api/dashboards").status_code == 401


def test_codes_live_only_in_this_process(env, tmp_path):
    """A server restart forgets pending codes: the app then asks to sign in again."""
    browser = env.client()
    login(browser)
    code = code_of(grant(browser).json()["redirect"])
    restarted = Env(env.cfg, tmp_path / "web")
    r = post(restarted.client(), "/api/app/token", {"code": code, "verifier": VERIFIER})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_code"


def test_the_challenge_in_the_test_is_the_verifiers(env):
    assert b64url_encode(hashlib.sha256(VERIFIER.encode()).digest()) == CHALLENGE


# ---------------------------------------------------------------- the commands: live and ios


def test_live_and_ios_are_command_modules():
    from easyui import cli

    assert cli.COMMAND_MODULES[-2:] == ("easyui.live", "easyui.ios")
    assert set(cli.PLANNED_COMMANDS["easyui.live"]) == {"live"}
    assert set(cli.PLANNED_COMMANDS["easyui.ios"]) == {"ios"}
    parser, problems = cli.build_parser()
    commands = parser._subparsers._group_actions[0].choices
    assert "live" in commands and "ios" in commands
    assert not [p for p in problems if p.startswith("easyui.ios:")]   # ios is part of easy-ui


def test_a_module_listed_twice_is_registered_once(monkeypatch):
    from easyui import cli

    monkeypatch.setattr(cli, "COMMAND_MODULES", (*cli.COMMAND_MODULES, "easyui.ios", "easyui.sessionscli"))
    parser, _ = cli.build_parser()
    assert "ios" in parser._subparsers._group_actions[0].choices


def test_a_missing_live_module_leaves_a_command_that_says_so(monkeypatch):
    import importlib

    from conftest import run_cli_json

    from easyui import cli

    real = importlib.import_module

    def without_live(name, *a, **k):
        if name == "easyui.live":
            raise ImportError("No module named 'easyui.live'")
        return real(name, *a, **k)

    monkeypatch.setattr(cli.importlib, "import_module", without_live)
    code, out = run_cli_json("live", "status")
    assert code != 0 and "live" in json.dumps(out)
