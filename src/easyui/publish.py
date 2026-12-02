"""Publishing dashboards: immutable numbered versions, rollback, and reading them back.

``easy-ui publish`` composes every dashboard of the project and its apps
(``easyui.compose``: the project's ``ui/dashboards/`` and ``ui/sections/``, each
app's dashboards and sections), validates it against the CURRENT data bundle (the structure, then each query is
actually prepared in the sandbox and every column a component names is
checked) and only when everything is valid stores the files as a new,
read-only, numbered version and atomically switches ``current`` to it::

    <state>/specs/
        current -> versions/7          (relative symlink, switched atomically)
        versions/7/                    (folders 0750 on a server, else 0700; files 0440, re-checked by hash on every read)
        versions/7/manifest.json       (number, time, note, data bundle, tables, file hashes; per dashboard
                                        where it came from, what it replaces, its sections and sources;
                                        "layer": {"kind": "repo" | "live", "revision", "release", "by",
                                        "published_at"})
        versions/7/dashboards/<slug>.yaml  (the composed file the server reads)
        versions/7/theme.yaml, styles/, assets/, apps/<app>/...   (the look, same modes)
        versions/7/project/ui/...      (the project's own dashboard and section files, for restore)
        history.jsonl                  (every switch of current: {"time", "version", "by", "why"})
        .publish.lock                  (one publish / rollback / live change at a time)
    <state>/live/                      (the live layer; only the project's account reads it)
        current -> revisions/8         (absent: no live layer, the project's own files are shown)
        revisions/8/revision.json      ({"spec": "easy-ui/live-revision-v1", "revision", "parent", "origin":
                                        "push" | "merge" | "rollback", "made_at", "by", "note", "base":
                                        {"release", "tree_sha256", "files": {path: sha256}}, "tree_sha256",
                                        "files": [{"path", "sha256", "size"}], "archive_sha256"})
        revisions/8/tree/...           (the layer's files, 0440: dashboards/, sections/, theme.yaml, styles/,
                                        assets/)
        state.json                     ({"state": "live" | "suspended", "because", "problems"})

If anything fails nothing is switched and the error names the file and the
problem. The newest ``KEEP_VERSIONS`` (10) versions are kept; the current one
always stays. ``easy-ui rollback [n]`` switches ``current`` back instantly.

Layers and the live layer
-------------------------
A version is composed from the apps' files and one *project layer*: the project's own ``ui/``
folder (the repo layer), or the live layer, a complete set of the same files that a dashboards
(``ui``) key pushed on the server (``easy-ui live``). The live layer replaces the repo layer as a
whole. ``publish`` (the deploy's publish step) honours ``live/current``:

1. No live layer: the repo layer is published. ``[ui] live`` is not ``"immediate"``, or
   ``--without-live``: the repo layer is published and the live layer is *suspended* (kept, not
   shown, said in ``state.json`` and in the answer).
2. Otherwise each file is merged three ways (``easyui.layer.merge``) from the live revision's
   ``base``: the same on both sides, or untouched by the live edits, or untouched by the project,
   it is clear; when both changed it, the live file is kept and the path is a *conflict*.
3. The result equals the project's files: the live layer is *absorbed* (pulled into the repo and
   deployed): ``live/current`` is removed and the repo layer is published.
4. The project's files are what the live layer started from: the revision is *kept*; else the
   result becomes a new revision (``origin: merge``, ``by: "deploy of release N"``) and is
   *merged*. It must keep the live rules (``easyui.layer.check_live_rules``: no new fonts, SVG
   pictures or link hosts) and pass every check against the current data; then it is published
   with ``layer.kind = "live"``. If not, the repo layer is published and the live layer is
   suspended with its problems: a live edit never makes a deploy fail.

The answer's ``live`` block says which: ``{"state": "kept" | "merged" | "absorbed" | "suspended" |
"none", "revision", "conflicts", "problems", "because"}``. A crash between switching
``specs/current`` and ``live/current`` is repaired by the next publish (``repair_live``). ``rollback``
keeps the live layer in step: a live version makes its revision ``live/current``; a repo version
leaves a live layer suspended, so the next publish shows it again. Pruning
never removes the newest version that shows the live layer's current revision.

The server reads dashboards ONLY from ``specs/current`` through
``list_published`` / ``load_published`` / ``load_published_dashboard``; every
file is re-checked against the hash in the manifest before it is used.

File handling is hardened: symlinks, non-regular files, files over
``spec.LIMITS["file_bytes"]``, more than ``MAX_DASHBOARDS`` dashboards and
file names that are not valid slugs are refused. ``publish_from_archive`` takes
a tar (optionally gzip) stream for the later remote path and never calls
``tarfile`` extraction: only regular files named like dashboards are read,
with size, count and decompression limits, and written by easy-ui itself into
a fresh folder that is validated before the switch.

Public API
----------
Constants: ``KEEP_VERSIONS`` (10), ``MAX_DASHBOARDS`` (100), ``MAX_FILE_BYTES``,
``MAX_NOTE_LENGTH`` (200), ``MAX_ARCHIVE_BYTES`` (8 MB compressed),
``MAX_ARCHIVE_UNPACKED_BYTES`` (32 MB), ``MAX_ARCHIVE_MEMBERS``.

``SourceFile`` (dataclass): ``slug``, ``name``, ``label``, ``data`` (bytes), ``sha256``.
``read_dashboard_dir(directory, *, label_prefix="") -> (files, problems, notes)``
    Hardened listing + reading of a dashboards folder (used by publish and preview).
``validate_sources(files, bundle_path) -> list[dict]``
    ``[{"slug", "file", "title", "description", "ok", "errors", "warnings", "dashboard"}]``.

``read_archive(tar_stream) -> list[SourceFile]``  the hardened archive reader alone (raises ``Refused``).

``publish(config, *, note=None, keep=None, now=None, without_live=False, layer_dir=None, layer_meta=None,
why=None) -> dict``
    With ``layer_dir`` (and ``layer_meta``), publishes exactly that project layer folder (``easy-ui live``).
``publish_from_archive(where, tar_stream, *, note=None, keep=KEEP_VERSIONS, now=None) -> dict``
    ``where`` is an ``AppConfig`` or ``paths.StatePaths``; ``tar_stream`` is a
    binary file object or bytes. Hostile archives raise ``Refused`` (exit 5).
    Both return ``{"published", "unchanged", "version", "previous", "app",
    "published_at", "note", "bundle", "dashboards": [{slug, title, file,
    sha256, size}], "warnings", "pruned", "source", "tables_added", "tables_removed", "layer"}`` (the tables
    dashboards can read now and no longer, compared with the previously published version; the version's layer
    record), ``publish`` also ``"order"`` and ``"live"``; they raise ``SpecError`` (with ``problems``),
    ``NoData``, ``NotFound`` or ``TemporaryFailure``.
``list_versions(where) -> dict``   ``{"current", "versions": [...]}`` newest first; each with ``layer`` and
    ``can_roll_back``.
``rollback(where, version=None, *, now=None, by=None, why="rollback") -> dict``
    ``None`` means the newest intact version older than the current one. Only the
    published version changes: the files in ui/dashboards/ stay as they are, so the
    command says when they differ (``files_match``) and how to copy the version back.
``restore_files(config, version=None, *, now=None) -> dict``
    Copies a version's files back into ui/dashboards/ (``rollback --restore-files``);
    files it would replace are moved to ``ui/dashboards/.before-restore-<time>/`` first.
``working_matches(config, version) -> bool``
``current_version(where) -> int | None``
``published_dir(where) -> Path | None``     the folder ``current`` points to.
``current_layer(where) -> dict | None``     the ``layer`` record of the version shown (for ``GET /api/rev``).
``locked(where)``   the publish lock as a context manager (the same thread may take it again).

Layers and the live layer (also used by ``easy-ui live``; all take an ``AppConfig`` or ``paths.StatePaths``):
``LAYER_KINDS``, ``LIVE_STATES``, ``REVISION_SPEC``, ``REVISION_ORIGINS``.
``release_number(config) -> int | None``   the release a server's project folder belongs to.
``make_layer_meta(kind, *, revision=None, release=None, by=None) -> dict``   a version's ``layer`` record.
``version_layer(manifest) -> dict``   the ``layer`` of a manifest (versions from before layers: the repo layer).
``read_history(where, *, limit) -> {"switches": [...], "skipped"}``   ``specs/history.jsonl``, oldest first.
``live_dir(where)``, ``revision_dir(where, r)``, ``revision_tree(where, r)``, ``live_current(where) -> int | None``,
    ``revision_numbers(where) -> list[int]``.
``read_revision(where, r) -> dict``, ``revision_files(where, r) -> {path: bytes}``   checked; raise
    ``PublishedDamaged`` (code ``live_revision_damaged``).
``write_revision(where, files, *, origin, by, parent, base, note=None, archive_sha256=None, now=None) -> int``
``make_base(repo_files, release) -> dict``   a revision's ``base``.
``set_live_current(where, r | None)``, ``read_live_state(where)``, ``write_live_state(where, state, because,
    problems)``, ``repair_live(where) -> bool``.
``release_known(config, repo_files=None) -> easyui.layer.Known``   the fonts, SVG pictures and link hosts the
    running release has (the live rules).
``live_lines(live) -> list[str]``   plain words for an answer's ``live`` block.

Reading for the server (all take an ``AppConfig`` or ``paths.StatePaths``):
``PublishedSource(where)``  the same reads as an object with ``list()``,
    ``compiled(slug, today=None)``, ``dashboard(slug)``, ``bundle_path()`` and
    ``rev()``; ``easyui.preview.WorkingSource`` has the same methods, so the
    server can serve either.
``list_published(where) -> list[{"slug", "title", "description", "menu"}]``  (``[]`` when nothing is published)
``load_published_dashboard(where, slug) -> spec.Dashboard``   for ``spec.run_queries``.
``load_published(where, slug, *, today=None) -> dict``        the compiled spec (no SQL).
    Both raise ``NotFound`` for an unknown slug or when nothing is published,
    and ``PublishedDamaged`` (an ``EasyUIError``, HTTP 500, code
    ``published_damaged``) when a file no longer matches its hash.

``register(subparsers)``  adds ``publish`` (with ``--without-live``), ``versions``, ``rollback`` and (from
``easyui.preview`` / ``easyui.units``) ``preview`` and ``units`` to the CLI.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import fcntl
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import stat
import tarfile
import threading
import time
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from easyui import bundle, layer, paths, spec, styles
from easyui.appconfig import AppConfig, write_snapshot
from easyui.errors import (
    EasyUIError,
    NoData,
    NotFound,
    Refused,
    SpecError,
    TemporaryFailure,
    UsageError,
)

KEEP_VERSIONS = 10
SERVER_KEEP_VERSIONS = 20  # a release on a server (live pushes add versions): more to roll back to
FILE_MODE = 0o440  # read by the owner and, on a server, by the web account's group; nobody else
MAX_DASHBOARDS = 100
MAX_FILE_BYTES = spec.LIMITS["file_bytes"]
MAX_NOTE_LENGTH = 200
MAX_MANIFEST_BYTES = 1_000_000
MAX_ARCHIVE_BYTES = 8_000_000
MAX_ARCHIVE_UNPACKED_BYTES = 32_000_000
MAX_APPS = 16
MAX_STYLE_FILES = 1 + (MAX_APPS + 1) * (styles.MAX_STYLESHEETS + styles.MAX_ASSETS)
MAX_ARCHIVE_MEMBERS = MAX_DASHBOARDS + 8 + MAX_STYLE_FILES + 12 + 4 * MAX_APPS
VERSION_RE = re.compile(r"^[1-9][0-9]{0,8}\Z")
_LINK_RE = re.compile(r"^versions/([1-9][0-9]{0,8})\Z")
_TMP_PREFIX = ".tmp-"
_ARCHIVE_DIRS = ("", "dashboards", "ui", "ui/dashboards")
_CACHE_MAX = 128
_HEX64_RE = re.compile(r"^[0-9a-f]{64}\Z")
LAYER_KINDS = ("repo", "live")
LIVE_STATES = ("kept", "merged", "absorbed", "suspended", "none")
REVISION_SPEC = "easy-ui/live-revision-v1"
REVISION_ORIGINS = ("push", "merge", "rollback")
MAX_BY_LENGTH = 100
MAX_REVISION_BYTES = 1_000_000
MAX_REVISION_FILES = 400
HISTORY_FILE = "history.jsonl"
MAX_HISTORY_BYTES = 1_000_000
MAX_HISTORY_LINES = 2000
_REVISION_LINK_RE = re.compile(r"^revisions/([1-9][0-9]{0,8})\Z")
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)


class PublishedDamaged(EasyUIError):
    """A published file no longer matches the hash recorded when it was published."""

    http_status = 500
    default_code = "published_damaged"


def _state(where: AppConfig | paths.StatePaths) -> paths.StatePaths:
    return where.state if isinstance(where, AppConfig) else where


def _app_name(where: AppConfig | paths.StatePaths) -> str:
    return where.name if isinstance(where, AppConfig) else where.root.name


def _now(now: _dt.datetime | None) -> _dt.datetime:
    return (now or _dt.datetime.now(_dt.UTC)).astimezone(_dt.UTC)


def _iso(t: _dt.datetime) -> str:
    return t.isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _problem(label: str, message: str, hint: str | None = None) -> dict[str, Any]:
    return spec.Problem(label, "", message, None, hint).to_dict()


def _fsync_dir(d: Path) -> None:
    with contextlib.suppress(OSError):
        fd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


# ---------------------------------------------------------------- reading a dashboards folder


@dataclass(frozen=True)
class SourceFile:
    slug: str
    name: str
    label: str
    data: bytes
    sha256: str


def _too_many(count: int) -> Refused:
    return Refused(
        f"There are {count} or more dashboard files, more than the {MAX_DASHBOARDS} easy-ui accepts, so nothing "
        "was published.",
        hint="Remove dashboards you no longer need (each file in ui/dashboards/ is one page), then try again.",
        code="too_many_dashboards",
    )


def _read_regular_at(dir_fd: int, name: str, label: str) -> bytes | dict[str, Any]:
    """Read one file below an open folder without following links; a problem dict when refused."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | _O_NOFOLLOW | _O_CLOEXEC, dir_fd=dir_fd)
    except OSError as e:
        try:
            is_link = stat.S_ISLNK(os.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_mode)
        except OSError:
            is_link = False
        if is_link:
            return _problem(label, f"{label} is a link to another file, which easy-ui does not follow.",
                            "Replace the link with the real file.")
        return _problem(label, f"{label} could not be opened ({e.strerror}).", "Check that the file is readable.")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return _problem(label, f"{label} is not a plain file, so easy-ui does not read it.",
                            "Dashboards must be ordinary text files.")
        if st.st_size > MAX_FILE_BYTES:
            return _problem(label, f"{label} is {st.st_size} bytes, more than the {MAX_FILE_BYTES} bytes a dashboard "
                            "file may have.", "Split it into smaller dashboards or shorten the text.")
        chunks, total = [], 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_FILE_BYTES:
                return _problem(label, f"{label} is larger than the {MAX_FILE_BYTES} bytes a dashboard file may have.",
                                "Split it into smaller dashboards.")
        return b"".join(chunks)
    finally:
        os.close(fd)


