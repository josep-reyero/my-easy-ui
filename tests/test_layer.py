"""The dashboards layer: the easy-ui/layer-v1 archive, the tree hash, the three-way merge and the live rules.

The hostile archives live in tests/fixtures/layer-archives/ (made by make_archives.py there, and shared with
my-easy-software, whose client reads pulled layers with its own copy of the reader). All data here is made up.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import itertools
import json
import os
import tarfile
from pathlib import Path

import pytest

from easyui import layer
from easyui.errors import ExitCode, Refused

FIXTURES = Path(__file__).parent / "fixtures" / "layer-archives"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
WOFF2 = b"wOF2\x00\x01\x00\x00" + b"\x00" * 24
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4"><rect width="4" height="4"/></svg>'
OVERVIEW = b"spec: easy-ui/v1\ntitle: Overview\n"
FILES = {
    "dashboards/overview.yaml": OVERVIEW,
    "sections/demo-app.overview.yaml": b"spec: easy-ui/sections-v1\nsections: []\n",
    "theme.yaml": b"colors:\n  accent: '#2f6f5e'\n",
    "styles/10-a.css": b".eui-title { color: red; }\n",
    "assets/logo.png": PNG,
    "assets/fonts/body.woff2": WOFF2,
    "assets/a/b/mark.svg": SVG,
}
META = {"project": "demo", "base_revision": 6}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def refused(fn, *args, **kwargs) -> Refused:
    with pytest.raises(Refused) as e:
        fn(*args, **kwargs)
    assert e.value.exit_code == ExitCode.REFUSED == 5
    return e.value


def ti(name: str, size: int, *, mtime: int = 0, uid: int = 0, kind: bytes = tarfile.REGTYPE) -> tarfile.TarInfo:
    t = tarfile.TarInfo(name)
    t.size, t.mtime, t.uid, t.gid, t.type = size, mtime, uid, uid, kind
    return t


def hand_tar(entries, *, fmt=tarfile.PAX_FORMAT, compress=True) -> bytes:
    """A tar made by hand (not by write_layer): ``entries`` are (TarInfo, bytes | None)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=fmt) as t:
        for info, data in entries:
            t.addfile(info, io.BytesIO(data) if data is not None else None)
    return gzip.compress(buf.getvalue(), mtime=0) if compress else buf.getvalue()


def meta_for(files, **over) -> bytes:
    m = {"spec": "easy-ui/layer-v1", "project": "demo", "base_revision": None, "tree_sha256": layer.tree_sha256(files)}
    m.update(over)
    return json.dumps(m).encode()


def hand_layer(files, extra=(), *, meta: bytes | None = None, mtime=0, uid=0, reverse=False) -> bytes:
    m = meta if meta is not None else meta_for(files)
    entries = [(ti(p, len(d), mtime=mtime, uid=uid), d) for p, d in sorted(files.items(), reverse=reverse)]
    return hand_tar([(ti("layer.json", len(m), mtime=mtime, uid=uid), m), *entries, *extra])


# ---------------------------------------------------------------- the shared hostile archives


def test_the_manifest_lists_every_archive_and_only_those():
    on_disk = sorted(p.name for p in FIXTURES.glob("*.tar.gz"))
    assert on_disk == sorted(a["file"] for a in MANIFEST["archives"])
    assert MANIFEST["spec"] == "easy-ui/layer-archives-v1"
    kinds = {a["code"] for a in MANIFEST["archives"] if a["expect"] == "refused"}
    assert {"layer_not_a_file", "layer_path_refused", "layer_duplicate", "layer_file_too_large", "layer_too_many",
            "layer_too_large", "layer_meta_invalid", "layer_tree_mismatch", "layer_not_archive"} <= kinds


