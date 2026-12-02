"""``easy-ui live``: dashboards a dashboards (``ui``) key changes on the server, without a deploy.

my-easy-software runs these commands inside the project's ``gate-ui@`` sandbox, as the project's
account, for a request made with a ``ui`` key::

    easy-ui --json --project-dir /var/lib/mes/<p>/code/current/project live <command> ...

``MES_ROOT`` gives the project's ui folder. They work the same by hand on any computer, which is how
they are tested. Every answer is the shape of the live dashboards design (section 5.1) without
``url``, ``setup``, ``limits``, ``by`` and ``undo``, which mes adds.

Commands
--------
::

    easy-ui live push      --archive PATH|- --by NAME [--base N|none] [--note TEXT] [--dry-run] [--samples N]
    easy-ui live status
    easy-ui live tables    [--samples N]
    easy-ui live pull      [--revision N|repo|current] --out PATH
    easy-ui live revisions [--limit N]
    easy-ui live rollback  (--version N | --revision N | --repo) --by NAME [--note TEXT]

``push`` reads an ``easy-ui/layer-v1`` archive (``easyui.layer``: the hardened reader), compares
its base (``--base``, else the archive's ``base_revision``; ``none`` means the project's own files)
with ``live/current`` (``live_changed``, exit 5, naming the newer revision and who made it),
answers ``unchanged`` when the layer is the one shown, checks the live rules (no new fonts, SVG
pictures or link hosts), composes it with the apps exactly as ``easy-ui publish`` does and checks
every query against the current data (no data yet: exit 75 ``no_data``). ``--dry-run`` stops there
(``checked``, nothing written). Otherwise the layer becomes the next revision in ``live/revisions/``,
is published as a new version (``layer.kind = "live"``), and ``live/current`` points at it. If
anything fails before the version is switched, the revision is removed and nothing shows.

``rollback --version N`` shows version N again only when it was shown before (``specs/history.jsonl``;
else ``never_shown``), was published under the running release (else ``other_release``), still
matches its hashes (else ``version_damaged``) and its queries still pass against the current data
(else ``version_invalid``); ``live/current`` then names its revision, or is removed for a version of
the project's own files. ``--revision N`` publishes that revision's files again as a new revision
(``origin: rollback``), through every check of a push. ``--repo`` publishes the project's own files
and ends the live layer.

``push`` and ``rollback`` (dry runs too) are refused with exit 4 ``live_off`` unless ``[ui] live``
is ``"immediate"`` in the running release; ``status``, ``tables``, ``pull`` and ``revisions`` read
only. Every change takes the publish lock (``specs/.publish.lock``; held elsewhere: exit 75
``busy``) and first repairs what a crash between switching ``specs/current`` and ``live/current``
left (``repair``).

Limits: query checks of one request share ``CHECK_BUDGET_S`` (60 s; beyond: exit 5
``too_slow_to_check``, nothing changed), each query keeping its own 2 s, and all the checks of a
layer together (its rules, texts, styles and queries) may take ``TOTAL_CHECK_S`` (80 s; beyond: the
same refusal), so a deploy, which checks the live layer again, is never held up by one; ``--samples`` gives at most
``MAX_SAMPLES`` (20) rows per query of each changed dashboard and ``MAX_SAMPLE_ROWS`` (2000) per
request; ``live/`` keeps the newest ``KEEP_REVISIONS`` (30) revisions plus every revision a kept
version shows or ``live/current`` names, and at most ``MAX_LIVE_BYTES`` (200 MB): a push that would
pass it first removes the oldest revisions nothing needs, and if still over is refused (exit 5
``live_storage_full``).

Exit codes: 0 ok, 1 ``invalid_dashboards`` / ``version_invalid``, 2 usage, 3 not found, 4
``live_off``, 5 refused for safety (a hostile archive, a live rule, ``live_changed``,
``too_slow_to_check``, ``live_storage_full``, ``other_release``, ``never_shown``,
``version_damaged``), 75 ``busy`` / ``no_data``.

Public API
----------
``CHECK_BUDGET_S``, ``TOTAL_CHECK_S``, ``MAX_SAMPLES``, ``MAX_SAMPLE_ROWS``, ``MAX_TABLE_SAMPLES``, ``KEEP_REVISIONS``,
``MAX_LIVE_BYTES``, ``MAX_LIMIT``, ``KEY_NAME_RE``.
``LiveChanged``   ``Refused`` (exit 5, ``live_changed``) whose JSON error also has ``revision`` and ``by``.
``push(config, stream, *, by, base=..., note=None, dry_run=False, samples=0, now=None) -> dict``
    ``stream`` is the archive (a binary file object or bytes); ``base`` an int, ``None`` (the
    project's own files) or left out (the archive's ``base_revision``).
``status(config) -> dict``, ``tables(config, *, samples=3) -> dict``
``pull(config, revision="current") -> (answer, archive_bytes)``   ``revision`` an int, ``"repo"`` or
    ``"current"``.
``revisions(config, *, limit=20) -> dict``
``rollback(config, *, version=None, revision=None, repo=False, by, note=None, now=None) -> dict``
``repair(config) -> list[str]``   what was repaired after a crash (under the publish lock).
``prune_revisions(config, *, extra_bytes=0) -> list[int]``   removes revisions nothing needs.
``register(subparsers)``   adds ``live`` to the command line (``easyui.cli`` lists this module).
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as _dt
import os
import re
import shutil
import stat
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from easyui import bundle, layer, paths, publish, sandbox, spec, styles, workers
from easyui.appconfig import AppConfig
from easyui.errors import (
    EasyUIError,
    NoData,
    NotAllowed,
    NotFound,
    Refused,
    SpecError,
    TemporaryFailure,
    UsageError,
)

CHECK_BUDGET_S = 60.0
# Everything a push checks, together. A deploy checks the live layer again inside its own publish step (120 s by
# default), and a layer that passed here in this time passes there in time too.
TOTAL_CHECK_S = 80.0
MAX_SAMPLES = 20
MAX_SAMPLE_ROWS = 2000
MAX_TABLE_SAMPLES = 3
MAX_SAMPLE_TEXT = 1000
KEEP_REVISIONS = 30
MAX_LIVE_BYTES = 200 * 1024 * 1024
MAX_LIMIT = 100
DEFAULT_LIMIT = 20
KEY_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}\Z")
_NUMBER_RE = re.compile(r"^[1-9][0-9]{0,8}\Z")
_DASHBOARD_PATH_RE = re.compile(r"^dashboards/([a-z0-9][a-z0-9-]{0,40})\.yaml\Z")
_SECTION_PATH_RE = re.compile(r"^sections/[a-z][a-z0-9-]{1,30}\.([a-z0-9][a-z0-9-]{0,40})\.yaml\Z")
_CHECK_LABEL = "layer"
_UNSET: Any = object()


# ---------------------------------------------------------------- errors


class LiveChanged(Refused):
    """The live layer moved since the pull a push started from (exit 5)."""

    default_code = "live_changed"

    def __init__(self, message: str, *, revision: int | None, by: str | None, hint: str | None = None) -> None:
        super().__init__(message, hint=hint)
        self.revision = revision
        self.by = by

    def to_dict(self) -> dict[str, Any]:
        body = super().to_dict()
        body["error"]["revision"] = self.revision
        body["error"]["by"] = self.by
        return body


class _OutOfTime(Exception):
    """The query checks of one request used up ``CHECK_BUDGET_S`` (not an ``EasyUIError``, so no check swallows it)."""


def _too_slow() -> Refused:
    return Refused(f"Checking the dashboards' queries against the data took longer than {CHECK_BUDGET_S:g} seconds "
                   "together, so nothing was changed.",
                   hint="Make the queries simpler or fewer (each control value is tried), then push again.",
                   code="too_slow_to_check")


def _within_total(started: float) -> None:
    """Refuse (``too_slow_to_check``) once the checks of one layer took longer than ``TOTAL_CHECK_S`` together."""
    if time.monotonic() - started > TOTAL_CHECK_S:
        raise Refused(f"Checking this layer (its texts, styles and queries) took longer than {TOTAL_CHECK_S:g} "
                      "seconds, so nothing was changed: every deploy checks the live layer again, and one this slow "
                      "would hold deploys up.",
                      hint="Make the dashboards smaller or simpler (fewer or shorter texts, fewer queries), then "
                      "push again.", code="too_slow_to_check")


def _live_off(config: AppConfig) -> NotAllowed:
    return NotAllowed(f'Live edits are switched off for {config.name} ([ui] live is "{config.live}" in the running '
                      "release), so nothing was changed.",
                      hint='The owner switches them on with [ui] live = "immediate" in project.toml and a deploy.',
                      code="live_off")


def _no_data() -> TemporaryFailure:
    return TemporaryFailure("The dashboards wait for their first data, so they cannot be checked yet; nothing was "
                            "changed.", hint="Try again once the project's jobs have built its data.", code="no_data")


# ---------------------------------------------------------------- small checks


def _check_by(by: Any) -> str:
    if not isinstance(by, str) or not KEY_NAME_RE.match(by):
        raise UsageError("--by must be the key's name: lowercase letters, digits and dashes, at most 32.",
                         hint="For example: --by coach-laptop")
    return by


def _number(value: Any, what: str) -> int:
    if isinstance(value, bool):
        raise UsageError(f"{what} must be a whole number.", hint=f"For example: {what} 3")
    if isinstance(value, int) and 1 <= value <= 999_999_999:
        return value
    if isinstance(value, str) and _NUMBER_RE.match(value.strip()):
        return int(value.strip())
    raise UsageError(f"{what} must be a whole number from 1 up.", hint=f"For example: {what} 3")


def _base_value(value: Any) -> int | None:
    if value is None or value == "none":
        return None
    return _number(value, "--base")


def _range(value: Any, what: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise UsageError(f"{what} must be a whole number from {low} to {high}.", hint=f"For example: {what} {high}")
    return value


def _require_immediate(config: AppConfig) -> None:
    if config.live != "immediate":
        raise _live_off(config)


@contextlib.contextmanager
def _changing(config: AppConfig) -> Iterator[list[str]]:
    """The publish lock (one change at a time; held elsewhere: exit 75 ``busy``), after a crash repair."""
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(publish.locked(config))
        except TemporaryFailure as e:
            raise TemporaryFailure(e.message, hint=e.hint, code="busy") from None
        yield repair(config)


# ---------------------------------------------------------------- the time budget of query checks


class _Timed:
    """A query sandbox whose queries share one deadline (``_check_budget``)."""

    def __init__(self, inner: Any, deadline: float) -> None:
        self._inner = inner
        self._deadline = deadline
        self.limits = inner.limits

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _call(self, op: str, *args: Any, **kwargs: Any) -> Any:
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise _OutOfTime
        self._inner.limits = dataclasses.replace(self.limits, timeout_s=min(self.limits.timeout_s, left))
        try:
            return getattr(self._inner, op)(*args, **kwargs)
        except EasyUIError:
            if time.monotonic() >= self._deadline:
                raise _OutOfTime from None
            raise

    def run(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("run", *args, **kwargs)

    def columns(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("columns", *args, **kwargs)


class _TimedPool:
    def __init__(self, inner: Any, deadline: float) -> None:
        self._inner = inner
        self._deadline = deadline
        self._closed = False

    @contextlib.contextmanager
    def session(self, bundle_path: Any, limits: sandbox.Limits = sandbox.DEFAULT_LIMITS) -> Iterator[_Timed]:
        if time.monotonic() >= self._deadline:
            raise _OutOfTime
        with self._inner.session(bundle_path, limits) as sb:
            yield _Timed(sb, self._deadline)


_budget_lock = threading.Lock()


@contextlib.contextmanager
def _check_budget(seconds: float | None = None) -> Iterator[None]:
    """Every query check inside shares one deadline of ``seconds`` (default ``CHECK_BUDGET_S``).

    The checks of ``easyui.compose`` and ``easyui.spec`` take their query workers from ``workers.default_pool()``;
    for the length of one ``easy-ui live`` request that pool hands out sandboxes that stop at the deadline.
    """
    deadline = time.monotonic() + (CHECK_BUDGET_S if seconds is None else seconds)
    with _budget_lock:
        real = workers.default_pool
        pool = _TimedPool(real(), deadline)
        workers.default_pool = lambda: pool  # type: ignore[assignment]
        try:
            yield
        except _OutOfTime:
            raise _too_slow() from None
        finally:
            workers.default_pool = real  # type: ignore[assignment]


# ---------------------------------------------------------------- reading the layers


def _repo_files(config: AppConfig) -> dict[str, bytes]:
    return layer.read_folder(Path(config.app_dir) / "ui").files


def _shown_layer(config: AppConfig) -> dict[str, Any] | None:
    try:
        return publish.current_layer(config)
    except EasyUIError:
        return None


def _live_shown(config: AppConfig) -> int | None:
    """The live revision shown now: ``live/current`` when the version shown is that revision's; else None."""
    current = publish.live_current(config)
    got = _shown_layer(config)
    if current is not None and got is not None and got.get("kind") == "live" and got.get("revision") == current:
        return current
    return None


