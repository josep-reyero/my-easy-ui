"""Signing the iPhone app in: a one-time code handed from a fresh browser sign-in to the app.

The flow is OAuth 2.0 for native apps (RFC 8252) with PKCE S256 (RFC 7636):

1. The app makes a ``verifier`` (32 random bytes, base64url), ``challenge =
   base64url(sha256(verifier))`` and a ``state``, and opens ``/app-sign-in?challenge=..&state=..&client=ios``
   in a throwaway system sheet. The page always asks for a sign-in there, then for Allow.
2. Allow sends ``POST /api/app/grant {"challenge", "state", "client"}``. ``grant`` requires a session
   made at most ``GRANT_WITHIN`` seconds ago by a passkey, the password or a recovery code (never an
   ``app`` or ``preview`` session), keeps ``sha256(code)``, the challenge and the time in memory
   (``PendingCodes``), ends the granting session and answers with a redirect to the app. The redirect's
   scheme and path are constants here; nothing in the request chooses them, and ``state`` is echoed only
   after its format was checked.
3. The app sends ``POST /api/app/token {"code", "verifier"}``. ``exchange`` burns the code first (any
   failure burns it too), checks ``base64url(sha256(verifier)) == challenge`` in constant time, and makes
   a session with ``how = "app"`` and ``device = "iPhone app"`` (both constants here), ending the older
   app sessions beyond ``MAX_APP_SESSIONS`` (one phone, one spare). The server answers with the same
   ``Set-Cookie`` a browser sign-in gets, plus ``AppSignIn.answer(config.public())``, which holds no
   secret.

An ``app`` session is view only: ``refuse_app_session`` (called by the server wherever a recent sign-in is
needed) refuses it whatever its age. It can read dashboards and sign itself out, nothing else.

Codes are 32 random bytes (256 bits), single use, valid ``CODE_SECONDS``, at most ``MAX_PENDING`` waiting
(the oldest is dropped). They live only in memory: a server restart forgets them and the app asks to sign
in again. Nothing here is throttled: a 256-bit single-use code cannot be guessed, and each wrong try burns
it. Wrong, used and expired codes give the same answer (``bad_code``).

Pure module: no HTTP. The routes (``/api/app/grant``, ``/api/app/token``) and the cookie are the server's.

Public API
----------
``HOW_APP``, ``DEVICE``, ``CLIENTS``, ``GRANT_FROM``, ``REDIRECT``, ``GRANT_WITHIN``, ``CODE_SECONDS``,
``MAX_PENDING``, ``MAX_APP_SESSIONS``, ``GRANT_FIELDS``, ``TOKEN_FIELDS``, ``VIEW_ONLY_HINT``
``s256(verifier) -> str``                       base64url(sha256(verifier)), no padding.
``check_challenge(value) -> str``, ``check_state(value) -> str``, ``check_client(value) -> str``
                                                the link's parts, or ``UsageError`` (400 ``bad_link``).
``PendingCodes(clock=time.monotonic, *, lifetime=CODE_SECONDS, limit=MAX_PENDING)``
    ``add(challenge) -> code``, ``take(code) -> challenge | None`` (always burns), ``len()``.
``Grant`` (frozen): ``redirect``; ``answer() -> {"redirect"}``.
``AppSignIn`` (frozen): ``secret``, ``session``, ``max_age``; ``answer(app) -> {"max_age", "app"}``.
``grant(pending, sessions, session, challenge, state, client) -> Grant``
    403 ``sign_in_again`` for a session that may not grant; 400 ``bad_link`` for a malformed link.
``exchange(pending, sessions, code, verifier) -> AppSignIn``
    400 ``bad_code`` (unknown, used or expired) or 400 ``bad_verifier``.
``is_app_session(session) -> bool``; ``refuse_app_session(session)`` raises 403 ``sign_in_again``.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from easyui.errors import NotAllowed, UsageError
from easyui.sessions import DEVICE_APP, Session, SessionStore
from easyui.webauthn import WebAuthnError, b64url_decode, b64url_encode

log = logging.getLogger("easyui.applink")

HOW_APP = "app"
DEVICE = DEVICE_APP
CLIENTS = ("ios",)
GRANT_FROM = ("passkey", "password", "recovery")
REDIRECT = "easyui-shell://signed-in"
GRANT_WITHIN = 120
CODE_SECONDS = 60
MAX_PENDING = 20
MAX_APP_SESSIONS = 2
GRANT_FIELDS = ("challenge", "state", "client")
TOKEN_FIELDS = ("code", "verifier")
VIEW_ONLY_HINT = "Open your dashboards in Safari to change how you sign in."

_CODE_BYTES = 32
_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
_STATE = re.compile(r"[A-Za-z0-9_-]{16,64}")
_CODE = re.compile(r"[A-Za-z0-9_-]{43}")
_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")  # RFC 7636 section 4.1
_AGAIN = "Sign in again from the app."


def s256(verifier: str) -> str:
    """The PKCE S256 challenge of a verifier: base64url(sha256(ascii(verifier))) without padding."""
    return b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())


def _canonical_32(value: str) -> bool:
    try:
        return len(b64url_decode(value, what="value", limit=_CODE_BYTES)) == _CODE_BYTES
    except WebAuthnError:
        return False


def _bad_link(part: str) -> UsageError:
    return UsageError(
        f"This link is not complete (its {part} is missing or not in the expected form), so the app was not "
        "signed in.",
        hint="Start again from the app.",
        code="bad_link",
    )


def check_challenge(value: Any) -> str:
    """43 base64url characters: the one spelling of 32 bytes (a SHA-256)."""
    if not isinstance(value, str) or not _CHALLENGE.fullmatch(value) or not _canonical_32(value):
        raise _bad_link("challenge")
    return value


def check_state(value: Any) -> str:
    """16 to 64 base64url characters (safe to echo into the redirect as they are)."""
    if not isinstance(value, str) or not _STATE.fullmatch(value):
        raise _bad_link("state")
    return value


def check_client(value: Any) -> str:
    if not isinstance(value, str) or value not in CLIENTS:
        raise _bad_link("client")
    return value


def _bad_code() -> UsageError:
    return UsageError(
        "That sign-in code is not known here, was used already or is too old, so the app was not signed in.",
        hint=_AGAIN,
        code="bad_code",
    )


def _bad_verifier() -> UsageError:
    return UsageError(
        "The app's proof does not match the sign-in it started, so the app was not signed in.",
        hint=_AGAIN,
        code="bad_verifier",
    )


class PendingCodes:
    """Codes waiting for the app, in memory only: ``sha256(code)`` -> (challenge, time made).

    Single use, valid ``lifetime`` seconds, at most ``limit`` kept (adding one more drops the oldest)."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        *,
        lifetime: float = CODE_SECONDS,
        limit: int = MAX_PENDING,
    ) -> None:
        self.clock = clock
        self.lifetime = float(lifetime)
        self.limit = int(limit)
        self._codes: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _key(code: str) -> str:
        return hashlib.sha256(code.encode("ascii")).hexdigest()

    def _sweep(self, now: float) -> None:
        for key in [k for k, (_, made) in self._codes.items() if not 0 <= now - made < self.lifetime]:
            del self._codes[key]

    def add(self, challenge: str) -> str:
        code = b64url_encode(secrets.token_bytes(_CODE_BYTES))
        with self._lock:
            now = self.clock()
            self._sweep(now)
            while len(self._codes) >= self.limit:
                self._codes.popitem(last=False)
            self._codes[self._key(code)] = (challenge, now)
        return code

    def take(self, code: Any) -> str | None:
        """The challenge a live code was made for, or None; the code is gone either way."""
        if not isinstance(code, str) or not _CODE.fullmatch(code):
            return None
        with self._lock:
            entry = self._codes.pop(self._key(code), None)
            now = self.clock()
            self._sweep(now)
        if entry is None:
            return None
        challenge, made = entry
        return challenge if 0 <= now - made < self.lifetime else None

    def __len__(self) -> int:
        with self._lock:
            self._sweep(self.clock())
            return len(self._codes)