def read_dashboard_dir(directory: Path, *, label_prefix: str = "",
                       name_re: re.Pattern[str] = spec.SLUG_RE) -> tuple[list[SourceFile], list[dict[str, Any]], list[str]]:
    """Every ``<slug>.yaml`` in ``directory``: (files, problems, notes). Never follows links.

    ``name_re`` is what a file name without ``.yaml`` must match (``ui/sections/`` uses ``<app>.<dashboard>``).
    """
    files: list[SourceFile] = []
    problems: list[dict[str, Any]] = []
    notes: list[str] = []
    shown = label_prefix or (paths.display_path(directory) + "/")
    try:
        st = os.lstat(directory)
    except FileNotFoundError:
        return files, problems, notes
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        problems.append(_problem(shown.rstrip("/"), f"{shown.rstrip('/')} is a link or not a folder, so easy-ui does not "
                                 "read dashboards from it.", "Make it a real folder holding the .yaml files."))
        return files, problems, notes
    dir_fd = os.open(directory, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC)
    try:
        with os.scandir(dir_fd) as it:
            entries = sorted((e.name for e in it), key=str)
        ignored_yml, skipped_other = [], 0
        candidates = []
        for name in entries:
            if name.startswith("."):
                continue  # editor lock and swap files (".#x.yaml", ".x.yaml.swp")
            if name.endswith(".yml"):
                ignored_yml.append(name)
                continue
            if not name.endswith(".yaml"):
                skipped_other += 1
                continue
            candidates.append(name)
        if len(candidates) > MAX_DASHBOARDS:
            raise _too_many(len(candidates))
        for name in candidates:
            label = f"{shown}{name}"
            slug = name[: -len(".yaml")]
            if not name_re.match(slug):
                if name_re is spec.SLUG_RE:
                    problems.append(_problem(
                        label, f'The file name "{name}" cannot be used, because its name becomes the page address.',
                        "Name it <slug>.yaml with lowercase letters, digits and - (up to 41 characters, starting with "
                        "a letter or digit), for example training-overview.yaml."))
                else:
                    problems.append(_problem(
                        label, f'The file name "{name}" does not say which app and dashboard it is for.',
                        "Name it <app name>.<dashboard>.yaml, for example fitlab-walks.overview.yaml."))
                continue
            got = _read_regular_at(dir_fd, name, label)
            if isinstance(got, dict):
                problems.append(got)
                continue
            files.append(SourceFile(slug, name, label, got, _sha256(got)))
        if ignored_yml:
            notes.append(f"Files ending in .yml are ignored ({', '.join(ignored_yml)}); rename them to .yaml.")
        if skipped_other:
            notes.append(f"{skipped_other} other file(s) or folder(s) in the dashboards folder were ignored.")
    finally:
        os.close(dir_fd)
    return files, problems, notes


def validate_sources(files: list[SourceFile], bundle_path: Path | None) -> list[dict[str, Any]]:
    """Structure and (with a bundle) data checks for each file; keeps the parsed Dashboard."""
    out = []
    for f in files:
        entry: dict[str, Any] = {"slug": f.slug, "file": f.label, "title": None, "description": None, "ok": False,
                                 "errors": [], "warnings": [], "dashboard": None}
        try:
            text = f.data.decode("utf-8")
        except UnicodeDecodeError:
            entry["errors"] = [_problem(f.label, f"{f.label} is not UTF-8 text.", "Save it as UTF-8 text.")]
            out.append(entry)
            continue
        dash, errors, warnings = spec.check_partial(text, slug=f.slug, file=f.label)
        complete = not errors
        if dash is not None and bundle_path is not None:
            try:
                e2, w2 = spec.check_with_data(dash, bundle_path, vary=complete)
            except EasyUIError as e:
                e2, w2 = [spec.Problem(f.label, "", e.message, None, e.hint)], []
            errors, warnings = errors + e2, warnings + w2
        if dash is not None:
            entry["title"], entry["description"] = dash.title, dash.description
        entry["errors"] = [p.to_dict() for p in errors]
        entry["warnings"] = [p.to_dict() for p in warnings]
        entry["ok"] = dash is not None and complete and not errors
        entry["dashboard"] = dash if entry["ok"] else None
        out.append(entry)
    return out


# ---------------------------------------------------------------- versions on disk


def _versions_dir(st: paths.StatePaths) -> Path:
    return st.specs / "versions"


def _current_link(st: paths.StatePaths) -> Path:
    return st.specs / "current"


def current_version(where: AppConfig | paths.StatePaths) -> int | None:
    st = _state(where)
    try:  # specs/ and versions/ are reached without following links (another account writes them)
        target = paths.readlink_nofollow(_current_link(st), 2)
    except OSError:
        return None
    m = _LINK_RE.match(target)
    if not m:
        return None
    d = _versions_dir(st) / m.group(1)
    try:
        s = paths.lstat_nofollow(d, 3)
    except OSError:
        return None
    return int(m.group(1)) if stat.S_ISDIR(s.st_mode) else None


def published_dir(where: AppConfig | paths.StatePaths) -> Path | None:
    v = current_version(where)
    return None if v is None else _versions_dir(_state(where)) / str(v)


def _version_numbers(st: paths.StatePaths) -> list[int]:
    vd = _versions_dir(st)
    out = []
    try:
        with os.scandir(vd) as it:
            for e in it:
                if VERSION_RE.match(e.name) and e.is_dir(follow_symlinks=False):
                    out.append(int(e.name))
    except FileNotFoundError:
        pass
    return sorted(out)


def _read_manifest(vdir: Path) -> dict[str, Any]:
    """The manifest of a version folder, checked; raises PublishedDamaged."""
    label = f"version {vdir.name}"
    try:
        fd = paths.open_nofollow(vdir / "manifest.json", 4)  # <ui>/specs/versions/<n>/manifest.json
    except OSError:
        raise PublishedDamaged(
            f"The published {label} has no readable description (manifest.json), so easy-ui cannot trust it.",
            hint="Publish again with: easy-ui publish (or roll back to another version).",
        ) from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PublishedDamaged(f"The description of {label} is not a plain file.", hint="Publish again.")
        raw = os.read(fd, MAX_MANIFEST_BYTES + 1)
    finally:
        os.close(fd)
    try:
        m = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_MANIFEST_BYTES else None
    except (UnicodeDecodeError, ValueError):
        m = None
    ok = (
        isinstance(m, dict)
        and m.get("version") == int(vdir.name)
        and isinstance(m.get("dashboards"), list)
        and all(
            isinstance(d, dict)
            and isinstance(d.get("slug"), str)
            and spec.SLUG_RE.match(d["slug"])
            and isinstance(d.get("sha256"), str)
            and re.match(r"^[0-9a-f]{64}\Z", d["sha256"])
            for d in m["dashboards"]
        )
    )
    if ok and "styles" in m:
        st = m["styles"]
        ok = isinstance(st, list) and len(st) <= MAX_STYLE_FILES and all(
            isinstance(d, dict)
            and _style_path_ok(d.get("path"))
            and isinstance(d.get("sha256"), str)
            and re.match(r"^[0-9a-f]{64}\Z", d["sha256"])
            for d in st
        ) and len({d["path"] for d in st}) == len(st)
    if ok and "project_files" in m:
        pf = m["project_files"]
        ok = isinstance(pf, list) and len(pf) <= 2 * MAX_DASHBOARDS + 200 and all(
            isinstance(d, dict) and _project_file_ok(d.get("path")) and isinstance(d.get("sha256"), str)
            and re.match(r"^[0-9a-f]{64}\Z", d["sha256"]) for d in pf) and len({d["path"] for d in pf}) == len(pf)
    if ok and "layer" in m:
        ok = _layer_ok(m["layer"])
    if not ok:
        raise PublishedDamaged(
            f"The description of the published {label} is damaged, so easy-ui does not use it.",
            hint="Publish again with: easy-ui publish (or roll back to another version).",
        )
    return m  # type: ignore[return-value]


def _style_path_ok(p: Any) -> bool:
    """A path of a published style file: theme.yaml, styles/<name>.css or assets/<a>/<b>/<file>, also an app's
    styles and assets under apps/<app name>/ (no theme there)."""
    if not isinstance(p, str) or len(p) > 340:
        return False
    if p == "theme.yaml":
        return True
    m = styles.APP_PATH_RE.match(p)
    if m is not None:
        p = m.group("rest")
    elif p.startswith("apps/"):
        return False
    parts = p.split("/")
    if parts[0] == "styles":
        return len(parts) == 2 and bool(styles.STYLESHEET_RE.match(parts[1]))
    if parts[0] == "assets":
        return 2 <= len(parts) <= 1 + styles.MAX_ASSET_DEPTH and all(styles.ASSET_SEGMENT_RE.match(x) for x in parts[1:])
    return False


def _style_limit(path: str) -> int:
    from easyui import css, theme  # noqa: PLC0415

    if path == "theme.yaml":
        return theme.MAX_THEME_BYTES
    m = styles.APP_PATH_RE.match(path)
    rest = m.group("rest") if m else path
    return css.MAX_STYLESHEET_BYTES if rest.startswith("styles/") else styles.MAX_ASSET_BYTES


def _read_version_style(vdir: Path, entry: dict[str, Any]) -> bytes:
    """One published style file, read without following links and checked against its hash."""
    rel = entry["path"]
    parts = rel.split("/")
    folder = vdir.joinpath(*parts[:-1])
    try:
        dfd = paths.open_nofollow(folder, 3 + len(parts) - 1, directory=True)
    except OSError:
        dfd = -1
    got: bytes | dict[str, Any] = {}
    if dfd >= 0:
        try:
            got = styles.read_at(dfd, parts[-1], rel, _style_limit(rel), "a published style file")
        finally:
            os.close(dfd)
    if isinstance(got, dict) or _sha256(got) != entry["sha256"]:
        raise PublishedDamaged(
            f"The published file {rel} (version {vdir.name}) was changed or damaged after it was published, so "
            "easy-ui does not use it.",
            hint="Publish again with: easy-ui publish, or roll back with: easy-ui rollback",
        )
    return got


def _version_style_files(vdir: Path, manifest: dict[str, Any]) -> styles.StyleFiles:
    files = styles.StyleFiles()
    for entry in manifest.get("styles") or []:
        data = _read_version_style(vdir, entry)
        files.add(styles.Blob(entry["path"], f"version {vdir.name}: {entry['path']}", data, entry["sha256"]))
    files.sort()
    return files


