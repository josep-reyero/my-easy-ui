"""The "Dashboards" iPhone app template (``src/easyui/ios_app/``), checked as files.

Nothing here builds, signs or runs the app (no xcodebuild, no simulator): the Swift tests in
``EasyDashboardsTests/`` run on the owner's Mac through ``easy-ui ios test``. These tests pin what the
template must and must not hold: no team or bundle id, no link scheme, no JavaScript bridge, the display
name, an Xcode 16 project (objectVersion 77) whose every Swift file sits in a synchronized folder, and the
security choices of the design.
"""

from __future__ import annotations

import json
import plistlib
import re
from pathlib import Path

import pytest

from easyui import appicon, applink

APP = Path(__file__).resolve().parent.parent / "src" / "easyui" / "ios_app"
PBXPROJ = APP / "EasyDashboards.xcodeproj" / "project.pbxproj"
SCHEME = APP / "EasyDashboards.xcodeproj" / "xcshareddata" / "xcschemes" / "EasyDashboards.xcscheme"
SOURCES = APP / "EasyDashboards"
TESTS = APP / "EasyDashboardsTests"


def text_files() -> list[Path]:
    return [p for p in APP.rglob("*") if p.is_file() and p.suffix != ".png"]


def swift_sources() -> list[Path]:
    return sorted(SOURCES.rglob("*.swift"))


def swift_text(folder: Path = SOURCES) -> str:
    return "\n".join(p.read_text() for p in sorted(folder.rglob("*.swift")))


# --- a small reader for Xcode's OpenStep property lists --------------------------------------------

_TOKEN = re.compile(
    r'\s+|/\*.*?\*/|//[^\n]*|"((?:[^"\\]|\\.)*)"|([A-Za-z0-9_$./:<>+\-@]+)|([{}()=;,])', re.S)


def _tokens(text: str):
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise ValueError(f"cannot read the project at {pos}: {text[pos:pos + 30]!r}")
        pos = m.end()
        if m.group(1) is not None:
            yield ("str", bytes(m.group(1), "utf-8").decode("unicode_escape"))
        elif m.group(2) is not None:
            yield ("str", m.group(2))
        elif m.group(3) is not None:
            yield ("sym", m.group(3))


def parse_openstep(text: str):
    tokens = list(_tokens(text))
    pos = 0

    def value():
        nonlocal pos
        kind, tok = tokens[pos]
        pos += 1
        if kind == "str":
            return tok
        if tok == "{":
            out = {}
            while tokens[pos] != ("sym", "}"):
                key = value()
                assert tokens[pos] == ("sym", "="), tokens[pos]
                pos += 1
                if key in out:
                    raise ValueError(f"key {key} twice")
                out[key] = value()
                assert tokens[pos] == ("sym", ";"), tokens[pos]
                pos += 1
            pos += 1
            return out
        if tok == "(":
            out = []
            while tokens[pos] != ("sym", ")"):
                out.append(value())
                if tokens[pos] == ("sym", ","):
                    pos += 1
            pos += 1
            return out
        raise ValueError(f"unexpected {tok!r}")

    result = value()
    assert pos == len(tokens), "trailing text after the project"
    return result


@pytest.fixture(scope="module")
def project() -> dict:
    return parse_openstep(PBXPROJ.read_text())


def objects_of(project: dict, isa: str) -> dict[str, dict]:
    return {k: v for k, v in project["objects"].items() if v["isa"] == isa}


# --- the tree ------------------------------------------------------------------------------------------

def test_the_template_has_the_designed_files():
    expected = {
        "Base.xcconfig",
        "EasyDashboards.xcodeproj/project.pbxproj",
        "EasyDashboards.xcodeproj/xcshareddata/xcschemes/EasyDashboards.xcscheme",
        "EasyDashboards/EasyDashboardsApp.swift",
        "EasyDashboards/Info.plist",
        "EasyDashboards/PrivacyInfo.xcprivacy",
        "EasyDashboards/Projects.json",
        "EasyDashboards/Assets.xcassets/Contents.json",
        "EasyDashboards/Assets.xcassets/AppIcon.appiconset/Contents.json",
        "EasyDashboards/Assets.xcassets/AppIcon.appiconset/AppIcon.png",
        "EasyDashboards/Model/Project.swift",
        "EasyDashboards/Model/ProjectStore.swift",
        "EasyDashboards/Model/OriginRules.swift",
        "EasyDashboards/Model/Expiry.swift",
        "EasyDashboards/Security/SessionVault.swift",
        "EasyDashboards/Security/AppSignIn.swift",
        "EasyDashboards/Net/Probe.swift",
        "EasyDashboards/Web/DashboardWebView.swift",
        "EasyDashboards/Views/ProjectListView.swift",
        "EasyDashboards/Views/ProjectView.swift",
        "EasyDashboards/Views/LockView.swift",
        "EasyDashboards/Views/NotConnectedView.swift",
        "EasyDashboards/Views/SignInView.swift",
    }
    present = {p.relative_to(APP).as_posix() for p in APP.rglob("*") if p.is_file()}
    assert expected <= present, sorted(expected - present)
    assert any(p.startswith("EasyDashboardsTests/") and p.endswith(".swift") for p in present)


