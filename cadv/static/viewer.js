// 3D изделия с деревом элементов и историей версий.
//
// Данные — <script id=cadv-data>: детали, их места в сборках (матрицы 4×4, мм, путь
// сборок), ревизии сейчас (current) и в каждой версии (versions). GLB каждой
// ревизии грузится один раз; версия, сравнение и узел собираются из них в браузере.
//
// Дерево и модель связаны в обе стороны: наведение или клик по строке подсвечивает
// деталь в 3D, клик по детали в 3D подсвечивает и раскрывает её строку.
import * as THREE from 'three';
import { GLTFLoader } from './three/jsm/loaders/GLTFLoader.js';
import { OrbitControls } from './three/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from './three/jsm/environments/RoomEnvironment.js';

const D = JSON.parse(document.getElementById('cadv-data').textContent);
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const HIST = D.page === 'history';
const NV = D.versions.length;

const RU = { changed: 'изменена', added: 'добавлена', removed: 'снята', same: 'без изменений' };
const mat = (color, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.55, metalness: 0.05, ...extra });
const MATS = {
  changed: mat(0xf59e0b), added: mat(0x16a34a), removed: mat(0xdc2626, { transparent: true, opacity: 0.55 }),
  same: mat(0xcbd5e1, { roughness: 0.8, transparent: true, opacity: 0.28, depthWrite: false }),
  hi: mat(0x4f46e5, { emissive: 0x312e81, emissiveIntensity: 0.35 }),
};

// ---- состояние; на странице истории — в адресе (#v=3&base=2&node=Z&mode=diff), чтобы делиться ссылкой
const st = { v: NV, base: NV - 1, node: '', mode: HIST && NV > 1 ? 'diff' : 'version' };
for (const [k, v] of new URLSearchParams(location.hash.slice(1))) {
  if ((k === 'v' || k === 'base') && HIST) st[k] = Math.max(0, Math.min(NV, +v || 0));
  if (k === 'node' && (v === '' || v in D.nodes)) st.node = v;
  if (k === 'mode' && HIST && (v === 'diff' || v === 'version')) st.mode = v;
}
if (st.base >= st.v) st.base = st.v - 1;

// ---- сцена
const box = $('#vv');
const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
box.prepend(renderer.domElement);
const scene = new THREE.Scene();
scene.environment = new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(), 0.04).texture;
const camera = new THREE.PerspectiveCamera(35, 1, 0.001, 100);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.autoRotate = !HIST;
controls.autoRotateSpeed = 0.6;
controls.addEventListener('start', () => (controls.autoRotate = false));
// CAD: мм и Z вверх; glTF: метры и Y вверх. Корень переводит одно в другое,
// а внутри каждой детали — обратный перевод: её GLB уже в метрах и Y вверх.
const root = new THREE.Group();
root.rotation.x = -Math.PI / 2;
root.scale.setScalar(0.001);
scene.add(root);

