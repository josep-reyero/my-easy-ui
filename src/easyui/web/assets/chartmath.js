// The arithmetic behind the charts, kept apart from drawing so it can be tested on its own (no DOM here):
// filling missing days so a line breaks instead of joining across them, round axis ranges with headroom,
// and date labels that never crowd (days, weeks, months, quarters or years, by the room there is).

import { MONTHS } from "./format.js";

const PLAIN_DAY = /^(\d{4})-(\d{2})-(\d{2})$/;
const DAY_MS = 86400000;

/** Days since 1970 for "YYYY-MM-DD" (a plain date, nothing after it), or null. */
export function dayNumber(text) {
  const m = typeof text === "string" ? PLAIN_DAY.exec(text) : null;
  if (!m) return null;
  const t = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const d = new Date(t);
  if (d.getUTCDate() !== Number(m[3]) || d.getUTCMonth() !== Number(m[2]) - 1) return null;
  return Math.round(t / DAY_MS);
}

function dayText(n) {
  return new Date(n * DAY_MS).toISOString().slice(0, 10);
}

/**
 * Where a daily (or weekly) date series has holes, the missing dates as empty rows, so a line stops at a
 * missing day instead of drawing straight across it. Returns {xs, rowOf} (rowOf[i]: the row of the query
 * behind point i, or -1 for a filled-in date), or null when nothing is filled in: when the x values are not
 * plain dates in rising order, when the dates are not a regular daily or weekly series, or when filling
 * would more than double the points.
 */
export function fillDateGaps(xs, limit = 6000) {
  if (xs.length < 3) return null;
  const days = [];
  for (const x of xs) {
    const n = dayNumber(x);
    if (n === null) return null;
    if (days.length && n <= days[days.length - 1]) return null;
    days.push(n);
  }
  const counts = new Map();
  for (let i = 1; i < days.length; i += 1) {
    const d = days[i] - days[i - 1];
    counts.set(d, (counts.get(d) || 0) + 1);
  }
  let step = 0;
  let best = 0;
  for (const [d, c] of counts) if (c > best || (c === best && d < step)) [step, best] = [d, c];
  if (step !== 1 && step !== 7) return null;
  if ([...counts.keys()].some((d) => d % step !== 0)) return null;
  const total = (days[days.length - 1] - days[0]) / step + 1;
  if (total === xs.length) return null;
  if (total > Math.min(limit, xs.length * 2 + 60)) return null;
  const out = [];
  const rowOf = [];
  let r = 0;
  for (let n = days[0]; n <= days[days.length - 1]; n += step) {
    if (days[r] === n) {
      out.push(xs[r]);
      rowOf.push(r);
      r += 1;
    } else {
      out.push(dayText(n));
      rowOf.push(-1);
    }
  }
  return { xs: out, rowOf };
}

// ---- the value axis ---------------------------------------------------------

// Round steps for the formats whose numbers are seconds or metres: 0, 30 min, 1 h; 0, 20 km, 40 km.
const ROUND_STEPS = {
  pace: [5, 10, 15, 30, 60, 120, 300, 600],
  clock: [300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200],
  duration: [60, 120, 300, 600, 900, 1200, 1800, 3600, 7200, 10800, 21600, 43200, 86400],
  distance: [100, 200, 250, 500, 1000, 2000, 5000, 10000, 20000, 25000, 50000, 100000, 200000, 250000, 500000,
    1000000, 2000000, 5000000, 10000000],
};

/** The smallest round step (1, 2, 2.5 or 5 times a power of ten, or a round time or distance) of at least raw. */
export function niceStep(raw, format) {
  if (!(raw > 0) || !Number.isFinite(raw)) return 1;
  const list = ROUND_STEPS[format];
  if (list && !(format === "distance" && raw < 100)) {
    for (const s of list) if (s >= raw) return s;
  }
  const p = 10 ** Math.floor(Math.log10(raw));
  for (const m of [1, 2, 2.5, 5, 10]) {
    if (m * p >= raw * (1 - 1e-9)) return format === "integer" ? Math.max(1, m * p) : m * p;
  }
  return 10 * p;
}

/**
 * The ends and step of a value axis: round numbers, a little room above (and below) the values so a line
 * never runs along the edge, and zero included for bars and filled areas (their length is their value).
 * {lo, hi}: the values shown; ticks: about how many gaps; zero: start from zero; step: a chosen step or null.
 * Returns {min, max, interval} or null when there is nothing to show.
 */
