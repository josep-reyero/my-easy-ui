"""``easy-ui ios``: every command with a fake runner (no Xcode, no phone, no keychain, no network).

The fake runner answers only the commands a test sets up; anything else fails the test, so no real
``xcodebuild``, ``xcrun``, ``security`` or ``defaults`` can run. The app template is the stand-in in
``tests/fixtures/ios/template``; the recorded tool answers in ``tests/fixtures/ios`` are anonymised.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import plistlib
import re
import shutil
import stat
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import run_cli, run_cli_json

from easyui import cli, ios
from easyui.ios import RunResult

FIX = Path(__file__).parent / "fixtures" / "ios"
UDID = "00008120-000A1B2C3D4E5F60"
BUNDLE = "org.example.dashboards"
TEAM = "ABCDE12345"
NOW = dt.datetime(2026, 12, 2, 10, 0, tzinfo=dt.UTC).timestamp()
ORIGIN = "https://server.example-tailnet.ts.net"

XCODEBUILD, XCRUN, SECURITY = ios.XCODEBUILD, ios.XCRUN, ios.SECURITY


class FakeRunner:
    """Answers the commands it was told about (the last matching rule wins) and records every call."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.rules: list[tuple[list[str], dict[str, Any]]] = []

    def on(self, *prefix: str, rc: int = 0, out: str = "", err: str = "", json_file: str | None = None,
           timed_out: bool = False, effect: Callable[[list[str]], None] | None = None) -> None:
        self.rules.append((list(prefix), {"rc": rc, "out": out, "err": err, "json_file": json_file,
                                          "timed_out": timed_out, "effect": effect}))

    def run(self, argv: list[str], *, timeout: float, log: Path | None = None) -> RunResult:
        assert timeout > 0
        self.calls.append(list(argv))
        for prefix, r in reversed(self.rules):
            if argv[: len(prefix)] == prefix:
                if r["json_file"]:
                    target = Path(argv[argv.index("--json-output") + 1])
                    target.write_text((FIX / r["json_file"]).read_text())
                if r["effect"]:
                    r["effect"](argv)
                if log is not None:
                    Path(log).write_text(r["out"])
                return RunResult(list(argv), r["rc"], r["out"], r["err"], r["timed_out"])
        raise AssertionError(f"a command the test did not expect: {argv}")

    def called(self, *prefix: str) -> list[list[str]]:
        return [c for c in self.calls if c[: len(prefix)] == list(prefix)]


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    return h


@pytest.fixture(autouse=True)
def fake_mac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, home: Path) -> FakeRunner:
    template = tmp_path / "template"
    shutil.copytree(FIX / "template", template)
    runner = FakeRunner()
    monkeypatch.setattr(ios, "PLATFORM", "darwin")
    monkeypatch.setattr(ios, "TEMPLATE_DIR", template)
    monkeypatch.setattr(ios, "RUNNER", runner)
    monkeypatch.setattr(ios, "_now", lambda: NOW)

    def no_network(url: str, **k: Any) -> tuple[int, bytes]:
        raise AssertionError(f"a network call the test did not expect: {url}")

    monkeypatch.setattr(ios, "http_get", no_network)
    monkeypatch.setattr(cli, "COMMAND_MODULES", (*cli.COMMAND_MODULES, "easyui.ios"))
    return runner


def healthy(r: FakeRunner, *, team_cert: bool = False) -> None:
    """A Mac with Xcode 16, the iOS platform, a signed-in account and one paired iPhone."""
    r.on("/usr/bin/sw_vers", out="15.1\n")
    r.on(XCODEBUILD, "-version", out="Xcode 16.1\nBuild version 16B40\n")
    r.on("/usr/bin/xcode-select", out="/Applications/Xcode.app/Contents/Developer\n")
    r.on(XCODEBUILD, "-license", "check")
    r.on(XCODEBUILD, "-showsdks", out="iOS SDKs:\n\tiOS 18.1 \t-sdk iphoneos18.1\n")
    r.on(SECURITY, "find-identity", out=(FIX / "security-find-identity.txt").read_text())
    r.on(SECURITY, "find-certificate", out=_cert_pem(TEAM) if team_cert else "", rc=0 if team_cert else 44)
    r.on("/usr/bin/defaults", rc=1)
    r.on(XCRUN, "devicectl", "list", "devices", json_file="devicectl-list-devices.json")
    r.on(XCRUN, "devicectl", "device", "info", "details", json_file="devicectl-list-devices.json")


def _cert_pem(ou: str, cn: str = "Apple Development: Example Owner (QWERTY1234)") -> str:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn),
                      x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, ou),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Example Owner")])
    when = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(when).not_valid_after(when + dt.timedelta(days=365))
            .sign(key, hashes.SHA256()))
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def ios_dir(home: Path) -> Path:
    return home / "Library" / "Application Support" / "easy-ui" / "ios"


def do_init(r: FakeRunner, *extra: str) -> dict[str, Any]:
    r.on(SECURITY, "find-certificate", rc=44)
    r.on("/usr/bin/defaults", rc=1)
    code, data = run_cli_json("ios", "init", "--bundle-id", BUNDLE, "--team", TEAM, *extra)
    assert code == 0, data
    return data


def add_project(monkeypatch: pytest.MonkeyPatch, origin: str = ORIGIN, title: str = "My project") -> None:
    monkeypatch.setattr(ios, "http_get", lambda url, **k: (200, json.dumps(
        {"signed_in": False, "app": {"name": "demo", "title": title, "accent": "#2a7a4b"}}).encode()))
    code, data = run_cli_json("ios", "projects", "add", "--origin", origin)
    assert code == 0, data


def build_ok(r: FakeRunner, *, profile: bytes | None = None) -> None:
    """xcodebuild succeeds and leaves a signed app with a provisioning profile."""

    def make_app(argv: list[str]) -> None:
        derived = Path(argv[argv.index("-derivedDataPath") + 1])
        kind = "Release-iphonesimulator" if "CODE_SIGNING_ALLOWED=NO" in argv else "Release-iphoneos"
        app = derived / "Build" / "Products" / kind / "EasyDashboards.app"
        app.mkdir(parents=True, exist_ok=True)
        if kind == "Release-iphoneos":
            (app / "embedded.mobileprovision").write_bytes(b"signed blob")

    r.on(XCODEBUILD, "-project", out=(FIX / "xcodebuild-build-ok.log").read_text(), effect=make_app)
    r.on(SECURITY, "cms", "-D", "-i", out=(profile or (FIX / "embedded-profile.plist").read_bytes()).decode())


