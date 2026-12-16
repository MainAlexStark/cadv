// 3D-просмотр моделей (GLB, STL) на three.js: вращение, приближение, обзор, сравнение с другой версией.
import * as THREE from 'three';
import { OrbitControls } from '../vendor/three/jsm/controls/OrbitControls.js';
import { GLTFLoader } from '../vendor/three/jsm/loaders/GLTFLoader.js';
import { RoomEnvironment } from '../vendor/three/jsm/environments/RoomEnvironment.js';
import { h, icon } from './core.js';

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

export async function loadObject(url) {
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
    // glTF по стандарту «Y вверх», и build123d при выгрузке поворачивает модель с Z на Y.
    // Возвращаем как было в CAD: Z вверх, иначе сборка лежит на боку.
    const up = new THREE.Group();
    up.rotation.x = Math.PI / 2;
    up.add(gltf.scene);
    return up;
  }
  return parseSTL(buf); // STL пишет OCCT как есть, уже Z вверх
}

// Различимые цвета для деталей, у которых своего цвета нет (одноцветный STEP, STL)
const PALETTE = [0x3b7dd8, 0xe0802c, 0x3fa34d, 0xc94b4b, 0x8a63c7, 0x2aa3a3, 0xc9a227, 0xd0629b, 0x6b8e23, 0x5c6bc0];
const VIEWS = [
  ['Изометрия', [1, -1.25, 0.85]],
  ['Спереди', [0, -1, 0]],
  ['Сверху', [0, -1e-4, 1]],
  ['Справа', [1, 0, 0]],
  ['Сзади слева', [-1, 1.25, 0.85]],
];

function darkTheme() {
  const t = document.documentElement.dataset.theme;
  if (t === 'dark' || t === 'light') return t === 'dark';
  return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
}

