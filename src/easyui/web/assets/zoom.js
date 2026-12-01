// Zooming a chart along its horizontal axis, and moving along it while zoomed.
//
//   mouse      drag across the chart to zoom to that part; Shift and drag to move; Ctrl or Cmd with the
//              scroll wheel (or a trackpad pinch) to zoom where the pointer is; Shift with the wheel to move;
//              double-click to go back to the whole chart
//   touch      pinch to zoom; while zoomed, drag sideways with one finger (or two) to move; double-tap to go
//              back. Scrolling the page up and down is left to the browser (touch-action: pan-y).
//   keyboard   the "Reset zoom" button, shown only while zoomed
//
// A plain scroll wheel always scrolls the page. The chart says how its axis maps to pixels (toAxis, plotRect)
// and draws each new window (onChange); this module only turns gestures into windows [lo, hi] in axis units
// (row numbers for a category axis, milliseconds for a time axis). Nothing here reads data.

import { h } from "./dom.js";
import { clampWindow, isWhole, panWindow, zoomWindow } from "./chartmath.js";

const DRAG_MIN_PX = 8; // a shorter drag is a click
const TAP_MS = 320; // two taps within this time (and close together) are a double tap

export class Zoomer {
  /**
   * {el: the element the chart is drawn in, stage: its positioned box (gets the selection and the button),
   *  bounds: {min, max}, least: the narrowest window, plotRect() -> {left, right, top, bottom} in the stage's
   *  pixels, onChange(win, whole), label: the chart's name, describe(win) -> words for screen readers}
   */
  constructor(opts) {
    this.el = opts.el;
    this.stage = opts.stage;
    this.plotRect = opts.plotRect;
    this.onChange = opts.onChange;
    this.describe = opts.describe || (() => "");
    this.bounds = opts.bounds;
    this.least = opts.least;
    this.win = { lo: this.bounds.min, hi: this.bounds.max };
    this.pointers = new Map();
    this.gesture = null;
    this.lastTap = null;
    this.frame = 0;
    this.pending = null;

    this.band = h("div", { class: "zoom-select eui-zoom-select", attrs: { "aria-hidden": "true" }, hidden: true });
    this.button = h("button", {
      class: "zoom-reset eui-zoom-reset",
      type: "button",
      text: "Reset zoom",
      attrs: { "aria-label": `Reset zoom: show all of ${opts.label || "the chart"}` },
      hidden: true,
      on: { click: () => this.reset(true) },
    });
    this.live = h("span", { class: "sr-only", attrs: { "aria-live": "polite" } });
    this.stage.append(this.band, this.button, this.live);
    this.el.classList.add("is-zoomable");

    this.handlers = {
      pointerdown: (e) => this.down(e),
      pointermove: (e) => this.move(e),
      pointerup: (e) => this.up(e),
      pointercancel: (e) => this.cancel(e),
      lostpointercapture: (e) => this.cancel(e),
      wheel: (e) => this.wheel(e),
      dblclick: (e) => this.dblclick(e),
      gesturestart: (e) => this.safariGesture(e, "start"),
      gesturechange: (e) => this.safariGesture(e, "change"),
      keydown: (e) => {
        if (e.key === "Escape" && this.zoomed) this.reset(true);
      },
    };
    for (const [type, fn] of Object.entries(this.handlers)) {
      const target = type === "keydown" ? this.stage : this.el;
      const cancels = type === "wheel" || type === "pointerdown" || type === "dblclick" || type.startsWith("gesture");
      target.addEventListener(type, fn, { passive: !cancels });
    }
  }

  get zoomed() {
    return !isWhole(this.win, this.bounds);
  }

  /** New data or a new size: a new range (the window is kept where it still fits, else the whole range). */
  setBounds(bounds, least) {
    const same = bounds.min === this.bounds.min && bounds.max === this.bounds.max;
    this.bounds = bounds;
    this.least = least;
    if (!same || !this.zoomed) this.win = { lo: bounds.min, hi: bounds.max };
    else this.win = clampWindow(this.win.lo, this.win.hi, bounds.min, bounds.max, least);
    this.showState();
  }

  /** Back to the whole chart. */
  reset(fromUser = false) {
    const hadFocus = this.button.getRootNode().activeElement === this.button;
    this.set({ lo: this.bounds.min, hi: this.bounds.max }, true);
    if (fromUser && hadFocus) {
      // The button goes away: keep the keyboard on the chart's panel (its next control).
      const next = this.stage.parentElement && this.stage.parentElement.querySelector(".btn-toggle");
      if (next) next.focus();
    }
  }

  set(win, final = false) {
    this.win = clampWindow(win.lo, win.hi, this.bounds.min, this.bounds.max, this.least);
    this.pending = this.win;
    if (final) {
      cancelAnimationFrame(this.frame);
      this.frame = 0;
      this.flush(true);
      return;
    }
    if (!this.frame) this.frame = requestAnimationFrame(() => this.flush(false));
  }