def _effective(config: AppConfig) -> tuple[int | None, dict[str, bytes]]:
    """The project layer agents work from: the live layer's files when there is one, else the project's own."""
    current = publish.live_current(config)
    if current is None:
        return None, _repo_files(config)
    return current, publish.revision_files(config, current)


def _changes(before: dict[str, bytes], after: dict[str, bytes]) -> list[dict[str, str]]:
    out = []
    for path in sorted(set(before) | set(after)):
        if path not in before:
            out.append({"path": path, "change": "added"})
        elif path not in after:
            out.append({"path": path, "change": "removed"})
        elif publish._sha256(before[path]) != publish._sha256(after[path]):
            out.append({"path": path, "change": "modified"})
    return out


def _changed_slugs(changed: list[dict[str, str]]) -> list[str]:
    slugs: list[str] = []
    for c in changed:
        m = _DASHBOARD_PATH_RE.match(c["path"]) if c["change"] != "removed" else None
        m = m or _SECTION_PATH_RE.match(c["path"])
        if m and m.group(1) not in slugs:
            slugs.append(m.group(1))
    return slugs


def _relative(problems: list[dict[str, Any]] | None, label: str) -> list[dict[str, Any]]:
    """Problems with file paths relative to the layer (``dashboards/x.yaml``), as the agent sent them."""
    out = []
    for p in problems or []:
        q = dict(p)
        f = q.get("file")
        if isinstance(f, str) and f.startswith(label + "/"):
            q["file"] = f[len(label) + 1:]
        for k in ("place",):
            if isinstance(q.get(k), str):
                q[k] = q[k].replace(label + "/", "")
        out.append(q)
    return out