@pytest.mark.parametrize("case", MANIFEST["archives"], ids=lambda a: a["file"])
def test_the_shared_archives(case):
    data = (FIXTURES / case["file"]).read_bytes()
    if case["expect"] == "ok":
        got = layer.read_layer(data)
        assert got.tree_sha256 == case["tree_sha256"]
        assert sorted(got.files) == case["files"]
        assert got.project == MANIFEST["project"]
        return
    err = refused(layer.read_layer, data)
    assert err.exit_code == case["exit"]
    assert err.code == case["code"], err.message
    if case["path"] is None:
        assert not err.problems
    else:
        assert err.problems[0]["file"] == layer._shown(case["path"])
        assert err.problems[0]["level"] == "error"
    assert err.to_dict()["error"]["hint"]


def test_a_symlink_is_refused_before_anything_is_written_or_followed(tmp_path, monkeypatch):
    # the reader writes nothing: the folder it runs in stays empty whatever the archive holds
    monkeypatch.chdir(tmp_path)
    refused(layer.read_layer, (FIXTURES / "symlink.tar.gz").read_bytes())
    refused(layer.read_layer, (FIXTURES / "dotdot.tar.gz").read_bytes())
    assert list(tmp_path.iterdir()) == []


def test_an_oversized_file_is_refused_from_its_header_before_it_is_read():
    # the archive holds only the first bytes of the 300,000 its header claims: a reader that read first would
    # fail on the truncated data (layer_not_archive) instead of naming the file that is too large
    err = refused(layer.read_layer, (FIXTURES / "oversize-header.tar.gz").read_bytes())
    assert err.code == "layer_file_too_large" and "300,000" in err.message


# ---------------------------------------------------------------- reading and writing


def test_write_then_read_gives_back_the_files_and_the_meta():
    data = layer.write_layer(FILES, META)
    got = layer.read_layer(io.BytesIO(data), project="demo")
    assert got.files == FILES
    assert got.base_revision == 6 and got.project == "demo"
    assert got.meta == {"spec": "easy-ui/layer-v1", "project": "demo", "base_revision": 6,
                        "tree_sha256": layer.tree_sha256(FILES)}
    assert got.tree_sha256 == layer.tree_sha256(FILES)
    assert got.archive_sha256 == sha(data) and got.archive_bytes == len(data)
    assert got.unpacked_bytes >= sum(len(d) for d in FILES.values())


def test_write_is_reproducible_and_carries_no_times_or_owners():
    a = layer.write_layer(FILES, META)
    assert a == layer.write_layer(dict(reversed(list(FILES.items()))), META)
    with tarfile.open(fileobj=io.BytesIO(a), mode="r:gz") as t:
        members = t.getmembers()
    assert [m.name for m in members] == ["layer.json", *sorted(FILES)]
    assert {(m.mtime, m.uid, m.gid, m.uname, m.gname, m.mode) for m in members} == {(0, 0, 0, "", "", 0o644)}


def test_write_drops_a_given_layer_json_and_refuses_what_the_reader_would():
    data = layer.write_layer({**FILES, "layer.json": b"{}"}, {"project": "demo", "base_revision": None})
    assert layer.read_layer(data).base_revision is None
    assert refused(layer.write_layer, {"README.md": b"x"}, META).code == "layer_path_refused"
    assert refused(layer.write_layer, FILES, {"project": "Not A Name", "base_revision": None}).code == \
        "layer_meta_invalid"
    assert refused(layer.write_layer, {"theme.yaml": b"x" * 64_001}, META).code == "layer_file_too_large"


def test_a_layer_of_another_project_is_refused_when_the_project_is_given():
    data = layer.write_layer(FILES, META)
    assert refused(layer.read_layer, data, project="other").code == "layer_other_project"


def test_an_empty_layer_is_a_layer():
    got = layer.read_layer(layer.write_layer({}, {"project": "demo", "base_revision": None}))
    assert got.files == {} and got.tree_sha256 == sha(b"")


