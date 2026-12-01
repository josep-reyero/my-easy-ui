// One dashboard page: builds the layout from the compiled spec, keeps the
// param values (mirrored in the address so a reload or bookmark keeps them),
// and runs each query through POST /api/query when the page opens, when a
// control changes, and when the data changes.
//
// The dashboard is drawn in its own document tree (a shadow root inside
// .eui-frame) that loads easy-ui's stylesheet and, for a real dashboard, the
// project's stylesheets. Nothing outside that tree (the top bar, the preview
// badge, sign-in, settings) can be reached by them, and easy-ui's own pages
// that list problems are drawn there with easy-ui's stylesheet only. The tree
// stays hidden until its stylesheets have loaded, so nothing flashes unstyled.

import { h, fill, routeLink, icon } from "./dom.js";
import { api, describe } from "./api.js";
import { Stat, Table, TextBlock, Controls, componentProps, APP_NAME } from "./components.js";
import { Chart } from "./charts.js";
import { Timeline } from "./timeline.js";
import { columnsFor } from "./rows.js";
import { applyOverrides, isDark, onThemeChange } from "./theme.js";
import { builtinStylesheet, makeStylesheet } from "./look.js";
import { idText, linkHref } from "./links.js";

// The narrowest a component may be before its row puts fewer side by side (rem).
const BASIS = { stat: 8.5, line: 19, area: 19, bar: 19, timeline: 19, table: 24, text: 18 };

const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

