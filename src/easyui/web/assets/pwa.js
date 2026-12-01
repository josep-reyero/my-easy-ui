// The dashboards as a home-screen app: the offline shell (a small service worker, sw.js, that the server
// generates and that keeps only this page code, never data), the one-time "Add to Home Screen" hint, and
// trying again by itself once the phone or the private network is back.
//
// The worker is registered only on the live server over https: never in a shared copy or a picture
// (easy-ui export, easy-ui screenshot), never in a preview (http://localhost), never on the app sign-in
// page, and not where the browser has no service workers.

import { h } from "./dom.js";

// The one thing this page code keeps in the browser: that the hint was shown. Nothing else is ever stored.
const HINT_KEY = "easyui-install-hint";

/** Whether the offline shell may be registered here. {exported, preview}: what /api/session said. */
export function shellAllowed({ exported = null, preview = false } = {}) {
  if (exported || preview) return false;
  if (location.protocol !== "https:") return false;
  if (/\/app-sign-in\/?$/.test(location.pathname)) return false;
  return typeof navigator !== "undefined" && "serviceWorker" in navigator;
}

/** Register sw.js for this app's address. Returns whether it was asked to; failures are quiet (the page works
 * the same without it, it only has no offline copy). */
export function registerShell(opts) {
  if (!shellAllowed(opts)) return false;
  const url = new URL("sw.js", document.baseURI);
  const scope = new URL("./", document.baseURI);
  navigator.serviceWorker.register(url.pathname, { scope: scope.pathname, updateViaCache: "none" }).catch(() => {});
  return true;
}

/** Opened from the Home Screen (or as an installed app). */
export function standalone() {
  if (typeof navigator !== "undefined" && navigator.standalone === true) return true;
  return Boolean(window.matchMedia && window.matchMedia("(display-mode: standalone)").matches);
}

/** Safari on an iPhone or iPad (an iPad says "Macintosh", but has touch). Other iOS browsers name themselves. */
export function iosSafari() {
  const ua = (typeof navigator !== "undefined" && navigator.userAgent) || "";
  const ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  return ios && /Safari\//.test(ua) && !/CriOS|FxiOS|EdgiOS|OPiOS|GSA\//.test(ua);
}

function hintShown() {
  try {
    return window.localStorage.getItem(HINT_KEY) === "1";
  } catch {
    return true; // storage blocked: better never than every time
  }
}

function rememberHint() {
  try {
    window.localStorage.setItem(HINT_KEY, "1");
  } catch {
    // Nothing to do: hintShown() then says it was shown.
  }
}

/**
 * Once, in Safari on an iPhone or iPad, signed in to the live dashboards and not yet on the Home Screen: a
 * short hint, put before `before` inside `root`. Returns the hint element, or null when none was shown.
 */
export function maybeOfferInstall(root, { before = null, exported = null, preview = false } = {}) {
  if (exported || preview || !root || standalone() || !iosSafari() || hintShown()) return null;
  rememberHint();
  const hint = h("aside", { class: "install-hint", attrs: { "aria-label": "Add to Home Screen" } }, h("div", { class: "install-hint-inner" }, [
    h("p", { class: "install-hint-text", text: "Put your dashboards on your Home Screen: tap Share, then Add to Home Screen." }),
    h("button", { class: "btn-secondary", type: "button", text: "Got it", on: { click: () => hint.remove() } }),
  ]));
  root.insertBefore(hint, before && before.parentNode === root ? before : null);
  return hint;
}

/**
 * Call retry() once when the device comes back online or the page is shown again (back to the app from
 * another one). Returns a function that stops waiting.
 */
export function whenBack(retry) {
  let done = false;
  const stop = () => {
    done = true;
    window.removeEventListener("online", go);
    document.removeEventListener("visibilitychange", onVisible);
  };
  function go() {
    if (done) return;
    stop();
    retry();
  }
  function onVisible() {
    if (document.visibilityState === "visible") go();
  }
  window.addEventListener("online", go);
  document.addEventListener("visibilitychange", onVisible);
  return stop;
}
