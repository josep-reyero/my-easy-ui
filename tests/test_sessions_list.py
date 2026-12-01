"""Listing and removing sign-in sessions one by one: ``SessionStore.list`` / ``delete_id`` and ``easy-ui sessions``."""

from __future__ import annotations

import os

import pytest
from conftest import run_cli, run_cli_json

from easyui import cli, sessions
from easyui.sessions import DEVICE_APP, DEVICE_BROWSER, DEVICE_PREVIEW, SessionStore, digest


class Clock:
    def __init__(self, t: float = 1_800_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store(tmp_path, clock) -> SessionStore:
    return SessionStore(tmp_path / "auth", clock=clock)


# ---------------------------------------------------------------- the store


def test_list_names_each_live_session_newest_first(store, clock):
    s1, a = store.create(device="0123456789abcdef", how="password")
    clock.advance(120)
    s2, b = store.create(device="fedcba9876543210", how="passkey")
    items = store.list()
    assert [i["id"] for i in items] == [b.key[:16], a.key[:16]]
    assert items[0] == {"id": b.key[:16], "how": "passkey", "device": DEVICE_BROWSER,
                        "created": 1_800_000_120, "seen": 1_800_000_120}
    assert set(items[1]) == {"id", "how", "device", "created", "seen"}
    assert all(isinstance(i["created"], int) and isinstance(i["seen"], int) for i in items)
    assert a.id == items[1]["id"] and b.id == items[0]["id"]
    # Using a session moves it to the top.
    clock.advance(sessions.TOUCH_EVERY)
    store.get(s1)
    assert [i["id"] for i in store.list()] == [a.key[:16], b.key[:16]]
    assert s2


def test_an_id_names_a_session_but_cannot_be_one(store):
    secret, s = store.create(how="password")
    sid = store.list()[0]["id"]
    assert sid == digest(secret)[:16] and len(sid) == 16
    assert sid not in secret and store.get(sid) is None
    assert store.get(secret) is not None


def test_ended_sessions_are_not_listed(store, clock):
    store.create(how="password")
    clock.advance(sessions.IDLE_SECONDS + 1)
    assert store.list() == []


@pytest.mark.parametrize(
    "device, how, label, how_out",
    [
        ("0123456789abcdef", "password", DEVICE_BROWSER, "password"),
        ("0123456789abcdef", "recovery", DEVICE_BROWSER, "recovery"),
        (None, "preview", DEVICE_PREVIEW, "preview"),
        (None, None, DEVICE_BROWSER, None),
        (DEVICE_APP, "app", DEVICE_APP, "app"),
        ("0123456789abcdef", "app", DEVICE_APP, "app"),
        ("Your bank (call us now)", "password", DEVICE_BROWSER, "password"),
        ("iPhone app ", "passkey", DEVICE_BROWSER, "passkey"),
        ("0123456789abcdef", "something-else", DEVICE_BROWSER, None),
    ],
)
def test_device_is_always_a_fixed_label(store, device, how, label, how_out):
    store.create(device=device, how=how)
    item = store.list()[0]
    assert item["device"] == label and item["device"] in sessions.DEVICE_LABELS
    assert item["how"] == how_out


def test_delete_id_ends_only_that_session(store, tmp_path, clock):
    s1, a = store.create(how="password")
    s2, b = store.create(how="passkey")
    assert store.delete_id(a.key[:16]) is True
    assert store.get(s1) is None and store.get(s2) is not None
    assert [i["id"] for i in store.list()] == [b.key[:16]]
    # Another process (another store on the same folder) sees it at once.
    assert [i["id"] for i in SessionStore(tmp_path / "auth", clock=clock).list()] == [b.key[:16]]
    assert store.delete_id(a.key[:16]) is False


@pytest.mark.parametrize("bad", ["", "0" * 16, "abc", None, 12, "A" * 16, "g" * 16])
def test_delete_id_refuses_unknown_or_malformed_ids(store, bad):
    store.create(how="password")
    assert store.delete_id(bad) is False
    assert len(store.list()) == 1


def test_delete_id_takes_only_the_short_id(store):
    secret, s = store.create(how="password")
    assert store.delete_id(s.key) is False  # the full stored hash is not an id
    assert store.delete_id(secret) is False  # nor is the secret itself
    assert store.delete_id(s.key[:16].upper()) is False
    assert store.get(secret) is not None


# ---------------------------------------------------------------- easy-ui sessions


@pytest.fixture
def with_cli(demo_app, monkeypatch):
    """``easy-ui sessions`` registered as ``easyui.cli`` registers feature modules."""
    if "easyui.sessionscli" not in cli.COMMAND_MODULES:
        monkeypatch.setattr(cli, "COMMAND_MODULES", (*cli.COMMAND_MODULES, "easyui.sessionscli"))
    return demo_app


def _auth(app):
    auth = app.config().state.ensure_auth().auth
    return auth


def test_cli_lists_sessions(with_cli):
    code, data = run_cli_json("sessions")
    assert code == 0 and data == {"sessions": []}
    code, out, _ = run_cli("sessions")
    assert code == 0 and "No browser or app is signed in" in out
    store = SessionStore(_auth(with_cli))
    _, a = store.create(device="0123456789abcdef", how="passkey")
    _, b = store.create(device=DEVICE_APP, how="app")
    code, data = run_cli_json("sessions")
    assert code == 0 and list(data) == ["sessions"]
    assert {i["id"]: i["device"] for i in data["sessions"]} == {a.id: DEVICE_BROWSER, b.id: DEVICE_APP}
    assert all(set(i) == {"id", "how", "device", "created", "seen"} for i in data["sessions"])
    code, out, _ = run_cli("sessions")
    assert code == 0 and "Signed in on (2):" in out and "iPhone app" in out and a.id in out
    assert "0123456789abcdef" not in out  # a browser's device-token prefix is never shown


def test_cli_removes_one_session(with_cli):
    store = SessionStore(_auth(with_cli))
    s1, a = store.create(how="password")
    s2, _b = store.create(how="passkey")
    code, data = run_cli_json("sessions", "remove", a.id)
    assert code == 0 and data == {"removed": True, "id": a.id}
    assert store.get(s1) is None and store.get(s2) is not None
    code, data = run_cli_json("sessions", "remove", a.id)
    assert code == 3 and data["error"]["code"] == "unknown_session"
    code, data = run_cli_json("sessions", "remove", "not-an-id")
    assert code == 3 and data["error"]["code"] == "unknown_session" and data["error"]["hint"]
    assert store.get(s2) is not None


def test_cli_removes_every_session(with_cli):
    store = SessionStore(_auth(with_cli))
    secrets = [store.create(how="password")[0] for _ in range(3)]
    code, data = run_cli_json("sessions", "remove", "--all")
    assert code == 0 and data == {"removed": 3}
    assert all(store.get(s) is None for s in secrets)
    code, data = run_cli_json("sessions", "remove", "--all")
    assert code == 0 and data == {"removed": 0}
    code, out, _ = run_cli("sessions", "remove", "--all")
    assert code == 0 and "No browser or app was signed in" in out


def test_cli_remove_needs_exactly_one_target(with_cli):
    store = SessionStore(_auth(with_cli))
    secret, a = store.create(how="password")
    code, data = run_cli_json("sessions", "remove")
    assert code == 2 and data["error"]["code"] == "usage"
    code, data = run_cli_json("sessions", "remove", a.id, "--all")
    assert code == 2 and data["error"]["code"] == "usage"
    assert store.get(secret) is not None


def test_cli_refuses_an_unsafe_sign_in_folder(with_cli):
    auth = _auth(with_cli)
    os.chmod(auth, 0o755)
    try:
        code, data = run_cli_json("sessions")
        assert code == 5 and data["error"]["code"] == "auth_dir_unsafe"
    finally:
        os.chmod(auth, 0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_cli_never_shows_an_unreadable_file_as_an_empty_list(with_cli):
    store = SessionStore(_auth(with_cli))
    store.create(how="password")
    os.chmod(store.path, 0)
    try:
        code, data = run_cli_json("sessions")
        assert code == 5 and data["error"]["code"] == "file_problem"
    finally:
        os.chmod(store.path, 0o600)


def test_sessions_command_is_registered_through_the_module_contract():
    import argparse

    from easyui import sessionscli

    parser = cli.ArgumentParser(prog="easy-ui")
    sub = parser.add_subparsers(dest="command")
    sessionscli.register(sub)
    args = parser.parse_args(["sessions", "remove", "--all"])
    assert args.func.__name__ == "_cmd_remove" and args.all is True
    assert isinstance(parser.parse_args(["sessions"]), argparse.Namespace)