function validDay(s) {
  if (!ISO_DAY.test(s)) return false;
  const d = new Date(`${s}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === s;
}

/** A typed value for a param from address text, or undefined when it does not fit. */
function coerce(def, raw) {
  if (typeof raw !== "string") return undefined;
  switch (def.type) {
    case "choice": {
      const opt = (def.options || []).find((o) => String(o.value) === raw);
      return opt ? opt.value : undefined;
    }
    case "int": {
      if (!/^-?\d{1,16}$/.test(raw)) return undefined;
      const n = Number(raw);
      if (def.min !== null && def.min !== undefined && n < def.min) return undefined;
      if (def.max !== null && def.max !== undefined && n > def.max) return undefined;
      return n;
    }
    case "date":
      return validDay(raw) ? raw : undefined;
    case "text":
      return raw.slice(0, def.max_length || 200);
    case "id":
      return raw === "" ? null : idText(def, raw);
    default:
      return undefined;
  }
}

class Unknown {
  constructor(comp) {
    this.el = h("section", componentProps({ ...comp, type: "unknown" }),
      h("div", { class: "state" }, [
        h("p", { class: "state-title", text: "This part of the page cannot be shown." }),
        h("p", { class: "state-hint", text: `It is a “${String(comp.type)}”, which this version of the dashboard page does not know. Updating easy-ui may fix it.` }),
      ]));
  }

  destroy() {}
}

const STYLE_WAIT_MS = 4000; // a stylesheet that never answers does not keep the dashboard hidden

export class DashboardView {
  /**
   * {spec, initial, onLoaded(outcome), project, stylesheets}: stylesheets are the addresses of the project's
   * stylesheets (left out for easy-ui's own pages that list problems).
   */
  constructor({ spec, initial, onLoaded, project = "", stylesheets = [], back = null, titleOf = null }) {
    this.onLoaded = onLoaded || (() => {});
    this.back = back; // {href, title}: where the back link of a page opened by links goes
    this.titleOf = titleOf || ((slug) => slug);
    this.seq = 0;
    this.latest = new Map();
    this.listeners = new Set();
    this.parts = [];
    this.consumers = new Map(); // query -> [component]
    this.controls = [];
    this.status = h("p", { class: "dash-status eui-status", attrs: { role: "status" } });
    this.banner = h("div", { class: "banner", attrs: { role: "alert" }, hidden: true });
    this.rowsEl = h("div", { class: "rows" });
    this.titleEl = h("h1", { class: "dash-title eui-dashboard-title" });
    this.descEl = h("p", { class: "dash-desc eui-dashboard-description" });
    this.backEl = h("p", { class: "dash-back eui-back", hidden: true });
    // The page asks for one thing to show (an id) when none is chosen, or the one in the address is not there.
    this.notice = h("div", { class: "pick-notice eui-pick", attrs: { role: "status" }, hidden: true });
    this.article = h("article", { class: "dash eui-dashboard" }, [
      this.backEl,
      h("header", { class: "dash-head" }, [h("div", { class: "dash-heading" }, [this.titleEl, this.descEl]), this.status]),
      this.banner,
      this.notice,
      this.rowsEl,
    ]);
    // The dashboard's own document tree, inside a frame that keeps it in its box.
    this.appEl = h("div", { class: "eui-app", dataset: { project: String(project || ""), theme: isDark() ? "dark" : "light" } }, this.article);
    this.host = h("div", { class: "eui-host" });
    this.el = h("div", { class: "eui-frame" }, this.host);
    this.shadow = this.host.attachShadow({ mode: "open" });
    this.sheets = h("div", { class: "eui-sheets", hidden: true });
    this.shadow.append(this.sheets, this.appEl);
    this.unsubscribeTheme = onThemeChange(() => this.themeChanged());
    this.projectSheets = Array.isArray(stylesheets) ? stylesheets : [];
    this.build(spec, initial);
  }

  /** easy-ui's own page listing problems: never drawn with the project's styles. */
  get isProblemPage() {
    return Boolean(this.spec && this.spec.problems);
  }

  /** The project's stylesheets changed (a new version, or a saved change in the preview). */
  setLook(stylesheets) {
    this.projectSheets = Array.isArray(stylesheets) ? stylesheets : [];
    return this.setStylesheets(this.isProblemPage ? [] : this.projectSheets);
  }

  // ---- the look -----------------------------------------------------------

  /**
   * Load easy-ui's stylesheet and the given project stylesheets into the dashboard's tree. easy-ui's own stays
   * in place; new project stylesheets are added after it and the old ones are taken away only once the new ones
   * have loaded, so the dashboard never shows without styles in between.
   */
  setStylesheets(urls) {
    const wanted = Array.isArray(urls) ? urls : [];
    const key = wanted.join("\n");
    if (key === this.sheetsKey) return this.ready;
    this.sheetsKey = key;
    const old = Array.from(this.sheets.querySelectorAll("[data-project]"));
    const sheets = [];
    if (!this.builtin) {
      const own = makeStylesheet(builtinStylesheet());
      this.builtin = own.el;
      sheets.push(own);
      this.host.style.setProperty("visibility", "hidden"); // only before the very first styles
    }
    for (const url of wanted) {
      const sheet = makeStylesheet(url);
      sheet.el.dataset.project = "";
      sheets.push(sheet);
    }
    const loaded = sheets.map((sheet) => sheet.ready);
    const waited = new Promise((resolve) => { setTimeout(resolve, STYLE_WAIT_MS); });
    this.sheets.append(...sheets.map((sheet) => sheet.el));
    this.ready = Promise.race([Promise.all(loaded), waited]).then(() => {
      if (this.sheetsKey !== key) return;
      for (const sheet of old) sheet.remove();
      this.host.style.removeProperty("visibility");
      this.restyle();
    });
    return this.ready;
  }

  themeChanged() {
    this.appEl.dataset.theme = isDark() ? "dark" : "light";
    applyOverrides(this.article, this.spec && this.spec.theme);
    this.restyle();
  }

  restyle() {
    for (const part of this.parts) if (typeof part.restyle === "function") part.restyle();
  }

  /** Tell the page a load ended, once the dashboard's stylesheets are in (pictures wait for both). */
  loaded(outcome) {
    Promise.resolve(this.ready).then(() => this.onLoaded(outcome));
  }

  // ---- params -----------------------------------------------------------

  initParams(spec, initial) {
    // A shared copy (spec.fixed) has the numbers for its own settings only: they cannot be changed.
    if (spec.fixed) initial = null;
    this.paramDefs = new Map((spec.params || []).map((p) => [p.name, p]));
    const old = this.params || new Map();
    const oldMissing = this.notFound || new Set();
    this.params = new Map();
    this.notFound = new Set(); // id params whose value in the address is not one there is
    for (const [name, def] of this.paramDefs) {
      let value;
      if (initial && initial.has(name)) {
        value = coerce(def, initial.get(name));
        if (def.type === "id" && value === undefined) this.notFound.add(name);
      }
      if (value === undefined && !this.notFound.has(name) && old.has(name) && old.get(name) !== null) {
        value = coerce(def, String(old.get(name)));
        if (def.type === "id" && oldMissing.has(name)) this.notFound.add(name);
      }
      this.params.set(name, value === undefined ? def.default : value);
    }
    this.controlled = new Set();
    for (const row of spec.layout || []) {
      for (const c of row) if (c.type === "controls") for (const n of c.params || []) this.controlled.add(n);
    }
  }

  paramsObject() {
    return Object.fromEntries(this.params);
  }

  /** Whether a setting differs from its default (the thing shown, an id, is not a setting to reset). */
  paramsDiffer() {
    for (const [name, def] of this.paramDefs) if (def.type !== "id" && this.params.get(name) !== def.default) return true;
    return false;
  }

  /** The non-default values, for the address bar (an id that was not found stays, so a reload says so again). */
  search() {
    const q = new URLSearchParams();
    for (const [name, def] of this.paramDefs) {
      const v = this.params.get(name);
      if (def.type === "id" && v === null && this.notFound.has(name) && this.addressIds && this.addressIds.has(name)) {
        q.set(name, this.addressIds.get(name));
      } else if (v !== def.default && v !== null) q.set(name, String(v));
    }
    const s = q.toString();
    return s ? `?${s}` : "";
  }

  /** The id params without a value to show: none chosen, or not found. */
  missingIds() {
    const out = [];
    for (const [name, def] of this.paramDefs) if (def.type === "id" && this.params.get(name) === null) out.push(name);
    return out;
  }

  /** A query that needs an id that is missing is not run, and its components wait out of sight. */
  waitsForId(q, missing = this.missingIds()) {
    const used = (this.spec.queries && this.spec.queries[q] && this.spec.queries[q].params) || [];
    return used.some((n) => missing.includes(n) && !this.isChoicesOf(q, n));
  }

  isChoicesOf(q, name) {
    const def = this.paramDefs.get(name);
    return Boolean(def && def.type === "id" && def.choices === q);
  }

  writeAddress() {
    const hash = `#/d/${encodeURIComponent(this.spec.slug)}${this.search()}`;
    if (window.location.hash !== hash) window.history.replaceState(null, "", hash);
  }

  get ctx() {
    return {
      linkHref: (link, columns, row) => (this.spec.fixed ? null : linkHref(link, columns, row)),
      titleOf: (slug) => this.titleOf(slug),
      fixed: this.spec.fixed === "picture" ? "picture" : Boolean(this.spec.fixed),
      params: this.params,
      paramDefs: this.paramDefs,
      queryHasControls: (q) => {
        const used = (this.spec.queries && this.spec.queries[q] && this.spec.queries[q].params) || [];
        return used.some((n) => this.controlled.has(n));
      },
      retry: (q) => this.run([q]),
      relayout: () => this.layoutRows(true),
      setParam: (name, value) => this.setParam(name, value),
      resetParams: () => this.resetParams(),
      paramsDiffer: () => this.paramsDiffer(),
      onParamsChange: (fn) => {
        this.listeners.add(fn);
        return () => this.listeners.delete(fn);
      },
    };
  }

  setParam(name, value) {
    if (!this.paramDefs.has(name) || this.params.get(name) === value) return;
    this.params.set(name, value);
    if (this.notFound.delete(name) && this.addressIds) this.addressIds.delete(name);
    this.paramsChanged([name]);
  }

  /** The address changed to this same dashboard with other values (a link from one of its own rows, back, forward). */
  applyAddress(query) {
    const changed = [];
    this.notFound = new Set();
    this.addressIds = new Map();
    for (const [name, def] of this.paramDefs) {
      let value = query.has(name) ? coerce(def, query.get(name)) : def.default;
      if (def.type === "id" && query.has(name)) {
        this.addressIds.set(name, query.get(name).slice(0, 200));
        if (value === undefined) this.notFound.add(name);
      }
      if (value === undefined) value = def.default;
      if (this.params.get(name) !== value) {
        this.params.set(name, value);
        changed.push(name);
      }
    }
    if (changed.length) this.paramsChanged(changed);
    else this.showPick();
  }

  resetParams() {
    const changed = [];
    for (const [name, def] of this.paramDefs) {
      if (def.type === "id") continue;
      if (this.params.get(name) !== def.default) {
        this.params.set(name, def.default);
        changed.push(name);
      }
    }
    if (changed.length) this.paramsChanged(changed);
  }

  paramsChanged(names) {
    this.writeAddress();
    for (const fn of this.listeners) fn();
    for (const c of this.controls) c.showParamError(null);
    const affected = Object.entries(this.spec.queries || {})
      .filter(([, q]) => (q.params || []).some((p) => names.includes(p)))
      .map(([q]) => q);
    this.showPick();
    this.run(affected);
  }

  // ---- one thing to show (id params) ---------------------------------------

  /**
   * While an id is missing (none chosen, or the one in the address is not there), the parts that show it wait
   * out of sight and a short note says what to do: pick one from the list, or open one from another page.
   */
  showPick() {
    const missing = this.missingIds();
    for (const part of this.parts) {
      const q = part.comp && part.comp.query;
      if (!q) continue;
      const waits = this.waitsForId(q, missing);
      if (waits && !part.el.hidden) {
        part.el.hidden = true;
        part.waitingForId = true;
      } else if (!waits && part.waitingForId) {
        part.el.hidden = false;
        part.waitingForId = false;
      }
    }
    this.layoutRows(true);
    if (!missing.length || this.isProblemPage) {
      this.notice.hidden = true;
      fill(this.notice);
      return;
    }
    const def = this.paramDefs.get(missing[0]);
    const label = def.label || def.name;
    const listed = def.choices && this.controlled.has(def.name) && !this.spec.fixed;
    const gone = this.notFound.has(def.name);
    const title = gone ? `${label} not found` : `No ${label.toLowerCase()} chosen`;
    const pick = listed ? `Pick one in the list “${label}”` : null;
    const open = this.back ? `open one from ${this.back.title}` : "open one from a list on another page";
    let hint;
    if (gone) hint = `It may have been removed, or the link is cut short. ${pick ? `${pick}, or ${open}.` : `${open[0].toUpperCase()}${open.slice(1)}.`}`;
    else hint = pick ? `${pick}, or ${open}.` : `${open[0].toUpperCase()}${open.slice(1)}.`;
    fill(this.notice, [
      h("p", { class: "pick-title", text: title }),
      h("p", { class: "pick-hint", text: hint }),
      this.back ? routeLink(this.back.href, [icon("back"), h("span", { text: `Back to ${this.back.title}` })], { class: "btn-quiet pick-back" }) : null,
    ]);
    this.notice.hidden = false;
  }

  // ---- layout -----------------------------------------------------------

  build(spec, initial) {
    for (const part of this.parts) part.destroy();
    this.parts = [];
    this.consumers = new Map();
    this.controls = [];
    this.listeners = new Set();
    this.spec = spec;
    this.specKey = JSON.stringify(spec);
    this.setStylesheets(this.isProblemPage ? [] : this.projectSheets);
    this.initParams(spec, initial);

    this.article.dataset.dashboard = String(spec.slug || "");
    // An app's own dashboard: that app's (scoped) stylesheets apply to everything in it.
    if (typeof spec.app === "string" && APP_NAME.test(spec.app)) this.article.dataset.app = spec.app;
    else delete this.article.dataset.app;
    document.documentElement.dataset.dashboard = String(spec.slug || "");
    applyOverrides(this.article, spec.theme);
    this.titleEl.textContent = spec.title || spec.slug;
    this.descEl.textContent = spec.description || "";
    this.descEl.hidden = !spec.description;
    // A page opened by links (menu: false) says where it was opened from, with a way back.
    if (spec.menu === false && this.back && spec.fixed !== true) { // a shared copy has nowhere to go back to
      fill(this.backEl, routeLink(this.back.href, [icon("back"), h("span", { text: `Back to ${this.back.title}` })], { class: "back-link" }));
      this.backEl.hidden = false;
    } else {
      fill(this.backEl);
      this.backEl.hidden = true;
    }
    this.addressIds = new Map();
    if (initial) {
      for (const [name, def] of this.paramDefs) {
        if (def.type === "id" && initial.has(name)) this.addressIds.set(name, String(initial.get(name)).slice(0, 200));
      }
    }

    const ctx = this.ctx;
    const rows = (spec.layout || []).map((row, r) => {
      const parts = row.map((comp) => this.make(comp, ctx));
      const types = row.map((c) => c.type);
      // A row that one app added (all its components come from that app) is marked as the app's, too.
      const apps = new Set(row.map((c) => (typeof c.app === "string" && APP_NAME.test(c.app) ? c.app : "")));
      const rowApp = apps.size === 1 ? [...apps][0] : "";
      const el = h("div", {
        class: [
          "row",
          "eui-row",
          types.every((t) => t === "stat") ? "row-stats" : null,
          types.includes("controls") ? "row-controls" : null,
        ],
        dataset: rowApp ? { row: r + 1, app: rowApp } : { row: r + 1 },
      }, parts.map((p) => p.el));
      const basis = Math.max(...types.map((t) => BASIS[t] || 18));
      el.style.setProperty("--basis", `${basis}rem`);
      el.dataset.items = String(row.length);
      el.dataset.basis = String(basis);
      return el;
    });
    fill(this.rowsEl, rows);
    if (!this.rowsObserver && typeof ResizeObserver === "function") {
      this.rowsObserver = new ResizeObserver(() => this.layoutRows());
      this.rowsObserver.observe(this.rowsEl);
    }
    this.layoutRows();
    this.writeAddress();
    this.showPick();
    if (this.consumers.size) this.run(Array.from(this.consumers.keys()));
    else queueMicrotask(() => this.loaded("ok")); // nothing to load (text only, or a page listing problems)
  }

  /**
   * Share each row's width out evenly: --item-basis on the row (CSS in style.css lets the components of a last,
   * shorter line grow to fill it). Measured on the rows' own box, so it follows the window, a split screen, a
   * zoom or a turned phone, inside the dashboard's own tree.
   */
  layoutRows(force = false) {
    const width = this.rowsEl.clientWidth;
    if (!width) return;
    const rem = Number.parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    for (const el of this.rowsEl.children) {
      // Components left out (hide_empty) do not count; a row with none left takes no room.
      const shown = Array.from(el.children).filter((c) => !c.hidden).length;
      el.hidden = el.children.length > 0 && shown === 0;
      const n = shown || 1;
      if (force) delete el.dataset.cols;
      const gap = Number.parseFloat(getComputedStyle(el).columnGap) || 0;
      const basis = (Number(el.dataset.basis) || 18) * rem;
      const cols = columnsFor(n, width, basis, gap);
      if (el.dataset.cols === String(cols)) continue;
      el.dataset.cols = String(cols);
      el.style.setProperty("--item-basis", cols === 1 ? "100%" : `calc((100% - ${cols - 1} * var(--eui-gap)) / ${cols} - 0.1px)`);
    }
  }

  make(comp, ctx) {
    let part;
    switch (comp.type) {
      case "stat":
        part = new Stat(comp, ctx);
        break;
      case "line":
      case "area":
      case "bar":
        part = new Chart(comp, ctx);
        break;
      case "timeline":
        part = new Timeline(comp, ctx);
        break;
      case "table":
        part = new Table(comp, ctx);
        break;
      case "text":
        part = new TextBlock(comp);
        break;
      case "controls":
        part = new Controls(comp, ctx);
        this.controls.push(part);
        // The lists of its id controls are filled by their queries (choices).
        for (const [name, list] of part.lists || []) {
          const q = this.paramDefs.get(name).choices;
          if (!this.consumers.has(q)) this.consumers.set(q, []);
          this.consumers.get(q).push(list);
        }
        break;
      default:
        part = new Unknown(comp);
    }
    this.parts.push(part);
    if (comp.query && typeof part.setResult === "function") {
      if (!this.consumers.has(comp.query)) this.consumers.set(comp.query, []);
      this.consumers.get(comp.query).push(part);
    }
    return part;
  }

  // ---- queries ----------------------------------------------------------

  showBanner(err) {
    if (!err) {
      this.banner.hidden = true;
      fill(this.banner);
      return;
    }
    fill(this.banner, [
      h("p", { class: "banner-title", text: err.message }),
      err.hint ? h("p", { class: "banner-hint", text: err.hint }) : null,
    ]);
    this.banner.hidden = false;
  }

  async run(names) {
    const missing = this.missingIds();
    const wanted = [...new Set(names)].filter((n) => this.consumers.has(n) && !this.waitsForId(n, missing));
    if (!wanted.length) {
      queueMicrotask(() => this.loaded("ok"));
      return;
    }
    const seq = ++this.seq;
    for (const n of wanted) {
      this.latest.set(n, seq);
      for (const c of this.consumers.get(n)) c.setLoading();
    }
    const current = (n) => this.latest.get(n) === seq;
    let noData = null;
    let outcome = "ok";
    try {
      const data = await api.query(this.spec.slug, wanted, this.paramsObject());
      const results = (data && data.results) || {};
      // An id the server does not know (not among its choices): "not found", and its parts wait.
      const unknown = data && Array.isArray(data.unknown) ? data.unknown.filter((n) => this.paramDefs.has(n)) : [];
      if (unknown.length && wanted.every(current)) {
        for (const n of unknown) {
          this.params.set(n, null);
          this.notFound.add(n);
        }
        for (const fn of this.listeners) fn();
        this.showPick();
      }
      for (const n of wanted) {
        if (!current(n)) continue;
        const res = results[n];
        if (res && res.error && res.error.code === "no_data") noData = res.error;
        else if (!res || res.error) outcome = "failed";
        for (const c of this.consumers.get(n) || []) {
          if (res && res.error && res.error.code === "no_data") this.waiting(c);
          else c.setResult(res);
        }
      }
    } catch (err) {
      if (err && err.status === 401) return; // the app shows the sign-in page
      const info = describe(err);
      outcome = info.code === "offline" ? "offline" : "failed";
      if (err && err.code === "bad_param") {
        for (const ctl of this.controls) ctl.showParamError(info);
      }
      if (info.code === "no_data") noData = info;
      for (const n of wanted) {
        if (!current(n)) continue;
        for (const c of this.consumers.get(n) || []) {
          if (info.code === "no_data") this.waiting(c);
          else if (info.code === "bad_param" && c.hasContent) c.done();
          else c.setError(info);
        }
      }
    }
    if (seq === this.seq) {
      this.showBanner(noData);
      this.loaded(outcome);
    }
  }

  waiting(c) {
    c.done();
    c.showEmpty();
    const hint = c.body.querySelector(".state-hint");
    if (hint) hint.textContent = "Waiting for data. See the note at the top of the page.";
  }

  /** The data or the dashboard changed on the server. */
  async refresh() {
    let spec;
    try {
      spec = await api.dashboard(this.spec.slug);
    } catch (err) {
      if (err && err.status === 404) return "gone";
      return "kept";
    }
    if (JSON.stringify(spec) !== this.specKey) {
      const initial = new URLSearchParams(this.search().slice(1));
      this.build(spec, initial);
    } else {
      this.run(Array.from(this.consumers.keys()));
    }
    return "ok";
  }

  setStatus(text, quiet) {
    this.status.textContent = text;
    this.status.classList.toggle("is-quiet", Boolean(quiet));
  }

  destroy() {
    if (this.rowsObserver) this.rowsObserver.disconnect();
    this.rowsObserver = null;
    for (const part of this.parts) part.destroy();
    this.parts = [];
    this.unsubscribeTheme();
    if (document.documentElement.dataset.dashboard === String(this.spec.slug || "")) {
      delete document.documentElement.dataset.dashboard;
    }
  }
}
