"""The iPhone app's sign-in in a real (headless) Chromium (phones 5.2 step 2, 6.5).

``/app-sign-in`` is what the app opens in its own sign-in window: the sign-in screen always comes first (even when
this browser is signed in already), then "Let the iPhone app show ... on this phone?" with Allow and Cancel.
Allow sends the app's challenge to ``/api/app/grant`` and goes back to the app with the one-time code; the code
then trades, with the app's PKCE verifier, for the app's view-only session at ``/api/app/token``. Inside the app
(``dataset.embed = "ios"``, set by the app before the page's scripts) the sign-in screen is one button that opens
that window, and the Sign-in settings link opens Safari. The browser cannot follow the ``easyui-shell`` address
(no app is registered for it here), so the test reads it from the page's Back to the app link.

Skipped without a Chromium-based browser or ``openssl`` (the server runs over https, as in ``test_pwa_browser``).
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from test_pwa_browser import BROWSER, OPENSSL, PW, _browser, _serving, fast_hash  # noqa: F401 - fixture used by name

from easyui import auth, publish

pytestmark = pytest.mark.skipif(not (BROWSER and OPENSSL), reason="needs a Chromium-based browser and openssl")

TEXT = "document.body.innerText"
# What the app's user script does at document start (WebKit runs it once the root element exists).
EMBED = """(() => {
  const mark = () => { document.documentElement.dataset.embed = "ios"; };
  if (document.documentElement) mark();
  else new MutationObserver((_, o) => { if (document.documentElement) { mark(); o.disconnect(); } })
    .observe(document, { childList: true });
})();"""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _pkce() -> tuple[str, str, str]:
    verifier = _b64(secrets.token_bytes(32))
    return verifier, _b64(hashlib.sha256(verifier.encode()).digest()), _b64(secrets.token_bytes(16))


def _post(page, path: str, body: dict) -> list:
    return page.js(f"""fetch({json.dumps(path)}, {{method: "POST", headers: {{"Content-Type": "application/json",
        "X-Requested-With": "easy-ui"}}, body: JSON.stringify({json.dumps(body)})}})
        .then(async (r) => [r.status, await r.json().catch(() => null)])""")


def _signed_in(page) -> bool:
    return page.js("fetch('api/session').then((r) => r.json()).then((j) => j.signed_in)")


def _type_password(page) -> None:
    page.wait("document.querySelector('.input-password') !== null", "the password field")
    page.js(f"""(() => {{ const i = document.querySelector('.input-password'); i.value = {json.dumps(PW)};
        document.querySelector('.signin-form').requestSubmit(); }})()""")


def _press(page, text: str) -> None:
    page.js(f"[...document.querySelectorAll('button')].find((b) => b.textContent === {json.dumps(text)}).click()")


@pytest.fixture
def served(built_app, tmp_path):
    cfg = built_app.config()
    publish.publish(cfg)
    auth.set_password(cfg.state.auth, PW)
    with _serving(cfg, tmp_path) as (origin, _stop):
        yield cfg, origin


def test_app_sign_in_window_allow_and_cancel(served):
    cfg, origin = served
    verifier, challenge, state = _pkce()
    link = f"{origin}/app-sign-in?challenge={challenge}&state={state}&client=ios"
    with _browser() as page:
        # This browser is signed in already: the window still asks for a sign-in first.
        page.call("Page.navigate", {"url": origin + "/"})
        page.wait("document.querySelector('.signin') !== null", "the sign-in page")
        assert _post(page, "api/login", {"password": PW})[0] == 200
        assert _signed_in(page) is True
        page.call("Page.navigate", {"url": link})
        page.wait("document.querySelector('.input-password') !== null", "the sign-in screen")
        assert "Sign in to let the iPhone app show your dashboards." in page.js(TEXT)
        assert page.js("document.querySelector('.top, .live-marker')") is None
        _type_password(page)
        page.wait("document.body.innerText.includes('Let the iPhone app show')", "the question")
        text = page.js(TEXT)
        assert (f"Let the iPhone app show {cfg.title} on this phone? It stays signed in for up to 30 days, and you can "
                "remove it any time under Sign-in.") in text
        assert page.js("[...document.querySelectorAll('button')].map((b) => b.textContent)") == ["Allow", "Cancel"]

        _press(page, "Allow")
        page.wait("document.body.innerText.includes('Going back to the app')", "the way back to the app")
        back = page.js("document.querySelector('a.signin-app-link').getAttribute('href')")
        parts = urlsplit(back)
        assert (parts.scheme, parts.netloc) == ("easyui-shell", "signed-in")
        query = parse_qs(parts.query)
        assert query["state"] == [state] and len(query["code"][0]) == 43
        # The sign-in made for the app ended with the grant.
        assert _signed_in(page) is False

        # The app trades the code and its verifier for its own view-only session.
        status, answer = _post(page, "api/app/token", {"code": query["code"][0], "verifier": verifier})
        assert status == 200, answer
        assert answer["max_age"] > 0 and answer["app"]["title"] == cfg.title
        assert "code" not in json.dumps(answer)
        assert _signed_in(page) is True
        sessions = page.js("fetch('api/signin').then((r) => r.json()).then((j) => j.sessions)")
        assert [s["how"] for s in sessions if s["current"]] == ["app"]
        assert _post(page, "api/logout", {})[0] == 200

        # Cancel: nothing is shared, and the sign-in made in the window ends.
        _, challenge2, state2 = _pkce()
        page.call("Page.navigate", {"url": f"{origin}/app-sign-in?challenge={challenge2}&state={state2}&client=ios"})
        _type_password(page)
        page.wait("document.body.innerText.includes('Let the iPhone app show')", "the question again")
        assert _signed_in(page) is True
        _press(page, "Cancel")
        page.wait("document.body.innerText.includes('Nothing was shared')", "the cancelled page")
        assert "The iPhone app was not let in. You can close this window." in page.js(TEXT)
        assert _signed_in(page) is False

        # A link that is not complete: no sign-in at all.
        page.call("Page.navigate", {"url": f"{origin}/app-sign-in?challenge=short&state={state}&client=ios"})
        page.wait("document.body.innerText.includes('This link is not complete.')", "the incomplete-link page")
        assert "Start again from the app." in page.js(TEXT)
        assert page.js("document.querySelector('input')") is None


def test_the_page_inside_the_app(served):
    cfg, origin = served
    with _browser() as page:
        # The app marks its page before any of the page's scripts run (here as soon as the root element exists).
        page.call("Page.addScriptToEvaluateOnNewDocument", {"source": EMBED})
        page.call("Page.navigate", {"url": origin + "/"})
        page.wait("document.querySelector('.signin') !== null", "the sign-in page")
        # One button that asks the app for its sign-in window; nothing to type, no passkey in the page.
        links = page.js("[...document.querySelectorAll('.signin a')].map((a) => [a.getAttribute('href'), a.textContent])")
        assert links == [["easyui-shell://sign-in", "Sign in"]]
        assert page.js("document.querySelectorAll('.signin input, .signin button').length") == 0

        # Signed in (as the app's session would be): the dashboards, Sign out in the app, Sign-in opens Safari.
        assert _post(page, "api/login", {"password": PW})[0] == 200
        page.call("Page.reload")
        page.wait("document.body.dataset.loaded !== undefined", "the first dashboard")
        settings = page.js("""(() => { const a = document.querySelector('.settings-link');
            return [a.getAttribute('href'), a.target, a.rel, a.getAttribute('aria-label')]; })()""")
        assert settings[0] == origin + "/#/sign-in" and settings[1] == "_blank" and "noopener" in settings[2]
        assert settings[3].endswith("(opens in Safari)")
        assert page.js("document.querySelector('.signout').textContent") == "Sign out"

        # The sign-in settings, reached in the app, change nothing and point to Safari.
        page.js("location.hash = '#/sign-in'")
        page.wait("document.querySelector('.settings .note') !== null", "the sign-in settings")
        text = page.js("document.querySelector('.settings').innerText")
        assert "The iPhone app shows your dashboards, but cannot change how you sign in." in text
        assert page.js("[...document.querySelectorAll('.settings button')].every((b) => b.disabled)") is True
        assert page.js("document.querySelector('.settings .note a').getAttribute('href')") == origin + "/#/sign-in"
