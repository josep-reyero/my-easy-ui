"""The dashboards layer: the ``easy-ui/layer-v1`` archive, its tree hash, the three-way merge and the live rules.

A project's dashboards come from layers (my-easy-software's live dashboards design, section 4.1):
each app's defaults, then the project's own files, the *repo layer* (``ui/`` in the running
release), and, when an agent changed the dashboards on the server, a *live layer* that replaces
the repo layer as a whole. A layer is a small tree of files::

    dashboards/<slug>.yaml           at most 100
    sections/<app>.<dashboard>.yaml  project overrides of app sections, at most 100
    theme.yaml                       at most 64 KB
    styles/<name>.css                at most 20, 200 KB each, 1 MB together
    assets/[<a>/[<b>/]]<file>        at most 60, 2 MB each, 8 MB together;
                                     .png, .jpg, .jpeg, .webp, .svg, .woff2

Everything here is a pure function: nothing is written, no state is kept. ``easyui.live`` and
``easyui.publish`` keep the revisions and the published versions; my-easy-software carries its own
copy of the reader's rules (it does not import easy-ui) and runs the same hostile archives
(``tests/fixtures/layer-archives/``) against it.

The archive (``easy-ui/layer-v1``)
----------------------------------
A gzip tar holding ``layer.json`` and the layer's files. ``layer.json`` is
``{"spec": "easy-ui/layer-v1", "project": "<project>", "base_revision": <n> | null,
"tree_sha256": "<hex>"}``. The same hardened reader serves the server (an agent's push) and the
owner's computer (a pull from a server that may have been broken into): regular files only (no
links, devices, folders or sparse files), no absolute paths, no ``..``, no ``./``, no hidden
files, no duplicates (also when they differ only in case, or when a file and a folder share a
name), each size checked from the header before the file is read, the counts and totals of the
list above, at most 8 MiB compressed and 32 MiB unpacked (tar headers included, so a gzip bomb
stops at the cap). Anything else (fixtures, a README, ``.sqlite``, ``settings.yaml``) is refused,
naming the path. The ``tree_sha256`` in ``layer.json`` is the sender's claim: the reader
recomputes it and refuses a layer whose claim is wrong.

Every refusal is ``easyui.errors.Refused`` (exit 5) with one of these codes and the path in
``problems``: ``archive_too_large``, ``layer_too_large``, ``layer_not_archive``,
``layer_path_refused``, ``layer_not_a_file``, ``layer_duplicate``, ``layer_too_many``,
``layer_file_too_large``, ``layer_meta_invalid``, ``layer_tree_mismatch``, ``layer_other_project``.
Paths shown in messages are escaped and shortened: they come from the sender.

The tree hash
-------------
``tree_sha256`` is SHA-256 over the UTF-8 lines ``"<path>\\0<sha256 of the file>\\n"`` for every
file except ``layer.json``, sorted by path. It names a layer whatever the tar's order, times or
owners.

The merge (a live layer and a code deploy)
------------------------------------------
For each path of the union, with ``b`` the hash in the live layer's base, ``l`` in the live layer
and ``r`` in the new repo layer (a missing file is "none"): ``l == r`` take it; ``l == b`` take the
repo's; ``r == b`` take the live one; otherwise a conflict: the live file is kept and the path
reported.

The live rules (on top of everything ``easy-ui validate`` checks)
-----------------------------------------------------------------
A ``.woff2`` font or an SVG picture (by name or by first bytes) must be byte-identical to one the
release already has (``live_new_font``, ``live_new_svg``), and every ``https://`` link in a
dashboard, section or theme file must go to a host the release already links to
(``live_link_host``). Hosts are compared as the browser opens them: lower case, percent-decoded,
international names in their ``xn--`` form, without a trailing dot, without user name or port.

Public API
----------
``SPEC`` (``"easy-ui/layer-v1"``), ``META_FILE`` (``"layer.json"``).
``Limits`` (frozen dataclass of every cap above), ``LIMITS`` (the defaults).
``Layer`` (dataclass): ``files`` ({path: bytes}, without ``layer.json``), ``meta`` (layer.json as
    read), ``project``, ``base_revision`` (int | None), ``tree_sha256`` (recomputed),
    ``archive_sha256``, ``archive_bytes``, ``unpacked_bytes``.
``read_layer(stream, *, limits=LIMITS, project=None) -> Layer``   ``stream`` is a binary file
    object or bytes; with ``project``, a layer of another project is refused.
``write_layer(files, meta, *, limits=LIMITS) -> bytes``   a reproducible archive (sorted, times and
    owners zero) that ``read_layer`` accepts; ``meta`` gives ``project`` and ``base_revision``,
    ``spec`` and ``tree_sha256`` are filled in. Refuses files the reader would refuse.
``read_folder(folder, *, limits=LIMITS) -> Folder``   the layer's files from a folder (a project's
    ``ui/`` or a revision's ``tree/``), never through a link; ``Folder.files``, ``Folder.left_out``
    (top-level entries, hidden files and other names that are not part of a layer).
``check_path(path) -> str``   the kind of a layer path (``"dashboard"``, ``"section"``, ``"theme"``,
    ``"style"``, ``"asset"``); raises ``Refused`` for any other path.
``check_files(files, *, limits=LIMITS) -> None``   the paths, counts and sizes of a layer.
``tree_sha256(files) -> str``   values are file bytes, or already a lowercase SHA-256 hex text.
``merge(base, ours, theirs) -> {"files": {path: value}, "conflicts": [path, ...]}``   ``base`` the
    live layer's base, ``ours`` the live layer, ``theirs`` the new repo layer; values are bytes or
    SHA-256 hex texts (compared by hash; each result value is the chosen side's own value).
``Known`` (frozen dataclass): ``sha256`` (fonts and SVG pictures the release has), ``link_hosts``.
``known_from(*trees) -> Known``   from {path: bytes} trees (the release's repo layer, the apps' files).
``link_hosts(data) -> set[str]``   the hosts of the ``https://`` links a YAML file's texts render.
``normal_host(host) -> str``   a host as compared by the live rules.
``check_live_rules(files, *, known=None) -> list[problem]``   easy-ui problem objects with a
    ``code``; empty when the layer keeps the rules. Without ``known`` no font, SVG or link passes.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import stat
import tarfile
import unicodedata
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import unquote, urlsplit

import yaml

from easyui import compose, css, spec
from easyui import styles as look
from easyui import theme as themes
from easyui.errors import Refused

SPEC = "easy-ui/layer-v1"
META_FILE = "layer.json"
_HEX64_RE = re.compile(r"^[0-9a-f]{64}\Z")
_PROJECT_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}\Z")  # easyui.paths.PROJECT_NAME_RE
_META_KEYS = ("spec", "project", "base_revision", "tree_sha256")
_ASSET_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".svg", ".woff2")
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_PARTS = ("dashboards", "sections", "styles", "assets")


@dataclass(frozen=True)
class Limits:
    compressed_bytes: int = 8 * 1024 * 1024
    unpacked_bytes: int = 32 * 1024 * 1024
    meta_bytes: int = 16_000
    dashboards: int = 100
    dashboard_bytes: int = spec.LIMITS["file_bytes"]
    sections: int = 100
    section_bytes: int = spec.LIMITS["file_bytes"]
    theme_bytes: int = themes.MAX_THEME_BYTES
    styles: int = look.MAX_STYLESHEETS
    style_bytes: int = css.MAX_STYLESHEET_BYTES
    styles_total: int = look.MAX_STYLES_BYTES
    assets: int = look.MAX_ASSETS
    asset_bytes: int = look.MAX_ASSET_BYTES
    assets_total: int = look.MAX_ASSETS_BYTES


LIMITS = Limits()


@dataclass
class Layer:
    files: dict[str, bytes]
    meta: dict[str, Any]
    project: str
    base_revision: int | None
    tree_sha256: str
    archive_sha256: str
    archive_bytes: int
    unpacked_bytes: int


@dataclass
class Folder:
    files: dict[str, bytes] = field(default_factory=dict)
    left_out: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- refusals


def _shown(path: Any) -> str:
    """A path from a sender, safe to show: printable ASCII only (anything else escaped), at most 120 characters."""
    text = path if isinstance(path, str) else repr(path)
    out = "".join(c if " " <= c <= "~" and c != "\\" else c.encode("unicode_escape").decode("ascii") for c in text)
    return out if len(out) <= 120 else out[:117] + "..."


def _refuse(code: str, path: str | None, message: str, hint: str) -> Refused:
    problems = None
    if path is not None:
        problems = [{"file": _shown(path), "line": None, "where": "", "problem": message, "hint": hint,
                     "level": "error"}]
    return Refused(message, code=code, hint=hint, problems=problems)


# ---------------------------------------------------------------- paths


def check_path(path: str) -> str:
    """The kind of a layer path; ``Refused`` (``layer_path_refused``) for anything a layer may not hold."""
    shown = _shown(path)
    if not isinstance(path, str) or not path or len(path) > 300:
        raise _refuse("layer_path_refused", str(path), f'"{shown}" is not a usable file name.',
                      "Keep only dashboards/, sections/, styles/, assets/ and theme.yaml.")
    if path.startswith("/") or "\\" in path or "\x00" in path or path.startswith("~"):
        raise _refuse("layer_path_refused", path, f'"{shown}" is an absolute or unusual path, which a layer '
                      "may not hold.", "Use paths inside the layer, such as dashboards/overview.yaml.")
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise _refuse("layer_path_refused", path, f'"{shown}" points outside the layer or has an empty part.',
                      "Use plain paths inside the layer, such as dashboards/overview.yaml.")
    if any(p.startswith(".") for p in parts):
        raise _refuse("layer_path_refused", path, f'"{shown}" is a hidden file, which a layer may not hold.',
                      "Remove it from the layer.")
    head, name = parts[0], parts[-1]
    if len(parts) == 1 and path == themes.THEME_FILE:
        return "theme"
    if head == "dashboards" and len(parts) == 2 and name.endswith(".yaml") and spec.SLUG_RE.match(name[:-5]):
        return "dashboard"
    if head == "sections" and len(parts) == 2 and name.endswith(".yaml") \
            and compose.OVERRIDE_RE.match(name[:-5]):
        return "section"
    if head == "styles" and len(parts) == 2 and look.STYLESHEET_RE.match(name):
        return "style"
    if head == "assets" and 2 <= len(parts) <= look.MAX_ASSET_DEPTH + 1 \
            and all(look.ASSET_SEGMENT_RE.match(p) for p in parts[1:]) \
            and name.lower().endswith(_ASSET_SUFFIXES):
        return "asset"
    raise _refuse("layer_path_refused", path, f'"{shown}" is not part of a dashboards layer, so it is refused.',
                  "A layer holds only dashboards/<name>.yaml, sections/<app>.<dashboard>.yaml, theme.yaml, "
                  "styles/<name>.css and assets/ (png, jpg, webp, svg, woff2); leave out fixtures, data, "
                  "settings and notes.")


class _Tally:
    """Counts and sizes of one layer as its files arrive, refusing at the first file past a limit."""

    def __init__(self, limits: Limits) -> None:
        self.limits = limits
        self.count: dict[str, int] = {}
        self.total: dict[str, int] = {}
        self.seen: dict[str, str] = {}  # lower-case path -> path
        self.folders: set[str] = set()  # lower-case folder paths

    def add(self, path: str, size: int) -> str:
        kind = check_path(path)
        lim = self.limits
        low = path.lower()
        if low in self.seen or low in self.folders:
            raise _refuse("layer_duplicate", path, f'"{_shown(path)}" is in the layer twice (or once more under '
                          "another case, or as a file and a folder).", "Keep one file under each name.")
        parents = ["/".join(low.split("/")[:i]) for i in range(1, low.count("/") + 1)]
        if any(p in self.seen for p in parents):
            raise _refuse("layer_duplicate", path, f'"{_shown(path)}" is inside a name the layer already holds as '
                          "a file.", "Keep one file under each name.")
        caps = {
            "dashboard": (lim.dashboards, lim.dashboard_bytes, None, "dashboard files"),
            "section": (lim.sections, lim.section_bytes, None, "sections files"),
            "theme": (1, lim.theme_bytes, None, "theme files"),
            "style": (lim.styles, lim.style_bytes, lim.styles_total, "stylesheets"),
            "asset": (lim.assets, lim.asset_bytes, lim.assets_total, "fonts and pictures"),
        }
        most, each, together, what = caps[kind]
        n = self.count.get(kind, 0) + 1
        if n > most:
            raise _refuse("layer_too_many", path, f"The layer holds more than {most} {what}.",
                          f"Keep at most {most} {what} in a layer.")
        if size > each:
            raise _refuse("layer_file_too_large", path, f'"{_shown(path)}" is {size:,} bytes, more than the '
                          f"{each:,} bytes a layer accepts for one of its {what}.", "Make it smaller.")
        t = self.total.get(kind, 0) + size
        if together is not None and t > together:
            raise _refuse("layer_too_large", path, f"The {what} of the layer are more than {together:,} bytes "
                          "together.", "Make them smaller or use fewer.")
        all_files = sum(self.total.values()) + size
        if all_files > lim.unpacked_bytes:
            raise _refuse("layer_too_large", path, f"The layer's files are more than {lim.unpacked_bytes:,} bytes "
                          "together.", "Make the layer smaller.")
        self.count[kind] = n
        self.total[kind] = t
        self.seen[low] = path
        self.folders.update(parents)
        return kind


def check_files(files: Mapping[str, Any], *, limits: Limits = LIMITS) -> None:
    """The paths, counts and sizes of a layer's files (``layer.json`` is not one of them)."""
    tally = _Tally(limits)
    for path in sorted(files):
        data = files[path]
        if not isinstance(data, bytes | bytearray):
            raise TypeError(f"layer file {path!r} must be bytes")
        tally.add(path, len(data))


