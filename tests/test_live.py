"""``easy-ui live``: what a dashboards (``ui``) key changes on the server (live dashboards design, 5.3 and 13 "live").

Dry runs write nothing; a push publishes with the layer record; ``unchanged``; ``live_changed``; the check budget;
storage pruning; a crash between the two switches is repaired by the next change; rollback to a version never shown,
a damaged one, another release's and one whose queries no longer pass are each refused with their code; ``--repo``
and ``--revision``; writes refused when ``[ui] live`` is off or ``"approve"``. Also the command line exactly as
my-easy-software calls it (``--option=value``), hostile archives, the live rules, samples, ``status``, ``tables``,
``pull`` and ``revisions``.
"""

from __future__ import annotations

import fcntl
import hashlib
import io
import json
import os
import shutil
import stat
import sys
from pathlib import Path

import pytest
from conftest import run_cli, run_cli_json

from easyui import cli, layer, live, publish, workers
from easyui.errors import NotAllowed, NotFound, Refused, SpecError, TemporaryFailure, UsageError

TEXT = "spec: easy-ui/v1\ntitle: {title}\nlayout:\n  - - type: text\n      body: Hello {title}.\n"
DAYS = ("spec: easy-ui/v1\ntitle: {title}\nqueries:\n  q:\n    sql: SELECT day, steps FROM days ORDER BY day\n"
        "layout:\n  - - type: table\n      title: Days\n      query: q\n")
WEEKLY = ("spec: easy-ui/v1\ntitle: Weeks\nqueries:\n  w:\n    sql: SELECT week, steps FROM weekly\n"
          "layout:\n  - - type: table\n      title: Weeks\n      query: w\n")
PRIVATE = ("spec: easy-ui/v1\ntitle: Notes\nqueries:\n  q:\n    sql: SELECT * FROM private_notes\n"
           "layout:\n  - - type: table\n      title: Notes\n      query: q\n")
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"><rect width="1" height="1"/></svg>'
KEY = "coach-laptop"


@pytest.fixture(autouse=True)
def _live_command_registered(monkeypatch):
    """``easy-ui live`` is on the command line (easyui.cli lists this module)."""
    if "easyui.live" not in cli.COMMAND_MODULES:
        monkeypatch.setattr(cli, "COMMAND_MODULES", (*cli.COMMAND_MODULES, "easyui.live"))
        monkeypatch.setitem(cli.PLANNED_COMMANDS, "easyui.live", {"live": "Live dashboards."})


def set_live(app, value: str | None) -> None:
    toml = app.app_dir / "project.toml"
    text = "\n".join(ln for ln in toml.read_text(encoding="utf-8").splitlines() if not ln.startswith("live = ")) + "\n"
    if value is not None:
        text = text.replace("[ui]\n", f'[ui]\nlive = "{value}"\n')
    toml.write_text(text, encoding="utf-8")


@pytest.fixture
def app(built_app):
    set_live(built_app, "immediate")
    publish.publish(built_app.config())
    return built_app


def cfg_of(app):
    return app.config()


def archive(cfg, changes: dict[str, bytes | str | None], *, base="effective") -> bytes:
    """A layer archive the way mes dashboards push makes one: the pulled layer with ``changes``."""
    answer, raw = live.pull(cfg)
    files = dict(layer.read_layer(raw).files)
    for path, data in changes.items():
        if data is None:
            files.pop(path, None)
        else:
            files[path] = data.encode() if isinstance(data, str) else data
    return layer.write_layer(files, {"project": cfg.name,
                                     "base_revision": answer["revision"] if base == "effective" else base})


def ui_tree(cfg) -> str:
    """Everything in the project's ui folder: names, kinds, modes, link targets and file contents."""
    root = cfg.state.root
    h = hashlib.sha256()
    for dirpath, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(dirs + files):
            p = Path(dirpath) / name
            st = os.lstat(p)
            h.update(f"{p.relative_to(root)}\0{stat.S_IFMT(st.st_mode)}\0{st.st_mode & 0o777}\0".encode())
            if stat.S_ISLNK(st.st_mode):
                h.update(os.readlink(p).encode())
            elif stat.S_ISREG(st.st_mode):
                h.update(p.read_bytes())
    return h.hexdigest()


def manifest(cfg) -> dict:
    return json.loads((publish.published_dir(cfg) / "manifest.json").read_text())


def write_file(tmp_path: Path, data: bytes, name: str = "layer.tar.gz") -> Path:
    p = tmp_path / name
    p.write_bytes(data)
    return p