def test_no_build_products_user_data_or_owner_settings():
    for path in APP.rglob("*"):
        rel = path.relative_to(APP).as_posix()
        assert not re.search(r"(^|/)(\.DS_Store|xcuserdata|build|DerivedData|__pycache__)(/|$)", rel), rel
        assert path.name != "Local.xcconfig", "Local.xcconfig belongs to the generated folder on the Mac"
        assert path.suffix not in {".entitlements", ".mobileprovision", ".xcworkspace"}, rel


# --- no team, no bundle id, no link scheme ---------------------------------------------------------------

def test_no_team_and_no_bundle_id_committed(project):
    for path in text_files():
        text = path.read_text()
        assert "DEVELOPMENT_TEAM" not in text, path
        assert "PROVISIONING_PROFILE" not in text, path
        assert "CODE_SIGN_IDENTITY" not in text, path
        assert "CODE_SIGN_ENTITLEMENTS" not in text, path
        for m in re.finditer(r"PRODUCT_BUNDLE_IDENTIFIER\s*=\s*([^;\n]+)", text):
            assert m.group(1).strip().strip('"') == "$(inherited).tests", (path, m.group(0))
    for config in objects_of(project, "XCBuildConfiguration").values():
        assert "DEVELOPMENT_TEAM" not in config["buildSettings"]


def test_no_url_types_and_no_transport_exceptions():
    info = plistlib.loads((SOURCES / "Info.plist").read_bytes())
    assert "CFBundleURLTypes" not in info
    assert "NSAppTransportSecurity" not in info
    assert info["NSFaceIDUsageDescription"].strip()
    for path in text_files():
        text = path.read_text()
        assert "CFBundleURLTypes" not in text, path
        assert "NSAllowsArbitraryLoads" not in text, path


def test_no_javascript_bridge():
    for path in swift_sources():
        text = path.read_text()
        for word in ("WKScriptMessageHandler", "WKScriptMessage", "addScriptMessageHandler", "messageHandlers",
                     "evaluateJavaScript", "callAsyncJavaScript"):
            assert word not in text, (path, word)


def test_the_display_name_is_dashboards():
    settings = dict(re.findall(r"^([A-Z_a-z]+)\s*=\s*(.+?)\s*$", (APP / "Base.xcconfig").read_text(), re.M))
    assert settings["INFOPLIST_KEY_CFBundleDisplayName"] == "Dashboards"
    assert '?? "Dashboards"' in (SOURCES / "Model" / "AppModel.swift").read_text()


def test_base_xcconfig_settings_and_optional_local_include():
    text = (APP / "Base.xcconfig").read_text()
    settings = dict(re.findall(r"^([A-Z_a-z]+)\s*=\s*(.+?)\s*$", text, re.M))
    assert settings["IPHONEOS_DEPLOYMENT_TARGET"] == "17.0"
    assert settings["SWIFT_VERSION"] in {"6", "6.0"}
    assert settings["CODE_SIGN_STYLE"] == "Automatic"
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith("//")]
    assert lines[-1] == '#include? "Local.xcconfig"', "Local.xcconfig is optional and comes last, so it wins"


def test_no_project_is_baked_in():
    assert json.loads((SOURCES / "Projects.json").read_text()) == {"projects": []}
    # The app talks only to origins in Projects.json: no address is written into its code.
    assert not re.search(r"https://[A-Za-z0-9]", swift_text(SOURCES))


# --- the Xcode project ------------------------------------------------------------------------------------

def test_xcode_16_project(project):
    assert PBXPROJ.read_text().startswith("// !$*UTF8*$!\n")
    assert project["objectVersion"] == "77"
    root = project["objects"][project["rootObject"]]
    assert root["isa"] == "PBXProject"
    assert root["preferredProjectObjectVersion"] == "77"


def test_every_reference_in_the_project_resolves(project):
    objects = project["objects"]
    ids = set(objects)
    for oid in ids:
        assert re.fullmatch(r"[0-9A-F]{24}", oid), oid

    def refs(value):
        if isinstance(value, dict):
            for v in value.values():
                yield from refs(v)
        elif isinstance(value, list):
            for v in value:
                yield from refs(v)
        elif isinstance(value, str) and re.fullmatch(r"[0-9A-F]{24}", value):
            yield value

    for oid, obj in objects.items():
        for ref in refs(obj):
            assert ref in ids, (oid, ref)