# ---------------------------------------------------------------- the tree hash


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_of(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes | bytearray | memoryview):
        return _sha(bytes(value))
    if isinstance(value, str) and _HEX64_RE.match(value):
        return value
    raise TypeError("a layer file is its bytes or its lowercase SHA-256 hex text")


def tree_sha256(files: Mapping[str, Any]) -> str:
    """SHA-256 over ``"<path>\\0<sha256>\\n"`` for every file but ``layer.json``, sorted by path."""
    h = hashlib.sha256()
    for path in sorted(p for p in files if p != META_FILE):
        h.update(f"{path}\0{_hash_of(files[path])}\n".encode())
    return h.hexdigest()


# ---------------------------------------------------------------- the archive


class _TooBig(Exception):
    pass


class _CappedReader(io.RawIOBase):
    """Reads the decompressed archive, stopping once more than ``cap`` bytes came out (a gzip bomb)."""

    def __init__(self, inner: BinaryIO, cap: int) -> None:
        self.inner = inner
        self.cap = cap
        self.seen = 0

    def readable(self) -> bool:
        return True

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = 65536
        data = self.inner.read(min(n, self.cap - self.seen + 1))
        self.seen += len(data)
        if self.seen > self.cap:
            raise _TooBig
        return data

    def readinto(self, b: Any) -> int:
        data = self.read(len(b))
        b[: len(data)] = data
        return len(data)