function resize() {
  const w = box.clientWidth, h = box.clientHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(box);
resize();
renderer.setAnimationLoop(() => { controls.update(); renderer.render(scene, camera); });

const loader = new GLTFLoader();
const cache = new Map();
const load = (url) => {
  if (!cache.has(url)) cache.set(url, loader.loadAsync(url).then((g) => g.scene).catch(() => null));
  return cache.get(url);
};
const url = (pid, rev) => (rev === 'model' ? `${pid}/model.glb` : `${pid}/${rev}.glb`);
const card = (pid, rev) => (rev && rev !== 'model' && rev !== 'work' ? `${pid}/${rev}.html` : `${pid}/index.html`);

function revAt(pl, vi) {
  // ревизия детали на этом месте: vi = 1…N — версия истории, null — «сейчас»
  const part = D.parts[pl.p];
  if (part.vendor) return 'model';
  const revs = vi === null ? D.current : vi >= 1 ? D.versions[vi - 1].revs : {};
  const cur = revs[pl.p];
  if (!cur) return null;
  if (pl.pin && /^r\d+$/.test(cur)) return +pl.pin.slice(1) <= +cur.slice(1) ? pl.pin : null;
  return cur;
}

function items() {
  const out = [];
  D.placements.forEach((pl, idx) => {
    if (st.node && D.parts[pl.p].node !== st.node) return;
    const b = revAt(pl, HIST ? st.v : null);
    if (st.mode === 'version') { if (b) out.push({ idx, pl, rev: b, state: null }); return; }
    const a = revAt(pl, st.base);
    if (a && b && a === b) out.push({ idx, pl, rev: b, state: 'same' });
    else if (b && !a) out.push({ idx, pl, rev: b, state: 'added', from: null });
    else if (a && b) out.push({ idx, pl, rev: b, state: 'changed', from: a });
    else if (a && !b) out.push({ idx, pl, rev: a, state: 'removed', from: a });
  });
  return out;
}

// ---- отрисовка
let token = 0, framedFor = null, shown = [];
const meshes = new Map(); // idx → [mesh]
const hi = { hover: null, sel: null }; // множества idx

async function draw() {
  const my = ++token;
  const list = items();
  $('#vv-load').hidden = false;
  const scenes = await Promise.all(list.map((it) => load(url(it.pl.p, it.rev))));
  if (my !== token) return;
  root.clear();
  meshes.clear();
  list.forEach((it, i) => {
    if (!scenes[i]) return;
    const obj = scenes[i].clone(true);
    const ms = [];
    obj.traverse((o) => { if (o.isMesh) { o.userData.item = it; o.userData.orig = o.material; ms.push(o); } });
    meshes.set(it.idx, ms);
    const g = new THREE.Group();
    g.matrixAutoUpdate = false;
    g.matrix.fromArray(it.pl.m);
    const inner = new THREE.Group();
    inner.rotation.x = Math.PI / 2;
    inner.scale.setScalar(1000);
    inner.add(obj);
    g.add(inner);
    root.add(g);
  });
  shown = list;
  $('#vv-load').hidden = true;
  if (framedFor !== st.node) { frame(); framedFor = st.node; }
  tree(list);
  if (HIST) changes(list);
  paint();
}

function paint() {
  const on = hi.hover || hi.sel;
  for (const it of shown) {
    const lit = on && on.has(it.idx);
    for (const m of meshes.get(it.idx) || []) m.material = lit ? MATS.hi : it.state ? MATS[it.state] : m.userData.orig;
  }
  document.querySelectorAll('#tree [data-idx]').forEach((el) => {
    const ids = el.dataset.idx.split(',').map(Number);
    el.classList.toggle('sel', !!hi.sel && ids.some((i) => hi.sel.has(i)));
  });
}

function frame() {
  root.updateMatrixWorld(true);
  const b = new THREE.Box3().setFromObject(root);
  if (b.isEmpty()) return;
  const c = b.getCenter(new THREE.Vector3()), r = b.getSize(new THREE.Vector3()).length() / 2;
  const d = (r / Math.sin((camera.fov * Math.PI) / 360)) * 0.85;
  controls.target.copy(c);
  camera.position.copy(c).add(new THREE.Vector3(0.9, 0.55, 1.1).normalize().multiplyScalar(d));
  camera.near = d / 100; camera.far = d * 10;
  camera.updateProjectionMatrix();
}

// ---- дерево элементов: сборки → детали (одинаковые на одном уровне — одной строкой ×N)
function tree(list) {
  const top = { kids: new Map(), leaves: new Map() };
  for (const it of list) {
    let n = top;
    for (const a of it.pl.a) {
      if (!n.kids.has(a)) n.kids.set(a, { kids: new Map(), leaves: new Map() });
      n = n.kids.get(a);
    }
    const k = it.pl.p + '|' + it.rev + '|' + (it.state || '');
    if (!n.leaves.has(k)) n.leaves.set(k, []);
    n.leaves.get(k).push(it);
  }
  const flat = (n) => [...[...n.leaves.values()].flat(), ...[...n.kids.values()].flatMap(flat)];
  const all = (n) => [...[...n.leaves.values()].flat().map((it) => it.idx), ...[...n.kids.values()].flatMap(all)];
  const render = (n, depth) => {
    let h = '';
    for (const [a, sub] of n.kids) {
      const hot = [...flat(sub)].some((it) => it.state && it.state !== 'same'); // в сравнении раскрыть ветки с изменениями
      h += `<details ${depth < 1 || hot ? 'open' : ''}><summary data-idx="${all(sub).join(',')}">` +
        `<span class=tn>${esc(D.assemblies[a] || a)}</span></summary>${render(sub, depth + 1)}</details>`;
    }
    for (const its of n.leaves.values()) {
      const it = its[0], p = it.pl.p, part = D.parts[p];
      const rev = it.rev === 'model' || it.rev === 'work' ? '' : '.' + it.rev;
      const dot = it.state ? `<i class="dot d-${it.state}" title="${RU[it.state]}"></i>` : '';
      h += `<div class=leaf data-idx="${its.map((x) => x.idx).join(',')}">${dot}` +
        `<span class=tid>${esc(p + rev)}</span><span class=tn>${esc(part.name)}</span>` +
        (its.length > 1 ? `<span class=tq>×${its.length}</span>` : '') +
        `<a class=go href="${card(p, it.rev)}" title="Карточка детали">→</a></div>`;
    }
    return h;
  };
  $('#tree').innerHTML = render(top, 0) || '<p class=mut>пусто</p>';
  $('#tree').querySelectorAll('[data-idx]').forEach((el) => {
    const ids = new Set(el.dataset.idx.split(',').map(Number));
    el.onmouseenter = () => { hi.hover = ids; paint(); };
    el.onmouseleave = () => { hi.hover = null; paint(); };
    el.onclick = (e) => {
      if (e.target.closest('a')) return;
      if (el.tagName === 'SUMMARY') return; // раскрытие сборки — своё
      hi.sel = hi.sel && [...ids].every((i) => hi.sel.has(i)) ? null : ids;
      paint();
    };
  });
}

// ---- таблица изменений (страница истории)
function changes(list) {
  const t = $('#vv-changes');
  if (st.mode === 'version') {
    const rel = D.versions[st.v - 1].released.filter((x) => !st.node || D.parts[x.split('.')[0]]?.node === st.node);
    t.innerHTML = `<h2>Выпущено в версии ${st.v}</h2>` + (rel.length
      ? '<table><tr><th>деталь</th><th>наименование</th></tr>' + rel.map((x) => {
        const [p, r] = x.split('.');
        return `<tr><td><a href="${p}/${r}.html">${esc(x)}</a></td><td>${esc(D.parts[p]?.name)}</td></tr>`;
      }).join('') + '</table>' : '<p class=mut>в этом узле ничего</p>');
    return;
  }
  const seen = new Set(), rows = [];
  for (const it of list) {
    if (it.state === 'same' || seen.has(it.pl.p)) continue;
    seen.add(it.pl.p);
    const p = it.pl.p;
    const was = it.from ? `<a href="${p}/${it.from}.html">${it.from}</a>` : '—';
    const now = it.state === 'removed' ? '—' : `<a href="${p}/${it.rev}.html">${it.rev}</a>`;
    rows.push(`<tr><td><i class="dot d-${it.state}"></i>${RU[it.state]}</td><td><a href="${p}/index.html">${esc(p)}</a></td>` +
      `<td>${esc(D.parts[p].name)}</td><td>${was}</td><td>${now}</td></tr>`);
  }
  t.innerHTML = `<h2>Версия ${st.base || 0} → ${st.v}${st.node ? ' · узел ' + esc(st.node) : ''}</h2>` + (rows.length
    ? '<table><tr><th></th><th>деталь</th><th>наименование</th><th>было</th><th>стало</th></tr>' + rows.join('') + '</table>'
    : '<p class=mut>изменений нет</p>');
}

// ---- управление
function sync() {
  if (HIST) history.replaceState(null, '', `#v=${st.v}&base=${st.base}&node=${st.node}&mode=${st.mode}`);
  document.querySelectorAll('[data-node]').forEach((b) => b.classList.toggle('on', b.dataset.node === st.node));
  document.querySelectorAll('[data-mode]').forEach((b) => b.classList.toggle('on', b.dataset.mode === st.mode));
  if (HIST) {
    $('#vv-v').value = st.v;
    const v = D.versions[st.v - 1];
    $('#vv-vlabel').innerHTML = `<b>Версия ${st.v}</b> · ${new Date(v.time * 1000).toLocaleString('ru-RU', { dateStyle: 'medium', timeStyle: 'short' })}`;
    $('#vv-base').value = st.base;
    $('#vv-cmp').hidden = st.mode !== 'diff';
    $('#vv-legend').hidden = st.mode !== 'diff';
  }
  hi.sel = hi.hover = null;
  draw();
}

if (HIST) {
  $('#vv-v').max = NV;
  $('#vv-v').oninput = (e) => { st.v = +e.target.value; st.base = st.v - 1; sync(); };
  $('#vv-base').innerHTML = '<option value=0>пусто (всё новое)</option>' +
    D.versions.map((v, i) => `<option value=${i + 1}>версия ${i + 1}</option>`).join('');
  $('#vv-base').onchange = (e) => { st.base = +e.target.value; sync(); };
  document.querySelectorAll('[data-mode]').forEach((b) => (b.onclick = () => { st.mode = b.dataset.mode; sync(); }));
}
document.querySelectorAll('[data-node]').forEach((b) => (b.onclick = () => { st.node = b.dataset.node; sync(); }));
$('#vv-fs').onclick = () => $('#vv-wrap').requestFullscreen?.();

// клик по детали в 3D — выделить её, подсветить и раскрыть строку дерева, подпись со ссылкой
const ray = new THREE.Raycaster(), ptr = new THREE.Vector2();
let down = null;
renderer.domElement.addEventListener('pointerdown', (e) => (down = [e.clientX, e.clientY]));
renderer.domElement.addEventListener('pointerup', (e) => {
  if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4) return;
  const r = renderer.domElement.getBoundingClientRect();
  ptr.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
  ray.setFromCamera(ptr, camera);
  const hit = ray.intersectObject(root, true).find((h) => h.object.userData.item && h.object.userData.item.state !== 'same');
  const tip = $('#vv-tip');
  if (!hit) { tip.hidden = true; hi.sel = null; paint(); return; }
  const it = hit.object.userData.item, p = it.pl.p;
  hi.sel = new Set([it.idx]);
  paint();
  const row = [...document.querySelectorAll('#tree .leaf')].find((el) => el.dataset.idx.split(',').map(Number).includes(it.idx));
  if (row) {
    for (let d = row.parentElement; d && d.id !== 'tree'; d = d.parentElement) if (d.tagName === 'DETAILS') d.open = true;
    row.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
  const rev = it.rev === 'model' || it.rev === 'work' ? '' : '.' + it.rev;
  tip.innerHTML = `<a href="${card(p, it.rev)}"><b>${esc(p + rev)}</b> ${esc(D.parts[p].name)} →</a>` +
    (it.state ? ` <i class="dot d-${it.state}"></i>${RU[it.state]}` : '') +
    (it.pl.name ? `<br><span class=mut>${esc(it.pl.name)}</span>` : '');
  tip.style.left = `${Math.min(e.clientX - r.left + 12, r.width - 260)}px`;
  tip.style.top = `${e.clientY - r.top + 12}px`;
  tip.hidden = false;
});

sync();
