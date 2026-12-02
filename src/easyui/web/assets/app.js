// Entry point: session check, sign-in, the app shell (title, list of
// dashboards) and a small hash router.
//
//   #/            the first dashboard (in the project's [ui] dashboards order): the landing page
//   #/all         the list of dashboards, with their descriptions
//   #/d/<slug>    one dashboard; non-default control values follow as ?name=value (a page opened by a table's
//                 link carries the values it was opened with, such as #/d/workout?activity=123)
//   #/sign-in     sign-in settings: passkeys, the password switch, recovery codes
//
// The address /app-sign-in (opened by the iPhone app in its own sign-in window) is not a route: it always
// shows the sign-in screen, then asks whether to let the app in (signin.js, renderAppGrant).
//
// While the published version shows a live edit (GET /api/rev: layer.kind "live"), the top bar carries a
// marker, "Live edit · <who> · <when>", in easy-ui's own fixed colours and font. It is part of the page, not
// of a dashboard's tree, so no project or live stylesheet can reach it; the dashboards' frame (.eui-frame)
// keeps whatever they draw inside its own box. The sign-in screens and the sign-in settings never show it.

import { h, fill, routeLink, icon, checkedHttps } from "./dom.js";
import { api, describe } from "./api.js";
import { setAccent } from "./theme.js";
import { renderSignIn, renderAppGrant, renderBadAppLink, appLink, inApp } from "./signin.js";
import { DashboardView } from "./dashboard.js";
import { startRefresh, liveLayer, markerText, versionOf } from "./refresh.js";
import { SignInSettings } from "./settings.js";
import { passkeysSupported } from "./passkey.js";
import { loadLook, projectStylesheets, useLook, forgetLook, lookReady } from "./look.js";
import { registerShell, maybeOfferInstall, whenBack } from "./pwa.js";

const SLUG = /^[a-z0-9][a-z0-9-]{0,40}$/;
// The iPhone app's sign-in window (one path level below where the dashboards are served).
const APP_SIGN_IN = /\/app-sign-in\/?$/;
const root = document.getElementById("app");

const state = {
  app: null,
  dashboards: [],
  view: null,
  slug: null,
  stopRefresh: null,
  stopSignIn: null,
  refreshState: "live",
  updatedAt: null,
  shell: null,
  preview: false,
  ways: null,
  offerPasskey: false,
  exported: null, // {made, encrypted} in a static export (easy-ui export)
  previous: null, // {slug, hash}: the dashboard shown before this one (for a back link)
  stopWaiting: null, // stops waiting for the network to come back (see tryAgain)
  live: null, // the live edit the published version shows ({by, at}; refresh.js liveLayer), or null
};

/** The dashboards the menu lists (a dashboard with menu: false is opened by links only). */
function listed() {
  return state.dashboards.filter((d) => d.menu !== false);
}

function titleOf(slug) {
  const d = state.dashboards.find((x) => x.slug === slug);
  return d ? d.title || d.slug : slug;
}

/**
 * Where a page opened by links goes back to: the dashboard it names with back:, or else the one it was opened
 * from, or else the first one in the menu. The page it came from keeps its control values.
 */
function backFor(spec) {
  const prev = state.previous && state.previous.slug !== spec.slug ? state.previous : null;
  const known = (slug) => state.dashboards.some((d) => d.slug === slug);
  let slug = spec.back && known(spec.back) ? spec.back : null;
  if (!slug && prev && known(prev.slug)) slug = prev.slug;
  if (!slug) {
    const first = listed()[0];
    slug = first ? first.slug : null;
  }
  if (!slug) return null;
  const href = prev && prev.slug === slug ? prev.hash : `#/d/${slug}`;
  return { href, title: titleOf(slug) };
}

// ---- small views ----------------------------------------------------------

function message(title, hint, actions = []) {
  return h("div", { class: "page-message" }, [
    h("h1", { class: "page-message-title", text: title }),
    hint ? h("p", { class: "page-message-hint", text: hint }) : null,
    actions.length ? h("div", { class: "page-message-actions" }, actions) : null,
  ]);
}

