"use strict";
(() => {
  const box = document.getElementById("light-curves");
  const status = box.querySelector("[role=status]");
  const MARGIN = { left: 0, right: 0, top: 24, bottom: 28 }; // the sides come from the style sheet
  const rows = document.querySelector(".rows"); // who was observing, on the same time axis
  const TICKS = [1, 2, 5, 10, 15, 30, ...[1, 2, 5, 10, 15, 30, 60, 120, 240, 360, 720].map((m) => m * 60)];
  const LEAST = { time: 5, value: 0.01 }; // the closest zoom, in seconds and on the 0 to 1 scale

  function add(parent, name, attributes = {}, text) {
    const svg = parent instanceof SVGElement || name === "svg";
    const e = svg ? document.createElementNS("http://www.w3.org/2000/svg", name) : document.createElement(name);
    for (const [k, v] of Object.entries(attributes)) e.setAttribute(k, v);
    if (text !== undefined) e.textContent = text;
    return parent.appendChild(e);
  }

  async function load() {
    const reply = await fetch(box.dataset.url);
    if (reply.status === 503) {
      status.textContent = "Waiting for other downloads to finish.";
      await new Promise((done) => setTimeout(done, 1000 * (reply.headers.get("Retry-After") || 5)));
      return load();
    }
    if (reply.status === 429) {
      status.textContent = "Many new flares were opened in the last hour. Try this one again later.";
      return null;
    }
    if (!reply.ok) throw new Error(reply.status);
    return reply.json();
  }

  const loading = add(box, "svg", { class: "loading", viewBox: "0 0 400 150", "aria-hidden": true });
  add(loading, "path", { pathLength: 1, d: "M0 140H110C150 140 150 15 175 15C205 15 215 125 400 135" });

  function show(data) {
    const utc = (iso) => Date.parse(iso + "Z") / 1000;
    const start = utc(data.start), length = utc(data.end) - start;
    const clock = (s, digits) => new Date((start + s) * 1000).toISOString().slice(11, digits);
    const curves = data.series.map((s, i) => {
      const known = s.values.filter((v) => v !== null);
      const low = Math.min(...known), high = Math.max(...known);
      return { ...s, color: `var(--c${i})`, shown: true, scale: (v) => (v - low) / (high - low || 1) };
    });
    const drawn = curves.filter((c) => !c.problem);
    const missing = curves.filter((c) => c.problem).map((c) => `${c.name} (${c.problem})`);
    status.textContent = missing.length ? `Not shown: ${missing.join(", ")}.` : "";
    if (!drawn.length) return;

    const legend = add(box, "div", { class: "legend" });
    const svg = add(box, "svg", { tabindex: 0, role: "img",
      "aria-label": `Normalised intensity against time for ${drawn.map((c) => c.name).join(", ")}. Use the arrow keys to read values.` });
    const tip = add(box, "div", { class: "tip", role: "status", hidden: "" });
    const rowCross = add(rows.querySelector(".over"), "i", { class: "cross", hidden: "" });
    box.append(status);
    const marks = Object.entries(JSON.parse(box.dataset.marks)).filter((m) => m[1])
      .map(([name, iso]) => [name, utc(iso) - start]).sort((a, b) => a[1] - b[1]);
    const reset = add(legend, "button", { type: "button", class: "reset" }, "Reset zoom");
    const full = { left: 0, right: length, low: 0, high: 1 };
    let view = full, x, y, width, height, cross, band, drag = null, at = null;

    function draw() {
      svg.replaceChildren();
      ({ width, height } = svg.getBoundingClientRect());
      for (const side of ["left", "right"])
        MARGIN[side] = parseFloat(getComputedStyle(rows).getPropertyValue(`--${side}`));
      const right = width - MARGIN.right, bottom = height - MARGIN.bottom;
      const span = view.right - view.left, rise = view.high - view.low;
      x = (s) => MARGIN.left + ((s - view.left) / span) * (right - MARGIN.left);
      y = (v) => bottom - ((v - view.low) / rise) * (bottom - MARGIN.top);
      reset.style.visibility = view === full ? "hidden" : "visible"; // keeps its space, so nothing moves
      const clip = add(add(svg, "clipPath", { id: "plot" }), "rect", { x: MARGIN.left, width: right - MARGIN.left });
      // Room for the thickness of a line at the very top or bottom.
      clip.setAttribute("y", MARGIN.top - 2);
      clip.setAttribute("height", bottom - MARGIN.top + 4);
      const grid = [0.25, 0.1, 0.05, 0.02, 0.01, 0.005, 0.002].find((g) => rise / g >= 3) || 0.002;
      for (let i = Math.ceil(view.low / grid - 1e-9); i * grid <= view.high + 1e-9; i++) {
        const v = Number((i * grid).toFixed(3));
        add(svg, "line", { x1: MARGIN.left, x2: right, y1: y(v), y2: y(v) });
        add(svg, "text", { x: MARGIN.left - 6, y: y(v) + 4, "text-anchor": "end" }, v);
      }
      const tick = TICKS.find((t) => (span / t) * (t < 60 ? 80 : 60) < right - MARGIN.left) || 86400;
      for (let s = Math.ceil((start + view.left) / tick) * tick - start; s <= view.right; s += tick)
        add(svg, "text", { x: x(s), y: height - 8, "text-anchor": "middle" }, clock(s, tick < 60 ? 19 : 16));
      let last = -Infinity;
      for (const [name, time] of marks.filter((m) => m[1] >= view.left && m[1] <= view.right)) {
        const place = x(time);
        add(svg, "line", { class: "mark", x1: place, x2: place, y1: MARGIN.top, y2: bottom, "stroke-dasharray": "3 4" });
        if (place - last > 40) {
          add(svg, "text", { x: place, y: 14, "text-anchor": "middle" }, name);
          last = place;
        }
      }
      for (const c of drawn.filter((c) => c.shown)) {
        let d = "", pen = "M";
        c.seconds.forEach((s, i) => {
          if (c.values[i] === null) { pen = "M"; return; }
          d += `${pen}${x(s).toFixed(1)} ${y(c.scale(c.values[i])).toFixed(1)}`;
          pen = "L";
        });
        add(svg, "path", { d, "clip-path": "url(#plot)" }).style.stroke = c.color;
      }
      cross = add(svg, "line", { class: "cross", y1: MARGIN.top, y2: bottom, visibility: "hidden" });
      for (const e of rows.querySelectorAll("[data-start]")) {
        e.style.left = `${(100 * (e.dataset.start - start - view.left)) / span}%`;
        e.style.width = `${(100 * (e.dataset.end - e.dataset.start)) / span}%`;
      }
      band = add(svg, "rect", { class: "band", visibility: "hidden" });
    }

    function point(s) {
      at = s === null ? null : Math.min(view.right, Math.max(view.left, s));
      tip.hidden = at === null;
      cross.setAttribute("visibility", at === null ? "hidden" : "visible");
      rowCross.hidden = at === null;
      if (at === null) return;
      rowCross.style.left = `${(100 * (at - view.left)) / (view.right - view.left)}%`;
      cross.setAttribute("x1", x(at));
      cross.setAttribute("x2", x(at));
      tip.replaceChildren();
      add(tip, "strong", {}, `${clock(at, 19)} UTC`);
      for (const c of drawn.filter((c) => c.shown)) {
        let i = c.seconds.findIndex((t) => t >= at);
        if (i < 0) i = c.seconds.length - 1;
        if (i > 0 && at - c.seconds[i - 1] < c.seconds[i] - at) i--;
        // Outside the curve or in a gap there is nothing to read.
        const near = Math.abs(c.seconds[i] - at) <= 60 && c.values[i] !== null;
        const row = add(tip, "div");
        add(row, "i").style.background = c.color;
        add(row, "span", {}, c.name);
        add(row, "b", {}, near ? `${c.scale(c.values[i]).toFixed(2)}  (${c.unit === "W/m²" ? c.values[i].toExponential(3) : c.values[i].toPrecision(4)} ${c.unit})` : "–");
      }
      const left = x(at) + 12 + tip.offsetWidth > width ? x(at) - 12 - tip.offsetWidth : x(at) + 12;
      tip.style.left = `${Math.max(0, left)}px`;
      // On a phone it would hide the curves, so it goes below them.
      const down = tip.offsetWidth > width / 2 ? height : MARGIN.top;
      tip.style.top = `${svg.getBoundingClientRect().top - box.getBoundingClientRect().top + down}px`;
    }

    for (const c of drawn) {
      const button = add(legend, "button", { type: "button", "aria-pressed": true });
      add(button, "i").style.background = c.color;
      button.append(c.name);
      legend.insertBefore(button, reset);
      button.onclick = () => {
        c.shown = !c.shown;
        button.setAttribute("aria-pressed", c.shown);
        draw();
      };
    }
    // Pixels to seconds and to the 0 to 1 scale.
    const time = (px) => view.left + ((px - MARGIN.left) / (width - MARGIN.left - MARGIN.right)) * (view.right - view.left);
    const value = (py) => view.high - ((py - MARGIN.top) / (height - MARGIN.top - MARGIN.bottom)) * (view.high - view.low);

    // Where the pointer is, kept inside the plot.
    function place(e) {
      const edge = svg.getBoundingClientRect();
      return [
        Math.min(width - MARGIN.right, Math.max(MARGIN.left, e.clientX - edge.left)),
        Math.min(height - MARGIN.bottom, Math.max(MARGIN.top, e.clientY - edge.top)),
      ];
    }

    // The dragged area. As in Plotly, a mostly straight drag zooms in one direction only.
    function area([px, py]) {
      const across = Math.abs(px - drag[0]), down = Math.abs(py - drag[1]);
      const out = { x: Math.min(px, drag[0]), y: Math.min(py, drag[1]), width: across, height: down };
      if (down < Math.min(Math.max(across * 0.6, 8), 20)) {
        if (across < 8) return null;
        return { ...out, y: MARGIN.top, height: height - MARGIN.top - MARGIN.bottom };
      }
      if (across < Math.min(down * 0.6, 20))
        return { ...out, x: MARGIN.left, width: width - MARGIN.left - MARGIN.right };
      return out;
    }

    function zoom(to) {
      view = to;
      // Up and down moves the page, unless there is more of the graph to see that way.
      svg.style.touchAction = view.high - view.low < 1 ? "none" : "pan-y";
      draw();
      point(null);
    }

    function stop() {
      drag = null;
      band.setAttribute("visibility", "hidden");
    }

    svg.onmousedown = (e) => e.preventDefault(); // no focus outline, which is for the keyboard
    svg.onpointerdown = (e) => {
      if (e.button || e.pointerType === "touch") return;
      svg.setPointerCapture(e.pointerId);
      drag = place(e);
      point(time(drag[0]));
    };
    svg.onpointermove = (e) => {
      if (e.pointerType === "touch") return;
      const here = place(e), selected = drag && area(here);
      band.setAttribute("visibility", selected ? "visible" : "hidden");
      if (!selected) return point(time(here[0]));
      point(null);
      for (const [k, v] of Object.entries(selected)) band.setAttribute(k, v);
    };
    svg.onpointerup = (e) => {
      const a = drag && area(place(e));
      stop();
      if (!a) return;
      const to = { left: time(a.x), right: time(a.x + a.width), low: value(a.y + a.height), high: value(a.y) };
      if (to.right - to.left >= LEAST.time && to.high - to.low >= LEAST.value) zoom(to);
    };
    svg.onpointercancel = stop;
    svg.ondblclick = reset.onclick = () => zoom(full);
    svg.onblur = () => point(null);
    svg.onpointerleave = (e) => { if (e.pointerType !== "touch") point(null); };
    // On a phone the values stay after the finger lifts, until something else is touched.
    document.addEventListener("pointerdown", (e) => { if (!svg.contains(e.target)) point(null); });

    // Touch: pinch to zoom, one finger to move when zoomed in or read values when not.
    let touch = null, tap = null;

    // Keep a range inside the limits without changing its length, unless it is too long or short.
    function fit(from, span, least, most) {
      span = Math.min(most, Math.max(least, span));
      from = Math.min(most - span, Math.max(0, from));
      return [from, from + span];
    }

    // Remember where the fingers and the view were. Runs whenever a finger is added or lifted.
    function grip(e) {
      const points = [...e.touches].slice(0, 2).map(place);
      const [a, b = a] = points;
      const across = Math.abs(a[0] - b[0]), down = Math.abs(a[1] - b[1]);
      const middle = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      return { count: points.length, across, down, middle, view, time: time(middle[0]), value: value(middle[1]) };
    }

    function touched(e) {
      if (e.touches.length > 1) e.preventDefault(); // or the page could scroll during a pinch
      const alone = e.type === "touchstart" && e.touches.length === 1;
      touch = e.touches.length ? { ...grip(e), moved: !alone } : null;
      if (alone) point(touch.time);
    }

    function moved(e) {
      if (!touch) return;
      if (e.touches.length > 1) e.preventDefault();
      const now = grip(e), old = touch.view;
      if (Math.hypot(now.middle[0] - touch.middle[0], now.middle[1] - touch.middle[1]) > 8) touch.moved = true;
      if (now.count === 1 && view === full) return point(now.time);
      if (!touch.moved) return;
      // Fingers side by side zoom time, one above the other intensity, and diagonally both.
      const wide = now.count > 1 && touch.across > touch.down / 2, tall = now.count > 1 && touch.down > touch.across / 2;
      const span = (old.right - old.left) * (wide ? touch.across / Math.max(now.across, 1) : 1);
      const rise = (old.high - old.low) * (tall ? touch.down / Math.max(now.down, 1) : 1);
      // The point that was between the fingers stays between them.
      const part = (now.middle[0] - MARGIN.left) / (width - MARGIN.left - MARGIN.right);
      const up = 1 - (now.middle[1] - MARGIN.top) / (height - MARGIN.top - MARGIN.bottom);
      const [left, right] = fit(touch.time - part * span, span, LEAST.time, length);
      const [low, high] = fit(touch.value - up * rise, rise, LEAST.value, 1);
      zoom(right - left === length && high - low === 1 ? full : { left, right, low, high });
    }

    svg.addEventListener("touchstart", touched, { passive: false });
    svg.addEventListener("touchmove", moved, { passive: false });
    svg.addEventListener("touchcancel", () => { touch = tap = null; });
    svg.addEventListener("touchend", (e) => {
      const last = tap;
      tap = touch && !touch.moved ? { at: e.timeStamp, x: touch.middle[0] } : null;
      if (tap && last && tap.at - last.at < 350 && Math.abs(tap.x - last.x) < 30) {
        tap = null;
        zoom(full);
      }
      touched(e);
    });
    svg.onkeydown = (e) => {
      const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (move) {
        e.preventDefault();
        const span = view.right - view.left;
        point(at === null ? view.left + span / 2 : at + (move * span) / 100);
      } else if (e.key === "Escape") {
        stop();
        point(null);
      }
    };
    new ResizeObserver(() => { drag = null; zoom(view); }).observe(svg);
  }

  load().finally(() => loading.remove()).then((data) => data && show(data)).catch((error) => {
    console.error(error);
    status.textContent = "The light curves could not be loaded. Reload the page to try again.";
  });
})();
