# Live dashboards

A project's dashboards can be changed on the server, at once, without a code deploy: an agent
holding the project's dashboards key sends a whole set of dashboard files, easy-ui checks them
against the real data inside a sandbox, and the open pages show them within a minute. The
project's own files in the repository stay the long-term record; easy-ui keeps every live change
as a numbered revision, merges it with the next deploy, and lets it go once the repository holds
it.

The client side (`mes dashboards setup|status|tables|pull|push|versions|rollback|log`), the
dashboards key and the server sandbox belong to **my-easy-software**; its guide
`live-dashboards` explains them for the owner and the agent. This page describes what easy-ui
does on the server: the live layer, its rules, the `easy-ui live` commands and the marker the
page shows.

## Layers

A published version is put together from layers, lowest first:

1. **The apps' files**: each app's dashboards, sections, stylesheets, fonts, pictures and themes,
   from the running release.
2. **The repo layer**: the project's own `ui/dashboards/`, `ui/sections/`, `ui/theme.yaml`,
   `ui/styles/` and `ui/assets/`, from the running release.
3. **The live layer**: a complete set of the same files, sent with a dashboards key. When there is
   one, it replaces the repo layer as a whole (a file missing from it is missing from the
   dashboards), and the apps' files are added exactly as for the repo layer.

Every published version records which project layer it shows, in its `manifest.json`:

```json
"layer": {"kind": "repo | live", "revision": 7, "release": 12, "by": "coach-laptop",
          "published_at": "2026-12-01T09:14:03Z"}
```

`by` is the name of the dashboards key that made a live change (the server's own record of the
key, never text from the files), or `"deploy of release 13"` for a merge or the repo layer a
deploy publishes. Every switch of the version shown is a line
in `specs/history.jsonl`: `{"time", "version", "by", "why"}`.

## The switch

```toml
[ui]
live = "immediate"        # "off" (the default) or "immediate"
```

- `off`: every change through `easy-ui live` is refused (exit 4, `live_off`); `status`, `tables`,
  `pull` and `revisions` still answer. A live layer already on the server is kept but not shown:
  the next publish shows the repo layer and marks the live layer *suspended*.
- `immediate`: a push is checked and shown at once.

Any other value is refused (`config_live_value`) with the two values it may take. The switch is
read from the running release, so it changes only with a signed deploy: setting `live = "off"`
and deploying stops every dashboards key and shows the repository's dashboards again, without any
administrator step.

## What a live layer may hold

The same files as the project's `ui/` folder, and nothing else, sent as one archive
(`easy-ui/layer-v1`, a gzip tar):

```
layer.json                       {"spec": "easy-ui/layer-v1", "project": "<project>",
                                  "base_revision": 6 | null, "tree_sha256": "<hex>"}
dashboards/<slug>.yaml           at most 100
sections/<app>.<dashboard>.yaml  the project's own sections for an app's dashboard, at most 100
theme.yaml                       at most 64 KB
styles/<name>.css                at most 20, 200 KB each, 1 MB together
assets/[<a>/[<b>/]]<file>        at most 60, 2 MB each, 8 MB together:
                                 .png, .jpg, .jpeg, .webp, .svg, .woff2
```

The archive is read by easy-ui's hardened reader (`easyui.layer`), the same one that reads a
pulled layer on the owner's computer: regular files only (no links, devices or folders), no
absolute paths, no `..`, no hidden files, no duplicates (also when two names differ only in
case), every size checked before a file is read, at most 8 MiB compressed and 32 MiB unpacked.
Anything else (sample data, a README, a `.sqlite` file, `settings.yaml`) is refused with exit 5
and the path named. `tree_sha256` in `layer.json` is the sender's claim; easy-ui works it out
again (SHA-256 over the lines `"<path>\0<sha256 of the file>\n"`, sorted by path, `layer.json`
left out) and refuses a layer whose claim is wrong.

## The rules a live layer keeps

