"""The ``easy-ui ios`` command: build the "Dashboards" iPhone app on this Mac and put it on the owner's iPhone.

One generic app shows every project the owner lists (no project is baked into the package). Its Xcode
project ships inside easy-ui (``src/easyui/ios_app/``); ``easy-ui ios init`` copies it into a folder of
this Mac and writes the owner's bundle id and team only there, in ``Local.xcconfig``. The app is signed
with the owner's free Apple account by Xcode (automatic signing) and installed with ``devicectl``.

Agent-first: ``--json`` everywhere, never a prompt, and every step only the owner can do is an exit 6
with the exact words to say. Runs on the owner's Mac as the owner; refuses anywhere else (exit 5
``not_macos``). No command runs ``sudo``.

::

    easy-ui ios doctor [--device UDID]
        {"ok", "device", "items": [{"id", "title", "status": "ok|fail|warn", "why", "fix", "needs_human"}]}
        exit 0 nothing fails; 6 a failing item needs the owner; 1 otherwise
    easy-ui ios init [--dir DIR] [--bundle-id ID] [--team ID] [--display-name NAME]
        {"dir", "bundle_id", "team", "display_name", "template", "written", "kept", "removed"}
    easy-ui ios projects [list] | add --origin URL [--title T] | remove --origin URL
        {"projects": [{"origin", "title", "accent"}]} (add also "reachable" and, when false, "hint")
    easy-ui ios build [--device UDID | --simulator]
        {"app_path", "bundle_id", "version", "build", "profile_expires", "device", "log"}
    easy-ui ios install [--device UDID] [--no-build] [--launch]
        {"installed", "skipped", "renewed", "device", "bundle_id", "version", "build", "profile_expires",
         "launched"}
    easy-ui ios status
        {"configured", "dir", "bundle_id", "device", "installed_version", "profile_expires", "days_left",
         "template_current", "projects"}
    easy-ui ios test
        {"ok", "passed", "failed": [{"test", "message"}], "simulator", "log"}

Files on this Mac (never in a repo):

- ``~/.config/easy-ui/ios.toml``: ``dir``, ``bundle_id``, ``team``, ``display_name``, ``device`` and
  ``[[projects]]`` (``origin``, ``title``, ``accent``). Written only by these commands.
- ``~/.config/easy-ui/ios-state.json``: the last install (``installed_at``, ``device``, ``bundle_id``,
  ``version``, ``build``, ``profile_expires``, ``template``), written only after ``devicectl`` reported
  success.
- ``~/.config/easy-ui/ios-last.json``: how the last build, install and launch ended (for ``doctor``).
- ``~/.config/easy-ui/ios-install.lock``: one install at a time (a second one exits 75 ``busy``).
- ``<dir>/.easyui-ios.json``: the template's SHA-256, easy-ui's version and the template files copied.
- ``<dir>/build/logs/``: the full ``xcodebuild`` logs (the last ten are kept).

Every subprocess goes through ``RUNNER`` (a ``Runner``: one process group per call, killed on its
timeout); tests replace it with a fake. ``http_get`` (the reachability check of ``projects add``) is
replaced the same way.

Public API
----------
``register(subparsers)``      adds the ``ios`` command (see ``easyui.cli`` for the module contract).
``Runner``, ``RunResult``     the subprocess runner; ``RUNNER`` is the one in use.
``TEMPLATE_DIR``              the app template shipped in the package (``ios_app/``).
``template_sha256(root) -> str``   the SHA-256 of a template tree (relative paths and contents).
``check_origin(text) -> str``      ``https://host`` or ``ValueError`` (https only, host only, port 443).
``classify_build_failure(log, *, timed_out) -> EasyUIError``   one xcodebuild failure in plain words.
``profile_expiry(plist_bytes) -> str | None``   ``ExpirationDate`` of a decoded provisioning profile.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import hashlib
import json
import os
import plistlib
import re
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from easyui import __version__, appicon
from easyui.errors import (
    ConfigError,
    EasyUIError,
    NeedsHuman,
    NotAvailable,
    NotFound,
    Refused,
    TemporaryFailure,
    UsageError,
)

TEMPLATE_DIR = Path(__file__).resolve().parent / "ios_app"
PROJECT_FILE = "EasyDashboards.xcodeproj"
SCHEME = "EasyDashboards"
APP_FOLDER = "EasyDashboards"
APP_NAME = "EasyDashboards.app"
PROJECTS_FILE = f"{APP_FOLDER}/Projects.json"
ICON_SET = f"{APP_FOLDER}/Assets.xcassets/AppIcon.appiconset"
ICON_FILE = "AppIcon.png"  # the name the template's Contents.json gives the 1024 px icon
LOCAL_XCCONFIG = "Local.xcconfig"
MARKER = ".easyui-ios.json"
DEFAULT_DISPLAY_NAME = "Dashboards"
DEFAULT_DIR = "~/Library/Application Support/easy-ui/ios"
MIN_XCODE = 16
MIN_MACOS = (14, 5)
MAX_PROJECTS = 20
EXPIRY_WARN_DAYS = 2
BUILD_TIMEOUT = 15 * 60
INSTALL_TIMEOUT = 5 * 60
SHORT_TIMEOUT = 30
DEVICE_TIMEOUT = 60
LOGS_KEPT = 10
LOG_TAIL_LINES = 40

PLATFORM = sys.platform
XCODEBUILD = "/usr/bin/xcodebuild"
XCRUN = "/usr/bin/xcrun"
SECURITY = "/usr/bin/security"
SW_VERS = "/usr/bin/sw_vers"
XCODE_SELECT = "/usr/bin/xcode-select"
DEFAULTS = "/usr/bin/defaults"

# Files of the template that are never copied (the owner's own, or editor droppings), and the files of
# the generated folder that init keeps when they exist (written by build).
_NOT_TEMPLATE = re.compile(r"(^|/)(\.DS_Store|__pycache__|xcuserdata|build|Local\.xcconfig|\.easyui-ios\.json)(/|$)")
_KEPT = (PROJECTS_FILE,)

_BUNDLE_ID = re.compile(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+\Z")
_TEAM = re.compile(r"[A-Z0-9]{10}\Z")
_DEVICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{7,63}\Z")
_DISPLAY_NAME = re.compile(r"[^\W_][\w .'&-]{0,29}\Z")
_HOST_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f‪-‮⁦-⁩]")
_HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")

# Words for the owner (plan 2.6: fixed templates, never text from a tool or a server).
SAY_APPLE_ACCOUNT = ("Open Xcode, choose Xcode > Settings > Accounts, press +, choose Apple Account and sign in. "
                     "This lets this Mac put our own app on your iPhone; it costs nothing.")
SAY_CABLE = "Connect your iPhone to the Mac with a cable, unlock it, tap Trust, then enter your iPhone passcode."
SAY_CODESIGN = ('A window on this Mac asks for your Mac password ("codesign wants to use key ..."). Type it and '
                "press Always Allow.")
SAY_DEVELOPER_MODE = ("On the iPhone: Settings > Privacy & Security > Developer Mode > On, then Restart, then Turn On "
                      "and enter your passcode. This switch is what lets an app that is not from the App Store run; "
                      "it stays on.")
SAY_TRUST = ("On the iPhone: Settings > General > VPN & Device Management > Apple Development > Trust. The iPhone "
             "needs internet for this.")
SAY_UNLOCK = "Unlock your iPhone and keep it on the same Wi-Fi as this Mac."
SAY_XCODE = "Install Xcode (version 16 or later) from the App Store, open it once, then try again."
SAY_XCODE_SELECTED = "Open Xcode, choose Xcode > Settings > Locations, and pick this Xcode under Command Line Tools."
SAY_LICENSE = "Open Xcode once and press Agree on its license."
SAY_IOS_PLATFORM = "Open Xcode, choose Xcode > Settings > Components, and get the iOS platform."
SAY_MACOS = "Update macOS (System Settings > General > Software Update); Xcode 16 needs macOS 14.5 or later."


# ---------------------------------------------------------------- the runner


@dataclass
class RunResult:
    argv: list[str]
    returncode: int
    output: str = ""
    errors: str = ""
    timed_out: bool = False


class Runner:
    """Runs one program with a time limit, in its own process group, never through a shell.

    With ``log`` the program's output and errors go to that file (``output`` is its last 4 MiB);
    without, ``output`` is its standard output and ``errors`` its standard error. On the time limit the
    whole group gets SIGTERM, then SIGKILL after 5 seconds, and ``timed_out`` is true. A program that
    cannot be started gives ``returncode`` 127 and the reason in ``errors``.
    """

    TAIL_BYTES = 4 * 1024 * 1024

    def run(self, argv: Sequence[str], *, timeout: float, log: Path | None = None) -> RunResult:
        argv = [str(a) for a in argv]
        with contextlib.ExitStack() as stack:
            if log is not None:
                out = stack.enter_context(open(log, "w+b"))
                err: Any = subprocess.STDOUT
            else:
                out = stack.enter_context(tempfile.TemporaryFile())
                err = stack.enter_context(tempfile.TemporaryFile())
            try:
                proc = subprocess.Popen(  # noqa: S603 - fixed absolute tools, argument lists, no shell
                    argv, stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True)
            except OSError as e:
                return RunResult(argv, 127, "", f"{argv[0]} could not be started: {e.strerror or e}")
            timed_out = False
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                self._kill(proc)
            out.seek(0, os.SEEK_END)
            size = out.tell()
            out.seek(max(0, size - self.TAIL_BYTES))
            text = out.read().decode("utf-8", "replace")
            errors = ""
            if log is None:
                err.seek(0)
                errors = err.read(self.TAIL_BYTES).decode("utf-8", "replace")
            return RunResult(argv, proc.returncode if not timed_out else -9, text, errors, timed_out)

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        for sig, wait in ((signal.SIGTERM, 5), (signal.SIGKILL, 5)):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, sig)
            try:
                proc.wait(timeout=wait)
                return
            except subprocess.TimeoutExpired:
                continue


RUNNER: Runner = Runner()


def _run(argv: Sequence[str], *, timeout: float, log: Path | None = None) -> RunResult:
    return RUNNER.run(list(argv), timeout=timeout, log=log)


def _run_json(argv: Sequence[str], *, timeout: float) -> tuple[RunResult, dict[str, Any]]:
    """Run a ``devicectl``/``simctl`` call whose answer is a JSON file (``--json-output``) or stdout."""
    with tempfile.TemporaryDirectory(prefix="easyui-ios-") as tmp:
        path = Path(tmp) / "out.json"
        argv = [*argv, "--json-output", str(path)] if "devicectl" in argv else list(argv)
        res = _run(argv, timeout=timeout)
        raw = ""
        if path.is_file():
            raw = path.read_text("utf-8", "replace")
        elif "devicectl" not in argv:
            raw = res.output
    try:
        doc = json.loads(raw) if raw.strip() else {}
    except ValueError:
        doc = {}
    return res, doc if isinstance(doc, dict) else {}


def _strings(value: Any) -> list[str]:
    """Every string inside a JSON value (devicectl wraps its error texts in nested dicts)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def http_get(url: str, *, timeout: float = 5.0, limit: int = 64 * 1024) -> tuple[int, bytes]:
    """GET ``url`` without following redirects; ``(status, body)``. Raises ``OSError`` when unreachable."""

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a: Any, **k: Any) -> None:
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": f"easy-ui/{__version__}"})
    try:
        with opener.open(req, timeout=timeout) as resp:  # noqa: S310 - https only (check_origin)
            return resp.status, resp.read(limit)
    except urllib.error.HTTPError as e:
        return e.code, b""
    except urllib.error.URLError as e:
        raise OSError(str(e.reason)) from e


