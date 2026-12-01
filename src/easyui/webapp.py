"""What makes a project's dashboards a home-screen web app: the manifest, the icons and the offline shell.

Phones ask for these without a sign-in, so each holds only what the sign-in
page already shows: the project's title and colours. No dashboard names, no
data.

The manifest (``/manifest.webmanifest``) names the app after ``[project]
title``, and colours it with the published theme's light ``background``
(easy-ui's ``#f3f5f7`` without one). Its icons are easy-ui's mark on the
project's accent (the published theme's light ``accent``, else ``[ui] accent``,
else easy-ui's blue), drawn by ``easyui.appicon``; only the four fixed icons
of ``ICONS`` exist, so no size from an address is ever parsed.

The service worker (``/sw.js``) comes from a fixed template with no project
input in it. It keeps an offline copy of easy-ui's own page code only (``./``
and every file under ``web/assets/``, the same for every project and every
person), so a home-screen app opened while the private network is off shows
"cannot be reached" instead of a blank system error. It never touches
``api/``, ``ui/``, the manifest, the icons or itself; assets are network-first,
pages wait 8 seconds for the server before the offline copy is used, and a
response is kept only when it is a ``200``, same-origin, ``basic`` answer for a
path in the shell list. Its version is a hash of every file under ``web/``, so
any change to the page code makes a new cache and drops the old ones. With
the offline shell switched off (``enabled=False``) the worker served deletes
its caches and unregisters itself.

Public API
----------
``MANIFEST_PATH`` (``"manifest.webmanifest"``), ``MANIFEST_TYPE``, ``SERVICE_WORKER_PATH`` (``"sw.js"``),
``SERVICE_WORKER_TYPE``, ``ICON_TYPE``, ``DEFAULT_BACKGROUND``, ``SHORT_NAME_MAX`` (12),
``CACHE_PREFIX`` (``"easyui-shell-"``), ``NAVIGATION_TIMEOUT_MS`` (8000).
``ICONS``   served path -> ``(size, maskable)``: ``app-icon-180.png``, ``app-icon-192.png``,
    ``app-icon-512.png``, ``app-icon-maskable-512.png``.
``manifest(config, published) -> dict``   ``config`` is an ``AppConfig`` (``name``, ``title``, ``accent``);
    ``published`` is the published ``StyleSet`` (anything with ``.theme.data``) or None.
``short_name(title) -> str``   the title cut at a word boundary to 12 characters.
``colours(config, published) -> {"accent", "ink", "background"}``   what the manifest and icons use
    (a server keys its icon cache on it).
``icon(size, maskable, config, published) -> bytes``   one of the four ``ICONS`` as PNG; ``ValueError``
    for any other size.
``shell_files(web_dir) -> list[str]``   ``"./"`` and ``assets/...`` paths the worker keeps.
``shell_version(web_dir) -> str``   16 hex: sha256 over every file under ``web_dir``.
``service_worker(web_dir, enabled) -> bytes``   the worker's JavaScript.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from easyui import appicon

MANIFEST_PATH = "manifest.webmanifest"
MANIFEST_TYPE = "application/manifest+json"
SERVICE_WORKER_PATH = "sw.js"
SERVICE_WORKER_TYPE = "text/javascript; charset=utf-8"
ICON_TYPE = "image/png"
DEFAULT_BACKGROUND = "#f3f5f7"
SHORT_NAME_MAX = 12
CACHE_PREFIX = "easyui-shell-"
NAVIGATION_TIMEOUT_MS = 8000
ICONS: dict[str, tuple[int, bool]] = {
    "app-icon-180.png": (180, False),
    "app-icon-192.png": (192, False),
    "app-icon-512.png": (512, False),
    "app-icon-maskable-512.png": (512, True),
}
# Paths (relative to the app's address) the worker never answers: signed-in content, and the public files that must
# always come fresh from the server.
NETWORK_ONLY_PREFIXES = ("api/", "ui/", "manifest", "app-icon", "sw.js")


# ---------------------------------------------------------------- colours and names


def _theme_colours(published: Any) -> dict[str, Any]:
    theme = getattr(published, "theme", None)
    data = getattr(theme, "data", None)
    got = data.get("colors") if isinstance(data, dict) else None
    return got if isinstance(got, dict) else {}


def _colour(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return appicon.hex_colour(value, "colour")
    except ValueError:
        return None


def colours(config: Any, published: Any) -> dict[str, str]:
    """The accent, the mark's dark ink and the page background the manifest and icons use."""
    theme = _theme_colours(published)
    accent = _colour(theme.get("accent")) or _colour(getattr(config, "accent", None)) or appicon.DEFAULT_ACCENT
    return {
        "accent": accent,
        "ink": _colour(theme.get("text")) or appicon.DEFAULT_INK,
        "background": _colour(theme.get("background")) or DEFAULT_BACKGROUND,
    }


def short_name(title: str) -> str:
    """The title cut at a word boundary to at most 12 characters (a first word longer than that is cut)."""
    title = " ".join(str(title).split())
    if len(title) <= SHORT_NAME_MAX:
        return title
    cut = title[:SHORT_NAME_MAX + 1].rsplit(" ", 1)[0] if " " in title[:SHORT_NAME_MAX + 1] else ""
    return cut.rstrip(" -,.;:") or title[:SHORT_NAME_MAX].rstrip()


def manifest(config: Any, published: Any) -> dict[str, Any]:
    """The web app manifest: public, so only the title and colours (never dashboard names)."""
    title = " ".join(str(getattr(config, "title", None) or getattr(config, "name", "")).split())
    c = colours(config, published)
    return {
        "id": "./",
        "name": title,
        "short_name": short_name(title),
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "orientation": "any",
        "background_color": c["background"],
        "theme_color": c["background"],
        "lang": "en",
        "icons": [
            {"src": path, "sizes": f"{size}x{size}", "type": ICON_TYPE, "purpose": "maskable" if maskable else "any"}
            for path, (size, maskable) in ICONS.items() if size != 180
        ],
    }