def test_the_compressed_cap_reads_at_most_one_byte_more():
    data = layer.write_layer(FILES, META)
    assert layer.read_layer(data, limits=layer.Limits(compressed_bytes=len(data))).files == FILES

    class Endless(io.RawIOBase):
        given = 0

        def readable(self):
            return True

        def read(self, n=-1):
            self.given += n
            return b"\x1f" * n

    s = Endless()
    err = refused(layer.read_layer, s, limits=layer.Limits(compressed_bytes=1000))
    assert err.code == "archive_too_large" and s.given == 1001
    assert refused(layer.read_layer, data, limits=layer.Limits(compressed_bytes=len(data) - 1)).code == \
        "archive_too_large"


def test_the_default_caps_are_the_designs():
    lim = layer.LIMITS
    assert (lim.compressed_bytes, lim.unpacked_bytes) == (8 * 1024 * 1024, 32 * 1024 * 1024)
    assert (lim.dashboards, lim.theme_bytes, lim.styles, lim.style_bytes, lim.styles_total) == \
        (100, 64_000, 20, 200_000, 1_000_000)
    assert (lim.assets, lim.asset_bytes, lim.assets_total) == (60, 2_000_000, 8_000_000)


def test_the_unpacked_cap_stops_a_gzip_bomb_while_it_unpacks():
    zeros = gzip.compress(b"\x00" * 600_000, mtime=0)  # a bomb that is not even a tar: stops at the cap
    assert len(zeros) < 2000
    bomb = hand_tar([(ti("dashboards/a.yaml", 200_000), b"#" * 200_000)])
    err = refused(layer.read_layer, bomb, limits=layer.Limits(unpacked_bytes=100_000))
    assert err.code == "layer_too_large"
    assert refused(layer.read_layer, zeros).code in ("layer_not_archive", "layer_meta_invalid")


@pytest.mark.parametrize(("files", "code", "path"), [
    ({f"styles/s{i}.css": b"a" * 199_000 for i in range(6)}, "layer_too_large", "styles/s5.css"),
    ({f"assets/p{i}.png": PNG + b"\x00" * 1_900_000 for i in range(5)}, "layer_too_large", "assets/p4.png"),
    ({"assets/big.png": PNG + b"\x00" * 2_000_000}, "layer_file_too_large", "assets/big.png"),
    ({"dashboards/big.yaml": b"#" * 256_001}, "layer_file_too_large", "dashboards/big.yaml"),
    ({f"styles/s{i:02}.css": b"a" for i in range(21)}, "layer_too_many", "styles/s20.css"),
    ({f"dashboards/d{i:03}.yaml": b"a" for i in range(101)}, "layer_too_many", "dashboards/d100.yaml"),
])
def test_counts_and_totals(files, code, path):
    err = refused(layer.read_layer, hand_layer(files))
    assert (err.code, err.problems[0]["file"]) == (code, path)
    assert refused(layer.check_files, files).code == code


@pytest.mark.parametrize(("meta", "why"), [
    (b"not json", "is not JSON"),
    (b"[]", "is not a JSON object"),
    (None, "base_revision"),
    (b'{"spec": "easy-ui/layer-v1", "project": "demo", "base_revision": null, "tree_sha256": "x"}', "tree_sha256"),
])
def test_layer_json_must_be_exact(meta, why):
    if meta is None:
        meta = meta_for({}, base_revision=True)
    err = refused(layer.read_layer, hand_layer({}, meta=meta))
    assert err.code == "layer_meta_invalid" and why in err.message


def test_layer_json_with_extra_keys_twice_or_too_large_is_refused():
    assert refused(layer.read_layer, hand_layer({}, meta=meta_for({}, note="hi"))).code == "layer_meta_invalid"
    m = meta_for({})
    twice = hand_layer({}, [(ti("layer.json", len(m)), m)])
    assert refused(layer.read_layer, twice).code == "layer_duplicate"
    big = json.dumps({**json.loads(m), "pad": "x" * 20_000}).encode()
    assert refused(layer.read_layer, hand_layer({}, meta=big)).code == "layer_meta_invalid"


