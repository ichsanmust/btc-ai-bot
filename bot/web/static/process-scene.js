// Ruang kontrol 3D (Three.js): inti AI dari titik, lima jadwal mengorbit, dan harga masuk sebagai titik kecil.
import * as THREE from "/static/vendor/three.module.min.js?v=170";
import {
  centerAt, CORE_RADIUS, createLabels, createRunner, ELEVATION, fitView, FOV, orbitAngle, orbitsFor, PRICE_DOTS, priceRadius,
  randomDirection, RING_OPACITY, spherePoints,
} from "/static/scene-common.js";
import { PALETTE } from "/static/shell.js";

const CORE_POINTS = 1400;
const HIDDEN = 1e4;  // titik harga yang tidak dipakai diletakkan jauh di luar layar

function dotTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 32;
  const x = c.getContext("2d");
  x.fillStyle = "white";  // hanya bentuk; warnanya dari material
  x.beginPath();
  x.arc(16, 16, 14, 0, Math.PI * 2);
  x.fill();
  return new THREE.CanvasTexture(c);
}

export function createScene(canvas, { labels, jobs, now, onStats, onLost }) {
  // diperiksa di canvas lain dulu: Three.js menulis error ke console bila WebGL tidak ada
  if (!document.createElement("canvas").getContext("webgl2")) throw new Error("WebGL 2 tidak tersedia");
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "low-power" });
  renderer.setClearColor(PALETTE.card, 0);
  const fullRatio = Math.min(window.devicePixelRatio || 1, 1.5);
  let ratio = fullRatio;

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 50);
  const group = new THREE.Group();
  scene.add(group);

  const dot = dotTexture();
  const pointMaterial = (size, color) => new THREE.PointsMaterial({ size, map: dot, alphaTest: 0.5, color });
  const idle = new THREE.Color(PALETTE.soft);
  const hot = new THREE.Color(PALETTE.accent);

  const core = new THREE.Points(new THREE.BufferGeometry(), pointMaterial(0.045, idle.clone()));
  group.add(core);
  let base;
  function buildCore(n) {
    base = spherePoints(n);
    core.geometry.dispose();
    core.geometry = new THREE.BufferGeometry().setAttribute("position", new THREE.BufferAttribute(base.slice(), 3));
  }
  buildCore(CORE_POINTS);

  const orbits = orbitsFor(jobs).map((o) => {
    const ring = new THREE.Group();
    ring.rotation.set(o.tiltX, 0, o.tiltZ);
    const at = (a) => new THREE.Vector3(o.radius * Math.sin(a), 0, -o.radius * Math.cos(a));
    const path = Array.from({ length: 129 }, (_, i) => at((i / 128) * Math.PI * 2));
    ring.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(path),
      new THREE.LineBasicMaterial({ color: PALETTE[o.color], transparent: true, opacity: RING_OPACITY })));
    const color = PALETTE[o.color];
    const material = new THREE.MeshBasicMaterial({ color });
    const ball = new THREE.Mesh(new THREE.SphereGeometry(o.main ? 0.13 : 0.09, 16, 12), material);
    const pulse = new THREE.Mesh(new THREE.SphereGeometry(0.05, 8, 6), material);
    pulse.visible = false;
    ring.add(ball, pulse);
    group.add(ring);
    return { ...o, ball, pulse, at, flash: 0, travel: 1 };
  });

  const names = createLabels(labels, orbits);
  const spot = new THREE.Vector3();

  const prices = Array.from({ length: PRICE_DOTS }, () => ({ p: 1, dir: [0, 1, 0] }));
  const priceGeometry = new THREE.BufferGeometry()
    .setAttribute("position", new THREE.BufferAttribute(new Float32Array(PRICE_DOTS * 3).fill(HIDDEN), 3));
  const priceCloud = new THREE.Points(priceGeometry, pointMaterial(0.07, PALETTE.muted));
  priceCloud.frustumCulled = false;
  group.add(priceCloud);

  let busy = false;
  let heat = 0;
  let time = 0;
  let distance = 0;

  function draw(dt, turn, still) {
    time += dt;
    heat = still ? Number(busy) : heat + (Number(busy) - heat) * Math.min(1, dt * 4);
    const pos = core.geometry.attributes.position;
    for (let i = 0; i < pos.count; i++) {
      const x = base[i * 3];
      const y = base[i * 3 + 1];
      const z = base[i * 3 + 2];
      const w = CORE_RADIUS + 0.025 * Math.sin(y * 4 + time * 1.4)
        + heat * 0.2 * Math.sin(x * 5 + time * 4) * Math.cos(z * 5 - time * 3);
      pos.setXYZ(i, x * w, y * w, z * w);
    }
    pos.needsUpdate = true;
    core.material.color.copy(idle).lerp(hot, heat);
    core.rotation.y += dt * (0.15 + heat * 0.6);

    const t = now();
    for (const o of orbits) {
      o.flash = Math.max(0, o.flash - dt);
      o.ball.position.copy(o.at(orbitAngle(t, o.every, o.phase)));
      o.ball.scale.setScalar(1 + o.flash * 0.9);
      o.travel = still ? 1 : Math.min(1, o.travel + dt / 0.7);
      o.pulse.visible = o.travel < 1;
      o.pulse.position.copy(o.ball.position).multiplyScalar(1 - o.travel * 0.7);
    }

    const dots = priceGeometry.attributes.position;
    prices.forEach((k, i) => {
      if (k.p < 1) k.p = Math.min(1, k.p + dt * 0.45);
      const r = k.p < 1 ? priceRadius(k.p) : HIDDEN;
      dots.setXYZ(i, k.dir[0] * r, k.dir[1] * r, k.dir[2] * r);
    });
    dots.needsUpdate = true;

    group.rotation.y = turn;
    const { clientWidth: w, clientHeight: h } = canvas;
    camera.setViewOffset(w, h, 0, (-centerAt(turn, distance) * h) / 2, w, h);  // memperbarui matriks proyeksi
    renderer.render(scene, camera);
    names.move(orbits.map((o) => {
      o.ball.getWorldPosition(spot);
      const r = (o.main ? 0.13 : 0.09) * o.ball.scale.x;
      const px = (r * h) / 2 / Math.tan((FOV * Math.PI) / 360) / spot.distanceTo(camera.position);
      spot.project(camera);
      return { x: ((spot.x + 1) / 2) * w, y: ((1 - spot.y) / 2) * h, r: px };
    }), w, h);
    return { calls: renderer.info.render.calls, points: pos.count, ratio };
  }

  // turunkan ketajaman dulu, lalu jumlah titik
  function degrade() {
    if (ratio > 1) {
      ratio = 1;
      resize();
    } else if (core.geometry.attributes.position.count > CORE_POINTS / 2) {
      buildCore(CORE_POINTS / 2);
    }
  }

  function restore() {
    if (core.geometry.attributes.position.count < CORE_POINTS) {
      buildCore(CORE_POINTS);
    } else if (ratio < fullRatio) {
      ratio = fullRatio;
      resize();
    }
  }

  const runner = createRunner(canvas, { draw, degrade, restore, onStats });

  function resize() {
    const { clientWidth: w, clientHeight: h } = canvas;
    if (!w || !h) return;
    renderer.setPixelRatio(ratio);
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    const { d } = fitView(camera.aspect);
    distance = d;
    camera.position.set(0, d * Math.sin(ELEVATION), d * Math.cos(ELEVATION));
    camera.lookAt(0, 0, 0);
    runner.redraw();
  }

  const lost = (ev) => { ev.preventDefault(); onLost?.(); };
  canvas.addEventListener("webglcontextlost", lost);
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
      if (!runner.moving()) return;  // yang lewat saat tersembunyi atau dijeda tidak diulang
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
      canvas.removeEventListener("webglcontextlost", lost);
      scene.traverse((node) => {
        node.geometry?.dispose();
        node.material?.dispose();
      });
      dot.dispose();
      renderer.dispose();
    },
  };
}
