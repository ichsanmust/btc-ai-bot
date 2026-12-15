// Candlestick + volume chart on Lightweight Charts v4 (global LightweightCharts), gaya X.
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
 *   setPriceLines({entry, sl, tp, trailing}), setMarkers(markers), setLines(defs), destroy()}
 * candles: [{time, open, high, low, close, volume}]; markers: [{time, position, shape, color, text}].
 */
export function createCandleChart(el, opts = {}) {
  const LWC = window.LightweightCharts;
  const chart = LWC.createChart(el, {
    autoSize: true,  // follows the element's CSS size
    layout: { background: { type: "solid", color: C.bg }, textColor: C.muted, fontFamily: FONT, fontSize: 11 },
    grid: { vertLines: { visible: false }, horzLines: { color: C.line } },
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
  let lines = [];
  let rawMarkers = [];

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
      applyMarkers();
    },
    updateCandle(c) {
      if (lastTime != null && c.time < lastTime) return;  // the library rejects older bars
      candles.update(toBar(c));
      volume.update(toVol(c));
      const grew = lastTime == null || c.time > lastTime;
      if (firstTime == null) firstTime = c.time;
      lastTime = c.time;
      if (grew && rawMarkers.length) applyMarkers();
    },
    setPriceLines({ entry = null, sl = null, tp = null, trailing = false } = {}) {
      for (const l of lines) candles.removePriceLine(l);
      lines = [];
      const add = (price, color, style, title) => {
        if (price == null) return;
        lines.push(candles.createPriceLine({ price, color, lineWidth: 1, lineStyle: style, axisLabelVisible: true, title }));
      };
      add(entry, C.text, LWC.LineStyle.Solid, "Entry");
      add(sl, C.down, LWC.LineStyle.Dashed, trailing ? "SL trail" : "SL");
      add(tp, C.up, LWC.LineStyle.Dashed, "TP");
    },
    setMarkers(markers) {
      rawMarkers = markers || [];
      applyMarkers();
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
    destroy() {
      chart.remove();
    },
  };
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
  const chart = LWC.createChart(el, {
    autoSize: true,
    layout: { background: { type: "solid", color: C.bg }, textColor: C.muted, fontFamily: FONT, fontSize: 11 },
    grid: { vertLines: { visible: false }, horzLines: { color: C.line } },
    rightPriceScale: { borderColor: C.line },
    timeScale: { borderColor: C.line, timeVisible: true, secondsVisible: false },
    crosshair: {
      vertLine: { color: C.muted, labelBackgroundColor: C.line },
      horzLine: { color: C.muted, labelBackgroundColor: C.line },
    },
    localization: { priceFormatter: (v) => `${v >= 0 ? "" : "−"}${Math.abs(v).toFixed(2)}R` },
  });
  let series = [];
  return {
    setSeries(defs) {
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
