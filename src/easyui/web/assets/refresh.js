// Keeping the page fresh without waste: ask the server for its revision every
// minute, but only while the tab is visible and the person has done something
// in the last ten minutes. Otherwise the page says it is paused, and checks
// again as soon as they come back.
//
// The same answer says which published version the page shows and which layer of the project's
// dashboards it is: the repository's, or a live edit made on the server (GET /api/rev:
// {rev, version, layer: {kind, by, published_at}}). A live edit is named in the top bar ("Live edit ·
// coach-laptop · 1 Dec 09:14"); liveLayer and markerText turn the answer into that text.

import { api } from "./api.js";
import { MONTHS } from "./format.js";

const MAX_BY = 60;
// The time a version was published, as the server writes it (UTC or with an offset).
const ISO_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})$/;

/** The version an answer of /api/rev names (a whole number), or null. */
export function versionOf(answer) {
  const v = answer && typeof answer === "object" ? answer.version : null;
  return Number.isInteger(v) && v >= 0 ? v : null;
}

/**
 * The live edit an answer of /api/rev says the page shows: {by, at} (by: who made it, or null; at: a Date, or
 * null), or null when the page shows the repository's dashboards (or the answer says nothing usable).
 */
export function liveLayer(answer) {
  const layer = answer && typeof answer === "object" ? answer.layer : null;
  if (!layer || typeof layer !== "object" || layer.kind !== "live") return null;
  let by = typeof layer.by === "string" ? layer.by.replace(/\s+/g, " ").trim() : "";
  if (by.length > MAX_BY) by = `${by.slice(0, MAX_BY - 1)}…`;
  let at = null;
  if (typeof layer.published_at === "string" && ISO_TIME.test(layer.published_at)) {
    const d = new Date(layer.published_at);
    if (!Number.isNaN(d.getTime())) at = d;
  }
  return { by: by || null, at };
}

/** "1 Dec 09:14" in this device's time zone; the year too when it is not this year. */
export function stamp(d, now = new Date()) {
  const time = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  const year = d.getFullYear() === now.getFullYear() ? "" : ` ${d.getFullYear()}`;
  return `${d.getDate()} ${MONTHS[d.getMonth()]}${year} ${time}`;
}

/** The marker's words for a live layer ("Live edit · coach-laptop · 1 Dec 09:14"), or null for none. */
export function markerText(live, now = new Date()) {
  if (!live) return null;
  return ["Live edit", live.by, live.at ? stamp(live.at, now) : null].filter(Boolean).join(" · ");
}

const ACTIVITY_EVENTS = ["pointerdown", "pointermove", "keydown", "wheel", "touchstart", "scroll", "focus"];

/**
 * startRefresh({rev, version, onChange(rev, answer), onState(state), onAnswer(answer)}) -> stop()
 * state is one of "live", "checking", "paused", "offline". onChange runs when the revision or the published
 * version changed (the page redraws); onAnswer gets every answer, so the marker follows the version shown.
 */
export function startRefresh({ rev, version = null, onChange, onState, onAnswer = null, interval = 60_000, idle = 600_000 }) {
  let known = rev;
  let knownVersion = version;
  let lastActivity = Date.now();
  let lastCheck = Date.now();
  let timer = null;
  let state = null;
  let busy = false;
  let stopped = false;

  const set = (s) => {
    if (s !== state) {
      state = s;
      onState(s);
    }
  };

  const awake = () => !document.hidden && Date.now() - lastActivity < idle;

  async function check() {
    if (busy || stopped) return;
    busy = true;
    lastCheck = Date.now();
    try {
      const data = await api.rev();
      if (stopped) return;
      set("live");
      if (data && typeof data.rev === "string") {
        if (onAnswer) onAnswer(data);
        const v = versionOf(data);
        if (data.rev !== known || v !== knownVersion) {
          known = data.rev;
          knownVersion = v;
          await onChange(known, data);
        }
      }
    } catch (err) {
      if (!stopped && !(err && err.status === 401)) set("offline");
    } finally {
      busy = false;
    }
  }

  function schedule() {
    clearTimeout(timer);
    if (stopped) return;
    if (!awake()) {
      set("paused");
      return; // resumes on activity or when the tab is shown again
    }
    if (state === "paused") set("live");
    const wait = Math.max(0, interval - (Date.now() - lastCheck));
    timer = setTimeout(async () => {
      if (awake()) await check();
      schedule();
    }, wait);
  }

  let throttle = 0;
  function onActivity() {
    const now = Date.now();
    if (now - throttle < 1000) return;
    throttle = now;
    const wasPaused = state === "paused";
    lastActivity = now;
    if (wasPaused) {
      set("live");
      if (now - lastCheck >= interval) check().then(schedule);
      else schedule();
    }
  }

  function onVisibility() {
    if (document.hidden) {
      clearTimeout(timer);
      set("paused");
    } else {
      lastActivity = Date.now();
      set("live");
      if (Date.now() - lastCheck >= interval) check().then(schedule);
      else schedule();
    }
  }

  for (const type of ACTIVITY_EVENTS) window.addEventListener(type, onActivity, { passive: true, capture: true });
  document.addEventListener("visibilitychange", onVisibility);
  set(document.hidden ? "paused" : "live");
  schedule();

  return function stop() {
    stopped = true;
    clearTimeout(timer);
    for (const type of ACTIVITY_EVENTS) window.removeEventListener(type, onActivity, { capture: true });
    document.removeEventListener("visibilitychange", onVisibility);
  };
}
