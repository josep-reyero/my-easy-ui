"""Publishing with layers: the repo layer, the live layer, and what a publish (a deploy) does with a live layer.

Live dashboards design, section 7 and section 13 "publish with live": an unchanged repo keeps the live layer; a
repo-only change is merged; a conflict keeps the live file and is reported; a live layer the repo holds is absorbed;
an invalid merged result publishes the repo layer and suspends the live layer; ``[ui] live = "off"`` suspends and
``"immediate"`` again resumes; ``--without-live``. Also: ``[ui] live`` in project.toml and project.json, the
version manifest's ``layer``, ``specs/history.jsonl``, composing from a given layer folder, the crash repair,
pruning and ``versions``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

import pytest
from conftest import run_cli, run_cli_json

from easyui import appconfig, compose, layer, live, publish, styles
from easyui.errors import ConfigError, NoData, UsageError
from easyui.publish import PublishedDamaged

TEXT = "spec: easy-ui/v1\ntitle: {title}\nlayout:\n  - - type: text\n      body: Hello {title}.\n"
PRIVATE = ("spec: easy-ui/v1\ntitle: Notes\nqueries:\n  q:\n    sql: SELECT * FROM private_notes\n"
           "layout:\n  - - type: table\n      title: Notes\n      query: q\n")
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"><rect width="1" height="1"/></svg>'


def set_live(app, value: str | None) -> None:
    toml = app.app_dir / "project.toml"
    text = toml.read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if not ln.startswith("live = ")]
    text = "\n".join(lines) + "\n"
    if value is not None:
        text = text.replace("[ui]\n", f'[ui]\nlive = "{value}"\n')
    toml.write_text(text, encoding="utf-8")


def repo_files(cfg) -> dict[str, bytes]:
    return layer.read_folder(Path(cfg.app_dir) / "ui").files


def push(cfg, changes: dict[str, bytes | None], *, by: str = "coach-laptop") -> int:
    """A live revision made the way ``easy-ui live push`` makes one: the repo layer with ``changes``."""
    base_files = repo_files(cfg)
    files = dict(base_files)
    for path, data in changes.items():
        if data is None:
            files.pop(path, None)
        else:
            files[path] = data
    r = publish.write_revision(cfg, files, origin="push", by=by, parent=publish.live_current(cfg),
                               base=publish.make_base(base_files, publish.release_number(cfg)))
    publish.set_live_current(cfg, r)
    return r


def shown(cfg) -> dict[str, bytes]:
    """The composed dashboards of the version shown now, by slug."""
    vdir = publish.published_dir(cfg)
    m = json.loads((vdir / "manifest.json").read_text())
    return {d["slug"]: (vdir / d["file"]).read_bytes() for d in m["dashboards"]}


def manifest(cfg) -> dict:
    return json.loads((publish.published_dir(cfg) / "manifest.json").read_text())


@pytest.fixture
def live_app(built_app):
    set_live(built_app, "immediate")
    return built_app


def in_release(app, number: int):
    """The project as a server runs it: <root>/<p>/code/releases/<n>/project (the deploy's --project-dir)."""
    target = app.base / "srv" / "demo" / "code" / "releases" / str(number) / "project"
    if not target.exists():
        shutil.copytree(app.app_dir, target)
    return appconfig.load(target)


# ---------------------------------------------------------------- [ui] live in project.toml


def test_ui_live_values(demo_app):
    assert demo_app.config().live == "off"
    set_live(demo_app, "immediate")
    assert demo_app.config().live == "immediate"
    set_live(demo_app, "off")
    assert demo_app.config().live == "off"
    set_live(demo_app, "approve")
    with pytest.raises(ConfigError) as e:
        demo_app.config()
    assert e.value.code == "config_live_value" and "not available yet" in e.value.message
    set_live(demo_app, "yes")
    with pytest.raises(ConfigError) as e:
        demo_app.config()
    assert e.value.code == "config_live_value" and "immediate" in e.value.hint
    assert "live" in appconfig.UI_KEYS and appconfig.LIVE_MODES == ("off", "immediate")


def test_ui_live_carried_in_project_json(live_app):
    publish.publish(live_app.config())
    ui = live_app.config().state.root
    snap = json.loads((ui / "project.json").read_text())
    assert snap["live"] == "immediate"
    assert appconfig.load_snapshot(ui).live == "immediate"
    set_live(live_app, "off")
    publish.publish(live_app.config())
    snap = json.loads((ui / "project.json").read_text())
    assert "live" not in snap and appconfig.load_snapshot(ui).live == "off"
    (ui / "project.json").chmod(0o640)
    (ui / "project.json").write_text(json.dumps({"name": "demo", "live": "everything"}))
    assert appconfig.load_snapshot(ui).live == "off"


# ---------------------------------------------------------------- composing from a layer folder


def test_compose_and_look_from_a_layer_folder(built_app, tmp_path):
    cfg = built_app.config()
    folder = tmp_path / "tree"
    (folder / "dashboards").mkdir(parents=True)
    (folder / "dashboards" / "only.yaml").write_text(TEXT.format(title="Only"))
    (folder / "styles").mkdir()
    (folder / "styles" / "live.css").write_text(".eui-title { color: #123456; }\n")
    comp = compose.compose(cfg, project_dir=folder, project_label="live revision 3")
    slugs = {d.slug for d in comp.dashboards}
    assert "only" in slugs and "activities" not in slugs  # the layer replaces ui/ as a whole
    part = next(p for p in comp.project_files if p.rel.endswith("only.yaml"))
    assert part.rel == "ui/dashboards/only.yaml" and part.label == "live revision 3/dashboards/only.yaml"
    assert comp.app_files and all(p.origin != "project" for p in comp.app_files)
    look = styles.read_project_look(cfg, comp.apps, layer_dir=folder, label_prefix="live revision 3/")
    assert [b.path for b in look.stylesheets] == ["styles/live.css"]
    assert look.stylesheets[0].label == "live revision 3/styles/live.css"
    tree = styles.look_tree(look)
    assert "styles/live.css" in tree and any(p.startswith("apps/") for p in tree)
    assert not any(p.startswith("apps/") for p in styles.look_tree(look, apps=False))
    assert list(styles.look_tree(look, project=False)) == [p for p in tree if p.startswith("apps/")]
    # A link instead of the layer's dashboards folder is a problem, never followed.
    other = tmp_path / "other"
    other.mkdir()
    (other / "dashboards").symlink_to(folder / "dashboards")
    comp = compose.compose(cfg, project_dir=other, project_label="live layer")
    assert any("link" in p["problem"] for p in comp.problems)


def test_font_and_svg_hashes(built_app):
    files = styles.StyleFiles()
    files.add(styles.Blob("assets/logo.svg", "ui/assets/logo.svg", SVG, publish._sha256(SVG)))
    files.add(styles.Blob("assets/p.png", "ui/assets/p.png", b"x", publish._sha256(b"x")))
    assert styles.font_and_svg_sha256(files) == {publish._sha256(SVG)}


# ---------------------------------------------------------------- the version's layer and the history


def test_repo_publish_records_layer_and_history(built_app):
    cfg = built_app.config()
    res = publish.publish(cfg, note="first")
    assert res["live"] == {"state": "none", "revision": None, "conflicts": [], "problems": [], "because": None}
    assert res["layer"]["kind"] == "repo" and res["layer"]["revision"] is None
    m = manifest(cfg)
    assert m["layer"] == {"kind": "repo", "revision": None, "release": None, "by": "easy-ui publish",
                          "published_at": m["published_at"]}
    assert publish.current_layer(cfg) == m["layer"]
    hist = publish.read_history(cfg)["switches"]
    assert [(h["version"], h["why"], h["by"]) for h in hist] == [(1, "publish", "easy-ui publish")]
    built_app.write_dashboard("extra", TEXT.format(title="Extra"))
    publish.publish(cfg)
    publish.rollback(cfg, 1)
    hist = publish.read_history(cfg)["switches"]
    assert [(h["version"], h["why"]) for h in hist] == [(1, "publish"), (2, "publish"), (1, "rollback")]
    # A broken line is skipped, not fatal.
    (cfg.state.specs / "history.jsonl").chmod(0o640)
    with open(cfg.state.specs / "history.jsonl", "a") as fh:
        fh.write("not json\n")
    got = publish.read_history(cfg)
    assert len(got["switches"]) == 3 and got["skipped"] == 1


def test_history_is_read_only_and_bounded(built_app, monkeypatch):
    cfg = built_app.config()
    monkeypatch.setattr(publish, "MAX_HISTORY_LINES", 3)
    publish.publish(cfg)
    path = cfg.state.specs / "history.jsonl"
    assert oct(path.stat().st_mode & 0o777) == "0o440"
    built_app.write_dashboard("extra", TEXT.format(title="Extra"))
    publish.publish(cfg)
    for _ in range(3):
        publish.rollback(cfg)
        publish.rollback(cfg, 2)
    got = publish.read_history(cfg)["switches"]
    assert len(got) == 3 and got[-1]["version"] == 2 and got[-1]["why"] == "rollback"
    assert got[-1]["by"] == "easy-ui rollback"


def test_release_number_from_the_server_layout(built_app):
    assert publish.release_number(built_app.config()) is None
    cfg = in_release(built_app, 12)
    assert publish.release_number(cfg) == 12
    res = publish.publish(cfg)
    assert res["layer"]["release"] == 12 and res["layer"]["by"] == "deploy of release 12"


def test_old_manifest_without_layer_reads_as_repo(built_app):
    cfg = built_app.config()
    publish.publish(cfg)
    m = manifest(cfg)
    del m["layer"]
    assert publish.version_layer(m)["kind"] == "repo"


@pytest.mark.parametrize("bad", [{"kind": "other"}, {"kind": "live", "revision": None},
                                 {"kind": "repo", "revision": 3}, {"kind": "live", "revision": True},
                                 {"kind": "repo", "by": "x" * 500}, {"kind": "repo", "extra": 1}, "repo"])
def test_damaged_layer_record_is_refused(built_app, bad):
    cfg = built_app.config()
    publish.publish(cfg)
    vdir = publish.published_dir(cfg)
    m = manifest(cfg)
    m["layer"] = bad
    os.chmod(vdir, 0o700)
    os.chmod(vdir / "manifest.json", 0o640)
    (vdir / "manifest.json").write_text(json.dumps(m))
    with pytest.raises(PublishedDamaged):
        publish.list_published(cfg)


def test_make_layer_meta_checks():
    assert publish.make_layer_meta("live", revision=7, release=12, by="coach-laptop") == {
        "kind": "live", "revision": 7, "release": 12, "by": "coach-laptop"}
    for bad in (dict(kind="live"), dict(kind="repo", revision=2), dict(kind="x"), dict(kind="repo", by="a\nb")):
        with pytest.raises(UsageError):
            publish.make_layer_meta(**bad)


# ---------------------------------------------------------------- publish with a live layer (design section 7)


def test_no_live_layer_publishes_the_repo(live_app):
    res = publish.publish(live_app.config())
    assert res["live"]["state"] == "none" and res["layer"]["kind"] == "repo"


def test_unchanged_repo_keeps_the_live_layer(live_app):
    cfg = live_app.config()
    publish.publish(cfg)
    r = push(cfg, {"dashboards/live.yaml": TEXT.format(title="Live").encode()})
    res = publish.publish(cfg)
    assert res["live"]["state"] == "kept" and res["live"]["revision"] == r and res["live"]["conflicts"] == []
    assert res["layer"] == {**res["layer"], "kind": "live", "revision": r, "by": "coach-laptop"}
    assert "live" in shown(cfg) and publish.live_current(cfg) == r
    assert publish.read_live_state(cfg) == {"state": "live", "because": None, "problems": []}
    assert publish.revision_numbers(cfg) == [r]  # kept: no new revision
    assert publish.read_history(cfg)["switches"][-1]["why"] == "kept"
    m = manifest(cfg)
    assert m["source"] == "live layer"
    kept = {e["path"] for e in m["project_files"]}
    assert "ui/dashboards/live.yaml" in kept  # rollback --restore-files can put the live files back
    again = publish.publish(cfg)
    assert again["unchanged"] and again["live"]["state"] == "kept"
    code, out, _ = run_cli("publish")
    assert code == 0 and "The live edits (revision 1) are showing" in out


def test_repo_only_change_is_merged(live_app):
    cfg = live_app.config()
    publish.publish(cfg)
    r = push(cfg, {"dashboards/live.yaml": TEXT.format(title="Live").encode()})
    live_app.write_dashboard("fromrepo", TEXT.format(title="From repo"))
    res = publish.publish(cfg)
    assert res["live"]["state"] == "merged" and res["live"]["conflicts"] == []
    new = res["live"]["revision"]
    assert new == r + 1 and publish.live_current(cfg) == new
    assert {"live", "fromrepo", "overview", "activities"} <= set(shown(cfg))
    rec = publish.read_revision(cfg, new)
    assert rec["origin"] == "merge" and rec["parent"] == r and rec["by"] == "easy-ui publish"
    assert rec["base"]["tree_sha256"] == layer.tree_sha256(repo_files(cfg))
    assert res["layer"]["kind"] == "live" and res["layer"]["revision"] == new
    # The next publish with the same repo keeps the merged revision.
    assert publish.publish(cfg)["live"]["state"] == "kept"


def test_merge_by_names_the_release(built_app):
    set_live(built_app, "immediate")
    cfg = in_release(built_app, 12)
    publish.publish(cfg)
    push(cfg, {"dashboards/live.yaml": TEXT.format(title="Live").encode()})
    live12 = publish.publish(cfg)
    assert live12["layer"]["kind"] == "live" and live12["layer"]["release"] == 12
    cfg13 = in_release(built_app, 13)
    (Path(cfg13.app_dir) / "ui" / "dashboards" / "fromrepo.yaml").write_text(TEXT.format(title="R"))
    res = publish.publish(cfg13)
    assert res["live"]["state"] == "merged"
    rec = publish.read_revision(cfg13, res["live"]["revision"])
    assert rec["by"] == "deploy of release 13" and rec["base"]["release"] == 13
    assert res["layer"]["by"] == "deploy of release 13" and res["layer"]["release"] == 13
    # A live version of release 12 cannot be rolled back to under release 13; a repo version can.
    by_version = {v["version"]: v for v in publish.list_versions(cfg13)["versions"]}
    assert by_version[live12["version"]]["can_roll_back"] is False
    assert by_version[1]["layer"]["kind"] == "repo" and by_version[1]["can_roll_back"] is True
    assert by_version[res["version"]]["can_roll_back"] is False  # shown now


def test_conflict_keeps_the_live_file_and_reports(live_app):
    cfg = live_app.config()
    publish.publish(cfg)
    push(cfg, {"dashboards/activities.yaml": TEXT.format(title="Live activities").encode()})
    live_app.write_dashboard("activities", TEXT.format(title="Repo activities"))
    res = publish.publish(cfg)
    assert res["live"]["state"] == "merged" and res["live"]["conflicts"] == ["dashboards/activities.yaml"]
    assert b"Live activities" in shown(cfg)["activities"]
    code, data = run_cli_json("publish")
    assert code == 0 and data["live"]["state"] == "kept"  # reported once: the new base has the repo's file
    code, out, _ = run_cli("publish")
    assert "live edit was kept" not in out
    live_app.write_dashboard("activities", TEXT.format(title="Repo activities 2"))
    code, out, _ = run_cli("publish")
    assert code == 0 and "dashboards/activities.yaml" in out and "easy-ui live rollback --repo" in out


def test_live_layer_the_repo_holds_is_absorbed(live_app):
    cfg = live_app.config()
    publish.publish(cfg)
    text = TEXT.format(title="Live").encode()
    r = push(cfg, {"dashboards/live.yaml": text})
    assert publish.publish(cfg)["layer"]["kind"] == "live"
    live_app.write_dashboard("live", text.decode())  # pulled into the repo and deployed
    res = publish.publish(cfg)
    assert res["live"]["state"] == "absorbed" and res["live"]["revision"] == r
    assert res["published"] and res["layer"]["kind"] == "repo"  # same files, but no longer a live version
    assert publish.live_current(cfg) is None and publish.read_live_state(cfg) is None
    assert publish.revision_numbers(cfg) == [r]  # the revision stays on disk
    assert publish.publish(cfg)["live"]["state"] == "none"


def test_invalid_merged_result_publishes_the_repo_and_suspends(live_app):
    cfg = live_app.config()
    first = publish.publish(cfg)
    push(cfg, {"dashboards/notes.yaml": PRIVATE.encode()})
    live_app.write_dashboard("fromrepo", TEXT.format(title="From repo"))
    res = publish.publish(cfg)
    live = res["live"]
    assert live["state"] == "suspended" and live["problems"]
    assert "do not pass the checks" in live["because"]
    assert res["layer"]["kind"] == "repo" and "notes" not in shown(cfg) and "fromrepo" in shown(cfg)
    assert res["version"] == first["version"] + 1
    # The merged revision is kept, and is what live/current names; state.json says why.
    assert publish.live_current(cfg) == live["revision"]
    rec = publish.read_revision(cfg, live["revision"])
    assert rec["origin"] == "merge"
    state = publish.read_live_state(cfg)
    assert state["state"] == "suspended" and state["problems"]
    assert publish.read_history(cfg)["switches"][-1]["why"] == "suspended"
    code, out, _ = run_cli("publish")
    assert code == 0 and "are not showing" in out and "problem:" in out


def test_merged_layer_that_cannot_be_saved_suspends(live_app, monkeypatch):
    cfg = live_app.config()
    publish.publish(cfg)
    r = push(cfg, {"dashboards/live.yaml": TEXT.format(title="Live").encode()})
    live_app.write_dashboard("fromrepo", TEXT.format(title="From repo"))

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(publish, "write_revision", full)
    res = publish.publish(cfg)
    assert res["live"]["state"] == "suspended" and res["live"]["revision"] == r
    assert "could not be saved" in res["live"]["because"] and res["layer"]["kind"] == "repo"
    assert publish.live_current(cfg) == r


def test_live_rules_new_svg_suspends(live_app):
    cfg = live_app.config()
    publish.publish(cfg)
    push(cfg, {"assets/new.svg": SVG})
    res = publish.publish(cfg)
    assert res["live"]["state"] == "suspended"
    assert [p["code"] for p in res["live"]["problems"]] == ["live_new_svg"]
    assert res["layer"]["kind"] == "repo"
    # The same picture in the repo makes it one the release has: the live layer then is the repo's, absorbed.
    (live_app.app_dir / "ui" / "assets").mkdir()
    (live_app.app_dir / "ui" / "assets" / "new.svg").write_bytes(SVG)
    assert publish.publish(cfg)["live"]["state"] == "absorbed"


def test_release_known_lists_what_the_release_has(live_app):
    cfg = live_app.config()
    live_app.write_dashboard("links", "spec: easy-ui/v1\ntitle: L\nlayout:\n  - - type: text\n"
                                      "      body: See [the docs](https://Docs.Example.org/x).\n")
    (live_app.app_dir / "ui" / "assets").mkdir()
    (live_app.app_dir / "ui" / "assets" / "logo.svg").write_bytes(SVG)
    known = publish.release_known(cfg)
    assert "docs.example.org" in known.link_hosts and publish._sha256(SVG) in known.sha256


def test_switched_off_suspends_and_immediate_resumes(live_app):
    cfg = live_app.config()
    publish.publish(cfg)
    r = push(cfg, {"dashboards/live.yaml": TEXT.format(title="Live").encode()})
    assert publish.publish(cfg)["layer"]["kind"] == "live"
    set_live(live_app, "off")
    res = publish.publish(live_app.config())
    assert res["live"]["state"] == "suspended" and res["live"]["revision"] == r
    assert "switched off" in res["live"]["because"]
    assert res["layer"]["kind"] == "repo" and "live" not in shown(cfg)
    assert publish.live_current(cfg) == r and publish.read_live_state(cfg)["state"] == "suspended"
    set_live(live_app, None)  # no line at all is "off" too
    assert publish.publish(live_app.config())["live"]["state"] == "suspended"
    set_live(live_app, "immediate")
    res = publish.publish(live_app.config())
    assert res["live"]["state"] == "kept" and res["layer"]["kind"] == "live" and "live" in shown(cfg)
    assert publish.read_live_state(cfg)["state"] == "live"


def test_without_live(live_app):
    cfg = live_app.config()
    publish.publish(cfg)
    r = push(cfg, {"dashboards/live.yaml": TEXT.format(title="Live").encode()})
    code, data = run_cli_json("publish", "--without-live")
    assert code == 0 and data["live"]["state"] == "suspended" and data["live"]["revision"] == r
    assert "--without-live" in data["live"]["because"]
    assert data["layer"]["kind"] == "repo" and "live" not in shown(cfg)
    assert publish.live_current(cfg) == r  # set aside, not deleted
    code, out, _ = run_cli("publish", "--without-live")
    assert code == 0 and "are not showing" in out
    assert publish.publish(cfg)["live"]["state"] == "kept"


def test_damaged_live_revision_suspends_and_the_deploy_goes_on(live_app):
    cfg = live_app.config()
    publish.publish(cfg)
    r = push(cfg, {"dashboards/live.yaml": TEXT.format(title="Live").encode()})
    f = publish.revision_tree(cfg, r) / "dashboards" / "live.yaml"
    os.chmod(f, 0o640)
    f.write_text(TEXT.format(title="Forged"))
    with pytest.raises(PublishedDamaged) as e:
        publish.revision_files(cfg, r)
    assert e.value.code == "live_revision_damaged"
    res = publish.publish(cfg)
    assert res["live"]["state"] == "suspended" and res["layer"]["kind"] == "repo"
    assert "could not be read" in res["live"]["because"]
    (publish.revision_dir(cfg, r) / "revision.json").chmod(0o640)
    (publish.revision_dir(cfg, r) / "revision.json").write_text("{}")
    with pytest.raises(PublishedDamaged):
        publish.read_revision(cfg, r)


def test_no_data_writes_nothing(demo_app):
    set_live(demo_app, "immediate")
    cfg = demo_app.config()
    (demo_app.app_dir / "ui" / "dashboards").mkdir(exist_ok=True)
    files = repo_files(cfg)
    r = publish.write_revision(cfg, {**files, "dashboards/x.yaml": TEXT.format(title="X").encode()}, origin="push",
                               by="k", parent=None, base=publish.make_base(files, None))
    publish.set_live_current(cfg, r)
    demo_app.write_dashboard("fromrepo", TEXT.format(title="R"))
    with pytest.raises(NoData):
        publish.publish(cfg)
    assert publish.revision_numbers(cfg) == [r] and publish.current_version(cfg) is None


# ---------------------------------------------------------------- what easy-ui live uses


def test_publish_a_given_layer_folder(live_app):
    cfg = live_app.config()
    publish.publish(cfg)
    files = {**repo_files(cfg), "dashboards/live.yaml": TEXT.format(title="Live").encode()}
    r = publish.write_revision(cfg, files, origin="push", by="coach-laptop", parent=None,
                               base=publish.make_base(repo_files(cfg), None), note="Live page")
    meta = publish.make_layer_meta("live", revision=r, by="coach-laptop")
    res = publish.publish(cfg, layer_dir=publish.revision_tree(cfg, r), layer_meta=meta, why="live push")
    assert res["layer"]["kind"] == "live" and res["layer"]["by"] == "coach-laptop" and "live" not in res
    assert "live" in shown(cfg)
    assert publish.read_history(cfg)["switches"][-1] == {**publish.read_history(cfg)["switches"][-1],
                                                         "why": "live push", "by": "coach-laptop"}
    assert publish.read_revision(cfg, r)["note"] == "Live page"
    with pytest.raises(UsageError):
        publish.publish(cfg, layer_dir=publish.revision_tree(cfg, r))
    # A problem in a layer folder names it as the live revision.
    bad = publish.write_revision(cfg, {**files, "dashboards/notes.yaml": PRIVATE.encode()}, origin="push", by="k",
                                 parent=r, base=publish.make_base(repo_files(cfg), None))
    from easyui.errors import SpecError

    with pytest.raises(SpecError) as e:
        publish.publish(cfg, layer_dir=publish.revision_tree(cfg, bad),
                        layer_meta=publish.make_layer_meta("live", revision=bad, by="k"))
    assert f"live revision {bad}/dashboards/notes.yaml" in e.value.message


def test_revision_on_disk(live_app):
    cfg = live_app.config()
    files = {"dashboards/a.yaml": TEXT.format(title="A").encode(), "theme.yaml": b"colors:\n  accent: '#123456'\n"}
    r = publish.write_revision(cfg, files, origin="push", by="coach-laptop", parent=None,
                               base=publish.make_base({}, None), archive_sha256="ab" * 32)
    d = publish.revision_dir(cfg, r)
    assert oct(os.stat(d / "revision.json").st_mode & 0o777) == "0o440"
    assert oct(os.stat(d / "tree" / "dashboards" / "a.yaml").st_mode & 0o777) == "0o440"
    assert oct(os.stat(publish.live_dir(cfg)).st_mode & 0o777) == "0o700"
    rec = publish.read_revision(cfg, r)
    assert rec["spec"] == "easy-ui/live-revision-v1" and rec["tree_sha256"] == layer.tree_sha256(files)
    assert publish.revision_files(cfg, r) == files
    assert publish.live_current(cfg) is None
    publish.set_live_current(cfg, r)
    assert os.readlink(publish.live_dir(cfg) / "current") == f"revisions/{r}"
    publish.set_live_current(cfg, None)
    assert publish.live_current(cfg) is None
    assert publish.write_revision(cfg, files, origin="rollback", by="k", parent=r,
                                  base=publish.make_base({}, None)) == r + 1
    with pytest.raises(UsageError):
        publish.write_revision(cfg, files, origin="other", by="k", parent=None, base=publish.make_base({}, None))
    from easyui.errors import Refused

    with pytest.raises(Refused):
        publish.write_revision(cfg, {"settings.yaml": b"x"}, origin="push", by="k", parent=None,
                               base=publish.make_base({}, None))
    # A live/current that is not a link easy-ui made is no live layer.
    (publish.live_dir(cfg) / "current").symlink_to("/tmp")
    assert publish.live_current(cfg) is None


def test_crash_between_the_two_switches_is_repaired(live_app):
    cfg = live_app.config()
    publish.publish(cfg)
    r1 = push(cfg, {"dashboards/one.yaml": TEXT.format(title="One").encode()})
    publish.publish(cfg)
    files = {**repo_files(cfg), "dashboards/two.yaml": TEXT.format(title="Two").encode()}
    r2 = publish.write_revision(cfg, files, origin="push", by="coach-laptop", parent=r1,
                                base=publish.make_base(repo_files(cfg), None))
    # easy-ui live switched specs/current to r2's version, then died before switching live/current.
    publish.publish(cfg, layer_dir=publish.revision_tree(cfg, r2),
                    layer_meta=publish.make_layer_meta("live", revision=r2, by="coach-laptop"))
    assert publish.live_current(cfg) == r1
    res = publish.publish(cfg)
    assert publish.live_current(cfg) == r2 and res["live"]["state"] == "kept" and res["live"]["revision"] == r2
    assert "two" in shown(cfg) and "one" not in shown(cfg)
    assert publish.repair_live(cfg) is False


def test_prune_keeps_the_version_of_the_live_revision(live_app):
    cfg = live_app.config()
    publish.publish(cfg)
    r = push(cfg, {"dashboards/live.yaml": TEXT.format(title="Live").encode()})
    live_version = publish.publish(cfg)["version"]
    for i in range(4):
        live_app.write_dashboard(f"extra{i}", TEXT.format(title=f"Extra {i}"))
        publish.publish(cfg, keep=2, without_live=True)
    nums = [v["version"] for v in publish.list_versions(cfg)["versions"]]
    assert live_version in nums and len(nums) == 3
    assert publish.live_current(cfg) == r
    publish.set_live_current(cfg, None)
    live_app.write_dashboard("extra9", TEXT.format(title="Extra 9"))
    publish.publish(cfg, keep=2)
    assert live_version not in [v["version"] for v in publish.list_versions(cfg)["versions"]]


def test_versions_show_layer_and_can_roll_back(live_app):
    cfg = live_app.config()
    publish.publish(cfg)
    push(cfg, {"dashboards/live.yaml": TEXT.format(title="Live").encode()})
    publish.publish(cfg)
    got = publish.list_versions(cfg)["versions"]
    assert [v["layer"]["kind"] for v in got] == ["live", "repo"]
    assert [v["can_roll_back"] for v in got] == [False, True]  # the current one is already shown
    code, data = run_cli_json("versions")
    assert code == 0 and data["versions"][0]["layer"]["by"] == "coach-laptop"


def test_two_publishes_still_exclude_each_other(live_app):
    from easyui.errors import TemporaryFailure

    cfg = live_app.config()
    st = cfg.state
    st.ensure()
    import fcntl

    with open(st.specs / ".publish.lock", "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(TemporaryFailure):
            publish.publish(cfg)
    with publish.locked(cfg):  # the same thread may publish inside the lock (easy-ui live does)
        assert publish.publish(cfg)["published"]


def test_plain_rollback_keeps_the_live_layer_in_step(live_app):
    """``easy-ui rollback`` to a live version makes its revision the live layer; to a repo version it suspends it."""
    cfg = live_app.config()
    publish.publish(cfg)
    r = push(cfg, {"dashboards/live.yaml": TEXT.format(title="Live").encode()})
    live_version = publish.publish(cfg)["version"]
    repo_version = publish.publish(cfg, without_live=True)["version"]
    publish.set_live_current(cfg, None)  # the live layer was closed (as by: easy-ui live rollback --repo)
    publish.rollback(cfg, live_version)
    assert publish.live_current(cfg) == r
    assert publish.read_live_state(cfg) == {"state": "live", "because": None, "problems": []}
    assert live.status(cfg)["live"]["state"] == "live"
    publish.rollback(cfg, repo_version)
    assert publish.live_current(cfg) == r
    st = publish.read_live_state(cfg)
    assert st["state"] == "suspended" and st["because"] == publish.ROLLED_BACK_TO_REPO
    assert live.repair(cfg) == []  # a suspended layer is not closed by the next live operation
    assert publish.live_current(cfg) == r
    res = publish.publish(cfg)
    assert res["live"]["state"] == "kept" and "live" in shown(cfg)


def test_a_release_on_a_server_keeps_twenty_versions(built_app):
    """Live dashboards design 4.3: on the server ``easy-ui publish`` keeps 20 versions (10 elsewhere)."""
    assert publish.default_keep(built_app.config()) == publish.KEEP_VERSIONS == 10
    cfg = in_release(built_app, 3)
    assert publish.default_keep(cfg) == publish.SERVER_KEEP_VERSIONS == 20
    for n in range(22):
        (Path(cfg.app_dir) / "ui" / "dashboards" / "extra.yaml").write_text(TEXT.format(title=f"Extra {n}"))
        publish.publish(cfg)
    assert len(publish.list_versions(cfg)["versions"]) == 20
    publish.publish(cfg, keep=5)
    assert len(publish.list_versions(cfg)["versions"]) == 5


def test_by_on_a_server_is_a_key_name_or_the_fixed_deploy_text():
    """my-easy-software passes on ``layer.by`` only as a key name or "deploy of release N" (its ``uilive.BY_RE``)."""
    by_re = re.compile(r"[a-z0-9][a-z0-9-]{0,31}|deploy of release [1-9][0-9]{0,8}")
    for release in (1, 12, 999999999):
        assert by_re.fullmatch(publish._repo_by(release)) and by_re.fullmatch(publish._merge_by(release))
