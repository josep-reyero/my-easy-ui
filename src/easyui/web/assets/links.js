// Links between dashboards: a table row (row_link) or one column (link:) opens another dashboard with control
// values taken from the row, as an address in the page's own hash routes (#/d/<dashboard>?<control>=<value>).
// Pure functions (no DOM), so they can be tested on their own. A value only ever goes into the address through
// URLSearchParams, and the address only ever into an <a> element's href property (dom.js routeLink).

const ID_TEXT = /^[A-Za-z0-9._:-]+$/;
const SLUG = /^[a-z0-9][a-z0-9-]{0,40}$/;

/** An id from the address or a row, as the text the address carries (or undefined when it cannot be one). */
export function idText(def, raw) {
  if (raw === null || raw === undefined) return undefined;
  let text;
  if (typeof raw === "number") {
    if (!Number.isFinite(raw)) return undefined;
    text = String(raw);
  } else if (typeof raw === "string") text = raw;
  else return undefined;
  if (def.kind === "integer") return /^-?\d{1,16}$/.test(text) ? text : undefined;
  return text.length <= (def.max_length || 64) && ID_TEXT.test(text) ? text : undefined;
}

/**
 * The address of a link to another dashboard (a table's row_link or a column's link) for one row: its
 * control values from the row's columns. null when a value is missing (the row then has no link).
 */
export function linkHref(link, columns, row) {
  if (!link || typeof link.dashboard !== "string" || !SLUG.test(link.dashboard) || !link.set) return null;
  const q = new URLSearchParams();
  for (const [param, column] of Object.entries(link.set)) {
    const i = columns.indexOf(column);
    const v = i >= 0 ? row[i] : null;
    if (v === null || v === undefined || v === "" || typeof v === "object") return null;
    q.set(param, String(v));
  }
  const s = q.toString();
  return `#/d/${link.dashboard}${s ? `?${s}` : ""}`;
}