def _read_all(stream: Any, cap: int) -> bytes:
    if isinstance(stream, bytes | bytearray | memoryview):
        data = bytes(stream)
    else:
        chunks, total = [], 0
        while True:
            chunk = stream.read(min(65536, cap + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > cap:
                break
        data = b"".join(chunks)
    if len(data) > cap:
        raise _refuse("archive_too_large", None, f"The layer archive is more than {cap:,} bytes.",
                      "Make the layer smaller: fewer or smaller pictures.")
    return data


def _not_archive() -> Refused:
    return _refuse("layer_not_archive", None, "This is not a dashboards layer archive (a gzip tar).",
                   "Make it with mes dashboards push, or easy-ui's write_layer.")


def _bad_meta(why: str) -> Refused:
    return _refuse("layer_meta_invalid", META_FILE, f"The layer's layer.json {why}.",
                   'It must be {"spec": "easy-ui/layer-v1", "project": "<project>", "base_revision": <n> | null, '
                   '"tree_sha256": "<hex>"}.')


def _check_meta(raw: bytes) -> dict[str, Any]:
    try:
        meta = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise _bad_meta("is not JSON") from None
    if not isinstance(meta, dict):
        raise _bad_meta("is not a JSON object")
    if sorted(meta) != sorted(_META_KEYS):
        raise _bad_meta("has other keys than spec, project, base_revision and tree_sha256")
    if meta["spec"] != SPEC:
        raise _bad_meta(f'is not "{SPEC}"')
    if not isinstance(meta["project"], str) or not _PROJECT_RE.match(meta["project"]):
        raise _bad_meta("does not name a project")
    base = meta["base_revision"]
    if base is not None and (isinstance(base, bool) or not isinstance(base, int) or not 1 <= base <= 10**9):
        raise _bad_meta("has a base_revision that is not a revision number or null")
    if not isinstance(meta["tree_sha256"], str) or not _HEX64_RE.match(meta["tree_sha256"]):
        raise _bad_meta("has a tree_sha256 that is not a lowercase SHA-256")
    return meta


def read_layer(stream: Any, *, limits: Limits = LIMITS, project: str | None = None) -> Layer:
    """Read and check an ``easy-ui/layer-v1`` archive; ``Refused`` (exit 5) naming the path when it is not one."""
    raw = _read_all(stream, limits.compressed_bytes)
    archive_sha = _sha(raw)
    capped = _CappedReader(gzip.GzipFile(fileobj=io.BytesIO(raw), mode="rb"), limits.unpacked_bytes)
    files: dict[str, bytes] = {}
    meta_raw: bytes | None = None
    tally = _Tally(limits)
    try:
        with tarfile.open(fileobj=capped, mode="r|") as tar:
            for member in tar:
                name = member.name
                if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or member.sparse is not None:
                    raise _refuse("layer_not_a_file", name, f'"{_shown(name)}" is a link, a folder or a special file; '
                                  "a layer holds plain files only.", "Put the real files in the layer.")
                if name == META_FILE:
                    if meta_raw is not None:
                        raise _refuse("layer_duplicate", name, "The layer holds layer.json twice.",
                                      "Keep one layer.json.")
                    if member.size > limits.meta_bytes:
                        raise _bad_meta(f"is more than {limits.meta_bytes:,} bytes")
                    meta_raw = _member_bytes(tar, member)
                    continue
                tally.add(name, member.size)  # the size from the header, before anything is read
                files[name] = _member_bytes(tar, member)
    except _TooBig:
        raise _refuse("layer_too_large", None, f"The layer unpacks to more than {limits.unpacked_bytes:,} bytes.",
                      "Make the layer smaller.") from None
    except Refused:
        raise
    except (tarfile.TarError, EOFError, OSError, zlib.error, ValueError, UnicodeError):
        raise _not_archive() from None
    if meta_raw is None:
        raise _bad_meta("is missing")
    meta = _check_meta(meta_raw)
    tree = tree_sha256(files)
    if meta["tree_sha256"] != tree:
        raise _refuse("layer_tree_mismatch", META_FILE, "The layer's files do not match the tree_sha256 its "
                      "layer.json claims (the archive was changed or damaged on the way).",
                      "Make the archive again from the layer's folder.")
    if project is not None and meta["project"] != project:
        raise _refuse("layer_other_project", META_FILE, f'This layer is for the project "{meta["project"]}", '
                      f'not "{project}".', "Push the layer of this project.")
    return Layer(files=files, meta=meta, project=meta["project"], base_revision=meta["base_revision"],
                 tree_sha256=tree, archive_sha256=archive_sha, archive_bytes=len(raw), unpacked_bytes=capped.seen)


def _member_bytes(tar: tarfile.TarFile, member: tarfile.TarInfo) -> bytes:
    f = tar.extractfile(member)
    if f is None:  # pragma: no cover - only regular files get here
        raise _not_archive()
    data = f.read(member.size + 1)
    if len(data) != member.size:
        raise _not_archive()
    return data


def write_layer(files: Mapping[str, bytes], meta: Mapping[str, Any], *, limits: Limits = LIMITS) -> bytes:
    """A reproducible ``easy-ui/layer-v1`` archive of ``files``; ``meta`` gives ``project`` and ``base_revision``."""
    files = {p: bytes(d) for p, d in files.items() if p != META_FILE}
    check_files(files, limits=limits)
    full = {"spec": SPEC, "project": meta.get("project"), "base_revision": meta.get("base_revision"),
            "tree_sha256": tree_sha256(files)}
    meta_bytes = json.dumps(full, sort_keys=True, separators=(",", ":")).encode()
    _check_meta(meta_bytes)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path, data in [(META_FILE, meta_bytes), *sorted(files.items())]:
            info = tarfile.TarInfo(path)
            info.size = len(data)
            info.mode = 0o644
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            tar.addfile(info, io.BytesIO(data))
    out = gzip.compress(buf.getvalue(), compresslevel=9, mtime=0)
    if len(out) > limits.compressed_bytes:
        raise _refuse("archive_too_large", None, f"The layer archive would be more than {limits.compressed_bytes:,} "
                      "bytes.", "Make the layer smaller: fewer or smaller pictures.")
    return out


# ---------------------------------------------------------------- a layer folder


def read_folder(folder: str | Path, *, limits: Limits = LIMITS) -> Folder:
    """The layer's files in ``folder`` (a project's ``ui/``, a revision's ``tree/``), never through a link.

    Only the parts of a layer are read; anything else at the top, hidden files, and names a layer cannot hold
    are listed in ``left_out``. A link, or anything that is not a plain file or folder, inside a part is
    refused (``layer_not_a_file``), as are the limits a layer keeps.
    """
    out = Folder()
    tally = _Tally(limits)
    try:
        top = os.open(folder, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC)
    except FileNotFoundError:
        return out
    except OSError:
        raise _refuse("layer_not_a_file", str(Path(folder).name), "The layer folder is a link or not a folder.",
                      "Use a real folder.") from None
    try:
        for name in _names(top):
            if name in _PARTS:
                _walk(top, name, name, out, tally, limits)
            elif name == themes.THEME_FILE:
                _take(top, name, name, out, tally)
            else:
                out.left_out.append(name)
    finally:
        os.close(top)
    out.left_out.sort()
    return out


def _names(fd: int) -> list[str]:
    with os.scandir(fd) as it:
        return sorted(e.name for e in it)


def _walk(parent: int, name: str, rel: str, out: Folder, tally: _Tally, limits: Limits) -> None:
    try:
        st = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(st.st_mode):
        raise _refuse("layer_not_a_file", rel, f'"{_shown(rel)}" is a link or not a folder.',
                      "Make it a real folder.")
    fd = os.open(name, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC, dir_fd=parent)
    try:
        for child in _names(fd):
            path = f"{rel}/{child}"
            if child.startswith("."):
                out.left_out.append(path)
                continue
            cst = os.stat(child, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISDIR(cst.st_mode) and rel.split("/")[0] == "assets" \
                    and path.count("/") < look.MAX_ASSET_DEPTH:
                _walk(fd, child, path, out, tally, limits)
            elif stat.S_ISREG(cst.st_mode):
                try:
                    check_path(path)
                except Refused:
                    out.left_out.append(path)
                    continue
                _take(fd, child, path, out, tally)
            elif stat.S_ISDIR(cst.st_mode):
                out.left_out.append(path)
            else:
                raise _refuse("layer_not_a_file", path, f'"{_shown(path)}" is a link or a special file; a layer '
                              "holds plain files only.", "Put the real file there.")
    finally:
        os.close(fd)


def _take(dir_fd: int, name: str, path: str, out: Folder, tally: _Tally) -> None:
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | _O_NOFOLLOW | _O_CLOEXEC, dir_fd=dir_fd)
    except OSError:
        raise _refuse("layer_not_a_file", path, f'"{_shown(path)}" is a link or could not be opened.',
                      "Put the real file there.") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise _refuse("layer_not_a_file", path, f'"{_shown(path)}" is not a plain file.',
                          "Put the real file there.")
        tally.add(path, st.st_size)  # the size before the file is read
        chunks, total = [], 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > st.st_size:
                raise _refuse("layer_file_too_large", path, f'"{_shown(path)}" grew while it was read.',
                              "Try again when nothing is writing to the folder.")
        out.files[path] = b"".join(chunks)
    finally:
        os.close(fd)


# ---------------------------------------------------------------- the merge


def merge(base: Mapping[str, Any], ours: Mapping[str, Any], theirs: Mapping[str, Any]) -> dict[str, Any]:
    """Three-way merge of the live layer (``ours``) and the new repo layer (``theirs``) from the live layer's base.

    Per path: the same on both sides, take it; the live side unchanged from the base, take the repo's; the repo side
    unchanged from the base, take the live one; else a conflict, which keeps the live side (also when that side
    removed the file) and is listed in ``conflicts``.
    """
    files: dict[str, Any] = {}
    conflicts: list[str] = []
    for path in sorted((set(base) | set(ours) | set(theirs)) - {META_FILE}):
        b, l, r = _hash_of(base.get(path)), _hash_of(ours.get(path)), _hash_of(theirs.get(path))
        if l == r or r == b:
            side = ours
        elif l == b:
            side = theirs
        else:
            side = ours
            conflicts.append(path)
        if side.get(path) is not None:
            files[path] = side[path]
    return {"files": files, "conflicts": conflicts}


# ---------------------------------------------------------------- the live rules


@dataclass(frozen=True)
class Known:
    sha256: frozenset[str] = frozenset()
    link_hosts: frozenset[str] = frozenset()


_DOTS_RE = re.compile("[.。．｡]")


def normal_host(host: str) -> str:
    """A host as the live rules compare it: percent-decoded, lower case, ``xn--`` labels, no trailing dot."""
    text = unicodedata.normalize("NFKC", unquote(host, errors="surrogateescape")).lower()
    labels = _DOTS_RE.split(text)
    while labels and labels[-1] == "":
        labels.pop()
    out = []
    for label in labels:
        if label.isascii():
            out.append(label)
            continue
        try:
            out.append("xn--" + label.encode("punycode").decode("ascii"))
        except UnicodeError:
            out.append(label.encode("unicode_escape").decode("ascii"))
    return ".".join(out)


def _href_host(href: str) -> str:
    try:
        netloc = urlsplit(href).netloc
    except ValueError:
        return ""
    host = netloc.rpartition("@")[2]
    if host.startswith("["):
        host = host.split("]")[0] + "]"
    elif ":" in host:
        host = host.split(":")[0]
    return normal_host(host)


def _anchors(node: Any, out: list[str]) -> None:
    if isinstance(node, dict):
        if node.get("t") == "a" and isinstance(node.get("href"), str):
            out.append(node["href"])
        for v in node.values():
            _anchors(v, out)
    elif isinstance(node, list):
        for v in node:
            _anchors(v, out)


def _scalars(text: str) -> list[str]:
    """Every scalar text of a YAML file (keys too), with escapes resolved; the raw text when it does not parse."""
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except (yaml.YAMLError, RecursionError, ValueError):
        return [text]
    found: list[str] = []
    seen: set[int] = set()
    todo = [root] if root is not None else []
    while todo:
        n = todo.pop()
        if id(n) in seen:
            continue
        seen.add(id(n))
        if isinstance(n, yaml.ScalarNode):
            found.append(str(n.value))
        elif isinstance(n, yaml.SequenceNode):
            todo.extend(n.value)
        elif isinstance(n, yaml.MappingNode):
            for k, v in n.value:
                todo.extend((k, v))
    return found


def link_hosts(data: bytes) -> set[str]:
    """The hosts of the ``https://`` links that the texts of a YAML file render (as ``normal_host`` gives them)."""
    text = data.decode("utf-8", errors="replace")
    hosts: set[str] = set()
    for s in _scalars(text):
        if "https:" not in s.lower() or len(s) > spec.LIMITS["markdown_length"]:
            continue  # no link; or longer than any text easy-ui renders
        hrefs: list[str] = []
        _anchors(spec.parse_markdown(s)[0], hrefs)
        hosts.update(_href_host(h) for h in hrefs)
    return hosts


def _font_or_svg(path: str, data: bytes) -> str | None:
    """The word "font" or "svg" for a font or an SVG picture, by its name or its first bytes; None for anything else.

    Dashboard, sections, theme and stylesheet files are text the other rules check, never a font or a picture.
    """
    low = path.lower()
    if low.endswith((".yaml", ".yml", ".css", ".json")):
        return None
    head = data[:512].lstrip(b"\xef\xbb\xbf").lstrip()
    if low.endswith((".woff2", ".woff", ".ttf", ".otf")) or head[:4] in (b"wOF2", b"wOFF", b"OTTO", b"\x00\x01\x00\x00"):
        return "font"
    if low.endswith(".svg") or head.startswith((b"<svg", b"<?xml", b"<!--")) or b"<svg" in head.lower():
        return "svg"
    return None


def known_from(*trees: Mapping[str, bytes]) -> Known:
    """What a release already has: its fonts' and SVG pictures' hashes, and the hosts its texts link to."""
    shas: set[str] = set()
    hosts: set[str] = set()
    for tree in trees:
        for path, data in tree.items():
            if _font_or_svg(path, data):
                shas.add(_sha(data))
            if path.lower().endswith((".yaml", ".yml")):
                hosts |= link_hosts(data)
    return Known(sha256=frozenset(shas), link_hosts=frozenset(hosts))


def _rule(code: str, path: str, message: str, hint: str) -> dict[str, Any]:
    return {"file": _shown(path), "line": None, "where": "", "problem": message, "hint": hint, "level": "error",
            "code": code}


def check_live_rules(files: Mapping[str, bytes], *, known: Known | None = None) -> list[dict[str, Any]]:
    """The problems of a live layer under the live rules: new fonts, new SVG pictures, links to new hosts."""
    known = known or Known()
    allowed_hosts = {normal_host(h) for h in known.link_hosts}
    problems: list[dict[str, Any]] = []
    for path in sorted(files):
        if path == META_FILE:
            continue
        data = files[path]
        what = _font_or_svg(path, data)
        if what and _sha(data) not in known.sha256:
            if what == "font":
                problems.append(_rule("live_new_font", path, f'"{_shown(path)}" is a font the release does not have; '
                                      "a live edit may only use fonts the release already has.",
                                      "Use a font of the release, or add the font to the repo and deploy it."))
            else:
                problems.append(_rule("live_new_svg", path, f'"{_shown(path)}" is an SVG picture the release does not '
                                      "have; a live edit may only use SVG pictures the release already has.",
                                      "Use a .png or .webp picture, or add the SVG to the repo and deploy it."))
        if path.lower().endswith(".yaml"):
            for host in sorted(link_hosts(data) - allowed_hosts):
                problems.append(_rule("live_link_host", path, f'"{_shown(path)}" links to {_shown(host) or "an address"}'
                                      ", a host the release's dashboards do not link to.",
                                      "Link only to hosts the dashboards already link to, or add the link in the repo "
                                      "and deploy it."))
    return problems