def icon(size: int, maskable: bool, config: Any, published: Any) -> bytes:
    """One of the four served icons, in the project's accent."""
    if (size, bool(maskable)) not in ICONS.values():
        raise ValueError(f"easy-ui serves only the icons {', '.join(ICONS)}, not {size} px "
                         f"{'maskable' if maskable else 'plain'}.")
    c = colours(config, published)
    return appicon.render_png(size, accent=c["accent"], maskable=bool(maskable), ink=c["ink"])


# ---------------------------------------------------------------- the service worker


def _files(root: Path) -> list[tuple[str, Path]]:
    """Every regular file under ``root`` (no links, no dot-files, no caches), as sorted (posix relative path, path)."""
    out: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d != "__pycache__"
                             and not os.path.islink(os.path.join(dirpath, d)))
        for name in filenames:
            p = Path(dirpath, name)
            if name.startswith(".") or p.is_symlink() or not p.is_file():
                continue
            out.append((p.relative_to(root).as_posix(), p))
    return sorted(out)


def shell_files(web_dir: str | Path) -> list[str]:
    """What the worker keeps: the page (``./``) and every file under ``assets/``."""
    assets = Path(web_dir) / "assets"
    return ["./"] + [f"assets/{rel}" for rel, _ in (_files(assets) if assets.is_dir() else [])]


def shell_version(web_dir: str | Path) -> str:
    """The first 16 hex of a sha256 over every file under ``web_dir`` (names and contents)."""
    h = hashlib.sha256()
    for rel, p in _files(Path(web_dir)):
        data = p.read_bytes()
        h.update(rel.encode() + b"\0" + str(len(data)).encode() + b"\0")
        h.update(data)
    return h.hexdigest()[:16]


_SHELL_WORKER = """\
// easy-ui's offline shell. Generated by the server from a fixed template: it keeps only easy-ui's own page code
// (the same for every project and every person), never dashboards, data or answers from api/ or ui/.
"use strict";
const VERSION = __VERSION__;
const SHELL = __SHELL__;
const CACHE = __PREFIX__ + VERSION;
const NETWORK_ONLY = __NETWORK_ONLY__;
const NAVIGATION_TIMEOUT_MS = __TIMEOUT__;
const SCOPE = new URL(self.registration.scope);

function relPath(url) {
  return url.pathname.startsWith(SCOPE.pathname) ? url.pathname.slice(SCOPE.pathname.length) : null;
}

function shellKey(url) {
  if (url.origin !== SCOPE.origin || url.search) return null;
  const rel = relPath(url);
  if (rel === null) return null;
  const key = rel === "" ? "./" : rel;
  return SHELL.includes(key) ? key : null;
}

async function keep(request, response) {
  const key = shellKey(new URL(request.url));
  if (key === null || response.status !== 200 || response.type !== "basic") return;
  if (new URL(response.url || request.url).origin !== SCOPE.origin) return;
  const cache = await caches.open(CACHE);
  await cache.put(new URL(key, SCOPE).href, response.clone());
}

async function cached(key) {
  const cache = await caches.open(CACHE);
  return cache.match(new URL(key, SCOPE).href);
}

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    await cache.addAll(SHELL.map((p) => new Request(new URL(p, SCOPE).href, { cache: "no-cache" })));
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((k) => k.startsWith(__PREFIX__) && k !== CACHE).map((k) => caches.delete(k)));
    await self.clients.claim();
  })());
});

async function navigate(request) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), NAVIGATION_TIMEOUT_MS);
  try {
    const response = await fetch(request, { signal: controller.signal });
    if (response.status < 500) {
      await keep(request, response);
      return response;
    }
    return (await cached("./")) || response;
  } catch (e) {
    return (await cached("./")) || Response.error();
  } finally {
    clearTimeout(timer);
  }
}

async function asset(request) {
  try {
    const response = await fetch(request);
    await keep(request, response);
    return response;
  } catch (e) {
    const key = shellKey(new URL(request.url));
    return (key && (await cached(key))) || Response.error();
  }
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== SCOPE.origin) return;
  const rel = relPath(url);
  if (rel === null || NETWORK_ONLY.some((p) => rel.startsWith(p))) return;
  if (request.mode === "navigate") {
    event.respondWith(navigate(request));
  } else if (rel.startsWith("assets/")) {
    event.respondWith(asset(request));
  }
});
"""

_REMOVING_WORKER = """\
// easy-ui's offline shell is switched off on this server: this worker deletes its copies and unregisters itself.
"use strict";
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((k) => k.startsWith(__PREFIX__)).map((k) => caches.delete(k)));
    await self.registration.unregister();
  })());
});
"""


def service_worker(web_dir: str | Path, enabled: bool) -> bytes:
    """The worker's JavaScript: the offline shell, or (``enabled=False``) one that removes itself."""
    if not enabled:
        return _REMOVING_WORKER.replace("__PREFIX__", json.dumps(CACHE_PREFIX)).encode()
    values = {
        "__VERSION__": json.dumps(shell_version(web_dir)),
        "__SHELL__": json.dumps(shell_files(web_dir)),
        "__PREFIX__": json.dumps(CACHE_PREFIX),
        "__NETWORK_ONLY__": json.dumps(list(NETWORK_ONLY_PREFIXES)),
        "__TIMEOUT__": str(NAVIGATION_TIMEOUT_MS),
    }
    out = _SHELL_WORKER
    for k, v in values.items():
        out = out.replace(k, v)
    return out.encode()
