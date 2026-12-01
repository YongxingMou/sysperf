/* sysperf web UI: renders the widget list produced by spa/engine.py. No dependencies. */
(function () {
  "use strict";
  const DATA = JSON.parse(document.getElementById("sysperf-data").textContent);
  const root = document.getElementById("app");

  // ---------- helpers ----------
  function el(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    if (attrs) for (const k in attrs) {
      const v = attrs[k];
      if (v == null) continue;
      if (k === "class") e.className = v;
      else if (k === "text") e.textContent = v;
      else if (k === "style") e.style.cssText = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v);
    }
    for (const c of kids) if (c != null) e.append(c);
    return e;
  }
  const SVGNS = "http://www.w3.org/2000/svg";
  function sv(tag, attrs) {
    const e = document.createElementNS(SVGNS, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    return e;
  }
  function cssv(name) {
    return getComputedStyle(root).getPropertyValue(name).trim();
  }
  function seriesColor(i) { return cssv("--series-" + ((i % 8) + 1)); }
  const SEQ = ["--seq-100", "--seq-200", "--seq-300", "--seq-400", "--seq-500", "--seq-600", "--seq-700"];

  function fmt(v, f) {
    if (v === null || v === undefined || v === "") return "";
    if (f === "str" || typeof v === "string") return String(v);
    if (f === "id") return String(v);
    if (f === "int") return Math.round(v).toLocaleString("en-US");
    if (f === "pct") return (Math.abs(v) < 1 ? v.toFixed(2) : v.toFixed(1)) + "%";
    if (f === "us") return v.toFixed(1) + " us";
    if (f === "ms") return v.toFixed(2) + " ms";
    if (f === "s") return v.toFixed(3) + " s";
    if (f && f[0] === "f") return v.toLocaleString("en-US", {
      minimumFractionDigits: +f.slice(1), maximumFractionDigits: +f.slice(1) });
    return String(v);
  }
  function fmtTime(s) {
    const a = Math.abs(s);
    if (a < 5e-10) return "0";
    if (a >= 1) return s.toFixed(3) + " s";
    if (a >= 1e-3) return (s * 1e3).toFixed(3) + " ms";
    return (s * 1e6).toFixed(1) + " us";
  }
  function tickStep(lo, hi, n) {
    const t = niceTicks(lo, hi, n);
    return t.length > 1 ? t[1] - t[0] : (hi - lo) || 1;
  }
  function fmtTick(v, step) {
    if (Math.abs(v) < step * 1e-6) return "0";
    const dec = Math.max(0, Math.ceil(-Math.log10(step) - 1e-9));
    return v.toFixed(dec) + " s";
  }
  // draw a time label on a canvas without running past either end of [xmin, xmax]
  function axisLabel(g, text, x, y, xmin, xmax) {
    const w = g.measureText(text).width;
    g.textAlign = "left";
    g.fillText(text, Math.min(Math.max(x - w / 2, xmin), xmax - w), y);
  }
  function niceTicks(lo, hi, n) {
    if (!(hi > lo)) { hi = lo + 1; }
    const span = hi - lo;
    const step0 = Math.pow(10, Math.floor(Math.log10(span / n)));
    const err = span / n / step0;
    const step = step0 * (err >= 7.5 ? 10 : err >= 3.5 ? 5 : err >= 1.5 ? 2 : 1);
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(+v.toFixed(12));
    return out;
  }
  function yTickFmt(ticks) {
    const step = ticks.length > 1 ? ticks[1] - ticks[0] : 1;
    const top = Math.max(...ticks.map(Math.abs));
    let div = 1, suf = "";
    if (top >= 1e9) { div = 1e9; suf = "G"; } else if (top >= 1e6) { div = 1e6; suf = "M"; } else if (top >= 1e4) { div = 1e3; suf = "k"; }
    const dec = Math.max(0, Math.ceil(-Math.log10(step / div) - 1e-9));
    return (v) => (v / div).toFixed(dec) + (v ? suf : "");
  }
  function shortNum(v) {
    const a = Math.abs(v);
    if (a >= 1e9) return (v / 1e9).toFixed(1) + "G";
    if (a >= 1e6) return (v / 1e6).toFixed(1) + "M";
    if (a >= 1e4) return (v / 1e3).toFixed(0) + "k";
    if (a >= 100) return v.toFixed(0);
    if (a >= 1) return v.toFixed(1).replace(/\.0$/, "");
    return v.toPrecision(2);
  }

  // one shared tooltip
  const tip = el("div", { class: "tip" });
  document.body.append(tip);
  function showTip(ev, head, rows) {
    tip.replaceChildren();
    if (head) tip.append(el("div", { class: "h", text: head }));
    for (const r of rows) {
      const row = el("div", { class: "row" });
      if (r.color) row.append(el("i", { style: "background:" + r.color }));
      row.append(el("b", { text: r.value }));
      if (r.label) row.append(el("span", { class: "k", text: r.label }));
      tip.append(row);
    }
    tip.style.display = "block";
    const w = tip.offsetWidth, h = tip.offsetHeight;
    let x = ev.clientX + 14, y = ev.clientY + 14;
    if (x + w > innerWidth - 8) x = ev.clientX - w - 14;
    if (y + h > innerHeight - 8) y = ev.clientY - h - 14;
    tip.style.left = x + "px";
    tip.style.top = y + "px";
  }
  function hideTip() { tip.style.display = "none"; }

  function card(wd, body) {
    const c = el("div", { class: "card" });
    if (wd.title) c.append(el("h3", { text: wd.title }));
    if (wd.note) c.append(el("p", { class: "note", text: wd.note }));
    if (body) c.append(body);
    return c;
  }

  // charts redraw on resize / theme change
  const redraws = new Set();
  let resizeTimer = 0;
  addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => redraws.forEach((f) => f()), 120);
  });

  // ---------- jump-to-timeline ----------
  const HAS_TIMELINE = DATA.modules.some((m) => m.widgets.some((w) => w.type === "timeline"));
  function jumpTo(t0, t1, mark) {
    const mod = DATA.modules.find((m) => m.widgets.some((w) => w.type === "timeline"));
    if (!mod) return;
    pendingZoom = [t0, t1, mark || null];
    if (location.hash !== "#/" + mod.name) location.hash = "#/" + mod.name;
    else applyPendingZoom();
  }
  let pendingZoom = null;
  function applyPendingZoom() {
    if (!pendingZoom) return;
    const z = pendingZoom;
    pendingZoom = null;
    dispatchEvent(new CustomEvent("sysperf-zoom", { detail: { t0: z[0], t1: z[1], mark: z[2] } }));
  }

  // ---------- widgets ----------
  function renderTiles(wd, linkModule) {
    const g = el("div", { class: "tiles" });
    for (const t of wd.items) {
      const tl = el("div", { class: "tile" + (linkModule && t.module ? " link" : "") },
        t.module && linkModule ? el("span", { class: "mod", text: titleOf(t.module) }) : null,
        el("div", { class: "label", text: t.label }),
        el("div", { class: "value", text: fmt(t.value, t.fmt) }),
        t.note ? el("div", { class: "tnote", text: t.note }) : null);
      if (linkModule && t.module) tl.addEventListener("click", () => { location.hash = "#/" + t.module; });
      g.append(tl);
    }
    return g;
  }

  // a column holds a trace time (seconds) when its label ends in " s"
  const isTimeCol = (c) => / s$/.test(c.label) && c.fmt !== "str";
  function renderTable(wd) {
    const cols = wd.cols;
    let rows = wd.rows.slice();
    let sortKey = wd.sort, desc = wd.desc !== false, filter = "", showAll = false;
    const limit = wd.limit || 50;
    const box = el("div", { class: "tscroll" });
    const count = el("span", { class: "muted" });
    const more = el("button", { text: "显示全部", onclick: () => { showAll = !showAll; draw(); } });
    const search = el("input", { type: "search", placeholder: "过滤…", oninput: (e) => { filter = e.target.value.toLowerCase(); draw(); } });
    const csv = el("button", { text: "CSV", onclick: () => {
      const lines = [cols.map((c) => c.label).join(",")].concat(view().map((r) => r.map((v) => {
        const s = v == null ? "" : String(v);
        return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
      }).join(",")));
      const a = el("a", { href: URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" })),
                          download: (wd.title || "table") + ".csv" });
      a.click();
    } });
    function view() {
      let r = rows;
      if (filter) r = r.filter((row) => row.some((v) => v != null && String(v).toLowerCase().includes(filter)));
      if (sortKey) {
        const i = cols.findIndex((c) => c.key === sortKey);
        const num = cols[i].fmt !== "str";
        r = r.slice().sort((a, b) => {
          let x = a[i], y = b[i];
          if (num) { x = x == null ? -Infinity : +x; y = y == null ? -Infinity : +y; return desc ? y - x : x - y; }
          return desc ? String(y).localeCompare(String(x)) : String(x).localeCompare(String(y));
        });
      }
      return r;
    }
    function draw() {
      const v = view();
      const shown = showAll ? v : v.slice(0, limit);
      const t = el("table", { class: "data" });
      const hr = el("tr");
      cols.forEach((c) => {
        const th = el("th", { class: (c.fmt !== "str" ? "num " : "") + (sortKey === c.key ? "sorted" + (desc ? "" : " asc") : ""),
                              text: c.label });
        th.addEventListener("click", () => {
          if (sortKey === c.key) desc = !desc; else { sortKey = c.key; desc = c.fmt !== "str"; }
          draw();
        });
        hr.append(th);
      });
      t.append(el("thead", null, hr));
      const tb = el("tbody");
      for (const r of shown) {
        const tr = el("tr");
        r.forEach((v, i) => {
          const c = cols[i];
          const td = el("td", { class: c.fmt !== "str" ? "num" : (String(v).length > 60 ? "wrap" : null) });
          if (HAS_TIMELINE && isTimeCol(c) && typeof v === "number") {
            const durIdx = cols.findIndex((x) => /^(d|lat)$/.test(x.key));
            const a = el("a", { class: "jump", text: fmt(v, c.fmt), title: "在时间线中查看" });
            a.addEventListener("click", () => {
              let dur = 0;
              if (durIdx >= 0) {
                const unit = cols[durIdx].label;
                dur = +r[durIdx] * (/ms/.test(unit) ? 1e-3 : /us/.test(unit) ? 1e-6 : 0);
              }
              const pad = Math.max(dur * 0.5, 0.002);
              jumpTo(v - pad, v + dur + pad, [v, v + dur]);
            });
            td.append(a);
          } else td.textContent = fmt(v, c.fmt);
          tr.append(td);
        });
        tb.append(tr);
      }
      t.append(tb);
      box.replaceChildren(t);
      count.textContent = v.length === rows.length ? rows.length + " 行" : v.length + " / " + rows.length + " 行";
      more.style.display = v.length > limit ? "" : "none";
      more.textContent = showAll ? "只显示前 " + limit + " 行" : "显示全部 " + v.length + " 行";
    }
    draw();
    const c = card(wd);
    c.append(el("div", { class: "tbar" }, search, count, more, csv), box);
    return c;
  }

  function legend(names, kind, colors) {
    const lg = el("div", { class: "legend" });
    names.forEach((n, i) => lg.append(el("span", null,
      el("i", { class: kind, style: "background:" + (colors ? colors[i] : seriesColor(i)) }), n)));
    return lg;
  }

  function dataTable(head, rows) {
    const d = el("details", { class: "dt" }, el("summary", { text: "数据表" }));
    d.addEventListener("toggle", () => {
      if (!d.open || d.dataset.done) return;
      d.dataset.done = 1;
      const t = el("table", { class: "data" });
      t.append(el("thead", null, el("tr", null, ...head.map((h) => el("th", { text: h })))));
      const tb = el("tbody");
      rows.slice(0, 2000).forEach((r) => tb.append(el("tr", null, ...r.map((v) => el("td", { class: typeof v === "number" ? "num" : null, text: typeof v === "number" ? shortNum(v) : v })))));
      t.append(tb);
      d.append(el("div", { class: "tscroll" }, t));
      if (rows.length > 2000) d.append(el("div", { class: "muted", text: "只显示前 2000 行；完整数据见 report.json" }));
    });
    return d;
  }

  function renderLine(wd) {
    const series = wd.series.filter((s) => s.points.length);
    const c = card(wd);
    if (!series.length) { c.append(el("div", { class: "muted", text: "无数据" })); return c; }
    if (series.length > 1) c.append(legend(series.map((s) => s.name), "line"));
    const box = el("div", { class: "chart" });
    c.append(box);
    c.append(dataTable(["series", "t (s)", wd.unit],
      [].concat(...series.map((s) => s.points.map((p) => [s.name, +p[0].toFixed(6), p[1]])))));
    let xmin = Infinity, xmax = -Infinity;
    for (const s of series) { xmin = Math.min(xmin, s.points[0][0]); xmax = Math.max(xmax, s.points[s.points.length - 1][0]); }
    const full = [xmin, xmax];
    let dom = full.slice();
    const H = 240, M = { l: 58, r: 14, t: 20, b: 26 };

    function bisect(pts, x) {
      let lo = 0, hi = pts.length - 1;
      while (lo < hi) { const m = (lo + hi + 1) >> 1; if (pts[m][0] <= x) lo = m; else hi = m - 1; }
      return lo;
    }
    function draw() {
      const W = Math.max(box.clientWidth, 300);
      const iw = W - M.l - M.r, ih = H - M.t - M.b;
      let ymin = Infinity, ymax = -Infinity;
      for (const s of series) for (const p of s.points) {
        if (p[0] < dom[0] || p[0] > dom[1]) continue;
        if (p[1] < ymin) ymin = p[1];
        if (p[1] > ymax) ymax = p[1];
      }
      if (ymin === Infinity) { ymin = 0; ymax = 1; }
      if (ymin >= 0 && ymin < 0.3 * ymax) ymin = 0;
      if (ymax === ymin) { ymax += Math.abs(ymax) * 0.1 || 1; ymin = ymin > 0 ? ymin * 0.9 : ymin; }
      const yt = niceTicks(ymin, ymax, 4);
      const y0 = Math.min(ymin, yt[0]), y1 = Math.max(ymax, yt[yt.length - 1]);
      const X = (x) => M.l + (x - dom[0]) / (dom[1] - dom[0] || 1) * iw;
      const Y = (y) => M.t + ih - (y - y0) / (y1 - y0 || 1) * ih;
      const svg = sv("svg", { width: W, height: H });
      const yf = yTickFmt(yt);
      for (const v of yt) {
        svg.append(sv("line", { x1: M.l, x2: W - M.r, y1: Y(v), y2: Y(v), stroke: cssv("--grid"), "stroke-width": 1 }));
        const t = sv("text", { x: M.l - 6, y: Y(v) + 4, "text-anchor": "end" });
        t.textContent = yf(v);
        svg.append(t);
      }
      svg.append(sv("line", { x1: M.l, x2: W - M.r, y1: M.t + ih, y2: M.t + ih, stroke: cssv("--axis") }));
      const xn = Math.max(2, Math.floor(iw / 110)), xs = tickStep(dom[0], dom[1], xn);
      for (const v of niceTicks(dom[0], dom[1], xn)) {
        if (v < dom[0] || v > dom[1]) continue;
        const anchor = X(v) < M.l + 20 ? "start" : X(v) > W - M.r - 20 ? "end" : "middle";
        const t = sv("text", { x: X(v), y: H - 8, "text-anchor": anchor });
        t.textContent = fmtTick(v, xs);
        svg.append(t);
      }
      const ut = sv("text", { x: 4, y: 10 });
      ut.textContent = wd.unit || "";
      svg.append(ut);
      const clip = "c" + Math.random().toString(36).slice(2);
      const cp = sv("clipPath", { id: clip });
      cp.append(sv("rect", { x: M.l, y: M.t - 2, width: iw, height: ih + 4 }));
      svg.append(cp);
      series.forEach((s, si) => {
        let d = "";
        const pts = s.points;
        const a = Math.max(bisect(pts, dom[0]) - 1, 0), b = Math.min(bisect(pts, dom[1]) + 1, pts.length - 1);
        for (let i = a; i <= b; i++) {
          const x = X(pts[i][0]).toFixed(1), y = Y(pts[i][1]).toFixed(1);
          if (i === a) d += "M" + x + " " + y;
          else if (wd.step) d += "H" + x + "V" + y;
          else d += "L" + x + " " + y;
        }
        svg.append(sv("path", { d, fill: "none", stroke: seriesColor(si), "stroke-width": 2,
                                "stroke-linejoin": "round", "clip-path": "url(#" + clip + ")" }));
      });
      const cross = sv("line", { y1: M.t, y2: M.t + ih, stroke: cssv("--axis"), "stroke-width": 1, visibility: "hidden" });
      const sel = sv("rect", { y: M.t, height: ih, fill: cssv("--hover"), stroke: cssv("--axis"), visibility: "hidden" });
      const dots = series.map((s, si) => sv("circle", { r: 4, fill: seriesColor(si), stroke: cssv("--surface-1"), "stroke-width": 2, visibility: "hidden" }));
      svg.append(sel, cross, ...dots);
      const hit = sv("rect", { x: M.l, y: M.t, width: iw, height: ih, fill: "transparent", style: "cursor:crosshair" });
      svg.append(hit);
      const inv = (px) => dom[0] + (px - M.l) / iw * (dom[1] - dom[0]);
      let drag = null;
      hit.addEventListener("pointermove", (e) => {
        const r = svg.getBoundingClientRect();
        const px = Math.min(Math.max(e.clientX - r.left, M.l), M.l + iw);
        const x = inv(px);
        cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.setAttribute("visibility", "visible");
        const rows = [];
        series.forEach((s, si) => {
          let i = bisect(s.points, x);
          if (!wd.step && i + 1 < s.points.length && Math.abs(s.points[i + 1][0] - x) < Math.abs(s.points[i][0] - x)) i++;
          const p = s.points[i];
          if (!p || p[0] > x + (dom[1] - dom[0]) && !wd.step) { dots[si].setAttribute("visibility", "hidden"); return; }
          dots[si].setAttribute("cx", wd.step ? px : X(p[0]));
          dots[si].setAttribute("cy", Y(p[1]));
          dots[si].setAttribute("visibility", "visible");
          rows.push({ color: seriesColor(si), value: fmt(p[1], wd.fmt || "f2") + " " + (wd.unit || ""), label: s.name });
        });
        if (drag) {
          sel.setAttribute("x", Math.min(drag, px)); sel.setAttribute("width", Math.abs(px - drag));
          sel.setAttribute("visibility", "visible");
        }
        showTip(e, fmtTime(x), rows);
      });
      hit.addEventListener("pointerleave", () => {
        cross.setAttribute("visibility", "hidden"); dots.forEach((d) => d.setAttribute("visibility", "hidden")); hideTip();
      });
      hit.addEventListener("pointerdown", (e) => {
        const r = svg.getBoundingClientRect(); drag = e.clientX - r.left; hit.setPointerCapture(e.pointerId);
      });
      hit.addEventListener("pointerup", (e) => {
        if (drag === null) return;
        const r = svg.getBoundingClientRect();
        const px = Math.min(Math.max(e.clientX - r.left, M.l), M.l + iw);
        if (Math.abs(px - drag) > 6) { dom = [inv(Math.min(px, drag)), inv(Math.max(px, drag))]; drag = null; draw(); }
        drag = null; sel.setAttribute("visibility", "hidden");
      });
      hit.addEventListener("dblclick", () => { dom = full.slice(); draw(); });
      box.replaceChildren(svg);
    }
    redraws.add(draw);
    requestAnimationFrame(draw);
    c.append(el("div", { class: "note", style: "margin-top:4px", text: "拖选放大，双击复位" }));
    return c;
  }

  function renderBars(wd) {
    const c = card(wd);
    const vmax = wd.max || Math.max(...wd.items.map((i) => i.value), 1e-9);
    const g = el("div", { class: "hbars" });
    for (const it of wd.items) {
      const bar = el("div", { class: "bar", style: "width:" + Math.max(it.value / vmax * 100, 0) + "%;background:var(--series-1)" });
      const track = el("div", { class: "track" }, bar);
      const hov = (e) => showTip(e, it.label, [{ value: fmt(it.value, wd.fmt) + " " + (wd.unit || ""), label: it.detail || "" }]);
      track.addEventListener("pointermove", hov);
      track.addEventListener("pointerleave", hideTip);
      g.append(el("div", { class: "lab", text: it.label }), track, el("div", { class: "val", text: fmt(it.value, wd.fmt) + (wd.unit === "%" ? "%" : "") }));
    }
    c.append(g);
    return c;
  }

  function renderHist(wd) {
    const c = card(wd);
    const bins = wd.bins;
    const cmax = Math.max(...bins.map((b) => b.count), 1);
    const imax = bins.findIndex((b) => b.count === cmax);
    const h = el("div", { class: "vhist" });
    bins.forEach((b, i) => {
      const col = el("div", { class: "col" },
        i === imax ? el("div", { class: "top", text: fmt(b.count, "int") }) : null,
        el("div", { class: "bar", style: "height:" + (b.count ? Math.max(b.count / cmax * 100, 1.5) : 0) + "%" }));
      col.addEventListener("pointermove", (e) => showTip(e, b.label, [{ value: fmt(b.count, "int"), label: wd.unit }]));
      col.addEventListener("pointerleave", hideTip);
      h.append(col);
    });
    c.append(h, el("div", { class: "vlabels" }, ...bins.map((b) => el("span", { text: b.label, title: b.label }))));
    c.append(dataTable(["区间", wd.unit], bins.map((b) => [b.label, b.count])));
    return c;
  }

  function renderStack(wd) {
    const c = card(wd);
    c.append(legend(wd.series.map((s) => s.name), "rect"));
    const g = el("div", { class: "stack" });
    wd.categories.forEach((cat, ci) => {
      const segs = el("div", { class: "segs" });
      wd.series.forEach((s, si) => {
        const v = s.values[ci];
        if (!(v > 0)) return;
        const seg = el("div", { class: "seg", style: "flex:" + v + " 0 0;background:" + seriesColor(si) });
        seg.addEventListener("pointermove", (e) => showTip(e, cat, [{ color: seriesColor(si), value: fmt(v, wd.fmt), label: s.name }]));
        seg.addEventListener("pointerleave", hideTip);
        segs.append(seg);
      });
      g.append(el("div", { class: "lab", text: cat }), segs);
    });
    c.append(g);
    c.append(dataTable(["", ...wd.series.map((s) => s.name)],
      wd.categories.map((cat, ci) => [cat, ...wd.series.map((s) => +(+s.values[ci]).toFixed(2))])));
    return c;
  }

  function seqColor(f) {
    const steps = SEQ.map(cssv);
    const i = Math.min(Math.floor(f * (steps.length - 1)), steps.length - 2);
    const t = f * (steps.length - 1) - i;
    const a = parseInt(steps[i].slice(1), 16), b = parseInt(steps[i + 1].slice(1), 16);
    const mix = (sh) => Math.round(((a >> sh) & 255) * (1 - t) + ((b >> sh) & 255) * t);
    return "rgb(" + mix(16) + "," + mix(8) + "," + mix(0) + ")";
  }

  function renderHeatmap(wd) {
    const c = card(wd);
    const box = el("div", { class: "chart" });
    c.append(box);
    const ny = wd.ylabels.length, nx = ny ? wd.values[0].length : 0;
    const vmax = wd.vmax || Math.max(1e-9, ...wd.values.map((r) => Math.max(...r)));
    const LW = 92, RH = 16, AX = 22;
    function draw() {
      const W = Math.max(box.clientWidth, 300);
      const H = ny * RH + AX;
      const cv = el("canvas");
      const dpr = devicePixelRatio || 1;
      cv.width = W * dpr; cv.height = H * dpr; cv.style.width = W + "px"; cv.style.height = H + "px";
      const g = cv.getContext("2d");
      g.scale(dpr, dpr);
      const cw = (W - LW) / nx;
      g.font = "11px system-ui, sans-serif";
      g.textBaseline = "middle";
      for (let y = 0; y < ny; y++) {
        g.fillStyle = cssv("--text-secondary");
        g.fillText(wd.ylabels[y], 0, y * RH + RH / 2);
        for (let x = 0; x < nx; x++) {
          const v = wd.values[y][x];
          g.fillStyle = v > 0 ? seqColor(Math.min(v / vmax, 1)) : cssv("--grid");
          g.fillRect(LW + x * cw, y * RH + 1, Math.max(cw - (cw > 4 ? 1 : 0), 0.6), RH - 2);
        }
      }
      g.fillStyle = cssv("--text-muted");
      const end = wd.x0 + nx * wd.dx;
      const hn = Math.max(2, Math.floor((W - LW) / 110)), hs = tickStep(wd.x0, end, hn);
      for (const t of niceTicks(wd.x0, end, hn)) {
        if (t > end) continue;
        axisLabel(g, fmtTick(t, hs), LW + (t - wd.x0) / (end - wd.x0) * (W - LW), ny * RH + AX / 2 + 2, LW, W);
      }
      const pick = (e) => {
        const r = cv.getBoundingClientRect();
        const x = Math.floor((e.clientX - r.left - LW) / cw), y = Math.floor((e.clientY - r.top) / RH);
        return x >= 0 && x < nx && y >= 0 && y < ny ? [x, y] : null;
      };
      cv.addEventListener("pointermove", (e) => {
        const p = pick(e);
        if (!p) return hideTip();
        const t0 = wd.x0 + p[0] * wd.dx;
        showTip(e, wd.ylabels[p[1]] + "  " + fmtTime(t0) + " – " + fmtTime(t0 + wd.dx),
          [{ value: fmt(wd.values[p[1]][p[0]], wd.fmt), label: HAS_TIMELINE ? "点击在时间线中查看" : "" }]);
      });
      cv.addEventListener("pointerleave", hideTip);
      cv.addEventListener("click", (e) => {
        const p = pick(e);
        if (p) jumpTo(wd.x0 + p[0] * wd.dx, wd.x0 + (p[0] + 1) * wd.dx, null);
      });
      cv.style.cursor = HAS_TIMELINE ? "pointer" : "default";
      box.replaceChildren(cv);
    }
    redraws.add(draw);
    requestAnimationFrame(draw);
    const grad = el("div", { class: "grad", style: "background:linear-gradient(90deg," + SEQ.map((s) => "var(" + s + ")").join(",") + ")" });
    c.append(el("div", { class: "heat-legend" }, el("span", { text: "0" }), grad, el("span", { text: fmt(vmax, wd.fmt) })));
    c.append(dataTable(["", "t (s)", wd.unit], [].concat(...wd.ylabels.map((l, y) =>
      wd.values[y].map((v, x) => [l, +(wd.x0 + x * wd.dx).toFixed(6), v])))));
    return c;
  }

  function renderTimeline(wd) {
    const c = card(wd);
    const tasks = wd.tasks;                       // idx -> [pid, comm]
    const topIdx = new Map(wd.top.map((n, i) => [n, i]));
    const taskColorIdx = tasks.map((t) => topIdx.has(t[1]) ? topIdx.get(t[1]) : -1);
    const lanes = [];
    for (const l of wd.lanes) {
      lanes.push({ kind: "cpu", label: l.label, s: l.slices });
      for (const o of wd.overlays || []) {
        const s = o.lanes[String(l.cpu)];
        if (s && s.length) lanes.push({ kind: "ov", label: o.name, s, labels: o.labels });
      }
    }
    const END = wd.end_us;
    let v0 = 0, v1 = END, hl = "", mark = null;   // mark: [us, us] band from a jump
    const LW = 96, AX = 24, CH = 18, OH = 5, GAP = 5;
    const rangeTxt = el("span", { class: "range" });
    const search = el("input", { type: "search", placeholder: "高亮：名称或 PID", oninput: (e) => { hl = e.target.value.trim().toLowerCase(); draw(); } });
    const zoom = (f) => { const m = (v0 + v1) / 2, h = (v1 - v0) * f / 2; setView(m - h, m + h); };
    c.append(el("div", { class: "tl-bar" },
      el("button", { text: "+", onclick: () => zoom(0.5) }), el("button", { text: "−", onclick: () => zoom(2) }),
      el("button", { text: "复位", onclick: () => { mark = null; setView(0, END); } }), search, rangeTxt));
    const ovNames = (wd.overlays || []).map((o) => o.name + "（细条）");
    c.append(legend(wd.top.concat(["其它"], ovNames), "rect",
      wd.top.map((_, i) => seriesColor(i)).concat([cssv("--other")], ovNames.map(() => cssv("--text-muted")))));
    const box = el("div", { class: "chart" });
    c.append(box);
    const cv = el("canvas", { style: "touch-action:none" });
    box.append(cv);
    let W = 0, H = 0, ys = [];
    function setView(a, b) {
      const span = Math.max(b - a, 20);
      a = Math.max(0, Math.min(a, END - span)); b = Math.min(END, a + span);
      v0 = a; v1 = b; draw();
    }
    function match(idx) {
      if (!hl) return true;
      const t = tasks[idx];
      return String(t[0]) === hl || t[1].toLowerCase().includes(hl);
    }
    function first(s, t) {           // first slice index whose end >= t
      let lo = 0, hi = s.length / 3;
      while (lo < hi) { const m = (lo + hi) >> 1; if (s[m * 3] + s[m * 3 + 1] < t) lo = m + 1; else hi = m; }
      return lo;
    }
    function draw() {
      W = Math.max(box.clientWidth, 400);
      ys = []; let y = AX;
      for (const l of lanes) { ys.push(y); y += (l.kind === "cpu" ? CH : OH) + (l.kind === "cpu" ? 1 : GAP); }
      H = y + 4;
      const dpr = devicePixelRatio || 1;
      cv.width = W * dpr; cv.height = H * dpr; cv.style.width = W + "px"; cv.style.height = H + "px";
      const g = cv.getContext("2d");
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, W, H);
      const iw = W - LW, sc = iw / (v1 - v0);
      g.font = "11px system-ui, sans-serif";
      g.textBaseline = "middle";
      g.strokeStyle = cssv("--grid");
      g.fillStyle = cssv("--text-muted");
      const tn = Math.max(2, Math.floor(iw / 120)), ts = tickStep(v0 / 1e6, v1 / 1e6, tn);
      for (const t of niceTicks(v0 / 1e6, v1 / 1e6, tn)) {
        const x = LW + (t * 1e6 - v0) * sc;
        if (x < LW || x > W) continue;
        axisLabel(g, fmtTick(t, ts), x, 10, LW, W);
        g.beginPath(); g.moveTo(Math.round(x) + 0.5, AX - 4); g.lineTo(Math.round(x) + 0.5, H); g.stroke();
      }
      if (mark) {
        const a = LW + (mark[0] - v0) * sc, b = LW + (mark[1] - v0) * sc;
        g.fillStyle = cssv("--hover");
        g.fillRect(Math.max(a, LW), AX - 4, Math.max(b - a, 2), H);
        g.fillStyle = cssv("--axis");
        g.fillRect(Math.max(a, LW), AX - 4, 1, H);
        if (b - a > 2) g.fillRect(b, AX - 4, 1, H);
      }
      const colors = wd.top.map((_, i) => seriesColor(i));
      const other = cssv("--other"), faded = cssv("--grid"), irq = cssv("--text-muted");
      lanes.forEach((l, li) => {
        const y0 = ys[li], h = l.kind === "cpu" ? CH : OH;
        g.textAlign = "left";
        g.fillStyle = l.kind === "cpu" ? cssv("--text-secondary") : cssv("--text-muted");
        if (l.kind === "cpu") g.fillText(l.label, 0, y0 + h / 2);
        const s = l.s;
        let lastPx = -1;
        for (let i = first(s, v0); i < s.length / 3; i++) {
          const st = s[i * 3], du = s[i * 3 + 1], idx = s[i * 3 + 2];
          if (st > v1) break;
          const x = LW + Math.max(st - v0, 0) * sc;
          const w = (Math.min(st + du, v1) - Math.max(st, v0)) * sc;
          if (w < 1 && Math.floor(x) === lastPx) continue;
          lastPx = Math.floor(x);
          if (l.kind === "cpu") {
            const ci = taskColorIdx[idx];
            g.fillStyle = !match(idx) ? faded : ci >= 0 ? colors[ci] : other;
          } else g.fillStyle = irq;
          g.fillRect(x, y0, Math.max(w, 1), h);
          if (l.kind === "cpu" && w > 46) {
            g.fillStyle = "#0b0b0b";
            g.save(); g.beginPath(); g.rect(x + 2, y0, w - 4, h); g.clip();
            g.fillText(tasks[idx][1], x + 3, y0 + h / 2 + 0.5);
            g.restore();
          }
        }
      });
      rangeTxt.textContent = fmtTime(v0 / 1e6) + " – " + fmtTime(v1 / 1e6) + "（跨度 " + fmtTime((v1 - v0) / 1e6) + "）";
    }
    function pick(e) {
      const r = cv.getBoundingClientRect();
      const px = e.clientX - r.left, py = e.clientY - r.top;
      if (px < LW) return null;
      const t = v0 + (px - LW) / (W - LW) * (v1 - v0);
      const li = ys.findIndex((y, i) => py >= y && py < y + (lanes[i].kind === "cpu" ? CH : OH) + 1);
      if (li < 0) return { t };
      const s = lanes[li].s, tol = 2 / ((W - LW) / (v1 - v0));
      for (let i = first(s, t - tol); i < s.length / 3; i++) {
        const st = s[i * 3], du = s[i * 3 + 1];
        if (st > t + tol) break;
        if (st <= t + tol && st + du >= t - tol) return { t, lane: lanes[li], i };
      }
      return { t, lane: lanes[li] };
    }
    let drag = null;
    cv.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, v0, v1 }; cv.setPointerCapture(e.pointerId); });
    cv.addEventListener("pointerup", () => { drag = null; });
    cv.addEventListener("pointermove", (e) => {
      if (drag) {
        const dt = (e.clientX - drag.x) / (W - LW) * (drag.v1 - drag.v0);
        setView(drag.v0 - dt, drag.v1 - dt);
        hideTip();
        return;
      }
      const p = pick(e);
      if (!p || p.i == null) return hideTip();
      const s = p.lane.s, st = s[p.i * 3] / 1e6, du = s[p.i * 3 + 1] / 1e6, idx = s[p.i * 3 + 2];
      if (p.lane.kind === "cpu") {
        const t = tasks[idx];
        showTip(e, p.lane.label, [{ value: t[1] + "-" + t[0], label: "" },
          { value: fmtTime(du), label: "运行时长" }, { value: fmtTime(st), label: "开始" }]);
      } else {
        showTip(e, p.lane.label, [{ color: cssv("--text-muted"), value: p.lane.labels[idx], label: "" },
          { value: fmtTime(du), label: "时长" }, { value: fmtTime(st), label: "开始" }]);
      }
    });
    cv.addEventListener("pointerleave", hideTip);
    cv.addEventListener("wheel", (e) => {
      e.preventDefault();
      const r = cv.getBoundingClientRect();
      const f = Math.min(Math.max((e.clientX - r.left - LW) / (W - LW), 0), 1);
      const t = v0 + f * (v1 - v0);
      const k = Math.pow(1.0015, e.deltaY);
      setView(t - (t - v0) * k, t + (v1 - t) * k);
    }, { passive: false });
    cv.addEventListener("dblclick", () => setView(0, END));
    const onZoom = (e) => {
      if (!cv.isConnected) return;
      const m = e.detail.mark;
      mark = m ? [m[0] * 1e6, m[1] * 1e6] : null;
      setView(e.detail.t0 * 1e6, e.detail.t1 * 1e6);
    };
    addEventListener("sysperf-zoom", onZoom);
    redraws.add(draw);
    requestAnimationFrame(() => { draw(); applyPendingZoom(); });
    c.dataset.timeline = 1;
    return c;
  }

  const RENDER = { tiles: (w) => renderTiles(w), table: renderTable, line: renderLine, bars: renderBars,
                   hist: renderHist, stack: renderStack, heatmap: renderHeatmap, timeline: renderTimeline,
                   text: (w) => card(w, el("pre", { text: w.body })) };

  // ---------- pages ----------
  function titleOf(name) { const m = DATA.modules.find((x) => x.name === name); return m ? m.title : name; }

  function overview() {
    const out = [el("header", { class: "page" },
      el("h1", { text: "概览" }),
      el("div", { class: "sub", text: DATA.trace }))];
    out.push(renderTiles({ items: [
      { label: "采集时长", value: DATA.duration, fmt: "s" },
      { label: "CPU", value: DATA.ncpu, fmt: "int" }].concat(DATA.headline) }, true));
    const kv = el("div", { class: "kv" });
    const keys = ["date", "uname", "modules", "command", "duration", "trace_cmd", "events", "missing_events", "cmdline"];
    for (const k of keys) if (DATA.meta[k]) kv.append(el("div", { class: "k", text: k }), el("div", { class: "v", text: DATA.meta[k] }));
    if (kv.children.length) out.push(card({ title: "采集信息（meta.txt）" }, kv));
    if (DATA.warnings && DATA.warnings.length)
      out.push(card({ title: "解析警告", note: "这些事件的字段和分析器预期的不一致（内核版本差异），已跳过" },
        el("pre", { text: DATA.warnings.join("\n") })));
    return out;
  }

  function page(name) {
    const m = DATA.modules.find((x) => x.name === name);
    if (!m) return overview();
    return [el("header", { class: "page" }, el("h1", { text: m.title }))].concat(
      m.widgets.map((w) => (RENDER[w.type] || ((x) => card(x, el("pre", { text: JSON.stringify(x).slice(0, 400) }))))(w)));
  }

  const nav = el("nav");
  const main = el("main");
  root.append(nav, main);
  function buildNav(active) {
    nav.replaceChildren(el("div", { class: "brand", text: "sysperf" }));
    const add = (name, title) => nav.append(el("a", { href: "#/" + name, class: name === active ? "active" : null, text: title }));
    add("", "概览");
    for (const m of DATA.modules) add(m.name, m.title);
    const sel = el("select", { class: "theme", onchange: (e) => setTheme(e.target.value) },
      ...[["auto", "主题：跟随系统"], ["light", "主题：浅色"], ["dark", "主题：深色"]].map(([v, t]) => {
        const o = el("option", { value: v, text: t });
        if ((localStorage.getItem("sysperf-theme") || "auto") === v) o.selected = true;
        return o;
      }));
    nav.append(sel);
  }
  function setTheme(v) {
    localStorage.setItem("sysperf-theme", v);
    if (v === "auto") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", v);
    route();
  }
  function route() {
    hideTip();
    redraws.clear();
    const name = location.hash.replace(/^#\/?/, "");
    buildNav(name);
    main.replaceChildren(...page(name));
    const tl = main.querySelector("[data-timeline]");
    if (pendingZoom && tl) tl.scrollIntoView({ block: "start" });
    else scrollTo(0, 0);
  }
  const saved = localStorage.getItem("sysperf-theme");
  if (saved && saved !== "auto") document.documentElement.setAttribute("data-theme", saved);
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", route);
  addEventListener("hashchange", route);
  route();
})();
