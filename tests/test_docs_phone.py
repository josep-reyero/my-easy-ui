"""The docs of the dashboards on a phone: README "On your phone", DESIGN "Home screen", SPEC "Signed-in browsers and
apps". Each claim the docs make is checked against the code it describes, so the two cannot drift apart."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from easyui import sessions, webapp
from easyui.cli import build_parser

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "src" / "easyui" / "web" / "assets"


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    """The text under a Markdown ``heading`` line, up to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    lines = text.splitlines()
    assert heading in lines, f"missing heading {heading!r}"
    start = lines.index(heading) + 1
    out = []
    fenced = False
    for line in lines[start:]:
        if line.startswith("```"):
            fenced = not fenced
        m = re.match(r"(#+) ", line)
        if m and not fenced and len(m.group(1)) <= level:
            break
        out.append(line)
    return "\n".join(out)


def _paragraph(text: str, lead: str) -> str:
    """The paragraph of ``text`` that starts with the bold ``lead`` (``**Home screen.**``)."""
    for para in re.split(r"\n\s*\n", text):
        if para.startswith(lead):
            return para
    raise AssertionError(f"no paragraph starts with {lead!r}")


def _flat(text: str) -> str:
    return " ".join(text.split())


README = _read("README.md")
DESIGN = _read("docs/DESIGN.md")
SPEC = _read("docs/SPEC.md")
PHONE = _section(README, "## On your phone")
HOME = _paragraph(DESIGN, "**Home screen.**")
SIGN_IN = _paragraph(DESIGN, "**Sign-in.**")
SESSIONS = _section(SPEC, "## Signed-in browsers and apps")
NEW_TEXT = (PHONE, HOME, SIGN_IN, SESSIONS)


# ---------------------------------------------------------------- README: On your phone


def test_readme_starts_with_the_motto_and_places_the_phone_section():
    lines = README.splitlines()
    assert lines[0] == "# my-easy-ui"
    assert lines[2].startswith("> **Consumer apps should ship APIs")
    assert README.index("## On your phone") < README.index("## Where things live")


def test_readme_names_every_public_address_the_server_serves():
    for path in (webapp.MANIFEST_PATH, *webapp.ICONS, webapp.SERVICE_WORKER_PATH):
        assert f"`/{path}`" in PHONE, path
    assert "without a sign-in" in PHONE and "/api/" in PHONE and "/ui/" in PHONE


def test_readme_journey_and_lost_phone():
    flat = _flat(PHONE)
    for words in ("Tailscale app", "Safari", "Add to Home Screen", "7 days", "30 days",
                  "Tailscale admin console", "Find My", "Signed in on", "do step 1 first"):
        assert words in flat, words


def test_readme_kill_switch_is_a_real_serve_option():
    assert "easy-ui serve --no-offline-shell" in PHONE
    parser, _ = build_parser()
    args = parser.parse_args(["serve", "--no-offline-shell"])
    assert args.no_offline_shell is True


@pytest.mark.parametrize("argv", [["sessions"], ["sessions", "remove", "0123456789abcdef"], ["sessions", "remove", "--all"]])
def test_readme_and_spec_sessions_commands_parse(argv):
    shown = "easy-ui " + " ".join("ID" if a == "0123456789abcdef" else a for a in argv)
    assert f"`{shown}`" in PHONE
    assert shown in SESSIONS
    parser, _ = build_parser()
    parser.parse_args(argv)


def test_readme_links_to_the_spec_section():
    assert "docs/SPEC.md#signed-in-browsers-and-apps" in PHONE
    assert "## Signed-in browsers and apps" in SPEC.splitlines()


def test_readme_status_lists_the_home_screen_app():
    status = _flat(_section(README, "## Status"))
    assert "home-screen app on a phone" in status and "signed-in browsers and apps" in status
    assert "nor on a real phone's home screen" in status


