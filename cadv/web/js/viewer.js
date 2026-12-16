// 3D-просмотр моделей (GLB, STL) на three.js: вращение, приближение, обзор, сравнение с другой версией.
import * as THREE from 'three';
import { OrbitControls } from '../vendor/three/jsm/controls/OrbitControls.js';
import { GLTFLoader } from '../vendor/three/jsm/loaders/GLTFLoader.js';
import { RoomEnvironment } from '../vendor/three/jsm/environments/RoomEnvironment.js';
import { h, icon, isDark } from './core.js';

function parseSTL(buf) {
  const dv = new DataView(buf);
  const n = dv.getUint32(80, true);
  const geo = new THREE.BufferGeometry();
  if (84 + n * 50 === buf.byteLength) {
    const pos = new Float32Array(n * 9);
    for (let i = 0; i < n; i++) {
      const o = 84 + i * 50 + 12;
      for (let j = 0; j < 9; j++) pos[i * 9 + j] = dv.getFloat32(o + j * 4, true);
    }
    geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  } else {
    const txt = new TextDecoder().decode(buf);
    const v = [...txt.matchAll(/vertex\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)/g)].map((m) => [+m[1], +m[2], +m[3]]).flat();
    geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(v), 3));
  }
  geo.computeVertexNormals();
  return new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color: 0x8b93a7, metalness: 0.15, roughness: 0.55 }));
}

async function loadObject(url) {
  const r = await fetch(url, { credentials: 'same-origin' });
  if (!r.ok) {
    let msg = `Модель не загрузилась (${r.status})`;
    try { msg = (await r.json()).error || msg; } catch { /* */ }
    throw new Error(msg);
  }
  const buf = await r.arrayBuffer();
  const head = new Uint8Array(buf, 0, 4);
  if (head[0] === 0x67 && head[1] === 0x6c && head[2] === 0x54 && head[3] === 0x46) { // glTF
    const gltf = await new Promise((res, rej) => new GLTFLoader().parse(buf, '', res, rej));
    return gltf.scene;
  }
  return parseSTL(buf);
}

/** Просмотрщик в контейнере. Возвращает {el, load(url), compare(urlOld), dispose()} */
export function viewer3d(opts = {}) {
  const el = h('div.v3d' + (opts.small ? '.small' : ''));
  const canvasWrap = h('div.v3d-canvas');
  const status = h('div.v3d-status', h('span.spin'), 'Загружаю модель…');
  const tools = h('div.v3d-tools',
    h('button.icon-btn', { title: 'Показать целиком', onclick: () => fit() }, icon('target', 16)),
    h('button.icon-btn', { title: 'Каркас', onclick: () => toggleWire() }, icon('grid', 16)),
    opts.noFullscreen ? null : h('button.icon-btn', { title: 'На весь экран', onclick: () => (document.fullscreenElement ? document.exitFullscreen() : el.requestFullscreen()) }, icon('maximize', 16)));
  const legend = h('div.v3d-legend');
  el.append(canvasWrap, status, tools, legend);

  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  canvasWrap.appendChild(renderer.domElement);
  const scene = new THREE.Scene();
  const pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  const camera = new THREE.PerspectiveCamera(35, 1, 0.1, 100000);
  camera.up.set(0, 0, 1);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.12;
  const grid = isDark() ? new THREE.GridHelper(1, 20, 0x3a414b, 0x262b33) : new THREE.GridHelper(1, 20, 0xc7cdd9, 0xe2e6ee);
  grid.rotation.x = Math.PI / 2;
  grid.material.transparent = true; grid.material.opacity = 0.6;
  scene.add(grid);
  let root = null, ghost = null, wire = false, raf = 0, disposed = false;

  function resize() {
    const w = canvasWrap.clientWidth || 600, hh = canvasWrap.clientHeight || 400;
    renderer.setSize(w, hh, false);
    camera.aspect = w / hh;
    camera.updateProjectionMatrix();
  }
  const ro = new ResizeObserver(resize);
  ro.observe(canvasWrap);

  function loop() {
    if (disposed) return;
    raf = requestAnimationFrame(loop);
    controls.update();
    renderer.render(scene, camera);
  }

  function fit(obj = root) {
    if (!obj) return;
    const box = new THREE.Box3().setFromObject(obj);
    if (box.isEmpty()) return;
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    const r = Math.max(size.length() / 2, 1e-6);
    const dist = r / Math.sin((camera.fov * Math.PI) / 360) * 1.05;
    const dir = new THREE.Vector3(1, -1.25, 0.85).normalize();
    camera.position.copy(center).addScaledVector(dir, dist);
    camera.near = dist / 200; camera.far = dist * 50;
    camera.updateProjectionMatrix();
    controls.target.copy(center);
    controls.update();
    const g = Math.pow(10, Math.ceil(Math.log10(r * 3)));
    grid.scale.setScalar(g);
    grid.position.set(center.x, center.y, box.min.z - r * 0.002);
  }

  function toggleWire() {
    wire = !wire;
    root && root.traverse((o) => { if (o.isMesh) o.material.wireframe = wire; });
  }

  function prepare(obj) {
    obj.traverse((o) => {
      if (o.isMesh) {
        const m = o.material;
        if (m && m.color) {
          // GLB из OCCT без цвета приходит белым — делаем приятный металл
          const c = m.color;
          if (c.r > 0.97 && c.g > 0.97 && c.b > 0.97) c.setRGB(0.62, 0.66, 0.74);
          m.metalness = Math.min(m.metalness ?? 0.2, 0.35);
          m.roughness = Math.max(m.roughness ?? 0.5, 0.42);
          m.side = THREE.DoubleSide;
        }
      }
    });
  }

  async function load(url) {
    status.style.display = '';
    status.replaceChildren(h('span.spin'), 'Загружаю модель…');
    try {
      const obj = await loadObject(url);
      if (disposed) return;
      if (root) scene.remove(root);
      prepare(obj);
      root = obj;
      scene.add(obj);
      resize();
      fit();
      status.style.display = 'none';
      if (!raf) loop();
    } catch (e) {
      status.replaceChildren(icon('alert', 16), e.message);
    }
  }

  // Сравнение: старая версия полупрозрачным «призраком», новая — цветом
  async function compare(url) {
    if (ghost) { scene.remove(ghost); ghost = null; legend.replaceChildren(); }
    if (!url) { root && root.traverse((o) => { if (o.isMesh) { o.material.transparent = false; o.material.opacity = 1; } }); return; }
    try {
      const obj = await loadObject(url);
      obj.traverse((o) => {
        if (o.isMesh) o.material = new THREE.MeshBasicMaterial({ color: 0xef4444, transparent: true, opacity: 0.22, depthWrite: false, wireframe: false });
      });
      ghost = obj;
      scene.add(obj);
      root && root.traverse((o) => { if (o.isMesh) { o.material.transparent = true; o.material.opacity = 0.85; } });
      legend.replaceChildren(h('span', h('i.sw.new'), 'эта версия'), h('span', h('i.sw.old'), 'предыдущая'));
    } catch (e) {
      legend.replaceChildren(h('span', 'Предыдущая версия недоступна'));
    }
  }

  function dispose() {
    disposed = true;
    cancelAnimationFrame(raf);
    ro.disconnect();
    renderer.dispose();
  }

  el.api = { load, compare, fit, dispose, snapshot: () => renderer.domElement.toDataURL('image/png') };
  return el;
}
