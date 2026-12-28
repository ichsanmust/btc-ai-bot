// Candlestick + volume chart on Lightweight Charts v4 (global LightweightCharts).
// All times in and out are unix seconds UTC; the chart axis shows WIB (shifted internally).
import { PALETTE } from "/static/shell.js";

const WIB_OFFSET = 7 * 3600;
const C = PALETTE;
const FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';

function toBar(c) {
  return { time: c.time + WIB_OFFSET, open: c.open, high: c.high, low: c.low, close: c.close };
}

function toVol(c) {
  return { time: c.time + WIB_OFFSET, value: c.volume || 0, color: c.close >= c.open ? C.upVol : C.downVol };
}

/**
 * createCandleChart(el, {step}) -> {setCandles(candles, step), updateCandle(candle),
 *   setPriceLines({entry, sl, tp, trailing}), setMarkers(markers), setZones(zones), setLines(defs), destroy()}
 * candles: [{time, open, high, low, close, volume}]; markers: [{time, position, shape, color, text}].
 */
export function createCandleChart(el, opts = {}) {
  const LWC = window.LightweightCharts;
  const chart = LWC.createChart(el, {
    autoSize: true,  // follows the element's CSS size
    layout: { background: { type: "solid", color: C.card }, textColor: C.muted, fontFamily: FONT, fontSize: 12 },
    grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
    rightPriceScale: { borderColor: C.line },
    timeScale: { borderColor: C.line, timeVisible: true, secondsVisible: false, rightOffset: 4 },
    crosshair: {
      mode: LWC.CrosshairMode.Normal,
      vertLine: { color: C.muted, labelBackgroundColor: C.line },
      horzLine: { color: C.muted, labelBackgroundColor: C.line },
    },
    localization: { priceFormatter: (p) => p.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) },
  });
  const candles = chart.addCandlestickSeries({
    upColor: C.up, downColor: C.down, borderUpColor: C.up, borderDownColor: C.down,
    wickUpColor: C.up, wickDownColor: C.down, priceFormat: { type: "price", precision: 1, minMove: 0.1 },
  });
  const volume = chart.addHistogramSeries({
    priceScaleId: "", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false,
  });
  volume.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });

  let step = opts.step || 60;  // bar length in seconds; setCandles may change it
  let firstTime = null;
  let lastTime = null;
  let barMap = new Map();  // bar time (UTC) -> candle
  let lines = [];
  let rawMarkers = [];
  let rawDots = [];
  let dotNodes = [];
  let rawSetup = null;
  let rawZones = [];
  let zoneHost = null;
  let setupHost = null;
  let slBox = null;
  let tpBox = null;
  let dotsHost = null;
  let tipNode = null;
  let rafId = 0;

  function ensureOverlay() {
    const parent = el.parentElement;
    if (!parent || dotsHost) return;
    setupHost = document.createElement("div");
    setupHost.className = "chart-setup";
    slBox = document.createElement("div");
    slBox.className = "setup-zone setup-sl";
    slBox.hidden = true;
    tpBox = document.createElement("div");
    tpBox.className = "setup-zone setup-tp";
    tpBox.hidden = true;
    zoneHost = document.createElement("div");
    setupHost.append(zoneHost, slBox, tpBox);
    dotsHost = document.createElement("div");
    dotsHost.className = "chart-dots";
    tipNode = document.createElement("div");
    tipNode.className = "chart-tip";
    tipNode.hidden = true;
    parent.append(setupHost, dotsHost, tipNode);
  }

  function showTip(dot, x, y) {
    if (!tipNode || !dotsHost) return;
    tipNode.replaceChildren();
    const head = document.createElement("div");
    head.className = "tip-head";
    const who = document.createElement("span");
    who.className = "tip-who";
    who.textContent = dot.who || "";
    const ts = document.createElement("span");
    ts.className = "tip-time num";
    ts.textContent = dot.timeText || "";
    head.append(who, ts);
    tipNode.append(head);
    if (dot.title) {
      const main = document.createElement("div");
      main.className = `tip-main${dot.tone ? ` ${dot.tone}` : ""}`;
      main.textContent = dot.title;
      tipNode.append(main);
    }
    if (dot.body) {
      const body = document.createElement("div");
      body.className = "tip-body";
      body.textContent = dot.body;
      tipNode.append(body);
    }
    tipNode.hidden = false;
    const w = dotsHost.clientWidth;
    const h = dotsHost.clientHeight;
    const tw = tipNode.offsetWidth;
    const th = tipNode.offsetHeight;
    let left = x + 12;
    if (left + tw > w - 8) left = Math.max(8, x - tw - 12);
    let top = y - th - 12;
    if (top < 8) top = Math.min(h - th - 8, y + 14);
    tipNode.style.left = `${Math.round(left)}px`;
    tipNode.style.top = `${Math.round(Math.max(8, top))}px`;
  }

  function hideTip() {
    if (tipNode) tipNode.hidden = true;
  }

  function positionSetup(plotW, plotH) {
    if (!slBox || !tpBox) return;
    if (!rawSetup || firstTime == null) {
      slBox.hidden = true;
      tpBox.hidden = true;
      return;
    }
    const s = rawSetup;
    const b1 = Math.min(Math.max(Math.floor(s.start / step) * step, firstTime), lastTime);
    const b2 = Math.min(Math.max(Math.floor(s.end / step) * step, firstTime), lastTime);
    const x1Raw = chart.timeScale().timeToCoordinate(b1 + WIB_OFFSET);
    const x2Raw = chart.timeScale().timeToCoordinate(b2 + WIB_OFFSET);
    const yEntry = candles.priceToCoordinate(s.entry);
    if (x1Raw == null || x2Raw == null || yEntry == null) {
      slBox.hidden = true;
      tpBox.hidden = true;
      return;
    }
    const left = Math.max(0, Math.min(x1Raw, x2Raw));
    const right = Math.min(plotW, Math.max(Math.max(x1Raw, x2Raw), left + 56));
    const width = right - left;
    if (width < 4) {
      slBox.hidden = true;
      tpBox.hidden = true;
      return;
    }
    const placeZone = (box, yTarget, endTs = s.end, locked = false) => {
      if (yTarget == null) {
        box.hidden = true;
        return;
      }
      const bEnd = Math.min(Math.max(Math.floor(endTs / step) * step, firstTime), lastTime);
      const xEndRaw = chart.timeScale().timeToCoordinate(bEnd + WIB_OFFSET);
      if (xEndRaw == null) {
        box.hidden = true;
        return;
      }
      const zRight = Math.min(plotW, Math.max(Math.max(x1Raw, xEndRaw), left + 40));
      const zWidth = zRight - left;
      const targetAbove = yTarget < yEntry;
      const top = Math.max(0, Math.min(yEntry, yTarget));
      const bottom = Math.min(plotH, Math.max(yEntry, yTarget));
      const height = bottom - top;
      if (height < 2 || zWidth < 4) {
        box.hidden = true;
        return;
      }
      box.hidden = false;
      box.classList.toggle("edge-top", targetAbove);
      box.classList.toggle("edge-bottom", !targetAbove);
      box.classList.toggle("is-locked", !!locked);
      box.style.left = `${left.toFixed(1)}px`;
      box.style.top = `${top.toFixed(1)}px`;
      box.style.width = `${zWidth.toFixed(1)}px`;
      box.style.height = `${height.toFixed(1)}px`;
    };
    placeZone(slBox, s.sl != null ? candles.priceToCoordinate(s.sl) : null, s.end, s.slLocked);
    placeZone(tpBox, s.tp != null ? candles.priceToCoordinate(s.tp) : null, s.tpEnd ?? s.end, false);
  }

  /** Zona skenario selebar area plot; hanya posisi vertikalnya yang mengikuti skala harga. */
  function positionZones() {
    if (!zoneHost) return;
    const width = el.clientWidth - chart.priceScale("right").width();
    zoneHost.style.cssText = `position:absolute;left:0;top:0;width:${width}px;height:${el.clientHeight - 26}px;overflow:hidden`;
    for (const { zone, box, line } of zoneHost.items || []) {
      const top = candles.priceToCoordinate(zone.high);
      const bottom = candles.priceToCoordinate(zone.low);
      const confirm = candles.priceToCoordinate(zone.confirm);
      box.hidden = top == null || bottom == null;
      line.hidden = confirm == null;
      if (!box.hidden) {
        box.style.top = `${top.toFixed(1)}px`;
        box.style.height = `${Math.max(2, bottom - top).toFixed(1)}px`;
      }
      if (!line.hidden) line.style.top = `${confirm.toFixed(1)}px`;
    }
  }

  function renderZoneNodes() {
    if (!zoneHost) return;
    const tag = (text, place, left) => {
      const node = document.createElement("span");
      node.textContent = text;
      node.style.cssText = `position:absolute;left:${left}px;${place};padding:0 4px;border-radius:4px;white-space:nowrap;`
        + `background:${C.card};color:${C.soft};font-size:12px;line-height:16px`;
      return node;
    };
    zoneHost.items = rawZones.map((zone) => {
      const color = zone.side === "LONG" ? C.up : C.down;
      // Label zona dan konfirmasi di sisi yang berlawanan, dan LONG di kolom lain dari SHORT, supaya tidak bertumpuk.
      const above = zone.side !== "LONG";
      const left = above ? 124 : 6;
      const box = document.createElement("div");
      box.className = "chart-zone";
      box.style.cssText = `position:absolute;left:0;right:0;background:${color}21;border-block:1px solid ${color}66`;
      box.append(tag(zone.label, above ? "bottom:100%" : "top:100%", left));
      const line = document.createElement("div");
      line.className = "chart-confirm";
      line.style.cssText = `position:absolute;left:0;right:0;border-top:1px dotted ${color}`;
      line.append(tag(`Konfirmasi ${zone.side}`, above ? "top:1px" : "bottom:1px", left));
      return { zone, box, line };
    });
    zoneHost.replaceChildren(...zoneHost.items.flatMap((i) => [i.box, i.line]));
  }

  /** Rentang harga ikut memuat zona, asal jaraknya tidak lebih dari satu kali rentang candle yang terlihat. */
  function withZones(original) {
    const res = original();
    if (!res || !rawZones.length) return res;
    const { minValue, maxValue } = res.priceRange;
    const span = maxValue - minValue;
    const near = rawZones.flatMap((z) => [z.low, z.high, z.confirm])
      .filter((v) => v >= minValue - span && v <= maxValue + span);
    return { ...res, priceRange: { minValue: Math.min(minValue, ...near), maxValue: Math.max(maxValue, ...near) } };
  }

  function positionDots() {
    rafId = 0;
    if (firstTime == null) return;
    const w = el.clientWidth - 62;  // leave room for right price axis
    const h = el.clientHeight - 26; // leave room for bottom time axis
    positionSetup(w, h);
    positionZones();
    if (!dotsHost || !dotNodes.length) return;
    const placed = [];
    for (const item of dotNodes) {
      const { dot, node } = item;
      const bar = Math.min(Math.max(Math.floor(dot.time / step) * step, firstTime), lastTime);
      const candle = barMap.get(bar);
      const price = dot.price != null ? dot.price : (candle ? candle.close : null);
      if (price == null) {
        node.hidden = true;
        continue;
      }
      const x = chart.timeScale().timeToCoordinate(bar + WIB_OFFSET);
      const y = candles.priceToCoordinate(price);
      if (x == null || y == null || x < 6 || x > w || y < 6 || y > h) {
        node.hidden = true;
        continue;
      }
      let px = x;
      let py = y;
      for (const p of placed) {
        if (Math.abs(p[0] - px) < 11 && Math.abs(p[1] - py) < 11) {
          py -= 14;
        }
      }
      placed.push([px, py]);
      item.x = px;
      item.y = py;
      node.hidden = false;
      node.style.left = `${px.toFixed(1)}px`;
      node.style.top = `${py.toFixed(1)}px`;
    }
  }

  function scheduleDots() {
    if (!rafId) rafId = requestAnimationFrame(positionDots);
  }

  function renderDotNodes() {
    if (!dotsHost) return;
    hideTip();
    dotNodes = [];
    dotsHost.replaceChildren();
    for (const dot of rawDots) {
      const node = document.createElement("button");
      node.type = "button";
      node.className = `chart-dot dot-${dot.kind || "manage"}`;
      node.setAttribute("aria-label", `${dot.who || ""} ${dot.title || ""}`.trim());
      node.hidden = true;
      const item = { dot, node, x: 0, y: 0, pinned: false };
      const otherPinned = () => dotNodes.some((o) => o.pinned && o !== item);
      const restorePinned = () => {
        const p = dotNodes.find((o) => o.pinned);
        if (p) showTip(p.dot, p.x, p.y); else hideTip();
      };
      node.addEventListener("mouseenter", () => { if (!otherPinned()) showTip(dot, item.x, item.y); });
      node.addEventListener("focus", () => { if (!otherPinned()) showTip(dot, item.x, item.y); });
      node.addEventListener("mouseleave", restorePinned);
      node.addEventListener("blur", () => { item.pinned = false; restorePinned(); });
      // Touch: tap toggles the tooltip (hover/focus fire first on tap, so click pins or unpins it).
      node.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (item.pinned) {
          item.pinned = false;
          hideTip();
        } else {
          for (const o of dotNodes) o.pinned = false;
          item.pinned = true;
          showTip(dot, item.x, item.y);
        }
      });
      dotNodes.push(item);
      dotsHost.append(node);
    }
    scheduleDots();
  }

  // Tap/click outside any dot hides the tooltip.
  const onDocPointerDown = (ev) => {
    if (ev.target && ev.target.closest && ev.target.closest(".chart-dot")) return;
    for (const o of dotNodes) o.pinned = false;
    hideTip();
  };
  document.addEventListener("pointerdown", onDocPointerDown);

  chart.timeScale().subscribeVisibleLogicalRangeChange(scheduleDots);
  // Menggeser atau mencubit skala harga tidak punya event sendiri: ikuti gerak penunjuknya.
  const onScaleInput = (ev) => {
    if (ev.type === "pointermove" && !ev.buttons) return;  // hanya lewat, tidak menggeser
    if (dotNodes.length || rawSetup || rawZones.length) scheduleDots();
  };
  for (const type of ["pointermove", "pointerup", "wheel", "touchmove", "dblclick"]) {
    el.addEventListener(type, onScaleInput, { passive: true, capture: true });
  }
  const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(scheduleDots) : null;
  if (ro) ro.observe(el);

  function applyMarkers() {
    if (firstTime == null) {
      candles.setMarkers([]);
      return;
    }
    const out = [];
    for (const m of rawMarkers) {
      if (m.time < firstTime) continue;
      const t = Math.min(Math.floor(m.time / step) * step, lastTime);  // snap onto a bar
      out.push({ ...m, time: t + WIB_OFFSET });
    }
    out.sort((a, b) => a.time - b.time);
    candles.setMarkers(out);
  }

  let overlays = [];

  return {
    setCandles(list, barStep) {
      if (barStep) step = barStep;
      const sorted = [...list].sort((a, b) => a.time - b.time);
      candles.setData(sorted.map(toBar));
      volume.setData(sorted.map(toVol));
      firstTime = sorted.length ? sorted[0].time : null;
      lastTime = sorted.length ? sorted[sorted.length - 1].time : null;
      barMap = new Map(sorted.map((c) => [c.time, c]));
      applyMarkers();
      scheduleDots();
    },
    updateCandle(c) {
      if (lastTime != null && c.time < lastTime) return;  // the library rejects older bars
      candles.update(toBar(c));
      volume.update(toVol(c));
      const grew = lastTime == null || c.time > lastTime;
      if (firstTime == null) firstTime = c.time;
      lastTime = c.time;
      barMap.set(c.time, c);
      if (grew && rawMarkers.length) applyMarkers();
      if (dotNodes.length || rawSetup || rawZones.length) scheduleDots();
    },
    setPriceLines({ entry = null, sl = null, tp = null, trailing = false, tpTitle = "TP" } = {}) {
      for (const l of lines) candles.removePriceLine(l);
      lines = [];
      const add = (price, color, style, title) => {
        if (price == null) return;
        lines.push(candles.createPriceLine({ price, color, lineWidth: 1, lineStyle: style, axisLabelVisible: true, title }));
      };
      add(entry, C.text, LWC.LineStyle.Solid, "Entry");
      add(sl, C.down, LWC.LineStyle.Dashed, trailing ? "SL trail" : "SL");
      add(tp, C.up, LWC.LineStyle.Dashed, tpTitle);
    },
    setMarkers(markers) {
      rawMarkers = markers || [];
      applyMarkers();
    },
    /** Interactive hollow ring dots at exact (time, price) with hover tooltip. */
    setDots(dots) {
      ensureOverlay();
      rawDots = dots || [];
      renderDotNodes();
    },
    /** TradingView-style SL/TP setup box over [start, end]: {start, end, entry, sl, tp, slLabel, tpLabel}. */
    setSetupBox(box) {
      ensureOverlay();
      rawSetup = box || null;
      scheduleDots();
    },
    /** Skenario AI Perencana: [{low, high, confirm, side, label}]; [] membersihkannya. */
    setZones(zones) {
      ensureOverlay();
      rawZones = zones || [];
      renderZoneNodes();
      candles.applyOptions({ autoscaleInfoProvider: withZones });  // memicu hitung ulang rentang harga
      scheduleDots();
    },
    /** Step lines over the candles: [{points: [[time, value]], color, dashed}]; times snap onto bars. */
    setLines(defs) {
      for (const s of overlays) chart.removeSeries(s);
      overlays = (defs || []).map((d) => {
        const series = chart.addLineSeries({
          color: d.color, lineWidth: 1, lineType: LWC.LineType.WithSteps,
          lineStyle: d.dashed ? LWC.LineStyle.Dashed : LWC.LineStyle.Solid,
          priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
        });
        series.setData(toLine(d.points, step, firstTime, lastTime));
        return series;
      });
    },
    /** Resets time zoom/scroll and re-enables right price axis autoScale. */
    resetView() {
      chart.timeScale().resetTimeScale();
      chart.priceScale("right").applyOptions({ autoScale: true });
      scheduleDots();
    },
    destroy() {
      if (ro) ro.disconnect();
      document.removeEventListener("pointerdown", onDocPointerDown);
      if (setupHost) setupHost.remove();
      if (dotsHost) dotsHost.remove();
      if (tipNode) tipNode.remove();
      chart.remove();
    },
  };
}