export function valueRange({ lo, hi, ticks = 4, zero = false, step = null, format = null }) {
  if (lo === null || hi === null || !Number.isFinite(lo) || !Number.isFinite(hi)) return null;
  let a = lo;
  let b = hi;
  if (zero) {
    a = Math.min(0, a);
    b = Math.max(0, b);
  }
  if (a === b) {
    const pad = Math.abs(a) > 0 ? Math.abs(a) * 0.1 : 1;
    a -= zero && a >= 0 ? 0 : pad;
    b += pad;
  }
  const span = b - a;
  // Headroom: lines get room on both sides, bars and areas above (and below when there are negatives).
  const room = span * (zero ? 0.04 : 0.08);
  const top = b > 0 || !zero ? b + room : b;
  const bottom = zero && a >= 0 ? a : a - room;
  let interval = step && step > 0 ? step : niceStep((top - bottom) / Math.max(2, ticks), format);
  let min = Math.floor(bottom / interval + 1e-9) * interval;
  let max = Math.ceil(top / interval - 1e-9) * interval;
  if (!zero && lo >= 0 && min < 0) min = 0;
  // A chosen step far too small for these values: fall back to a round one.
  if ((max - min) / interval > 40) {
    interval = niceStep((top - bottom) / Math.max(2, ticks), format);
    min = Math.floor(bottom / interval + 1e-9) * interval;
    max = Math.ceil(top / interval - 1e-9) * interval;
    if (!zero && lo >= 0 && min < 0) min = 0;
  }
  if (max <= min) max = min + interval;
  return { min: clean(min), max: clean(max), interval };
}

function clean(x) {
  return Number.parseFloat(x.toPrecision(12));
}

// ---- date labels ------------------------------------------------------------

function parts(n) {
  const d = new Date(n * DAY_MS);
  return { y: d.getUTCFullYear(), m: d.getUTCMonth(), d: d.getUTCDate(), wd: (d.getUTCDay() + 6) % 7 };
}

/**
 * Which points of a date axis get a label, and what each says, so that labels never overlap and fall on
 * natural boundaries: every day, every other day, Mondays, every other Monday, the first of each month,
 * every quarter, or each year, whichever is the finest that fits. `width` is the room for the axis in CSS
 * pixels and `charWidth` about how wide one character of the labels is.
 * Returns {labels: Map(index -> text), unit} or null when the values are not dates.
 */
export function dateTicks(xs, width, charWidth = 6.6) {
  const days = xs.map((x) => (typeof x === "string" ? dayNumber(x.slice(0, 10)) : null));
  const known = days.filter((d) => d !== null);
  if (!known.length) return null;
  const n = xs.length;
  const per = n > 1 ? width / (n - 1) : width;
  const first = parts(known[0]);
  const last = parts(known[known.length - 1]);
  const spansYears = first.y !== last.y;
  // Labels keep well apart: at least about four characters of space between two of them.
  const gap = Math.max(charWidth * 4.2, 24);
  const fits = (idx, chars) => {
    for (let i = 1; i < idx.length; i += 1) if ((idx[i] - idx[i - 1]) * per < chars * charWidth + gap) return false;
    return true;
  };
  const dayLabel = (p) => `${p.d} ${MONTHS[p.m]}`;
  const monthLabel = (p, prev) => (spansYears && (p.m === 0 || !prev) ? `${MONTHS[p.m]} ${p.y}` : MONTHS[p.m]);
  const pick = (test) => {
    const idx = [];
    for (let i = 0; i < n; i += 1) if (days[i] !== null && test(i, parts(days[i]))) idx.push(i);
    return idx;
  };
  const firstOfMonth = (i, p) => {
    if (p.d === 1) return true;
    // A month whose first day is not on the axis is labelled at its first point, unless that point is late
    // in the month (the label would then say "March" under the 20th).
    if (i === 0) return p.d <= 7 && n > 1;
    const q = days[i - 1] === null ? null : parts(days[i - 1]);
    return q !== null && q.m !== p.m && p.d <= 7;
  };
  const candidates = [
    { unit: "day", test: () => true, chars: 6 },
    { unit: "2 days", test: (i) => (days[i] - known[0]) % 2 === 0, chars: 6 },
    { unit: "week", test: (i, p) => p.wd === 0, chars: 6 },
    { unit: "2 weeks", test: (i, p) => p.wd === 0 && Math.floor((days[i] - known[0]) / 7) % 2 === 0, chars: 6 },
    { unit: "month", test: firstOfMonth, chars: spansYears ? 8 : 3 },
    { unit: "quarter", test: (i, p) => firstOfMonth(i, p) && p.m % 3 === 0, chars: spansYears ? 8 : 3 },
    { unit: "half", test: (i, p) => firstOfMonth(i, p) && p.m % 6 === 0, chars: 8 },
    { unit: "year", test: (i, p) => firstOfMonth(i, p) && p.m === 0, chars: 4 },
  ];
  // Weekly data (every point a week apart) is labelled like days: each point is a week.
  for (const c of candidates) {
    let idx = pick(c.test);
    if (c.unit === "week" && !idx.length) continue;
    if (!idx.length) continue;
    if (idx.length > 1 && !fits(idx, c.chars)) continue;
    const labels = new Map();
    let prev = null;
    for (const i of idx) {
      const p = parts(days[i]);
      let text;
      if (c.unit === "year") text = String(p.y);
      else if (c.unit === "month" || c.unit === "quarter" || c.unit === "half") text = monthLabel(p, prev);
      else text = dayLabel(p);
      labels.set(i, text);
      prev = p;
    }
    // A long axis of days with room for only a few labels still says which year it is.
    if (spansYears && c.chars === 6 && idx.length) {
      const i0 = idx[0];
      const p0 = parts(days[i0]);
      if (fits(idx, 11)) labels.set(i0, `${p0.d} ${MONTHS[p0.m]} ${p0.y}`);
    }
    return { labels, unit: c.unit };
  }
  // Nothing fits (a very narrow chart): the first and the last date.
  const labels = new Map();
  const i0 = days.findIndex((d) => d !== null);
  labels.set(i0, spansYears ? `${MONTHS[first.m]} ${first.y}` : dayLabel(first));
  return { labels, unit: "ends" };
}