def _read_version_file(vdir: Path, entry: dict[str, Any]) -> bytes:
    slug = entry["slug"]
    try:
        dfd = paths.open_nofollow(vdir / "dashboards", 4, directory=True)
    except OSError:
        raise PublishedDamaged(
            f"The published version {vdir.name} has no readable dashboards folder, so easy-ui does not use it.",
            hint="Publish again with: easy-ui publish, or roll back with: easy-ui rollback",
        ) from None
    try:
        got = _read_regular_at(dfd, f"{slug}.yaml", f"{slug}.yaml")
    finally:
        os.close(dfd)
    if isinstance(got, dict) or _sha256(got) != entry["sha256"]:
        raise PublishedDamaged(
            f'The published dashboard "{slug}" (version {vdir.name}) was changed or damaged after it was published, '
            "so easy-ui does not show it.",
            hint="Publish again with: easy-ui publish, or roll back with: easy-ui rollback",
        )
    return got


def _verify_version(vdir: Path) -> dict[str, Any]:
    """Manifest + every file hash + structure; returns the manifest. Raises PublishedDamaged / SpecError."""
    m = _read_manifest(vdir)
    for entry in m["dashboards"]:
        data = _read_version_file(vdir, entry)
        spec.loads(data.decode("utf-8"), slug=entry["slug"], file=f"version {vdir.name}: {entry['slug']}.yaml")
    for entry in m.get("project_files") or []:
        _read_project_file(vdir, entry)
    checked = styles.check(_version_style_files(vdir, m))
    if not checked.ok:
        first = checked.errors[0]
        raise PublishedDamaged(f"The look of version {vdir.name} does not pass easy-ui's checks: {first['problem']}",
                               hint="Publish again with: easy-ui publish, or pick another version.")
    return m


_held = threading.local()


@contextlib.contextmanager
def _locked(st: paths.StatePaths) -> Iterator[None]:
    """``specs/.publish.lock``: one publish, rollback or live change at a time. Taken again by the same thread
    while it holds it (a publish that merges a live layer publishes inside its own lock), it just goes on."""
    key = str(st.specs)
    held: dict[str, int] = getattr(_held, "keys", None) or {}
    _held.keys = held
    if held.get(key):
        held[key] += 1
        try:
            yield
        finally:
            held[key] -= 1
        return
    st.ensure()
    fh = open(st.specs / ".publish.lock", "a")  # noqa: SIM115 - held for the whole operation
    try:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise TemporaryFailure(
                "Another publish or rollback for this project is running right now, so this one did not start.",
                hint="Wait a moment and try again.",
            ) from None
        held[key] = 1
        try:
            yield
        finally:
            held.pop(key, None)
    finally:
        fh.close()


def locked(where: AppConfig | paths.StatePaths) -> contextlib.AbstractContextManager[None]:
    """The publish lock (``specs/.publish.lock``) of a project, for ``easy-ui live``: one lock for every change."""
    return _locked(_state(where))


def _switch(st: paths.StatePaths, version: int, *, by: str | None = None, why: str = "publish",
            now: _dt.datetime | None = None) -> None:
    tmp = st.specs / f"{_TMP_PREFIX}{secrets.token_hex(6)}.link"
    os.symlink(f"versions/{version}", tmp)
    os.replace(tmp, _current_link(st))
    _fsync_dir(st.specs)
    _record_switch(st, version, by=by, why=why, now=now)


def _remove_tree(p: Path) -> None:
    """Remove a read-only version folder (never follows links)."""
    for root, dirs, _files in os.walk(p, followlinks=False):
        for d in dirs:
            dp = Path(root) / d
            if not dp.is_symlink():
                with contextlib.suppress(OSError):
                    os.chmod(dp, 0o700)
    with contextlib.suppress(OSError):
        os.chmod(p, 0o700)
    shutil.rmtree(p, ignore_errors=True)


def _prune(st: paths.StatePaths, keep: int) -> list[int]:
    keep = max(1, int(keep))
    cur = current_version(st)
    nums = _version_numbers(st)
    removed = []
    needed = _live_needed_version(st, nums)
    for n in nums[:-keep] if len(nums) > keep else []:
        if n == cur or n == needed:
            continue
        _remove_tree(_versions_dir(st) / str(n))
        removed.append(n)
    cutoff = time.time() - 3600
    with contextlib.suppress(OSError):
        for e in os.scandir(st.specs):
            if e.name.startswith(_TMP_PREFIX):
                with contextlib.suppress(OSError):
                    if e.stat(follow_symlinks=False).st_mtime < cutoff:
                        if e.is_dir(follow_symlinks=False):
                            _remove_tree(Path(e.path))
                        else:
                            os.unlink(e.path)
    return removed


def _check_note(note: Any) -> str | None:
    if note is None:
        return None
    if not isinstance(note, str) or len(note) > MAX_NOTE_LENGTH or any(ord(c) < 32 or ord(c) == 127 for c in note):
        raise UsageError(
            f"The note must be one line of text of at most {MAX_NOTE_LENGTH} characters.",
            hint='For example: --note "Added the sleep chart"',
        )
    return note.strip() or None


def _check_keep(keep: Any) -> int:
    if isinstance(keep, bool) or not isinstance(keep, int) or not 1 <= keep <= 1000:
        raise UsageError("--keep must be a number from 1 to 1000.", hint="For example: --keep 10")
    return keep


# ---------------------------------------------------------------- publishing


def _spec_error(results: list[dict[str, Any]], file_problems: list[dict[str, Any]]) -> SpecError:
    problems = list(file_problems)
    for r in results:
        problems.extend(r["errors"])
    first = problems[0]
    bad_files = list(dict.fromkeys(p["file"] for p in problems))
    more = f" (and {len(problems) - 1} more problem{'s' if len(problems) > 2 else ''})" if len(problems) > 1 else ""
    p = spec.Problem(first["file"], first.get("where", ""), first["problem"], first.get("line"), first.get("hint"),
                     first.get("allowed"), first.get("did_you_mean"), place=first.get("place"))
    return SpecError(
        f"Nothing was published, because {first['file']} has a mistake{more}: {p.text()}",
        hint=f"Fix {', '.join(bad_files[:5])}{' and others' if len(bad_files) > 5 else ''}, check with: easy-ui validate, "
        "then publish again. The dashboards people see now stay as they are.",
        problems=problems,
    )