def ready(r: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> Path:
    healthy(r)
    do_init(r)
    add_project(monkeypatch)
    return ios_dir(Path.home())


# ---------------------------------------------------------------- everywhere


@pytest.mark.parametrize("argv", [["doctor"], ["init", "--bundle-id", BUNDLE], ["projects"], ["projects", "list"],
                                  ["projects", "add", "--origin", ORIGIN], ["projects", "remove", "--origin", ORIGIN],
                                  ["build"], ["install"], ["status"], ["test"]])
def test_every_command_refuses_off_macos(argv: list[str], fake_mac: FakeRunner,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ios, "PLATFORM", "linux")
    code, data = run_cli_json("ios", *argv)
    assert code == 5
    assert data["error"]["code"] == "not_macos"
    assert fake_mac.calls == []


def test_without_a_subcommand_it_says_what_to_do() -> None:
    code, data = run_cli_json("ios")
    assert code == 2
    assert "doctor" in data["error"]["message"]


def test_install_has_no_renewal_rule_in_this_version() -> None:
    code, data = run_cli_json("ios", "install", "--if-expiring-within", "2d")
    assert code == 2


def test_the_ios_command_is_planned_in_the_cli_once_registered() -> None:
    parser, problems = cli.build_parser()
    assert problems == []
    sub = next(a for a in parser._actions if getattr(a, "dest", None) == "command")
    assert "ios" in sub.choices


# ---------------------------------------------------------------- the runner


def test_real_runner_runs_without_a_shell_and_reports_exit_and_output(tmp_path: Path) -> None:
    res = ios.Runner().run([sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr); "
                            "sys.exit(3)"], timeout=30)
    assert (res.returncode, res.output.strip(), res.errors.strip(), res.timed_out) == (3, "out", "err", False)
    log = tmp_path / "x.log"
    res = ios.Runner().run([sys.executable, "-c", "import sys; print('a'); print('b', file=sys.stderr)"],
                           timeout=30, log=log)
    assert res.returncode == 0
    assert sorted(log.read_text().split()) == ["a", "b"]


def test_real_runner_kills_the_whole_group_on_timeout(tmp_path: Path) -> None:
    import time

    marker = tmp_path / "child-alive"
    child = tmp_path / "child.py"
    child.write_text(f"import time\ntime.sleep(2)\nopen({str(marker)!r}, 'w').write('x')\n")
    parent = tmp_path / "parent.py"
    parent.write_text(f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, {str(child)!r}])\n"
                      "time.sleep(60)\n")
    started = time.monotonic()
    res = ios.Runner().run([sys.executable, str(parent)], timeout=0.5)
    assert res.timed_out
    assert time.monotonic() - started < 10
    time.sleep(2.5)
    assert not marker.exists(), "the child of the timed-out program kept running"


def test_real_runner_reports_a_missing_program() -> None:
    res = ios.Runner().run(["/nonexistent/tool-for-test"], timeout=5)
    assert res.returncode == 127
    assert "could not be started" in res.errors


# ---------------------------------------------------------------- doctor


IDS = ["macos", "xcode", "xcode_selected", "xcode_license", "ios_platform", "apple_account", "codesign_access",
       "team", "device_paired", "developer_mode", "device_reachable", "developer_trusted", "app_installed",
       "profile_expiry"]


def test_doctor_on_a_ready_mac(fake_mac: FakeRunner) -> None:
    healthy(fake_mac)
    code, data = run_cli_json("ios", "doctor")
    assert code == 0, data
    assert [i["id"] for i in data["items"]] == IDS
    by = {i["id"]: i for i in data["items"]}
    assert by["xcode"]["status"] == "ok"
    assert by["device_paired"]["status"] == "ok"
    assert by["developer_mode"]["status"] == "ok"
    assert by["device_reachable"]["status"] == "ok"
    assert data["device"] == UDID
    assert data["ok"] is True
    assert fake_mac.called(XCRUN, "devicectl", "list", "devices")[0][:4] == [XCRUN, "devicectl", "list", "devices"]
    assert fake_mac.called(XCRUN, "devicectl", "device", "info", "details", "--device", UDID)


def test_doctor_without_a_paired_iphone_asks_for_the_cable(fake_mac: FakeRunner, tmp_path: Path) -> None:
    healthy(fake_mac)
    empty = tmp_path / "none.json"
    empty.write_text(json.dumps({"info": {"outcome": "success"}, "result": {"devices": []}}))
    fake_mac.on(XCRUN, "devicectl", "list", "devices",
                effect=lambda argv: shutil.copy(empty, argv[argv.index("--json-output") + 1]))
    code, data = run_cli_json("ios", "doctor")
    assert code == 6
    by = {i["id"]: i for i in data["items"]}
    assert by["device_paired"]["status"] == "fail"
    assert by["device_paired"]["needs_human"] is True
    assert by["device_paired"]["fix"] == ios.SAY_CABLE
    assert by["developer_mode"]["status"] == "warn"


def test_doctor_without_xcode_checks_nothing_that_needs_it(fake_mac: FakeRunner) -> None:
    healthy(fake_mac)
    fake_mac.on(XCODEBUILD, "-version", rc=1, out="xcode-select: error: tool 'xcodebuild' requires Xcode")
    fake_mac.on("/usr/bin/xcode-select", out="/Library/Developer/CommandLineTools\n")
    code, data = run_cli_json("ios", "doctor")
    assert code == 6
    by = {i["id"]: i for i in data["items"]}
    assert (by["xcode"]["status"], by["xcode"]["fix"]) == ("fail", ios.SAY_XCODE)
    assert by["xcode_selected"]["status"] == "fail"
    for id_ in ("xcode_license", "ios_platform", "device_paired", "developer_mode", "device_reachable"):
        assert by[id_]["status"] == "warn"
    assert not fake_mac.called(XCRUN)
    assert not fake_mac.called(XCODEBUILD, "-license")


def test_doctor_old_xcode_fails(fake_mac: FakeRunner) -> None:
    healthy(fake_mac)
    fake_mac.on(XCODEBUILD, "-version", out="Xcode 15.4\nBuild version 15F31d\n")
    code, data = run_cli_json("ios", "doctor")
    assert code == 6
    assert {i["id"]: i for i in data["items"]}["xcode"]["why"].startswith("Xcode 15.4")


def test_doctor_developer_mode_off(fake_mac: FakeRunner) -> None:
    healthy(fake_mac)
    fake_mac.on(XCRUN, "devicectl", "device", "info", "details", json_file="devicectl-details-devmode-off.json")
    code, data = run_cli_json("ios", "doctor")
    assert code == 6
    item = {i["id"]: i for i in data["items"]}["developer_mode"]
    assert (item["status"], item["needs_human"], item["fix"]) == ("fail", True, ios.SAY_DEVELOPER_MODE)