  flush(final) {
    this.frame = 0;
    if (!this.pending) return;
    const win = this.pending;
    this.pending = null;
    const whole = isWhole(win, this.bounds);
    this.onChange(whole ? { lo: this.bounds.min, hi: this.bounds.max } : win, whole);
    this.showState(final);
  }

  showState(announce = false) {
    const zoomed = this.zoomed;
    this.button.hidden = !zoomed;
    this.el.classList.toggle("is-zoomed", zoomed);
    if (this.stage.parentElement) this.stage.parentElement.classList.toggle("is-zoomed", zoomed);
    if (announce) this.live.textContent = zoomed ? `Zoomed in: ${this.describe(this.win)}.` : "Showing the whole chart.";
  }

  // ---- pixels and axis units ------------------------------------------------------

  local(e) {
    const r = this.el.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }

  /** The axis value under x (pixels in the chart's box), on the window shown now. */
  valueAt(x, win = this.win) {
    const p = this.plotRect();
    const share = p.right > p.left ? (x - p.left) / (p.right - p.left) : 0.5;
    return win.lo + Math.min(1, Math.max(0, share)) * (win.hi - win.lo);
  }

  inside(pt) {
    const p = this.plotRect();
    return pt.x >= p.left - 2 && pt.x <= p.right + 2 && pt.y >= p.top - 2 && pt.y <= p.bottom + 2;
  }

  // ---- pointers -----------------------------------------------------------------

  down(e) {
    if (e.target === this.button) return;
    const pt = this.local(e);
    if (e.pointerType === "mouse") {
      if (e.button !== 0 || !this.inside(pt)) return;
      this.gesture = e.shiftKey && this.zoomed
        ? { kind: "pan", id: e.pointerId, x0: pt.x, win: { ...this.win } }
        : { kind: "select", id: e.pointerId, x0: pt.x, x: pt.x };
      try {
        this.el.setPointerCapture(e.pointerId);
      } catch {
        // capture is a nicety
      }
      e.preventDefault(); // no text selection while dragging
      return;
    }
    // Touch and pen.
    this.pointers.set(e.pointerId, pt);
    if (this.pointers.size === 2) {
      const [a, b] = [...this.pointers.values()];
      this.gesture = { kind: "pinch", a: { ...a }, b: { ...b }, win: { ...this.win }, moved: true };
      try {
        for (const id of this.pointers.keys()) this.el.setPointerCapture(id);
      } catch {
        // capture is a nicety
      }
    } else if (this.pointers.size === 1) {
      this.gesture = { kind: "touch", id: e.pointerId, x0: pt.x, y0: pt.y, win: { ...this.win }, moved: false, t: e.timeStamp };
    }
  }

  move(e) {
    const g = this.gesture;
    if (!g) return;
    const pt = this.local(e);
    if (g.kind === "select" && e.pointerId === g.id) {
      g.x = pt.x;
      this.drawBand(g.x0, g.x);
    } else if (g.kind === "pan" && e.pointerId === g.id) {
      this.panBy(g, pt.x);
    } else if (g.kind === "touch" && e.pointerId === g.id) {
      const dx = pt.x - g.x0;
      const dy = pt.y - g.y0;
      if (!g.moved && Math.hypot(dx, dy) > 6) g.moved = true;
      // Sideways with one finger moves a zoomed chart; up and down is the page's (the browser scrolls it).
      if (this.zoomed && g.moved && Math.abs(dx) > Math.abs(dy)) this.panBy(g, pt.x);
    } else if (g.kind === "pinch" && this.pointers.has(e.pointerId)) {
      this.pointers.set(e.pointerId, pt);
      const [a, b] = [...this.pointers.values()];
      this.pinchTo(g, a, b);
    }
  }

  up(e) {
    const g = this.gesture;
    if (e.pointerType !== "mouse") {
      this.pointers.delete(e.pointerId);
      if (g && g.kind === "touch" && !g.moved) this.tap(e);
      if (g && g.kind === "pinch") {
        // One finger left on the screen carries on moving the chart.
        if (this.pointers.size === 1) {
          const [id, pt] = [...this.pointers.entries()][0];
          this.gesture = { kind: "touch", id, x0: pt.x, y0: pt.y, win: { ...this.win }, moved: true, t: e.timeStamp };
        } else this.gesture = null;
        this.set(this.win, true);
        return;
      }
      if (g && g.kind === "touch" && g.moved) this.set(this.win, true);
      if (!this.pointers.size) this.gesture = null;
      return;
    }
    if (!g || e.pointerId !== g.id) return;
    this.gesture = null;
    if (g.kind === "select") {
      this.band.hidden = true;
      const pt = this.local(e);
      if (Math.abs(pt.x - g.x0) >= DRAG_MIN_PX) {
        const a = this.valueAt(Math.min(g.x0, pt.x));
        const b = this.valueAt(Math.max(g.x0, pt.x));
        this.set({ lo: a, hi: b }, true);
      }
    } else if (g.kind === "pan") {
      this.set(this.win, true);
    }
  }