const DOTS_KEY = "btcbot.dots";
const eyeSvg = (inner) => `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
  stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${inner}</svg>`;
const EYE = '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>';
const EYE_ON = eyeSvg(EYE);
const EYE_OFF = eyeSvg(`${EYE}<path d="M4 3l16 18"/>`);

/** Ikon mata (dicoret saat tersembunyi) untuk tampil/sembunyi titik aktivitas di chart `el`; pilihan diingat dan sama di Dashboard dan Audit. */
export function bindDotsToggle(btn, el) {
  const apply = (hidden) => {
    el.parentElement.classList.toggle("dots-off", hidden);
    btn.parentElement.classList.toggle("dots-off", hidden);
    btn.innerHTML = hidden ? EYE_OFF : EYE_ON;
    btn.title = hidden ? "Tampilkan titik" : "Sembunyikan titik";
    btn.setAttribute("aria-label", btn.title);
  };
  btn.addEventListener("click", () => {
    const hidden = localStorage.getItem(DOTS_KEY) !== "off";
    localStorage.setItem(DOTS_KEY, hidden ? "off" : "on");
    apply(hidden);
  });
  apply(localStorage.getItem(DOTS_KEY) === "off");
}

/** [[time, value]] -> sorted, one point per bar (last wins), clipped to the loaded candles. */
function toLine(points, step, first, last) {
  const byBar = new Map();
  for (const [t, v] of [...points].sort((a, b) => a[0] - b[0])) {
    let bar = Math.floor(t / step) * step;
    if (first != null) bar = Math.min(Math.max(bar, first), last);
    byBar.set(bar, v);
  }
  return [...byBar].sort((a, b) => a[0] - b[0]).map(([t, value]) => ({ time: t + WIB_OFFSET, value }));
}