@pytest.mark.parametrize("kind", [tarfile.CONTTYPE, tarfile.GNUTYPE_SPARSE, tarfile.BLKTYPE])
def test_only_plain_files(kind):
    fmt = tarfile.GNU_FORMAT if kind == tarfile.GNUTYPE_SPARSE else tarfile.PAX_FORMAT
    m = meta_for({})
    data = hand_tar([(ti("layer.json", len(m)), m), (ti("assets/x.png", 0, kind=kind), None)], fmt=fmt)
    err = refused(layer.read_layer, data)
    assert err.code in ("layer_not_a_file", "layer_not_archive")


def test_a_path_shown_to_people_is_escaped_and_short():
    name = "dashboards/\x1b[31mred\nline" + "x" * 300
    err = refused(layer.check_path, name)
    shown = err.problems[0]["file"]
    assert "\x1b" not in shown and "\n" not in shown and len(shown) <= 120
    assert "\x1b" not in err.message


@pytest.mark.parametrize(("path", "kind"), [
    ("dashboards/overview.yaml", "dashboard"), ("sections/demo-app.overview.yaml", "section"),
    ("theme.yaml", "theme"), ("styles/10-a.css", "style"), ("assets/logo.png", "asset"),
    ("assets/a/x.JPG", "asset"), ("assets/a/b/x.webp", "asset"), ("assets/fonts/f.woff2", "asset"),
])
def test_check_path_kinds(path, kind):
    assert layer.check_path(path) == kind


@pytest.mark.parametrize("path", [
    "", "layer.json", "/theme.yaml", "../theme.yaml", "dashboards//a.yaml", "dashboards/A.yaml", "dashboards/a.yml",
    "dashboards/sub/a.yaml", "sections/overview.yaml", "styles/A.css", "styles/a.scss", "assets/x.gif",
    "assets/a/b/c/x.png", "assets/.x.png", "theme.yml", "project.toml", "settings.yaml", "fixtures/a.json",
    "data/bundle.sqlite", "README.md", "~/theme.yaml", "dashboards/a.yaml\x00",
])
def test_check_path_refusals(path):
    assert refused(layer.check_path, path).code == "layer_path_refused"


# ---------------------------------------------------------------- the tree hash


def test_tree_sha256_is_the_designs_formula():
    files = {"theme.yaml": b"t", "dashboards/a.yaml": b"a"}
    lines = "".join(f"{p}\0{sha(files[p])}\n" for p in sorted(files))
    assert layer.tree_sha256(files) == sha(lines.encode("utf-8"))
    assert layer.tree_sha256({**files, "layer.json": b"ignored"}) == layer.tree_sha256(files)
    assert layer.tree_sha256({p: sha(d) for p, d in files.items()}) == layer.tree_sha256(files)
    assert layer.tree_sha256({}) == sha(b"")
    assert layer.tree_sha256({"dashboards/a.yaml": b"b", "theme.yaml": b"t"}) != layer.tree_sha256(files)
    with pytest.raises(TypeError):
        layer.tree_sha256({"theme.yaml": "not a hash"})


def test_tree_sha256_is_stable_across_tar_order_times_and_owners():
    a = hand_layer(FILES)
    b = hand_layer(FILES, mtime=1_800_000_000, uid=501, reverse=True)
    assert a != b
    ga, gb = layer.read_layer(a), layer.read_layer(b)
    assert ga.tree_sha256 == gb.tree_sha256 == layer.read_layer(layer.write_layer(FILES, META)).tree_sha256
    assert ga.archive_sha256 != gb.archive_sha256


# ---------------------------------------------------------------- the merge

VALUES = (None, b"x", b"y", b"z")