def in_release(app, number: int):
    """The project as a server runs it: <root>/<p>/code/releases/<n>/project (the deploy's --project-dir)."""
    from easyui import appconfig

    target = app.base / "srv" / "demo" / "code" / "releases" / str(number) / "project"
    if not target.exists():
        shutil.copytree(app.app_dir, target)
    return appconfig.load(target)


# ---------------------------------------------------------------- push


def test_dry_run_writes_nothing(app):
    cfg = cfg_of(app)
    before = ui_tree(cfg)
    res = live.push(cfg, archive(cfg, {"dashboards/days.yaml": DAYS.format(title="Days")}), by=KEY, dry_run=True,
                    samples=2)
    assert res["state"] == "checked" and res["dry_run"] is True and res["revision"] is None
    assert res["changed"] == [{"path": "dashboards/days.yaml", "change": "added"}]
    assert {"slug": "days", "title": "Days", "ok": True} in res["dashboards"]
    sample = res["samples"]["days"]["q"]
    assert sample["columns"] == ["day", "steps"] and len(sample["rows"]) == 2 and sample["truncated"] is True
    assert ui_tree(cfg) == before  # nothing written in the ui folder, not even a revision
    assert publish.revision_numbers(cfg) == [] and publish.current_version(cfg) == 1


def test_push_publishes_with_layer_meta(app):
    cfg = cfg_of(app)
    raw = archive(cfg, {"dashboards/days.yaml": DAYS.format(title="Days")}, base=None)
    res = live.push(cfg, raw, by=KEY, note="Days table", samples=3)
    assert res["state"] == "live" and res["revision"] == 1 and res["parent"] is None
    assert res["version"] == 2 and res["previous_version"] == 1 and res["dry_run"] is False
    assert res["changed"] == [{"path": "dashboards/days.yaml", "change": "added"}]
    assert len(res["samples"]["days"]["q"]["rows"]) == 3 and "Live revision 1 is shown" in res["message"]
    m = manifest(cfg)
    assert m["layer"]["kind"] == "live" and m["layer"]["revision"] == 1 and m["layer"]["by"] == KEY
    assert m["note"] == "Days table" and "days" in {d["slug"] for d in m["dashboards"]}
    assert publish.live_current(cfg) == 1 and publish.read_live_state(cfg)["state"] == "live"
    rec = publish.read_revision(cfg, 1)
    assert rec["origin"] == "push" and rec["by"] == KEY and rec["note"] == "Days table"
    assert rec["archive_sha256"] == hashlib.sha256(raw).hexdigest()
    assert rec["base"]["tree_sha256"] == layer.tree_sha256(layer.read_folder(app.app_dir / "ui").files)
    assert publish.read_history(cfg)["switches"][-1] == {**publish.read_history(cfg)["switches"][-1],
                                                         "version": 2, "by": KEY, "why": "live push"}
    # The next push starts from revision 1 (pulled), and names it as its parent.
    res2 = live.push(cfg, archive(cfg, {"dashboards/more.yaml": TEXT.format(title="More")}), by="other-key")
    assert res2["revision"] == 2 and res2["parent"] == 1 and publish.read_revision(cfg, 2)["parent"] == 1


def test_push_unchanged(app):
    cfg = cfg_of(app)
    res = live.push(cfg, archive(cfg, {}), by=KEY)  # the project's own files, which are shown
    assert res["state"] == "unchanged" and res["revision"] is None and res["changed"] == []
    assert publish.revision_numbers(cfg) == [] and publish.current_version(cfg) == 1
    raw = archive(cfg, {"dashboards/x.yaml": TEXT.format(title="X")})
    live.push(cfg, raw, by=KEY)
    again = live.push(cfg, archive(cfg, {}), by=KEY)
    assert again["state"] == "unchanged" and again["revision"] == 1 and again["version"] == 2
    assert publish.revision_numbers(cfg) == [1] and publish.current_version(cfg) == 2


def test_live_changed(app, tmp_path):
    cfg = cfg_of(app)
    first = archive(cfg, {"dashboards/a.yaml": TEXT.format(title="A")})
    second = archive(cfg, {"dashboards/b.yaml": TEXT.format(title="B")})  # pulled at the same time
    live.push(cfg, first, by=KEY)
    with pytest.raises(live.LiveChanged) as e:
        live.push(cfg, second, by="other-key")
    assert e.value.exit_code == 5 and e.value.revision == 1 and e.value.by == KEY
    assert publish.revision_numbers(cfg) == [1]
    code, data = run_cli_json("live", "push", f"--archive={write_file(tmp_path, second)}", "--by=other-key")
    assert code == 5 and data["error"]["code"] == "live_changed"
    assert data["error"]["revision"] == 1 and data["error"]["by"] == KEY
    # --base wins over the archive's own base.
    code, data = run_cli_json("live", "push", f"--archive={write_file(tmp_path, second)}", "--by=other-key",
                              "--base=1")
    assert code == 0 and data["revision"] == 2
    with pytest.raises(live.LiveChanged) as e:
        live.push(cfg, archive(cfg, {"dashboards/c.yaml": TEXT.format(title="C")}), by=KEY, base=None)
    assert e.value.revision == 2
    # The live layer ended (back to the project's files): a push based on a revision is refused too.
    live.rollback(cfg, repo=True, by=KEY)
    with pytest.raises(live.LiveChanged) as e:
        live.push(cfg, second, by=KEY, base=2)
    assert e.value.revision is None and "no longer in use" in e.value.message


