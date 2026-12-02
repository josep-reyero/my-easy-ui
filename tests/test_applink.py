"""App sign-in (``easyui.applink``): the one-time code from a fresh browser sign-in to the iPhone app, PKCE S256,
single use, short life, view-only app sessions, at most two of them."""

from __future__ import annotations

import hashlib
import json
import re

import pytest
from argon2 import PasswordHasher, Type
from softauthn import SoftAuthenticator

from easyui import applink, auth, passkeys, webauthn
from easyui.errors import NotAllowed, UsageError
from easyui.sessions import DEVICE_APP, SessionStore
from easyui.webauthn import b64url_encode

ORIGIN = "http://localhost:8765"
RP = "localhost"
PW = "correct horse battery staple"
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"  # RFC 7636 appendix B
CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
STATE = "af0ifjsldkjAbCdE"


class Clock:
    def __init__(self, t: float = 1_800_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


@pytest.fixture(autouse=True)
def fast_hash(monkeypatch):
    monkeypatch.setattr(auth, "_hasher", PasswordHasher(time_cost=1, memory_cost=8, parallelism=1, hash_len=16, salt_len=16, type=Type.ID))


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    return SessionStore(tmp_path / "auth", clock=clock)


@pytest.fixture
def pending(clock):
    return applink.PendingCodes(clock)


def browser_session(store, how="passkey"):
    secret, session = store.create(device="0123456789abcdef", how=how)
    return secret, session


def parse_redirect(redirect: str) -> tuple[str, str]:
    m = re.fullmatch(r"easyui-shell://signed-in\?code=([A-Za-z0-9_-]{43})&state=([A-Za-z0-9_-]+)", redirect)
    assert m, redirect
    return m.group(1), m.group(2)


def new_pair() -> tuple[str, str]:
    import secrets

    verifier = b64url_encode(secrets.token_bytes(32))
    return verifier, applink.s256(verifier)


# ---------------------------------------------------------------- PKCE


def test_rfc7636_appendix_b_vector():
    assert applink.s256(VERIFIER) == CHALLENGE
    assert applink.check_challenge(CHALLENGE) == CHALLENGE


# ---------------------------------------------------------------- the whole flow, from a real passkey sign-in


def passkey_sign_in(tmp_path, store, clock) -> auth.SignIn:
    a = SoftAuthenticator()
    challenge = b"c" * 40
    reg = webauthn.verify_registration(
        a.register({"publicKey": {"challenge": b64url_encode(challenge), "rp": {"id": RP}, "user": {"id": b64url_encode(b"u" * 16)}}}, ORIGIN),
        challenge=challenge, origins=frozenset({ORIGIN}), rp_id=RP,
    )
    challenge = b"d" * 40
    webauthn.verify_assertion(
        a.login({"publicKey": {"challenge": b64url_encode(challenge), "rpId": RP}}, ORIGIN),
        challenge=challenge, origins={ORIGIN}, rp_id=RP,
        public_key=reg.public_key, alg=reg.alg, stored_sign_count=reg.sign_count, user_id=b"u" * 16,
    )
    return auth.Authenticator(tmp_path / "auth", store, clock).sign_in_passkey()


def test_full_flow_from_a_passkey_sign_in(tmp_path, store, pending, clock):
    signed = passkey_sign_in(tmp_path, store, clock)
    assert signed.session.how == "passkey"
    verifier, challenge = new_pair()
    clock.advance(30)

    g = applink.grant(pending, store, signed.session, challenge, STATE, "ios")
    code, state = parse_redirect(g.redirect)
    assert state == STATE and g.answer() == {"redirect": g.redirect}
    assert store.get(signed.session_secret) is None  # the granting session ended
    assert len(pending) == 1

    clock.advance(10)
    result = applink.exchange(pending, store, code, verifier)
    assert (result.session.how, result.session.device) == ("app", DEVICE_APP)
    assert store.get(result.secret) is not None
    assert result.max_age == store.max_age() == 30 * 24 * 3600
    listed = store.list()
    assert [(s["how"], s["device"]) for s in listed] == [("app", "iPhone app")]
    assert listed[0]["id"] == result.session.id
    assert len(pending) == 0


@pytest.mark.parametrize("how", ["password", "recovery"])
def test_password_and_recovery_sign_ins_can_grant(tmp_path, store, pending, clock, how):
    if how == "password":
        auth.set_password(tmp_path / "auth", PW, clock=clock)
        signed = auth.Authenticator(tmp_path / "auth", store, clock).sign_in(PW)
    else:
        codes = passkeys.RecoveryCodes(tmp_path / "auth", clock).make()
        signed = auth.Authenticator(tmp_path / "auth", store, clock).sign_in_recovery(codes[0])
    assert signed.session.how == how
    verifier, challenge = new_pair()
    code, _ = parse_redirect(applink.grant(pending, store, signed.session, challenge, STATE, "ios").redirect)
    assert applink.exchange(pending, store, code, verifier).session.how == "app"


def test_the_answer_body_holds_no_secret(store, pending):
    _, s = browser_session(store)
    verifier, challenge = new_pair()
    code, _ = parse_redirect(applink.grant(pending, store, s, challenge, STATE, "ios").redirect)
    result = applink.exchange(pending, store, code, verifier)
    app = {"name": "demo", "title": "Demo dashboards", "accent": "#2f6fdf"}
    body = result.answer(app)
    assert body == {"max_age": 2592000, "app": app}
    text = json.dumps(body)
    assert result.secret not in text and code not in text and verifier not in text


def test_the_redirect_is_a_server_constant(store, pending):
    _, s = browser_session(store)
    g = applink.grant(pending, store, s, CHALLENGE, "x" * 64, "ios")
    assert g.redirect.startswith(applink.REDIRECT + "?code=")
    assert applink.REDIRECT == "easyui-shell://signed-in"


# ---------------------------------------------------------------- who may grant


@pytest.mark.parametrize("how", ["app", "preview", None, "something"])
def test_only_a_passkey_password_or_recovery_sign_in_grants(store, pending, how):
    secret, s = browser_session(store, how=how)
    with pytest.raises(NotAllowed) as e:
        applink.grant(pending, store, s, CHALLENGE, STATE, "ios")
    assert e.value.code == "sign_in_again" and e.value.http_status == 403
    assert len(pending) == 0 and store.get(secret) is not None


def test_grant_needs_a_sign_in_at_most_120_seconds_old(store, pending, clock):
    secret, s = browser_session(store)
    clock.advance(120)
    applink.grant(pending, store, s, CHALLENGE, STATE, "ios")
    secret, s = browser_session(store)
    clock.advance(121)
    with pytest.raises(NotAllowed) as e:
        applink.grant(pending, store, s, CHALLENGE, STATE, "ios")
    assert e.value.code == "sign_in_again"
    assert store.get(secret) is not None and len(pending) == 0


def test_grant_ends_only_the_granting_session(store, pending):
    other_secret, _ = browser_session(store)
    secret, s = browser_session(store)
    applink.grant(pending, store, s, CHALLENGE, STATE, "ios")
    assert store.get(secret) is None
    assert store.get(other_secret) is not None


@pytest.mark.parametrize(
    "challenge, state, client",
    [
        (CHALLENGE[:-1], STATE, "ios"),  # 42 characters
        (CHALLENGE + "A", STATE, "ios"),  # 44
        (CHALLENGE[:-1] + "+", STATE, "ios"),  # not base64url
        (CHALLENGE[:-1] + "N", STATE, "ios"),  # not the one spelling of 32 bytes
        (None, STATE, "ios"),
        (43, STATE, "ios"),
        (CHALLENGE, "short", "ios"),  # under 16
        (CHALLENGE, "x" * 65, "ios"),  # over 64
        (CHALLENGE, "abcdefghijklmnop&x=1", "ios"),  # would change the redirect
        (CHALLENGE, "abcdefghijklmnop#", "ios"),
        (CHALLENGE, None, "ios"),
        (CHALLENGE, STATE, "android"),
        (CHALLENGE, STATE, None),
    ],
)
def test_a_malformed_link_is_refused_and_nothing_changes(store, pending, challenge, state, client):
    secret, s = browser_session(store)
    with pytest.raises(UsageError) as e:
        applink.grant(pending, store, s, challenge, state, client)
    assert e.value.code == "bad_link" and e.value.http_status == 400
    assert e.value.hint == "Start again from the app."
    assert len(pending) == 0 and store.get(secret) is not None


# ---------------------------------------------------------------- the code


def granted(store, pending, challenge=CHALLENGE) -> str:
    _, s = browser_session(store)
    return parse_redirect(applink.grant(pending, store, s, challenge, STATE, "ios").redirect)[0]


def bad_code(pending, store, code, verifier=VERIFIER) -> UsageError:
    with pytest.raises(UsageError) as e:
        applink.exchange(pending, store, code, verifier)
    assert e.value.code == "bad_code" and e.value.http_status == 400
    assert e.value.hint == "Sign in again from the app."
    return e.value


def test_unknown_used_and_expired_codes_give_the_same_answer(store, pending, clock):
    unknown = bad_code(pending, store, b64url_encode(b"z" * 32))

    code = granted(store, pending)
    applink.exchange(pending, store, code, VERIFIER)
    used = bad_code(pending, store, code)

    code = granted(store, pending)
    clock.advance(60)
    expired = bad_code(pending, store, code)

    malformed = bad_code(pending, store, "not a code")
    missing = bad_code(pending, store, None)
    assert len({(x.message, x.hint) for x in (unknown, used, expired, malformed, missing)}) == 1


def test_a_code_works_just_under_60_seconds(store, pending, clock):
    code = granted(store, pending)
    clock.advance(59.9)
    assert applink.exchange(pending, store, code, VERIFIER).session.how == "app"


def test_a_wrong_verifier_burns_the_code(store, pending):
    code = granted(store, pending)
    with pytest.raises(UsageError) as e:
        applink.exchange(pending, store, code, "x" * 43)
    assert e.value.code == "bad_verifier" and e.value.hint == "Sign in again from the app."
    bad_code(pending, store, code)  # the right verifier no longer helps
    assert [s for s in store.list() if s["how"] == "app"] == []


@pytest.mark.parametrize("verifier", [None, 5, "", "x" * 42, "x" * 129, "x" * 42 + "+", "é" * 43])
def test_a_malformed_verifier_is_refused_and_burns_the_code(store, pending, verifier):
    code = granted(store, pending)
    with pytest.raises(UsageError) as e:
        applink.exchange(pending, store, code, verifier)
    assert e.value.code == "bad_verifier"
    bad_code(pending, store, code)


def test_the_verifier_is_compared_in_constant_time(store, pending, monkeypatch):
    seen = []
    real = applink.hmac.compare_digest

    def spy(a, b):
        seen.append((a, b))
        return real(a, b)

    monkeypatch.setattr(applink.hmac, "compare_digest", spy)
    applink.exchange(pending, store, granted(store, pending), VERIFIER)
    assert seen == [(CHALLENGE, CHALLENGE)]


def test_pending_codes_keep_only_a_hash(pending):
    code = pending.add(CHALLENGE)
    assert len(code) == 43 and len(webauthn.b64url_decode(code, what="code")) == 32
    stored = repr(pending._codes)
    assert code not in stored and hashlib.sha256(code.encode()).hexdigest() in stored


def test_at_most_20_codes_wait_and_the_oldest_is_dropped(pending, clock):
    codes = []
    for _ in range(21):
        codes.append(pending.add(CHALLENGE))
        clock.advance(0.1)
    assert len(pending) == 20
    assert pending.take(codes[0]) is None
    assert all(pending.take(c) == CHALLENGE for c in codes[1:])
    assert len(pending) == 0


def test_codes_are_different_each_time(pending):
    assert len({pending.add(CHALLENGE) for _ in range(50)}) == 50


def test_expired_codes_are_swept(pending, clock):
    pending.add(CHALLENGE)
    clock.advance(61)
    assert len(pending) == 0


# ---------------------------------------------------------------- app sessions


def sign_in_app(store, pending, clock) -> applink.AppSignIn:
    verifier, challenge = new_pair()
    code = granted(store, pending, challenge)
    clock.advance(1)
    return applink.exchange(pending, store, code, verifier)


def test_a_third_app_session_ends_the_oldest(store, pending, clock):
    browser_secret, _ = browser_session(store)
    first = sign_in_app(store, pending, clock)
    second = sign_in_app(store, pending, clock)
    store.get(first.secret)  # being used recently does not save the oldest
    third = sign_in_app(store, pending, clock)
    assert store.get(first.secret) is None
    assert store.get(second.secret) is not None and store.get(third.secret) is not None
    assert store.get(browser_secret) is not None
    assert sorted(s["id"] for s in store.list() if s["how"] == "app") == sorted([second.session.id, third.session.id])


def test_app_sessions_are_view_only_at_any_age(store, pending, clock):
    app = sign_in_app(store, pending, clock).session
    assert applink.is_app_session(app)
    with pytest.raises(NotAllowed) as e:
        applink.refuse_app_session(app)
    assert e.value.code == "sign_in_again" and e.value.http_status == 403
    assert e.value.hint == "Open your dashboards in Safari to change how you sign in."
    for how in ("passkey", "password", "recovery", "preview"):
        _, s = browser_session(store, how=how)
        assert not applink.is_app_session(s)
        applink.refuse_app_session(s)  # does not raise
    assert not applink.is_app_session(None)


def test_an_app_session_cannot_grant_another(store, pending, clock):
    app = sign_in_app(store, pending, clock).session
    with pytest.raises(NotAllowed):
        applink.grant(pending, store, app, CHALLENGE, STATE, "ios")


def test_app_sessions_have_the_browser_lifetimes(store, pending, clock):
    result = sign_in_app(store, pending, clock)
    clock.advance(store.idle - 1)
    assert store.get(result.secret) is not None
    clock.advance(store.idle)
    assert store.get(result.secret) is None


def test_request_fields_are_named_for_the_server():
    assert applink.GRANT_FIELDS == ("challenge", "state", "client")
    assert applink.TOKEN_FIELDS == ("code", "verifier")