@pytest.mark.parametrize(("b", "l", "r"), list(itertools.product(VALUES, repeat=3)))
def test_merge_truth_table(b, l, r):
    path = "dashboards/overview.yaml"
    base = {} if b is None else {path: b}
    ours = {} if l is None else {path: l}
    theirs = {} if r is None else {path: r}
    got = layer.merge(base, ours, theirs)
    if l == r:
        want, conflict = l, False  # the same on both sides
    elif l == b:
        want, conflict = r, False  # the live side did not touch it: the repo's
    elif r == b:
        want, conflict = l, False  # the repo did not touch it: the live one
    else:
        want, conflict = l, True  # both changed it differently: keep the live file and report it
    assert got["files"].get(path) == want
    assert (path in got["files"]) == (want is not None)
    assert got["conflicts"] == ([path] if conflict else [])


def test_merge_several_files_with_hashes_for_the_base():
    base = {"dashboards/a.yaml": sha(b"a0"), "dashboards/b.yaml": sha(b"b0"), "dashboards/c.yaml": sha(b"c0"),
            "theme.yaml": sha(b"t0")}
    live = {"dashboards/a.yaml": b"a-live", "dashboards/b.yaml": b"b0", "dashboards/c.yaml": b"c-live",
            "dashboards/new.yaml": b"n", "theme.yaml": b"t0"}
    repo = {"dashboards/a.yaml": b"a0", "dashboards/b.yaml": b"b-repo", "dashboards/c.yaml": b"c-repo",
            "styles/x.css": b"s"}
    got = layer.merge(base, live, repo)
    assert got == {"files": {"dashboards/a.yaml": b"a-live", "dashboards/b.yaml": b"b-repo",
                             "dashboards/c.yaml": b"c-live", "dashboards/new.yaml": b"n", "styles/x.css": b"s"},
                   "conflicts": ["dashboards/c.yaml"]}
    # the repo removed theme.yaml and the live layer left it alone: it goes
    assert "theme.yaml" not in got["files"]


def test_merge_ignores_layer_json_and_lists_conflicts_in_path_order():
    base = {"layer.json": b"1", "b.yaml": b"0", "a.yaml": b"0"}
    got = layer.merge(base, {"layer.json": b"2", "b.yaml": b"l", "a.yaml": b"l"}, {"b.yaml": b"r", "a.yaml": b"r"})
    assert got["conflicts"] == ["a.yaml", "b.yaml"] and "layer.json" not in got["files"]


def test_a_merge_equal_to_the_repo_means_absorbed():
    repo = {"dashboards/a.yaml": b"pulled into the repo"}
    got = layer.merge({"dashboards/a.yaml": b"old"}, dict(repo), repo)
    assert got == {"files": repo, "conflicts": []}
    assert layer.tree_sha256(got["files"]) == layer.tree_sha256(repo)


# ---------------------------------------------------------------- the live rules


def text_dashboard(body: str) -> bytes:
    return ("spec: easy-ui/v1\ntitle: T\nlayout:\n  - [{type: text, body: |\n"
            + "".join(f"      {line}\n" for line in body.splitlines()) + "    }]\n").encode()


KNOWN = layer.Known(sha256=frozenset({sha(WOFF2), sha(SVG)}), link_hosts=frozenset({"example.org", "xn--bcher-kva.example"}))


def codes(problems):
    return [(p["code"], p["file"]) for p in problems]


def test_identical_fonts_and_svgs_pass_new_ones_do_not():
    files = {"assets/fonts/body.woff2": WOFF2, "assets/mark.svg": SVG, "assets/logo.png": PNG}
    assert layer.check_live_rules(files, known=KNOWN) == []
    new = {"assets/fonts/other.woff2": WOFF2 + b"!", "assets/other.svg": SVG.replace(b"4", b"5")}
    got = layer.check_live_rules(new, known=KNOWN)
    assert codes(got) == [("live_new_font", "assets/fonts/other.woff2"), ("live_new_svg", "assets/other.svg")]
    assert all(p["level"] == "error" and p["hint"] for p in got)