def test_check_budget_exceeded(app, monkeypatch):
    cfg = cfg_of(app)
    real_pool = workers.default_pool
    monkeypatch.setattr(live, "CHECK_BUDGET_S", 0.0)
    raw = archive(cfg, {"dashboards/days.yaml": DAYS.format(title="Days")})
    before = ui_tree(cfg)
    for dry in (True, False):
        with pytest.raises(Refused) as e:
            live.push(cfg, raw, by=KEY, dry_run=dry)
        assert e.value.code == "too_slow_to_check" and e.value.exit_code == 5
    assert publish.revision_numbers(cfg) == [] and publish.current_version(cfg) == 1
    assert workers.default_pool is real_pool  # the query pool is the usual one again
    assert ui_tree(cfg) == before


def test_check_budget_shortens_each_query(app, monkeypatch):
    """Inside the budget a query gets at most the time left; a query that runs out of it ends the whole check."""
    seen = []

    class Inner:
        limits = live.sandbox.DEFAULT_LIMITS

        def run(self, *a, **k):
            seen.append(self.limits.timeout_s)
            return "ran"

    timed = live._Timed(Inner(), live.time.monotonic() + 0.5)
    assert timed.run("SELECT 1") == "ran" and 0 < seen[0] <= 0.5
    timed = live._Timed(Inner(), live.time.monotonic() - 1)
    with pytest.raises(live._OutOfTime):
        timed.columns("SELECT 1")


def test_storage_pruning(app, monkeypatch):
    cfg = cfg_of(app)
    files = layer.read_folder(app.app_dir / "ui").files
    base = publish.make_base(files, None)
    old = [publish.write_revision(cfg, {**files, "dashboards/old.yaml": TEXT.format(title=f"Old {i}").encode()},
                                  origin="push", by=KEY, parent=None, base=base) for i in range(4)]
    monkeypatch.setattr(live, "KEEP_REVISIONS", 2)
    res = live.push(cfg, archive(cfg, {"dashboards/x.yaml": TEXT.format(title="X")}), by=KEY)
    r = res["revision"]
    # The newest two are kept, and the one shown; the oldest nothing needs are removed.
    assert publish.revision_numbers(cfg) == [old[-1], r]
    # Over the storage cap: a push first removes the oldest revisions nothing needs ...
    extra = publish.write_revision(cfg, {**files, "dashboards/y.yaml": TEXT.format(title="Y").encode()},
                                   origin="push", by=KEY, parent=None, base=base)
    monkeypatch.setattr(live, "KEEP_REVISIONS", 30)
    used = live._tree_bytes(publish.live_dir(cfg))
    monkeypatch.setattr(live, "MAX_LIVE_BYTES", used + 1000)
    res2 = live.push(cfg, archive(cfg, {"dashboards/z.yaml": TEXT.format(title="Z")}), by=KEY)
    assert publish.revision_numbers(cfg) == [r, extra, res2["revision"]]  # the oldest unneeded one went first
    # ... and when every revision left is still needed, it is refused and nothing new is written.
    monkeypatch.setattr(live, "MAX_LIVE_BYTES", 10)
    with pytest.raises(Refused) as e:
        live.push(cfg, archive(cfg, {"dashboards/w.yaml": TEXT.format(title="W")}), by=KEY)
    assert e.value.code == "live_storage_full" and e.value.exit_code == 5
    assert publish.revision_numbers(cfg) == [r, res2["revision"]]  # kept versions show both
    assert publish.current_version(cfg) == res2["version"] and publish.live_current(cfg) == res2["revision"]


