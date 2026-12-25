// Рабочее место проекта: 3D-модель, дерево состава и версии в одном окне.
//
// Дерево строится из самой модели: GLB сборки хранит узлы с именами «FRZ-X-01.r2 Плита [место]»,
// поэтому вложенность, количество и ревизии видны без отдельного запроса. Клик по строке
// подсвечивает деталь в 3D, клик по детали в 3D — строку. Сравнение двух версий —
// здесь же: детали раскрашиваются по состоянию (изменена, смещена, новая, снята).
import { h, icon, agentChip, api, clear, short, ago, shortName, popover, closePopovers, contextAt, nplural } from './core.js';
import { viewer3d, loadObject } from './viewer.js';
import { modelUrl, openButton, view3d, cadEditChip, KIND_LABEL } from './commit.js';

const ST = {
  changed: { label: 'изменена', color: 0xf2a516 },
  moved: { label: 'смещена', color: 0x8250df },
  added: { label: 'новая', color: 0x2da44e },
  removed: { label: 'снята', color: 0xd73a49 },
  same: { label: 'без изменений', color: 0x9aa3ad },
};
const ORDER = ['removed', 'added', 'changed', 'moved', 'same'];
const NUM_RE = /^([A-Za-zА-Яа-яЁё0-9]+(?:-[A-Za-zА-Яа-яЁё0-9]+)+)(?:\.(r\d+|work))?\s+(.+?)(?:\s+\[(.+)\])?$/;

// OCCT пишет UTF-8 байты имён из STEP как latin-1 — возвращаем кириллицу
function fixName(s) {
  s = String(s || '');
  if (!/[ÐÑ][\u0080-¿]/.test(s) || [...s].some((c) => c.charCodeAt(0) > 255)) return s;
  try { return new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from([...s].map((c) => c.charCodeAt(0)))); } catch { return s; }
}
const nameOf = (o) => fixName(o.userData.name || o.name || '');
const FAST = 'Крепёж'; // узел с винтами и гайками, имя задаёт cadv/joints.py
const isMark = (n) => /^номер |^qr/i.test(n);

function meshesOf(o) { const out = []; o.traverse((x) => { if (x.isMesh) out.push(x); }); return out; }

/** Дерево состава из загруженной модели: [{type:'asm'|'part', ...}] */
function buildTree(root) {
  // пропускаем безымянные обёртки до первого узла с именем (это сама сборка)
  let top = root;
  while (top.children.length === 1 && !top.isMesh && !(top.userData.name || '').trim()) top = top.children[0];
  const insts = [];
  function walk(obj, path) {
    const parts = new Map(), asms = [];
    obj.children.forEach((c, i) => {
      const n = nameOf(c);
      if (c.isLineSegments || c.userData.cadvEdges) return;
      if (isMark(n)) return;
      const p = n.match(NUM_RE);
      const ms = meshesOf(c);
      if (!ms.length) return;
      if (!p && !c.isMesh && path[path.length - 1] !== FAST) { // винт из граней — одна деталь, а не узел
        const mark = insts.length;
        const kids = walk(c, path.concat(n || `узел ${i + 1}`));
        if (kids.length > 1 || (kids.length === 1 && (kids[0].type === 'asm' || n === FAST))) {
          asms.push({ type: 'asm', name: n || `Узел ${i + 1}`, children: kids, meshes: ms, obj: c });
          return;
        }
        insts.splice(mark); // одна деталь в обёртке — показываем саму обёртку деталью
      }
      const number = p ? p[1] : '';
      const rev = p ? p[2] || '' : '';
      const title = p ? p[3] : n || `деталь ${i + 1}`;
      const place = p ? p[4] || '' : '';
      const gk = number ? `${number}|${rev}|${title}` : title;
      let row = parts.get(gk);
      if (!row) { row = { type: 'part', number, rev, name: title, insts: [], meshes: [] }; parts.set(gk, row); }
      const inst = { row, place, obj: c, meshes: ms, path, key: '' };
      // ключ места для сравнения версий: номер + метка места (без ревизии и названия)
      const base = number ? `${path.join('/')}|${number}|${place}` : `${path.join('/')}|${title}|${place}`;
      let k = base, j = 1;
      while (insts.some((x) => x.key === k)) k = `${base}#${++j}`;
      inst.key = k;
      row.insts.push(inst);
      row.meshes.push(...ms);
      ms.forEach((m) => { m.userData.inst = inst; });
      insts.push(inst);
    });
    const rows = [...parts.values()].sort((a, b) => (a.number || '~').localeCompare(b.number || '~', 'ru') || a.name.localeCompare(b.name, 'ru'));
    return [...asms, ...rows];
  }
  const items = walk(top, []);
  return { name: nameOf(top), items, insts };
}