def _invalid(problems: list[dict[str, Any]], label: str, what: str = "the live layer") -> SpecError:
    rel = _relative(problems, label)
    first = rel[0] if rel else {"file": None, "problem": "it does not pass easy-ui's checks"}
    more = f" (and {len(rel) - 1} more)" if len(rel) > 1 else ""
    where = f"{first['file']}: " if first.get("file") else ""
    return SpecError(f"Nothing was changed, because {what} has a mistake{more}: {where}{first.get('problem')}",
                     hint="Fix the files named in problems, check with: mes dashboards push --dry-run, then push "
                     "again. The dashboards people see stay as they are.",
                     code="invalid_dashboards", problems=rel)


# ---------------------------------------------------------------- crash repair and storage


def repair(config: AppConfig) -> list[str]:
    """Make ``live/current`` and ``live/state.json`` match the version shown, after a crash between the switches.

    Call under the publish lock. Returns plain words for what was repaired (empty: nothing was needed).
    """
    done: list[str] = []
    if publish.repair_live(config):
        done.append("live/current now names the live revision that is shown")
    shown = _shown_layer(config)
    current = publish.live_current(config)
    state = publish.read_live_state(config)
    if shown is None or current is None:
        return done
    if shown.get("kind") == "live" and shown.get("revision") == current:
        if state is None or state["state"] != "live":
            with contextlib.suppress(OSError, EasyUIError):
                publish.write_live_state(config, "live", None, [])
                done.append("live/state.json says the live revision is shown")
    elif shown.get("kind") == "repo" and state is not None and state["state"] == "live":
        # A change to the project's own files was switched in, but live/current was not removed yet.
        with contextlib.suppress(OSError, EasyUIError):
            publish.set_live_current(config, None)
            _remove_state(config)
            done.append("the live layer that is no longer shown was closed")
    return done


def _remove_state(config: AppConfig) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.unlink(publish.live_dir(config) / "state.json")


def _tree_bytes(folder: Path) -> int:
    total = 0
    for root, dirs, files in os.walk(folder, followlinks=False):
        for name in files + dirs:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(root, name)).st_size
    return total


def _remove_tree(folder: Path) -> None:
    for root, dirs, _files in os.walk(folder, followlinks=False):
        for d in dirs:
            p = Path(root) / d
            if not p.is_symlink():
                with contextlib.suppress(OSError):
                    os.chmod(p, 0o700)
    with contextlib.suppress(OSError):
        os.chmod(folder, 0o700)
    shutil.rmtree(folder, ignore_errors=True)


def _needed_revisions(config: AppConfig) -> set[int]:
    need = set()
    current = publish.live_current(config)
    if current is not None:
        need.add(current)
    for v in publish.list_versions(config)["versions"]:
        got = v.get("layer") or {}
        if got.get("kind") == "live" and isinstance(got.get("revision"), int):
            need.add(got["revision"])
    return need


def prune_revisions(config: AppConfig, *, extra_bytes: int = 0) -> list[int]:
    """Remove revisions nothing needs: beyond the newest ``KEEP_REVISIONS``, and the oldest while ``live/`` plus
    ``extra_bytes`` is over ``MAX_LIVE_BYTES``. Never one a kept version shows or ``live/current`` names."""
    nums = publish.revision_numbers(config)
    need = _needed_revisions(config)
    removed: list[int] = []
    newest = set(nums[-KEEP_REVISIONS:])
    for n in nums:
        if n not in newest and n not in need:
            _remove_tree(publish.revision_dir(config, n))
            removed.append(n)
    live = publish.live_dir(config)
    if live.is_dir():
        for n in [n for n in nums if n not in removed and n not in need]:
            if _tree_bytes(live) + extra_bytes <= MAX_LIVE_BYTES:
                break
            _remove_tree(publish.revision_dir(config, n))
            removed.append(n)
    return removed