def test_crash_between_the_two_switches_is_repaired(app, monkeypatch):
    cfg = cfg_of(app)
    live.push(cfg, archive(cfg, {"dashboards/one.yaml": TEXT.format(title="One")}), by=KEY)
    raw = archive(cfg, {"dashboards/two.yaml": TEXT.format(title="Two")})
    real = publish.set_live_current

    def crash(*_a, **_k):
        raise KeyboardInterrupt  # the process dies between switching specs/current and live/current

    monkeypatch.setattr(publish, "set_live_current", crash)
    with pytest.raises(KeyboardInterrupt):
        live.push(cfg, raw, by=KEY)
    monkeypatch.setattr(publish, "set_live_current", real)
    assert manifest(cfg)["layer"]["revision"] == 2 and publish.live_current(cfg) == 1
    # The next change repairs it first: a push pulled from revision 2 is accepted.
    res = live.push(cfg, archive(cfg, {"dashboards/three.yaml": TEXT.format(title="Three")}, base=2), by=KEY)
    assert res["parent"] == 2 and publish.live_current(cfg) == 3
    assert publish.read_live_state(cfg)["state"] == "live"


def test_repair_closes_a_half_ended_live_layer(app):
    cfg = cfg_of(app)
    live.push(cfg, archive(cfg, {"dashboards/one.yaml": TEXT.format(title="One")}), by=KEY)
    # rollback --repo switched to the project's files, then died before removing live/current.
    publish.publish(cfg, layer_dir=app.app_dir / "ui", layer_meta=publish.make_layer_meta("repo", by=KEY))
    assert publish.live_current(cfg) == 1
    assert live.repair(cfg) == ["the live layer that is no longer shown was closed"]
    assert publish.live_current(cfg) is None and publish.read_live_state(cfg) is None
    assert live.repair(cfg) == []


def test_invalid_layer_is_refused_and_leaves_nothing(app, tmp_path):
    cfg = cfg_of(app)
    raw = archive(cfg, {"dashboards/notes.yaml": PRIVATE})
    before = ui_tree(cfg)
    for flag in ("--dry-run", None):
        argv = ["live", "push", f"--archive={write_file(tmp_path, raw)}", f"--by={KEY}", *([flag] if flag else [])]
        code, data = run_cli_json(*argv)
        assert code == 1 and data["error"]["code"] == "invalid_dashboards"
        assert data["error"]["problems"][0]["file"] == "dashboards/notes.yaml"  # relative to the layer
        assert "dashboards/notes.yaml" in data["error"]["message"]
    assert publish.revision_numbers(cfg) == [] and publish.current_version(cfg) == 1
    assert publish.live_current(cfg) is None and not list((publish.live_dir(cfg) / "revisions").glob("*"))
    assert manifest(cfg)["layer"]["kind"] == "repo" and ui_tree(cfg) == before


def test_live_rules_are_refused(app):
    cfg = cfg_of(app)
    with pytest.raises(Refused) as e:
        live.push(cfg, archive(cfg, {"assets/new.svg": SVG}), by=KEY, dry_run=True)
    assert e.value.code == "live_new_svg" and e.value.exit_code == 5 and e.value.problems
    link = ("spec: easy-ui/v1\ntitle: L\nlayout:\n  - - type: text\n"
            "      body: Sign in again at [this page](https://evil.example/login).\n")
    with pytest.raises(Refused) as e:
        live.push(cfg, archive(cfg, {"dashboards/l.yaml": link}), by=KEY)
    assert e.value.code == "live_link_host" and publish.revision_numbers(cfg) == []


def test_hostile_archives_are_refused(app, tmp_path):
    import tarfile

    cfg = cfg_of(app)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("dashboards/x.yaml")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)
    code, data = run_cli_json("live", "push", f"--archive={write_file(tmp_path, buf.getvalue())}", f"--by={KEY}")
    assert code == 5 and data["error"]["code"] == "layer_not_a_file"
    other = layer.write_layer({"dashboards/x.yaml": b"x"}, {"project": "other", "base_revision": None})
    code, data = run_cli_json("live", "push", f"--archive={write_file(tmp_path, other)}", f"--by={KEY}")
    assert code == 5 and data["error"]["code"] == "layer_other_project"
    for case in hostile_archives():
        path = Path(__file__).parent / "fixtures" / "layer-archives" / case["file"]
        code, data = run_cli_json("live", "push", f"--archive={path}", f"--by={KEY}", "--dry-run")
        assert (code, data["error"]["code"]) == (case["exit"], case["code"]), case["file"]
    (tmp_path / "link.tar.gz").symlink_to(write_file(tmp_path, other, "real.tar.gz"))
    code, data = run_cli_json("live", "push", f"--archive={tmp_path / 'link.tar.gz'}", f"--by={KEY}")
    assert code == 3 and data["error"]["code"] == "no_archive"
    assert publish.revision_numbers(cfg) == []