/**
 * createLineChart(el) -> {setSeries([{points: [[time, value]], color, dashed}]), destroy()}
 * Plain line series (e.g. cumulative R); times in unix seconds UTC, shown in WIB.
 */
export function createLineChart(el) {
  const LWC = window.LightweightCharts;
  let unit = "R";
  const chart = LWC.createChart(el, {
    autoSize: true,
    layout: { background: { type: "solid", color: C.card }, textColor: C.muted, fontFamily: FONT, fontSize: 12 },
    grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
    rightPriceScale: { borderColor: C.line },
    timeScale: { borderColor: C.line, timeVisible: true, secondsVisible: false },
    crosshair: {
      vertLine: { color: C.muted, labelBackgroundColor: C.line },
      horzLine: { color: C.muted, labelBackgroundColor: C.line },
    },
    localization: { priceFormatter: (v) => `${v >= 0 ? "" : "−"}${Math.abs(v).toFixed(2)}${unit}` },
  });
  let series = [];
  return {
    setSeries(defs, suffix = "R") {
      unit = suffix;
      for (const s of series) chart.removeSeries(s);
      series = (defs || []).map((d) => {
        const s = chart.addLineSeries({
          color: d.color, lineWidth: 2, lineStyle: d.dashed ? LWC.LineStyle.Dashed : LWC.LineStyle.Solid,
          priceLineVisible: false, lastValueVisible: true,
        });
        s.setData(toLine(d.points, 1, null, null));
        return s;
      });
      chart.timeScale().fitContent();
    },
    destroy() {
      chart.remove();
    },
  };
}