Everything `easy-ui validate` checks for a project's own files applies unchanged: the dashboard
format, one `SELECT` per query against the dashboard data only, the query limits, stylesheets with
no outside addresses, files checked by their first bytes (see [STYLES.md](STYLES.md#safety-rules)).
A live layer also keeps these rules:

1. **The same data.** Queries run against the current dashboard data, which holds only the tables
   the release's `project.toml` allows. A live layer cannot carry `project.toml`, so it cannot
   add a table.
2. **Only fonts and SVG pictures the release has.** A `.woff2` font or an SVG picture (by its name or its first
   bytes) must be byte for byte one the release already has, in the project's files or an app's
   (`live_new_font`, `live_new_svg`). PNG, JPEG and WebP pictures may be any.
3. **Only link hosts the release has.** Every `https://` link in a dashboard, section or theme file must go to a
   host the release already links to (`live_link_host`). Hosts are compared as a browser opens
   them: lower case, percent-decoded, international names in their `xn--` form, without a
   trailing dot, user name or port.
4. **A time budget.** Every query is prepared with every choice of its controls, as `publish`
   does; one request may spend at most 60 seconds on that (`too_slow_to_check`, exit 5, nothing
   changed), and each query keeps its own 2 seconds. All the checks of a layer together (its
   rules, texts, styles and queries) may take 80 seconds, with the same refusal: every deploy
   checks the live layer again, and a layer this quick to check never holds a deploy up.

A rule that is broken refuses the whole layer (exit 5, with every problem listed); nothing
changes on the server.

## Where it lives on the server

```
/var/lib/mes/<project>/ui/
  data/                           the dashboard data (read only for a live change)
  specs/versions/<n>/             the published versions; manifest.json has "layer"
  specs/history.jsonl             every switch of the version shown
  specs/.publish.lock             one publish, rollback or live change at a time
  live/                           mes-<project> : mes-<project> 0700, never readable by the web account
    current -> revisions/<r>      absent: no live layer, the repo layer is shown
    revisions/<r>/revision.json   the revision's record, read-only
    revisions/<r>/tree/...        its files, read-only
    state.json                    {"state": "live | suspended", "because", "problems"}
```

On the owner's computer the same folders are under the project's ui folder
(`~/.local/state/mes/<project>/ui/`).

A revision's record says where it came from and who made it:

```json
{"spec": "easy-ui/live-revision-v1", "revision": 7, "parent": 6, "origin": "push | merge | rollback",
 "made_at": "2026-12-01T09:14:03Z", "by": "coach-laptop", "note": "Sleep score on the overview",
 "base": {"release": 12, "tree_sha256": "<hex>", "files": {"dashboards/overview.yaml": "<sha256>"}},
 "tree_sha256": "<hex>", "files": [{"path": "dashboards/overview.yaml", "sha256": "<hex>", "size": 4120}],
 "archive_sha256": "<hex>"}
```

`base` is the repo layer the live layer started from; the merge on a deploy needs nothing more.
The newest 30 revisions are kept, with every revision a kept version shows, and `live/` holds at
most 200 MiB: a push that would pass that first removes the oldest revisions nothing needs, and is
refused (`live_storage_full`, exit 5) when that is not enough.

## Commands

**my-easy-software** runs these inside the project's `gate-ui@` sandbox, as the project's account,
for a request made with a dashboards key:

```sh
easy-ui --json --project-dir /var/lib/mes/<project>/code/current/project live <command> ...
```

They work the same by hand on any computer with a project folder, which is how they are tested.

```sh
easy-ui live push      --archive PATH|- --by NAME [--base N|none] [--note TEXT] [--dry-run] [--samples N]
easy-ui live status
easy-ui live tables    [--samples N]
easy-ui live pull      [--revision N|repo|current] --out PATH
easy-ui live revisions [--limit N]
easy-ui live rollback  (--version N | --revision N | --repo) --by NAME [--note TEXT]
easy-ui publish        [--without-live]
```

`--by` is the dashboards key's name (lowercase letters, digits and `-`, at most 32 characters).

**push** reads the archive, compares its base (`--base`, else the archive's `base_revision`;
`none` means the project's own files) with the live layer shown, and refuses with `live_changed`
(exit 5, naming the latest revision and who made it) when someone changed the dashboards since the
pull. A layer identical to the one shown answers `unchanged`. Then the rules above, the
composition with the apps exactly as `easy-ui publish` does, and every query checked against the
current data (no data yet: exit 75, `no_data`). `--dry-run` stops there and answers `checked`;
nothing is written. Otherwise the layer becomes the next revision, is published as the next version
with `layer.kind = "live"`, and `live/current` points at it. If anything fails before the version
is switched, the revision is removed and nothing shows.

```json
{"project": "fitness", "dry_run": false, "state": "live | checked | unchanged", "revision": 8, "parent": 7,
 "version": 23, "previous_version": 22, "changed": [{"path": "dashboards/overview.yaml", "change": "modified"}],
 "dashboards": [{"slug": "overview", "title": "Overview", "ok": true}], "warnings": [], "samples": {},
 "message": "Live revision 8 is shown as version 23. Open pages update within a minute."}
```

Each `changed` entry is `added`, `removed` or `modified`. `--samples N` adds up to N rows (at most 20) of each query of the changed dashboards, and at most
2000 rows in all, so an agent sees what its change shows.

**status** says whether live changes are on and which layer is shown:
`{"project", "mode": "off | immediate", "release", "live": {"state": "none | live | suspended",
"revision", "since", "by", "differs_from_repo": [paths], "suspended_because", "problems"},
"version": {"current", "layer"}, "message"}`.

**tables** lists the tables the dashboards can read, their columns and up to 3 sample values each:
`{"project", "as_of", "tables": [{"name", "kind", "rows", "columns": [{"name", "type",
"samples"}]}]}`.

**pull** writes a layer archive to `--out` (the answer goes to standard output): the layer shown
(`current`, the default: the live layer when there is one, else the project's own files), the
project's own files (`repo`) or one revision. The answer: `{"project", "revision", "layer": "live |
repo", "tree_sha256", "archive_sha256", "archive_bytes", "files"}`.

**revisions** lists the published versions (each with its `layer` and `can_roll_back`) and the
live revisions (`revision`, `parent`, `origin`, `made_at`, `by`, `note`, `tree_sha256`,
`state: "live | old"`), newest first.

**rollback** takes exactly one of:

- `--version N`: shows version N again, only when it was shown before (`specs/history.jsonl`, else
  `never_shown`), was published under the running release (else `other_release`: an older
  release's version would show the apps' dashboards as they were then), still matches its hashes
  (else `version_damaged`) and its queries still pass against the current data (else
  `version_invalid`). `live/current` then names that version's revision, or is removed for a
  version of the project's own files.
- `--revision N`: publishes that revision's files again as the next revision (`origin: rollback`),
  through every check of a push.
- `--repo`: publishes the project's own files and ends the live layer; its revisions stay on the
  server as old ones.

`push` and `rollback`, dry runs too, need `[ui] live = "immediate"`. Every change takes the
publish lock (held elsewhere: exit 75, `busy`) and first repairs what a crash between switching
`specs/current` and `live/current` may have left.

Exit codes: 0 ok; 1 `invalid_dashboards`, `version_invalid`; 2 usage; 3 not found (`no_revision`,
`no_version`); 4 `live_off`; 5 refused for safety (a refused archive, a live rule, `live_changed`,
`too_slow_to_check`, `live_storage_full`, `other_release`, `never_shown`, `version_damaged`); 75
`busy`, `no_data`. Errors are `{"error": {"code", "message", "hint"}}`, with `"problems"` when there
are several.

## Live changes and deploys

The deploy's publish step keeps calling `easy-ui publish`, which honours the live layer:

1. **No live layer:** the repo layer is published (`none`).
2. **Switched off** (`[ui] live` is not `"immediate"` in the deployed release, or `--without-live`):
   the repo layer is published and the live layer is kept but not shown (`suspended`).
3. Otherwise each file is merged three ways, with `b` its hash in the live layer's base, `l` in
   the live layer and `r` in the deployed repo layer (a missing file counts as "none"): `l == r` take
   it; `l == b` take the repository's (the live change did not touch it); `r == b` take the live
   one (the repository did not touch it); otherwise it is a **conflict**: the live file is kept
   and its path reported.
4. **Absorbed:** when the result equals the deployed repo layer, someone pulled the live changes into
   the repository and deployed them. `live/current` is removed and the repo layer is published;
   this is how live changes normally end.
5. **Kept** (the repository's dashboard files did not change) or **merged** (they did: the result
   becomes the next revision, `origin: merge`, by `"deploy of release N"`). It must keep the live
   rules against the deployed release and pass every check against the current data; then it is
   published as the live layer. If not (an app dropped a table a live query used, for example),
   the repo layer is published and the live layer is `suspended` with its problems. A live change
   never makes a deploy fail.

The publish answer carries the outcome, which **my-easy-software**'s deploy passes on in plain
words:

```json
"live": {"state": "kept | merged | absorbed | suspended | none", "revision": 8,
         "conflicts": ["dashboards/overview.yaml"], "problems": [], "because": null}
```

`easy-ui publish --without-live` publishes the project's own files and leaves the live layer
suspended; turning the switch on again and publishing brings it back through the merge.

`easy-ui rollback N` keeps the live layer in step with the version it shows: going back to a
version of a live revision makes that revision the live layer again; going back to a version of
the project's own files leaves the live layer `suspended`, and the next publish brings it back.

## What the page shows

`GET /api/rev` (signed in only; it does not count as use, so the server still stops after 10
idle minutes) answers `{rev, version, layer: {kind, by, published_at}}`. The page asks for it every
minute while the tab is visible and in use; when the version changes it redraws the dashboards. No
pop-up, no sound.

While the version shown comes from a live layer, easy-ui's top bar carries a marker next to where
the preview badge sits:

> Live edit · coach-laptop · 1 Dec 09:14

The marker is part of easy-ui's own page, not of a dashboard's document tree, and its colours and
font are fixed in easy-ui's stylesheet, not taken from any custom property: no project or live
stylesheet can restyle, hide or cover it (a browser test with a hostile stylesheet checks this).
The name comes from the server's record of the key, so a live change cannot fake it. When the repo
layer is shown there is no marker, and the sign-in screen and the sign-in settings never show it.

## What a dashboards key can do

A dashboards key can read everything the dashboards can show: the dashboard tables, with sample
values, and the project's dashboard files. It can change what the dashboards show and how they
look, and roll back. It cannot read any other table, the project's database, its state or logs;
it cannot write the dashboard data, change the sign-in, its screens or easy-ui's own top bar, add
tables, link hosts, fonts or SVG pictures, run app code, deploy, or reach any network from the
server. Every change is a revision with the key's name, and the gate's log (outside the sandbox)
records each request.

The web server gains no write route: the dashboard web account cannot read `ui/live/` and still
checks every published file against its manifest's hash before serving it. The page's
Content-Security-Policy is the same string as without live changes (a test compares it).