def test_a_font_or_svg_under_another_name_is_still_a_font_or_svg():
    got = layer.check_live_rules({"assets/x.png": b"wOF2" + b"\x00" * 8, "assets/y.webp": b"  <svg></svg>"}, known=KNOWN)
    assert codes(got) == [("live_new_font", "assets/x.png"), ("live_new_svg", "assets/y.webp")]


def test_without_known_nothing_new_passes():
    got = layer.check_live_rules({"assets/fonts/body.woff2": WOFF2,
                                  "dashboards/a.yaml": text_dashboard("[a](https://example.org/)")})
    assert [c for c, _ in codes(got)] == ["live_new_font", "live_link_host"]


@pytest.mark.parametrize(("body", "ok"), [
    ("See [the notes](https://example.org/notes).", True),
    ("See [the notes](HTTPS://Example.ORG/notes).", True),  # upper-case scheme and host
    ("See [the notes](https://example.org./notes).", True),  # trailing dot
    ("See [the notes](https://user:pw@example.org:8443/x).", True),  # user and port are not the host
    ("[books](https://bücher.example/)", True),  # IDN, as the browser opens it: xn--bcher-kva.example
    ("[books](https://BÜCHER.example/)", True),
    ("[books](https://b%C3%BCcher.example/)", True),  # percent-encoded
    ("[books](https://bücher.example。/)", True),  # an ideographic full stop is a dot
    ("[x](https://evil.example/)", False),
    ("[x](https://example.org.evil.example/)", False),
    ("[x](https://example.org@evil.example/)", False),  # the host is after the @
    ("[x](https://evil.example/https://example.org)", False),
    ("[x](https://exаmple.org/)", False),  # a Cyrillic a: another host
    ("[x](https://example.org/) and [y](https://evil.example)", False),
    ("Plain text https://evil.example is not a link.", True),
    ("[x](http://evil.example/)", True),  # not https: never a link (easy-ui validate refuses it)
])
def test_link_hosts(body, ok):
    got = layer.check_live_rules({"dashboards/a.yaml": text_dashboard(body)}, known=KNOWN)
    assert (got == []) == ok, got
    assert all(p["code"] == "live_link_host" for p in got)


def test_a_link_hidden_by_yaml_escapes_is_found():
    data = b'spec: easy-ui/v1\nlayout:\n  - [{type: text, body: "[x](https:\\x2F\\x2Fevil.example/)"}]\n'
    assert layer.link_hosts(data) == {"evil.example"}
    assert codes(layer.check_live_rules({"sections/demo-app.overview.yaml": data}, known=KNOWN)) == \
        [("live_link_host", "sections/demo-app.overview.yaml")]


def test_links_in_a_yaml_that_does_not_parse_are_still_found():
    data = b"layout: [\n  {body: '[x](https://evil.example/)'\n"
    assert layer.link_hosts(data) == {"evil.example"}


def test_known_from_a_release():
    repo = {"dashboards/a.yaml": text_dashboard("[a](https://Example.org/)"), "assets/f.woff2": WOFF2}
    app = {"apps/demo-app/assets/m.svg": SVG, "apps/demo-app/dashboards/b.yaml": text_dashboard("[b](https://b.example)"),
           "apps/demo-app/styles/x.css": b".a{}"}
    known = layer.known_from(repo, app)
    assert known.link_hosts == {"example.org", "b.example"}
    assert known.sha256 == {sha(WOFF2), sha(SVG)}
    live = {"dashboards/a.yaml": text_dashboard("[a](https://b.example/x) [c](https://example.org)"),
            "assets/fonts/f.woff2": WOFF2, "assets/m.svg": SVG}
    assert layer.check_live_rules(live, known=known) == []


