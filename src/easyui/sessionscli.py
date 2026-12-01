"""The ``easy-ui sessions`` command: list the browsers and apps signed in to the dashboards, or sign them out.

The owner's own way to do this is the "Signed in on" list in the dashboards' Sign-in settings; this command
is the fallback for an agent or for an owner who cannot sign in. On a server it runs as the account that
runs the dashboards (the one that owns the sign-in folder), like ``easy-ui passkeys``.

::

    easy-ui sessions [--json]               -> {"sessions": [{"id", "how", "device", "created", "seen"}]}
    easy-ui sessions remove ID [--json]     -> {"removed": true, "id": ID}     exit 3 (unknown_session)
    easy-ui sessions remove --all [--json]  -> {"removed": N}

``id`` is the first 16 hex characters of a session's stored hash: it names a session and cannot be used to
sign in. ``device`` is a fixed label chosen by the server (``easyui.sessions.DEVICE_LABELS``).

Public API
----------
``register(subparsers)``   adds the ``sessions`` command (see ``easyui.cli`` for the module contract).
"""

from __future__ import annotations

import argparse
import datetime as _dt
from typing import Any

from easyui import paths
from easyui.errors import NotFound, UsageError
from easyui.sessions import SessionStore

_HOW_WORDS = {
    "password": "signed in with the password",
    "passkey": "signed in with a passkey",
    "recovery": "signed in with a recovery code",
    "preview": "opened from a preview link",
    "app": "added from the app",
}


def _when(t: Any) -> str:
    d = _dt.datetime.fromtimestamp(float(t))
    return f"{d.day} {d.strftime('%b')} {d.year} {d:%H:%M}"


def _store(args: argparse.Namespace) -> tuple[str, SessionStore]:
    """The project's name and its session store, after the same sign-in folder checks as the other sign-in
    commands. A sessions file this account may not read is a plain error, never an empty list."""
    from easyui.cli import load_config  # noqa: PLC0415

    config = load_config(args)
    auth = paths.check_auth_dir(config.state.ensure_auth().auth)
    store = SessionStore(auth)
    if store.path.exists():
        with open(store.path, "rb"):
            pass
    return config.name, store


def _line(s: dict[str, Any]) -> str:
    how = _HOW_WORDS.get(s["how"] or "", "")
    how = f", {how}" if how else ""
    return f"  {s['device']}{how}  (added {_when(s['created'])}, last used {_when(s['seen'])})  id {s['id']}"


def _cmd_list(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    _name, store = _store(args)
    items = store.list()
    if items:
        lines = [f"Signed in on ({len(items)}):", *(_line(s) for s in items),
                 "Sign one out with: easy-ui sessions remove ID (or every one with: easy-ui sessions remove --all)"]
    else:
        lines = ["No browser or app is signed in to these dashboards."]
    return Result({"sessions": items}, "\n".join(lines))


def _cmd_remove(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    if args.all and args.id:
        raise UsageError("Give either one session id or --all, not both.",
                         hint="For example: easy-ui sessions remove --all")
    if not args.all and not args.id:
        raise UsageError("Say which session to sign out: its id, or --all for every one.",
                         hint="See the ids with: easy-ui sessions")
    _name, store = _store(args)
    if args.all:
        n = store.clear()
        text = (f"Signed out every browser and app ({n}); each must sign in again." if n
                else "No browser or app was signed in.")
        return Result({"removed": n}, text)
    if not store.delete_id(args.id):
        raise NotFound(
            "No signed-in browser or app has that id, so nothing was signed out.",
            hint="See the ids with: easy-ui sessions (an id is 16 characters, 0-9 and a-f).",
            code="unknown_session",
        )
    return Result({"removed": True, "id": args.id},
                  f"Signed out the session {args.id}; that browser or app must sign in again.")


def register(subparsers: Any) -> None:
    p = subparsers.add_parser(
        "sessions",
        help="List the browsers and apps signed in to the dashboards, or sign them out.",
        description="List the browsers and apps signed in to this project's dashboards, or sign one or all of "
        "them out. The dashboards' Sign-in settings show the same list. On a server, run it as the account that "
        "runs the dashboards.",
    )
    sub = p.add_subparsers(dest="sessions_command", metavar="<remove>")
    p.set_defaults(func=_cmd_list)
    q = sub.add_parser("remove", help="Sign out one session (by its id) or every one (--all).")
    q.add_argument("id", nargs="?", help="the session's id (see easy-ui sessions)")
    q.add_argument("--all", action="store_true", help="sign out every browser and app")
    q.set_defaults(func=_cmd_remove)