def _make_room(config: AppConfig, incoming: int) -> None:
    prune_revisions(config, extra_bytes=incoming)
    live = publish.live_dir(config)
    used = _tree_bytes(live) if live.is_dir() else 0
    if used + incoming > MAX_LIVE_BYTES:
        raise Refused(f"The live edits of {config.name} would take more than {MAX_LIVE_BYTES // (1024 * 1024)} MB on "
                      "the server, and every older revision is still needed, so nothing was changed.",
                      hint="Make the layer smaller (fewer or smaller pictures), or go back to the project's own "
                      "dashboards with: mes dashboards rollback --to-repo",
                      code="live_storage_full")


# ---------------------------------------------------------------- checking and samples


def _check_folder(config: AppConfig, folder: Path) -> tuple[Any, list[dict[str, Any]], list[dict[str, Any]]]:
    """Compose ``folder`` as the project layer, exactly as ``easy-ui publish`` does, and check it against the current
    data. Returns ``(composition, dashboards, warnings)``; raises ``SpecError`` (``invalid_dashboards``)."""
    current = bundle.require_current(config.state)
    comp = publish._composed(config, current, layer_dir=folder, label=_CHECK_LABEL)
    problems = list(comp.problems)
    for d in comp.dashboards:
        problems.extend(d.errors)
    look = styles.check(styles.read_project_look(config, comp.apps, layer_dir=folder,
                                                 label_prefix=f"{_CHECK_LABEL}/"))
    problems.extend(look.errors)
    if not comp.dashboards and not problems:
        raise NotFound("The layer holds no dashboards, and the apps have none, so there is nothing to show; nothing "
                       "was changed.", hint="Put at least one file in dashboards/.", code="no_dashboards")
    if len(comp.dashboards) > publish.MAX_DASHBOARDS:
        raise publish._too_many(len(comp.dashboards))
    if problems:
        raise _invalid(problems, _CHECK_LABEL)
    dashboards = [{"slug": d.slug, "title": d.title, "ok": bool(d.ok)} for d in comp.dashboards]
    warnings = _relative([*comp.warnings, *[w for d in comp.dashboards for w in d.warnings], *look.warnings],
                         _CHECK_LABEL)
    return comp, dashboards, warnings


def _cell(v: Any) -> Any:
    if isinstance(v, str) and len(v) > MAX_SAMPLE_TEXT:
        return v[:MAX_SAMPLE_TEXT]
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    return str(v)[:MAX_SAMPLE_TEXT]


def _samples(dashes: dict[str, Any], slugs: list[str], rows: int, bundle_path: Path) -> dict[str, Any]:
    """The first ``rows`` rows of each query of each dashboard in ``slugs`` (default control values), at most
    ``MAX_SAMPLE_ROWS`` together; a query that fails is left out (the checks already named its problem)."""
    out: dict[str, Any] = {}
    left = MAX_SAMPLE_ROWS
    for slug in slugs:
        dash = dashes.get(slug)
        if dash is None or left <= 0:
            continue
        got: dict[str, Any] = {}
        for name in dash.queries:
            if left <= 0:
                break
            limits = dataclasses.replace(sandbox.DEFAULT_LIMITS, max_rows=min(rows, left))
            res = spec.run_queries(dash, [name], None, bundle_path=bundle_path, limits=limits, errors="inline")
            r = res["results"].get(name) or {}
            if "error" in r:
                continue
            body = [[_cell(v) for v in row] for row in r.get("rows", [])[: min(rows, left)]]
            left -= len(body)
            got[name] = {"columns": [str(c) for c in r.get("columns", [])], "rows": body,
                         "truncated": bool(r.get("truncated")) or len(r.get("rows", [])) > len(body)}
        out[slug] = got
    return out


def _published_dashboards(config: AppConfig, slugs: list[str]) -> dict[str, Any]:
    out = {}
    for slug in slugs:
        with contextlib.suppress(EasyUIError):
            out[slug] = publish.load_published_dashboard(config, slug)
    return out


# ---------------------------------------------------------------- push


def _read_archive(stream: Any, project: str) -> layer.Layer:
    return layer.read_layer(stream, project=project)


def _publish_revision(config: AppConfig, files: dict[str, bytes], *, origin: str, by: str, note: str | None,
                      archive_sha256: str | None, now: _dt.datetime | None,
                      repo: dict[str, bytes], started: float) -> tuple[int, dict[str, Any], int | None]:
    """Save ``files`` as the next revision and show it (call under the lock, inside a check budget).

    Returns ``(revision, publish answer, parent)``. When anything fails before the version is switched, the new
    revision is removed again and nothing shows.
    """
    release = publish.release_number(config)
    parent = publish.live_current(config)
    _make_room(config, sum(len(d) for d in files.values()))
    live_dir = publish.live_dir(config)
    made = [d for d in (live_dir, live_dir / "revisions") if not os.path.lexists(d)]
    r = publish.write_revision(config, files, origin=origin, by=by, parent=parent,
                               base=publish.make_base(repo, release), note=note, archive_sha256=archive_sha256,
                               now=now)
    meta = publish.make_layer_meta("live", revision=r, release=release, by=by)

    def undo() -> None:
        _remove_tree(publish.revision_dir(config, r))
        for d in reversed(made):  # folders this push made, so a refused push leaves nothing behind
            with contextlib.suppress(OSError):
                os.rmdir(d)

    try:
        res = publish.publish(config, note=note, now=now, layer_dir=publish.revision_tree(config, r), layer_meta=meta,
                              why=f"live {origin}", before_switch=lambda: _within_total(started))
    except SpecError as e:
        undo()
        raise _invalid(list(e.problems or []) or [{"file": None, "problem": e.message}], f"live revision {r}") from None
    except NoData:
        undo()
        raise _no_data() from None
    except BaseException:
        shown = _shown_layer(config)
        if shown is not None and shown.get("kind") == "live" and shown.get("revision") == r:
            # The version was switched before the failure: the revision is what people see, so it stays and
            # live/current names it (removing it would leave a page nobody could account for or pull).
            with contextlib.suppress(OSError, EasyUIError):
                publish.set_live_current(config, r)
                publish.write_live_state(config, "live", None, [])
        else:
            undo()
        raise
    publish.set_live_current(config, r)
    publish.write_live_state(config, "live", None, [])
    with contextlib.suppress(OSError, EasyUIError):
        prune_revisions(config)
    return r, res, parent