// ---- times of day -------------------------------------------------------------

const DATE_TIME = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?/;
const CLOCK = /^(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?$/;
const SECOND = 1000;
const MINUTE = 60 * SECOND;
const HOUR = 60 * MINUTE;
const TIME_STEPS = [SECOND, 2 * SECOND, 5 * SECOND, 10 * SECOND, 15 * SECOND, 30 * SECOND, MINUTE, 2 * MINUTE,
  5 * MINUTE, 10 * MINUTE, 15 * MINUTE, 30 * MINUTE, HOUR, 2 * HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR];

/**
 * Each x as milliseconds on a wall clock read as UTC, for axes of times: "YYYY-MM-DD HH:MM[:SS]" (or with T) as
 * written, or a time of day "HH:MM[:SS]" (a night that passes midnight goes on into the next day). Returns
 * {ms, clock} or null when the values are not times (a missing value is null in ms).
 */
export function timeValues(xs) {
  const ms = [];
  let clock = null;
  let day = 0;
  let prev = null;
  let any = false;
  for (const x of xs) {
    if (x === null || x === undefined || x === "") {
      ms.push(null);
      continue;
    }
    if (typeof x !== "string") return null;
    let m = DATE_TIME.exec(x);
    if (m && clock !== true) {
      clock = false;
      const t = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]), Number(m[6] || 0));
      if (!Number.isFinite(t)) return null;
      ms.push(t);
      any = true;
      continue;
    }
    m = CLOCK.exec(x);
    if (!m || clock === false || Number(m[1]) > 23 || Number(m[2]) > 59 || Number(m[3] || 0) > 59) return null;
    clock = true;
    let t = (Number(m[1]) * 3600 + Number(m[2]) * 60 + Number(m[3] || 0)) * SECOND + day;
    // A time of day earlier than the one before by more than half a day: the next day began.
    if (prev !== null && t < prev - 12 * HOUR) {
      day += 24 * HOUR;
      t += 24 * HOUR;
    }
    prev = t;
    ms.push(t);
    any = true;
  }
  return any ? { ms, clock: Boolean(clock) } : null;
}

function two(n) {
  return String(n).padStart(2, "0");
}

/**
 * Labels for an axis of times (points spaced one per row), the finest round step that fits: every second, 5 s,
 * ..., minute, 5 min, quarter of an hour, hour, ..., 12 h. A label goes on the first point of each step, saying
 * the step's own time ("07:05", or "07:05:30" below a minute); a new day on an axis of dates and times is named
 * ("14 Mar"). Longer spans are labelled by day (dateTicks). `offset` is added to each index (a zoomed part of a
 * longer axis). Returns {labels: Map(index -> text), unit} or null when the values are not times.
 */