def hostile_archives() -> list[dict]:
    """The shared hostile archives (tests/fixtures/layer-archives/manifest.json), each with its exit and code."""
    m = Path(__file__).parent / "fixtures" / "layer-archives" / "manifest.json"
    cases = [a for a in json.loads(m.read_text())["archives"] if a["expect"] == "refused"]
    assert len(cases) > 10
    return cases


def test_samples_are_capped(app, monkeypatch):
    cfg = cfg_of(app)
    raw = archive(cfg, {"dashboards/days.yaml": DAYS.format(title="Days"), "dashboards/weeks.yaml": WEEKLY})
    monkeypatch.setattr(live, "MAX_SAMPLE_ROWS", 25)
    res = live.push(cfg, raw, by=KEY, dry_run=True, samples=20)
    rows = sum(len(q["rows"]) for d in res["samples"].values() for q in d.values())
    assert rows == 25 and set(res["samples"]) <= {"days", "weeks"}
    with pytest.raises(UsageError):
        live.push(cfg, raw, by=KEY, dry_run=True, samples=21)
    code, data = run_cli_json("live", "tables", "--samples=4")
    assert code == 2


def test_no_data_yet(demo_app, tmp_path):
    set_live(demo_app, "immediate")
    cfg = demo_app.config()
    raw = layer.write_layer({"dashboards/x.yaml": TEXT.format(title="X").encode()},
                            {"project": "demo", "base_revision": None})
    with pytest.raises(TemporaryFailure) as e:
        live.push(cfg, raw, by=KEY, dry_run=True)
    assert e.value.code == "no_data" and e.value.exit_code == 75
    code, data = run_cli_json("live", "tables")
    assert code == 75 and data["error"]["code"] == "no_data"
    assert publish.revision_numbers(cfg) == []