def test_every_swift_file_is_in_a_synchronized_folder(project):
    groups = objects_of(project, "PBXFileSystemSynchronizedRootGroup")
    folders = {g["path"]: gid for gid, g in groups.items()}
    assert set(folders) == {"EasyDashboards", "EasyDashboardsTests"}
    for path in APP.rglob("*.swift"):
        top = path.relative_to(APP).parts[0]
        assert top in folders, path
    # No file is listed one by one: no build files, no file references to sources.
    assert not objects_of(project, "PBXBuildFile")
    for ref in objects_of(project, "PBXFileReference").values():
        assert not ref["path"].endswith(".swift"), ref
    targets = {t["name"]: t for t in objects_of(project, "PBXNativeTarget").values()}
    assert targets["EasyDashboards"]["fileSystemSynchronizedGroups"] == [folders["EasyDashboards"]]
    assert targets["EasyDashboardsTests"]["fileSystemSynchronizedGroups"] == [folders["EasyDashboardsTests"]]
    assert targets["EasyDashboards"]["productType"] == "com.apple.product-type.application"
    assert targets["EasyDashboardsTests"]["productType"] == "com.apple.product-type.bundle.unit-test"


def test_info_plist_is_read_not_copied(project):
    groups = {g["path"]: g for g in objects_of(project, "PBXFileSystemSynchronizedRootGroup").values()}
    exceptions = [project["objects"][e] for e in groups["EasyDashboards"]["exceptions"]]
    assert ["Info.plist"] in [e["membershipExceptions"] for e in exceptions]
    app = next(t for t in objects_of(project, "PBXNativeTarget").values() if t["name"] == "EasyDashboards")
    for cid in project["objects"][app["buildConfigurationList"]]["buildConfigurations"]:
        settings = project["objects"][cid]["buildSettings"]
        assert settings["INFOPLIST_FILE"] == "EasyDashboards/Info.plist"
        assert settings["GENERATE_INFOPLIST_FILE"] == "YES"


def test_project_settings_come_from_base_xcconfig(project):
    objects = project["objects"]
    root = objects[project["rootObject"]]
    base = next(k for k, v in objects_of(project, "PBXFileReference").items() if v["path"] == "Base.xcconfig")
    for cid in objects[root["buildConfigurationList"]]["buildConfigurations"]:
        assert objects[cid]["baseConfigurationReference"] == base
    # Build settings in the project would hide the xcconfig's (and so Local.xcconfig's) values.
    owned_by_xcconfig = {"IPHONEOS_DEPLOYMENT_TARGET", "SWIFT_VERSION", "CODE_SIGN_STYLE", "MARKETING_VERSION",
                         "CURRENT_PROJECT_VERSION", "INFOPLIST_KEY_CFBundleDisplayName", "TARGETED_DEVICE_FAMILY"}
    for config in objects_of(project, "XCBuildConfiguration").values():
        assert not owned_by_xcconfig & set(config["buildSettings"]), config["buildSettings"]


def test_the_shared_scheme_builds_the_app_and_runs_its_tests(project):
    text = SCHEME.read_text()
    targets = {t["name"]: tid for tid, t in objects_of(project, "PBXNativeTarget").items()}
    found = dict(re.findall(r'BlueprintIdentifier = "([0-9A-F]{24})"\s+BuildableName = "[^"]+"\s+'
                            r'BlueprintName = "([^"]+)"', text))
    assert {name: bid for bid, name in found.items()} == targets
    assert re.search(r"<TestableReference[^>]*>\s*<BuildableReference[^>]*"
                     rf'BlueprintIdentifier = "{targets["EasyDashboardsTests"]}"', text)


# --- assets and privacy -----------------------------------------------------------------------------------

def test_app_icon_is_easy_uis_mark_at_1024():
    icon_set = SOURCES / "Assets.xcassets" / "AppIcon.appiconset"
    contents = json.loads((icon_set / "Contents.json").read_text())
    assert contents["images"] == [{"filename": "AppIcon.png", "idiom": "universal", "platform": "ios",
                                   "size": "1024x1024"}]
    assert (icon_set / "AppIcon.png").read_bytes() == appicon.render_png(1024, accent=appicon.DEFAULT_ACCENT)