/**
 * retry, made safe to call from the Try again button and, when nothing answered (code offline), by itself
 * once the phone is back online or the app is opened again: whichever comes first, once.
 */
function tryAgain(err, retry) {
  if (state.stopWaiting) state.stopWaiting();
  state.stopWaiting = null;
  const again = () => {
    if (state.stopWaiting) state.stopWaiting();
    state.stopWaiting = null;
    retry();
  };
  if (err && err.code === "offline") state.stopWaiting = whenBack(again);
  return again;
}

function fatal(err, retry) {
  useLook(false);
  const info = describe(err);
  const again = tryAgain(err, retry);
  fill(root, h("main", { class: "standalone", id: "main" }, message(info.message, info.hint, [
    h("button", { class: "btn-primary", type: "button", text: "Try again", on: { click: again } }),
  ])));
}

// ---- shell ----------------------------------------------------------------

function buildShell() {
  const nav = h("nav", { class: "nav", attrs: { "aria-label": "Dashboards" } });
  const main = h("main", { class: "main", id: "main", tabIndex: -1 });
  const signOut = h("button", {
    class: "btn-quiet signout",
    type: "button",
    text: "Sign out",
    on: { click: signOutNow },
  });
  // A preview signs in with a one-time link, so signing out would lock this browser out of it.
  const madeText = state.exported && state.exported.made ? `Shared copy · ${state.exported.made}` : "Shared copy";
  const end = state.exported && state.exported.picture
    ? null // a picture for an agent (easy-ui screenshot) looks like the live page
    : state.exported
    ? h("span", { class: "preview-badge export-badge", attrs: { title: "A copy of the dashboards as they were then; it does not change" }, text: madeText })
    : state.preview
    ? h("span", { class: "preview-badge", attrs: { title: "What you see comes from ui/dashboards/ as it is now" }, text: "Preview – not published" })
    : h("div", { class: "top-end" }, [settingsLink(), signOut]);
  // Shown only while the published version is a live edit (renderMarker).
  const marker = h("span", { class: "live-marker", hidden: true });
  const header = h("header", { class: "top" }, h("div", { class: "top-inner" }, [
    routeLink("#/", state.app.title || state.app.name || "Dashboards", { class: "brand" }),
    nav,
    marker,
    end,
  ]));
  const skip = h("a", { class: "skip", text: "Skip to content" });
  skip.href = "#main";
  skip.addEventListener("click", (e) => {
    e.preventDefault();
    main.focus();
  });
  fill(root, skip, header, main);
  state.shell = { nav, main, marker };
  renderMarker();
  // Once, in Safari on an iPhone or iPad: how to put the dashboards on the Home Screen.
  maybeOfferInstall(root, { before: main, exported: state.exported, preview: state.preview });
  watchNav();
  renderNav();
}

/**
 * The Sign-in settings link of the top bar. Inside the iPhone app it opens the dashboards in Safari, where
 * passkeys can be managed (the app's page cannot use them); Sign out stays in the app.
 */
function settingsLink() {
  const label = "Sign-in settings: passkeys, password, recovery codes";
  const url = inApp() ? checkedHttps(new URL("#/sign-in", document.baseURI).href) : null;
  if (!url) return routeLink("#/sign-in", "Sign-in", { class: "btn-quiet settings-link", attrs: { "aria-label": label } });
  const a = h("a", { class: "btn-quiet settings-link", attrs: { "aria-label": `${label} (opens in Safari)` } }, "Sign-in");
  a.href = url;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}

/** The live-edit marker: shown while the published version is a live edit, except on the sign-in settings. */
function renderMarker() {
  const marker = state.shell && state.shell.marker;
  if (!marker) return;
  const text = state.exported || state.preview ? null : markerText(state.live);
  if (!text || parseHash().name === "settings") {
    marker.hidden = true;
    marker.textContent = "";
    marker.removeAttribute("title");
    return;
  }
  marker.hidden = false;
  marker.textContent = text;
  marker.setAttribute("title", "These dashboards were changed on the server, not yet in the project's own files.");
}

