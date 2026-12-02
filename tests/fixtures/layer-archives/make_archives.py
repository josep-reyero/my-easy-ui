"""Make the shared layer archives: one good ``easy-ui/layer-v1`` archive and the hostile ones.

Run from anywhere with any Python 3.12+ (standard library only, so my-easy-software can run it
too)::

    python tests/fixtures/layer-archives/make_archives.py

It rewrites every ``*.tar.gz`` here and ``manifest.json``, which says for each archive what a
reader must do: ``"expect": "ok"`` (with the layer's ``tree_sha256`` and files) or
``"expect": "refused"`` with the exit code, the error ``code`` and the ``path`` it names (null
when the refusal is about the whole archive). Everything in them is made up.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = "demo"
OVERVIEW = b"""spec: easy-ui/v1
title: Overview
queries:
  days: {sql: "SELECT day, steps FROM days ORDER BY day"}
layout:
  - [{type: text, body: "Made-up numbers. [About](https://example.org/about)"}]
  - [{type: line, query: days, x: day, y: steps, title: Steps}]
"""
THEME = b"colors:\n  accent: '#2f6f5e'\n"
STYLE = b".eui-dashboard-title { letter-spacing: 0.01em; }\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


def tree_sha256(files: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for path in sorted(files):
        h.update(f"{path}\0{hashlib.sha256(files[path]).hexdigest()}\n".encode())
    return h.hexdigest()


def meta_bytes(files: dict[str, bytes], **over: object) -> bytes:
    meta = {"spec": "easy-ui/layer-v1", "project": PROJECT, "base_revision": None, "tree_sha256": tree_sha256(files)}
    meta.update(over)
    return json.dumps(meta, sort_keys=True, separators=(",", ":")).encode()


def info(name: str, size: int = 0, kind: bytes = tarfile.REGTYPE, linkname: str = "") -> tarfile.TarInfo:
    ti = tarfile.TarInfo(name)
    ti.size = size
    ti.type = kind
    ti.linkname = linkname
    ti.mode = 0o644
    ti.mtime = 0
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = ""
    return ti


def tar(entries: list[tuple[tarfile.TarInfo, bytes | None]], *, fmt: int = tarfile.PAX_FORMAT) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=fmt) as t:
        for ti, data in entries:
            t.addfile(ti, io.BytesIO(data) if data is not None else None)
    return buf.getvalue()


def gz(data: bytes) -> bytes:
    return gzip.compress(data, compresslevel=9, mtime=0)


def layer(files: dict[str, bytes], extra: list[tuple[tarfile.TarInfo, bytes | None]] = (), *,
          meta: bytes | None = None) -> bytes:
    """A gzip tar of layer.json (for ``files``), then ``files``, then ``extra``."""
    entries = [] if meta == b"" else [(info("layer.json", len(meta or meta_bytes(files))), meta or meta_bytes(files))]
    entries += [(info(p, len(d)), d) for p, d in sorted(files.items())]
    return gz(tar(entries + list(extra)))


GOOD = {
    "dashboards/overview.yaml": OVERVIEW,
    "theme.yaml": THEME,
    "styles/10-title.css": STYLE,
    "assets/pictures/logo.png": PNG,
}
BASE = {"dashboards/overview.yaml": OVERVIEW}


def oversize_header() -> bytes:
    """A stylesheet whose header says 300,000 bytes, but whose data never comes: refused before it is read."""
    first = io.BytesIO()
    with tarfile.open(fileobj=first, mode="w", format=tarfile.PAX_FORMAT) as t:
        t.addfile(info("layer.json", len(meta_bytes(BASE))), io.BytesIO(meta_bytes(BASE)))
        t.addfile(info("dashboards/overview.yaml", len(OVERVIEW)), io.BytesIO(OVERVIEW))
        offset = t.offset
    big = info("styles/big.css", 300_000).tobuf(tarfile.PAX_FORMAT, "utf-8", "surrogateescape")
    return gz(first.getvalue()[:offset] + big + b"/* only the start */\n")


def pax_bomb() -> bytes:
    """A pax header that says it is 40 MiB long, all zeros: the reader stops at the unpacked cap."""
    hdr = info("././@PaxHeader", 40 * 1024 * 1024, tarfile.XHDTYPE).tobuf(tarfile.USTAR_FORMAT, "utf-8", "strict")
    return gz(hdr + b"\x00" * (40 * 1024 * 1024))


def gzip_bomb() -> bytes:
    """200 files of 250,000 bytes each (50 MB unpacked, a few KB packed): more than 32 MiB together."""
    files = {f"dashboards/d{i:03}.yaml": b"#" * 250_000 for i in range(100)}
    files |= {f"sections/demo-app.d{i:03}.yaml": b"#" * 250_000 for i in range(100)}
    return layer(files)


CASES: list[tuple[str, bytes, dict[str, object]]] = [
    ("good.tar.gz", layer(GOOD), {"expect": "ok", "tree_sha256": tree_sha256(GOOD), "files": sorted(GOOD),
                                  "why": "a layer with a dashboard, a theme, a stylesheet and a picture"}),
    ("symlink.tar.gz", layer(BASE, [(info("dashboards/passwd.yaml", 0, tarfile.SYMTYPE, "../../../../etc/passwd"), None)]),
     {"code": "layer_not_a_file", "path": "dashboards/passwd.yaml", "why": "a link to a file outside the layer"}),
    ("hardlink.tar.gz", layer(BASE, [(info("dashboards/copy.yaml", 0, tarfile.LNKTYPE, "dashboards/overview.yaml"), None)]),
     {"code": "layer_not_a_file", "path": "dashboards/copy.yaml", "why": "a hard link"}),
    ("device.tar.gz", layer(BASE, [(info("assets/dev.png", 0, tarfile.CHRTYPE), None)]),
     {"code": "layer_not_a_file", "path": "assets/dev.png", "why": "a character device"}),
    ("fifo.tar.gz", layer(BASE, [(info("assets/pipe.png", 0, tarfile.FIFOTYPE), None)]),
     {"code": "layer_not_a_file", "path": "assets/pipe.png", "why": "a named pipe"}),
    ("folder-entry.tar.gz", layer(BASE, [(info("assets/pictures", 0, tarfile.DIRTYPE), None)]),
     {"code": "layer_not_a_file", "path": "assets/pictures", "why": "a folder entry (a layer holds plain files only)"}),
    ("dotdot.tar.gz", layer(BASE, [(info("dashboards/../../outside.yaml", 3), b"x\n\n")]),
     {"code": "layer_path_refused", "path": "dashboards/../../outside.yaml", "why": "a path climbing out with .."}),
    ("absolute.tar.gz", layer(BASE, [(info("/tmp/outside.yaml", 3), b"x\n\n")]),
     {"code": "layer_path_refused", "path": "/tmp/outside.yaml", "why": "an absolute path"}),
    ("dot-slash.tar.gz", layer(BASE, [(info("./theme.yaml", len(THEME)), THEME)]),
     {"code": "layer_path_refused", "path": "./theme.yaml", "why": "a path that is not written plainly"}),
    ("backslash.tar.gz", layer(BASE, [(info("dashboards\\..\\outside.yaml", 3), b"x\n\n")]),
     {"code": "layer_path_refused", "path": "dashboards\\..\\outside.yaml", "why": "a path with backslashes"}),
    ("duplicate.tar.gz", layer(BASE, [(info("dashboards/overview.yaml", 3), b"x\n\n")]),
     {"code": "layer_duplicate", "path": "dashboards/overview.yaml", "why": "the same file twice"}),
    ("duplicate-case.tar.gz", layer(BASE, [(info("assets/Logo.png", len(PNG)), PNG), (info("assets/logo.png", len(PNG)), PNG)]),
     {"code": "layer_duplicate", "path": "assets/logo.png", "why": "two files whose names differ only in case"}),
    ("file-and-folder.tar.gz", layer(BASE, [(info("assets/a.png", len(PNG)), PNG), (info("assets/a.png/b.png", len(PNG)), PNG)]),
     {"code": "layer_duplicate", "path": "assets/a.png/b.png", "why": "a file and a folder with the same name"}),
    ("oversize-header.tar.gz", oversize_header(),
     {"code": "layer_file_too_large", "path": "styles/big.css", "why": "a file larger than its limit, refused from its header before it is read"}),
    ("too-many-files.tar.gz", layer(BASE, [(info(f"assets/p{i:02}.png", len(PNG)), PNG) for i in range(61)]),
     {"code": "layer_too_many", "path": "assets/p60.png", "why": "61 pictures, more than the 60 a layer holds"}),
    ("gzip-bomb.tar.gz", gzip_bomb(),
     {"code": "layer_too_large", "path": None, "why": "files that unpack to more than 32 MiB together"}),
    ("pax-bomb.tar.gz", pax_bomb(),
     {"code": "layer_too_large", "path": None, "why": "a tar header that unpacks to more than 32 MiB"}),
    ("fixtures.tar.gz", layer(BASE, [(info("fixtures/sleep.json", 3), b"[]\n")]),
     {"code": "layer_path_refused", "path": "fixtures/sleep.json", "why": "test fixtures"}),
    ("readme.tar.gz", layer(BASE, [(info("README.md", 3), b"# \n")]),
     {"code": "layer_path_refused", "path": "README.md", "why": "a file that is not part of a layer"}),
    ("sqlite.tar.gz", layer(BASE, [(info("data/bundle.sqlite", 16), b"SQLite format 3\x00")]),
     {"code": "layer_path_refused", "path": "data/bundle.sqlite", "why": "a database"}),
    ("settings.tar.gz", layer(BASE, [(info("settings.yaml", 3), b"a:\n")]),
     {"code": "layer_path_refused", "path": "settings.yaml", "why": "a settings file"}),
    ("hidden.tar.gz", layer(BASE, [(info("dashboards/.overview.yaml", 3), b"x\n\n")]),
     {"code": "layer_path_refused", "path": "dashboards/.overview.yaml", "why": "a hidden file"}),
    ("asset-type.tar.gz", layer(BASE, [(info("assets/anim.gif", 6), b"GIF89a")]),
     {"code": "layer_path_refused", "path": "assets/anim.gif", "why": "a kind of picture easy-ui does not serve"}),
    ("asset-depth.tar.gz", layer(BASE, [(info("assets/a/b/c/x.png", len(PNG)), PNG)]),
     {"code": "layer_path_refused", "path": "assets/a/b/c/x.png", "why": "a picture nested too deep"}),
    ("no-meta.tar.gz", layer(BASE, meta=b""),
     {"code": "layer_meta_invalid", "path": "layer.json", "why": "no layer.json"}),
    ("bad-meta.tar.gz", layer(BASE, meta=meta_bytes(BASE, spec="easy-ui/layer-v2")),
     {"code": "layer_meta_invalid", "path": "layer.json", "why": "layer.json of another kind"}),
    ("tree-mismatch.tar.gz", layer(BASE, meta=meta_bytes(GOOD)),
     {"code": "layer_tree_mismatch", "path": "layer.json", "why": "files that do not match the tree_sha256 claimed"}),
    ("not-gzip.tar.gz", tar([(info("layer.json", len(meta_bytes(BASE))), meta_bytes(BASE))]),
     {"code": "layer_not_archive", "path": None, "why": "a tar that is not gzip compressed"}),
]


def main() -> None:
    manifest = {"spec": "easy-ui/layer-archives-v1", "project": PROJECT, "archives": []}
    for name, data, about in CASES:
        (HERE / name).write_bytes(data)
        entry = {"file": name, **about}
        if about.get("expect") != "ok":
            entry = {"file": name, "expect": "refused", "exit": 5, **about}
        manifest["archives"].append(entry)
    (HERE / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