def test_doctor_license_and_platform(fake_mac: FakeRunner) -> None:
    healthy(fake_mac)
    fake_mac.on(XCODEBUILD, "-license", "check", rc=1)
    fake_mac.on(XCODEBUILD, "-showsdks", out="macOS SDKs:\n\tmacOS 15.1 \t-sdk macosx15.1\n")
    code, data = run_cli_json("ios", "doctor")
    by = {i["id"]: i for i in data["items"]}
    assert code == 6
    assert (by["xcode_license"]["status"], by["ios_platform"]["status"]) == ("fail", "fail")


def test_doctor_no_account_yet_is_a_warning_not_a_failure(fake_mac: FakeRunner) -> None:
    healthy(fake_mac)
    fake_mac.on(SECURITY, "find-identity", out="     0 valid identities found\n")
    code, data = run_cli_json("ios", "doctor")
    assert code == 0
    item = {i["id"]: i for i in data["items"]}["apple_account"]
    assert item["status"] == "warn"
    assert "not signed yet" in item["why"]


def test_doctor_several_teams_is_for_the_agent(fake_mac: FakeRunner) -> None:
    healthy(fake_mac)
    fake_mac.on("/usr/bin/defaults", "export", "com.apple.dt.Xcode", "-",
                out=(FIX / "xcode-defaults.plist").read_text())
    code, data = run_cli_json("ios", "doctor")
    item = {i["id"]: i for i in data["items"]}["team"]
    assert code == 1
    assert item["status"] == "fail" and item["needs_human"] is False
    assert "ABCDE12345" in item["why"] and "ZYXWV98765" in item["why"]


def test_doctor_reports_the_password_window_and_untrusted_developer_from_the_last_runs(
        fake_mac: FakeRunner, home: Path) -> None:
    healthy(fake_mac)
    last = home / ".config" / "easy-ui" / "ios-last.json"
    last.parent.mkdir(parents=True)
    last.write_text(json.dumps({"build": {"at": 1, "exit": 6, "code": "codesign_access"},
                                "launch": {"at": 1, "exit": 6, "code": "developer_trusted"}}))
    code, data = run_cli_json("ios", "doctor")
    by = {i["id"]: i for i in data["items"]}
    assert code == 6
    assert (by["codesign_access"]["status"], by["codesign_access"]["fix"]) == ("fail", ios.SAY_CODESIGN)
    assert (by["developer_trusted"]["status"], by["developer_trusted"]["fix"]) == ("fail", ios.SAY_TRUST)


def test_doctor_unreachable_iphone(fake_mac: FakeRunner, tmp_path: Path) -> None:
    healthy(fake_mac)
    doc = json.loads((FIX / "devicectl-list-devices.json").read_text())
    doc["result"]["devices"][0]["connectionProperties"]["tunnelState"] = "unavailable"
    doc["result"]["devices"][0]["connectionProperties"].pop("transportType")
    alt = tmp_path / "unavailable.json"
    alt.write_text(json.dumps(doc))
    fake_mac.on(XCRUN, "devicectl", "list", "devices",
                effect=lambda argv: shutil.copy(alt, argv[argv.index("--json-output") + 1]))
    code, data = run_cli_json("ios", "doctor")
    item = {i["id"]: i for i in data["items"]}["device_reachable"]
    assert code == 6
    assert (item["status"], item["fix"]) == ("fail", ios.SAY_UNLOCK)


def test_doctor_warns_two_days_before_expiry(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch,
                                             home: Path) -> None:
    ready(fake_mac, monkeypatch)
    state = home / ".config" / "easy-ui" / "ios-state.json"
    state.write_text(json.dumps({"bundle_id": BUNDLE, "version": "0.1.0", "build": "202612010900",
                                 "profile_expires": "2026-12-03T09:00:00Z"}))
    code, data = run_cli_json("ios", "doctor")
    by = {i["id"]: i for i in data["items"]}
    assert code == 0
    assert by["app_installed"]["status"] == "ok"
    assert by["profile_expiry"]["status"] == "warn"
    state.write_text(json.dumps({"bundle_id": BUNDLE, "profile_expires": "2026-12-01T09:00:00Z"}))
    code, data = run_cli_json("ios", "doctor")
    assert {i["id"]: i for i in data["items"]}["profile_expiry"]["status"] == "fail"
    assert code == 1


def test_doctor_text_names_the_next_step(fake_mac: FakeRunner) -> None:
    healthy(fake_mac)
    fake_mac.on(XCRUN, "devicectl", "device", "info", "details", json_file="devicectl-details-devmode-off.json")
    code, out, _err = run_cli("ios", "doctor")
    assert code == 6
    assert f"Next: {ios.SAY_DEVELOPER_MODE}" in out


# ---------------------------------------------------------------- init


def test_init_makes_the_project_with_the_owner_values_only_in_local_xcconfig(fake_mac: FakeRunner,
                                                                            home: Path) -> None:
    before = ios.template_sha256(ios.TEMPLATE_DIR)
    listing = sorted(p.relative_to(ios.TEMPLATE_DIR).as_posix() for p in ios.TEMPLATE_DIR.rglob("*"))
    data = do_init(fake_mac, "--display-name", "My Dashboards")
    d = ios_dir(home)
    assert data["dir"] == str(d)
    assert (data["bundle_id"], data["team"], data["template"]) == (BUNDLE, TEAM, before)
    local = (d / "Local.xcconfig").read_text()
    assert f"PRODUCT_BUNDLE_IDENTIFIER = {BUNDLE}" in local
    assert f"DEVELOPMENT_TEAM = {TEAM}" in local
    assert "INFOPLIST_KEY_CFBundleDisplayName = My Dashboards" in local
    assert f"MARKETING_VERSION = {ios.__version__}" in local
    assert stat.S_IMODE((d / "Local.xcconfig").stat().st_mode) == 0o600
    for rel in ("EasyDashboards.xcodeproj/project.pbxproj", "Base.xcconfig", "EasyDashboards/EasyDashboardsApp.swift",
                "EasyDashboards/Projects.json"):
        assert (d / rel).read_bytes() == (ios.TEMPLATE_DIR / rel).read_bytes()
    icon = (d / ios.ICON_SET / ios.ICON_FILE).read_bytes()
    assert icon[:8] == b"\x89PNG\r\n\x1a\n" and int.from_bytes(icon[16:20], "big") == 1024
    assert json.loads((d / ios.ICON_SET / "Contents.json").read_text())["images"][0]["filename"] == ios.ICON_FILE
    assert icon == ios.appicon.render_png(1024, accent=ios.appicon.DEFAULT_ACCENT)
    marker = json.loads((d / ".easyui-ios.json").read_text())
    assert marker["template"] == before and marker["easyui"] == ios.__version__
    # The package's template is never written to.
    assert ios.template_sha256(ios.TEMPLATE_DIR) == before
    assert sorted(p.relative_to(ios.TEMPLATE_DIR).as_posix() for p in ios.TEMPLATE_DIR.rglob("*")) == listing
    assert not (ios.TEMPLATE_DIR / "Local.xcconfig").exists()
    for f in ios.TEMPLATE_DIR.rglob("*"):
        if f.is_file():
            assert BUNDLE not in f.read_text(errors="replace") and TEAM not in f.read_text(errors="replace")
    cfg = tomllib.loads((home / ".config" / "easy-ui" / "ios.toml").read_text())
    assert (cfg["bundle_id"], cfg["team"], cfg["display_name"]) == (BUNDLE, TEAM, "My Dashboards")
    assert stat.S_IMODE((home / ".config" / "easy-ui" / "ios.toml").stat().st_mode) == 0o600