/** What GET /api/rev said about the version shown: the marker follows it. */
function showLayer(answer) {
  state.live = liveLayer(answer);
  renderMarker();
}

function renderNav() {
  const { nav } = state.shell;
  const menu = listed();
  if (menu.length < 2) {
    fill(nav);
    nav.hidden = true;
    return;
  }
  nav.hidden = false;
  const items = menu.map((d) => {
    const current = d.slug === state.slug;
    const link = routeLink(`#/d/${d.slug}`, d.title || d.slug, {
      class: "nav-link",
      attrs: { "aria-current": current ? "page" : null },
    });
    return h("li", null, link);
  });
  const onList = parseHash().name === "list";
  // With a handful of pages the menu already shows them all; the list page earns a link only when
  // there are many (it stays reachable at #/all either way).
  if (menu.length > 6 || onList) {
    items.push(h("li", null, routeLink("#/all", "All", {
      class: "nav-link nav-all",
      attrs: { "aria-current": onList ? "page" : null, "aria-label": "All dashboards, with what each shows" },
    })));
  }
  const list = h("ul", { class: "nav-list", id: "eui-nav-list" }, items);
  // When the links do not fit across (a phone, or many dashboards), they fold into a menu button that
  // names the page you are on and opens them as a list.
  const here = state.dashboards.find((d) => d.slug === state.slug);
  const toggle = h("button", {
    class: "nav-toggle",
    type: "button",
    attrs: { "aria-expanded": "false", "aria-controls": "eui-nav-list" },
    on: { click: () => setNavOpen(!nav.classList.contains("is-open")) },
  }, [h("span", { class: "nav-toggle-text", text: here ? here.title || here.slug : onList ? "All dashboards" : "Dashboards" }), icon("chevron")]);
  nav.classList.remove("is-open");
  fill(nav, toggle, list);
  fitNav();
}

function setNavOpen(open) {
  const nav = state.shell && state.shell.nav;
  if (!nav) return;
  nav.classList.toggle("is-open", open);
  const toggle = nav.querySelector(".nav-toggle");
  if (toggle) toggle.setAttribute("aria-expanded", String(open));
}

/** Fold the links into the menu button when they do not fit in the room the top bar gives them. */
function fitNav() {
  const nav = state.shell && state.shell.nav;
  if (!nav || nav.hidden) return;
  const list = nav.querySelector(".nav-list");
  if (!list) return;
  const wasOpen = nav.classList.contains("is-open");
  nav.classList.remove("is-collapsed", "is-open");
  const over = list.scrollWidth > list.clientWidth + 1;
  nav.classList.toggle("is-collapsed", over);
  if (over && wasOpen) setNavOpen(true);
  else setNavOpen(false);
}

let navWatch = false;
function watchNav() {
  if (navWatch) return;
  navWatch = true;
  let frame = 0;
  window.addEventListener("resize", () => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(fitNav);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.shell && state.shell.nav.classList.contains("is-open")) {
      setNavOpen(false);
      const toggle = state.shell.nav.querySelector(".nav-toggle");
      if (toggle) toggle.focus();
    }
  });
  document.addEventListener("click", (e) => {
    const nav = state.shell && state.shell.nav;
    if (nav && nav.classList.contains("is-open") && !nav.contains(e.target)) setNavOpen(false);
  });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(fitNav);
}