def _rules(config: AppConfig, files: dict[str, bytes], repo: dict[str, bytes]) -> None:
    problems = layer.check_live_rules(files, known=publish.release_known(config, repo))
    if problems:
        first = problems[0]
        more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
        raise Refused(f"Nothing was changed, because {first['problem']}{more}", hint=first.get("hint"),
                      code=first.get("code") or "live_rule", problems=problems)


def push(config: AppConfig, stream: Any, *, by: str, base: Any = _UNSET, note: str | None = None,
         dry_run: bool = False, samples: int = 0, now: _dt.datetime | None = None) -> dict[str, Any]:
    """Check a layer archive and, unless ``dry_run``, show it as the next live revision (module docstring)."""
    by = _check_by(by)
    note = publish._check_note(note)
    samples = _range(samples, "--samples", 0, MAX_SAMPLES)
    wanted_base = _UNSET if base is _UNSET else _base_value(base)
    _require_immediate(config)
    got = _read_archive(stream, config.name)
    files = got.files
    if wanted_base is _UNSET:
        wanted_base = got.base_revision
    with _changing(config):
        started = time.monotonic()
        current = publish.live_current(config)
        if wanted_base != current:
            who = None
            with contextlib.suppress(EasyUIError):
                who = publish.read_revision(config, current)["by"] if current is not None else None
            if current is None:
                msg = (f"The live layer you started from (revision {wanted_base}) is no longer in use: the project's "
                       "own dashboards are shown now, so nothing was changed.")
            else:
                msg = (f"The live dashboards changed since your pull: revision {current}"
                       f"{f' by {who}' if who else ''} is the newest, so nothing was changed.")
            raise LiveChanged(msg, revision=current, by=who,
                              hint="Pull again (mes dashboards pull), make your change there, and push again.")
        repo = _repo_files(config)
        before = publish.revision_files(config, current) if current is not None else repo
        changed = _changes(before, files)
        shown = _live_shown(config)
        shown_tree = (publish.read_revision(config, shown)["tree_sha256"] if shown is not None
                      else layer.tree_sha256(repo) if current is None and _shown_layer(config) is not None else None)
        answer: dict[str, Any] = {"project": config.name, "dry_run": bool(dry_run), "changed": changed}
        if shown_tree == got.tree_sha256:
            version = publish.current_version(config)
            answer.update(state="unchanged", revision=shown, parent=shown, version=version, previous_version=version,
                          changed=[], dashboards=[], warnings=[], samples={},
                          message="These dashboards are already the ones shown, so nothing was changed.")
            return answer
        _rules(config, files, repo)
        try:
            current_bundle = bundle.require_current(config.state)
        except NoData:
            raise _no_data() from None
        slugs = _changed_slugs(changed)
        with _check_budget():
            if dry_run:
                with tempfile.TemporaryDirectory(prefix="easyui-live-") as tmp:
                    folder = Path(tmp) / "tree"
                    _write_tree(folder, files)
                    comp, dashboards, warnings = _check_folder(config, folder)
                    _within_total(started)
                    dashes = {d.slug: d.dashboard for d in comp.dashboards if d.dashboard is not None}
                    found = _samples(dashes, slugs, samples, current_bundle) if samples else {}
                answer.update(state="checked", revision=None, parent=current, version=None,
                              previous_version=publish.current_version(config), dashboards=dashboards,
                              warnings=warnings, samples=found,
                              message=f"The layer passed every check against the current data ({len(dashboards)} "
                              "dashboard" + ("s" if len(dashboards) != 1 else "") + "); nothing was changed.")
                return answer
            r, res, parent = _publish_revision(config, files, origin="push", by=by, note=note,
                                               archive_sha256=got.archive_sha256, now=now, repo=repo,
                                               started=started)
            found = _samples(_published_dashboards(config, slugs), slugs, samples, current_bundle) if samples else {}
    dashboards = [{"slug": d["slug"], "title": d.get("title"), "ok": True} for d in res["dashboards"]]
    answer.update(state="live", revision=r, parent=parent, version=res["version"], previous_version=res["previous"],
                  dashboards=dashboards, warnings=_relative(res.get("warnings"), f"live revision {r}"), samples=found,
                  message=f"Live revision {r} is shown as version {res['version']}. Open pages update within a minute.")
    return answer


def _write_tree(folder: Path, files: dict[str, bytes]) -> None:
    folder.mkdir(mode=0o700, parents=True)
    for rel in sorted(files):
        target = folder.joinpath(*rel.split("/"))
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            os.write(fd, files[rel])
        finally:
            os.close(fd)


# ---------------------------------------------------------------- status, tables, pull, revisions


def status(config: AppConfig) -> dict[str, Any]:
    """Whether live edits are on, which layer is shown, and how the live layer differs from the project's files."""
    current = publish.live_current(config)
    shown = _shown_layer(config)
    version = publish.current_version(config)
    state = publish.read_live_state(config)
    live: dict[str, Any] = {"state": "none", "revision": None, "since": None, "by": None, "differs_from_repo": [],
                            "suspended_because": None, "problems": []}
    rec: dict[str, Any] | None = None
    if current is not None:
        live["revision"] = current
        try:
            rec = publish.read_revision(config, current)
            files = publish.revision_files(config, current, rec)
        except EasyUIError as e:
            live.update(state="suspended", suspended_because="the live layer could not be read",
                        problems=[{"file": None, "line": None, "where": "", "problem": e.message, "hint": e.hint,
                                   "level": "error"}])
        else:
            live["by"] = rec["by"]
            live["differs_from_repo"] = [c["path"] for c in _changes(_repo_files(config), files)]
            if _live_shown(config) == current and config.live == "immediate":
                live.update(state="live", since=(shown or {}).get("published_at") or rec.get("made_at"))
            else:
                because = (state or {}).get("because") if (state or {}).get("state") == "suspended" else None
                if config.live != "immediate":
                    because = 'live edits are switched off ([ui] live is not "immediate")'
                live.update(state="suspended", since=rec.get("made_at"),
                            suspended_because=because or "the live edits are not the version shown",
                            problems=list((state or {}).get("problems") or []))
    answer = {"project": config.name, "mode": config.live, "release": publish.release_number(config), "live": live,
              "version": {"current": version, "layer": (shown or {}).get("kind")}}
    answer["message"] = _status_words(config, live)
    return answer