  cancel(e) {
    if (e.pointerType !== "mouse") this.pointers.delete(e.pointerId);
    const g = this.gesture;
    if (!g) return;
    if ((g.kind === "select" || g.kind === "pan") && e.pointerId === g.id) {
      this.band.hidden = true;
      this.gesture = null;
    } else if (g.kind !== "select" && g.kind !== "pan" && !this.pointers.size) {
      this.gesture = null;
    }
  }

  tap(e) {
    const pt = this.local(e);
    const last = this.lastTap;
    this.lastTap = { t: e.timeStamp, x: pt.x, y: pt.y };
    if (last && e.timeStamp - last.t < TAP_MS && Math.hypot(pt.x - last.x, pt.y - last.y) < 30) {
      this.lastTap = null;
      if (this.zoomed) this.reset();
    }
  }

  dblclick(e) {
    if (!this.zoomed || e.target === this.button) return;
    e.preventDefault();
    this.reset();
  }

  panBy(g, x) {
    const p = this.plotRect();
    const width = Math.max(1, p.right - p.left);
    const span = g.win.hi - g.win.lo;
    const delta = -((x - g.x0) / width) * span;
    this.set(panWindow(g.win, delta, this.bounds));
  }

  /** Two fingers: the points under them at the start stay under them (sideways only). */
  pinchTo(g, a, b) {
    const p = this.plotRect();
    const width = Math.max(1, p.right - p.left);
    const span0 = g.win.hi - g.win.lo;
    const at = (x) => g.win.lo + ((x - p.left) / width) * span0;
    const va = at(g.a.x);
    const vb = at(g.b.x);
    const d0 = Math.abs(g.a.x - g.b.x);
    const d1 = Math.abs(a.x - b.x);
    // Fingers one above the other say little about a sideways zoom: then only move.
    let perPx = span0 / width;
    if (d0 > 30 && d1 > 10) perPx = Math.abs(va - vb) / d1;
    const span = perPx * width;
    const mid0 = (va + vb) / 2;
    const midX = (a.x + b.x) / 2;
    const lo = mid0 - (midX - p.left) * perPx;
    this.set(clampWindow(lo, lo + span, this.bounds.min, this.bounds.max, this.least));
  }

  // ---- wheel ----------------------------------------------------------------------

  wheel(e) {
    const zoomKey = e.ctrlKey || e.metaKey; // a trackpad pinch arrives as a wheel with Ctrl held
    if (!zoomKey && !(e.shiftKey && this.zoomed)) return; // the page scrolls
    const pt = this.local(e);
    if (!this.inside(pt)) return;
    e.preventDefault();
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1;
    const dx = e.deltaX * unit;
    const dy = e.deltaY * unit;
    const span = this.win.hi - this.win.lo;
    const p = this.plotRect();
    const width = Math.max(1, p.right - p.left);
    if (!zoomKey) {
      // Shift and the wheel: move along (the wheel's turn, or a trackpad's sideways swipe).
      const along = Math.abs(dx) > Math.abs(dy) ? dx : dy;
      this.set(panWindow(this.win, (along / width) * span, this.bounds), true);
      return;
    }
    if (Math.abs(dx) > Math.abs(dy) * 1.5) {
      this.set(panWindow(this.win, (dx / width) * span, this.bounds), true);
      return;
    }
    const factor = Math.exp(Math.max(-1, Math.min(1, dy * 0.0035)));
    this.set(zoomWindow(this.win, this.valueAt(pt.x), factor, this.bounds, this.least), true);
  }

  /** Safari's own pinch events (it sends these instead of Ctrl and the wheel). */
  safariGesture(e, phase) {
    e.preventDefault();
    if (phase === "start") {
      this.safari = { win: { ...this.win }, at: this.valueAt(this.local(e).x) };
      return;
    }
    if (!this.safari || !(e.scale > 0)) return;
    this.set(zoomWindow(this.safari.win, this.safari.at, 1 / e.scale, this.bounds, this.least));
  }

  drawBand(x0, x1) {
    const p = this.plotRect();
    const a = Math.max(p.left, Math.min(x0, x1));
    const b = Math.min(p.right, Math.max(x0, x1));
    this.band.hidden = b - a < 2;
    this.band.style.setProperty("--zoom-left", `${Math.round(a)}px`);
    this.band.style.setProperty("--zoom-width", `${Math.round(b - a)}px`);
    this.band.style.setProperty("--zoom-top", `${Math.round(p.top)}px`);
    this.band.style.setProperty("--zoom-height", `${Math.round(p.bottom - p.top)}px`);
  }

  destroy() {
    cancelAnimationFrame(this.frame);
    for (const [type, fn] of Object.entries(this.handlers)) {
      const target = type === "keydown" ? this.stage : this.el;
      target.removeEventListener(type, fn);
    }
    this.band.remove();
    this.button.remove();
    this.live.remove();
    this.el.classList.remove("is-zoomable", "is-zoomed");
    if (this.stage.parentElement) this.stage.parentElement.classList.remove("is-zoomed");
  }
}