function renderHome() {
  const title = state.app.title || state.app.name;
  document.title = title;
  if (!listed().length) {
    fill(state.shell.main, message(
      "No dashboards yet",
      "Dashboards appear here once they are published. Your agent can make one and publish it with easy-ui publish.",
    ));
    return;
  }
  fill(state.shell.main, h("div", { class: "home" }, [
    h("h1", { class: "home-title", text: "Dashboards" }),
    h("ul", { class: "home-list" }, listed().map((d) => h("li", null,
      routeLink(`#/d/${d.slug}`, [
        h("span", { class: "home-item-title", text: d.title || d.slug }),
        d.description ? h("span", { class: "home-item-desc", text: d.description }) : null,
      ], { class: "home-item" })))),
  ]));
}

function statusText() {
  // A shared copy never changes: the badge in the header already says when it was made.
  if (state.exported) return ["", true];
  // 24-hour time, like the English dates on the page ("Checked 16:03"): when the page last
  // checked for new data, not how old the data is.
  const time = state.updatedAt
    ? `${String(state.updatedAt.getHours()).padStart(2, "0")}:${String(state.updatedAt.getMinutes()).padStart(2, "0")}`
    : null;
  switch (state.refreshState) {
    case "paused":
      return ["Paused while you are away. Updates resume when you come back.", true];
    case "offline":
      return ["The dashboard server is not answering. Trying again in a minute.", true];
    case "updating":
      return ["Updating…", false];
    default:
      return [time ? `Checked ${time}` : "", false];
  }
}

function showStatus() {
  if (!state.view) return;
  const [text, quiet] = statusText();
  state.view.setStatus(text, quiet);
}

// ---- routing --------------------------------------------------------------

function parseHash() {
  const raw = window.location.hash || "#/";
  const [path, query = ""] = raw.slice(1).split("?");
  const m = /^\/d\/([^/]+)\/?$/.exec(path);
  if (m) {
    let slug = "";
    try {
      slug = decodeURIComponent(m[1]);
    } catch {
      slug = "";
    }
    return { name: "dashboard", slug, query: new URLSearchParams(query) };
  }
  if (path === "/" || path === "") return { name: "home" };
  if (path === "/all" || path === "/all/") return { name: "list" };
  if (path === "/sign-in" || path === "/sign-in/") return { name: "settings" };
  return { name: "unknown" };
}

function leaveView() {
  // A page that waited to try again by itself is being left: it no longer waits.
  if (state.stopWaiting) state.stopWaiting();
  state.stopWaiting = null;
  if (state.view) state.view.destroy();
  state.view = null;
  state.slug = null;
}