export function timeTicks(xs, width, charWidth = 6.6, offset = 0) {
  const tv = timeValues(xs);
  if (!tv) return null;
  const { ms, clock } = tv;
  const n = xs.length;
  const per = n > 1 ? width / (n - 1) : width;
  const gap = Math.max(charWidth * 4.2, 24);
  const known = ms.filter((t) => t !== null);
  const span = known.length ? known[known.length - 1] - known[0] : 0;
  // No step finer than the points themselves (data every 5 minutes is not labelled by the second).
  const gaps = [];
  for (let k = 1; k < known.length; k += 1) if (known[k] > known[k - 1]) gaps.push(known[k] - known[k - 1]);
  gaps.sort((a, b) => a - b);
  const spacing = gaps.length ? gaps[Math.floor(gaps.length / 2)] : 0;
  for (const step of TIME_STEPS) {
    if (span / step > 400) continue; // far too many: not worth trying
    if (step < spacing) continue;
    const idx = [];
    let last = null;
    for (let i = 0; i < n; i += 1) {
      const t = ms[i];
      if (t === null) continue;
      const b = Math.floor(t / step);
      if (last === null ? t % step === 0 : b !== last) idx.push(i);
      last = b;
    }
    if (!idx.length) continue;
    const chars = step < MINUTE ? 8 : 5;
    let ok = true;
    for (let k = 1; k < idx.length; k += 1) {
      if ((idx[k] - idx[k - 1]) * per < chars * charWidth + gap) {
        ok = false;
        break;
      }
    }
    if (!ok) continue;
    const labels = new Map();
    for (const i of idx) {
      const t = Math.floor(ms[i] / step) * step;
      const d = new Date(t);
      const midnight = d.getUTCHours() === 0 && d.getUTCMinutes() === 0 && d.getUTCSeconds() === 0;
      let text = `${two(d.getUTCHours())}:${two(d.getUTCMinutes())}${step < MINUTE ? `:${two(d.getUTCSeconds())}` : ""}`;
      if (midnight && !clock && i > 0) text = `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`;
      labels.set(i + offset, text);
    }
    return { labels, unit: step < MINUTE ? "seconds" : step < HOUR ? "minutes" : "hours" };
  }
  if (clock) {
    // A day or more of times without dates: the first and the last.
    const labels = new Map();
    const first = ms.findIndex((t) => t !== null);
    labels.set(first + offset, String(xs[first]).slice(0, 5));
    return { labels, unit: "ends" };
  }
  // Days and more: the first point of each day, labelled like a date axis.
  let prevDay = null;
  const days = ms.map((t) => {
    if (t === null) return null;
    const dd = new Date(t).toISOString().slice(0, 10);
    if (dd === prevDay) return null;
    prevDay = dd;
    return dd;
  });
  const t = dateTicks(days, width, charWidth);
  if (!t) return null;
  const labels = new Map();
  for (const [i, text] of t.labels) labels.set(i + offset, text);
  return { labels, unit: t.unit };
}

// ---- zoom ---------------------------------------------------------------------

/**
 * A zoom window [lo, hi] kept inside [min, max] and at least `least` wide (moved, not squeezed, when it would
 * leave the range). Returns {lo, hi}.
 */
export function clampWindow(lo, hi, min, max, least) {
  const full = max - min;
  let span = Math.min(full, Math.max(least, hi - lo));
  let a = lo;
  if (hi - lo < span) a = lo - (span - (hi - lo)) / 2;
  if (a < min) a = min;
  if (a + span > max) a = max - span;
  if (!(span > 0)) span = full;
  return { lo: a, hi: a + span };
}

/** The window zoomed by `factor` (below 1: in) around `at`, which stays where it is on the screen. */
export function zoomWindow(win, at, factor, bounds, least) {
  const span = win.hi - win.lo;
  const next = Math.max(least, Math.min(bounds.max - bounds.min, span * factor));
  const share = span > 0 ? Math.min(1, Math.max(0, (at - win.lo) / span)) : 0.5;
  const lo = at - share * next;
  return clampWindow(lo, lo + next, bounds.min, bounds.max, least);
}

/** The window moved by `delta` (in axis units), stopping at the ends. */
export function panWindow(win, delta, bounds) {
  const span = win.hi - win.lo;
  let lo = win.lo + delta;
  lo = Math.max(bounds.min, Math.min(bounds.max - span, lo));
  return { lo, hi: lo + span };
}

/** True when the window shows the whole range (within a hair). */
export function isWhole(win, bounds) {
  const eps = (bounds.max - bounds.min) * 1e-6;
  return win.lo <= bounds.min + eps && win.hi >= bounds.max - eps;
}