def _status_words(config: AppConfig, live: dict[str, Any]) -> str:
    r, n = live["revision"], len(live["differs_from_repo"])
    files = f"{n} file{'s' if n != 1 else ''}"
    if config.live != "immediate":
        if r is None:
            return "Live edits are switched off; the project's own dashboards are shown."
        return f"Live edits are switched off; live revision {r} is kept on the server but not shown."
    if live["state"] == "none":
        return "Live edits are on. The project's own dashboards are shown; there are no live edits."
    if live["state"] == "live":
        who = f" (by {live['by']})" if live["by"] else ""
        return f"Live edits are on. Live revision {r}{who} is shown; it differs from the project's files in {files}."
    return f"Live edits are on, but live revision {r} is not shown: {live['suspended_because']}."


def tables(config: AppConfig, *, samples: int = MAX_TABLE_SAMPLES) -> dict[str, Any]:
    """The tables dashboards can read (the current data), their columns and a few sample values."""
    samples = _range(samples, "--samples", 0, MAX_TABLE_SAMPLES)
    try:
        current = bundle.require_current(config.state)
    except NoData:
        raise _no_data() from None
    out = []
    for t in bundle.describe_tables(current, samples=samples):
        out.append({"name": t["name"], "kind": t.get("kind"), "rows": t.get("rows"),
                    "columns": [{"name": c["name"], "type": c.get("type") or None,
                                 "samples": [_cell(v) for v in c.get("samples") or []][:samples]}
                                for c in t.get("columns") or []]})
    built = bundle.bundle_info(current).get("built_at")
    return {"project": config.name, "as_of": built if isinstance(built, str) else None, "tables": out}


def pull(config: AppConfig, revision: Any = "current") -> tuple[dict[str, Any], bytes]:
    """The layer archive of the live layer (``"current"``: the live layer when there is one, else the project's own
    files), of the project's own files (``"repo"``) or of one revision."""
    if revision == "current":
        number, files = _effective(config)
    elif revision == "repo":
        number, files = None, _repo_files(config)
    else:
        number = _number(revision, "--revision")
        if number not in publish.revision_numbers(config):
            raise NotFound(f"There is no live revision {number}.",
                           hint="See the revisions with: mes dashboards versions", code="no_revision")
        files = publish.revision_files(config, number)
    archive = layer.write_layer(files, {"project": config.name, "base_revision": number})
    answer = {"project": config.name, "revision": number, "layer": "live" if number is not None else "repo",
              "tree_sha256": layer.tree_sha256(files), "archive_sha256": publish._sha256(archive),
              "archive_bytes": len(archive), "files": len(files)}
    return answer, archive


def _rollback_problem(v: dict[str, Any], shown_before: set[int], release: int | None) -> str | None:
    if not v.get("ok") or v.get("layer") is None:
        return "version_damaged"
    if v["version"] not in shown_before:
        return "never_shown"
    rel = v["layer"].get("release")
    if release is not None and rel is not None and rel != release:
        return "other_release"
    if release is not None and rel is None and v["layer"].get("kind") == "live":
        return "other_release"
    return None