/** Просмотрщик в контейнере. Возвращает {el, load(url), compare(urlOld), dispose()} */
export function viewer3d(opts = {}) {
  const el = h('div.v3d' + (opts.small ? '.small' : ''));
  const canvasWrap = h('div.v3d-canvas');
  const status = h('div.v3d-status', h('span.spin'), 'Загружаю модель…');
  let viewIdx = 0;
  const viewBtn = h('button.icon-btn', { title: 'Вид: спереди (следующий)', onclick: () => nextView() }, icon('cube', 16));
  const tools = h('div.v3d-tools',
    h('button.icon-btn', { title: 'Показать целиком', onclick: () => fit() }, icon('target', 16)),
    viewBtn,
    h('button.icon-btn', { title: 'Рёбра вкл/выкл', onclick: () => toggleEdges() }, icon('box', 16)),
    h('button.icon-btn', { title: 'Каркас', onclick: () => toggleWire() }, icon('grid', 16)),
    opts.noFullscreen ? null : h('button.icon-btn', { title: 'На весь экран', onclick: () => (document.fullscreenElement ? document.exitFullscreen() : el.requestFullscreen()) }, icon('maximize', 16)));
  const legend = h('div.v3d-legend');
  const viewName = h('div.v3d-view');
  el.append(canvasWrap, status, tools, legend, viewName);

  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  // Neutral не выцветает насыщенные цвета деталей, как ACES
  renderer.toneMapping = THREE.NeutralToneMapping;
  renderer.toneMappingExposure = 1.0;
  canvasWrap.appendChild(renderer.domElement);
  const scene = new THREE.Scene();
  const pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  scene.environmentIntensity = 0.45;
  // Свет как в CAD: мягкий сверху/снизу + основной, идущий от камеры чуть сверху-слева,
  // чтобы грани разной ориентации заметно отличались по яркости.
  const hemi = new THREE.HemisphereLight(0xffffff, 0x7d828c, 0.9);
  hemi.position.set(0, 0, 1);
  scene.add(hemi);
  const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 100000);
  camera.up.set(0, 0, 1);
  const key = new THREE.DirectionalLight(0xffffff, 1.9);
  key.position.set(-1, 0.7, 0.6);
  const fill = new THREE.DirectionalLight(0xffffff, 0.35);
  fill.position.set(1, -0.2, -0.4);
  camera.add(key, fill);
  scene.add(camera);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.12;
  controls.zoomToCursor = true; // колесо приближает к точке под курсором — удобно разглядывать узлы
  let grid = null;
  const edgeMat = new THREE.LineBasicMaterial({ color: 0x1b1f26, transparent: true, opacity: 0.55 });
  let root = null, ghost = null, wire = false, edges = true, raf = 0, disposed = false, lastBox = null;

  function applyTheme() {
    const dark = darkTheme();
    if (grid) { scene.remove(grid); grid.geometry.dispose(); grid.material.dispose(); }
    grid = dark ? new THREE.GridHelper(1, 20, 0x3a414b, 0x262b33) : new THREE.GridHelper(1, 20, 0xc7cdd9, 0xe2e6ee);
    grid.rotation.x = Math.PI / 2;
    grid.material.transparent = true; grid.material.opacity = 0.6;
    grid.visible = false;
    scene.add(grid);
    edgeMat.color.set(dark ? 0x0a0c10 : 0x1b1f26);
    edgeMat.opacity = dark ? 0.7 : 0.55;
    if (lastBox) placeGrid(lastBox);
  }
  applyTheme();
  const mq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  mq && mq.addEventListener && mq.addEventListener('change', applyTheme);
  window.addEventListener('cadv-theme', applyTheme);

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

  function placeGrid(box) {
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    const r = Math.max(size.x, size.y, size.z, 1e-6);
    // клетка — круглое число (1, 10, 100 мм…), поле чуть шире модели
    const step = Math.pow(10, Math.floor(Math.log10(r / 4)));
    grid.scale.setScalar(step * 20);
    grid.position.set(Math.round(center.x / step) * step, Math.round(center.y / step) * step, box.min.z - r * 0.002);
    grid.visible = true;
  }

  // Камера смотрит по направлению dir и стоит так, чтобы все 8 углов габарита попали в кадр
  // с учётом и вертикального, и горизонтального угла обзора.
  function fit(obj = root, dirArr) {
    if (!obj) return;
    const objs = Array.isArray(obj) ? obj : [obj];
    if (!objs.length) return;
    const box = new THREE.Box3();
    objs.forEach((o) => box.expandByObject(o));
    if (box.isEmpty()) return;
    lastBox = box;
    const center = box.getCenter(new THREE.Vector3());
    const dir = new THREE.Vector3(...(dirArr || VIEWS[viewIdx][1])).normalize();
    const up = Math.abs(dir.z) > 0.99 ? new THREE.Vector3(0, 1, 0) : new THREE.Vector3(0, 0, 1);
    const right = new THREE.Vector3().crossVectors(up, dir).normalize();
    const camUp = new THREE.Vector3().crossVectors(dir, right);
    const tv = Math.tan((camera.fov * Math.PI) / 360), th = tv * camera.aspect;
    // углы габаритов каждой детали плотнее облегают сборку, чем 8 углов общего габарита
    const pts = [];
    objs.forEach((ob) => ob.updateWorldMatrix(true, true));
    objs.forEach((ob) => ob.traverse((o) => {
      if (!o.isMesh || !o.visible) return;
      if (!o.geometry.boundingBox) o.geometry.computeBoundingBox();
      const b = o.geometry.boundingBox;
      for (let i = 0; i < 8; i++) pts.push(new THREE.Vector3(i & 1 ? b.max.x : b.min.x, i & 2 ? b.max.y : b.min.y, i & 4 ? b.max.z : b.min.z).applyMatrix4(o.matrixWorld));
    }));
    if (!pts.length) return;
    const mid = new THREE.Vector3(), lo = new THREE.Vector3(Infinity, Infinity, Infinity), hi = lo.clone().negate();
    const proj = pts.map((p) => { const d = p.clone().sub(center); const q = new THREE.Vector3(d.dot(right), d.dot(camUp), d.dot(dir)); lo.min(q); hi.max(q); return q; });
    // смещаем центр кадра в середину проекции, чтобы модель стояла посередине
    mid.set((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, 0);
    center.addScaledVector(right, mid.x).addScaledVector(camUp, mid.y);
    let dist = 0, depth = 0;
    for (const q of proj) {
      const x = q.x - mid.x, y = q.y - mid.y, z = q.z;
      dist = Math.max(dist, Math.abs(x) / th + z, Math.abs(y) / tv + z);
      depth = Math.max(depth, Math.abs(z));
    }
    dist = Math.max(dist * 1.08, 1e-6);
    camera.position.copy(center).addScaledVector(dir, dist);
    camera.near = Math.max(dist / 1000, (dist - depth) / 20);
    camera.far = (dist + depth) * 20;
    camera.updateProjectionMatrix();
    controls.target.copy(center);
    controls.update();
    if (obj === root) placeGrid(box);
  }

  function nextView() {
    viewIdx = (viewIdx + 1) % VIEWS.length;
    viewBtn.title = `Вид: ${VIEWS[(viewIdx + 1) % VIEWS.length][0].toLowerCase()} (следующий)`;
    viewName.textContent = VIEWS[viewIdx][0];
    viewName.classList.add('on');
    clearTimeout(nextView.t);
    nextView.t = setTimeout(() => viewName.classList.remove('on'), 1200);
    fit();
  }

  function toggleWire() {
    wire = !wire;
    root && root.traverse((o) => { if (o.isMesh) o.material.wireframe = wire; });
  }

  function toggleEdges() {
    edges = !edges;
    root && root.traverse((o) => { if (o.userData.cadvEdges) o.visible = edges; });
  }

  function prepare(obj) {
    const meshes = [];
    obj.traverse((o) => { if (o.isMesh) meshes.push(o); });
    // Если у всех деталей один и тот же нейтральный цвет (STEP без цветов, STL) — раскрашиваем
    // по порядку, чтобы детали отличались друг от друга.
    const hexes = new Set(meshes.map((m) => m.material && m.material.color ? m.material.color.getHex() : 0xffffff));
    const neutral = (c) => Math.max(c.r, c.g, c.b) - Math.min(c.r, c.g, c.b) < 0.04;
    const mono = hexes.size === 1 && meshes.length > 0 && (!meshes[0].material?.color || neutral(meshes[0].material.color));
    meshes.forEach((m, i) => {
      const src = m.material;
      const color = src && src.color ? src.color.clone() : new THREE.Color(0xffffff);
      const name = (m.name + ' ' + (m.parent ? m.parent.name : '')).toLowerCase();
      if (mono && meshes.length > 1) color.setHex(PALETTE[i % PALETTE.length]).convertSRGBToLinear();
      else if (mono || (color.r > 0.97 && color.g > 0.97 && color.b > 0.97)) color.setRGB(0.42, 0.47, 0.55); // одна деталь без цвета
      const mark = /^номер|qr/.test(m.name.toLowerCase()) || /номер /.test(name);
      m.material = new THREE.MeshStandardMaterial({
        color, metalness: neutral(color) ? 0.35 : 0.05, roughness: 0.55,
        side: THREE.DoubleSide,
        // грань чуть «отодвинута», чтобы линии рёбер рисовались поверх без мерцания
        polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1,
      });
      m.userData.base = m.material.color.clone();
      if (src && src.dispose) src.dispose();
      if (mark) m.material.color.setRGB(0.05, 0.05, 0.06); // маркировка — тёмной, как гравировка
      else addEdges(m);
    });
  }

  function addEdges(m) {
    const geo = new THREE.EdgesGeometry(m.geometry, 28);
    const lines = new THREE.LineSegments(geo, edgeMat);
    lines.userData.cadvEdges = true;
    lines.raycast = () => {};
    lines.visible = edges;
    m.add(lines);
  }

  // keep — не двигать камеру (переключение версий: модель меняется, ракурс остаётся)
  let loadSeq = 0;
  async function load(url, o = {}) {
    const my = ++loadSeq;
    status.style.display = '';
    status.replaceChildren(h('span.spin'), o.label || 'Загружаю модель…');
    try {
      const obj = await loadObject(url);
      if (disposed || my !== loadSeq) return null;
      setGhost(null);
      if (root) { scene.remove(root); free(root); }
      prepare(obj);
      if (wire) obj.traverse((m) => { if (m.isMesh) m.material.wireframe = true; });
      root = obj;
      scene.add(obj);
      resize();
      if (!(o.keep && lastBox)) fit();
      else { lastBox = new THREE.Box3().setFromObject(obj); placeGrid(lastBox); }
      status.style.display = 'none';
      if (!raf) loop();
      return obj;
    } catch (e) {
      if (my === loadSeq) status.replaceChildren(icon('alert', 16), e.message);
      return null;
    }
  }

  function free(obj) {
    obj.traverse((o) => { if (o.geometry) o.geometry.dispose(); if (o.isMesh && o.material && o.material.dispose) o.material.dispose(); });
  }

  // Подсветка выбранного: синяя «подсветка изнутри», остальное как было
  const HI = new THREE.Color(0x2f6bff);
  function highlight(set) {
    root && root.traverse((o) => {
      if (!o.isMesh || !o.material.emissive) return;
      const on = set && set.has(o);
      o.material.emissive.copy(on ? HI : new THREE.Color(0));
      o.material.emissiveIntensity = on ? 0.55 : 0;
    });
  }
  function setHidden(set) {
    root && root.traverse((o) => { if (o.isMesh) o.visible = !(set && set.has(o)); });
  }
  // Раскраска сравнения: fn(mesh) → {color, opacity} | null (свой цвет)
  function paint(fn) {
    root && root.traverse((o) => {
      if (!o.isMesh || !o.userData.base) return;
      const r = fn ? fn(o) : null;
      o.material.color.copy(r && r.color != null ? new THREE.Color(r.color).convertSRGBToLinear() : o.userData.base);
      const op = r && r.opacity != null ? r.opacity : 1;
      o.material.opacity = op;
      o.material.transparent = op < 1;
      o.material.depthWrite = op >= 0.5;
      o.children.forEach((c) => { if (c.userData.cadvEdges) c.visible = edges && op >= 0.5; });
    });
  }
  // «Призрак»: объект другой версии (например, снятые детали) полупрозрачным цветом
  function setGhost(obj, color = 0xd73a49) {
    if (ghost) { scene.remove(ghost); free(ghost); ghost = null; legend.replaceChildren(); }
    if (!obj) return;
    obj.traverse((o) => {
      if (o.isMesh) o.material = new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.35, depthWrite: false });
      if (o.userData.cadvEdges) o.visible = false;
    });
    ghost = obj;
    scene.add(obj);
  }

  // Клик по модели (без перетаскивания) → onPick(mesh | null)
  let pickCb = null, downAt = null;
  const ray = new THREE.Raycaster();
  renderer.domElement.addEventListener('pointerdown', (e) => { downAt = [e.clientX, e.clientY]; });
  renderer.domElement.addEventListener('pointerup', (e) => {
    if (!pickCb || !downAt || !root) return;
    if (Math.hypot(e.clientX - downAt[0], e.clientY - downAt[1]) > 4) return;
    const r = renderer.domElement.getBoundingClientRect();
    ray.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), camera);
    const hits = ray.intersectObject(root, true).filter((x) => x.object.isMesh && x.object.visible && (x.object.material.opacity ?? 1) > 0.3);
    pickCb(hits.length ? hits[0].object : null, e);
  });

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
    window.removeEventListener('cadv-theme', applyTheme);
    mq && mq.removeEventListener && mq.removeEventListener('change', applyTheme);
    edgeMat.dispose();
    renderer.dispose();
  }

  el.api = {
    load, compare, fit, dispose, highlight, setHidden, paint, setGhost, prepare,
    root: () => root, onPick: (cb) => { pickCb = cb; },
    status: (text) => { if (text) { status.style.display = ''; status.replaceChildren(h('span.spin'), text); } else status.style.display = 'none'; },
    legend: (...items) => legend.replaceChildren(...items),
    snapshot: () => renderer.domElement.toDataURL('image/png'),
  };
  return el;
}