@dataclass(frozen=True)
class Grant:
    redirect: str

    def answer(self) -> dict[str, Any]:
        return {"redirect": self.redirect}


@dataclass(frozen=True)
class AppSignIn:
    secret: str
    session: Session
    max_age: int

    def answer(self, app: dict[str, Any]) -> dict[str, Any]:
        """The token answer's body (the secret goes only into the cookie, never here)."""
        return {"max_age": self.max_age, "app": dict(app)}


def is_app_session(session: Session | None) -> bool:
    return session is not None and session.how == HOW_APP


def refuse_app_session(session: Session) -> None:
    """App sessions are view only: refused, at any age, wherever a recent sign-in is required."""
    if is_app_session(session):
        raise NotAllowed(
            "The iPhone app can show the dashboards, but cannot change how you sign in.",
            hint=VIEW_ONLY_HINT,
            code="sign_in_again",
        )


def grant(
    pending: PendingCodes,
    sessions: SessionStore,
    session: Session,
    challenge: Any,
    state: Any,
    client: Any,
) -> Grant:
    """Hand a fresh sign-in to the app: a one-time code bound to ``challenge``, and the redirect carrying it.

    ``session`` must have been made at most ``GRANT_WITHIN`` seconds ago (by the store's clock) by one of
    ``GRANT_FROM``. The granting session is ended (it lived only in the app's throwaway sheet); the server
    also clears its cookie."""
    age = sessions.clock() - session.created
    if session.how not in GRANT_FROM or not 0 <= age <= GRANT_WITHIN:
        raise NotAllowed(
            "Letting the app in needs a sign-in made just now in this window, and this one is not.",
            hint=_AGAIN,
            code="sign_in_again",
        )
    challenge = check_challenge(challenge)
    state = check_state(state)
    check_client(client)
    code = pending.add(challenge)
    sessions.delete_id(session.id)
    log.info("the iPhone app was allowed in; the sign-in that allowed it was ended")
    return Grant(f"{REDIRECT}?code={code}&state={state}")


_evict_lock = threading.Lock()


def _keep_newest_app_sessions(sessions: SessionStore, new: Session) -> int:
    with _evict_lock:
        others = [s for s in sessions.list() if s["how"] == HOW_APP and s["id"] != new.id]
        others.sort(key=lambda s: (s["created"], s["seen"]), reverse=True)
        ended = sum(1 for s in others[MAX_APP_SESSIONS - 1:] if sessions.delete_id(s["id"]))
    return ended


def exchange(pending: PendingCodes, sessions: SessionStore, code: Any, verifier: Any) -> AppSignIn:
    """Trade a code and its PKCE verifier for a view-only app session."""
    challenge = pending.take(code)
    if challenge is None:
        raise _bad_code()
    if not isinstance(verifier, str) or not _VERIFIER.fullmatch(verifier):
        raise _bad_verifier()
    if not hmac.compare_digest(s256(verifier), challenge):
        raise _bad_verifier()
    secret, session = sessions.create(device=DEVICE, how=HOW_APP)
    ended = _keep_newest_app_sessions(sessions, session)
    log.info("the iPhone app signed in%s", f"; {ended} older app sign-in(s) ended" if ended else "")
    return AppSignIn(secret, session, sessions.max_age())