// Подпись геометрии места: число вершин + положение в сборке
function sig(inst) {
  inst.obj.updateWorldMatrix(true, false);
  return { n: inst.meshes.reduce((a, m) => a + (m.geometry.attributes.position ? m.geometry.attributes.position.count : 0), 0), mx: inst.obj.matrixWorld.elements.slice() };
}

function pickMain(models) {
  const ok = models.filter((m) => !m.error && !m.native && m.files && (m.files.glb || m.files.stl));
  const vol = (m) => { const b = m.summary && m.summary.bbox; return b ? b[0] * b[1] * b[2] : 0; };
  const asm = ok.filter((m) => m.kind === 'assembly').sort((a, b) => vol(b) - vol(a));
  return asm[0] || ok.find((m) => m.kind === 'script') || ok[0] || null;
}

/** opts: {branch, sha, cmp, model, slug, onState(st)} */
export function workbench(ctx, opts = {}) {
  const key = `cadv-wb-${ctx.slug || ctx.pid || ''}`;
  const st = {
    branch: opts.branch || null, sha: opts.sha || null, cmp: opts.cmp || null,
    model: opts.model || localStorage.getItem(key) || null,
    versions: [], branches: [], models: null, cmpModels: null, tree: null, sel: null, hidden: new Set(),
    onlyChanges: false, status: null, filter: '', iso: null,
  };
  const v = viewer3d({ noFullscreen: true });
  const el = h('div.wb');
  const bar = h('div.wb-bar');
  const treeBox = h('div.wb-tree-body');
  const treeHead = h('div.wb-tree-head');
  const info = h('div.wb-info');
  const viewBox = h('div.wb-view', v, info);
  const side = h('aside.wb-tree', treeHead, treeBox);
  el.append(bar, h('div.wb-body', side, viewBox));

  const fmtOf = (m) => (m.files && m.files.glb ? 'glb' : 'stl');
  const verOf = (sha) => st.versions.find((c) => c.sha === sha);
  const idx = () => st.versions.findIndex((c) => c.sha === st.sha);

  function report() {
    const b = st.branches.find((x) => x.name === st.branch);
    opts.onState && opts.onState({ branch: st.branch, sha: st.sha, cmp: st.cmp, model: st.model, latest: !!b && b.sha === st.sha });
  }

  // ------------------------------------------------------ версии ----
  async function loadVersions() {
    const [br, g] = await Promise.all([
      api(`${ctx.base}/branches`).catch(() => ({ branches: [] })),
      api(`${ctx.base}/graph?limit=200${st.branch ? `&branch=${encodeURIComponent(st.branch)}` : ''}`),
    ]);
    st.branches = br.branches || [];
    st.defaultBranch = g.default_branch || br.default_branch || 'main';
    if (!st.branch) { st.branch = st.defaultBranch; return loadVersions(); }
    st.versions = g.commits;
    st.builds = g.builds || {};
    if (st.sha) { const c = g.commits.find((x) => x.sha.startsWith(st.sha)); if (c) st.sha = c.sha; }
    if (!st.sha) { const b = st.branches.find((x) => x.name === st.branch); st.sha = b ? b.sha : (g.commits[0] || {}).sha; }
  }

  function verLabel(c) {
    return [h('span.mono', short(c.sha)), ' ', h('span.wb-subj', c.subject), h('span.muted', ` · ${shortName(c.user ? c.user.name : c.author)}, ${ago(c.ts).replace(' назад', '')}`)];
  }

  function versionList(anchor, current, onpick, extra = []) {
    const list = h('div.wb-vlist',
      extra,
      st.versions.map((c, i) => h('button.wb-vrow' + (c.sha === current ? '.on' : ''), { onclick: () => { closePopovers(); onpick(c.sha); } },
        h('span.wb-dot' + (st.builds[c.sha] === 'done' ? '.built' : ''), { title: st.builds[c.sha] === 'done' ? 'модели готовы' : 'модели соберутся при открытии' }),
        h('span.mono', short(c.sha)),
        h('span.wb-subj', c.subject),
        h('span.wb-refs', (c.refs || []).filter((r) => r.type === 'branch' || r.type === 'tag').map((r) => h('span.ref-pill.small', r.name))),
        h('span.muted.nw', agentChip(c), ` ${shortName(c.user ? c.user.name : c.author)} · ${ago(c.ts).replace(' назад', '')}`),
        h('span.muted.num', `${st.versions.length - i}`))));
    popover(anchor, h('div.popover.wb-pop', list));
    const on = list.querySelector('.on');
    on && on.scrollIntoView({ block: 'center' });
  }

  function renderBar() {
    const i = idx();
    const c = verOf(st.sha);
    const cc = st.cmp && (verOf(st.cmp) || { sha: st.cmp, subject: '' });
    const ms = (st.models || []).filter((m) => !m.error && !m.native && m.files && (m.files.glb || m.files.stl));
    const branchSel = h('select.wb-sel', { title: 'Ветка', onchange: (e) => setBranch(e.target.value) },
      st.branches.map((b) => h('option', { value: b.name, selected: b.name === st.branch }, b.name + (b.default ? ' (основная)' : ''))));
    const prev = h('button.btn.sm.ghost.wb-step', { title: 'Предыдущая версия (←)', disabled: i < 0 || i >= st.versions.length - 1, onclick: () => step(1) }, '‹');
    const next = h('button.btn.sm.ghost.wb-step', { title: 'Следующая версия (→)', disabled: i <= 0, onclick: () => step(-1) }, '›');
    const ver = h('button.btn.sm.wb-ver', { title: 'Выбрать версию', onclick: (e) => versionList(e.currentTarget, st.sha, (sha) => setVersion(sha)) },
      icon('history', 14), c ? verLabel(c) : 'версия', h('span.muted', i >= 0 ? ` · ${st.versions.length - i} из ${st.versions.length}` : ''), icon('down', 13));
    const cmpBtn = st.cmp
      ? h('span.wb-cmp-on', icon('layers', 14), 'сравнение с ',
        h('button.linkish', { onclick: (e) => compareMenu(e.currentTarget) }, h('span.mono', short(st.cmp)), cc.subject ? h('span.wb-subj', ' ' + cc.subject) : null),
        h('button.icon-btn.xs', { title: 'Выключить сравнение', onclick: () => setCompare(null) }, icon('x', 13)))
      : h('button.btn.sm', { title: 'Сравнить с другой версией', onclick: (e) => compareMenu(e.currentTarget) }, icon('layers', 14), 'Сравнить', icon('down', 13));
    const modelSel = ms.length > 1 ? h('select.wb-sel.wb-model', { title: 'Что показывать', onchange: (e) => setModel(e.target.value) },
      groupOptions(ms)) : null;
    clear(bar, branchSel, h('div.wb-steps', prev, ver, next), cmpBtn, h('div.grow'), modelSel,
      h('button.icon-btn', { title: 'На весь экран', onclick: () => (document.fullscreenElement ? document.exitFullscreen() : el.requestFullscreen()) }, icon('maximize', 16)));
  }

  function groupOptions(ms) {
    const groups = new Map();
    for (const m of ms) {
      const g = m.kind === 'assembly' ? 'Сборки' : m.group || KIND_LABEL[m.kind] || 'Модели';
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(m);
    }
    return [...groups].map(([g, list]) => h('optgroup', { label: g }, list.map((m) => h('option', { value: m.id, selected: m.id === st.model }, (m.number ? m.number + ' ' : '') + m.name))));
  }

  function compareMenu(anchor) {
    const i = idx();
    const prevSha = i >= 0 && st.versions[i + 1] ? st.versions[i + 1].sha : null;
    const def = st.branches.find((b) => b.default);
    const quick = [
      prevSha ? h('button.wb-vrow.quick', { onclick: () => { closePopovers(); setCompare(prevSha); } }, icon('history', 14), h('b', 'с предыдущей версией'), h('span.mono.muted', short(prevSha))) : null,
      def && def.name !== st.branch ? h('button.wb-vrow.quick', { onclick: () => { closePopovers(); setCompare(def.sha); } }, icon('branch', 14), h('b', `с основной веткой ${def.name}`), h('span.mono.muted', short(def.sha))) : null,
      h('div.menu-header', 'или выберите версию:'),
    ];
    versionList(anchor, st.cmp, (sha) => setCompare(sha), quick);
  }

  // ------------------------------------------------------ модели ----
  async function modelsFor(sha, wait) {
    for (let k = 0; ; k++) {
      const r = await api(`${ctx.base}/models?ref=${encodeURIComponent(sha)}`);
      if (r.models) return r.models;
      if (r.state === 'failed') throw new Error('Версия не собралась: ' + (r.error || 'ошибка выгрузки'));
      if (!wait || k > 400) return null;
      v.api.status(`Выгружаю модели версии ${short(sha)}…`);
      await new Promise((res) => setTimeout(res, 2500));
    }
  }

  let seq = 0;
  async function show(o = {}) {
    const my = ++seq;
    try {
      const models = await modelsFor(st.sha, true);
      if (my !== seq) return;
      st.models = models;
      let m = models.find((x) => x.id === st.model && !x.error && x.files && (x.files.glb || x.files.stl));
      if (!m) { m = pickMain(models); st.model = m ? m.id : null; }
      renderBar();
      if (!m) { v.api.status(null); clear(treeBox, h('div.muted.pad', 'В этой версии нет моделей для просмотра.')); return; }
      const root = await v.api.load(modelUrl(ctx, st.sha, m.id, fmtOf(m)), { keep: o.keep, label: `Загружаю ${m.name}…` });
      if (my !== seq || !root) return;
      st.main = m;
      st.tree = buildTree(root);
      st.hidden = new Set([...st.hidden].filter((x) => st.tree.insts.some((i) => i.meshes.includes(x))));
      st.sel = null;
      if (st.iso) st.iso = matchItem(st.iso);
      await applyCompare(my);
      if (my !== seq) return;
      renderTree();
      renderInfo();
      report();
    } catch (e) {
      if (my === seq) { v.api.status(null); clear(treeBox, h('div.pad.err-text', e.message)); }
    }
  }

  // ------------------------------------------------------ сравнение ----
  async function applyCompare(my) {
    st.status = null; st.removed = [];
    v.api.setGhost(null);
    v.api.legend();
    if (!st.cmp || !st.tree) { v.api.paint(null); return; }
    v.api.status(`Сравниваю с ${short(st.cmp)}…`);
    let old = null;
    try {
      const oms = await modelsFor(st.cmp, true);
      if (my !== seq) return;
      st.cmpModels = oms;
      const om = oms.find((x) => x.id === st.main.id);
      if (om && om.files && (om.files.glb || om.files.stl)) old = await loadObject(modelUrl(ctx, st.cmp, om.id, fmtOf(om)));
    } catch (e) { /* нет старой версии — всё «новое» */ }
    if (my !== seq) return;
    v.api.status(null);
    const hashes = (list) => new Map((list || []).map((m) => [m.number || m.id, m.summary && m.summary.hash]));
    const hn = hashes(st.models), ho = hashes(st.cmpModels);
    const oldTree = old ? buildTree(old) : { insts: [] };
    const oldBy = new Map(oldTree.insts.map((i) => [i.key, i]));
    const status = new Map();
    v.api.root().updateWorldMatrix(true, true);
    if (old) old.updateWorldMatrix(true, true);
    const tol = (() => { let d = 0; st.tree.insts.forEach((i) => { const e = i.obj.matrixWorld.elements; d = Math.max(d, Math.abs(e[12]), Math.abs(e[13]), Math.abs(e[14])); }); return Math.max(d, 1e-6) * 2e-5; })();
    for (const inst of st.tree.insts) {
      const o = oldBy.get(inst.key);
      let s = 'same';
      if (!o) s = 'added';
      else {
        const a = sig(inst), b = sig(o);
        const n = inst.row.number;
        const hashDiff = n && hn.get(n) && ho.get(n) && hn.get(n) !== ho.get(n);
        if (hashDiff || inst.row.rev !== o.row.rev || a.n !== b.n || inst.row.name !== o.row.name) s = 'changed';
        else if (a.mx.some((x, k) => Math.abs(x - b.mx[k]) > (k >= 12 ? tol : 1e-4))) s = 'moved';
      }
      inst.status = s;
      status.set(inst, s);
    }
    const keys = new Set(st.tree.insts.map((i) => i.key));
    st.removed = oldTree.insts.filter((i) => !keys.has(i.key));
    st.removed.forEach((i) => { i.status = 'removed'; });
    if (old && st.removed.length) {
      const keep = new Set(st.removed.flatMap((i) => i.meshes));
      old.traverse((x) => { if (x.isMesh) x.visible = keep.has(x); });
      v.api.setGhost(old, ST.removed.color);
    }
    st.status = status;
    paint();
    const counts = {};
    [...status.values(), ...st.removed.map(() => 'removed')].forEach((s) => { counts[s] = (counts[s] || 0) + 1; });
    st.counts = counts;
    v.api.legend(...ORDER.filter((s) => counts[s]).map((s) => h('span', h('i.sw', { style: `background:#${ST[s].color.toString(16).padStart(6, '0')}` }), `${ST[s].label} ${counts[s]}`)));
  }

  function paint() {
    const sel = st.sel && st.sel !== st.iso ? new Set(st.sel.meshes) : null;
    v.api.paint(st.status ? (m) => {
      const inst = m.userData.inst;
      const s = inst ? inst.status : 'same';
      if (s === 'same') return { color: ST.same.color, opacity: sel && sel.has(m) ? 0.9 : 0.16 };
      return { color: ST[s].color, opacity: 1 };
    } : null);
    v.api.highlight(sel);
    // изоляция: видно только выбранный узел (и то, что не скрыто вручную)
    const iso = st.iso ? new Set(st.iso.meshes) : null;
    v.api.setHidden(iso ? new Set(st.tree.insts.flatMap((i) => i.meshes).filter((m) => !iso.has(m) || st.hidden.has(m))) : st.hidden);
    if (iso) v.api.setGhost(null);
  }

  // деталь поправили из меню (размеры, STEP из CAD): показать новую версию
  const onChanged = () => { if (el.isConnected) setBranch(st.branch); else window.removeEventListener('cadv-changed', onChanged); };
  window.addEventListener('cadv-changed', onChanged);

  // ------------------------------------------------------ дерево ----
  const open = new Set();
  function rowStatus(item) {
    if (!st.status) return null;
    const list = item.type === 'asm' ? flatInsts(item) : item.insts;
    for (const s of ORDER) if (list.some((i) => i.status === s)) return s;
    return 'same';
  }
  function flatInsts(item) { return item.type === 'asm' ? item.children.flatMap(flatInsts) : item.insts; }

  function renderTree() {
    const t = st.tree;
    const fast = t.insts.filter((i) => i.path[i.path.length - 1] === FAST);
    const nParts = t.insts.length - fast.length;
    const fastOff = fast.length && fast.every((i) => i.meshes.every((m) => st.hidden.has(m)));
    const filter = st.filter.trim().toLowerCase();
    clear(treeHead,
      h('div.wb-th-row', h('b', 'Состав'), h('span.muted', ` · ${nplural(nParts, 'деталь', 'детали', 'деталей')}`), h('div.grow'),
        fast.length ? h('button.linkish.small', { title: 'Винты, гайки и шайбы', onclick: () => toggleFasteners(fast, fastOff) }, `${fastOff ? 'показать' : 'скрыть'} крепёж (${fast.length})`) : null,
        st.iso ? h('button.linkish.small', { title: 'Показать всё изделие (Esc)', onclick: () => isolate(null) }, `выйти из изоляции`) : null,
        st.hidden.size > (fastOff ? fast.reduce((a, i) => a + i.meshes.length, 0) : 0) ? h('button.linkish.small', { onclick: () => showAll() }, `показать скрытые (${st.hidden.size})`) : null),
      h('div.wb-th-row',
        h('input.wb-search', { type: 'search', placeholder: 'Найти: номер или название', value: st.filter, oninput: (e) => { st.filter = e.target.value; renderTreeBody(); } }),
        st.status ? h('label.check.small', { title: 'Скрыть детали без изменений' }, h('input', { type: 'checkbox', checked: st.onlyChanges, onchange: (e) => { st.onlyChanges = e.target.checked; renderTreeBody(); } }), 'изменения') : null));
    renderTreeBody(filter);
  }

  function renderTreeBody() {
    const filter = st.filter.trim().toLowerCase();
    const match = (item) => {
      if (item.type === 'asm') return item.children.some(match);
      if (st.onlyChanges && st.status && rowStatus(item) === 'same') return false;
      return !filter || `${item.number} ${item.name}`.toLowerCase().includes(filter);
    };
    const rows = [];
    const add = (items, depth, path) => {
      for (const it of items) {
        if (!match(it)) continue;
        const id = path + '/' + (it.type === 'asm' ? it.name : `${it.number}|${it.name}|${it.rev}`);
        const s = rowStatus(it);
        const dot = s ? h('i.wb-st', { style: `background:#${ST[s].color.toString(16).padStart(6, '0')}`, title: ST[s].label }) : null;
        if (it.type === 'asm') {
          const isOpen = !open.has('-' + id) || !!filter || st.onlyChanges;
          const n = flatInsts(it).length;
          rows.push(h('tr.wb-asm' + (st.sel === it ? '.sel' : ''), { onclick: () => select(it), ondblclick: () => focus(it), oncontextmenu: (e) => rowMenu(e, it) },
            h('td.wb-nm', { colspan: 2, style: `padding-left:${6 + depth * 14}px` },
              h('button.wb-tw', { onclick: (e) => { e.stopPropagation(); if (open.has('-' + id)) open.delete('-' + id); else open.add('-' + id); renderTreeBody(); } }, isOpen ? '▾' : '▸'),
              dot, h('b', it.name)),
            h('td.num.muted', n),
            h('td.wb-act', acts(it))));
          if (isOpen) add(it.children, depth + 1, id);
        } else {
          const multi = it.insts.length > 1;
          const isOpen = multi && open.has(id);
          rows.push(h('tr.wb-part' + (st.sel === it || (st.sel && st.sel.row === it) ? '.sel' : '') + (hiddenAll(it) ? '.off' : ''), { 'data-id': id, onclick: () => select(it), ondblclick: () => focus(it), oncontextmenu: (e) => rowMenu(e, it) },
            h('td.wb-pn', { style: `padding-left:${6 + depth * 14}px` },
              multi ? h('button.wb-tw', { onclick: (e) => { e.stopPropagation(); if (open.has(id)) open.delete(id); else open.add(id); renderTreeBody(); } }, isOpen ? '▾' : '▸') : h('span.wb-tw'),
              dot, it.number ? h('span.mono', it.number) : null, it.rev ? h('span.muted.small', '.' + it.rev) : null),
            h('td.wb-nm', { title: it.name }, it.name),
            h('td.num', multi ? `×${it.insts.length}` : ''),
            h('td.wb-act', acts(it))));
          if (isOpen) {
            for (const inst of it.insts) {
              const ds = inst.status && st.status ? h('i.wb-st', { style: `background:#${ST[inst.status].color.toString(16).padStart(6, '0')}`, title: ST[inst.status].label }) : null;
              rows.push(h('tr.wb-inst' + (st.sel === inst ? '.sel' : '') + (inst.meshes.every((m) => st.hidden.has(m)) ? '.off' : ''), { onclick: () => select(inst), ondblclick: () => focus(inst), oncontextmenu: (e) => rowMenu(e, inst) },
                h('td.wb-pn', { style: `padding-left:${6 + (depth + 1) * 14 + 14}px` }, ds, h('span.muted', inst.place || '—')),
                h('td.wb-nm.muted', inst.path.join(' › ')),
                h('td'), h('td.wb-act', acts(inst))));
            }
          }
        }
      }
    };
    add(st.tree.items, 0, '');
    if (st.removed && st.removed.length && (!filter || st.removed.some((i) => `${i.row.number} ${i.row.name}`.toLowerCase().includes(filter)))) {
      rows.push(h('tr.wb-asm.removed', h('td.wb-nm', { colspan: 4 }, h('i.wb-st', { style: `background:#${ST.removed.color.toString(16)}` }), h('b', `Сняты в этой версии (${st.removed.length})`))));
      for (const i of st.removed) {
        if (filter && !`${i.row.number} ${i.row.name}`.toLowerCase().includes(filter)) continue;
        rows.push(h('tr.wb-part.removed', h('td.wb-pn', { style: 'padding-left:34px' }, i.row.number ? h('span.mono', i.row.number) : null, i.row.rev ? h('span.muted.small', '.' + i.row.rev) : null),
          h('td.wb-nm', i.row.name, i.place ? h('span.muted', ` [${i.place}]`) : null), h('td'), h('td')));
      }
    }
    clear(treeBox, rows.length ? h('table.wb-table', h('tbody', rows)) : h('div.muted.pad', 'Ничего не найдено'));
    const s = treeBox.querySelector('tr.sel');
    if (s && scrollSel) { s.scrollIntoView({ block: 'nearest' }); scrollSel = false; }
  }
  let scrollSel = false;

  // после смены версии — тот же узел/деталь в новом дереве (по имени или номеру), чтобы изоляция сохранилась
  function matchItem(it) {
    const all = [];
    const walk = (items) => items.forEach((x) => { all.push(x); if (x.type === 'asm') walk(x.children); else all.push(...x.insts); });
    walk(st.tree.items);
    if (it.type === 'asm') return all.find((x) => x.type === 'asm' && x.name === it.name) || null;
    if (it.type === 'part') return all.find((x) => x.type === 'part' && x.number === it.number && x.name === it.name) || null;
    return st.tree.insts.find((x) => x.key === it.key) || null;
  }

  const hiddenAll = (it) => it.meshes.length && it.meshes.every((m) => st.hidden.has(m));
  function acts(it) {
    const off = hiddenAll(it);
    return [
      h('button.icon-btn.xs.wb-eye' + (st.iso === it ? '.off' : ''), { title: st.iso === it ? 'Выйти из изоляции' : 'Изолировать: показать только это', onclick: (e) => { e.stopPropagation(); isolate(st.iso === it ? null : it); } }, icon('target', 13)),
      h('button.icon-btn.xs.wb-eye' + (off ? '.off' : ''), { title: off ? 'Показать' : 'Скрыть', onclick: (e) => { e.stopPropagation(); toggleHide(it); } }, icon('eye', 13)),
    ];
  }
  function isolate(it) {
    st.iso = it;
    if (it) { it.meshes.forEach((m) => st.hidden.delete(m)); st.sel = it; }
    paint(); renderTree(); renderInfo();
    if (it) focus(it); else if (st.status) applyCompare(seq).then(() => { renderTree(); }); else v.api.fit();
  }
  function toggleFasteners(fast, off) {
    fast.forEach((i) => i.meshes.forEach((m) => (off ? st.hidden.delete(m) : st.hidden.add(m))));
    paint(); renderTree(); renderInfo();
  }
  function showAll() { st.hidden.clear(); st.iso = null; paint(); renderTree(); renderInfo(); }
  function rowMenu(e, it) {
    e.preventDefault();
    const off = hiddenAll(it);
    contextAt(e.clientX, e.clientY, [
      { label: st.iso === it ? 'Выйти из изоляции' : 'Изолировать', icon: 'target', onclick: () => isolate(st.iso === it ? null : it) },
      { label: off ? 'Показать' : 'Скрыть', icon: 'eye', onclick: () => toggleHide(it) },
      { label: 'Скрыть остальные', icon: 'eye', onclick: () => { const keep = new Set(it.meshes); st.tree.insts.forEach((i) => i.meshes.forEach((m) => { if (!keep.has(m)) st.hidden.add(m); else st.hidden.delete(m); })); st.iso = null; paint(); renderTree(); } },
      { label: 'Показать всё', icon: 'eye', onclick: () => showAll() },
      'sep',
      { label: 'Приблизить', icon: 'target', hint: 'двойной клик', onclick: () => focus(it) },
    ]);
  }
  function toggleHide(it) {
    const off = hiddenAll(it);
    it.meshes.forEach((m) => (off ? st.hidden.delete(m) : st.hidden.add(m)));
    if (!off && st.sel === it) st.sel = null;
    paint(); renderTree(); renderInfo();
  }

  function select(it, fromView) {
    st.sel = st.sel === it && !fromView ? null : it;
    paint();
    scrollSel = !!fromView;
    renderTreeBody();
    renderInfo();
  }
  function focus(it) { v.api.fit(it.type === 'asm' ? it.obj : it.meshes ? (it.obj ? it.obj : it.meshes) : it.obj); }

  v.api.onPick((mesh) => {
    const inst = mesh && mesh.userData.inst;
    if (!inst) { if (st.sel) select(st.sel); return; }
    // клик по уже выбранной группе → конкретное место; иначе вся строка
    const target = (st.sel === inst.row || (st.sel && st.sel.row === inst.row)) && inst.row.insts.length > 1 ? inst : inst.row;
    for (const k of [...open]) if (k.startsWith('-')) open.delete(k); // раскрыть свёрнутые узлы
    select(target, true);
  });

  // ------------------------------------------------------ подробности ----
  function renderInfo() {
    const it = st.sel;
    if (!it) {
      const c = verOf(st.sha);
      clear(info, st.main ? h('div.wb-info-row.muted.small', h('b', st.main.name), c ? [' · ', h('span.mono', short(c.sha)), ' ', c.subject] : null,
        h('span.wb-hint', ' · двойной клик — приблизить, правая кнопка — изолировать, ←/→ — версии')) : null);
      return;
    }
    const row = it.type === 'part' ? it : it.row || null;
    if (!row) {
      clear(info, h('div.wb-info-row', h('b', it.name), h('span.muted', ` · узел, ${nplural(flatInsts(it).length, 'деталь', 'детали', 'деталей')}`), h('div.grow'),
        h('button.btn.sm.ghost', { onclick: () => isolate(st.iso === it ? null : it) }, icon('target', 14), st.iso === it ? 'Показать всё' : 'Изолировать'),
        h('button.btn.sm.ghost', { onclick: () => toggleHide(it) }, icon('eye', 14), hiddenAll(it) ? 'Показать' : 'Скрыть')));
      return;
    }
    const m = (st.models || []).find((x) => (x.number || x.id) === row.number || x.id === row.number);
    const bb = m && m.summary && m.summary.bbox ? m.summary.bbox.map((x) => Math.round(x)).join('×') + ' мм' : '';
    const s = it.status && st.status ? ST[it.status].label : row.insts && st.status ? ST[rowStatus(row)].label : '';
    clear(info, h('div.wb-info-row',
      row.number ? h('b.mono', row.number + (row.rev ? '.' + row.rev : '')) : null, ' ', h('b', row.name),
      it.place ? h('span.muted', ` [${it.place}]`) : row.insts.length > 1 ? h('span.muted', ` ×${row.insts.length}`) : null,
      h('span.muted', [m ? ` · ${KIND_LABEL[m.kind] || ''}` : '', m && m.material ? ` · ${m.material}` : '', bb ? ` · ${bb}` : '']),
      s ? h('span.chip', s) : null, cadEditChip(m),
      h('div.grow'),
      h('button.btn.sm.ghost', { onclick: () => isolate(st.iso === it ? null : it) }, icon('target', 14), st.iso === it ? 'Показать всё' : 'Изолировать'),
      h('button.btn.sm.ghost', { onclick: () => toggleHide(it) }, icon('eye', 14), hiddenAll(it) ? 'Показать' : 'Скрыть'),
      m && m.files && (m.files.glb || m.files.stl) ? h('button.btn.sm.ghost', { onclick: () => view3d(ctx, st.sha, m, st.cmp) }, icon('cube', 14), 'Отдельно') : null,
      m ? openButton(ctx, st.sha, m, { compact: true }) : null));
  }

  // ------------------------------------------------------ действия ----
  async function setBranch(name) {
    st.branch = name; st.sha = null;
    await loadVersions();
    renderBar();
    show({ keep: true });
  }
  function setVersion(sha) {
    if (sha === st.sha) return;
    st.sha = sha;
    if (st.cmp === sha) st.cmp = null;
    renderBar();
    show({ keep: true });
  }
  function step(d) {
    const i = idx();
    const n = st.versions[i + d];
    if (n) setVersion(n.sha);
  }
  async function setCompare(sha) {
    st.cmp = sha && sha !== st.sha ? sha : null;
    renderBar();
    const my = ++seq;
    await applyCompare(my);
    if (my !== seq) return;
    renderTree(); renderInfo(); report();
  }
  function setModel(id) {
    st.model = id;
    localStorage.setItem(key, id);
    st.hidden.clear();
    show();
  }

  function onKey(e) {
    if (!document.body.contains(el)) { document.removeEventListener('keydown', onKey); v.api.dispose(); return; }
    if (e.target.closest('input,textarea,select,[contenteditable]') || e.metaKey || e.ctrlKey || e.altKey) return;
    const ov = [...document.querySelectorAll('.overlay')].pop();
    if (ov && !ov.contains(el)) return; // поверх открыто другое окно
    if (e.key === 'ArrowLeft') { e.preventDefault(); step(1); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); step(-1); }
    else if (e.key === 'Escape' && st.iso) isolate(null);
    else if (e.key === 'Escape' && st.sel) select(st.sel);
    else if ((e.key === 'i' || e.key === 'ш') && st.sel) isolate(st.iso === st.sel ? null : st.sel);
    else if ((e.key === 'h' || e.key === 'р') && st.sel) toggleHide(st.sel);
  }
  document.addEventListener('keydown', onKey);

  (async () => {
    try {
      await loadVersions();
      renderBar();
      show();
    } catch (e) {
      clear(treeBox, h('div.pad.err-text', e.message));
    }
  })();
  el.api = { state: st, viewer: v };
  return el;
}