def test_init_again_keeps_projects_json_build_and_the_owner_lines_of_local_xcconfig(fake_mac: FakeRunner,
                                                                                    home: Path) -> None:
    do_init(fake_mac)
    d = ios_dir(home)
    (d / "EasyDashboards" / "Projects.json").write_text('{"projects": [{"origin": "kept"}]}')
    (d / "build").mkdir()
    (d / "build" / "something").write_text("x")
    with open(d / "Local.xcconfig", "a") as f:
        f.write("OTHER_SWIFT_FLAGS = -DEXAMPLE\n")
    (d / "Base.xcconfig").write_text("changed by hand\n")
    code, data = run_cli_json("ios", "init", "--display-name", "Dash")
    assert code == 0, data
    assert "EasyDashboards/Projects.json" in data["kept"] and "build/" in data["kept"]
    assert "Local.xcconfig" in data["kept"]
    assert (d / "EasyDashboards" / "Projects.json").read_text() == '{"projects": [{"origin": "kept"}]}'
    assert (d / "build" / "something").read_text() == "x"
    assert (d / "Base.xcconfig").read_bytes() == (ios.TEMPLATE_DIR / "Base.xcconfig").read_bytes()
    local = (d / "Local.xcconfig").read_text()
    assert "OTHER_SWIFT_FLAGS = -DEXAMPLE" in local
    assert "INFOPLIST_KEY_CFBundleDisplayName = Dash" in local
    assert local.count("PRODUCT_BUNDLE_IDENTIFIER") == 1
    assert data["bundle_id"] == BUNDLE and data["team"] == TEAM  # remembered from ios.toml


def test_init_removes_files_a_newer_template_no_longer_has(fake_mac: FakeRunner, home: Path) -> None:
    do_init(fake_mac)
    d = ios_dir(home)
    (ios.TEMPLATE_DIR / "EasyDashboards" / "Model" / "Project.swift").unlink()
    (ios.TEMPLATE_DIR / "EasyDashboards" / "Model" / "Store.swift").write_text("// newer\n")
    code, data = run_cli_json("ios", "init")
    assert code == 0, data
    assert data["removed"] == ["EasyDashboards/Model/Project.swift"]
    assert not (d / "EasyDashboards" / "Model" / "Project.swift").exists()
    assert (d / "EasyDashboards" / "Model" / "Store.swift").read_text() == "// newer\n"


def test_init_refuses_a_folder_inside_a_git_work_tree(fake_mac: FakeRunner, home: Path) -> None:
    repo = home / "code" / "repo"
    (repo / ".git").mkdir(parents=True)
    code, data = run_cli_json("ios", "init", "--bundle-id", BUNDLE, "--team", TEAM, "--dir", str(repo / "ios"))
    assert code == 5
    assert data["error"]["code"] == "inside_repo"
    assert not (repo / "ios").exists()


def test_init_refuses_a_folder_outside_home(fake_mac: FakeRunner, tmp_path: Path) -> None:
    code, data = run_cli_json("ios", "init", "--bundle-id", BUNDLE, "--team", TEAM, "--dir", str(tmp_path / "out"))
    assert code == 5
    assert data["error"]["code"] == "outside_home"


def test_init_refuses_a_folder_with_files_it_did_not_make(fake_mac: FakeRunner, home: Path) -> None:
    d = home / "stuff"
    d.mkdir()
    (d / "notes.txt").write_text("mine")
    code, data = run_cli_json("ios", "init", "--bundle-id", BUNDLE, "--team", TEAM, "--dir", str(d))
    assert code == 5
    assert data["error"]["code"] == "dir_not_ours"
    assert sorted(os.listdir(d)) == ["notes.txt"]


def test_init_never_writes_through_a_link(fake_mac: FakeRunner, home: Path, tmp_path: Path) -> None:
    do_init(fake_mac)
    d = ios_dir(home)
    outside = tmp_path / "outside"
    outside.mkdir()
    shutil.rmtree(d / "EasyDashboards" / "Model")
    (d / "EasyDashboards" / "Model").symlink_to(outside)
    code, data = run_cli_json("ios", "init")
    assert code == 5
    assert data["error"]["code"] == "link_in_dir"
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("bundle", ["dashboards", "org..x", "org.example/x", "org.example.dash board", "-"])
def test_init_bad_bundle_id(fake_mac: FakeRunner, bundle: str) -> None:
    code, data = run_cli_json("ios", "init", "--bundle-id", bundle, "--team", TEAM)
    assert code == 2
    assert data["error"]["code"] == "bad_bundle_id"


def test_init_needs_a_bundle_id_the_first_time(fake_mac: FakeRunner) -> None:
    code, data = run_cli_json("ios", "init", "--team", TEAM)
    assert code == 2
    assert data["error"]["code"] == "bundle_id_missing"


@pytest.mark.parametrize(("opt", "value", "word"), [("--team", "abc", "bad_team"),
                                                    ("--display-name", "a//b", "bad_display_name"),
                                                    ("--display-name", "x" * 31, "bad_display_name")])
def test_init_bad_team_or_name(fake_mac: FakeRunner, opt: str, value: str, word: str) -> None:
    code, data = run_cli_json("ios", "init", "--bundle-id", BUNDLE, "--team", TEAM, opt, value)
    assert code == 2
    assert data["error"]["code"] == word


def test_init_reads_the_team_from_the_development_certificate(fake_mac: FakeRunner, home: Path) -> None:
    fake_mac.on(SECURITY, "find-certificate", "-a", "-c", "Apple Development", "-p", out=_cert_pem(TEAM))
    code, data = run_cli_json("ios", "init", "--bundle-id", BUNDLE)
    assert code == 0, data
    assert data["team"] == TEAM
    assert f"DEVELOPMENT_TEAM = {TEAM}" in (ios_dir(home) / "Local.xcconfig").read_text()