def _publish_files(
    st: paths.StatePaths,
    app: str,
    files: list[SourceFile],
    file_problems: list[dict[str, Any]],
    *,
    note: str | None,
    keep: int,
    now: _dt.datetime | None,
    source: str,
    notes: list[str],
    style_files: styles.StyleFiles | None = None,
    results: list[dict[str, Any]] | None = None,
    meta: dict[str, dict[str, Any]] | None = None,
    project_files: list[Any] | None = None,
    layer_meta: dict[str, Any] | None = None,
    why: str = "publish",
    before_switch: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Check (unless ``results`` already holds the checks) and store ``files`` as a new version.

    ``before_switch`` is called once every check has passed and before anything is written: what it raises stops
    the publish with nothing changed (``easy-ui live`` refuses there a layer that took too long to check).

    ``meta`` (slug -> {"from", "replaces", "sections", "sources"}) records where each composed dashboard came
    from; ``project_files`` (``compose.Part``) are the project's own dashboard and sections files, kept in the
    version so ``rollback --restore-files`` can put them back. ``layer_meta`` (``make_layer_meta``) says which
    layer the version shows (default: the repo layer); ``why`` goes into ``specs/history.jsonl`` with the switch.
    """
    layer_info = _layer_record(layer_meta)
    if len(files) > MAX_DASHBOARDS:
        raise _too_many(len(files))
    if not files and not file_problems:
        raise NotFound(
            "There are no dashboards to publish, so nothing was changed.",
            hint="Create one, e.g. ui/dashboards/overview.yaml (see: easy-ui components), check it with easy-ui "
            "validate, then publish.",
            code="no_dashboards",
        )
    current_bundle = bundle.require_current(st)
    if results is None:
        results = validate_sources(files, current_bundle)
    style_files = style_files or styles.StyleFiles()
    style_check = styles.check(style_files)
    notes = [*notes, *style_check.notes]
    if file_problems or style_check.errors or not all(r["ok"] for r in results):
        raise _spec_error(results, [*file_problems, *style_check.errors])
    t = _now(now)
    warnings = [w for r in results for w in r["warnings"]] + style_check.warnings
    style_entries = [{"path": b.path, "sha256": b.sha256, "size": len(b.data)} for b in style_files.blobs()]
    style_key = sorted((d["path"], d["sha256"]) for d in style_entries)
    meta = meta or {}
    dashboards = [
        {"slug": f.slug, "title": r["title"], "description": r["description"], "file": f"dashboards/{f.slug}.yaml",
         "sha256": f.sha256, "size": len(f.data), **meta.get(f.slug, {})}
        for f, r in zip(files, results, strict=True)
    ]
    kept = [{"path": p.rel, "sha256": p.sha256, "size": len(p.data)} for p in project_files or []]
    tables_now = sorted(bundle.bundle_info(current_bundle).get("tables") or {})
    with _locked(st):
        cur = current_version(st)
        change: dict[str, list[str]] = {"added": [], "removed": []}
        if cur is not None:
            with contextlib.suppress(EasyUIError):
                old = _read_manifest(_versions_dir(st) / str(cur))
                before = old.get("tables")
                if not isinstance(before, list) and isinstance(old.get("bundle"), str) and bundle.BUNDLE_RE.match(
                        old["bundle"] + ".sqlite"):
                    before = list(bundle.bundle_info(st.data / (old["bundle"] + ".sqlite")).get("tables") or {}) or None
                if isinstance(before, list):
                    change = bundle.table_change(before, tables_now)
                if sorted((d["slug"], d["sha256"]) for d in old["dashboards"]) == sorted(
                    (d["slug"], d["sha256"]) for d in dashboards
                ) and sorted((d["path"], d["sha256"]) for d in old.get("styles") or []) == style_key \
                        and _same_layer(version_layer(old), layer_info):
                    return {
                        "published": False, "unchanged": True, "version": cur, "previous": cur, "app": app,
                        "published_at": old.get("published_at"), "note": old.get("note"), "bundle": current_bundle.stem,
                        "dashboards": old["dashboards"], "styles": old.get("styles") or [], "warnings": warnings,
                        "pruned": _prune(st, keep), "source": source, "notes": notes,
                        "tables_added": change["added"], "tables_removed": change["removed"],
                        "layer": version_layer(old),
                    }
        nums = _version_numbers(st)
        version = (nums[-1] if nums else 0) + 1
        wanted = sorted((d["slug"], d["sha256"]) for d in dashboards)
        for n in reversed(nums):
            if cur is None or n <= cur:
                continue
            with contextlib.suppress(EasyUIError, OSError):
                other = _read_manifest(_versions_dir(st) / str(n))
                if sorted((d["slug"], d["sha256"]) for d in other["dashboards"]) == wanted and sorted(
                        (d["path"], d["sha256"]) for d in other.get("styles") or []) == style_key and \
                        _same_layer(version_layer(other), layer_info):
                    notes = [*notes, f"Note: these dashboards are the same as version {n}, which you rolled back "
                             f"from. If that was not meant, go back with: easy-ui rollback {cur}"]
                    break
        manifest = {
            "version": version,
            "app": app,
            "spec": spec.SPEC_VERSION,
            "published_at": _iso(t),
            "note": note,
            "source": source,
            "bundle": current_bundle.stem,
            "tables": tables_now,
            "dashboards": dashboards,
            "styles": style_entries,
            "project_files": kept,
            "layer": {**layer_info, "published_at": _iso(t)},
        }
        if before_switch is not None:
            before_switch()
        vd = _versions_dir(st)
        # 0750 on a server, where the web account reads the published versions through its group.
        st.specs.mkdir(mode=0o700, parents=True, exist_ok=True)
        paths.make_dir(vd, paths.dir_mode(st.root))
        staging = st.specs / f"{_TMP_PREFIX}{secrets.token_hex(6)}"
        try:
            staging.mkdir(mode=0o700)
            ddir = staging / "dashboards"
            ddir.mkdir(mode=0o700)
            for f in files:
                fd = os.open(ddir / f"{f.slug}.yaml", os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC, FILE_MODE)
                try:
                    os.fchmod(fd, FILE_MODE)  # not left to the umask: the web account (group) reads it on a server
                    os.write(fd, f.data)
                    os.fsync(fd)
                finally:
                    os.close(fd)
            folder_mode = paths.dir_mode(st.root)  # 0750 on a server (the web account's group), else 0700
            _write_styles(staging, style_files, folder_mode)
            _write_project_files(staging, project_files or [], folder_mode)
            mfd = os.open(staging / "manifest.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC, FILE_MODE)
            try:
                os.fchmod(mfd, FILE_MODE)
                os.write(mfd, (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
                os.fsync(mfd)
            finally:
                os.close(mfd)
            # Files are read-only and checked against their hashes on every read. The folders stay writable
            # by their owner, so deleting the state folder to start over just works (rm -rf).
            os.chmod(ddir, folder_mode)
            _verify_version_staged(staging, manifest)
            final = vd / str(version)
            os.rename(staging, final)
            os.chmod(final, folder_mode)
        except OSError as e:
            _remove_tree(staging)
            raise TemporaryFailure(
                "The new version could not be saved, so nothing was published (the dashboards people see stay as "
                "they are).",
                hint="Check that there is free disk space and that the easy-ui state folder is writable, then try again.",
                detail=f"{type(e).__name__}: {e}",
            ) from None
        except BaseException:
            _remove_tree(staging)
            raise
        _fsync_dir(vd)
        _switch(st, version, by=layer_info["by"], why=why, now=t)
        pruned = _prune(st, keep)
    return {
        "published": True, "unchanged": False, "version": version, "previous": cur, "app": app,
        "published_at": manifest["published_at"], "note": note, "bundle": current_bundle.stem,
        "dashboards": dashboards, "styles": style_entries, "warnings": warnings, "pruned": pruned, "source": source,
        "notes": notes, "tables_added": change["added"], "tables_removed": change["removed"],
        "layer": manifest["layer"],
    }


def _write_styles(staging: Path, files: styles.StyleFiles, folder_mode: int) -> None:
    """The theme, stylesheets and assets of a new version: files 0440, folders ``folder_mode`` (0750 on a server,
    else 0700), like the dashboards."""
    made: list[Path] = []
    for b in files.blobs():
        target = staging.joinpath(*b.path.split("/"))
        for parent in reversed(target.relative_to(staging).parents[:-1]):
            d = staging / parent
            if not d.exists():
                d.mkdir(mode=0o700)
                made.append(d)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC, FILE_MODE)
        try:
            os.fchmod(fd, FILE_MODE)
            os.write(fd, b.data)
            os.fsync(fd)
        finally:
            os.close(fd)
    for d in made:
        os.chmod(d, folder_mode)


def _write_project_files(staging: Path, parts: list[Any], folder_mode: int) -> None:
    """The project's own dashboard and sections files, under project/ (0440 files and ``folder_mode`` folders,
    like everything published)."""
    made: list[Path] = []
    for part in parts:
        rel = _project_file_ok(part.rel)
        if rel is None:
            continue
        target = staging.joinpath("project", *rel.split("/"))
        for parent in reversed(target.relative_to(staging).parents[:-1]):
            d = staging / parent
            if not d.exists():
                d.mkdir(mode=0o700)
                made.append(d)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC, FILE_MODE)
        try:
            os.fchmod(fd, FILE_MODE)
            os.write(fd, part.data)
            os.fsync(fd)
        finally:
            os.close(fd)
    for d in made:
        os.chmod(d, folder_mode)


_PROJECT_FILE_RE = re.compile(r"^ui/(?:dashboards/[a-z0-9][a-z0-9-]{0,40}|sections/[a-z][a-z0-9-]{1,30}\.[a-z0-9][a-z0-9-]{0,40})\.yaml\Z")


def _project_file_ok(rel: Any) -> str | None:
    return rel if isinstance(rel, str) and _PROJECT_FILE_RE.match(rel) else None


def _read_project_file(vdir: Path, entry: dict[str, Any]) -> bytes:
    rel = entry["path"]
    parts = ["project", *rel.split("/")]
    try:
        dfd = paths.open_nofollow(vdir.joinpath(*parts[:-1]), 3 + len(parts) - 1, directory=True)
    except OSError:
        dfd = -1
    got: bytes | dict[str, Any] = {}
    if dfd >= 0:
        try:
            got = _read_regular_at(dfd, parts[-1], rel)
        finally:
            os.close(dfd)
    if isinstance(got, dict) or _sha256(got) != entry["sha256"]:
        raise PublishedDamaged(
            f"The kept copy of {rel} in version {vdir.name} was changed or damaged after it was published, so "
            "easy-ui does not use it.",
            hint="Pick another version (see: easy-ui versions), or publish again.",
        )
    return got


def _verify_version_staged(staging: Path, manifest: dict[str, Any]) -> None:
    """Read back what was written before switching (the folder is not named like a version yet)."""
    for entry in manifest["dashboards"]:
        dfd = os.open(staging / "dashboards", os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC)
        try:
            got = _read_regular_at(dfd, f"{entry['slug']}.yaml", entry["slug"])
        finally:
            os.close(dfd)
        if isinstance(got, dict) or _sha256(got) != entry["sha256"]:
            raise TemporaryFailure(
                "The new version could not be written correctly, so nothing was published.",
                hint="Check there is free disk space, then publish again.",
            )
    for entry in manifest.get("project_files") or []:
        parts = ["project", *entry["path"].split("/")]
        dfd = os.open(staging.joinpath(*parts[:-1]), os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC)
        try:
            got = _read_regular_at(dfd, parts[-1], entry["path"])
        finally:
            os.close(dfd)
        if isinstance(got, dict) or _sha256(got) != entry["sha256"]:
            raise TemporaryFailure(
                "The new version could not be written correctly, so nothing was published.",
                hint="Check there is free disk space, then publish again.",
            )
    for entry in manifest.get("styles") or []:
        parts = entry["path"].split("/")
        dfd = os.open(staging.joinpath(*parts[:-1]), os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC)
        try:
            got = styles.read_at(dfd, parts[-1], entry["path"], _style_limit(entry["path"]), "a style file")
        finally:
            os.close(dfd)
        if isinstance(got, dict) or _sha256(got) != entry["sha256"]:
            raise TemporaryFailure(
                "The new version could not be written correctly, so nothing was published.",
                hint="Check there is free disk space, then publish again.",
            )


def _composed(config: AppConfig, bundle_path: Path | None, *, vary: bool = True, layer_dir: Path | None = None,
              label: str = "ui") -> Any:
    """The dashboards of the project and its apps; the project layer is ``ui/``, or ``layer_dir`` (a live layer)."""
    from easyui import compose  # noqa: PLC0415 - compose uses this module's folder reader

    return compose.compose(config, bundle_path=bundle_path, vary=vary, project_dir=layer_dir, project_label=label)


def _sources_meta(d: Any) -> dict[str, Any]:
    return {"from": d.origin, "replaces": d.replaces,
            "sections": [{k: x[k] for k in ("app", "id", "file", "placed")} for x in d.sections],
            "sources": list(d.sources)}


def publish(config: AppConfig, *, note: str | None = None, keep: int | None = None, now: _dt.datetime | None = None,
            without_live: bool = False, layer_dir: str | Path | None = None,
            layer_meta: dict[str, Any] | None = None, why: str | None = None,
            before_switch: Callable[[], None] | None = None) -> dict[str, Any]:
    """Compose the dashboards from the project and its apps, check them against the current data and publish.

    The project layer is the project's ``ui/`` folder, or the live layer when the server holds one
    (``ui/live/current``) and ``[ui] live`` is ``"immediate"``: the live layer is merged with the project's files
    first (the module's "Live layer" section). ``without_live`` publishes the project's files and leaves a live layer
    suspended. ``layer_dir`` (with ``layer_meta`` from ``make_layer_meta`` and ``why``) publishes exactly that layer
    folder, as ``easy-ui live`` does; the live layer's state is then the caller's.

    The answer gains ``layer`` (the version's ``layer`` record) and ``live``:
    ``{"state": "kept|merged|absorbed|suspended|none", "revision", "conflicts", "problems", "because"}``.
    """
    note = _check_note(note)
    keep = _check_keep(default_keep(config) if keep is None else keep)
    if layer_dir is not None:
        if layer_meta is None:
            raise UsageError("Publishing a layer folder needs its layer record.",
                             hint='Pass layer_meta=make_layer_meta("live", revision=..., release=..., by=...).')
        # No project.json here: a layer changes dashboards, never the project's description, and the sandbox of
        # a dashboards key sees only data/ (read-only), specs/ and live/ of the ui folder.
        return _publish_layer(config, note=note, keep=keep, now=now, layer_dir=Path(layer_dir),
                              label=_layer_label(layer_meta), meta=layer_meta, why=why or "live",
                              before_switch=before_switch)
    st = config.state
    with _locked(st):
        repair_live(st)
        result = _publish_with_live(config, note=note, keep=keep, now=now, without_live=without_live)
    write_snapshot(config)
    return result


def _layer_label(meta: dict[str, Any]) -> str:
    r = meta.get("revision")
    return f"live revision {r}" if meta.get("kind") == "live" and isinstance(r, int) else "live layer"


def _publish_layer(config: AppConfig, *, note: str | None, keep: int, now: _dt.datetime | None,
                   layer_dir: Path | None = None, label: str = "ui", meta: dict[str, Any] | None = None,
                   why: str = "publish", before_switch: Callable[[], None] | None = None) -> dict[str, Any]:
    """Compose with one project layer (``ui/`` or ``layer_dir``), check everything and publish it."""
    apps = config.apps
    comp = _composed(config, bundle.current_bundle(config.state), layer_dir=layer_dir, label=label)
    files: list[SourceFile] = []
    results: list[dict[str, Any]] = []
    for d in comp.dashboards:
        if d.data is not None:
            files.append(SourceFile(d.slug, f"{d.slug}.yaml", d.file, d.data, _sha256(d.data)))
        results.append({"slug": d.slug, "file": d.file, "title": d.title, "description": d.description, "ok": d.ok,
                        "errors": d.errors, "warnings": d.warnings, "dashboard": d.dashboard})
    if not comp.ok:
        raise _spec_error(results, comp.problems)
    warnings = list(comp.warnings)
    if layer_dir is None:
        style_files = styles.read_project_look(config, apps)
    else:
        style_files = styles.read_project_look(config, apps, layer_dir=layer_dir, label_prefix=f"{label}/")
    result = _publish_files(config.state, config.name, files, [], note=note, keep=keep, now=now,
                            source="working folder" if layer_dir is None else "live layer", notes=comp.notes,
                            style_files=style_files, results=results,
                            meta={d.slug: _sources_meta(d) for d in comp.dashboards},
                            project_files=comp.project_files, layer_meta=meta, why=why,
                            before_switch=before_switch)
    result["warnings"] = warnings + result["warnings"]
    result["order"] = comp.order
    return result


def _live_answer(state: str, revision: int | None = None, *, conflicts: list[str] | None = None,
                 problems: list[dict[str, Any]] | None = None, because: str | None = None) -> dict[str, Any]:
    return {"state": state, "revision": revision, "conflicts": list(conflicts or []), "problems": list(problems or []),
            "because": because}


def _repo_by(release: int | None) -> str:
    # The fixed deploy text, as for a merge: my-easy-software passes on only a key name or this text.
    return _merge_by(release)


def _merge_by(release: int | None) -> str:
    return f"deploy of release {release}" if release is not None else "easy-ui publish"


def _publish_with_live(config: AppConfig, *, note: str | None, keep: int, now: _dt.datetime | None,
                       without_live: bool) -> dict[str, Any]:
    """Section 7 of the live dashboards design: keep, merge, absorb or suspend the live layer, then publish."""
    st = config.state
    release = release_number(config)
    repo_meta = make_layer_meta("repo", release=release, by=_repo_by(release))

    def repo(why: str) -> dict[str, Any]:
        return _publish_layer(config, note=note, keep=keep, now=now, meta=repo_meta, why=why)

    def suspend(revision: int | None, because: str, problems: list[dict[str, Any]] | None = None,
                conflicts: list[str] | None = None) -> dict[str, Any]:
        res = repo("suspended")
        _write_state_quietly(st, "suspended", because, problems or [])
        res["live"] = _live_answer("suspended", revision, conflicts=conflicts, problems=problems, because=because)
        return res

    current = live_current(st)
    if current is None:
        res = repo("publish")
        res["live"] = _live_answer("none")
        return res
    if without_live:
        return suspend(current, "the dashboards were published without the live edits (--without-live)")
    if config.live != "immediate":
        return suspend(current, 'live edits are switched off ([ui] live is not "immediate" in project.toml)')
    bundle.require_current(st)  # no data yet: nothing is written (NoData, as for any publish)
    try:
        rev = read_revision(st, current)
        live_files = revision_files(st, current)
    except EasyUIError as e:
        return suspend(current, "the live layer could not be read", [_problem(f"live revision {current}", e.message,
                                                                                  e.hint)])
    try:
        repo_files = layer.read_folder(Path(config.app_dir) / "ui").files
    except EasyUIError as e:
        return suspend(current, "the project's dashboard files could not be read as a layer",
                       [_problem("ui", e.message, e.hint)])
    base = rev["base"]
    merged = layer.merge(base["files"], live_files, repo_files)
    files: dict[str, bytes] = merged["files"]
    conflicts: list[str] = merged["conflicts"]
    repo_tree = layer.tree_sha256(repo_files)
    if layer.tree_sha256(files) == repo_tree:
        # The project's files hold the live edits (pulled into the repo and deployed): the live layer ends here.
        set_live_current(st, None)
        _remove_state_quietly(st)
        res = repo("absorbed")
        res["live"] = _live_answer("absorbed", current)
        return res
    if base.get("tree_sha256") == repo_tree:
        target, state, by = current, "kept", rev["by"]
    else:
        try:
            target = write_revision(st, files, origin="merge", by=_merge_by(release), parent=current,
                                    base=make_base(repo_files, release), now=now)
        except (OSError, EasyUIError) as e:
            detail = e.message if isinstance(e, EasyUIError) else f"{type(e).__name__}: {e}"
            saved = _problem(f"live revision {current}", f"The merged live layer could not be saved ({detail}).",
                             "Check the free disk space of the server.")
            return suspend(current, "the merged live layer could not be saved", [saved], conflicts)
        state, by = "merged", _merge_by(release)
    problems = layer.check_live_rules(files, known=release_known(config, repo_files))
    if not problems:
        meta = make_layer_meta("live", revision=target, release=release, by=by)
        try:
            res = _publish_layer(config, note=note, keep=keep, now=now, layer_dir=revision_tree(st, target),
                                 label=f"live revision {target}", meta=meta, why=state)
        except NoData:
            raise
        except EasyUIError as e:
            # Whatever the live edits run into under this release (a mistake, too many dashboards, a file easy-ui
            # refuses): the project's own dashboards are published instead; a deploy never fails over a live edit.
            problems = list(getattr(e, "problems", None) or []) or [_problem(f"live revision {target}", e.message,
                                                                             e.hint)]
        else:
            set_live_current(st, target)
            _write_state_quietly(st, "live", None, [])
            res["live"] = _live_answer(state, target, conflicts=conflicts)
            return res
    set_live_current(st, target)  # kept on disk, not shown: a later publish tries it again
    rel = f"release {release}" if release is not None else "these apps"
    return suspend(target, f"the live edits do not pass the checks against {rel}", problems, conflicts)


# ---------------------------------------------------------------- layers, history and the live layer


def default_keep(config: Any) -> int:
    """How many versions a publish keeps when not told: ``SERVER_KEEP_VERSIONS`` in a release on a server."""
    return SERVER_KEEP_VERSIONS if release_number(config) is not None else KEEP_VERSIONS


def release_number(config: Any) -> int | None:
    """The release the project folder belongs to on a server (``.../code/releases/<n>/project``); else None."""
    if not isinstance(config, AppConfig) or config.from_ui_dir:
        return None
    d = Path(config.app_dir)
    rel = d.parent
    if rel.parent.name == "releases" and VERSION_RE.match(rel.name):
        return int(rel.name)
    return None


def make_layer_meta(kind: str, *, revision: int | None = None, release: int | None = None,
                    by: str | None = None) -> dict[str, Any]:
    """The ``layer`` record of a version: ``{"kind": "repo" | "live", "revision", "release", "by"}``."""
    meta = {"kind": kind, "revision": revision, "release": release, "by": by}
    if not _layer_ok(meta):
        raise UsageError("The layer of a version must be repo or live, with whole numbers and a short name.",
                         hint="For example: make_layer_meta(\"live\", revision=7, release=12, by=\"coach-laptop\")")
    return meta


def _number_ok(v: Any) -> bool:
    return v is None or (isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 999_999_999)


def _text_ok(v: Any, n: int) -> bool:
    return v is None or (isinstance(v, str) and 0 < len(v) <= n and all(" " <= c and c != "\x7f" for c in v))


def _layer_ok(x: Any) -> bool:
    return (isinstance(x, dict) and set(x) <= {"kind", "revision", "release", "by", "published_at"}
            and x.get("kind") in LAYER_KINDS and _number_ok(x.get("revision")) and _number_ok(x.get("release"))
            and _text_ok(x.get("by"), MAX_BY_LENGTH) and _text_ok(x.get("published_at"), 40)
            and (x.get("kind") == "live") == (x.get("revision") is not None))


def _layer_record(meta: dict[str, Any] | None) -> dict[str, Any]:
    if meta is None:
        return {"kind": "repo", "revision": None, "release": None, "by": None}
    if not _layer_ok(meta):
        raise UsageError("The layer of a version is not valid.", hint="Make it with make_layer_meta().")
    return {k: meta.get(k) for k in ("kind", "revision", "release", "by")}


def version_layer(manifest: dict[str, Any]) -> dict[str, Any]:
    """The ``layer`` record of a version's manifest (a version from before layers shows the repo layer)."""
    got = manifest.get("layer")
    if isinstance(got, dict) and _layer_ok(got):
        return {"kind": got["kind"], "revision": got.get("revision"), "release": got.get("release"),
                "by": got.get("by"), "published_at": got.get("published_at", manifest.get("published_at"))}
    return {"kind": "repo", "revision": None, "release": None, "by": None,
            "published_at": manifest.get("published_at")}


def _same_layer(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return a.get("kind") == b.get("kind") and a.get("revision") == b.get("revision")


def current_layer(where: AppConfig | paths.StatePaths) -> dict[str, Any] | None:
    """The ``layer`` record of the version shown now (None when nothing is published); for ``GET /api/rev``."""
    got = _published_manifest(_state(where))
    return None if got is None else version_layer(got[1])


def _history_path(st: paths.StatePaths) -> Path:
    return st.specs / HISTORY_FILE


def _record_switch(st: paths.StatePaths, version: int, *, by: str | None, why: str,
                   now: _dt.datetime | None) -> None:
    """One line in ``specs/history.jsonl`` for every switch of ``current``. Never fails the switch itself.

    The file is written whole and renamed into place, read-only (0440) like everything published, keeping the newest
    ``MAX_HISTORY_LINES`` lines.
    """
    entry = {"time": _iso(_now(now)), "version": version, "by": by if _text_ok(by, MAX_BY_LENGTH) else None,
             "why": why if _text_ok(why, 40) else "publish"}
    with contextlib.suppress(OSError):
        try:
            raw = paths.read_nofollow(_history_path(st), 2, MAX_HISTORY_BYTES)
        except FileNotFoundError:
            raw = b""
        lines = [ln for ln in raw.decode("utf-8", "replace").splitlines() if ln.strip()]
        lines = [*lines[-(MAX_HISTORY_LINES - 1):], json.dumps(entry, ensure_ascii=False)]
        body = ("\n".join(lines) + "\n").encode("utf-8")
        while len(body) > MAX_HISTORY_BYTES and len(lines) > 1:
            lines = lines[len(lines) // 2:]
            body = ("\n".join(lines) + "\n").encode("utf-8")
        tmp = st.specs / f"{_TMP_PREFIX}{secrets.token_hex(6)}.history"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC, FILE_MODE)
        try:
            os.fchmod(fd, FILE_MODE)  # not left to the umask: on a server the web account (group) may read it
            os.write(fd, body)
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        os.close(fd)
        os.replace(tmp, _history_path(st))


def read_history(where: AppConfig | paths.StatePaths, *, limit: int = MAX_HISTORY_LINES) -> dict[str, Any]:
    """``{"switches": [{"time", "version", "by", "why"}, ...]}``, oldest first (at most ``limit``, the newest).

    Lines that are not such a record are left out and counted in ``"skipped"``.
    """
    st = _state(where)
    try:
        raw = paths.read_nofollow(_history_path(st), 2, MAX_HISTORY_BYTES * 2)
    except OSError:
        return {"switches": [], "skipped": 0}
    out: list[dict[str, Any]] = []
    skipped = 0
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            x = json.loads(line)
        except ValueError:
            skipped += 1
            continue
        if isinstance(x, dict) and _number_ok(x.get("version")) and x.get("version") is not None \
                and _text_ok(x.get("time"), 40) and _text_ok(x.get("by"), MAX_BY_LENGTH) and _text_ok(x.get("why"), 40):
            out.append({"time": x.get("time"), "version": x["version"], "by": x.get("by"), "why": x.get("why")})
        else:
            skipped += 1
    return {"switches": out[-max(1, int(limit)):], "skipped": skipped}


def live_dir(where: AppConfig | paths.StatePaths) -> Path:
    """``<ui>/live``: the live layer's revisions, ``current`` and ``state.json`` (written by the project's account)."""
    return _state(where).root / "live"


def revision_dir(where: AppConfig | paths.StatePaths, revision: int) -> Path:
    return live_dir(where) / "revisions" / str(int(revision))


def revision_tree(where: AppConfig | paths.StatePaths, revision: int) -> Path:
    """The folder of a revision's files (``dashboards/``, ``sections/``, ``theme.yaml``, ``styles/``, ``assets/``)."""
    return revision_dir(where, revision) / "tree"


def live_current(where: AppConfig | paths.StatePaths) -> int | None:
    """The revision ``live/current`` points to; None when there is no live layer (or the link is not one easy-ui
    made)."""
    link = live_dir(where) / "current"
    try:
        target = paths.readlink_nofollow(link, 2)
    except OSError:
        return None
    m = _REVISION_LINK_RE.match(target)
    if not m:
        return None
    try:
        s = paths.lstat_nofollow(live_dir(where) / "revisions" / m.group(1), 3)
    except OSError:
        return None
    return int(m.group(1)) if stat.S_ISDIR(s.st_mode) else None


def revision_numbers(where: AppConfig | paths.StatePaths) -> list[int]:
    out = []
    with contextlib.suppress(OSError), os.scandir(live_dir(where) / "revisions") as it:
        for e in it:
            if VERSION_RE.match(e.name) and e.is_dir(follow_symlinks=False):
                out.append(int(e.name))
    return sorted(out)


def _damaged_revision(revision: int, why: str) -> PublishedDamaged:
    return PublishedDamaged(f"Live revision {revision} {why}, so easy-ui does not use it.",
                            hint="Push the live edits again, or go back to the project's own dashboards with: "
                            "easy-ui live rollback --repo", code="live_revision_damaged")


def _hex_ok(v: Any) -> bool:
    return isinstance(v, str) and bool(_HEX64_RE.match(v))


def read_revision(where: AppConfig | paths.StatePaths, revision: int) -> dict[str, Any]:
    """A revision's ``revision.json``, checked; raises ``PublishedDamaged`` (code ``live_revision_damaged``)."""
    try:
        raw = paths.read_nofollow(revision_dir(where, revision) / "revision.json", 4, MAX_REVISION_BYTES)
        r = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_REVISION_BYTES else None
    except (OSError, UnicodeDecodeError, ValueError):
        raise _damaged_revision(revision, "has no readable description (revision.json)") from None
    base = r.get("base") if isinstance(r, dict) else None
    files = r.get("files") if isinstance(r, dict) else None
    ok = (
        isinstance(r, dict) and r.get("spec") == REVISION_SPEC and r.get("revision") == revision
        and _number_ok(r.get("parent")) and r.get("origin") in REVISION_ORIGINS
        and _text_ok(r.get("by"), MAX_BY_LENGTH) and r.get("by") is not None and _text_ok(r.get("made_at"), 40)
        and _text_ok(r.get("note"), MAX_NOTE_LENGTH) and _hex_ok(r.get("tree_sha256"))
        and (r.get("archive_sha256") is None or _hex_ok(r.get("archive_sha256")))
        and isinstance(base, dict) and _number_ok(base.get("release")) and _hex_ok(base.get("tree_sha256"))
        and isinstance(base.get("files"), dict)
        and all(isinstance(k, str) and _hex_ok(v) for k, v in base["files"].items())
        and isinstance(files, list) and len(files) <= MAX_REVISION_FILES
        and all(isinstance(f, dict) and isinstance(f.get("path"), str) and _hex_ok(f.get("sha256"))
                and isinstance(f.get("size"), int) for f in files)
        and len({f["path"] for f in files}) == len(files)
    )
    if not ok:
        raise _damaged_revision(revision, "has a damaged description (revision.json)")
    return r  # type: ignore[no-any-return]


def revision_files(where: AppConfig | paths.StatePaths, revision: int,
                   record: dict[str, Any] | None = None) -> dict[str, bytes]:
    """A revision's files, read without following links and checked against ``revision.json`` (every file, its
    hash, nothing more). Raises ``PublishedDamaged``."""
    record = record or read_revision(where, revision)
    try:
        got = layer.read_folder(revision_tree(where, revision))
    except EasyUIError as e:
        raise _damaged_revision(revision, f"has a file easy-ui does not read ({e.message})") from None
    want = {f["path"]: f["sha256"] for f in record["files"]}
    have = {p: _sha256(d) for p, d in got.files.items()}
    if have != want or got.left_out or layer.tree_sha256(got.files) != record["tree_sha256"]:
        raise _damaged_revision(revision, "was changed after it was saved")
    return got.files


def make_base(repo_files: dict[str, bytes], release: int | None) -> dict[str, Any]:
    """A revision's ``base``: the repo layer it starts from, by file hashes."""
    return {"release": release, "tree_sha256": layer.tree_sha256(repo_files),
            "files": {p: _sha256(d) for p, d in sorted(repo_files.items())}}


def _live_root(where: AppConfig | paths.StatePaths) -> Path:
    d = live_dir(where)
    try:
        s = os.lstat(d)
    except FileNotFoundError:
        d.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        d.mkdir(mode=0o700)
        os.chmod(d, 0o700)
        return d
    if stat.S_ISLNK(s.st_mode) or not stat.S_ISDIR(s.st_mode):
        raise Refused("The live folder (ui/live) is a link or not a folder, so easy-ui does not write into it.",
                      hint="Ask the server's administrator to plan the project again (mes server plan).",
                      code="live_folder_refused")
    return d


def write_revision(where: AppConfig | paths.StatePaths, files: dict[str, bytes], *, origin: str, by: str,
                   parent: int | None, base: dict[str, Any], note: str | None = None,
                   archive_sha256: str | None = None, now: _dt.datetime | None = None) -> int:
    """Save ``files`` as the next live revision (files 0440, ``revision.json`` last, synced, then renamed into place)
    and return its number. Does not point ``live/current`` at it (``set_live_current``)."""
    if origin not in REVISION_ORIGINS or not _text_ok(by, MAX_BY_LENGTH) or not by:
        raise UsageError("A live revision needs its origin (push, merge or rollback) and who made it.",
                         hint="For example: origin=\"push\", by=\"coach-laptop\"")
    layer.check_files(files)
    note = _check_note(note)
    root = _live_root(where)
    revs = root / "revisions"
    paths.make_dir(revs, 0o700)
    number = (max(revision_numbers(where), default=0)) + 1
    tree_hash = layer.tree_sha256(files)
    record = {
        "spec": REVISION_SPEC, "revision": number, "parent": parent, "origin": origin, "made_at": _iso(_now(now)),
        "by": by, "note": note, "base": base, "tree_sha256": tree_hash,
        "files": [{"path": p, "sha256": _sha256(files[p]), "size": len(files[p])} for p in sorted(files)],
        "archive_sha256": archive_sha256,
    }
    staging = root / f"{_TMP_PREFIX}{secrets.token_hex(6)}"
    try:
        staging.mkdir(mode=0o700)
        tree = staging / "tree"
        tree.mkdir(mode=0o700)
        for rel in sorted(files):
            target = tree.joinpath(*rel.split("/"))
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC, FILE_MODE)
            try:
                os.fchmod(fd, FILE_MODE)
                os.write(fd, files[rel])
                os.fsync(fd)
            finally:
                os.close(fd)
        fd = os.open(staging / "revision.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC,
                     FILE_MODE)
        try:
            os.fchmod(fd, FILE_MODE)
            os.write(fd, (json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.rename(staging, revs / str(number))
    except BaseException:
        _remove_tree(staging)
        raise
    _fsync_dir(revs)
    return number


def set_live_current(where: AppConfig | paths.StatePaths, revision: int | None) -> None:
    """Point ``live/current`` at a revision (atomically), or remove it (None: no live layer is in use)."""
    d = live_dir(where)
    link = d / "current"
    if revision is None:
        with contextlib.suppress(FileNotFoundError):
            if os.path.islink(link):
                os.unlink(link)
        _fsync_dir(d)
        return
    _live_root(where)
    tmp = d / f"{_TMP_PREFIX}{secrets.token_hex(6)}.link"
    os.symlink(f"revisions/{int(revision)}", tmp)
    os.replace(tmp, link)
    _fsync_dir(d)


def read_live_state(where: AppConfig | paths.StatePaths) -> dict[str, Any] | None:
    """``live/state.json``: ``{"state": "live" | "suspended", "because", "problems"}``; None when there is none."""
    try:
        raw = paths.read_nofollow(live_dir(where) / "state.json", 2, MAX_REVISION_BYTES)
        x = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(x, dict) or x.get("state") not in ("live", "suspended"):
        return None
    problems = x.get("problems") if isinstance(x.get("problems"), list) else []
    return {"state": x["state"], "because": x.get("because") if isinstance(x.get("because"), str) else None,
            "problems": [p for p in problems if isinstance(p, dict)][:50]}


def write_live_state(where: AppConfig | paths.StatePaths, state: str, because: str | None,
                     problems: list[dict[str, Any]]) -> None:
    """Write ``live/state.json`` atomically (0600: the web account never reads ``ui/live``)."""
    if state not in ("live", "suspended"):
        raise UsageError("The live state is live or suspended.", hint="state=\"suspended\"")
    d = _live_root(where)
    body = json.dumps({"state": state, "because": because, "problems": list(problems)[:50]}, ensure_ascii=False,
                      indent=1, default=str).encode("utf-8")
    tmp = d / f"{_TMP_PREFIX}{secrets.token_hex(6)}.state"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC, 0o600)
    try:
        os.write(fd, body)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, d / "state.json")


def _write_state_quietly(st: paths.StatePaths, state: str, because: str | None,
                         problems: list[dict[str, Any]]) -> None:
    with contextlib.suppress(OSError, EasyUIError):
        write_live_state(st, state, because, problems)


def _remove_state_quietly(st: paths.StatePaths) -> None:
    with contextlib.suppress(OSError):
        os.unlink(live_dir(st) / "state.json")


def repair_live(where: AppConfig | paths.StatePaths) -> bool:
    """After a crash between switching ``specs/current`` and ``live/current``: when the version shown is a live one,
    make ``live/current`` name its revision. True when something was repaired."""
    st = _state(where)
    got = _published_manifest_quietly(st)
    if got is None:
        return False
    shown = version_layer(got)
    r = shown.get("revision")
    if shown["kind"] != "live" or not isinstance(r, int) or live_current(st) == r:
        return False
    try:
        read_revision(st, r)
    except EasyUIError:
        return False
    with contextlib.suppress(OSError, EasyUIError):
        set_live_current(st, r)
        return True
    return False


ROLLED_BACK_TO_REPO = "an earlier version of the project's own dashboards was put back (easy-ui rollback)"


def _live_follows(st: paths.StatePaths, version: int) -> None:
    """After ``rollback`` switched to ``version``: ``live/current`` and ``live/state.json`` say what it shows.

    A live version makes its revision the live layer again; a version of the project's own files leaves a live
    layer suspended (kept on disk; the next publish shows it again), so status and the next publish agree."""
    try:
        shown = version_layer(_read_manifest(_versions_dir(st) / str(version)))
    except (EasyUIError, OSError):
        return
    if shown["kind"] == "live":
        repair_live(st)
        if live_current(st) == shown.get("revision"):
            _write_state_quietly(st, "live", None, [])
    elif live_current(st) is not None:
        _write_state_quietly(st, "suspended", ROLLED_BACK_TO_REPO, [])


def _published_manifest_quietly(st: paths.StatePaths) -> dict[str, Any] | None:
    try:
        got = _published_manifest(st)
    except EasyUIError:
        return None
    return None if got is None else got[1]


def _live_needed_version(st: paths.StatePaths, nums: list[int]) -> int | None:
    """The newest version that shows the live layer's current revision: pruning keeps it."""
    r = live_current(st)
    if r is None:
        return None
    for n in reversed(nums):
        with contextlib.suppress(EasyUIError, OSError):
            m = _read_manifest(_versions_dir(st) / str(n))
            got = version_layer(m)
            if got["kind"] == "live" and got["revision"] == r:
                return n
    return None


def release_known(config: AppConfig, repo_files: dict[str, bytes] | None = None) -> layer.Known:
    """What the running release already has, for the live rules: the hashes of its fonts and SVG pictures and the
    hosts its dashboards, sections and theme link to (the project's own files in ``ui/`` and every app's)."""
    if repo_files is None:
        repo_files = layer.read_folder(Path(config.app_dir) / "ui").files
    comp = _composed(config, None, vary=False)
    apps_tree = {f"apps/{p.origin}/{p.rel}": p.data for p in comp.app_files}
    look = styles.read_project_look(config, comp.apps)
    return layer.known_from(repo_files, apps_tree, styles.look_tree(look, project=False))


# ---------------------------------------------------------------- archives


def _refuse(message: str, hint: str = "Send a .tar or .tar.gz holding only the dashboard .yaml files.") -> Refused:
    return Refused(f"The archive was refused: {message} Nothing was published.", hint=hint, code="archive_refused")


def _read_limited(stream: BinaryIO | bytes | bytearray) -> bytes:
    if isinstance(stream, (bytes, bytearray)):
        raw = bytes(stream)
        if len(raw) > MAX_ARCHIVE_BYTES:
            raise _refuse(f"it is larger than {MAX_ARCHIVE_BYTES} bytes.")
        return raw
    chunks, total = [], 0
    while True:
        chunk = stream.read(65536)
        if not chunk:
            break
        if not isinstance(chunk, (bytes, bytearray)):
            raise UsageError("The archive must be read as bytes.", hint="Open the file in binary mode ('rb').")
        total += len(chunk)
        if total > MAX_ARCHIVE_BYTES:
            raise _refuse(f"it is larger than {MAX_ARCHIVE_BYTES} bytes.")
        chunks.append(bytes(chunk))
    return b"".join(chunks)


def _gunzip_limited(raw: bytes) -> bytes:
    d = zlib.decompressobj(wbits=31)
    out, total = [], 0
    data = raw
    try:
        while data:
            chunk = d.decompress(data, 1 << 20)
            total += len(chunk)
            if total > MAX_ARCHIVE_UNPACKED_BYTES:
                raise _refuse(f"it unpacks to more than {MAX_ARCHIVE_UNPACKED_BYTES} bytes.")
            out.append(chunk)
            data = d.unconsumed_tail
        while not d.eof:
            chunk = d.decompress(b"", 1 << 20)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_ARCHIVE_UNPACKED_BYTES:
                raise _refuse(f"it unpacks to more than {MAX_ARCHIVE_UNPACKED_BYTES} bytes.")
            out.append(chunk)
    except zlib.error:
        raise _refuse("it is not a valid gzip file.") from None
    if not d.eof:
        raise _refuse("the gzip data is cut off.")
    if d.unused_data.strip(b"\0"):
        raise _refuse("there is extra data after the end of the gzip file.")
    return b"".join(out)


def _member_path(name: str) -> str | None:
    """The normalised relative path of an archive member, or None when it is unsafe."""
    if not name or len(name) > 255 or "\x00" in name or "\\" in name or name.startswith("/"):
        return None
    parts = name.split("/")
    while parts and parts[0] == ".":
        parts.pop(0)
    if parts and parts[-1] == "":
        parts.pop()
    if any(p in ("", ".", "..") for p in parts) or (parts and ":" in parts[0]):
        return None
    return "/".join(parts)


def read_archive(tar_stream: BinaryIO | bytes | bytearray) -> list[SourceFile]:
    """Hardened reading of a dashboards archive (the dashboards only); raises Refused for anything unexpected."""
    return read_archive_parts(tar_stream)[0]


def _style_member(rel: str) -> str | None:
    """The style path of an archive member (theme.yaml, styles/..., assets/..., apps/<app>/styles|assets/...,
    also under ui/), else None."""
    r = rel[3:] if rel.startswith("ui/") else rel
    if r == "theme.yaml" or r.startswith(("styles/", "assets/", "apps/")) or r in ("styles", "assets", "apps"):
        return r
    return None


def _style_dir_ok(r: str) -> bool:
    """A folder an archive may hold for the look: styles, assets and their folders, apps/<app>/..."""
    if r in ("styles", "assets", "apps"):
        return True
    parts = r.split("/")
    if parts[0] == "apps":
        if len(parts) == 2:
            return bool(re.match(r"^[a-z][a-z0-9-]{1,30}\Z", parts[1]))
        if len(parts) == 3:
            return bool(re.match(r"^[a-z][a-z0-9-]{1,30}\Z", parts[1])) and parts[2] in ("styles", "assets")
        return _style_path_ok(r)
    return _style_path_ok(r)


def read_archive_parts(tar_stream: BinaryIO | bytes | bytearray) -> tuple[list[SourceFile], styles.StyleFiles]:
    """The dashboards and the style files of an archive; raises Refused for anything unexpected.

    Dashboards are ``<slug>.yaml`` at the top or in ``dashboards/`` (also under ``ui/``); the look is
    ``theme.yaml`` at the top, ``styles/<name>.css`` and ``assets/...`` (also under ``ui/``).
    """
    raw = _read_limited(tar_stream)
    if raw[:2] == b"\x1f\x8b":
        raw = _gunzip_limited(raw)
    elif len(raw) > MAX_ARCHIVE_UNPACKED_BYTES:
        raise _refuse(f"it is larger than {MAX_ARCHIVE_UNPACKED_BYTES} bytes.")
    if not raw:
        raise _refuse("it is empty.")
    try:
        tf = tarfile.open(fileobj=io.BytesIO(raw), mode="r:")
    except (tarfile.TarError, EOFError, ValueError):
        raise _refuse("it is not a tar archive (only .tar and .tar.gz are accepted).") from None
    files: dict[str, SourceFile] = {}
    style_blobs: dict[str, styles.Blob] = {}
    count = 0
    with tf:
        while True:
            try:
                m = tf.next()
            except (tarfile.TarError, EOFError, ValueError, UnicodeError):
                raise _refuse("it is damaged or uses an unsupported format.") from None
            if m is None:
                break
            count += 1
            if count > MAX_ARCHIVE_MEMBERS:
                raise _refuse(f"it has more than {MAX_ARCHIVE_MEMBERS} entries.",
                              f"Send at most {MAX_DASHBOARDS} dashboard files.")
            rel = _member_path(m.name)
            shown = repr(m.name[:80])
            if rel is None:
                raise _refuse(f"the entry {shown} has an unsafe name (an absolute path, '..', or odd characters).")
            srel = _style_member(rel)
            if m.isdir() and m.type == tarfile.DIRTYPE:
                if rel not in _ARCHIVE_DIRS and not (srel and _style_dir_ok(srel)):
                    raise _refuse(f"it has a folder {shown}; only dashboard files are accepted.")
                continue
            if m.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or m.linkname or m.issparse():
                kind = ("a link" if (m.issym() or m.islnk()) else "a device or special file"
                        if (m.ischr() or m.isblk() or m.isfifo()) else "not a plain file")
                raise _refuse(f"the entry {shown} is {kind}; only plain dashboard files are accepted.")
            if srel is not None:
                if not _style_path_ok(srel):
                    raise _refuse(f"the entry {shown} is not a style file easy-ui accepts (theme.yaml, styles/<name>.css "
                                  "or a file in assets/ at most two folders deep).")
                if srel in style_blobs:
                    raise _refuse(f"the file {srel!r} appears more than once.", "Put each file in the archive once.")
                limit = _style_limit(srel)
                owner = "/".join(srel.split("/")[:2]) + "/" if srel.startswith("apps/") else ""
                n_assets = sum(1 for k in style_blobs if k.startswith(f"{owner}assets/"))
                n_styles = sum(1 for k in style_blobs if k.startswith(f"{owner}styles/"))
                if m.size > limit:
                    raise _refuse(f"{srel} is {m.size} bytes, more than the {limit} such a file may have.")
                if srel.startswith(f"{owner}assets/") and n_assets >= styles.MAX_ASSETS or \
                        srel.startswith(f"{owner}styles/") and n_styles >= styles.MAX_STYLESHEETS:
                    raise _refuse(f"it has more style files than easy-ui accepts ({styles.MAX_STYLESHEETS} stylesheets, "
                                  f"{styles.MAX_ASSETS} assets).")
                try:
                    fh = tf.extractfile(m)
                    data = fh.read(limit + 1) if fh is not None else b""
                except (tarfile.TarError, EOFError, ValueError, OSError):
                    raise _refuse(f"{srel} is cut off or damaged.") from None
                if len(data) != m.size or len(data) > limit:
                    raise _refuse(f"{srel} is damaged (its size does not match).")
                style_blobs[srel] = styles.Blob(srel, f"archive:{srel}", data, _sha256(data))
                continue
            folder, _, name = rel.rpartition("/")
            if folder not in _ARCHIVE_DIRS or not name.endswith(".yaml"):
                raise _refuse(f"the entry {shown} is not a dashboard file (<slug>.yaml at the top or in dashboards/).")
            slug = name[: -len(".yaml")]
            if not spec.SLUG_RE.match(slug):
                raise _refuse(f"the file name {name!r} is not a valid dashboard name.",
                              "Use lowercase letters, digits and - (up to 41 characters), for example overview.yaml.")
            if slug in files:
                raise _refuse(f"the dashboard {slug!r} appears more than once.", "Put each dashboard in the archive once.")
            if m.size > MAX_FILE_BYTES:
                raise _refuse(f"{name} is {m.size} bytes, more than the {MAX_FILE_BYTES} a dashboard file may have.")
            if len(files) >= MAX_DASHBOARDS:
                raise _refuse(f"it has more than {MAX_DASHBOARDS} dashboards.")
            try:
                fh = tf.extractfile(m)
                data = fh.read(MAX_FILE_BYTES + 1) if fh is not None else b""
            except (tarfile.TarError, EOFError, ValueError, OSError):
                raise _refuse(f"{name} is cut off or damaged.") from None
            if len(data) != m.size or len(data) > MAX_FILE_BYTES:
                raise _refuse(f"{name} is damaged (its size does not match).")
            files[slug] = SourceFile(slug, name, f"archive:{name}", data, _sha256(data))
    if not files:
        raise _refuse("it has no dashboard files.", "Put the <slug>.yaml files at the top of the archive or in dashboards/.")
    style_files = styles.StyleFiles()
    for k in sorted(style_blobs):
        style_files.add(style_blobs[k])
    return [files[k] for k in sorted(files)], style_files


def publish_from_archive(
    where: AppConfig | paths.StatePaths,
    tar_stream: BinaryIO | bytes | bytearray,
    *,
    note: str | None = None,
    keep: int = KEEP_VERSIONS,
    now: _dt.datetime | None = None,
) -> dict[str, Any]:
    note = _check_note(note)
    keep = _check_keep(keep)
    files, style_files = read_archive_parts(tar_stream)
    return _publish_files(_state(where), _app_name(where), files, [], note=note, keep=keep, now=now,
                          source="archive", notes=[], style_files=style_files,
                          layer_meta=make_layer_meta("repo", by="archive"), why="archive")


# ---------------------------------------------------------------- versions and rollback


def list_versions(where: AppConfig | paths.StatePaths) -> dict[str, Any]:
    """Every version, newest first, with its ``layer`` and ``can_roll_back``: true for an intact version that is not
    the one shown and, when it shows a live layer, was published under the running release (a live version of an
    older release would show the apps' dashboards as they were then)."""
    st = _state(where)
    cur = current_version(st)
    release = release_number(where)
    items = []
    for n in reversed(_version_numbers(st)):
        vdir = _versions_dir(st) / str(n)
        item: dict[str, Any] = {"version": n, "current": n == cur, "ok": True}
        try:
            m = _read_manifest(vdir)
        except EasyUIError as e:
            item.update(ok=False, problem=e.message, published_at=None, note=None, dashboards=[], layer=None,
                        can_roll_back=False)
        else:
            got = version_layer(m)
            other_release = got["kind"] == "live" and release is not None and got["release"] != release
            item.update(published_at=m.get("published_at"), note=m.get("note"), source=m.get("source"),
                        bundle=m.get("bundle"), dashboards=[d["slug"] for d in m["dashboards"]], layer=got,
                        can_roll_back=n != cur and not other_release)
        items.append(item)
    return {"app": _app_name(where), "current": cur, "versions": items}


def rollback(where: AppConfig | paths.StatePaths, version: int | str | None = None, *, now: _dt.datetime | None = None,
             by: str | None = None, why: str = "rollback") -> dict[str, Any]:
    st = _state(where)
    if version is not None:
        if isinstance(version, bool) or not VERSION_RE.match(str(version).strip()):
            raise UsageError(f"{str(version)[:20]!r} is not a version number.",
                             hint="See the versions with: easy-ui versions")
        version = int(str(version).strip())
    with _locked(st):
        cur = current_version(st)
        nums = _version_numbers(st)
        if not nums:
            raise NotFound("Nothing has been published yet, so there is no version to go back to.",
                           hint="Publish first with: easy-ui publish")
        skipped: list[str] = []
        if version is None:
            if cur is None:
                raise NotFound("No version is in use right now, so there is no previous one.",
                               hint="Pick a version with: easy-ui rollback <number> (see: easy-ui versions)")
            target = None
            for n in reversed([n for n in nums if n < cur]):
                try:
                    _verify_version(_versions_dir(st) / str(n))
                except EasyUIError as e:
                    skipped.append(f"version {n}: {e.message}")
                    continue
                target = n
                break
            if target is None:
                raise NotFound(f"There is no usable version older than version {cur}, so nothing was changed.",
                               hint="See the versions with: easy-ui versions", code="no_previous_version")
        else:
            if version not in nums:
                raise NotFound(f"There is no published version {version}.",
                               hint=f"Versions kept: {', '.join(map(str, reversed(nums)))}. See: easy-ui versions")
            target = version
            if target != cur:
                try:
                    _verify_version(_versions_dir(st) / str(target))
                except EasyUIError as e:
                    raise Refused(
                        f"Version {target} cannot be used: {e.message} Nothing was changed.",
                        hint="Pick another version (see: easy-ui versions) or publish again.",
                        code="version_damaged",
                    ) from None
        if target == cur:
            return {"app": _app_name(where), "version": cur, "previous": cur, "changed": False, "skipped": skipped}
        _switch(st, target, by=by or "easy-ui rollback", why=why, now=now)
        _live_follows(st, target)
    return {"app": _app_name(where), "version": target, "previous": cur, "changed": True, "skipped": skipped,
            "switched_at": _iso(_now(now))}


def working_matches(config: AppConfig, version: int) -> bool:
    """True when the dashboards composed from the working files, and the look, are exactly those of ``version``."""
    st = config.state
    try:
        m = _read_manifest(_versions_dir(st) / str(version))
        comp = _composed(config, None, vary=False)
        sf = styles.read_project_look(config, comp.apps)
    except (EasyUIError, OSError):
        return False
    if not comp.ok:
        return False
    if sf.problems or sorted((b.path, b.sha256) for b in sf.blobs()) != sorted(
            (d["path"], d["sha256"]) for d in m.get("styles") or []):
        return False
    return sorted((d.slug, d.sha256) for d in comp.dashboards) == sorted(
        (d["slug"], d["sha256"]) for d in m["dashboards"])


def _restore_folder(config: AppConfig, folder: str, name_re: re.Pattern[str], wanted: dict[str, bytes],
                    stamp: str) -> tuple[list[str], list[str], str | None]:
    """Make ui/<folder>/ hold exactly ``wanted`` (file name -> data); the others go to .before-restore-<time>/."""
    ddir = config.app_dir / "ui" / folder
    for p in (config.app_dir / "ui", ddir):
        if p.is_symlink():
            raise Refused(f"{paths.display_path(p, config.app_dir)} is a link, so easy-ui does not write through it.",
                          hint="Make it a real folder inside the project.", code="link_refused")
    if not wanted and not ddir.exists():
        return [], [], None
    ddir.mkdir(parents=True, exist_ok=True)
    files, _problems, _notes = read_dashboard_dir(ddir, label_prefix=f"ui/{folder}/", name_re=name_re)
    moved: list[str] = []
    backup = ddir / f".before-restore-{stamp}"
    for f in files:
        if wanted.get(f.name) == f.data:
            continue
        backup.mkdir(mode=0o700, exist_ok=True)
        os.replace(ddir / f.name, backup / f.name)
        moved.append(f.name if folder == "dashboards" else f"ui/{folder}/{f.name}")
    restored = []
    for name, data in wanted.items():
        target = ddir / name
        if target.is_symlink():
            target.unlink()
        if target.exists() and target.read_bytes() == data:
            continue
        tmp = ddir / f".{name}.restore-{secrets.token_hex(4)}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
        os.replace(tmp, target)
        restored.append(name if folder == "dashboards" else f"ui/{folder}/{name}")
    return restored, moved, paths.display_path(backup, config.app_dir) if moved else None


def restore_files(config: AppConfig, version: int | str | None = None, *, now: _dt.datetime | None = None) -> dict[str, Any]:
    """Copy a published version's files back into the project (default: the current version).

    A version published from a project with apps keeps the project's own files (``ui/dashboards/`` and
    ``ui/sections/``) as they were; those are put back. The apps' files are the apps' own and are not touched.
    A version with only dashboards (one published from an archive) puts them in ``ui/dashboards/``.
    Files that would be replaced or that are not part of the version are first moved into
    ``.before-restore-<time>/`` beside them (ignored by easy-ui because the name starts with a dot), so nothing is
    lost. Never follows links.
    """
    st = config.state
    if version is None:
        version = current_version(st)
        if version is None:
            raise NotFound("Nothing has been published yet, so there is no version to copy back.",
                           hint="Publish first with: easy-ui publish")
    elif isinstance(version, bool) or not VERSION_RE.match(str(version).strip()):
        raise UsageError(f"{str(version)[:20]!r} is not a version number.", hint="See the versions with: easy-ui versions")
    version = int(str(version).strip())
    vdir = _versions_dir(st) / str(version)
    if not vdir.is_dir():
        raise NotFound(f"There is no published version {version}.", hint="See the versions with: easy-ui versions")
    m = _verify_version(vdir)
    stamp = _now(now).strftime("%Y%m%d-%H%M%S")
    if "project_files" in m and m.get("source") != "archive":
        kept = {e["path"]: _read_project_file(vdir, e) for e in m["project_files"]}
        want_dash = {p.split("/", 2)[2]: d for p, d in kept.items() if p.startswith("ui/dashboards/")}
        want_sec = {p.split("/", 2)[2]: d for p, d in kept.items() if p.startswith("ui/sections/")}
        from easyui import compose  # noqa: PLC0415

        restored, moved, backup = _restore_folder(config, "dashboards", spec.SLUG_RE, want_dash, stamp)
        r2, m2, b2 = _restore_folder(config, "sections", compose.OVERRIDE_RE, want_sec, stamp)
        restored += r2
        moved += m2
        backup = backup or b2
    else:
        wanted = {f"{d['slug']}.yaml": _read_version_file(vdir, d) for d in m["dashboards"]}
        restored, moved, backup = _restore_folder(config, "dashboards", spec.SLUG_RE, wanted, stamp)
    # The theme, stylesheets and assets of the version, too (the ones there now go to ui/.before-restore-<time>/).
    # The apps' own styles are theirs: only the project's part of the look is put back.
    style_wanted = {b.path: b.data for b in _version_style_files(vdir, m).blobs() if not b.path.startswith("apps/")}
    style_backup = config.app_dir / "ui" / f".before-restore-{stamp}"
    style_restored, style_moved = styles.restore(config.app_dir / "ui", style_wanted, backup=style_backup)
    restored += style_restored
    return {"app": config.name, "version": version, "restored": restored, "set_aside": moved + style_moved,
            "backup": backup,
            "styles_backup": paths.display_path(style_backup, config.app_dir) if style_moved else None}


# ---------------------------------------------------------------- reading for the server

_cache: dict[tuple[str, int, str, str], spec.Dashboard] = {}


def _published_manifest(st: paths.StatePaths) -> tuple[Path, dict[str, Any]] | None:
    vdir = published_dir(st)
    if vdir is None:
        return None
    return vdir, _read_manifest(vdir)


def list_published(where: AppConfig | paths.StatePaths) -> list[dict[str, Any]]:
    st = _state(where)
    got = _published_manifest(st)
    if got is None:
        return []
    # Titles and descriptions come from the dashboard files themselves (checked against their hashes and
    # validated), never from the manifest's own copy, which nothing checks.
    out = []
    for d in got[1]["dashboards"]:
        dash = load_published_dashboard(st, d["slug"])
        out.append({"slug": dash.slug, "title": dash.title or dash.slug, "description": dash.description,
                    "menu": dash.menu})
    return out


def _not_published(slug: str) -> NotFound:
    return NotFound(
        f'There is no published dashboard called "{str(slug)[:60]}".',
        hint="Check the address, or publish the dashboard with: easy-ui publish",
    )


def load_published_dashboard(where: AppConfig | paths.StatePaths, slug: str) -> spec.Dashboard:
    if not isinstance(slug, str) or not spec.SLUG_RE.match(slug):
        raise _not_published(str(slug))
    st = _state(where)
    got = _published_manifest(st)
    if got is None:
        raise NotFound("No dashboards have been published yet, so there is nothing to show.",
                       hint="Publish them with: easy-ui publish", code="nothing_published")
    vdir, manifest = got
    entry = next((d for d in manifest["dashboards"] if d["slug"] == slug), None)
    if entry is None:
        raise _not_published(slug)
    try:
        ino = os.lstat(vdir).st_ino
    except OSError:
        raise _not_published(slug) from None
    key = (str(vdir), ino, slug, entry["sha256"])
    dash = _cache.get(key)
    if dash is None:
        data = _read_version_file(vdir, entry)
        dash = spec.loads(data.decode("utf-8"), slug=slug, file=f"{slug}.yaml")
        if len(_cache) >= _CACHE_MAX:
            _cache.clear()
        _cache[key] = dash
    return dash


def load_published(where: AppConfig | paths.StatePaths, slug: str, *, today: _dt.date | None = None) -> dict[str, Any]:
    return spec.compile_dashboard(load_published_dashboard(where, slug), today=today)


_styles_cache: dict[tuple[str, int, str], styles.StyleSet] = {}


def load_published_styles(where: AppConfig | paths.StatePaths) -> styles.StyleSet:
    """The theme, stylesheets and assets of the published version: every file hash-checked, then checked again.

    ``styles.EMPTY`` when nothing is published or the version has no style files. Raises ``PublishedDamaged``.
    """
    got = _published_manifest(_state(where))
    if got is None:
        return styles.EMPTY
    vdir, manifest = got
    entries = manifest.get("styles") or []
    if not entries:
        return styles.EMPTY
    try:
        ino = os.lstat(vdir).st_ino
    except OSError:
        return styles.EMPTY
    key = (str(vdir), ino, hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest())
    cached = _styles_cache.get(key)
    if cached is not None:
        return cached
    checked = styles.check(_version_style_files(vdir, manifest))
    if checked.styles is None:
        first = checked.errors[0]
        raise PublishedDamaged(f"The published look (version {vdir.name}) does not pass easy-ui's checks: "
                               f"{first['problem']}", hint="Publish again with: easy-ui publish")
    if len(_styles_cache) >= 8:
        _styles_cache.clear()
    _styles_cache[key] = checked.styles
    return checked.styles


class PublishedSource:
    """Where the server gets dashboards from: ``specs/current`` (the published version).

    The preview uses ``easyui.preview.WorkingSource`` with the same methods, so
    the server only needs to talk to "a source":

    - ``list() -> [{"slug", "title", "description", "menu"}]``
    - ``compiled(slug, *, today=None) -> dict``  for ``GET /api/dashboards/{slug}``
    - ``dashboard(slug) -> spec.Dashboard``       for ``spec.run_queries``
    - ``bundle_path() -> Path``                   the data bundle queries run on (raises ``NoData``)
    - ``rev() -> str``                            for ``GET /api/rev``
    - ``styles() -> styles.StyleSet``             the theme, stylesheets and assets to serve
    """

    preview = False

    def __init__(self, where: AppConfig | paths.StatePaths) -> None:
        self.where = where

    def list(self) -> list[dict[str, Any]]:
        return list_published(self.where)

    def dashboard(self, slug: str) -> spec.Dashboard:
        return load_published_dashboard(self.where, slug)

    def compiled(self, slug: str, *, today: _dt.date | None = None) -> dict[str, Any]:
        return load_published(self.where, slug, today=today)

    def bundle_path(self) -> Path:
        return bundle.require_current(self.where)

    def rev(self) -> str:
        return bundle.rev(self.where)

    def styles(self) -> styles.StyleSet:
        return load_published_styles(self.where)


# ---------------------------------------------------------------- command line


def _warn_lines(warnings: list[dict[str, Any]]) -> list[str]:
    lines = []
    for w in warnings[:20]:
        p = spec.Problem(w["file"], w.get("where", ""), w["problem"], w.get("line"), w.get("hint"), level="warning",
                         place=w.get("place"))
        lines.append("  warning: " + p.text())
    if len(warnings) > 20:
        lines.append(f"  ... and {len(warnings) - 20} more warning(s); see them with: easy-ui validate")
    return lines


def _cmd_publish(args: argparse.Namespace) -> Any:
    from easyui.cli import Result, load_config

    cfg = load_config(args)
    res = publish(cfg, note=args.note, keep=args.keep, without_live=args.without_live)
    slugs = ", ".join(d["slug"] for d in res["dashboards"])
    if res["unchanged"]:
        text = (f"Nothing changed since version {res['version']} ({slugs}), so no new version was made. "
                "The server keeps showing it.")
    else:
        n = len(res["dashboards"])
        look = _look_text(res.get("styles") or [])
        text = (f"Published version {res['version']} with {n} dashboard{'s' if n != 1 else ''} ({slugs}){look}. "
                "Open pages show it on their next refresh. To undo: easy-ui rollback")
    from easyui.cli import table_change_lines  # noqa: PLC0415

    lines = [text, *live_lines(res.get("live")),
             *table_change_lines(res.get("tables_added"), res.get("tables_removed")),
             *_warn_lines(res["warnings"]), *res["notes"]]
    return Result(res, "\n".join(lines))


def live_lines(live: dict[str, Any] | None) -> list[str]:
    """Plain words for a publish answer's ``live`` block (nothing when there is no live layer)."""
    if not live or live.get("state") in (None, "none"):
        return []
    r = live.get("revision")
    state = live["state"]
    conflicts = live.get("conflicts") or []
    lines = []
    if state == "kept":
        lines.append(f"The live edits (revision {r}) are showing, as before.")
    elif state == "merged":
        lines.append(f"The live edits were merged with the project's files into revision {r}, which is showing.")
    elif state == "absorbed":
        lines.append(f"The project's files hold the live edits of revision {r}, so the live layer is closed and the "
                     "project's own dashboards are showing.")
    elif state == "suspended":
        lines.append(f"The live edits (revision {r}) are not showing: {live.get('because') or 'they were set aside'}. "
                     "The project's own dashboards are showing; the live edits are kept.")
        for p in (live.get("problems") or [])[:5]:
            lines.append(f"  problem: {p.get('file')}: {p.get('problem')}")
    if conflicts:
        lines.append(f"Both the live edits and the project changed {', '.join(conflicts[:8])}"
                     f"{' and more' if len(conflicts) > 8 else ''}: the live edit was kept. To show the project's "
                     "files instead: easy-ui live rollback --repo")
    return lines


def _look_text(entries: list[dict[str, Any]]) -> str:
    parts = []
    if any(e["path"] == "theme.yaml" for e in entries):
        parts.append("the theme")
    n = sum(1 for e in entries if e["path"].startswith("styles/"))
    if n:
        parts.append(f"{n} stylesheet{'s' if n != 1 else ''}")
    n = sum(1 for e in entries if e["path"].startswith("assets/"))
    if n:
        parts.append(f"{n} font or picture file{'s' if n != 1 else ''}")
    app_kinds = [e["path"].split("/")[2] for e in entries if e["path"].startswith("apps/") and e["path"].count("/") >= 3]
    n = app_kinds.count("styles")
    if n:
        parts.append(f"{n} app stylesheet{'s' if n != 1 else ''}")
    n = app_kinds.count("assets")
    if n:
        parts.append(f"{n} app font or picture file{'s' if n != 1 else ''}")
    return (", with " + " and ".join(parts)) if parts else ""


def _cmd_versions(args: argparse.Namespace) -> Any:
    from easyui.cli import Result, load_config

    cfg = load_config(args)
    res = list_versions(cfg)
    if not res["versions"]:
        return Result(res, "Nothing has been published yet. Publish with: easy-ui publish")
    lines = ["Published versions (newest first; * is the one shown now):"]
    for v in res["versions"]:
        mark = "* " if v["current"] else "  "
        if not v["ok"]:
            lines.append(f"{mark}{v['version']:>4}  damaged: {v['problem']}")
            continue
        note = f"  \"{v['note']}\"" if v.get("note") else ""
        lines.append(f"{mark}{v['version']:>4}  {v['published_at']}  {', '.join(v['dashboards'])}{note}")
    lines.append("Go back with: easy-ui rollback [version]")
    return Result(res, "\n".join(lines))


def _cmd_rollback(args: argparse.Namespace) -> Any:
    from easyui.cli import Result, load_config

    cfg = load_config(args)
    res = rollback(cfg, args.version)
    if not res["changed"]:
        text = f"Version {res['version']} is already the one shown, so nothing was changed."
    else:
        text = f"Now showing version {res['version']}. Open pages show it on their next refresh."
        if res["previous"] is not None:
            text += f" It was version {res['previous']}; to go back to it: easy-ui rollback {res['previous']}"
    if res["skipped"]:
        text += "\nSkipped damaged versions: " + "; ".join(res["skipped"])
    if args.restore_files:
        restored = restore_files(cfg, res["version"])
        res["files"] = restored
        text += (f"\nThe files in ui/dashboards/ (and the theme, ui/styles/ and ui/assets/) are now those of version "
                 f"{res['version']}, so you can edit from there.")
        if restored["set_aside"]:
            where = " and ".join(x for x in (restored["backup"], restored.get("styles_backup")) if x)
            text += (f" The files that were there before ({', '.join(restored['set_aside'][:8])}) were moved to "
                     f"{where}.")
    else:
        same = working_matches(cfg, res["version"])
        res["files_match"] = same
        if not same:
            text += (f"\nYour files in ui/dashboards/ still hold other dashboards than version {res['version']}: "
                     "running easy-ui publish would show them again. To edit from version "
                     f"{res['version']} instead, run: easy-ui rollback {res['version']} --restore-files")
    return Result(res, text)


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        "publish",
        help="Publish the dashboards so the server shows them.",
        description="Check every dashboard of the project and its apps against the current data and, when all are "
        "valid, "
        "store them as a new numbered version that the server shows. Nothing changes if anything is wrong.",
    )
    p.add_argument("--note", help=f"a short note saved with the version (up to {MAX_NOTE_LENGTH} characters)")
    p.add_argument("--keep", type=int, default=None,
                   help=f"how many versions to keep (default {KEEP_VERSIONS}; {SERVER_KEEP_VERSIONS} in a release on a "
                   "server)")
    p.add_argument("--without-live", action="store_true",
                   help="publish the project's own dashboard files and leave the live edits on the server set aside "
                   "(suspended, not deleted)")
    p.set_defaults(func=_cmd_publish)

    p = subparsers.add_parser("versions", help="List the published versions.",
                              description="List the published dashboard versions, newest first.")
    p.set_defaults(func=_cmd_versions)

    p = subparsers.add_parser("rollback", help="Go back to an earlier published version.",
                              description="Switch the dashboards the server shows to an earlier version, instantly. "
                              "Without a number: the version before the current one.")
    p.add_argument("version", nargs="?", help="the version number (see: easy-ui versions)")
    p.add_argument(
        "--restore-files",
        action="store_true",
        help="also copy that version's files back into ui/dashboards/ (the files there now are kept in "
        "ui/dashboards/.before-restore-<time>/)",
    )
    p.set_defaults(func=_cmd_rollback)

    from easyui import preview, units

    preview.register(subparsers)
    units.register(subparsers)
