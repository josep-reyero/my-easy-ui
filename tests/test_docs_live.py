"""The docs of live dashboards and of the iPhone app: docs/LIVE.md, docs/IOS.md and the parts of README,
SPEC, STYLES and DESIGN that describe them. Each claim the docs make is checked against the code it
describes (names, limits, codes, answer shapes, the words the page and the app show), so the two cannot drift
apart."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from easyui import appconfig, applink, ios, layer, live, publish, server
from easyui.cli import build_parser

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "easyui"
WEB = SRC / "web" / "assets"
APP = SRC / "ios_app" / "EasyDashboards"
MARKER_EXAMPLE = "Live edit · coach-laptop · 1 Dec 09:14"


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    """The text under a Markdown ``heading`` line, up to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    lines = text.splitlines()
    assert heading in lines, f"missing heading {heading!r}"
    out = []
    fenced = False
    for line in lines[lines.index(heading) + 1:]:
        if line.startswith("```"):
            fenced = not fenced
        m = re.match(r"(#+) ", line)
        if m and not fenced and len(m.group(1)) <= level:
            break
        out.append(line)
    return "\n".join(out)


def _paragraph(text: str, lead: str) -> str:
    for para in re.split(r"\n\s*\n", text):
        if para.startswith(lead):
            return para
    raise AssertionError(f"no paragraph starts with {lead!r}")


def _flat(text: str) -> str:
    return " ".join(text.split())


def _blocks(text: str, lang: str) -> list[str]:
    return re.findall(rf"```{lang}\n(.*?)```", text, re.S)