def test_a_known_host_given_in_another_form_still_counts():
    known = layer.Known(link_hosts=frozenset({"Bücher.Example."}))
    assert layer.check_live_rules({"dashboards/a.yaml": text_dashboard("[b](https://xn--bcher-kva.example)")},
                                  known=known) == []


def test_normal_host():
    assert layer.normal_host("Example.ORG.") == "example.org"
    assert layer.normal_host("bücher.example") == "xn--bcher-kva.example"
    assert layer.normal_host("%65vil.example") == "evil.example"
    assert layer.normal_host("ｅｘａｍｐｌｅ．org") == "example.org"  # full-width letters and dot


def test_text_files_are_never_taken_for_pictures():
    files = {"dashboards/a.yaml": b"# <svg> in a comment\nspec: easy-ui/v1\n", "styles/a.css": b"/* <svg */\n"}
    assert layer.check_live_rules(files, known=KNOWN) == []


# ---------------------------------------------------------------- a layer folder


def write_tree(root: Path, files: dict[str, bytes]) -> None:
    for p, d in files.items():
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        (root / p).write_bytes(d)


def test_read_folder_takes_the_layer_and_leaves_out_the_rest(tmp_path):
    write_tree(tmp_path, FILES)
    write_tree(tmp_path, {".mes-live.json": b"{}", ".before-pull-1/theme.yaml": b"x", "fixtures/a.json": b"[]",
                          "dashboards/notes.md": b"x", "dashboards/.swp.yaml": b"x", "theme.yml": b"x",
                          "assets/a/b/c/deep.png": PNG, "data/bundle.sqlite": b"x"})
    got = layer.read_folder(tmp_path)
    assert got.files == FILES
    assert got.left_out == sorted([".before-pull-1", ".mes-live.json", "assets/a/b/c", "dashboards/.swp.yaml",
                                   "dashboards/notes.md", "data", "fixtures", "theme.yml"])
    # what a folder holds and what its archive holds are the same layer
    assert layer.read_layer(layer.write_layer(got.files, META)).tree_sha256 == layer.tree_sha256(FILES)


def test_read_folder_of_nothing_is_empty(tmp_path):
    assert layer.read_folder(tmp_path / "missing").files == {}


@pytest.mark.parametrize("link", ["dashboards/overview.yaml", "theme.yaml", "assets/a"])
def test_read_folder_never_follows_a_link(tmp_path, link):
    outside = tmp_path / "outside"
    write_tree(outside, {"secret.yaml": b"secret", "a/x.png": PNG})
    ui = tmp_path / "ui"
    write_tree(ui, {"dashboards/keep.yaml": b"k", "assets/keep.png": PNG})
    target = outside / ("a" if link == "assets/a" else "secret.yaml")
    (ui / link).parent.mkdir(parents=True, exist_ok=True)
    (ui / link).symlink_to(target)
    err = refused(layer.read_folder, ui)
    assert err.code == "layer_not_a_file" and err.problems[0]["file"] == link
    assert b"secret" not in json.dumps(err.to_dict()).encode()


def test_read_folder_refuses_a_linked_part_or_folder(tmp_path):
    real = tmp_path / "real"
    write_tree(real, {"overview.yaml": b"x"})
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "dashboards").symlink_to(real)
    assert refused(layer.read_folder, ui).code == "layer_not_a_file"
    (tmp_path / "linked-ui").symlink_to(ui)
    assert refused(layer.read_folder, tmp_path / "linked-ui").code == "layer_not_a_file"


def test_read_folder_keeps_the_limits(tmp_path):
    write_tree(tmp_path, {f"assets/p{i:02}.png": PNG for i in range(61)})
    err = refused(layer.read_folder, tmp_path)
    assert err.code == "layer_too_many"
    big = tmp_path / "big"
    write_tree(big, {"theme.yaml": b"x" * 64_001})
    assert refused(layer.read_folder, big).code == "layer_file_too_large"
