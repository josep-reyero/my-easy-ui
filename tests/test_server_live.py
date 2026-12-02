"""``GET /api/rev`` with the published version and its layer (live dashboards design, section 8).

It answers ``{rev, version, layer: {kind, by, published_at}}`` from the published dashboards (``specs/current``),
only to a signed-in browser, and does not count as use, so a tab that only polls lets the server stop when idle.
"""

from __future__ import annotations

import json
import shutil
import warnings

import pytest
from argon2 import PasswordHasher, Type

from easyui import auth, publish, server

warnings.filterwarnings("ignore", message=".*httpx.*", category=DeprecationWarning)
with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from starlette.testclient import TestClient

PW = "correct horse battery staple"
LOCAL = "http://localhost:8765"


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


class Env:
    """The server with its default source: the published dashboards of the demo project."""

    def __init__(self, app, tmp_path, source=None):
        self.demo = app
        self.cfg = app.config()
        auth.set_password(self.cfg.state.auth, PW)
        web = tmp_path / "web"
        (web / "assets").mkdir(parents=True, exist_ok=True)
        (web / "index.html").write_text("<!doctype html><title>x</title>")
        self.clock, self.mono = Clock(1_800_000_000.0), Clock(1000.0)
        self.app = server.create_app(self.cfg, server.ServerSettings(local_port=8765, web_dir=web), source=source,
                                     clock=self.clock, monotonic=self.mono)

    def client(self):
        return TestClient(self.app, base_url=LOCAL, client=("127.0.0.1", 50000))

    def state_activity(self) -> float:
        return self.app.easyui.activity.last

    def signed_in(self):
        c = self.client()
        r = c.post("/api/login", json={"password": PW}, headers={"origin": LOCAL})
        assert r.status_code == 200, r.text
        return c


@pytest.fixture
def env(built_app, tmp_path):
    return Env(built_app, tmp_path)


def retitle(path, title):
    """A small live edit: the dashboard's title (the first top-level ``title:`` line)."""
    lines = path.read_text().splitlines(keepends=True)
    i = next(n for n, ln in enumerate(lines) if ln.startswith("title:"))
    lines[i] = f"title: {title}\n"
    path.write_text("".join(lines))


def publish_live(cfg, folder, *, revision=7, by="coach-laptop"):
    """A version showing a live layer, as ``easy-ui live push`` publishes one."""
    meta = publish.make_layer_meta("live", revision=revision, release=12, by=by)
    return publish.publish(cfg, layer_dir=folder, layer_meta=meta, why="live")


# ---------------------------------------------------------------- the shape


def test_nothing_published_gives_no_version_and_no_layer(env):
    r = env.signed_in().get("/api/rev")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"rev", "version", "layer"}
    assert isinstance(body["rev"], str) and body["rev"]
    assert body["version"] is None and body["layer"] is None


def test_a_repo_version_gives_its_number_and_the_repo_layer(env):
    res = publish.publish(env.cfg)
    body = env.signed_in().get("/api/rev").json()
    assert set(body) == {"rev", "version", "layer"}
    assert body["version"] == res["version"] == 1
    assert list(body["layer"]) == list(server.REV_LAYER_KEYS) == ["kind", "by", "published_at"]
    assert body["layer"]["kind"] == "repo"
    assert body["layer"]["published_at"] == res["published_at"]


def test_a_live_version_names_the_key_and_the_time(env, tmp_path):
    publish.publish(env.cfg)
    folder = tmp_path / "layer"
    shutil.copytree(env.demo.app_dir / "ui", folder)
    retitle(folder / "dashboards" / "overview.yaml", "Changed on the spot")
    res = publish_live(env.cfg, folder)
    c = env.signed_in()
    body = c.get("/api/rev").json()
    assert body["version"] == res["version"] == 2
    assert body["layer"] == {"kind": "live", "by": "coach-laptop", "published_at": res["published_at"]}
    assert "revision" not in body["layer"] and "release" not in body["layer"]


def test_a_new_version_changes_rev_and_version(env, tmp_path):
    publish.publish(env.cfg)
    c = env.signed_in()
    first = c.get("/api/rev").json()
    folder = tmp_path / "layer"
    shutil.copytree(env.demo.app_dir / "ui", folder)
    retitle(folder / "dashboards" / "overview.yaml", "Another")
    publish_live(env.cfg, folder)
    second = c.get("/api/rev").json()
    assert second["rev"] != first["rev"] and second["version"] == first["version"] + 1
    publish.rollback(env.cfg, 1)
    third = c.get("/api/rev").json()
    assert third["version"] == 1 and third["layer"]["kind"] == "repo" and third["rev"] != second["rev"]


def test_a_damaged_version_description_gives_its_number_and_no_layer(env):
    publish.publish(env.cfg)
    m = publish.published_dir(env.cfg) / "manifest.json"
    m.chmod(0o640)
    m.write_text(json.dumps({"version": 1, "dashboards": "not a list"}))
    r = env.signed_in().get("/api/rev")
    assert r.status_code == 200
    assert r.json()["version"] == 1 and r.json()["layer"] is None


def test_version_and_layer_belong_to_the_same_version_during_a_switch(env, monkeypatch):
    publish.publish(env.cfg)
    seen = iter([1, 2, 2])
    monkeypatch.setattr(publish, "current_version", lambda where: next(seen))
    layers = iter([{"kind": "repo", "by": "a", "published_at": "t1", "revision": None, "release": None},
                   {"kind": "live", "by": "b", "published_at": "t2", "revision": 3, "release": None}])
    monkeypatch.setattr(publish, "current_layer", lambda where: next(layers))
    assert server.shown_version(server.default_source(env.cfg)) == (
        2, {"kind": "live", "by": "b", "published_at": "t2"})


def test_other_sources_have_no_version(built_app, tmp_path):
    class Fake:
        def rev(self):
            return "r9"

    env = Env(built_app, tmp_path, source=Fake())
    assert env.signed_in().get("/api/rev").json() == {"rev": "r9", "version": None, "layer": None}
    assert server.shown_version(server.NothingPublished(env.cfg)) == (None, None)


# ---------------------------------------------------------------- who may ask, and use


def test_it_needs_a_session_and_shows_nothing_without_one(env):
    publish.publish(env.cfg)
    r = env.client().get("/api/rev")
    assert r.status_code == 401
    assert set(r.json()) == {"error"} and r.json()["error"]["code"] == "sign_in_required"
    assert "version" not in r.text and "layer" not in r.text


def test_it_does_not_count_as_use(env):
    publish.publish(env.cfg)
    c = env.signed_in()
    env.mono.advance(300)
    before = env.state_activity()
    for _ in range(5):
        assert c.get("/api/rev").status_code == 200
    assert env.state_activity() == before
    assert c.get("/api/dashboards").status_code == 200   # other signed-in requests do count
    assert env.state_activity() > before