def _slug(heading: str) -> str:
    """GitHub's anchor for a heading."""
    text = heading.lstrip("#").strip().lower().replace("`", "")
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def _ticked(text: str) -> set[str]:
    """Every backticked snake_case name (codes, fields) in ``text``."""
    return set(re.findall(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`", text))


LIVE_DOC = _read("docs/LIVE.md")
IOS_DOC = _read("docs/IOS.md")
README = _read("README.md")
SPEC = _read("docs/SPEC.md")
STYLES = _read("docs/STYLES.md")
DESIGN = _read("docs/DESIGN.md")

README_LIVE = _paragraph(README, "**Live changes.**")
README_APP = _paragraph(README, "**The iPhone app.**")
SPEC_LIVE = _section(SPEC, "## Live changes")
SPEC_APP = _section(SPEC, "## The iPhone app's sign-in")
DESIGN_LIVE = _paragraph(DESIGN, "**Live edit.**")
DESIGN_APP = _paragraph(DESIGN, "**In the iPhone app.**")
STYLES_LIVE = re.search(r"^- \*\*Live changes keep tighter rules\.\*\*.*?(?=^- |^\s*$)", STYLES, re.S | re.M).group(0)
NEW_TEXT = {
    "live": LIVE_DOC, "ios": IOS_DOC, "readme-live": README_LIVE, "readme-app": README_APP, "spec-live": SPEC_LIVE,
    "spec-app": SPEC_APP, "design-live": DESIGN_LIVE, "design-app": DESIGN_APP, "styles-live": STYLES_LIVE,
}


# ---------------------------------------------------------------- where the docs are, and their links


def test_readme_links_both_pages_and_every_anchor_exists():
    assert "docs/LIVE.md" in README_LIVE and "docs/IOS.md" in README_APP
    pages = {"LIVE.md": LIVE_DOC, "IOS.md": IOS_DOC, "SPEC.md": SPEC, "STYLES.md": STYLES}
    for text in (LIVE_DOC, IOS_DOC, SPEC, STYLES, DESIGN):
        for page, anchor in re.findall(r"\]\((?:docs/)?(LIVE\.md|IOS\.md|SPEC\.md|STYLES\.md)#([a-z0-9-]+)\)", text):
            slugs = {_slug(line) for line in pages[page].splitlines() if line.startswith("#")}
            assert anchor in slugs, f"{page}#{anchor}"
    slugs = {_slug(line) for line in SPEC.splitlines() if line.startswith("#")}
    for anchor in re.findall(r"\]\(#([a-z0-9-]+)\)", SPEC_LIVE + _section(SPEC, "## The project's settings (`project.toml`)")):
        assert anchor in slugs, anchor


def test_readme_status_names_what_is_built_and_what_is_not_proven():
    status = _flat(_section(README, "## Status"))
    assert "live changes on a server" in status and "`easy-ui ios` command" in status
    assert "builds with Xcode for the iOS Simulator (unsigned) and its Swift tests pass there" in status
    assert "has not been signed or installed on a phone yet" in status
    # The wave-1 words the phone docs test pins stay.
    assert "home-screen app on a phone" in status and "nor on a real phone's home screen" in status


def test_readme_server_folders_list_the_live_folder():
    row = next(line for line in README.splitlines() if line.startswith("| `/var/lib/mes/<p>/ui/live`"))
    assert "`mes-<p>` : `mes-<p>`" in row and "0700" in row and "web account cannot enter" in row
    assert "`live/`" in _section(README, "## Where things live")


# ---------------------------------------------------------------- LIVE.md: the switch, the archive, the rules


def test_the_switch_is_the_code_values_everywhere():
    assert appconfig.LIVE_MODES == ("off", "immediate") and appconfig.LIVE_DEFAULT == "off"
    assert "live" in appconfig.UI_KEYS
    assert 'live = "immediate"        # "off" (the default) or "immediate"' in LIVE_DOC
    assert '# live = "immediate"                          # optional: "off" (the default) or "immediate"' in SPEC
    assert '# live = "immediate"' in _section(README, "## Quick start")
    for text in (LIVE_DOC, SPEC):
        assert "`config_live_value`" in text
    assert '"config_live_value"' in (SRC / "appconfig.py").read_text(encoding="utf-8")


def test_the_archive_list_and_limits_match_the_reader():
    lim = layer.LIMITS
    block = _section(LIVE_DOC, "## What a live layer may hold")
    assert f'"spec": "{layer.SPEC}"' in block and f"{layer.META_FILE}" in block
    assert lim.dashboards == 100 and lim.sections == 100 and "at most 100" in block
    assert lim.theme_bytes == 64_000 and "theme.yaml                       at most 64 KB" in block
    assert (lim.styles, lim.style_bytes, lim.styles_total) == (20, 200_000, 1_000_000)
    assert "at most 20, 200 KB each, 1 MB together" in block
    assert (lim.assets, lim.asset_bytes, lim.assets_total) == (60, 2_000_000, 8_000_000)
    assert "at most 60, 2 MB each, 8 MB together" in block
    assert ", ".join(layer._ASSET_SUFFIXES) in _flat(block)
    assert lim.compressed_bytes == 8 * 1024 * 1024 and lim.unpacked_bytes == 32 * 1024 * 1024
    assert "at most 8 MiB compressed and 32 MiB unpacked" in _flat(block)


def test_the_tree_hash_is_described_as_computed():
    files = {"dashboards/a.yaml": b"one", "theme.yaml": b"two"}
    import hashlib

    lines = "".join(f"{p}\0{hashlib.sha256(files[p]).hexdigest()}\n" for p in sorted(files))
    assert layer.tree_sha256(files) == hashlib.sha256(lines.encode()).hexdigest()
    assert '`"<path>\\0<sha256 of the file>\\n"`, sorted by path, `layer.json`' in _flat(LIVE_DOC)


def test_live_limits_match_the_code():
    flat = _flat(LIVE_DOC)
    assert live.CHECK_BUDGET_S == 60 and "at most 60 seconds" in flat
    assert live.MAX_SAMPLES == 20 and "up to N rows (at most 20)" in flat
    assert live.MAX_SAMPLE_ROWS == 2000 and "at most 2000 rows in all" in flat
    assert live.MAX_TABLE_SAMPLES == 3 and "up to 3 sample values" in flat
    assert live.KEEP_REVISIONS == 30 and "The newest 30 revisions are kept" in flat
    assert live.MAX_LIVE_BYTES == 200 * 1024 * 1024 and "at most 200 MiB" in flat
    assert live.KEY_NAME_RE.pattern == r"^[a-z0-9][a-z0-9-]{0,31}\Z"
    assert "lowercase letters, digits and `-`, at most 32 characters" in flat


def test_every_code_and_field_the_live_docs_name_is_in_the_code():
    source = "".join((SRC / f"{m}.py").read_text(encoding="utf-8")
                     for m in ("live", "layer", "publish", "appconfig", "server", "errors"))
    names = _ticked(LIVE_DOC) | _ticked(SPEC_LIVE) | _ticked(STYLES_LIVE)
    assert {"live_off", "live_changed", "live_new_font", "live_new_svg", "live_link_host", "too_slow_to_check",
            "live_storage_full", "other_release", "never_shown", "version_damaged", "version_invalid",
            "no_data", "invalid_dashboards"} <= names
    for name in names:
        assert f'"{name}"' in source or f"'{name}'" in source or f"``{name}``" in source, name


def test_the_deploy_states_are_the_publish_answer_states():
    deploys = _section(LIVE_DOC, "## Live changes and deploys")
    assert '"state": "' + " | ".join(publish.LIVE_STATES) + '"' in deploys
    for state in publish.LIVE_STATES:
        assert f"`{state}`" in deploys or f"**{state}" in deploys.lower(), state
    assert '"deploy of release N"' in deploys and publish._merge_by(7) == "deploy of release 7"
    assert publish._repo_by(12) == "deploy of release 12" and '`"deploy of release 13"`' in LIVE_DOC


@pytest.mark.parametrize("argv", [
    ["live", "push", "--archive", "-", "--by", "coach-laptop", "--base", "none", "--note", "x", "--dry-run",
     "--samples", "5"],
    ["live", "status"],
    ["live", "tables", "--samples", "2"],
    ["live", "pull", "--revision", "repo", "--out", "layer.tar.gz"],
    ["live", "revisions", "--limit", "5"],
    ["live", "rollback", "--version", "3", "--by", "coach-laptop"],
    ["live", "rollback", "--revision", "3", "--by", "coach-laptop", "--note", "x"],
    ["live", "rollback", "--repo", "--by", "coach-laptop"],
    ["publish", "--without-live"],
])
def test_the_documented_live_commands_parse(argv):
    parser, _ = build_parser()
    parser.parse_args(argv)


def test_the_live_usage_is_the_modules_own():
    flat = _flat(LIVE_DOC)
    usage = [_flat(line) for line in (live.__doc__ or "").splitlines() if line.strip().startswith("easy-ui live ")]
    assert len(usage) == 6
    for line in usage:
        assert line in flat, line
    assert "easy-ui publish [--without-live]" in flat


# ---------------------------------------------------------------- LIVE.md: the answers, from a real push


def _json_keys(text: str, first_key: str) -> set[str]:
    for block in _blocks(text, "json"):
        body = block.strip()
        if body.startswith(f'{{"{first_key}"') or body.startswith(f'"{first_key}"'):
            body = body if body.startswith("{") else "{" + body + "}"
            return set(json.loads(re.sub(r'"(\w+)": "[^"]*\|[^"]*"', r'"\1": "x"', body)))
    raise AssertionError(f"no json block starts with {first_key!r}")


def _brace_keys(text: str) -> set[str]:
    return set(re.findall(r'"(\w+)"', text))


@pytest.fixture
def pushed(built_app):
    toml = built_app.app_dir / "project.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace("[ui]\n", '[ui]\nlive = "immediate"\n'), encoding="utf-8")
    cfg = built_app.config()
    publish.publish(cfg)
    answer, raw = live.pull(cfg)
    files = dict(layer.read_layer(raw).files)
    files["dashboards/notes.yaml"] = b"spec: easy-ui/v1\ntitle: Notes\nlayout:\n  - - type: text\n      body: Hello.\n"
    archive = layer.write_layer(files, {"project": cfg.name, "base_revision": answer["revision"]})
    return cfg, answer, live.push(cfg, archive, by="coach-laptop", note="Notes")


def test_push_and_its_records_have_the_documented_shapes(pushed):
    cfg, pull_answer, res = pushed
    assert res["state"] == "live" and res["changed"] == [{"path": "dashboards/notes.yaml", "change": "added"}]
    assert set(res) == _json_keys(LIVE_DOC, "project")
    commands = _section(LIVE_DOC, "## Commands")
    assert "Open pages update within a minute." in res["message"] and "Open pages update within a minute." in commands

    record = publish.read_revision(cfg, res["revision"])
    assert set(record) == _json_keys(LIVE_DOC, "spec")
    assert record["by"] == "coach-laptop" and record["origin"] == "push"

    meta = json.loads((publish.published_dir(cfg) / "manifest.json").read_text(encoding="utf-8"))["layer"]
    assert set(meta) == _layer_doc_keys()
    assert meta["kind"] == "live" and meta["by"] == "coach-laptop"

    pull_doc = re.search(r"The answer: `(\{.*?\})`", _flat(commands)).group(1)
    assert set(pull_answer) == _brace_keys(pull_doc)


def _layer_doc_keys() -> set[str]:
    block = next(b for b in _blocks(LIVE_DOC, "json") if b.lstrip().startswith('"layer"'))
    return _brace_keys(block.split(":", 1)[1])


def test_status_tables_and_revisions_have_the_documented_shapes(pushed):
    cfg, _pull, _res = pushed
    commands = _flat(_section(LIVE_DOC, "## Commands"))
    status = live.status(cfg)
    doc = re.search(r"\*\*status\*\* says whether live changes are on and which layer is shown: `(\{.*?\})`\.",
                    commands).group(1)
    inner = re.search(r'"live": (\{.*?\}), "version"', doc).group(1)
    assert set(status) == _brace_keys(doc) - _brace_keys(inner) - {"current", "layer"}
    assert set(status["live"]) == _brace_keys(inner) - {"none", "live", "suspended"} | {"state"}
    assert set(status["version"]) == {"current", "layer"}
    assert status["live"]["state"] == "live" and status["mode"] == "immediate"

    revs = live.revisions(cfg)
    assert {"layer", "can_roll_back"} <= set(revs["versions"][0])
    doc_rev = re.search(r"live revisions \((.*?)\)", commands).group(1)
    assert set(revs["revisions"][0]) == set(re.findall(r"`(\w+)", doc_rev))


def test_the_page_learns_the_layer_from_api_rev():
    assert server.REV_LAYER_KEYS == ("kind", "by", "published_at")
    assert "`{rev, version, layer: {kind, by, published_at}}`" in LIVE_DOC
    body = next(b for b in _blocks(SPEC_LIVE, "json") if '"rev"' in b)
    answer = json.loads(body)
    assert set(answer) == {"rev", "version", "layer"} and tuple(answer["layer"]) == server.REV_LAYER_KEYS


# ---------------------------------------------------------------- the marker


def test_the_marker_words_are_the_pages_own_everywhere():
    refresh = (WEB / "refresh.js").read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    assert f'("{MARKER_EXAMPLE}")' in refresh and MARKER_EXAMPLE in css
    assert '["Live edit", live.by' in refresh
    for name, text in (("LIVE", LIVE_DOC), ("README", README_LIVE), ("SPEC", SPEC_LIVE), ("DESIGN", DESIGN_LIVE),
                       ("STYLES", _section(STYLES, "## Where the look applies, and where never"))):
        assert MARKER_EXAMPLE in _flat(text), name


def test_the_marker_takes_no_custom_property_as_design_and_live_say():
    css = (WEB / "style.css").read_text(encoding="utf-8")
    rules = re.findall(r"\.live-marker[^{]*\{([^}]*)\}", css)
    assert rules and all("var(" not in body for body in rules)
    assert "never taken from the\naccent, the theme or a custom property" in DESIGN_LIVE
    assert "not taken from any custom property" in _flat(LIVE_DOC)
    # Placed where DESIGN says: after the menu, before the Sign-in and Sign out group (or the badge).
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert re.search(r"nav,\s*marker,\s*end,", app)
    assert "just before Sign-in and Sign out (or the\npreview badge)" in DESIGN_LIVE


# ---------------------------------------------------------------- IOS.md: the command


@pytest.mark.parametrize("argv", [
    ["ios", "doctor", "--device", "00008110-000A1B2C3D4E5F60"],
    ["ios", "init", "--dir", "x", "--bundle-id", "example.dashboards", "--team", "ABCDE12345",
     "--display-name", "Dashboards"],
    ["ios", "projects"],
    ["ios", "projects", "list"],
    ["ios", "projects", "add", "--origin", "https://myserver.example.ts.net", "--title", "My fitness"],
    ["ios", "projects", "remove", "--origin", "https://myserver.example.ts.net"],
    ["ios", "build", "--simulator"],
    ["ios", "build", "--device", "00008110-000A1B2C3D4E5F60"],
    ["ios", "install", "--no-build", "--launch"],
    ["ios", "status"],
    ["ios", "test"],
])
def test_the_documented_ios_commands_parse(argv):
    parser, _ = build_parser()
    parser.parse_args(argv)


def test_the_ios_usage_is_the_modules_own():
    flat = _flat(IOS_DOC)
    usage = [_flat(line) for line in (ios.__doc__ or "").splitlines() if line.strip().startswith("easy-ui ios ")]
    assert len(usage) == 7
    for line in usage:
        assert line in flat, line


def test_doctor_items_are_the_codes_items():
    source = (SRC / "ios.py").read_text(encoding="utf-8")
    ids = set(re.findall(r'_item\("([a-z_]+)"', source))
    doctor = _paragraph(_section(IOS_DOC, "## The `easy-ui ios` command"), "**doctor**")
    listed = set(re.findall(r"`([a-z_]+)`", doctor.split("Items:", 1)[1].split("Exit", 1)[0]))
    assert listed == ids


def test_every_code_and_field_the_ios_docs_name_is_in_the_code():
    source = (SRC / "ios.py").read_text(encoding="utf-8")
    names = _ticked(_section(IOS_DOC, "## The `easy-ui ios` command"))
    assert {"not_macos", "outside_home", "inside_repo", "dir_not_ours", "several_teams", "codesign_access",
            "app_id_limit", "bundle_id_taken", "device_not_registered", "apple_account", "device_not_connected",
            "compile_failed", "build_timeout", "build_failed", "developer_mode", "developer_trusted",
            "device_locked", "device_unreachable", "no_simulator"} <= names
    for name in names:
        assert f'"{name}"' in source or f"``{name}``" in source, name


def test_the_owner_words_are_the_commands_own():
    flat = _flat(IOS_DOC)
    for say in (ios.SAY_APPLE_ACCOUNT, ios.SAY_CABLE, ios.SAY_CODESIGN, ios.SAY_DEVELOPER_MODE, ios.SAY_TRUST,
                ios.SAY_UNLOCK):
        assert say in flat, say[:40]


def test_ios_limits_match_the_code():
    flat = _flat(IOS_DOC)
    assert ios.MIN_XCODE == 16 and "`xcode` (16 or later)" in flat
    assert ios.MIN_MACOS == (14, 5) and "`macos` (14.5 or later)" in flat
    assert ios.MAX_PROJECTS == 20 and "At most 20 projects." in flat
    assert ios.BUILD_TIMEOUT == 15 * 60 and "It stops after 15 minutes." in flat
    assert ios.LOG_TAIL_LINES == 40 and "the last 40 lines of the log" in flat
    assert ios.LOGS_KEPT == 10 and "`<dir>/build/logs/` (the last ten)" in flat
    assert ios.EXPIRY_WARN_DAYS == 2 and "a warning under two days left" in flat
    assert f"`{ios.DEFAULT_DIR}`" in flat and f'("{ios.DEFAULT_DISPLAY_NAME}" unless given)' in flat
    assert f"INFOPLIST_KEY_CFBundleDisplayName = {ios.DEFAULT_DISPLAY_NAME}" in (
        SRC / "ios_app" / "Base.xcconfig").read_text(encoding="utf-8")


def test_the_mac_files_are_the_commands_files():
    doc = ios.__doc__ or ""
    files = _section(IOS_DOC, "## The `easy-ui ios` command").split("Files on the Mac", 1)[1]
    for name in ("~/.config/easy-ui/ios.toml", "~/.config/easy-ui/ios-state.json", "~/.config/easy-ui/ios-last.json"):
        assert f"``{name}``" in doc and f"`{name}`" in files, name
    for key in ("installed_at", "device", "bundle_id", "version", "build", "profile_expires", "template"):
        assert f"``{key}``" in doc and f"`{key}`" in files, key


# ---------------------------------------------------------------- IOS.md: the app and its sign-in


def test_the_apps_words_are_quoted_exactly():
    flat = _flat(IOS_DOC)
    probe = (APP / "Net" / "Probe.swift").read_text(encoding="utf-8")
    for words in ("Your dashboards are on your private network. Open the Tailscale app and switch it on, then come back.",
                  "The dashboard server is not answering right now."):
        assert words in probe and words in flat, words
    expiry = (APP / "Model" / "Expiry.swift").read_text(encoding="utf-8")
    assert '"This app needs renewing from your Mac by \\(' in expiry
    assert "Unlock your iPhone near your Mac, or ask your agent." in expiry
    assert "This app needs renewing from your Mac by Thursday. Unlock your iPhone near your Mac, or ask your agent." in flat
    assert "static let lockAfter: TimeInterval = 5 * 60" in (APP / "Model" / "AppLock.swift").read_text(encoding="utf-8")
    assert "more than 5 minutes" in flat
    assert 'Text("\\(AppModel.appName) is locked")' in (APP / "Views" / "LockView.swift").read_text(encoding="utf-8")
    assert '"Dashboards is locked"' in flat and '"Dashboards is locked"' in _flat(DESIGN_APP)
    assert 'Text("Sign in to \\(title)")' in (APP / "Views" / "SignInView.swift").read_text(encoding="utf-8")


def test_what_the_app_does_not_have_is_true():
    plist = (APP / "Info.plist").read_text(encoding="utf-8")
    swift = "".join(p.read_text(encoding="utf-8") for p in (SRC / "ios_app").rglob("*.swift"))
    assert "CFBundleURLTypes" not in plist and "`CFBundleURLTypes`" in IOS_DOC
    assert "WKScriptMessageHandler" not in swift and "`WKScriptMessageHandler`" in IOS_DOC
    assert "kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly" in swift and "not in\nbackups" in IOS_DOC
    assert ".nonPersistent()" in swift and "nothing kept on disk" in IOS_DOC
    assert "Face ID" in (APP / "Info.plist").read_text(encoding="utf-8")


def test_the_sign_in_numbers_and_words_are_applinks():
    flat_ios, flat_spec = _flat(IOS_DOC), _flat(SPEC_APP)
    assert applink.GRANT_WITHIN == 120 and "at most 120 seconds ago" in flat_ios and "at most 120 seconds ago" in flat_spec
    assert applink.CODE_SECONDS == 60 and "valid 60 seconds" in flat_ios and "valid 60 seconds" in flat_spec
    assert applink.MAX_PENDING == 20 and "at most 20 waiting" in flat_ios
    assert applink.MAX_APP_SESSIONS == 2 and "at most two are kept" in flat_ios and "at most two are kept" in flat_spec
    assert f'"{applink.REDIRECT}?code=<code>&state=<state>"' in flat_spec
    assert f'("{applink.VIEW_ONLY_HINT}")' in flat_ios
    assert applink.HOW_APP == "app" and applink.DEVICE == "iPhone app"
    assert "`how` `app` and `device` `iPhone app`" in flat_spec and '(`how = "app"`, device "iPhone app")' in flat_ios
    assert set(applink.GRANT_FIELDS) == {"challenge", "state", "client"}
    assert '`{"challenge", "state", "client": "ios"}`' in flat_spec and '`{"code", "verifier"}`' in flat_spec
    for code in ("sign_in_again", "bad_link", "bad_code", "bad_verifier"):
        assert f'"{code}"' in (SRC / "applink.py").read_text(encoding="utf-8") and f"`{code}`" in flat_spec, code


def test_design_quotes_the_page_words_in_the_app():
    signin = (WEB / "signin.js").read_text(encoding="utf-8")
    settings = (WEB / "settings.js").read_text(encoding="utf-8")
    app = (WEB / "app.js").read_text(encoding="utf-8")
    flat = _flat(DESIGN_APP)
    for words in ("Sign in to see your dashboards.", "The app opens a sign-in window where your passkey or password works.",
                  "Let the iPhone app in?", "Going back to the app…", "Back to the app", "Nothing was shared",
                  "This link is not complete.", "Start again from the app."):
        assert words in signin and words in flat, words
    grant = "It stays signed in for up to 30 days, and you can remove it any time under Sign-in."
    assert grant in signin and grant in flat and "Let the iPhone app show *My fitness* on this phone?" in flat
    note = "The iPhone app shows your dashboards, but cannot change how you sign in."
    assert note in settings and note in flat
    assert "(opens in Safari)" in app and '"opens in Safari"' in flat


# ---------------------------------------------------------------- all of it


@pytest.mark.parametrize("name", sorted(NEW_TEXT))
def test_current_shape_only_and_no_personal_details(name):
    lowered = _flat(NEW_TEXT[name]).lower()
    for word in (" new ", " now ", "no longer", "reworked", "used to be", "anymore", " newer "):
        assert word not in f" {lowered} ", word
    assert "/users/" not in lowered and "/home/" not in lowered
    assert not re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", lowered), "an email address"
    for host in re.findall(r"[a-z0-9.-]+\.ts\.net", lowered):
        assert host in {"myserver.example.ts.net", "<server>.<tailnet>.ts.net"}, host


@pytest.mark.parametrize("name", ["live", "ios"])
def test_family_names_are_bold_in_prose(name):
    text = NEW_TEXT[name]
    prose = re.sub(r"```.*?```", "", text, flags=re.S)
    prose = re.sub(r"`[^`]*`", "", prose)
    prose = re.sub(r"\]\([^)]*\)", "]", prose)
    prose = "\n".join(line for line in prose.splitlines() if not line.startswith("#"))
    for family in ("my-easy-software", "my-easy-ui", "my-bucket-storage", "fitdata"):
        for m in re.finditer(re.escape(family), prose):
            assert prose[max(0, m.start() - 3):m.start()].endswith(("**", "**[")), (family, prose[m.start() - 20:m.end()])
