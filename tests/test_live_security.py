"""Proofs for the security review of live dashboards: what a dashboards (``ui``) key can and cannot do."""

from __future__ import annotations

import os

import pytest
from test_live import DAYS, KEY, TEXT, app, archive, cfg_of, in_release, manifest, set_live  # noqa: F401

from easyui import live, publish


@pytest.fixture
def sandbox_view(app):  # noqa: F811
    """The ui folder as the ``gate-ui@`` sandbox sees it: only ``data`` (read-only), ``specs`` and ``live`` are
    there; the folder itself is a read-only mount point without ``project.json``."""
    cfg = cfg_of(app)
    root = cfg.state.root
    (root / "live").mkdir(mode=0o700, exist_ok=True)
    cfg.state.project_file.unlink()
    os.chmod(root, 0o555)
    try:
        yield cfg
    finally:
        os.chmod(root, 0o755)


def test_push_and_rollback_work_where_only_specs_and_live_are_writable(sandbox_view):
    cfg = sandbox_view
    res = live.push(cfg, archive(cfg, {"dashboards/days.yaml": DAYS.format(title="Days")}, base=None), by=KEY)
    assert res["state"] == "live" and res["revision"] == 1
    assert publish.live_current(cfg) == 1 and manifest(cfg)["layer"]["revision"] == 1
    assert live.status(cfg)["live"]["state"] == "live"
    assert live.push(cfg, archive(cfg, {"dashboards/more.yaml": TEXT.format(title="More")}), by=KEY,
                     dry_run=True)["state"] == "checked"
    assert live.tables(cfg)["tables"] and live.pull(cfg)[0]["revision"] == 1 and live.revisions(cfg)["revisions"]
    back = live.rollback(cfg, repo=True, by=KEY)
    assert back["layer"] == "repo" and publish.live_current(cfg) is None
    assert live.rollback(cfg, version=res["version"], by=KEY)["revision"] == 1
    assert live.rollback(cfg, version=back["version"], by=KEY)["layer"] == "repo"
    assert live.rollback(cfg, revision=1, by=KEY)["layer"] == "live"
    assert not cfg.state.project_file.exists()  # a dashboards key never writes the project's description


def test_a_failure_after_the_version_switch_keeps_the_revision_that_is_shown(app, monkeypatch):  # noqa: F811
    cfg = cfg_of(app)
    real = publish._prune

    def broken(*a, **k):
        raise OSError("disk trouble after the switch")

    monkeypatch.setattr(publish, "_prune", broken)
    with pytest.raises(OSError):
        live.push(cfg, archive(cfg, {"dashboards/days.yaml": DAYS.format(title="Days")}, base=None), by=KEY)
    monkeypatch.setattr(publish, "_prune", real)
    shown = manifest(cfg)["layer"]
    assert shown["kind"] == "live" and shown["revision"] == 1  # the version was switched before the failure
    assert publish.live_current(cfg) == 1 and publish.read_revision(cfg, 1)["by"] == KEY
    assert "dashboards/days.yaml" in publish.revision_files(cfg, 1)
    assert live.status(cfg)["live"]["state"] == "live"


def test_the_command_line_works_in_the_sandbox_view(sandbox_view, tmp_path):
    from conftest import run_cli_json

    cfg = sandbox_view
    arc = tmp_path / "layer.tar.gz"
    arc.write_bytes(archive(cfg, {"dashboards/days.yaml": DAYS.format(title="Days")}, base=None))
    code, data = run_cli_json("live", "push", f"--archive={arc}", f"--by={KEY}", "--base=none")
    assert code == 0 and data["state"] == "live", data
    code, data = run_cli_json("live", "status")
    assert code == 0 and data["live"]["state"] == "live"
    code, data = run_cli_json("live", "rollback", "--repo", f"--by={KEY}")
    assert code == 0 and data["layer"] == "repo"


SLOW = TEXT.format(title="Slow")


def test_a_layer_that_takes_too_long_to_check_is_refused_before_anything_shows(app, monkeypatch):  # noqa: F811
    """Every deploy checks the live layer again: a stolen key must not get a layer shown that holds deploys up."""
    cfg = cfg_of(app)
    monkeypatch.setattr(live, "TOTAL_CHECK_S", -1.0)  # any check is "too slow"
    raw = archive(cfg, {"dashboards/slow.yaml": SLOW}, base=None)
    for dry in (True, False):
        with pytest.raises(live.Refused) as e:
            live.push(cfg, raw, by=KEY, dry_run=dry)
        assert e.value.code == "too_slow_to_check"
    assert publish.revision_numbers(cfg) == [] and publish.live_current(cfg) is None
    assert publish.current_version(cfg) == 1 and manifest(cfg)["layer"]["kind"] == "repo"
    monkeypatch.setattr(live, "TOTAL_CHECK_S", 80.0)
    assert live.push(cfg, raw, by=KEY)["state"] == "live"
    monkeypatch.setattr(live, "TOTAL_CHECK_S", -1.0)
    live.rollback(cfg, repo=True, by=KEY)  # the project's own (signed) files are never held to it
    with pytest.raises(live.Refused) as e:
        live.rollback(cfg, revision=1, by=KEY)
    assert e.value.code == "too_slow_to_check" and publish.live_current(cfg) is None


def test_a_deploy_publishes_the_projects_files_when_the_live_layer_is_refused_under_the_new_release(app, monkeypatch):  # noqa: F811
    """Not only mistakes (SpecError): a live layer that, with the new release's apps, has too many dashboards."""
    cfg = cfg_of(app)
    live.push(cfg, archive(cfg, {"dashboards/days.yaml": DAYS.format(title="Days")}, base=None), by=KEY)
    before = len(manifest(cfg)["dashboards"])
    monkeypatch.setattr(publish, "MAX_DASHBOARDS", before - 1)  # the release's own dashboards fit, the live one does not
    res = publish.publish(cfg)
    assert res["live"]["state"] == "suspended" and res["live"]["problems"]
    assert manifest(cfg)["layer"]["kind"] == "repo"
    assert live.status(cfg)["live"]["state"] == "suspended"