async function route() {
  if (!state.shell) return;
  // A shared copy opened again with a (new) link key while already open: start over so the key is read.
  // (Only a new key of a locked copy does that; anything else after #k= is just taken out of the address.)
  if (state.exported && typeof api.keyInAddress === "function" && api.keyInAddress()) {
    window.location.reload();
    return;
  }
  const r = parseHash();
  if (r.name === "dashboard" && r.slug === state.slug && state.view) {
    // The same dashboard with other values (a link from one of its rows, back or forward): show those.
    if (typeof state.view.applyAddress === "function") state.view.applyAddress(r.query);
    return;
  }
  // Remember the page being left, with its control values, for the back link of a page opened from it.
  if (state.slug && state.view && state.view.spec) state.previous = { slug: state.slug, hash: `#/d/${state.slug}${state.view.search()}` };
  leaveView();
  delete document.body.dataset.loaded;
  renderMarker();
  if (r.name === "home" && state.dashboards.length) {
    // Start on the first dashboard (the app's chosen order); the list is one click away in the menu.
    const first = listed()[0] || state.dashboards[0];
    window.location.replace(`#/d/${first.slug}`);
    return;
  }
  if (r.name === "home" || r.name === "list") {
    useLook(true);
    renderNav();
    renderHome();
    return;
  }
  if (r.name === "settings" && !state.preview && !state.exported) {
    // easy-ui's own screens never take the project's look.
    useLook(false);
    renderNav();
    const view = new SignInSettings({
      app: state.app,
      offer: state.offerPasskey,
      onSignInAgain: () => signOutNow("Sign in again to change how you sign in."),
    });
    state.offerPasskey = false;
    state.view = { el: view.el, destroy: () => view.destroy(), setStatus: () => {}, refresh: async () => "kept" };
    fill(state.shell.main, view.el);
    document.title = `Sign-in – ${state.app.title || state.app.name}`;
    return;
  }
  if (r.name === "unknown" || !SLUG.test(r.slug)) {
    renderNav();
    showMissing();
    return;
  }
  state.slug = r.slug;
  renderNav();
  const main = state.shell.main;
  fill(main, h("p", { class: "page-loading", attrs: { role: "status" }, text: "Opening the dashboard…" }));
  let spec;
  try {
    spec = await api.dashboard(r.slug);
  } catch (err) {
    if (state.slug !== r.slug) return;
    if (err && err.status === 401) return;
    if (err && err.status === 404) showMissing();
    else {
      useLook(false);
      const again = tryAgain(err, () => {
        state.slug = null;
        route();
      });
      fill(main, message(describe(err).message, describe(err).hint, [
        h("button", { class: "btn-primary", type: "button", text: "Try again", on: { click: again } }),
      ]));
    }
    return;
  }
  if (state.slug !== r.slug) return;
  // A page that lists problems is easy-ui's own: drawn without the project's look.
  useLook(!(spec && spec.problems));
  const view = new DashboardView({
    spec,
    initial: r.query,
    project: state.app.name,
    stylesheets: projectStylesheets(),
    back: spec && spec.menu === false ? backFor(spec) : null,
    titleOf,
    onLoaded: async (outcome) => {
      // Only a load that worked moves "Checked"; a failed one says so instead of looking fresh.
      if (outcome === "ok") state.updatedAt = new Date();
      await lookReady();
      if (state.view !== view) return;
      // For tools that take pictures of the page (easy-ui screenshot): every part has loaded.
      document.body.dataset.loaded = outcome;
      if (outcome === "offline") state.refreshState = "offline";
      else if (state.refreshState === "updating" || state.refreshState === "offline") state.refreshState = "live";
      showStatus();
    },
  });
  state.view = view;
  fill(main, view.el);
  document.title = `${spec.title} – ${state.app.title || state.app.name}`;
  showStatus();
}

function showMissing() {
  useLook(false);
  document.title = `Not found – ${state.app.title || state.app.name}`;
  fill(state.shell.main, message(
    "This dashboard does not exist",
    "It may have been renamed or removed. Pick one from the list instead.",
    [routeLink("#/all", [icon("back"), "All dashboards"], { class: "btn-quiet" })],
  ));
}

// ---- refresh --------------------------------------------------------------

async function onRevChange() {
  let lookChanged = false;
  try {
    [state.dashboards, lookChanged] = await Promise.all([api.dashboards(), loadLook()]);
  } catch {
    return;
  }
  renderNav();
  if (lookChanged && state.view && typeof state.view.setLook === "function") state.view.setLook(projectStylesheets());
  if (state.view) {
    state.refreshState = "updating";
    showStatus();
    const outcome = await state.view.refresh();
    if (outcome === "gone") {
      leaveView();
      showMissing();
    } else if (outcome === "kept" && state.refreshState === "updating") {
      state.refreshState = "live";
      showStatus();
    }
  } else if (["home", "list"].includes(parseHash().name)) {
    route();
  }
}

// ---- session --------------------------------------------------------------

function teardown() {
  forgetLook();
  if (state.stopRefresh) state.stopRefresh();
  state.stopRefresh = null;
  leaveView();
  state.shell = null;
  window.removeEventListener("hashchange", route);
}

async function refreshWays() {
  try {
    const session = await api.session();
    if (session && session.sign_in) state.ways = session.sign_in;
  } catch {
    // Keep what we knew.
  }
}