# ---------------------------------------------------------------- small helpers


def _now() -> float:
    return time.time()


def _fail(cls: type[EasyUIError], message: str, *, hint: str | None = None, code: str | None = None,
          problems: list[dict[str, Any]] | None = None, **extra: Any) -> EasyUIError:
    """An error whose JSON also carries ``extra`` fields (``log_tail``, ``log``, ``teams``, ...)."""
    e = cls(message, hint=hint, code=code, problems=problems)
    if extra:
        base = e.to_dict

        def to_dict() -> dict[str, Any]:
            d = base()
            d["error"].update(extra)
            return d

        e.to_dict = to_dict  # type: ignore[method-assign]
    return e


def _require_macos() -> None:
    if PLATFORM != "darwin":
        raise Refused(
            "easy-ui ios builds the iPhone app with Xcode, so it runs only on the owner's Mac, never on a server.",
            hint="Run it on your Mac, where Xcode is installed.", code="not_macos")


def _config_dir() -> Path:
    return Path.home() / ".config" / "easy-ui"


def _config_path() -> Path:
    return _config_dir() / "ios.toml"


def _state_path() -> Path:
    return _config_dir() / "ios-state.json"


def _last_path() -> Path:
    return _config_dir() / "ios-last.json"


def _write_atomic(path: Path, data: bytes, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _read_json(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _iso(t: _dt.datetime) -> str:
    if t.tzinfo is None:
        t = t.replace(tzinfo=_dt.UTC)
    return t.astimezone(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(text: Any) -> float | None:
    if not isinstance(text, str):
        return None
    try:
        return _dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_dt.UTC).timestamp()
    except ValueError:
        return None


def _days_left(expires: Any) -> int | None:
    t = _parse_iso(expires)
    return None if t is None else int((t - _now()) // 86400)


def _show(path: Path) -> str:
    try:
        return "~/" + str(path.resolve().relative_to(Path.home().resolve()))
    except (ValueError, OSError):
        return str(path)


# ---------------------------------------------------------------- per-Mac configuration


def _toml_str(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif o < 0x20 or o == 0x7F:
            out.append(f"\\u{o:04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


@dataclass
class IOSConfig:
    dir: str | None = None
    bundle_id: str | None = None
    team: str | None = None
    display_name: str | None = None
    device: str | None = None
    projects: list[dict[str, Any]] | None = None
    exists: bool = False

    def path_dir(self) -> Path:
        return Path(self.dir or DEFAULT_DIR).expanduser()

    def to_toml(self) -> str:
        lines = ["# easy-ui ios: this Mac's settings for the Dashboards iPhone app. Written by easy-ui ios;",
                 "# it holds this Mac's own values (team, device), so it never goes into a repo."]
        for key in ("dir", "bundle_id", "team", "display_name", "device"):
            v = getattr(self, key)
            if v:
                lines.append(f"{key} = {_toml_str(v)}")
        for p in self.projects or []:
            lines += ["", "[[projects]]", f"origin = {_toml_str(p['origin'])}", f"title = {_toml_str(p['title'])}"]
            if p.get("accent"):
                lines.append(f"accent = {_toml_str(p['accent'])}")
        return "\n".join(lines) + "\n"


def load_config() -> IOSConfig:
    path = _config_path()
    if not path.exists():
        return IOSConfig(projects=[])
    try:
        raw = tomllib.loads(path.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{_show(path)} could not be read: {e}.",
                          hint="Fix the file or move it aside; easy-ui ios init writes a new one.",
                          code="ios_config_invalid") from e
    cfg = IOSConfig(exists=True, projects=[])
    for key in ("dir", "bundle_id", "team", "display_name", "device"):
        v = raw.get(key)
        if v is not None and not isinstance(v, str):
            raise ConfigError(f"{key} in {_show(path)} must be text.", hint="Fix it, or run easy-ui ios init again.",
                              code="ios_config_invalid")
        setattr(cfg, key, v or None)
    for p in raw.get("projects") or []:
        if not isinstance(p, dict) or not isinstance(p.get("origin"), str):
            raise ConfigError(f"Each [[projects]] in {_show(path)} needs an origin.",
                              hint="Fix it, or remove it and add it again with easy-ui ios projects add.",
                              code="ios_config_invalid")
        try:
            origin = check_origin(p["origin"])
        except ValueError as e:
            raise ConfigError(f"{_show(path)}: {e}", hint="Remove it with easy-ui ios projects remove --origin ...",
                              code="ios_config_invalid") from e
        title = p.get("title") if isinstance(p.get("title"), str) else origin.split("//", 1)[1].split(".")[0]
        accent = p.get("accent") if isinstance(p.get("accent"), str) and _HEX.match(p["accent"]) else None
        cfg.projects.append({"origin": origin, "title": title, "accent": accent})
    return cfg


def save_config(cfg: IOSConfig) -> None:
    _write_atomic(_config_path(), cfg.to_toml().encode("utf-8"), 0o600)
    cfg.exists = True


def _record_last(step: str, exit_code: int, code: str | None) -> None:
    doc = _read_json(_last_path())
    doc[step] = {"at": int(_now()), "exit": int(exit_code), "code": code}
    with contextlib.suppress(OSError):
        _write_atomic(_last_path(), json.dumps(doc, indent=2).encode(), 0o600)


# ---------------------------------------------------------------- checks of what the owner gives


def check_origin(text: str) -> str:
    """``https://host`` from ``text``; ``ValueError`` for anything but https with a bare host (port 443 only)."""
    if not isinstance(text, str) or not text or _CONTROL.search(text) or " " in text:
        raise ValueError("The address must be written as https://<name>, with no spaces.")
    m = re.match(r"([A-Za-z][A-Za-z0-9+.-]*)://([^/?#]*)(.*)\Z", text)
    if not m:
        raise ValueError(f"{text[:80]!r} is not an address like https://<name>.")
    scheme, netloc, rest = m.group(1).lower(), m.group(2), m.group(3)
    if scheme != "https":
        raise ValueError(f"{text[:80]!r} does not start with https://; the app opens only https addresses.")
    if rest not in ("", "/"):
        raise ValueError(f"{text[:80]!r} has a path, query or fragment; give only https://<name>.")
    if "@" in netloc:
        raise ValueError(f"{text[:80]!r} has a user part; give only https://<name>.")
    host, _, port = netloc.partition(":")
    if port not in ("", "443"):
        raise ValueError(f"{text[:80]!r} names port {port}; the app opens only the usual https port (443).")
    host = host.lower().rstrip(".")
    labels = host.split(".")
    if not host or len(host) > 253 or not all(_HOST_LABEL.match(x) for x in labels) or len(labels) < 2:
        raise ValueError(f"{text[:80]!r} does not name a host like <server>.<tailnet>.ts.net.")
    return f"https://{host}"


def _check_bundle_id(value: str) -> str:
    if not _BUNDLE_ID.match(value) or len(value) > 155:
        raise UsageError(
            f"{value[:80]!r} is not a bundle id. A bundle id is a reverse-DNS name of letters, digits and "
            "hyphens with dots between, picked once and kept.",
            hint="For example: easy-ui ios init --bundle-id <your-word>.dashboards", code="bad_bundle_id")
    return value


def _check_team(value: str) -> str:
    if not _TEAM.match(value):
        raise UsageError(f"{value[:40]!r} is not a team id (10 capital letters and digits).",
                         hint="See the team ids with: easy-ui ios doctor --json", code="bad_team")
    return value


def _check_display_name(value: str) -> str:
    if not _DISPLAY_NAME.match(value):
        raise UsageError(f"{value[:40]!r} cannot be the app's name: use up to 30 letters, digits, spaces and . ' & -.",
                         hint='For example: --display-name "Dashboards"', code="bad_display_name")
    return value


def _check_device(value: str) -> str:
    if not _DEVICE.match(value):
        raise UsageError(f"{value[:40]!r} is not a device id.",
                         hint="See the paired iPhone's id with: easy-ui ios doctor --json", code="bad_device")
    return value


def _check_title(value: str) -> str:
    value = value.strip()
    if not value or len(value) > 60 or _CONTROL.search(value):
        raise UsageError("A project's title must be 1 to 60 characters with no control characters.",
                         hint='For example: --title "My project"', code="bad_title")
    return value


# ---------------------------------------------------------------- the template


def _template_files(root: Path) -> list[str]:
    files = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if _NOT_TEMPLATE.search(rel):
            continue
        if p.is_symlink():
            raise NotAvailable(f"The app template holds a link ({rel}); easy-ui copies only plain files.",
                               hint="Reinstall my-easy-ui.", code="template_invalid")
        if p.is_file():
            files.append(rel)
    return files


def template_sha256(root: Path) -> str:
    h = hashlib.sha256()
    for rel in _template_files(root):
        h.update(rel.encode() + b"\0" + hashlib.sha256((root / rel).read_bytes()).hexdigest().encode() + b"\n")
    return h.hexdigest()


def _require_template() -> Path:
    root = TEMPLATE_DIR
    if not (root / PROJECT_FILE / "project.pbxproj").is_file():
        raise NotAvailable("The iPhone app's Xcode project is not part of this installation of easy-ui.",
                           hint="Reinstall my-easy-ui (for example: uv sync), then try again.",
                           code="template_missing")
    return root


def _template_current(dir_: Path) -> bool:
    marker = _read_json(dir_ / MARKER)
    try:
        return bool(marker) and marker.get("template") == template_sha256(_require_template())
    except EasyUIError:
        return False


def _inside_git(dir_: Path) -> Path | None:
    for p in (dir_, *dir_.parents):
        if (p / ".git").exists():
            return p
    return None


def _safe_target(dir_: Path, rel: str) -> Path:
    """``dir_/rel``, refusing any link on the way (nothing is ever written outside ``dir_``)."""
    target = dir_ / rel
    p = dir_
    for part in Path(rel).parts:
        p = p / part
        if p.is_symlink():
            raise Refused(f"{_show(p)} is a link, so easy-ui did not write through it.",
                          hint="Remove the link (or choose another --dir) and run easy-ui ios init again.",
                          code="link_in_dir")
    return target


_XCCONFIG_HEADER = "// Written by easy-ui ios init for this Mac. It holds the owner's own values; never commit it."
_XCCONFIG_KEYS = ("PRODUCT_BUNDLE_IDENTIFIER", "DEVELOPMENT_TEAM", "INFOPLIST_KEY_CFBundleDisplayName",
                  "MARKETING_VERSION")


def _xcconfig(cfg: IOSConfig, existing: str = "") -> str:
    """``Local.xcconfig``: easy-ui's four settings, after any other line the owner added (kept as it is)."""
    own = re.compile(r"\s*(?:" + "|".join(_XCCONFIG_KEYS) + r")\s*=")
    others = [line for line in existing.splitlines() if line != _XCCONFIG_HEADER and not own.match(line)]
    while others and not others[-1].strip():
        others.pop()
    lines = [_XCCONFIG_HEADER, *others, f"PRODUCT_BUNDLE_IDENTIFIER = {cfg.bundle_id}"]
    if cfg.team:
        lines.append(f"DEVELOPMENT_TEAM = {cfg.team}")
    lines += [f"INFOPLIST_KEY_CFBundleDisplayName = {cfg.display_name or DEFAULT_DISPLAY_NAME}",
              f"MARKETING_VERSION = {__version__}"]
    return "\n".join(lines) + "\n"


def _write_local_xcconfig(dir_: Path, cfg: IOSConfig) -> None:
    target = _safe_target(dir_, LOCAL_XCCONFIG)
    try:
        existing = target.read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        existing = ""
    _write_atomic(target, _xcconfig(cfg, existing).encode(), 0o600)


# ---------------------------------------------------------------- team discovery


def _teams_from_certificates() -> list[dict[str, Any]]:
    """Team ids (the OU of each "Apple Development" certificate in the login keychain)."""
    res = _run([SECURITY, "find-certificate", "-a", "-c", "Apple Development", "-p"], timeout=SHORT_TIMEOUT)
    if res.returncode != 0 or "BEGIN CERTIFICATE" not in res.output:
        return []
    from cryptography import x509  # noqa: PLC0415
    from cryptography.x509.oid import NameOID  # noqa: PLC0415

    teams: dict[str, dict[str, Any]] = {}
    for block in re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", res.output, re.S):
        try:
            cert = x509.load_pem_x509_certificate(block.encode())
        except ValueError:
            continue
        for attr in cert.subject.get_attributes_for_oid(NameOID.ORGANIZATIONAL_UNIT_NAME):
            ou = str(attr.value)
            if _TEAM.match(ou):
                teams.setdefault(ou, {"team": ou, "name": None, "free": None})
    return list(teams.values())


def _teams_from_xcode() -> list[dict[str, Any]]:
    """Teams of the accounts signed in to Xcode (read from Xcode's settings; nothing is changed)."""
    res = _run([DEFAULTS, "export", "com.apple.dt.Xcode", "-"], timeout=SHORT_TIMEOUT)
    if res.returncode != 0 or not res.output.strip():
        return []
    try:
        prefs = plistlib.loads(res.output.encode("utf-8"))
    except (ValueError, plistlib.InvalidFileException):
        return []
    teams: dict[str, dict[str, Any]] = {}
    by_account = prefs.get("IDEProvisioningTeamByIdentifier") or prefs.get("IDEProvisioningTeams") or {}
    if isinstance(by_account, dict):
        for entries in by_account.values():
            for t in entries if isinstance(entries, list) else []:
                tid = t.get("teamID") if isinstance(t, dict) else None
                if isinstance(tid, str) and _TEAM.match(tid):
                    name = t.get("teamName") if isinstance(t.get("teamName"), str) else None
                    teams.setdefault(tid, {"team": tid, "name": name, "free": bool(t.get("isFreeProvisioningTeam"))})
    return list(teams.values())


def _discover_team() -> tuple[str | None, list[dict[str, Any]]]:
    """``(team, every team seen)``: the one team when there is exactly one, else ``None``."""
    teams = _teams_from_certificates()
    if not teams:
        teams = _teams_from_xcode()
    return (teams[0]["team"] if len(teams) == 1 else None), teams


def _several_teams(teams: list[dict[str, Any]]) -> EasyUIError:
    listed = ", ".join(t["team"] + (f" ({t['name']})" if t.get("name") else "") for t in teams)
    return _fail(NeedsHuman, f"This Mac knows more than one Apple team ({listed}), so easy-ui did not pick one.",
                 hint="Ask the owner which team signs the app, then run: easy-ui ios init --team <TEAM>",
                 code="several_teams", teams=teams)


# ---------------------------------------------------------------- devices


def _list_devices() -> tuple[RunResult, list[dict[str, Any]]]:
    res, doc = _run_json([XCRUN, "devicectl", "list", "devices"], timeout=DEVICE_TIMEOUT)
    devices = []
    for d in ((doc.get("result") or {}).get("devices") or []) if isinstance(doc.get("result"), dict) else []:
        if not isinstance(d, dict):
            continue
        hw = d.get("hardwareProperties") or {}
        conn = d.get("connectionProperties") or {}
        props = d.get("deviceProperties") or {}
        if hw.get("platform") != "iOS" or hw.get("reality", "physical") != "physical":
            continue
        udid = hw.get("udid")
        if not isinstance(udid, str) or not _DEVICE.match(udid):
            continue
        devices.append({
            "udid": udid,
            "identifier": d.get("identifier"),
            "name": props.get("name"),
            "model": hw.get("marketingName"),
            "paired": conn.get("pairingState") == "paired",
            "tunnel": conn.get("tunnelState"),
            "transport": conn.get("transportType"),
            "developer_mode": props.get("developerModeStatus"),
        })
    return res, devices


def _device_details(udid: str) -> dict[str, Any]:
    _res, doc = _run_json([XCRUN, "devicectl", "device", "info", "details", "--device", udid], timeout=DEVICE_TIMEOUT)
    result = doc.get("result") if isinstance(doc.get("result"), dict) else {}
    props = result.get("deviceProperties") if isinstance(result.get("deviceProperties"), dict) else {}
    return props


def _pick_device(given: str | None, cfg: IOSConfig) -> tuple[str, dict[str, Any] | None]:
    """The device to use: ``--device``, else ``ios.toml``'s, else the one paired iPhone (then saved)."""
    if given:
        return _check_device(given), None
    if cfg.device:
        return cfg.device, None
    _res, devices = _list_devices()
    paired = [d for d in devices if d["paired"]]
    if not paired:
        raise NeedsHuman("No iPhone is paired with this Mac yet.", hint=f"Ask the owner: {SAY_CABLE}",
                         code="device_paired")
    if len(paired) > 1:
        raise _fail(UsageError, "More than one iPhone is paired with this Mac, so easy-ui did not pick one.",
                    hint="Say which with --device UDID (the ids are in: easy-ui ios doctor --json).",
                    code="several_devices", devices=[{"udid": d["udid"], "name": d["name"]} for d in paired])
    udid = paired[0]["udid"]
    if cfg.exists:
        cfg.device = udid
        save_config(cfg)
    return udid, paired[0]


# ---------------------------------------------------------------- doctor


def _item(id_: str, title: str, status: str, why: str, fix: str | None = None, needs_human: bool = False) -> dict:
    return {"id": id_, "title": title, "status": status, "why": why, "fix": fix,
            "needs_human": bool(needs_human and status == "fail")}


def _version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", text)[:3])


def _doctor(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    _require_macos()
    cfg = load_config()
    items: list[dict[str, Any]] = []
    not_checked = "not checked until Xcode works"

    r = _run([SW_VERS, "-productVersion"], timeout=SHORT_TIMEOUT)
    ver = r.output.strip()
    if r.returncode == 0 and _version_tuple(ver) >= MIN_MACOS:
        items.append(_item("macos", "macOS", "ok", f"macOS {ver}"))
    else:
        items.append(_item("macos", "macOS", "fail", f"macOS {ver or 'unknown'} is older than 14.5", SAY_MACOS, True))

    r = _run([XCODEBUILD, "-version"], timeout=SHORT_TIMEOUT)
    m = re.search(r"^Xcode (\d+)(\.[\d.]+)?", r.output, re.M)
    xcode_ok = r.returncode == 0 and bool(m) and int(m.group(1)) >= MIN_XCODE
    if xcode_ok:
        items.append(_item("xcode", "Xcode", "ok", m.group(0)))
    elif r.returncode == 0 and m:
        items.append(_item("xcode", "Xcode", "fail", f"{m.group(0)} is older than Xcode 16", SAY_XCODE, True))
    else:
        items.append(_item("xcode", "Xcode", "fail", "Xcode is not installed or not chosen", SAY_XCODE, True))

    r = _run([XCODE_SELECT, "-p"], timeout=SHORT_TIMEOUT)
    path = r.output.strip()
    if r.returncode == 0 and path.endswith(".app/Contents/Developer"):
        items.append(_item("xcode_selected", "Xcode chosen for building", "ok", "the command line uses Xcode"))
    else:
        items.append(_item("xcode_selected", "Xcode chosen for building", "fail",
                           "the command line uses the Command Line Tools, not Xcode", SAY_XCODE_SELECTED, True))

    if xcode_ok:
        r = _run([XCODEBUILD, "-license", "check"], timeout=SHORT_TIMEOUT)
        items.append(_item("xcode_license", "Xcode license", "ok", "accepted") if r.returncode == 0 else
                     _item("xcode_license", "Xcode license", "fail", "not accepted yet", SAY_LICENSE, True))
        r = _run([XCODEBUILD, "-showsdks"], timeout=SHORT_TIMEOUT)
        items.append(_item("ios_platform", "iOS platform", "ok", "installed") if "-sdk iphoneos" in r.output else
                     _item("ios_platform", "iOS platform", "fail", "Xcode has no iOS platform yet", SAY_IOS_PLATFORM,
                           True))
    else:
        items.append(_item("xcode_license", "Xcode license", "warn", not_checked))
        items.append(_item("ios_platform", "iOS platform", "warn", not_checked))

    r = _run([SECURITY, "find-identity", "-v", "-p", "codesigning"], timeout=SHORT_TIMEOUT)
    if '"Apple Development:' in r.output:
        items.append(_item("apple_account", "Apple account", "ok", "this Mac can sign apps"))
    else:
        items.append(_item("apple_account", "Apple account", "warn",
                           "not signed yet: the first build tells a missing account from a first time",
                           SAY_APPLE_ACCOUNT))

    last = _read_json(_last_path())
    if (last.get("build") or {}).get("code") == "codesign_access":
        items.append(_item("codesign_access", "Signing allowed", "fail",
                           "the last build waited for the Mac password window", SAY_CODESIGN, True))
    else:
        items.append(_item("codesign_access", "Signing allowed", "ok",
                           "the last build did not stop at the Mac password window"))

    if cfg.team:
        items.append(_item("team", "Team", "ok", f"team {cfg.team}"))
    else:
        found, teams = _discover_team()
        if len(teams) > 1:
            items.append(_item("team", "Team", "fail", "this Mac knows more than one team: "
                               + ", ".join(t["team"] for t in teams), "easy-ui ios init --team <TEAM>"))
        elif found:
            items.append(_item("team", "Team", "warn", f"team {found} found; easy-ui ios init records it",
                               "easy-ui ios init"))
        else:
            items.append(_item("team", "Team", "warn", "no team yet: the first build fills it in"))

    device = args.device or cfg.device
    if device:
        _check_device(device)
    chosen: dict[str, Any] | None = None
    if xcode_ok:
        _r, devices = _list_devices()
        paired = [d for d in devices if d["paired"]]
        if device:
            chosen = next((d for d in devices if device in (d["udid"], d["identifier"])), None)
        elif len(paired) == 1:
            chosen = paired[0]
        if chosen and chosen["paired"]:
            items.append(_item("device_paired", "iPhone paired", "ok", f"{chosen['model'] or 'iPhone'} is paired"))
        elif len(paired) > 1 and not device:
            items.append(_item("device_paired", "iPhone paired", "fail",
                               "more than one iPhone is paired: " + ", ".join(d["udid"] for d in paired),
                               "easy-ui ios doctor --device UDID"))
        else:
            items.append(_item("device_paired", "iPhone paired", "fail", "no iPhone is paired with this Mac",
                               SAY_CABLE, True))
        if chosen and chosen["paired"]:
            mode = _device_details(chosen["udid"]).get("developerModeStatus") or chosen.get("developer_mode")
            if mode == "enabled":
                items.append(_item("developer_mode", "Developer Mode", "ok", "on"))
            elif mode == "disabled" or (last.get("install") or {}).get("code") == "developer_mode":
                items.append(_item("developer_mode", "Developer Mode", "fail", "off on the iPhone",
                                   SAY_DEVELOPER_MODE, True))
            else:
                items.append(_item("developer_mode", "Developer Mode", "warn",
                                   "not known yet: the switch appears after the first install"))
            if chosen["tunnel"] in ("connected", "disconnected") and chosen["transport"]:
                items.append(_item("device_reachable", "iPhone reachable", "ok", f"by {chosen['transport']}"))
            else:
                items.append(_item("device_reachable", "iPhone reachable", "fail",
                                   "the iPhone is locked, asleep or not on this Mac's Wi-Fi", SAY_UNLOCK, True))
        else:
            items.append(_item("developer_mode", "Developer Mode", "warn", "not checked until an iPhone is paired"))
            items.append(_item("device_reachable", "iPhone reachable", "warn", "not checked until an iPhone is paired"))
    else:
        for id_, title in (("device_paired", "iPhone paired"), ("developer_mode", "Developer Mode"),
                           ("device_reachable", "iPhone reachable")):
            items.append(_item(id_, title, "warn", not_checked))

    if any((last.get(step) or {}).get("code") == "developer_trusted" for step in ("install", "launch")):
        items.append(_item("developer_trusted", "Developer trusted", "fail",
                           "the iPhone refused to open the app until its developer is trusted", SAY_TRUST, True))
    else:
        items.append(_item("developer_trusted", "Developer trusted", "ok",
                           "the last launch did not fail for an untrusted developer"))

    state = _read_json(_state_path())
    if state and state.get("bundle_id") == cfg.bundle_id and cfg.bundle_id:
        items.append(_item("app_installed", "App installed", "ok", f"version {state.get('version')} "
                           f"(build {state.get('build')})"))
        left = _days_left(state.get("profile_expires"))
        if left is None:
            items.append(_item("profile_expiry", "Weekly renewal", "warn", "the expiry date is not known",
                               "easy-ui ios install"))
        elif left < 0:
            items.append(_item("profile_expiry", "Weekly renewal", "fail", "the app has expired and will not open",
                               f"easy-ui ios install ({SAY_UNLOCK})"))
        elif left < EXPIRY_WARN_DAYS:
            items.append(_item("profile_expiry", "Weekly renewal", "warn", f"the app stops in {left} day(s)",
                               f"easy-ui ios install ({SAY_UNLOCK})"))
        else:
            items.append(_item("profile_expiry", "Weekly renewal", "ok", f"{left} days left"))
    else:
        items.append(_item("app_installed", "App installed", "warn", "not installed from this Mac yet",
                           "easy-ui ios install"))
        items.append(_item("profile_expiry", "Weekly renewal", "warn", "nothing installed yet"))

    fails = [i for i in items if i["status"] == "fail"]
    code = 6 if any(i["needs_human"] for i in fails) else (1 if fails else 0)
    data = {"ok": not fails, "device": chosen["udid"] if chosen else device, "items": items}
    marks = {"ok": "ok  ", "warn": "warn", "fail": "FAIL"}
    lines = [f"{marks[i['status']]}  {i['title']}: {i['why']}" + (f"\n        what to do: {i['fix']}"
                                                                  if i["fix"] and i["status"] != "ok" else "")
             for i in items]
    first = next((i for i in fails if i["needs_human"]), fails[0] if fails else None)
    lines.append("Everything needed is in place." if not fails else
                 f"Next: {first['fix']}" if first and first["fix"] else "Some checks failed; see above.")
    return Result(data, "\n".join(lines), code)


# ---------------------------------------------------------------- init


def _init(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    _require_macos()
    template = _require_template()
    cfg = load_config()
    dir_ = Path(args.dir).expanduser() if args.dir else cfg.path_dir()
    dir_ = Path(os.path.abspath(dir_))
    home = Path.home().resolve()
    real = Path(os.path.realpath(dir_))
    if real != home and home not in real.parents:
        raise Refused(f"{dir_} is not inside your home folder, so easy-ui did not put the app's project there.",
                      hint="Leave out --dir (the default is ~/Library/Application Support/easy-ui/ios) or choose a "
                      "folder in your home.", code="outside_home")
    repo = _inside_git(real)
    if repo is not None:
        raise Refused(f"{_show(dir_)} is inside a git work tree ({_show(repo)}), where Local.xcconfig with your "
                      "team and bundle id could be committed by accident.",
                      hint="Leave out --dir (the default is ~/Library/Application Support/easy-ui/ios) or choose a "
                      "folder outside any repo.", code="inside_repo")
    if real.exists() and not real.is_dir():
        raise Refused(f"{_show(dir_)} is a file, not a folder.", hint="Choose another --dir.", code="not_a_folder")
    marker_path = real / MARKER
    if real.is_dir() and any(real.iterdir()) and not marker_path.is_file():
        raise Refused(f"{_show(dir_)} already holds files that easy-ui did not make, so it changed nothing there.",
                      hint="Choose an empty or new folder with --dir.", code="dir_not_ours")

    bundle_id = args.bundle_id or cfg.bundle_id
    if not bundle_id:
        raise UsageError("The app needs a bundle id: a reverse-DNS name picked once and kept for good (a free Apple "
                         "account may register only 10 a week).",
                         hint="For example: easy-ui ios init --bundle-id <your-word>.dashboards",
                         code="bundle_id_missing")
    _check_bundle_id(bundle_id)
    display_name = _check_display_name(args.display_name or cfg.display_name or DEFAULT_DISPLAY_NAME)
    team = _check_team(args.team) if args.team else cfg.team
    if not team:
        team, teams = _discover_team()
        if len(teams) > 1:
            raise _several_teams(teams)

    old = _read_json(marker_path)
    files = _template_files(template)
    written: list[str] = []
    kept: list[str] = []
    removed: list[str] = []
    real.mkdir(parents=True, exist_ok=True)
    for rel in files:
        target = _safe_target(real, rel)
        if rel in _KEPT and target.exists():
            kept.append(rel)
            continue
        _write_atomic(target, (template / rel).read_bytes())
        written.append(rel)
    for rel in old.get("files") or []:
        if not isinstance(rel, str) or rel in files or rel in _KEPT or ".." in Path(rel).parts or rel.startswith("/"):
            continue
        target = _safe_target(real, rel)
        if target.is_file():
            target.unlink()
            removed.append(rel)
    had_local = (real / LOCAL_XCCONFIG).exists()
    if had_local:
        kept.append(LOCAL_XCCONFIG)
    if (real / "build").is_dir():
        kept.append("build/")

    cfg.dir = str(dir_) if args.dir or cfg.dir else DEFAULT_DIR
    cfg.bundle_id, cfg.display_name, cfg.team = bundle_id, display_name, team
    _write_local_xcconfig(real, cfg)
    if not had_local:
        written.append(LOCAL_XCCONFIG)
    icon = appicon.render_png(1024, accent=appicon.DEFAULT_ACCENT)
    _write_atomic(_safe_target(real, f"{ICON_SET}/{ICON_FILE}"), icon)
    written.append(f"{ICON_SET}/{ICON_FILE}")
    sha = template_sha256(template)
    _write_atomic(marker_path, json.dumps({"template": sha, "easyui": __version__, "files": files},
                                          indent=2).encode())
    save_config(cfg)

    data = {"dir": str(dir_), "bundle_id": bundle_id, "team": team, "display_name": display_name, "template": sha,
            "written": sorted(set(written)), "kept": kept, "removed": removed}
    text = (f"The app's Xcode project is ready in {_show(dir_)} (bundle id {bundle_id}, "
            + (f"team {team})." if team else "no team yet: the first build fills it in).")
            + (f" Kept: {', '.join(kept)}." if kept else "")
            + "\nNext: add a project with easy-ui ios projects add --origin https://<server>.<tailnet>.ts.net, "
            "then easy-ui ios install --launch.")
    return Result(data, text)


# ---------------------------------------------------------------- projects


def _projects_list(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    _require_macos()
    cfg = load_config()
    projects = cfg.projects or []
    lines = [f"  {p['title']}  {p['origin']}" for p in projects]
    text = ("Projects in the app (" + str(len(projects)) + "):\n" + "\n".join(lines)) if projects else \
        "No project is in the app yet. Add one with: easy-ui ios projects add --origin https://<server>.<tailnet>.ts.net"
    return Result({"projects": projects}, text)


def _probe(origin: str) -> tuple[bool, dict[str, Any]]:
    """Whether ``origin`` answers like an easy-ui server, and its public ``app`` block (title, accent)."""
    try:
        status, body = http_get(origin + "/api/session")
    except OSError:
        return False, {}
    if status != 200:
        return False, {}
    try:
        doc = json.loads(body)
    except ValueError:
        return False, {}
    app = doc.get("app") if isinstance(doc, dict) else None
    if not isinstance(app, dict) or not isinstance(doc.get("signed_in"), bool):
        return False, {}
    return True, app


def _projects_add(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    _require_macos()
    try:
        origin = check_origin(args.origin)
    except ValueError as e:
        raise UsageError(str(e), hint="For example: easy-ui ios projects add --origin https://<server>.<tailnet>.ts.net",
                         code="bad_origin") from e
    title = _check_title(args.title) if args.title is not None else None
    cfg = load_config()
    projects = cfg.projects or []
    existing = next((p for p in projects if p["origin"] == origin), None)
    if existing is None and len(projects) >= MAX_PROJECTS:
        raise Refused(f"The app holds at most {MAX_PROJECTS} projects.", hint="Remove one first: easy-ui ios projects "
                      "remove --origin URL", code="too_many_projects")
    reachable, app = _probe(origin)
    if title is None:
        t = app.get("title") if isinstance(app.get("title"), str) else None
        try:
            title = _check_title(t) if t else None
        except UsageError:
            title = None
        title = title or (existing or {}).get("title") or origin.split("//", 1)[1].split(".")[0]
    accent = app.get("accent") if isinstance(app.get("accent"), str) and _HEX.match(app["accent"]) else None
    entry = {"origin": origin, "title": title, "accent": accent or (existing or {}).get("accent")}
    if existing is None:
        projects.append(entry)
    else:
        existing.update(entry)
    cfg.projects = projects
    save_config(cfg)
    data: dict[str, Any] = {"projects": projects, "added": entry, "reachable": reachable}
    text = f"Added {title} ({origin}). It reaches the phone with the next: easy-ui ios install"
    if not reachable:
        data["hint"] = ("It did not answer like an easy-ui dashboard server: check the name, and that Tailscale is on "
                        "on this Mac. It stays in the list.")
        text += "\nNote: " + data["hint"]
    return Result(data, text)


def _projects_remove(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    _require_macos()
    try:
        origin = check_origin(args.origin)
    except ValueError as e:
        raise UsageError(str(e), hint="See the list with: easy-ui ios projects", code="bad_origin") from e
    cfg = load_config()
    projects = cfg.projects or []
    left = [p for p in projects if p["origin"] != origin]
    if len(left) == len(projects):
        raise NotFound(f"{origin} is not in the app's list, so nothing was removed.",
                       hint="See the list with: easy-ui ios projects", code="unknown_project")
    cfg.projects = left
    save_config(cfg)
    return Result({"projects": left, "removed": origin},
                  f"Removed {origin}. It leaves the phone with the next: easy-ui ios install")


# ---------------------------------------------------------------- build


def _require_init(cfg: IOSConfig) -> Path:
    dir_ = cfg.path_dir()
    if not cfg.bundle_id or not (dir_ / MARKER).is_file() or not (dir_ / PROJECT_FILE / "project.pbxproj").is_file():
        raise NotFound("The app's Xcode project has not been made on this Mac yet.",
                       hint="Run: easy-ui ios init --bundle-id <your-word>.dashboards", code="not_initialised")
    return dir_


def _projects_json(projects: list[dict[str, Any]]) -> bytes:
    """``Projects.json`` as the app reads it: ``{"projects": [{"origin", "title"[, "accent"]}]}``. No ``id``:
    the app derives it from the origin, so it stays the same across builds."""
    out = []
    for p in projects:
        entry = {"origin": check_origin(p["origin"]), "title": p["title"]}
        if p.get("accent"):
            entry["accent"] = p["accent"]
        out.append(entry)
    return (json.dumps({"projects": out}, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _new_log(dir_: Path, what: str) -> Path:
    logs = dir_ / "build" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    old = sorted(logs.glob("*.log"))
    for p in old[: max(0, len(old) - (LOGS_KEPT - 1))]:
        with contextlib.suppress(OSError):
            p.unlink()
    return logs / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(_now()))}-{what}.log"


def _tail(text: str, n: int = LOG_TAIL_LINES) -> list[str]:
    return text.rstrip("\n").splitlines()[-n:]


_STEP = re.compile(r"^([A-Z][A-Za-z]+) \S")
_PROBLEM = re.compile(r"^(?P<file>/[^:\n]+?):(?P<line>\d+):(?:\d+:)? error: (?P<msg>.+)$", re.M)
_ERROR_LINE = re.compile(r"^(?:xcodebuild: )?error: (?P<msg>.+)$", re.M)

_SIGNING = (
    ("codesign_access", re.compile(r"errSecInternalComponent|User interaction is not allowed", re.I),
     "Signing stopped because macOS did not let Xcode use the signing key.", SAY_CODESIGN),
    ("app_id_limit", re.compile(r"maximum (?:number of )?app ?ids?|maximum number of apps|app id limit", re.I),
     "Your free Apple account has used up the app ids it may register this week.",
     "Wait a few days and build again; do not change the bundle id (that uses up another one)."),
    ("bundle_id_taken", re.compile(r"cannot be registered to your development team|is not available\. "
                                   r"(?:Please enter a different string|Change your bundle identifier)", re.I),
     "This bundle id belongs to another Apple account.",
     "Pick another prefix: easy-ui ios init --bundle-id <another-word>.dashboards, then build again."),
    ("device_not_registered", re.compile(r"has no devices from which to generate|is not registered|"
                                         r"device .{0,80} isn't registered", re.I),
     "The iPhone is not registered with your Apple account yet.",
     f"Ask the owner: {SAY_CABLE} Then build again (it registers the iPhone)."),
    ("apple_account", re.compile(r"requires a development team|No Accounts|No account for team|"
                                 r"session has expired|sign in (?:again )?(?:with|to) your Apple", re.I),
     "Xcode is not signed in to the owner's Apple account (or asks to sign in again).",
     f"Ask the owner: {SAY_APPLE_ACCOUNT}"),
)
_NOT_CONNECTED = re.compile(r"Unable to find a (?:destination|device) matching|is not connected|"
                            r"device is (?:busy|locked|not available)|Timed out waiting for", re.I)


def classify_build_failure(log: str, *, timed_out: bool, log_path: str | None = None) -> EasyUIError:
    """The error for a failed ``xcodebuild`` run, from its log."""
    tail = _tail(log)
    extra = {"log_tail": tail, "log": log_path}
    if timed_out:
        steps = [m.group(1) for line in log.splitlines() if (m := _STEP.match(line))]
        if steps and steps[-1] == "CodeSign":
            return _fail(NeedsHuman, "The build waited for the Mac password window and ran out of time.",
                         hint=f"Ask the owner: {SAY_CODESIGN} Then build again.", code="codesign_access", **extra)
        return _fail(EasyUIError, f"The build took longer than {BUILD_TIMEOUT // 60} minutes and was stopped.",
                     hint="Read the log, then build again.", code="build_timeout", **extra)
    for code, pattern, message, hint in _SIGNING:
        if pattern.search(log):
            return _fail(NeedsHuman, message, hint=hint, code=code, **extra)
    if _NOT_CONNECTED.search(log):
        return _fail(TemporaryFailure, "The iPhone is not connected to this Mac right now.",
                     hint=f"{SAY_UNLOCK} Then try again.", code="device_not_connected", **extra)
    problems = [{"file": m.group("file"), "line": int(m.group("line")), "message": m.group("msg").strip()}
                for m in _PROBLEM.finditer(log)][:50]
    if problems:
        return _fail(EasyUIError, f"The app's code did not compile ({len(problems)} error(s)).",
                     hint="Fix the files listed under problems, then build again.", code="compile_failed",
                     problems=problems, **extra)
    return _fail(EasyUIError, "xcodebuild failed for a reason easy-ui does not recognise.",
                 hint="Read log_tail (and the full log), then build again.", code="build_failed", **extra)


def profile_expiry(plist_bytes: bytes) -> str | None:
    try:
        doc = plistlib.loads(plist_bytes)
    except (ValueError, plistlib.InvalidFileException):
        return None
    when = doc.get("ExpirationDate") if isinstance(doc, dict) else None
    return _iso(when) if isinstance(when, _dt.datetime) else None


def _app_expiry(app: Path) -> str | None:
    profile = app / "embedded.mobileprovision"
    if not profile.is_file():
        return None
    r = _run([SECURITY, "cms", "-D", "-i", str(profile)], timeout=SHORT_TIMEOUT)
    return profile_expiry(r.output.encode("utf-8")) if r.returncode == 0 else None


def _resolve_team_before_build(cfg: IOSConfig, dir_: Path) -> None:
    if cfg.team:
        return
    team, teams = _discover_team()
    if len(teams) > 1:
        raise _several_teams(teams)
    if team:
        cfg.team = team
        save_config(cfg)
        _write_local_xcconfig(dir_, cfg)


def _do_build(cfg: IOSConfig, *, device: str | None, simulator: bool) -> dict[str, Any]:
    dir_ = _require_init(cfg)
    projects = cfg.projects or []
    if not projects and not simulator:
        raise NotFound("The app would show no project: none is listed yet.",
                       hint="Add one first: easy-ui ios projects add --origin https://<server>.<tailnet>.ts.net",
                       code="no_projects")
    if not simulator:
        _resolve_team_before_build(cfg, dir_)
    _write_atomic(_safe_target(dir_, PROJECTS_FILE), _projects_json(projects))
    stamp = time.strftime("%Y%m%d%H%M", time.localtime(_now()))
    argv = [XCODEBUILD, "-project", str(dir_ / PROJECT_FILE), "-scheme", SCHEME, "-configuration", "Release"]
    if simulator:
        argv += ["-destination", "generic/platform=iOS Simulator", "-derivedDataPath", str(dir_ / "build"),
                 "CODE_SIGNING_ALLOWED=NO"]
    else:
        argv += ["-destination", f"id={device}", "-derivedDataPath", str(dir_ / "build"),
                 "-allowProvisioningUpdates", "-allowProvisioningDeviceRegistration"]
    argv += [f"CURRENT_PROJECT_VERSION={stamp}", "build"]
    log = _new_log(dir_, "build")
    res = _run(argv, timeout=BUILD_TIMEOUT, log=log)
    if res.returncode != 0 or res.timed_out:
        err = classify_build_failure(res.output, timed_out=res.timed_out, log_path=str(log))
        _record_last("build", err.exit_code, err.code)
        raise err
    products = dir_ / "build" / "Build" / "Products" / ("Release-iphonesimulator" if simulator else "Release-iphoneos")
    app = products / APP_NAME
    if not app.is_dir():
        found = sorted(products.glob("*.app")) if products.is_dir() else []
        if len(found) != 1:
            err = _fail(EasyUIError, "xcodebuild said the build worked, but the app is not where it should be.",
                        hint="Read the log, then build again.", code="app_missing", log=str(log),
                        log_tail=_tail(res.output))
            _record_last("build", err.exit_code, err.code)
            raise err
        app = found[0]
    expires = None if simulator else _app_expiry(app)
    _record_last("build", 0, None)
    if not simulator:
        with contextlib.suppress(OSError):
            _write_atomic(dir_ / "build" / "last-build.json",
                          json.dumps({"version": __version__, "build": stamp}).encode())
    if not simulator and not cfg.team:
        _resolve_team_before_build(cfg, dir_)
    return {"app_path": str(app), "bundle_id": cfg.bundle_id, "version": __version__, "build": stamp,
            "profile_expires": expires, "device": None if simulator else device, "simulator": simulator,
            "projects": len(projects), "log": str(log)}


def _build(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    _require_macos()
    if args.simulator and args.device:
        raise UsageError("Give either --device or --simulator, not both.", hint="For example: easy-ui ios build")
    cfg = load_config()
    _require_init(cfg)
    device = None if args.simulator else _pick_device(args.device, cfg)[0]
    out = _do_build(cfg, device=device, simulator=args.simulator)
    text = (f"Built the app for the simulator: {out['app_path']}" if args.simulator else
            f"Built the app (version {out['version']}, build {out['build']}) for the iPhone"
            + (f"; it runs until {out['profile_expires']}" if out["profile_expires"] else "")
            + ". Put it on the phone with: easy-ui ios install --no-build")
    return Result(out, text)


# ---------------------------------------------------------------- install


_LOCKED = re.compile(r"\bis locked\b|could not be,? unlocked|passcode|device_locked|kAMDMobileImageMounterDeviceLocked",
                     re.I)
_UNREACHABLE = re.compile(r"not connected|unavailable|could not be found|no device|timed out|not reachable|"
                          r"unable to connect|connection (?:was )?(?:lost|interrupted)", re.I)
_DEVELOPER_MODE = re.compile(r"developer mode", re.I)
_UNTRUSTED = re.compile(r"not been explicitly trusted|untrusted developer|invalid code signature|"
                        r"Unable to launch .{0,120} because it has an invalid", re.I)


def _devicectl_failure(res: RunResult, doc: dict[str, Any], what: str) -> EasyUIError:
    text = " ".join(_strings(doc.get("error"))) or (res.errors + "\n" + res.output)
    tail = _tail(res.errors or res.output or text, 20)
    if res.timed_out:
        return _fail(TemporaryFailure, f"The iPhone did not answer in time ({what}).",
                     hint=f"{SAY_UNLOCK} Then try again.", code="device_unreachable", log_tail=tail)
    if _UNTRUSTED.search(text):
        return _fail(NeedsHuman, "The iPhone will not open the app until the owner trusts its developer.",
                     hint=f"Ask the owner: {SAY_TRUST} Then: easy-ui ios install --no-build --launch",
                     code="developer_trusted", log_tail=tail)
    if _DEVELOPER_MODE.search(text):
        return _fail(NeedsHuman, "Developer Mode is off on the iPhone, so it does not accept the app.",
                     hint=f"Ask the owner: {SAY_DEVELOPER_MODE} Then: easy-ui ios install --no-build",
                     code="developer_mode", log_tail=tail)
    if _LOCKED.search(text):
        return _fail(TemporaryFailure, "The iPhone is locked.", hint=f"{SAY_UNLOCK} Then try again.",
                     code="device_locked", log_tail=tail)
    if _UNREACHABLE.search(text):
        return _fail(TemporaryFailure, "The iPhone cannot be reached from this Mac right now.",
                     hint=f"{SAY_UNLOCK} Then try again.", code="device_unreachable", log_tail=tail)
    return _fail(EasyUIError, f"devicectl failed ({what}) for a reason easy-ui does not recognise.",
                 hint="Read log_tail, then try again.", code="devicectl_failed", log_tail=tail)


def _devicectl_ok(res: RunResult, doc: dict[str, Any]) -> bool:
    return res.returncode == 0 and not res.timed_out and (doc.get("info") or {}).get("outcome", "success") == "success"


@contextlib.contextmanager
def _install_lock() -> Any:
    import fcntl  # noqa: PLC0415 - macOS only, like this command

    path = _config_dir() / "ios-install.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise TemporaryFailure("Another easy-ui ios install is running.", hint="Wait for it to finish, then "
                                   "try again.", code="busy") from None
        yield
    finally:
        os.close(fd)


def _install(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    _require_macos()
    cfg = load_config()
    dir_ = _require_init(cfg)
    with _install_lock():
        device = _pick_device(args.device, cfg)[0]
        before = _read_json(_state_path())
        if args.no_build:
            app = dir_ / "build" / "Build" / "Products" / "Release-iphoneos" / APP_NAME
            if not app.is_dir():
                raise NotFound("There is no built app to install yet.", hint="Run: easy-ui ios install (without "
                               "--no-build)", code="no_build")
            marker = _read_json(dir_ / "build" / "last-build.json")
            built = {"app_path": str(app), "bundle_id": cfg.bundle_id, "version": marker.get("version", __version__),
                     "build": marker.get("build"), "profile_expires": _app_expiry(app)}
        else:
            built = _do_build(cfg, device=device, simulator=False)
        res, doc = _run_json([XCRUN, "devicectl", "device", "install", "app", "--device", device, built["app_path"]],
                             timeout=INSTALL_TIMEOUT)
        if not _devicectl_ok(res, doc):
            err = _devicectl_failure(res, doc, "install")
            _record_last("install", err.exit_code, err.code)
            raise err
        _record_last("install", 0, None)
        marker = _read_json(dir_ / MARKER)
        state = {"installed_at": int(_now()), "device": device, "bundle_id": cfg.bundle_id,
                 "version": built["version"], "build": built["build"], "profile_expires": built["profile_expires"],
                 "template": marker.get("template")}
        _write_atomic(_state_path(), json.dumps(state, indent=2).encode(), 0o600)
        old = _parse_iso(before.get("profile_expires")) if before.get("bundle_id") == cfg.bundle_id else None
        new = _parse_iso(built["profile_expires"])
        renewed = new is not None and (old is None or new > old)
        out = {"installed": True, "skipped": False, "renewed": renewed, "device": device,
               "bundle_id": cfg.bundle_id, "version": built["version"], "build": built["build"],
               "profile_expires": built["profile_expires"], "launched": False}
        if args.launch:
            res, doc = _run_json([XCRUN, "devicectl", "device", "process", "launch", "--device", device,
                                  "--terminate-existing", cfg.bundle_id], timeout=DEVICE_TIMEOUT)
            if not _devicectl_ok(res, doc):
                err = _devicectl_failure(res, doc, "launch")
                _record_last("launch", err.exit_code, err.code)
                err.message = "The app is on the iPhone, but it did not open: " + err.message[0].lower() + \
                    err.message[1:]
                raise err
            _record_last("launch", 0, None)
            out["launched"] = True
    text = (f"The app is on the iPhone (version {out['version']}, build {out['build']})"
            + (f"; it runs until {out['profile_expires']}" if out["profile_expires"] else "")
            + (" and is open." if out["launched"] else "."))
    return Result(out, text)


# ---------------------------------------------------------------- status


def _status(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    _require_macos()
    cfg = load_config()
    dir_ = cfg.path_dir()
    configured = bool(cfg.bundle_id) and (dir_ / MARKER).is_file()
    state = _read_json(_state_path())
    mine = bool(state) and state.get("bundle_id") == cfg.bundle_id
    expires = state.get("profile_expires") if mine else None
    data = {"configured": configured, "dir": str(dir_) if cfg.exists else None, "bundle_id": cfg.bundle_id,
            "device": cfg.device, "installed_version": state.get("version") if mine else None,
            "installed_build": state.get("build") if mine else None, "profile_expires": expires,
            "days_left": _days_left(expires), "template_current": configured and _template_current(dir_),
            "projects": len(cfg.projects or [])}
    if not configured:
        text = "The iPhone app is not set up on this Mac. Start with: easy-ui ios doctor, then easy-ui ios init."
    elif not mine:
        text = f"The app's project is ready ({data['projects']} project(s)) but not installed. Run: easy-ui ios install"
    else:
        text = (f"Installed version {data['installed_version']} (build {data['installed_build']}) on the iPhone"
                + (f"; {data['days_left']} day(s) left before it needs renewing" if data["days_left"] is not None
                   else "") + ".")
        if not data["template_current"]:
            text += " A newer app template is in easy-ui: easy-ui ios init, then easy-ui ios install."
    return Result(data, text)


# ---------------------------------------------------------------- test


def _first_simulator() -> dict[str, Any] | None:
    _res, doc = _run_json([XCRUN, "simctl", "list", "devices", "available", "--json"], timeout=SHORT_TIMEOUT)
    runtimes = doc.get("devices") if isinstance(doc.get("devices"), dict) else {}
    best: tuple[tuple[int, ...], int, dict[str, Any]] | None = None
    for runtime, devices in runtimes.items():
        m = re.search(r"\.iOS-(\d+(?:-\d+)*)$", str(runtime))
        if not m or not isinstance(devices, list):
            continue
        version = tuple(int(x) for x in m.group(1).split("-"))
        for d in devices:
            if not isinstance(d, dict) or d.get("isAvailable") is False or not isinstance(d.get("udid"), str):
                continue
            iphone = 1 if "iPhone" in str(d.get("deviceTypeIdentifier", "")) + str(d.get("name", "")) else 0
            key = (version, iphone)
            if best is None or key > (best[0], best[1]):
                best = (version, iphone, {"udid": d["udid"], "name": d.get("name"),
                                          "runtime": ".".join(str(x) for x in version)})
    return best[2] if best else None


_CASE = re.compile(r"^Test Case '-\[(?P<test>[\w.]+ \w+)\]' (?P<result>passed|failed)", re.M)
_SWIFT_TESTING = re.compile(r"^[^\w\s]? ?Test (?P<test>[\w.]+\(\)) (?P<result>passed|failed)", re.M)
_ASSERT = re.compile(r"^[^\n]*?: error: -\[(?P<test>[\w.]+ \w+)\] : (?P<msg>.+)$", re.M)


def _parse_tests(log: str) -> tuple[int, list[dict[str, str]]]:
    passed = 0
    failed: dict[str, str] = {}
    messages = {m.group("test"): m.group("msg").strip() for m in _ASSERT.finditer(log)}
    for pattern in (_CASE, _SWIFT_TESTING):
        for m in pattern.finditer(log):
            if m.group("result") == "passed":
                passed += 1
            else:
                failed.setdefault(m.group("test"), messages.get(m.group("test"), "failed"))
    return passed, [{"test": t, "message": msg} for t, msg in failed.items()]


def _test(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    _require_macos()
    cfg = load_config()
    dir_ = _require_init(cfg)
    sim = _first_simulator()
    if sim is None:
        raise Refused("No iOS simulator is installed, so the app's tests cannot run.",
                      hint="Open Xcode, choose Xcode > Settings > Components, and get an iOS simulator.",
                      code="no_simulator")
    _write_atomic(_safe_target(dir_, PROJECTS_FILE), _projects_json(cfg.projects or []))
    log = _new_log(dir_, "test")
    argv = [XCODEBUILD, "test", "-project", str(dir_ / PROJECT_FILE), "-scheme", SCHEME,
            "-destination", f"platform=iOS Simulator,id={sim['udid']}", "-derivedDataPath", str(dir_ / "build"),
            "CODE_SIGNING_ALLOWED=NO"]
    res = _run(argv, timeout=BUILD_TIMEOUT, log=log)
    passed, failed = _parse_tests(res.output)
    if res.returncode != 0 and not failed:
        raise classify_build_failure(res.output, timed_out=res.timed_out, log_path=str(log))
    ok = res.returncode == 0 and not failed
    data = {"ok": ok, "passed": passed, "failed": failed, "simulator": sim, "log": str(log)}
    text = (f"All {passed} app tests passed on {sim['name']} (iOS {sim['runtime']})." if ok else
            f"{len(failed)} app test(s) failed, {passed} passed:\n"
            + "\n".join(f"  {f['test']}: {f['message']}" for f in failed))
    return Result(data, text, 0 if ok else 1)


# ---------------------------------------------------------------- the command


def _missing(args: argparse.Namespace) -> Any:
    raise UsageError("Say what to do: doctor, init, projects, build, install, status or test.",
                     hint="Start with: easy-ui ios doctor")


def register(subparsers: Any) -> None:
    p = subparsers.add_parser(
        "ios",
        help="Build the Dashboards iPhone app on this Mac and put it on your iPhone.",
        description="Build the Dashboards iPhone app (one app for every project you list) on this Mac with Xcode "
        "and a free Apple account, and install it on your iPhone. Runs only on the owner's Mac; steps only the owner "
        "can do exit 6 with the words to say.",
    )
    p.set_defaults(func=_missing)
    sub = p.add_subparsers(dest="ios_command", metavar="<doctor|init|projects|build|install|status|test>")

    q = sub.add_parser("doctor", help="Check everything the app needs on this Mac and the iPhone.")
    q.add_argument("--device", metavar="UDID", help="the iPhone to check (default: the paired one)")
    q.set_defaults(func=_doctor)

    q = sub.add_parser("init", help="Make or update the app's Xcode project on this Mac.")
    q.add_argument("--dir", metavar="DIR", help=f"where (default: {DEFAULT_DIR}); never inside a repo")
    q.add_argument("--bundle-id", metavar="ID", help="the app's bundle id, picked once (e.g. <your-word>.dashboards)")
    q.add_argument("--team", metavar="ID", help="the Apple team id (default: found on this Mac)")
    q.add_argument("--display-name", metavar="NAME",
                   help=f'the name under the icon (default: "{DEFAULT_DISPLAY_NAME}")')
    q.set_defaults(func=_init)

    q = sub.add_parser("projects", help="List, add or remove the projects the app shows.")
    q.set_defaults(func=_projects_list)
    qs = q.add_subparsers(dest="ios_projects_command", metavar="<list|add|remove>")
    r = qs.add_parser("list", help="List the projects the app shows.")
    r.set_defaults(func=_projects_list)
    r = qs.add_parser("add", help="Add a project by its dashboards' address.")
    r.add_argument("--origin", required=True, metavar="URL", help="https://<server>.<tailnet>.ts.net")
    r.add_argument("--title", metavar="T", help="the name shown in the app (default: the project's own title)")
    r.set_defaults(func=_projects_add)
    r = qs.add_parser("remove", help="Remove a project from the app.")
    r.add_argument("--origin", required=True, metavar="URL", help="the address it was added with")
    r.set_defaults(func=_projects_remove)

    q = sub.add_parser("build", help="Build the app (signed for the iPhone, or unsigned for the simulator).")
    q.add_argument("--device", metavar="UDID", help="the iPhone to build for (default: the paired one)")
    q.add_argument("--simulator", action="store_true", help="build for the simulator: no signing, no account")
    q.set_defaults(func=_build)

    q = sub.add_parser("install", help="Build the app and install it on the iPhone (also the weekly renewal).")
    q.add_argument("--device", metavar="UDID", help="the iPhone (default: the paired one)")
    q.add_argument("--no-build", action="store_true", help="install the last build as it is")
    q.add_argument("--launch", action="store_true", help="open the app on the iPhone afterwards")
    q.set_defaults(func=_install)

    q = sub.add_parser("status", help="What is installed, until when, and how many projects it shows.")
    q.set_defaults(func=_status)

    q = sub.add_parser("test", help="Run the app's own tests on a simulator (no signing, no phone).")
    q.set_defaults(func=_test)