def test_init_without_any_team_leaves_it_out(fake_mac: FakeRunner, home: Path) -> None:
    fake_mac.on(SECURITY, "find-certificate", rc=44)
    fake_mac.on("/usr/bin/defaults", rc=1)
    code, data = run_cli_json("ios", "init", "--bundle-id", BUNDLE)
    assert code == 0, data
    assert data["team"] is None
    assert "DEVELOPMENT_TEAM" not in (ios_dir(home) / "Local.xcconfig").read_text()


def test_init_with_several_teams_stops_and_lists_them(fake_mac: FakeRunner, home: Path) -> None:
    fake_mac.on(SECURITY, "find-certificate", rc=44)
    fake_mac.on("/usr/bin/defaults", "export", "com.apple.dt.Xcode", "-",
                out=(FIX / "xcode-defaults.plist").read_text())
    code, data = run_cli_json("ios", "init", "--bundle-id", BUNDLE)
    assert code == 6
    assert data["error"]["code"] == "several_teams"
    assert [t["team"] for t in data["error"]["teams"]] == ["ABCDE12345", "ZYXWV98765"]
    assert "--team" in data["error"]["hint"]
    assert not ios_dir(home).exists()


def test_init_without_the_template_in_the_package(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch,
                                                  tmp_path: Path) -> None:
    monkeypatch.setattr(ios, "TEMPLATE_DIR", tmp_path / "missing")
    code, data = run_cli_json("ios", "init", "--bundle-id", BUNDLE, "--team", TEAM)
    assert code == 1
    assert data["error"]["code"] == "template_missing"


# ---------------------------------------------------------------- projects


@pytest.mark.parametrize("origin", ["http://server.example-tailnet.ts.net", "https://server.example-tailnet.ts.net/x",
                                    "https://server.example-tailnet.ts.net:8443", "https://u@server.example.ts.net",
                                    "https://server.example.ts.net/?a=1", "https://server.example.ts.net#frag",
                                    "server.example.ts.net", "https://localhost", "https://bad_host.example.net",
                                    "javascript://x.example.net"])
def test_projects_add_refuses_anything_but_an_https_host(fake_mac: FakeRunner, origin: str, home: Path) -> None:
    code, data = run_cli_json("ios", "projects", "add", "--origin", origin)
    assert code == 2, data
    assert data["error"]["code"] == "bad_origin"
    assert not (home / ".config" / "easy-ui" / "ios.toml").exists()