function showSignIn(notice) {
  teardown();
  if (state.stopSignIn) state.stopSignIn();
  state.stopSignIn = renderSignIn(root, {
    app: state.app,
    ways: state.ways,
    notice,
    preview: state.preview,
    onSignedIn: (how) => {
      // After the first sign-in with the password, offer a passkey once (it is the better way in).
      const w = state.ways || {};
      state.offerPasskey = how === "password" && !w.passkeys && w.passkeys_here && passkeysSupported();
      if (state.offerPasskey) window.history.replaceState(null, "", "#/sign-in");
      startApp();
    },
  });
}

async function signOutNow(notice) {
  // Signing out from a page means starting again at the dashboards next time; "sign in again" to change
  // sign-in settings (a notice is given) comes back to the settings page.
  if (typeof notice !== "string") window.history.replaceState(null, "", "#/");
  try {
    await api.logout();
  } catch {
    // Signed out on this page either way.
  }
  await refreshWays();
  showSignIn(typeof notice === "string" ? notice : "You are signed out. Sign in again to see your dashboards.");
}

async function startApp() {
  if (state.stopSignIn) state.stopSignIn();
  state.stopSignIn = null;
  let rev = null;
  try {
    [state.dashboards, rev] = await Promise.all([
      api.dashboards(),
      api.rev().catch(() => null),
      loadLook(),
    ]);
  } catch (err) {
    if (err && err.status === 401) return;
    fatal(err, startApp);
    return;
  }
  if (!Array.isArray(state.dashboards)) state.dashboards = [];
  state.live = liveLayer(rev);
  buildShell();
  window.addEventListener("hashchange", route);
  // A static export never changes, so it has nothing to check for.
  if (!state.exported) state.stopRefresh = startRefresh({
    rev: rev && typeof rev.rev === "string" ? rev.rev : null,
    version: versionOf(rev),
    // A preview shows edits as they are saved; a published dashboard checks once a minute.
    interval: state.preview ? 1500 : 60_000,
    // A new version (a live edit pushed, a deploy, a rollback) redraws the page; the marker follows each answer.
    onChange: onRevChange,
    onAnswer: showLayer,
    onState: (s) => {
      state.refreshState = s;
      showStatus();
    },
  });
  route();
}

/**
 * /app-sign-in: the iPhone app's sign-in window. The sign-in screen always comes first, even when this browser
 * is signed in already (so a link someone sent cannot turn an existing sign-in into the app's with one tap);
 * then Allow or Cancel. A link that is not complete shows that, and no sign-in.
 */
function appSignIn(notice) {
  if (state.stopSignIn) state.stopSignIn();
  state.stopSignIn = null;
  const link = appLink(window.location.search);
  if (!link || state.preview || state.exported) {
    renderBadAppLink(root, { preview: state.preview && Boolean(link) });
    return;
  }
  state.stopSignIn = renderSignIn(root, {
    app: state.app,
    ways: state.ways,
    notice: notice || "Sign in to let the iPhone app show your dashboards.",
    shell: false,
    onSignedIn: () => {
      if (state.stopSignIn) state.stopSignIn();
      state.stopSignIn = renderAppGrant(root, {
        app: state.app,
        link,
        onSignInAgain: async (again) => {
          await refreshWays();
          appSignIn(again);
        },
      });
    },
  });
}

async function boot() {
  setAccent(null);
  let session;
  try {
    session = await api.session();
  } catch (err) {
    fatal(err, boot);
    return;
  }
  state.app = (session && session.app) || { name: "easy-ui", title: "Dashboards", accent: null };
  state.preview = Boolean(session && session.preview);
  state.ways = (session && session.sign_in) || null;
  state.exported = (session && session.export) || null;
  setAccent(state.app.accent);
  // The offline shell: only on the live server over https (not a shared copy, a picture or a preview).
  registerShell({ exported: state.exported, preview: state.preview });
  if (APP_SIGN_IN.test(window.location.pathname)) appSignIn();
  else if (session && session.signed_in) startApp();
  else showSignIn();
}

window.addEventListener("easyui:signedout", async () => {
  if (!state.shell) return;
  await refreshWays();
  showSignIn("Your session ended. Sign in again to continue.");
});

boot();