# ---------------------------------------------------------------- DESIGN: Home screen, Signed in on


def test_design_quotes_the_page_words_exactly():
    pwa = (WEB / "pwa.js").read_text(encoding="utf-8")
    api = (WEB / "api.js").read_text(encoding="utf-8")
    hint = "Put your dashboards on your Home Screen: tap Share, then Add to Home Screen."
    assert hint in _flat(HOME) and hint in pwa and '"Got it"' in pwa and '"Got it"' in HOME
    for words in ("This phone is offline.", "Connect to Wi-Fi or mobile data, then try again.",
                  "Your dashboards cannot be reached right now.", "The dashboard server is not answering right now."):
        assert words in _flat(HOME) and words in api, words


def test_design_icon_rules_match_the_code():
    from easyui import appicon

    flat = _flat(HOME)
    assert appicon.MIN_CONTRAST == 3.0 and "under 3:1" in flat
    assert webapp.SHORT_NAME_MAX == 12 and "twelve characters" in flat
    assert "three rising bars" in flat and "rectangles" in flat


def test_design_sign_in_names_the_session_labels():
    settings = (WEB / "settings.js").read_text(encoding="utf-8")
    flat = _flat(SIGN_IN)
    assert '"Signed in on"' in flat and '"Signed in on"' in settings
    for label in sessions.DEVICE_LABELS - {sessions.DEVICE_PREVIEW}:
        assert f'"{label}"' in flat, label
    for label in ("This browser", "This app", "Sign it out?", "Keep"):
        assert f'"{label}"' in flat and f'"{label}"' in settings, label


# ---------------------------------------------------------------- SPEC: Signed-in browsers and apps


def test_spec_lists_every_device_label_and_how():
    for label in sessions.DEVICE_LABELS:
        assert f"`{label}`" in SESSIONS, label
    for how in sessions.HOW_VALUES:
        assert f"`{how}`" in SESSIONS, how


def test_spec_list_keys_match_the_store(tmp_path):
    store = sessions.SessionStore(tmp_path)
    store.create(how="passkey")
    keys = set(store.list()[0])
    assert keys == {"id", "how", "device", "created", "seen"}
    assert '{"sessions": [{"id", "how", "device", "created", "seen"}]}' in SESSIONS
    example = re.search(r"```json\n(.*?)```", SESSIONS, re.S).group(1)
    import json

    for item in json.loads(example)["sessions"]:
        assert set(item) == keys
        assert re.fullmatch(r"[0-9a-f]{%d}" % sessions.ID_LENGTH, item["id"])
        assert item["device"] in sessions.DEVICE_LABELS and item["how"] in sessions.HOW_VALUES


def test_spec_limits_match_the_code():
    flat = _flat(SESSIONS)
    assert sessions.IDLE_SECONDS == 7 * 24 * 3600 and "7 days without use" in flat
    assert sessions.ABSOLUTE_SECONDS == 30 * 24 * 3600 and "30 days in any case" in flat
    assert f"at most {sessions.MAX_SESSIONS} are kept" in flat
    assert sessions.ID_LENGTH == 16 and "first 16 hex characters" in flat
    for words in ("unknown_session", "exit code 3", "exit code 2", "sign_in_again", "/api/signin",
                  "POST /api/sessions/remove", '"current": true'):
        assert words in flat, words


# ---------------------------------------------------------------- all of it


@pytest.mark.parametrize("text", NEW_TEXT, ids=["readme-phone", "design-home", "design-sign-in", "spec-sessions"])
def test_current_shape_only_and_no_personal_details(text):
    lowered = _flat(text).lower()
    for word in (" new ", " now ", "no longer", "reworked", "used to be", "anymore"):
        assert word not in f" {lowered} ", word
    assert "/users/" not in lowered and "/home/" not in lowered
    for host in re.findall(r"[a-z0-9.-]+\.ts\.net", lowered):
        assert host == "myserver.example.ts.net", host