def test_privacy_manifest_no_tracking_and_user_defaults_reason():
    manifest = plistlib.loads((SOURCES / "PrivacyInfo.xcprivacy").read_bytes())
    assert manifest["NSPrivacyTracking"] is False
    assert manifest["NSPrivacyTrackingDomains"] == []
    assert manifest["NSPrivacyCollectedDataTypes"] == []
    assert manifest["NSPrivacyAccessedAPITypes"] == [{
        "NSPrivacyAccessedAPIType": "NSPrivacyAccessedAPICategoryUserDefaults",
        "NSPrivacyAccessedAPITypeReasons": ["CA92.1"],
    }]
    users = [p.name for p in swift_sources() if "UserDefaults" in p.read_text()]
    assert users == ["ProjectStore.swift"], "the last opened project is the only thing kept in UserDefaults"


# --- the design's security choices, in the code ------------------------------------------------------------

def test_sign_in_matches_the_servers_constants():
    sign_in = (SOURCES / "Security" / "AppSignIn.swift").read_text()
    scheme, host = applink.REDIRECT.split("://")
    assert f'callbackScheme = "{scheme}"' in sign_in
    assert f'callbackHost = "{host}"' in sign_in
    assert 'client = "ios"' in sign_in and "ios" in applink.CLIENTS
    assert '"/app-sign-in"' in sign_in
    assert '"api/app/token"' in sign_in
    assert 'forHTTPHeaderField: "Origin"' in sign_in
    view = (SOURCES / "Views" / "ProjectView.swift").read_text()
    assert "preferredBrowserSession: .ephemeral" in view
    assert "callbackURLScheme: AppSignIn.callbackScheme" in view


@pytest.mark.parametrize("file, needles", [
    ("Security/SessionVault.swift", ["biometryCurrentSet", "userPresence",
                                     "kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly",
                                     "kSecAttrSynchronizable as String: kCFBooleanFalse",
                                     "HTTPCookie.cookies(withResponseHeaderFields:"]),
    ("Security/AppSignIn.swift", ["config.httpCookieStorage = nil", "config.urlCache = nil",
                                  "SHA256.hash", "SecRandomCopyBytes"]),
    ("Net/Probe.swift", ["timeout: TimeInterval = 6", "config.httpCookieStorage = nil", '"api/session"']),
    ("Model/AppLock.swift", ["lockAfter: TimeInterval = 5 * 60"]),
    ("Web/DashboardWebView.swift", [".nonPersistent()", "allowsLinkPreview = false",
                                    'dataset.embed = \\"ios\\"', "injectionTime: .atDocumentStart",
                                    '"EasyDashboards/\\(version)"', "shouldPerformDownload",
                                    "javaScriptCanOpenWindowsAutomatically = false", ".deny",
                                    "await store.setCookie(cookie)"]),
    ("EasyDashboardsApp.swift", ["PrivacyCover", "scenePhase != .active || model.away"]),
    ("Model/AppModel.swift", ["away = lock.isAway"]),
    ("Web/NavigationPolicy.swift", ["request.isMainFrame, !request.newWindow, request.userTapped"]),
])
def test_security_choices_are_in_the_code(file, needles):
    text = (SOURCES / file).read_text()
    for needle in needles:
        assert needle in text, (file, needle)


def test_the_cookie_goes_in_before_the_first_load():
    text = (SOURCES / "Web" / "DashboardWebView.swift").read_text()
    assert text.index("await store.setCookie(cookie)") < text.index("webView.load(URLRequest(url: origin))")
    assert text.count("webView.load(") == 1


def test_the_swift_tests_cover_the_designed_cases():
    tests = swift_text(TESTS)
    for name in ("testPKCEVectorFromRFC7636", "testCallbackAcceptedOnlyAsSignedInWithTheSameState",
                 "OriginRulesTests", "NavigationPolicyTests", "testSubFramesFromOtherOriginsAreRefused",
                 "testSignInLinkOnlyFromTheProjectsMainFrame", "testSignInLinkOnlyFromATap",
                 "testTheModelStaysCoveredUntilTheReturnIsJudged",
                 "testTheBundledListReadsAndEveryOriginPassesTheRules",
                 "ExpiryTests", "testCookieFromTheRecordedSetCookieLineKeepsHttpOnlyAndSecure",
                 "SessionVaultTests", "ProbeTests", "AppLockTests"):
        assert name in tests, name
    # The RFC 7636 appendix B vector, the same one the server's tests use.
    assert "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk" in tests
    assert "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM" in tests
    assert applink.s256("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk") == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    for path in sorted(TESTS.glob("*Tests.swift")):
        assert "@testable import EasyDashboards" in path.read_text(), path


def test_no_personal_data():
    for path in text_files():
        text = path.read_text()
        assert "/Users/" not in text, path
        for domain in re.findall(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[a-z]{2,})", text):
            assert domain.endswith("example.ts.net"), (path, domain)  # user parts in refused test origins only
        for host in re.findall(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.ts\.net", text, re.I):
            assert host.lower().endswith(".example.ts.net"), (path, host)