def test_projects_add_list_remove(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    seen = []
    monkeypatch.setattr(ios, "http_get", lambda url, **k: (seen.append(url), (200, json.dumps(
        {"signed_in": False, "app": {"name": "demo", "title": "My project", "accent": "#2a7a4b"}}).encode()))[1])
    code, data = run_cli_json("ios", "projects", "add", "--origin", "https://Server.Example-Tailnet.ts.net:443/")
    assert code == 0, data
    assert seen == [ORIGIN + "/api/session"]
    assert data["reachable"] is True
    assert data["projects"] == [{"origin": ORIGIN, "title": "My project", "accent": "#2a7a4b"}]
    code, data = run_cli_json("ios", "projects", "add", "--origin", ORIGIN, "--title", "Renamed")
    assert data["projects"] == [{"origin": ORIGIN, "title": "Renamed", "accent": "#2a7a4b"}]
    code, data = run_cli_json("ios", "projects")
    assert (code, data) == (0, {"projects": [{"origin": ORIGIN, "title": "Renamed", "accent": "#2a7a4b"}]})
    assert run_cli_json("ios", "projects", "list")[1] == data
    path = home / ".config" / "easy-ui" / "ios.toml"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert tomllib.loads(path.read_text())["projects"][0]["origin"] == ORIGIN
    code, data = run_cli_json("ios", "projects", "remove", "--origin", ORIGIN)
    assert (code, data["projects"]) == (0, [])
    code, data = run_cli_json("ios", "projects", "remove", "--origin", ORIGIN)
    assert code == 3 and data["error"]["code"] == "unknown_project"


def test_projects_add_keeps_an_origin_that_does_not_answer(fake_mac: FakeRunner,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    def down(url: str, **k: Any) -> tuple[int, bytes]:
        raise OSError("nodename nor servname provided")

    monkeypatch.setattr(ios, "http_get", down)
    code, data = run_cli_json("ios", "projects", "add", "--origin", ORIGIN)
    assert code == 0
    assert data["reachable"] is False
    assert "Tailscale" in data["hint"]
    assert data["projects"][0]["title"] == "server"
    monkeypatch.setattr(ios, "http_get", lambda url, **k: (200, b"<html>not easy-ui</html>"))
    code, data = run_cli_json("ios", "projects", "add", "--origin", "https://other.example-tailnet.ts.net")
    assert data["reachable"] is False


def test_projects_titles_are_safe_text(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    monkeypatch.setattr(ios, "http_get", lambda url, **k: (200, json.dumps(
        {"signed_in": False, "app": {"title": 'Quote " back\\ \x1b[2J', "accent": "red"}}).encode()))
    code, data = run_cli_json("ios", "projects", "add", "--origin", ORIGIN)
    assert code == 0
    assert data["projects"][0] == {"origin": ORIGIN, "title": "server", "accent": None}
    code, data = run_cli_json("ios", "projects", "add", "--origin", ORIGIN, "--title", 'My "fitness" \\ dash')
    assert code == 0
    assert tomllib.loads((home / ".config" / "easy-ui" / "ios.toml").read_text())["projects"][0]["title"] == \
        'My "fitness" \\ dash'
    code, data = run_cli_json("ios", "projects", "add", "--origin", ORIGIN, "--title", "bad\x07bell")
    assert code == 2 and data["error"]["code"] == "bad_title"


# ---------------------------------------------------------------- build


def test_build_runs_xcodebuild_exactly_and_bakes_the_projects(fake_mac: FakeRunner,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    d = ready(fake_mac, monkeypatch)
    build_ok(fake_mac)
    code, data = run_cli_json("ios", "build")
    assert code == 0, data
    stamp = dt.datetime.fromtimestamp(NOW).strftime("%Y%m%d%H%M")
    [argv] = fake_mac.called(XCODEBUILD, "-project")
    assert argv == [XCODEBUILD, "-project", str(d / "EasyDashboards.xcodeproj"), "-scheme", "EasyDashboards",
                    "-configuration", "Release", "-destination", f"id={UDID}", "-derivedDataPath", str(d / "build"),
                    "-allowProvisioningUpdates", "-allowProvisioningDeviceRegistration",
                    f"CURRENT_PROJECT_VERSION={stamp}", "build"]
    app = d / "build" / "Build" / "Products" / "Release-iphoneos" / "EasyDashboards.app"
    assert fake_mac.called(SECURITY, "cms") == [[SECURITY, "cms", "-D", "-i", str(app / "embedded.mobileprovision")]]
    assert data["app_path"] == str(app)
    assert (data["bundle_id"], data["build"], data["profile_expires"]) == (BUNDLE, stamp, "2026-12-08T09:00:00Z")
    baked = json.loads((d / "EasyDashboards" / "Projects.json").read_text())
    assert baked == {"projects": [{"origin": ORIGIN, "title": "My project", "accent": "#2a7a4b"}]}
    assert Path(data["log"]).read_text() == (FIX / "xcodebuild-build-ok.log").read_text()
    # The one paired iPhone was picked and remembered.
    assert tomllib.loads((Path.home() / ".config" / "easy-ui" / "ios.toml").read_text())["device"] == UDID


def test_build_for_the_simulator_needs_no_signing(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    ready(fake_mac, monkeypatch)
    build_ok(fake_mac)
    fake_mac.calls.clear()
    code, data = run_cli_json("ios", "build", "--simulator")
    assert code == 0, data
    [argv] = fake_mac.called(XCODEBUILD, "-project")
    assert argv[argv.index("-destination") + 1] == "generic/platform=iOS Simulator"
    assert "CODE_SIGNING_ALLOWED=NO" in argv and "-allowProvisioningUpdates" not in argv
    assert data["profile_expires"] is None
    assert not fake_mac.called(SECURITY) and not fake_mac.called(XCRUN)
    assert data["app_path"].endswith("Release-iphonesimulator/EasyDashboards.app")


def test_build_before_init_or_without_projects(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    healthy(fake_mac)
    code, data = run_cli_json("ios", "build")
    assert (code, data["error"]["code"]) == (3, "not_initialised")
    do_init(fake_mac)
    code, data = run_cli_json("ios", "build", "--device", UDID)
    assert (code, data["error"]["code"]) == (3, "no_projects")
    assert not fake_mac.called(XCODEBUILD, "-project")


def test_build_device_and_simulator_together_is_a_usage_error(fake_mac: FakeRunner) -> None:
    code, data = run_cli_json("ios", "build", "--device", UDID, "--simulator")
    assert code == 2


@pytest.mark.parametrize(("log", "exit_code", "word"), [
    ("xcodebuild-no-team.log", 6, "apple_account"),
    ("xcodebuild-app-id-limit.log", 6, "app_id_limit"),
    ("xcodebuild-bundle-taken.log", 6, "bundle_id_taken"),
    ("xcodebuild-not-connected.log", 75, "device_not_connected"),
    ("xcodebuild-unknown.log", 1, "build_failed"),
])
def test_build_failures_in_plain_words(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch, home: Path,
                                       log: str, exit_code: int, word: str) -> None:
    ready(fake_mac, monkeypatch)
    fake_mac.on(XCODEBUILD, "-project", rc=65, out=(FIX / log).read_text())
    code, data = run_cli_json("ios", "build")
    assert code == exit_code
    err = data["error"]
    assert err["code"] == word
    assert err["log_tail"] == (FIX / log).read_text().rstrip("\n").splitlines()[-40:]
    assert Path(err["log"]).is_file()
    last = json.loads((home / ".config" / "easy-ui" / "ios-last.json").read_text())
    assert (last["build"]["exit"], last["build"]["code"]) == (exit_code, word)


def test_build_no_team_names_the_xcode_account_step(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    ready(fake_mac, monkeypatch)
    fake_mac.on(XCODEBUILD, "-project", rc=65, out=(FIX / "xcodebuild-no-team.log").read_text())
    _code, data = run_cli_json("ios", "build")
    assert ios.SAY_APPLE_ACCOUNT in data["error"]["hint"]


def test_build_compile_errors_are_listed(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    ready(fake_mac, monkeypatch)
    fake_mac.on(XCODEBUILD, "-project", rc=65, out=(FIX / "xcodebuild-compile-errors.log").read_text())
    code, data = run_cli_json("ios", "build")
    assert code == 1
    assert data["error"]["code"] == "compile_failed"
    assert data["error"]["problems"] == [
        {"file": "/tmp/example/EasyDashboards/Views/ProjectView.swift", "line": 42,
         "message": "cannot find 'webVeiw' in scope"},
        {"file": "/tmp/example/EasyDashboards/Model/OriginRules.swift", "line": 7,
         "message": "missing return in global function expected to return 'Bool'"}]


def test_build_timeout_at_codesign_waits_for_the_owner(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch,
                                                       home: Path) -> None:
    ready(fake_mac, monkeypatch)
    fake_mac.on(XCODEBUILD, "-project", rc=-9, timed_out=True,
                out=(FIX / "xcodebuild-codesign-hang.log").read_text())
    code, data = run_cli_json("ios", "build")
    assert code == 6
    assert data["error"]["code"] == "codesign_access"
    assert ios.SAY_CODESIGN in data["error"]["hint"]
    assert json.loads((home / ".config" / "easy-ui" / "ios-last.json").read_text())["build"]["code"] == \
        "codesign_access"


def test_build_timeout_elsewhere_is_a_plain_error(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    ready(fake_mac, monkeypatch)
    fake_mac.on(XCODEBUILD, "-project", rc=-9, timed_out=True,
                out=(FIX / "xcodebuild-compile-errors.log").read_text().split("/tmp")[0] + "CompileSwift normal x\n")
    code, data = run_cli_json("ios", "build")
    assert (code, data["error"]["code"]) == (1, "build_timeout")


def test_build_finds_the_team_once_xcode_knows_it(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch,
                                                  home: Path) -> None:
    healthy(fake_mac)
    fake_mac.on(SECURITY, "find-certificate", rc=44)
    fake_mac.on("/usr/bin/defaults", rc=1)
    assert run_cli_json("ios", "init", "--bundle-id", BUNDLE)[1]["team"] is None
    add_project(monkeypatch)
    fake_mac.on(SECURITY, "find-certificate", "-a", "-c", "Apple Development", "-p", out=_cert_pem(TEAM))
    build_ok(fake_mac)
    code, data = run_cli_json("ios", "build")
    assert code == 0, data
    assert f"DEVELOPMENT_TEAM = {TEAM}" in (ios_dir(home) / "Local.xcconfig").read_text()
    assert tomllib.loads((home / ".config" / "easy-ui" / "ios.toml").read_text())["team"] == TEAM


def test_build_with_several_paired_iphones_asks_which(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch,
                                                      tmp_path: Path) -> None:
    ready(fake_mac, monkeypatch)
    doc = json.loads((FIX / "devicectl-list-devices.json").read_text())
    second = json.loads(json.dumps(doc["result"]["devices"][0]))
    second["hardwareProperties"]["udid"] = "00008120-000F0F0F0F0F0F0F"
    doc["result"]["devices"].append(second)
    alt = tmp_path / "two.json"
    alt.write_text(json.dumps(doc))
    fake_mac.on(XCRUN, "devicectl", "list", "devices",
                effect=lambda argv: shutil.copy(alt, argv[argv.index("--json-output") + 1]))
    code, data = run_cli_json("ios", "build")
    assert (code, data["error"]["code"]) == (2, "several_devices")
    assert len(data["error"]["devices"]) == 2


def test_classify_build_failure_and_profile_expiry_directly() -> None:
    assert ios.profile_expiry((FIX / "embedded-profile.plist").read_bytes()) == "2026-12-08T09:00:00Z"
    assert ios.profile_expiry(b"not a plist") is None
    assert ios.profile_expiry(plistlib.dumps({"Name": "x"})) is None
    e = ios.classify_build_failure("x\nerror: errSecInternalComponent\n", timed_out=False)
    assert (e.exit_code, e.code) == (6, "codesign_access")


# ---------------------------------------------------------------- install


def test_install_builds_installs_and_launches(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch,
                                              home: Path) -> None:
    d = ready(fake_mac, monkeypatch)
    build_ok(fake_mac)
    fake_mac.on(XCRUN, "devicectl", "device", "install", "app", json_file="devicectl-install-ok.json")
    fake_mac.on(XCRUN, "devicectl", "device", "process", "launch", json_file="devicectl-launch-ok.json")
    code, data = run_cli_json("ios", "install", "--launch")
    assert code == 0, data
    app = d / "build" / "Build" / "Products" / "Release-iphoneos" / "EasyDashboards.app"
    [inst] = fake_mac.called(XCRUN, "devicectl", "device", "install")
    assert inst[:-1] == [XCRUN, "devicectl", "device", "install", "app", "--device", UDID, str(app), "--json-output"]
    [launch] = fake_mac.called(XCRUN, "devicectl", "device", "process", "launch")
    assert launch[:-1] == [XCRUN, "devicectl", "device", "process", "launch", "--device", UDID,
                           "--terminate-existing", BUNDLE, "--json-output"]
    assert data == {"installed": True, "skipped": False, "renewed": True, "device": UDID, "bundle_id": BUNDLE,
                    "version": ios.__version__, "build": data["build"], "profile_expires": "2026-12-08T09:00:00Z",
                    "launched": True}
    state = json.loads((home / ".config" / "easy-ui" / "ios-state.json").read_text())
    assert state == {"installed_at": int(NOW), "device": UDID, "bundle_id": BUNDLE, "version": ios.__version__,
                     "build": data["build"], "profile_expires": "2026-12-08T09:00:00Z",
                     "template": ios.template_sha256(ios.TEMPLATE_DIR)}
    # A second install with the same profile does not count as renewed.
    code, data = run_cli_json("ios", "install", "--no-build")
    assert code == 0, data
    assert data["renewed"] is False and data["launched"] is False


def test_install_on_a_locked_phone_leaves_the_state_alone(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch,
                                                          home: Path) -> None:
    ready(fake_mac, monkeypatch)
    build_ok(fake_mac)
    fake_mac.on(XCRUN, "devicectl", "device", "install", "app", rc=1, json_file="devicectl-install-locked.json")
    code, data = run_cli_json("ios", "install")
    assert code == 75
    assert data["error"]["code"] == "device_locked"
    assert ios.SAY_UNLOCK in data["error"]["hint"]
    assert not (home / ".config" / "easy-ui" / "ios-state.json").exists()


def test_install_with_developer_mode_off(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    ready(fake_mac, monkeypatch)
    build_ok(fake_mac)
    fake_mac.on(XCRUN, "devicectl", "device", "install", "app", rc=1, json_file="devicectl-install-devmode.json")
    code, data = run_cli_json("ios", "install")
    assert code == 6
    assert data["error"]["code"] == "developer_mode"
    assert ios.SAY_DEVELOPER_MODE in data["error"]["hint"]
    assert not (home / ".config" / "easy-ui" / "ios-state.json").exists()


def test_launch_of_an_untrusted_developer_needs_the_owner(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch,
                                                          home: Path) -> None:
    ready(fake_mac, monkeypatch)
    build_ok(fake_mac)
    fake_mac.on(XCRUN, "devicectl", "device", "install", "app", json_file="devicectl-install-ok.json")
    fake_mac.on(XCRUN, "devicectl", "device", "process", "launch", rc=1, json_file="devicectl-launch-untrusted.json")
    code, data = run_cli_json("ios", "install", "--launch")
    assert code == 6
    assert data["error"]["code"] == "developer_trusted"
    assert ios.SAY_TRUST in data["error"]["hint"]
    assert data["error"]["message"].startswith("The app is on the iPhone, but it did not open")
    assert (home / ".config" / "easy-ui" / "ios-state.json").exists()  # the install itself worked
    code, data = run_cli_json("ios", "doctor")
    assert {i["id"]: i for i in data["items"]}["developer_trusted"]["status"] == "fail"


def test_install_devicectl_timeout_and_unknown_failure(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    ready(fake_mac, monkeypatch)
    build_ok(fake_mac)
    fake_mac.on(XCRUN, "devicectl", "device", "install", "app", rc=-9, timed_out=True)
    code, data = run_cli_json("ios", "install")
    assert (code, data["error"]["code"]) == (75, "device_unreachable")
    fake_mac.on(XCRUN, "devicectl", "device", "install", "app", rc=1, err="something odd\n")
    code, data = run_cli_json("ios", "install")
    assert (code, data["error"]["code"]) == (1, "devicectl_failed")
    assert data["error"]["log_tail"] == ["something odd"]


def test_install_no_build_without_a_build(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    ready(fake_mac, monkeypatch)
    code, data = run_cli_json("ios", "install", "--no-build")
    assert (code, data["error"]["code"]) == (3, "no_build")


def test_one_install_at_a_time(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    import fcntl

    ready(fake_mac, monkeypatch)
    lock = home / ".config" / "easy-ui" / "ios-install.lock"
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        code, data = run_cli_json("ios", "install")
    finally:
        os.close(fd)
    assert (code, data["error"]["code"]) == (75, "busy")
    assert not fake_mac.called(XCODEBUILD, "-project")


# ---------------------------------------------------------------- status


def test_status_before_and_after_install(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    code, data = run_cli_json("ios", "status")
    assert code == 0
    assert data["configured"] is False and data["projects"] == 0 and data["days_left"] is None
    assert fake_mac.calls == []
    d = ready(fake_mac, monkeypatch)
    build_ok(fake_mac)
    fake_mac.on(XCRUN, "devicectl", "device", "install", "app", json_file="devicectl-install-ok.json")
    assert run_cli_json("ios", "install")[0] == 0
    fake_mac.calls.clear()
    code, data = run_cli_json("ios", "status")
    assert fake_mac.calls == []  # no tool, no phone
    assert data == {"configured": True, "dir": str(d), "bundle_id": BUNDLE, "device": UDID,
                    "installed_version": ios.__version__, "installed_build": data["installed_build"],
                    "profile_expires": "2026-12-08T09:00:00Z", "days_left": 5, "template_current": True,
                    "projects": 1}
    (ios.TEMPLATE_DIR / "Base.xcconfig").write_text("// newer template\n")
    code, data = run_cli_json("ios", "status")
    assert data["template_current"] is False
    _code, out, _err = run_cli("ios", "status")
    assert "easy-ui ios init" in out


# ---------------------------------------------------------------- test


def test_test_runs_on_the_newest_iphone_simulator(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    d = ready(fake_mac, monkeypatch)
    fake_mac.on(XCRUN, "simctl", "list", "devices", "available", "--json",
                out=(FIX / "simctl-devices.json").read_text())
    fake_mac.on(XCODEBUILD, "test", rc=65, out=(FIX / "xcodebuild-test.log").read_text())
    code, data = run_cli_json("ios", "test")
    assert code == 1
    [argv] = fake_mac.called(XCODEBUILD, "test")
    assert argv == [XCODEBUILD, "test", "-project", str(d / "EasyDashboards.xcodeproj"), "-scheme", "EasyDashboards",
                    "-destination", "platform=iOS Simulator,id=CCCCCCCC-0000-0000-0000-000000000181",
                    "-derivedDataPath", str(d / "build"), "CODE_SIGNING_ALLOWED=NO"]
    assert data["ok"] is False and data["passed"] == 2
    assert data["failed"] == [{"test": "EasyDashboardsTests.OriginRulesTests testRefusesPort",
                               "message": "XCTAssertFalse failed - port 8443 was accepted"}]
    assert data["simulator"] == {"udid": "CCCCCCCC-0000-0000-0000-000000000181", "name": "iPhone 16",
                                 "runtime": "18.1"}
    assert not fake_mac.called(XCRUN, "devicectl")


def test_test_passes(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    ready(fake_mac, monkeypatch)
    fake_mac.on(XCRUN, "simctl", out=(FIX / "simctl-devices.json").read_text())
    log = "\n".join(line for line in (FIX / "xcodebuild-test.log").read_text().splitlines()
                    if "testRefusesPort" not in line)
    fake_mac.on(XCODEBUILD, "test", out=log + "\n✔ Test pkceVector() passed after 0.001 seconds.\n")
    code, data = run_cli_json("ios", "test")
    assert code == 0, data
    assert (data["ok"], data["passed"], data["failed"]) == (True, 3, [])


def test_test_without_a_simulator(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    ready(fake_mac, monkeypatch)
    fake_mac.on(XCRUN, "simctl", out=json.dumps({"devices": {}}))
    code, data = run_cli_json("ios", "test")
    assert (code, data["error"]["code"]) == (5, "no_simulator")
    assert "Components" in data["error"]["hint"]


def test_test_that_does_not_compile_reports_the_build_failure(fake_mac: FakeRunner,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    ready(fake_mac, monkeypatch)
    fake_mac.on(XCRUN, "simctl", out=(FIX / "simctl-devices.json").read_text())
    fake_mac.on(XCODEBUILD, "test", rc=65, out=(FIX / "xcodebuild-compile-errors.log").read_text())
    code, data = run_cli_json("ios", "test")
    assert (code, data["error"]["code"]) == (1, "compile_failed")


# ---------------------------------------------------------------- the per-Mac files


def test_a_broken_ios_toml_is_a_plain_error(fake_mac: FakeRunner, home: Path) -> None:
    path = home / ".config" / "easy-ui" / "ios.toml"
    path.parent.mkdir(parents=True)
    path.write_text("dir = [\n")
    code, data = run_cli_json("ios", "status")
    assert (code, data["error"]["code"]) == (1, "ios_config_invalid")
    path.write_text('[[projects]]\norigin = "http://plain.example.net"\n')
    code, data = run_cli_json("ios", "projects")
    assert (code, data["error"]["code"]) == (1, "ios_config_invalid")


def test_fixtures_hold_no_real_paths_or_names() -> None:
    for f in FIX.rglob("*"):
        if f.is_file():
            text = f.read_text(errors="replace")
            assert "/Users/" not in text, f
            assert hashlib.sha256(text.encode()).hexdigest()  # readable


def test_committed_app_template_carries_no_owner_values() -> None:
    real = Path(ios.__file__).resolve().parent / "ios_app"
    pbx = real / ios.PROJECT_FILE / "project.pbxproj"
    if not pbx.is_file():
        pytest.skip("the app template (src/easyui/ios_app) is not in this checkout yet")
    text = pbx.read_text()
    assert "DEVELOPMENT_TEAM" not in text
    for value in re.findall(r"PRODUCT_BUNDLE_IDENTIFIER = ([^;]+);", text):
        assert value.strip('"').startswith("$("), value  # only derived from Local.xcconfig, never a real id
    for f in real.rglob("*"):
        if f.is_file() and f.suffix in (".plist", ".xcconfig", ".pbxproj"):
            assert "CFBundleURLTypes" not in f.read_text(errors="replace"), f
    assert not (real / "Local.xcconfig").exists()


def test_init_with_the_real_app_template(fake_mac: FakeRunner, monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    real = Path(ios.__file__).resolve().parent / "ios_app"
    if not (real / ios.PROJECT_FILE / "project.pbxproj").is_file():
        pytest.skip("the app template (src/easyui/ios_app) is not in this checkout yet")
    monkeypatch.setattr(ios, "TEMPLATE_DIR", real)
    before = ios.template_sha256(real)
    data = do_init(fake_mac)
    d = ios_dir(home)
    icon_set = json.loads((d / ios.ICON_SET / "Contents.json").read_text())
    assert ios.ICON_FILE in [i.get("filename") for i in icon_set["images"]]
    assert json.loads((d / ios.PROJECTS_FILE).read_text()) == {"projects": []}
    assert '#include? "Local.xcconfig"' in (d / "Base.xcconfig").read_text()
    assert (d / ios.PROJECT_FILE / "xcshareddata" / "xcschemes" / f"{ios.SCHEME}.xcscheme").is_file()
    assert data["template"] == before == ios.template_sha256(real)
    assert not (real / "Local.xcconfig").exists()
