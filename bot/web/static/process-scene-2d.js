// Cadangan tanpa WebGL: gambar yang sama di canvas 2D, dengan proyeksi sederhana.
import {
  centerAt, CORE_RADIUS, createLabels, createRunner, ELEVATION, fitView, FOV, onRing, orbitAngle, orbitsFor, PRICE_DOTS, priceRadius,
  randomDirection, RING_OPACITY, spherePoints,
} from "/static/scene-common.js";
import { PALETTE } from "/static/shell.js";

const CORE_POINTS = 500;

export function createScene(canvas, { labels, jobs, now, onStats }) {
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("canvas 2D tidak tersedia");
  const fullRatio = Math.min(window.devicePixelRatio || 1, 1.5);
  let ratio = fullRatio;
  let base = spherePoints(CORE_POINTS);
  const orbits = orbitsFor(jobs).map((o) => ({ ...o, flash: 0, travel: 1 }));
  const names = createLabels(labels, orbits);
  const prices = Array.from({ length: PRICE_DOTS }, () => ({ p: 1, dir: [0, 0, 0] }));
  let busy = false;
  let time = 0;
  let view = null;  // {w, h, d, shift, focal}; shift diisi tiap gambar

  function project([x, y, z], turn) {
    const xr = x * Math.cos(turn) + z * Math.sin(turn);
    const zr = z * Math.cos(turn) - x * Math.sin(turn);
    const yv = y * Math.cos(ELEVATION) - zr * Math.sin(ELEVATION);
    const f = view.focal / (view.d - (y * Math.sin(ELEVATION) + zr * Math.cos(ELEVATION)));
    return [view.w / 2 + xr * f, (view.h * (1 + view.shift)) / 2 - yv * f, f];
  }

  function dot(point, turn, radius, color) {
    const [x, y, f] = project(point, turn);
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(x, y, Math.max(0.5, radius * f), 0, Math.PI * 2);
    ctx.fill();
  }

  function draw(dt, turn, still) {
    if (!view) return { calls: 0, points: 0, ratio };
    time += dt;
    view.shift = centerAt(turn, view.d);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, view.w, view.h);
    ctx.lineWidth = 1;
    ctx.globalAlpha = RING_OPACITY;
    for (const o of orbits) {
      ctx.strokeStyle = PALETTE[o.color];
      ctx.beginPath();
      for (let i = 0; i <= 96; i++) {
        const [x, y] = project(onRing(o, (i / 96) * Math.PI * 2), turn);
        if (i) ctx.lineTo(x, y);
        else ctx.moveTo(x, y);
      }
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
    const spin = time * (busy ? 0.75 : 0.15);
    const color = busy ? PALETTE.accent : PALETTE.soft;
    for (let i = 0; i < base.length; i += 3) {
      const [x, y, z] = [base[i], base[i + 1], base[i + 2]];
      const wave = busy && !still ? 0.2 * Math.sin(x * 5 + time * 4) * Math.cos(z * 5 - time * 3) : 0;
      const w = CORE_RADIUS + wave;
      dot([x * w, y * w, z * w], turn + spin, 0.018, color);
    }
    const t = now();
    const spots = [];
    for (const o of orbits) {
      o.flash = Math.max(0, o.flash - dt);
      o.travel = still ? 1 : Math.min(1, o.travel + dt / 0.7);
      const a = orbitAngle(t, o.every, o.phase);
      const ball = PALETTE[o.color];
      const size = (o.main ? 0.13 : 0.09) * (1 + o.flash * 0.9);
      dot(onRing(o, a), turn, size, ball);
      const [x, y, f] = project(onRing(o, a), turn);
      spots.push({ x, y, r: size * f });
      if (o.travel < 1) dot(onRing(o, a, 1 - o.travel * 0.7), turn, 0.05, ball);
    }
    for (const k of prices) {
      if (k.p >= 1) continue;
      k.p = Math.min(1, k.p + dt * 0.45);
      dot(k.dir.map((c) => c * priceRadius(k.p)), turn, 0.03, PALETTE.muted);
    }
    names.move(spots, view.w, view.h);
    return { calls: 1, points: base.length / 3, ratio };
  }

  function degrade() {
    if (ratio > 1) {
      ratio = 1;
      resize();
    } else {
      base = spherePoints(CORE_POINTS / 2);
    }
  }

  function restore() {
    if (base.length < CORE_POINTS * 3) {
      base = spherePoints(CORE_POINTS);
    } else if (ratio < fullRatio) {
      ratio = fullRatio;
      resize();
    }
  }

  const runner = createRunner(canvas, { draw, degrade, restore, onStats });

  function resize() {
    const { clientWidth: w, clientHeight: h } = canvas;
    if (!w || !h) return;
    canvas.width = Math.round(w * ratio);
    canvas.height = Math.round(h * ratio);
    view = { w, h, ...fitView(w / h), focal: h / 2 / Math.tan((FOV * Math.PI) / 360) };
    runner.redraw();
  }

  const sized = new ResizeObserver(resize);
  sized.observe(canvas);
  resize();
  runner.start();

  return {
    setBusy(value) {
      if (busy === value) return;
      busy = value;
      runner.nudge();
    },
    fire(name) {
      const o = orbits.find((x) => x.job === name);
      if (!o || !runner.moving()) return;
      o.flash = 1;
      o.travel = 0;
    },
    tick() {
      if (!runner.moving()) return;
      const free = prices.find((k) => k.p >= 1);
      if (!free) return;
      free.p = 0;
      free.dir = randomDirection();
    },
    setPaused: runner.setPaused,
    resize,
    destroy() {
      runner.destroy();
      names.destroy();
      sized.disconnect();
    },
  };
}