def revisions(config: AppConfig, *, limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    """The published versions and the live revisions, newest first, with what each version may be rolled back to."""
    limit = _range(limit, "--limit", 1, MAX_LIMIT)
    listed = publish.list_versions(config)
    shown_before = {s["version"] for s in publish.read_history(config)["switches"]}
    release = publish.release_number(config)
    versions = []
    for v in listed["versions"][:limit]:
        problem = _rollback_problem(v, shown_before, release)
        versions.append({"version": v["version"], "current": v["current"], "published_at": v.get("published_at"),
                         "layer": v.get("layer"), "can_roll_back": not v["current"] and problem is None,
                         "dashboards": v.get("dashboards") or []})
    current = publish.live_current(config)
    revs = []
    for n in reversed(publish.revision_numbers(config)[-limit:]):
        try:
            rec = publish.read_revision(config, n)
        except EasyUIError:
            continue
        revs.append({"revision": n, "parent": rec.get("parent"), "origin": rec["origin"], "made_at": rec.get("made_at"),
                     "by": rec["by"], "note": rec.get("note"), "tree_sha256": rec["tree_sha256"],
                     "state": "live" if n == current else "old"})
    return {"project": config.name, "current": listed["current"], "versions": versions, "revisions": revs}


# ---------------------------------------------------------------- rollback


def _refuse_version(code: str, version: int) -> Refused:
    words = {
        "never_shown": (f"Version {version} was never the one shown, so easy-ui does not switch to it.",
                        "Pick a version that was shown before (see: mes dashboards versions), or use --to-revision or "
                        "--to-repo."),
        "other_release": (f"Version {version} was published under another release of the project, so it would show "
                          "the apps' dashboards as they were then; nothing was changed.",
                          "Use --to-revision N (the live edits checked against this release) or --to-repo."),
        "version_damaged": (f"Version {version} was changed or damaged after it was published, so easy-ui does not "
                            "use it; nothing was changed.", "Pick another version, or use --to-revision or --to-repo."),
    }
    message, hint = words[code]
    return Refused(message, hint=hint, code=code)


def _revalidate(config: AppConfig, version: int) -> None:
    """Version ``version``'s files still match their hashes and its queries still pass against the current data."""
    vdir = publish._versions_dir(config.state) / str(version)
    try:
        manifest = publish._verify_version(vdir)
    except EasyUIError:
        raise _refuse_version("version_damaged", version) from None
    try:
        current = bundle.require_current(config.state)
    except NoData:
        raise _no_data() from None
    problems: list[dict[str, Any]] = []
    for entry in manifest["dashboards"]:
        data = publish._read_version_file(vdir, entry)
        dash = spec.loads(data.decode("utf-8"), slug=entry["slug"], file=f"dashboards/{entry['slug']}.yaml")
        errors, _warnings = spec.check_with_data(dash, current)
        problems.extend(p.to_dict() for p in errors)
    if problems:
        raise SpecError(f"Version {version}'s queries no longer pass against the current data, so it was not shown "
                        f"again: {problems[0].get('problem')}",
                        hint="Use --to-revision N or --to-repo, or push a corrected layer.", code="version_invalid",
                        problems=problems)


def rollback(config: AppConfig, *, version: Any = None, revision: Any = None, repo: bool = False, by: str,
             note: str | None = None, now: _dt.datetime | None = None) -> dict[str, Any]:
    """Show an earlier version, a revision's files again, or the project's own files (module docstring)."""
    by = _check_by(by)
    note = publish._check_note(note)
    if sum(x is not None and x is not False for x in (version, revision, repo or None)) != 1:
        raise UsageError("rollback needs exactly one of --version N, --revision N or --repo.",
                         hint="For example: easy-ui live rollback --repo --by coach-laptop")
    _require_immediate(config)
    with _changing(config), _check_budget():
        started = time.monotonic()
        before = publish.current_version(config)
        if repo:
            return _rollback_repo(config, by=by, note=note, now=now, before=before)
        if revision is not None:
            return _rollback_revision(config, _number(revision, "--revision"), by=by, note=note, now=now,
                                      before=before, started=started)
        return _rollback_version(config, _number(version, "--version"), by=by, now=now, before=before)


def _rollback_answer(config: AppConfig, version: int | None, before: int | None, revision: int | None,
                     message: str) -> dict[str, Any]:
    return {"project": config.name, "version": version, "previous_version": before, "revision": revision,
            "layer": "live" if revision is not None else "repo", "message": message}


def _rollback_repo(config: AppConfig, *, by: str, note: str | None, now: _dt.datetime | None,
                   before: int | None) -> dict[str, Any]:
    release = publish.release_number(config)
    meta = publish.make_layer_meta("repo", release=release, by=by)
    try:
        res = publish.publish(config, note=note, now=now, layer_dir=Path(config.app_dir) / "ui", layer_meta=meta,
                              why="live rollback")
    except NoData:
        raise _no_data() from None
    except SpecError as e:
        raise _invalid(list(e.problems or []), "live layer", "the project's own files") from None
    publish.set_live_current(config, None)
    _remove_state(config)
    return _rollback_answer(config, res["version"], before, None,
                            f"The project's own dashboards are shown again (version {res['version']}); the live "
                            "edits are kept on the server as old revisions.")


def _rollback_revision(config: AppConfig, number: int, *, by: str, note: str | None, now: _dt.datetime | None,
                       before: int | None, started: float) -> dict[str, Any]:
    if number not in publish.revision_numbers(config):
        raise NotFound(f"There is no live revision {number}.", hint="See the revisions with: mes dashboards versions",
                       code="no_revision")
    files = publish.revision_files(config, number)
    repo = _repo_files(config)
    shown = _live_shown(config)
    if shown is not None and publish.read_revision(config, shown)["tree_sha256"] == layer.tree_sha256(files):
        return _rollback_answer(config, before, before, shown,
                                f"The files of revision {number} are already the ones shown, so nothing was changed.")
    _rules(config, files, repo)
    try:
        bundle.require_current(config.state)
    except NoData:
        raise _no_data() from None
    r, res, _parent = _publish_revision(config, files, origin="rollback", by=by,
                                        note=note or f"back to revision {number}", archive_sha256=None, now=now,
                                        repo=repo, started=started)
    return _rollback_answer(config, res["version"], before, r,
                            f"The files of revision {number} are shown again, as live revision {r} (version "
                            f"{res['version']}). Open pages update within a minute.")


def _rollback_version(config: AppConfig, number: int, *, by: str, now: _dt.datetime | None,
                      before: int | None) -> dict[str, Any]:
    listed = {v["version"]: v for v in publish.list_versions(config)["versions"]}
    if number not in listed:
        raise NotFound(f"There is no published version {number}.",
                       hint="See the versions with: mes dashboards versions", code="no_version")
    v = listed[number]
    if v["current"]:
        rev = (v.get("layer") or {}).get("revision")
        return _rollback_answer(config, number, before, rev, f"Version {number} is already the one shown, so nothing "
                                "was changed.")
    shown_before = {s["version"] for s in publish.read_history(config)["switches"]}
    problem = _rollback_problem(v, shown_before, publish.release_number(config))
    if problem:
        raise _refuse_version(problem, number)
    target = v["layer"].get("revision") if v["layer"].get("kind") == "live" else None
    if target is not None:
        publish.revision_files(config, target)  # damaged: PublishedDamaged, nothing switched
    _revalidate(config, number)
    publish.rollback(config, number, now=now, by=by, why="live rollback")
    if target is None:
        publish.set_live_current(config, None)
        _remove_state(config)
        words = f"Version {number} (the project's own dashboards) is shown again."
    else:
        publish.set_live_current(config, target)
        publish.write_live_state(config, "live", None, [])
        words = f"Version {number} (live revision {target}) is shown again. Open pages update within a minute."
    return _rollback_answer(config, number, before, target, words)


# ---------------------------------------------------------------- command line


def _config(args: argparse.Namespace) -> AppConfig:
    from easyui.cli import load_config  # noqa: PLC0415 - the cli imports this module

    return load_config(args)


def _problem_lines(answer: dict[str, Any]) -> list[str]:
    lines = []
    for w in (answer.get("warnings") or [])[:20]:
        lines.append(f"  warning: {w.get('file') or ''}: {w.get('problem')}")
    return lines


def _open_archive(value: str) -> Any:
    import sys  # noqa: PLC0415

    if value == "-":
        return sys.stdin.buffer
    try:
        fd = os.open(value, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    except OSError:
        raise NotFound(f"The layer archive {paths.display_path(value)} could not be opened (missing, or a link).",
                       hint="Give the archive's file with --archive PATH, or - for standard input.",
                       code="no_archive") from None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise Refused("The layer archive is not a plain file.", hint="Give a plain file with --archive PATH.",
                      code="layer_not_archive")
    return os.fdopen(fd, "rb")


def _cmd_push(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    cfg = _config(args)
    stream = _open_archive(args.archive)
    try:
        res = push(cfg, stream, by=args.by, base=_UNSET if args.base is None else args.base, note=args.note,
                   dry_run=args.dry_run, samples=args.samples)
    finally:
        if args.archive != "-":
            stream.close()
    lines = [res["message"]]
    for c in res["changed"][:30]:
        lines.append(f"  {c['change']}: {c['path']}")
    lines += _problem_lines(res)
    if res["state"] == "live" and res.get("previous_version"):
        lines.append(f"To undo: easy-ui live rollback --version {res['previous_version']} --by {args.by}")
    return Result(res, "\n".join(lines))


def _cmd_status(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    res = status(_config(args))
    lines = [res["message"]]
    if res["live"]["differs_from_repo"]:
        lines.append("Differs from the project's files: " + ", ".join(res["live"]["differs_from_repo"][:20]))
    for p in res["live"]["problems"][:5]:
        lines.append(f"  problem: {p.get('file') or ''}: {p.get('problem')}")
    return Result(res, "\n".join(lines))


def _cmd_tables(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    res = tables(_config(args), samples=args.samples)
    lines = ["Tables the dashboards can read (the current data):"]
    for t in res["tables"]:
        lines.append(f"  {t['name']} ({t['rows']} rows): " + ", ".join(c["name"] for c in t["columns"]))
    return Result(res, "\n".join(lines))


def _write_out(value: str, data: bytes) -> None:
    try:
        fd = os.open(value, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_CLOEXEC", 0), 0o600)
    except OSError as e:
        raise Refused(f"The layer could not be written to {paths.display_path(value)} ({(e.strerror or '').lower()}).",
                      hint="Give a new file in a folder this account may write, and not a link.",
                      code="out_refused") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Refused("The layer can only be written to a plain file.", hint="Give a new file with --out PATH.",
                          code="out_refused")
        os.write(fd, data)
    finally:
        os.close(fd)


def _cmd_pull(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    if args.out == "-":
        raise UsageError("pull writes the layer to a file, not to the standard output (which holds the answer).",
                         hint="Give a file with --out PATH.")
    res, archive = pull(_config(args), args.revision)
    _write_out(args.out, archive)
    what = f"live revision {res['revision']}" if res["revision"] is not None else "the project's own dashboard files"
    return Result(res, f"Wrote {what} ({res['files']} files) to {paths.display_path(args.out)}.")


def _cmd_revisions(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    res = revisions(_config(args), limit=args.limit)
    lines = ["Versions (newest first; * is the one shown):"]
    for v in res["versions"]:
        got = v.get("layer") or {}
        what = f"live revision {got.get('revision')}" if got.get("kind") == "live" else "the project's files"
        lines.append(f"{'* ' if v['current'] else '  '}{v['version']:>4}  {v.get('published_at') or ''}  {what}"
                     + ("" if v["can_roll_back"] or v["current"] else "  (cannot go back to it)"))
    lines.append("Live revisions (newest first):")
    for r in res["revisions"]:
        note = f'  "{r["note"]}"' if r.get("note") else ""
        lines.append(f"{'* ' if r['state'] == 'live' else '  '}{r['revision']:>4}  {r.get('made_at') or ''}  "
                     f"{r['origin']} by {r['by']}{note}")
    if not res["revisions"]:
        lines.append("  (none)")
    return Result(res, "\n".join(lines))


def _cmd_rollback(args: argparse.Namespace) -> Any:
    from easyui.cli import Result  # noqa: PLC0415

    res = rollback(_config(args), version=args.version, revision=args.revision, repo=args.repo, by=args.by,
                   note=args.note)
    return Result(res, res["message"])


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        "live", help="Change the dashboards on the server at once (run for a dashboards key).",
        description="Live dashboards: a layer of dashboard files a dashboards (ui) key sends, checked like a publish "
        "and shown at once, kept as numbered revisions. my-easy-software runs these commands for its "
        "mes dashboards commands; they also work by hand.")
    sub = p.add_subparsers(dest="live_command", metavar="<push|status|tables|pull|revisions|rollback>")

    s = sub.add_parser("push", help="Check a layer archive and show it (or only check it with --dry-run).")
    s.add_argument("--archive", required=True, metavar="PATH", help="the layer archive (easy-ui/layer-v1), or - for "
                   "standard input")
    s.add_argument("--by", required=True, metavar="NAME", help="the dashboards key's name")
    s.add_argument("--base", metavar="N|none", help="the live revision the layer was pulled from (default: the "
                   "archive's own), none for the project's own files")
    s.add_argument("--note", help=f"a short note kept with the revision (up to {publish.MAX_NOTE_LENGTH} characters)")
    s.add_argument("--dry-run", action="store_true", help="check everything against the current data, change nothing")
    s.add_argument("--samples", type=int, default=0, metavar="N",
                   help=f"the first N rows of each query of each changed dashboard (0-{MAX_SAMPLES})")
    s.set_defaults(func=_cmd_push)

    s = sub.add_parser("status", help="Whether live edits are on and which layer is shown.")
    s.set_defaults(func=_cmd_status)

    s = sub.add_parser("tables", help="The tables dashboards can read, with a few sample values.")
    s.add_argument("--samples", type=int, default=MAX_TABLE_SAMPLES, metavar="N",
                   help=f"sample values per column (0-{MAX_TABLE_SAMPLES})")
    s.set_defaults(func=_cmd_tables)

    s = sub.add_parser("pull", help="Write the live layer (or the project's files, or a revision) as a layer archive.")
    s.add_argument("--revision", default="current", metavar="N|repo|current",
                   help="which layer: current (default: the live layer, else the project's files), repo, or a number")
    s.add_argument("--out", required=True, metavar="PATH", help="the file to write the archive to")
    s.set_defaults(func=_cmd_pull)

    s = sub.add_parser("revisions", help="The published versions and the live revisions.")
    s.add_argument("--limit", type=int, default=DEFAULT_LIMIT, metavar="N", help=f"at most N of each (1-{MAX_LIMIT})")
    s.set_defaults(func=_cmd_revisions)

    s = sub.add_parser("rollback", help="Show an earlier version, a revision again, or the project's own files.")
    which = s.add_mutually_exclusive_group(required=True)
    which.add_argument("--version", metavar="N", help="a version that was shown before, under this release")
    which.add_argument("--revision", metavar="N", help="a live revision, published again through every check")
    which.add_argument("--repo", action="store_true", help="the project's own dashboard files; ends the live layer")
    s.add_argument("--by", required=True, metavar="NAME", help="the dashboards key's name")
    s.add_argument("--note", help="a short note kept with the change")
    s.set_defaults(func=_cmd_rollback)

    def no_command(args: argparse.Namespace) -> Any:
        raise UsageError("Say what to do: push, status, tables, pull, revisions or rollback.",
                         hint="For example: easy-ui live status")

    p.set_defaults(func=no_command)