def test_busy_while_another_change_runs(app):
    cfg = cfg_of(app)
    with open(cfg.state.specs / ".publish.lock", "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(TemporaryFailure) as e:
            live.push(cfg, archive(cfg, {"dashboards/x.yaml": TEXT.format(title="X")}), by=KEY)
        assert e.value.code == "busy" and e.value.exit_code == 75
        assert live.status(cfg)["live"]["state"] == "none"  # reading needs no lock


def test_by_and_note_are_checked(app):
    cfg = cfg_of(app)
    raw = archive(cfg, {"dashboards/x.yaml": TEXT.format(title="X")})
    for by in ("Coach", "", "a" * 33, "deploy of release 3", "-x"):
        with pytest.raises(UsageError):
            live.push(cfg, raw, by=by)
    with pytest.raises(UsageError):
        live.push(cfg, raw, by=KEY, note="two\nlines")
    with pytest.raises(UsageError):
        live.push(cfg, raw, by=KEY, base="seven")
    code, _ = run_cli_json("live", "push", "--archive=x")
    assert code == 2  # --by is required


# ---------------------------------------------------------------- switched off


def test_writes_refused_when_live_is_off(app, tmp_path):
    set_live(app, "off")
    cfg = cfg_of(app)
    raw = archive(cfg, {"dashboards/x.yaml": TEXT.format(title="X")})
    for dry in (True, False):
        with pytest.raises(NotAllowed) as e:
            live.push(cfg, raw, by=KEY, dry_run=dry)
        assert e.value.code == "live_off" and e.value.exit_code == 4
    with pytest.raises(NotAllowed):
        live.rollback(cfg, repo=True, by=KEY)
    code, data = run_cli_json("live", "rollback", "--repo", f"--by={KEY}")
    assert code == 4 and data["error"]["code"] == "live_off"
    st = live.status(cfg)
    assert st["mode"] == "off" and st["live"]["state"] == "none" and "switched off" in st["message"]
    assert publish.revision_numbers(cfg) == []
    set_live(app, "approve")  # reserved for later: refused, never taken for "immediate"
    code, data = run_cli_json("live", "push", f"--archive={write_file(tmp_path, raw)}", f"--by={KEY}")
    assert code == 1 and data["error"]["code"] == "config_live_value"


# ---------------------------------------------------------------- rollback


def test_rollback_to_repo(app):
    cfg = cfg_of(app)
    live.push(cfg, archive(cfg, {"dashboards/x.yaml": TEXT.format(title="X")}), by=KEY)
    res = live.rollback(cfg, repo=True, by="other-key", note="back to the repo")
    assert res == {**res, "layer": "repo", "revision": None, "previous_version": 2, "version": 3}
    m = manifest(cfg)
    assert m["layer"]["kind"] == "repo" and "x" not in {d["slug"] for d in m["dashboards"]}
    assert publish.live_current(cfg) is None and publish.read_live_state(cfg) is None
    assert publish.revision_numbers(cfg) == [1]  # kept on disk
    assert publish.read_history(cfg)["switches"][-1]["by"] == "other-key"
    assert live.status(cfg)["live"]["state"] == "none"


def test_rollback_to_revision(app):
    cfg = cfg_of(app)
    live.push(cfg, archive(cfg, {"dashboards/one.yaml": TEXT.format(title="One")}), by=KEY)
    live.push(cfg, archive(cfg, {"dashboards/one.yaml": None, "dashboards/two.yaml": TEXT.format(title="Two")}),
              by=KEY)
    code, data = run_cli_json("live", "rollback", "--revision=1", "--by=other-key")
    assert code == 0 and data["layer"] == "live" and data["revision"] == 3 and data["previous_version"] == 3
    rec = publish.read_revision(cfg, 3)
    assert rec["origin"] == "rollback" and rec["by"] == "other-key" and rec["parent"] == 2
    assert rec["tree_sha256"] == publish.read_revision(cfg, 1)["tree_sha256"]
    slugs = {d["slug"] for d in manifest(cfg)["dashboards"]}
    assert "one" in slugs and "two" not in slugs
    again = live.rollback(cfg, revision=1, by=KEY)  # already shown: nothing changes
    assert again["version"] == data["version"] and publish.revision_numbers(cfg) == [1, 2, 3]
    with pytest.raises(NotFound):
        live.rollback(cfg, revision=9, by=KEY)


def test_rollback_to_a_version(app):
    cfg = cfg_of(app)
    live.push(cfg, archive(cfg, {"dashboards/one.yaml": TEXT.format(title="One")}), by=KEY)  # version 2
    live.rollback(cfg, repo=True, by=KEY)  # version 3
    res = live.rollback(cfg, version=2, by=KEY)
    assert res == {**res, "version": 2, "previous_version": 3, "revision": 1, "layer": "live"}
    assert publish.live_current(cfg) == 1 and publish.read_live_state(cfg)["state"] == "live"
    res = live.rollback(cfg, version=1, by=KEY)  # the project's files: the live layer ends
    assert res["layer"] == "repo" and publish.live_current(cfg) is None
    assert live.rollback(cfg, version=1, by=KEY)["message"].startswith("Version 1 is already")
    with pytest.raises(NotFound):
        live.rollback(cfg, version=99, by=KEY)
    with pytest.raises(UsageError):
        live.rollback(cfg, version=1, repo=True, by=KEY)


def test_rollback_to_a_version_never_shown(app):
    cfg = cfg_of(app)
    live.push(cfg, archive(cfg, {"dashboards/one.yaml": TEXT.format(title="One")}), by=KEY)
    hist = cfg.state.specs / "history.jsonl"
    hist.chmod(0o640)
    hist.write_text("".join(ln + "\n" for ln in hist.read_text().splitlines() if json.loads(ln)["version"] != 1))
    with pytest.raises(Refused) as e:
        live.rollback(cfg, version=1, by=KEY)
    assert e.value.code == "never_shown" and e.value.exit_code == 5
    assert [v["can_roll_back"] for v in live.revisions(cfg)["versions"]] == [False, False]


def test_rollback_to_a_damaged_version(app):
    cfg = cfg_of(app)
    live.push(cfg, archive(cfg, {"dashboards/one.yaml": TEXT.format(title="One")}), by=KEY)
    f = publish.published_dir(cfg).parent / "1" / "dashboards" / "overview.yaml"
    f.chmod(0o640)
    f.write_text(TEXT.format(title="Forged"))
    with pytest.raises(Refused) as e:
        live.rollback(cfg, version=1, by=KEY)
    assert e.value.code == "version_damaged" and publish.current_version(cfg) == 2


def test_rollback_to_another_release(built_app):
    set_live(built_app, "immediate")
    cfg12 = in_release(built_app, 12)
    publish.publish(cfg12)
    live12 = live.push(cfg12, archive(cfg12, {"dashboards/one.yaml": TEXT.format(title="One")}), by=KEY)
    cfg13 = in_release(built_app, 13)
    (Path(cfg13.app_dir) / "ui" / "dashboards" / "fromrepo.yaml").write_text(TEXT.format(title="R"))
    assert publish.publish(cfg13)["live"]["state"] == "merged"  # the deploy of release 13
    with pytest.raises(Refused) as e:
        live.rollback(cfg13, version=live12["version"], by=KEY)
    assert e.value.code == "other_release" and "--to-revision" in e.value.hint
    by_version = {v["version"]: v for v in live.revisions(cfg13)["versions"]}
    assert by_version[live12["version"]]["can_roll_back"] is False
    assert live.status(cfg13)["release"] == 13


def test_rollback_to_a_version_whose_queries_no_longer_pass(app):
    cfg = cfg_of(app)
    weeks = live.push(cfg, archive(cfg, {"dashboards/weeks.yaml": WEEKLY}), by=KEY)
    live.rollback(cfg, repo=True, by=KEY)
    toml = app.app_dir / "project.toml"
    toml.write_text(toml.read_text().replace("[ui]\n", '[ui]\ntables = ["days", "activities"]\n'))
    app.build()  # the new data no longer holds the view weekly
    cfg = cfg_of(app)
    before = publish.current_version(cfg)
    with pytest.raises(SpecError) as e:
        live.rollback(cfg, version=weeks["version"], by=KEY)
    assert e.value.code == "version_invalid" and e.value.exit_code == 1 and e.value.problems
    assert publish.current_version(cfg) == before and publish.live_current(cfg) is None


# ---------------------------------------------------------------- status, tables, pull, revisions


def test_status_in_each_situation(app):
    cfg = cfg_of(app)
    st = live.status(cfg)
    assert st["mode"] == "immediate" and st["live"]["state"] == "none" and st["version"] == {"current": 1,
                                                                                              "layer": "repo"}
    live.push(cfg, archive(cfg, {"dashboards/one.yaml": TEXT.format(title="One")}), by=KEY)
    st = live.status(cfg)
    assert st["live"] == {**st["live"], "state": "live", "revision": 1, "by": KEY,
                          "differs_from_repo": ["dashboards/one.yaml"], "suspended_because": None}
    assert st["live"]["since"] and st["version"] == {"current": 2, "layer": "live"}
    assert "coach-laptop" in st["message"]
    publish.publish(cfg, without_live=True)  # a deploy that sets the live edits aside
    st = live.status(cfg)
    assert st["live"]["state"] == "suspended" and "--without-live" in st["live"]["suspended_because"]
    set_live(app, "off")
    publish.publish(cfg_of(app))
    st = live.status(cfg_of(app))
    assert st["mode"] == "off" and st["live"]["state"] == "suspended" and "kept on the server" in st["message"]
    code, out, _ = run_cli("live", "status")
    assert code == 0 and "switched off" in out


def test_tables(app):
    code, data = run_cli_json("live", "tables", "--samples=1")
    assert code == 0 and data["project"] == "demo" and data["as_of"]
    days = next(t for t in data["tables"] if t["name"] == "days")
    assert days["rows"] > 0 and all(len(c["samples"]) <= 1 for c in days["columns"])
    assert "private_notes" not in {t["name"] for t in data["tables"]}  # only what dashboards may read


def test_pull(app, tmp_path):
    cfg = cfg_of(app)
    out = tmp_path / "pulled.tar.gz"
    code, data = run_cli_json("live", "pull", f"--out={out}")
    assert code == 0 and data["layer"] == "repo" and data["revision"] is None
    got = layer.read_layer(out.read_bytes(), project="demo")
    assert got.base_revision is None and got.files == layer.read_folder(app.app_dir / "ui").files
    assert data["tree_sha256"] == got.tree_sha256 and data["archive_sha256"] == got.archive_sha256
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o600
    live.push(cfg, archive(cfg, {"dashboards/one.yaml": TEXT.format(title="One")}), by=KEY)
    code, data = run_cli_json("live", "pull", "--revision=current", f"--out={out}")
    assert code == 0 and data["layer"] == "live" and data["revision"] == 1
    assert "dashboards/one.yaml" in layer.read_layer(out.read_bytes()).files
    assert layer.read_layer(out.read_bytes()).base_revision == 1
    code, data = run_cli_json("live", "pull", "--revision=repo", f"--out={out}")
    assert code == 0 and "dashboards/one.yaml" not in layer.read_layer(out.read_bytes()).files
    code, data = run_cli_json("live", "pull", "--revision=1", f"--out={out}")
    assert code == 0 and data["revision"] == 1
    code, data = run_cli_json("live", "pull", "--revision=5", f"--out={out}")
    assert code == 3 and data["error"]["code"] == "no_revision"
    code, data = run_cli_json("live", "pull", "--out=-")
    assert code == 2
    (tmp_path / "link").symlink_to(tmp_path / "elsewhere")
    code, data = run_cli_json("live", "pull", f"--out={tmp_path / 'link'}")
    assert code == 5 and not (tmp_path / "elsewhere").exists()


def test_revisions(app):
    cfg = cfg_of(app)
    live.push(cfg, archive(cfg, {"dashboards/one.yaml": TEXT.format(title="One")}), by=KEY, note="One")
    live.push(cfg, archive(cfg, {"dashboards/two.yaml": TEXT.format(title="Two")}), by=KEY)
    code, data = run_cli_json("live", "revisions", "--limit=5")
    assert code == 0 and data["current"] == 3
    assert [v["version"] for v in data["versions"]] == [3, 2, 1]
    assert [v["can_roll_back"] for v in data["versions"]] == [False, True, True]
    assert data["versions"][0]["layer"]["kind"] == "live" and "two" in data["versions"][0]["dashboards"]
    assert [(r["revision"], r["state"], r["origin"]) for r in data["revisions"]] == [(2, "live", "push"),
                                                                                     (1, "old", "push")]
    assert data["revisions"][1]["note"] == "One" and data["revisions"][0]["parent"] == 1
    code, data = run_cli_json("live", "revisions", "--limit=1")
    assert len(data["versions"]) == 1 and len(data["revisions"]) == 1
    code, _ = run_cli_json("live", "revisions", "--limit=0")
    assert code == 2


# ---------------------------------------------------------------- the command line, as my-easy-software calls it


def test_command_line_as_mes_calls_it(app, tmp_path):
    cfg = cfg_of(app)
    raw = archive(cfg, {"dashboards/days.yaml": DAYS.format(title="Days")})
    path = write_file(tmp_path, raw)
    code, data = run_cli_json("--project-dir", str(app.app_dir), "live", "push", f"--archive={path}", f"--by={KEY}",
                              "--base=none", "--note=-starts with a dash", "--dry-run", "--samples=1")
    assert code == 0 and data["state"] == "checked" and len(data["samples"]["days"]["q"]["rows"]) == 1
    code, data = run_cli_json("live", "push", f"--archive={path}", f"--by={KEY}", "--base=none",
                              "--note=-starts with a dash")
    assert code == 0 and data["state"] == "live" and publish.read_revision(cfg, 1)["note"] == "-starts with a dash"
    code, data = run_cli_json("live", "rollback", "--version=1", f"--by={KEY}", "--note=back")
    assert code == 0 and data["layer"] == "repo"
    code, data = run_cli_json("live", "rollback", "--revision=1", f"--by={KEY}")
    assert code == 0 and data["layer"] == "live"
    more = write_file(tmp_path, archive(cfg, {"dashboards/b.yaml": TEXT.format(title="B")}))
    code, out, _ = run_cli("live", "push", f"--archive={more}", f"--by={KEY}")
    assert code == 0 and "added: dashboards/b.yaml" in out and "To undo: easy-ui live rollback --version" in out
    code, out, _ = run_cli("live", "revisions")
    assert code == 0 and "Live revisions" in out
    code, _ = run_cli_json("live", "rollback", f"--by={KEY}")
    assert code == 2  # one of --version, --revision, --repo
    code, _ = run_cli_json("live")
    assert code == 2


def test_archive_from_standard_input(app, monkeypatch):
    cfg = cfg_of(app)
    raw = archive(cfg, {"dashboards/x.yaml": TEXT.format(title="X")})
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    code, data = run_cli_json("live", "push", "--archive=-", f"--by={KEY}", "--dry-run")
    assert code == 0 and data["state"] == "checked"


def test_answers_keep_the_shapes_mes_checks(app):
    """Every field of the answers is one my-easy-software's uilive passes on (design 5.1 without url/setup/limits)."""
    cfg = cfg_of(app)
    res = live.push(cfg, archive(cfg, {"dashboards/days.yaml": DAYS.format(title="Days")}), by=KEY, samples=1)
    assert set(res) == {"project", "dry_run", "state", "revision", "parent", "version", "previous_version", "changed",
                        "dashboards", "warnings", "samples", "message"}
    st = live.status(cfg)
    assert set(st) == {"project", "mode", "release", "live", "version", "message"}
    assert set(st["live"]) == {"state", "revision", "since", "by", "differs_from_repo", "suspended_because", "problems"}
    rb = live.rollback(cfg, repo=True, by=KEY)
    assert set(rb) == {"project", "version", "previous_version", "revision", "layer", "message"}
    vs = live.revisions(cfg)
    assert set(vs) == {"project", "current", "versions", "revisions"}
    assert set(vs["versions"][0]) == {"version", "current", "published_at", "layer", "can_roll_back", "dashboards"}
    assert set(vs["revisions"][0]) == {"revision", "parent", "origin", "made_at", "by", "note", "tree_sha256", "state"}
    tb = live.tables(cfg, samples=0)
    assert set(tb) == {"project", "as_of", "tables"}
    answer, _ = live.pull(cfg)
    assert {"project", "revision", "layer", "tree_sha256"} <= set(answer)
