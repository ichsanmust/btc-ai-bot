// Bagian bersama ruang kontrol 3D dan 2D: orbit, sudut menurut jam asli, dan kapan boleh menggambar.
// Dari dalam ke luar; satu putaran = satu jadwal.
export const ORBITS = [
  { job: "5m", radius: 1.55, tiltX: 0.35, tiltZ: 0, every: 300 },
  { job: "spike", radius: 1.95, tiltX: -0.3, tiltZ: 0.35, every: 900 },
  { job: "1h", radius: 2.4, tiltX: 0.15, tiltZ: -0.3, every: 3600, main: true },
  { job: "4h", radius: 2.85, tiltX: -0.12, tiltZ: 0.15, every: 14400 },
];
export const CORE_RADIUS = 0.92;
export const PRICE_DOTS = 60;
export const FOV = 42;
export const ELEVATION = 0.33;  // radian: dilihat sedikit dari atas

export const orbitsFor = (jobs) => ORBITS.map((o) => ({ ...o, every: jobs.find((j) => j.name === o.job)?.every || o.every }));

/** Sudut bola: bagian jadwal yang sudah berjalan. */
export const orbitAngle = (now, every) => ((now % every) / every) * Math.PI * 2;

/** Titik di cincin, sudah dimiringkan (urutan Euler XYZ, sama dengan Three.js). */
export function onRing(o, a, scale = 1) {
  const x = o.radius * Math.sin(a) * scale;
  const z = -o.radius * Math.cos(a) * scale;
  const x1 = x * Math.cos(o.tiltZ);
  const y1 = x * Math.sin(o.tiltZ);
  return [x1, y1 * Math.cos(o.tiltX) - z * Math.sin(o.tiltX), y1 * Math.sin(o.tiltX) + z * Math.cos(o.tiltX)];
}

/**
 * Jarak kamera dan geseran tegak supaya semua orbit muat di canvas, pada putaran (geser) mana pun.
 * `shift` dalam satuan setengah tinggi canvas.
 */
export function fitView(aspect) {
  const t = Math.tan((FOV * Math.PI) / 360);
  const [sin, cos] = [Math.sin(ELEVATION), Math.cos(ELEVATION)];
  // yang tetap saat diputar hanya tinggi dan jarak dari sumbu tegak
  const points = ORBITS.flatMap((o) => Array.from({ length: 48 }, (_, i) => {
    const [x, y, z] = onRing(o, (i / 48) * Math.PI * 2);
    return [Math.hypot(x, z), y];
  }));
  for (let d = 5; ; d += 0.1) {  // mulai di luar cincin terbesar
    let [low, high, wide] = [0, 0, 0];
    for (const [rho, y] of points) {
      for (const z of [rho, -rho]) {
        const ny = (y * cos - z * sin) / ((d - (y * sin + z * cos)) * t);
        low = Math.min(low, ny);
        high = Math.max(high, ny);
      }
      // tepi samping terjauh cincin yang dilihat berperspektif ada agak di depan, bukan tepat di samping
      wide = Math.max(wide, rho / (Math.sqrt((d - y * sin) ** 2 - (rho * cos) ** 2) * t * aspect));
    }
    if ((high - low <= 1.84 && wide <= 0.93) || d > 30) return { d, shift: (high + low) / 2 };
  }
}

/** Titik tersebar rata di bola berjari-jari 1. */
export function spherePoints(n) {
  const out = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) {
    const y = 1 - (2 * (i + 0.5)) / n;
    const r = Math.sqrt(1 - y * y);
    const a = i * 2.39996;
    out.set([r * Math.cos(a), y, r * Math.sin(a)], i * 3);
  }
  return out;
}

export function randomDirection() {
  const v = [Math.random() - 0.5, (Math.random() - 0.5) * 0.6, Math.random() - 0.5];
  const len = Math.hypot(...v) || 1;
  return v.map((c) => c / len);
}

/** Jarak titik harga dari pusat saat perjalanannya sudah `p` (0 sampai 1). */
export const priceRadius = (p) => 3.5 - 2.65 * p * p;

/**
 * Menggambar paling banyak 30 kali per detik, dan berhenti sama sekali saat dijeda, tab tersembunyi, gambar di luar
 * layar, atau mode kurangi gerakan (satu gambar diam). `draw(dt, turn, still)` menggambar dan mengembalikan statistik;
 * `degrade()` dipanggil bila 2 detik berturut-turut di bawah 24 gambar per detik.
 */
export function createRunner(canvas, { draw, degrade, onStats }) {
  const abort = new AbortController();
  const listen = { signal: abort.signal };
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  let paused = false;
  let onScreen = true;
  let raf = 0;
  let last = 0;
  let turn = 0;
  let drag = null;
  let frames = 0;
  let fps = 0;
  let since = 0;
  let count = 0;
  let slow = 0;

  const visible = () => onScreen && !document.hidden;
  const moving = () => !paused && !reduce.matches && visible();

  function render(dt) {
    const start = performance.now();
    const extra = draw(dt, turn, reduce.matches);
    frames += 1;
    onStats?.({ ...extra, frames, fps, ms: performance.now() - start });
  }

  function loop(t) {
    raf = requestAnimationFrame(loop);
    if (t - last < 1000 / 30 - 4) return;
    const dt = Math.min(Math.max((t - last) / 1000, 0), 0.1);
    last = t;
    if (drag === null) turn += dt * 0.08;
    count += 1;
    if (t - since >= 1000) {
      fps = Math.round((count * 1000) / (t - since));
      // di bawah 6 berarti browser yang menahan putaran (jendela tertutup), bukan perangkat yang lambat
      slow = fps < 24 && fps > 5 ? slow + 1 : 0;
      if (slow >= 2) {
        slow = 0;
        degrade();
      }
      since = t;
      count = 0;
    }
    render(dt);
  }

  function sync() {
    if (moving() && !raf) {
      last = since = performance.now();
      count = slow = 0;
      raf = requestAnimationFrame(loop);
    } else if (!moving() && raf) {
      cancelAnimationFrame(raf);
      raf = 0;
      fps = 0;
    }
  }

  /** Satu gambar di luar putaran: ukuran berubah atau digeser. */
  const refresh = () => { if (!raf && visible()) render(0); };
  /** Keadaan bot berubah: pada mode kurangi gerakan gambar diamnya diperbarui. */
  const nudge = () => { if (reduce.matches && !paused) refresh(); };

  const seen = new IntersectionObserver((entries) => {
    onScreen = entries.at(-1).isIntersecting;
    sync();
  });
  seen.observe(canvas);
  document.addEventListener("visibilitychange", sync, listen);
  reduce.addEventListener("change", () => { sync(); refresh(); }, listen);
  canvas.addEventListener("pointerdown", (ev) => { drag = ev.clientX; canvas.setPointerCapture(ev.pointerId); }, listen);
  canvas.addEventListener("pointermove", (ev) => {
    if (drag === null) return;
    turn += (ev.clientX - drag) * 0.008;
    drag = ev.clientX;
    refresh();
  }, listen);
  for (const type of ["pointerup", "pointercancel"]) canvas.addEventListener(type, () => { drag = null; }, listen);

  return {
    moving,
    refresh,
    nudge,
    start() { sync(); refresh(); },
    setPaused(value) { paused = value; sync(); },
    destroy() {
      cancelAnimationFrame(raf);
      raf = 0;
      seen.disconnect();
      abort.abort();
    },
  };
}
