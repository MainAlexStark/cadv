// Интерактивное дерево истории: ветки дорожками, слияния дугами, выбор версии, подсветка ветки,
// поиск, сравнение двух версий, меню действий по правой кнопке.
import { h, icon, avatar, shortName, ago, fullDate, short, clear, contextAt, debounce, state } from './core.js';

const ROW = 26;   // = высота строки .g-row в app.css
const LANE = 14;
const PAD = 11;
const R = 3.6;
// краски дорожек: чёрная, красная и приглушённые типографские — как вторая-третья краска в справочнике
export const LANE_COLORS = ['#1d1a15', '#a8231b', '#24407a', '#9a6a12', '#2e5a34', '#6b3a5e', '#5a6470', '#7a2f12'];

// Раскладка по дорожкам: каждой версии — колонка, линии к родителям.
export function layout(commits) {
  const lanes = [];
  const index = new Map(commits.map((c, i) => [c.sha, i]));
  const rows = [];
  let maxLanes = 1;
  for (const c of commits) {
    const top = lanes.slice();
    let col = lanes.indexOf(c.sha);
    if (col === -1) {
      col = lanes.indexOf(null);
      if (col === -1) { col = lanes.length; lanes.push(null); }
    }
    const converge = [];
    lanes.forEach((s, k) => { if (s === c.sha && k !== col) { converge.push(k); lanes[k] = null; } });
    const known = c.parents.filter((p) => index.has(p));
    lanes[col] = c.parents[0] && index.has(c.parents[0]) ? c.parents[0] : null;
    const outs = [];
    for (const p of c.parents.slice(1)) {
      if (!index.has(p)) continue;
      let k = lanes.indexOf(p);
      if (k === -1) {
        k = lanes.indexOf(null);
        if (k === -1 || k === col) { k = lanes.length; lanes.push(null); }
        lanes[k] = p;
      }
      outs.push(k);
    }
    while (lanes.length && lanes[lanes.length - 1] === null) lanes.pop();
    maxLanes = Math.max(maxLanes, top.length, lanes.length, col + 1);
    rows.push({ col, top, after: lanes.slice(), converge, outs, firstParent: lanes[col] != null || (c.parents[0] && index.has(c.parents[0])), known });
  }
  return { rows, lanes: maxLanes };
}

const x = (k) => PAD + k * LANE;
function curve(x1, y1, x2, y2) {
  const my = (y1 + y2) / 2;
  return `M${x1},${y1} C${x1},${my} ${x2},${my} ${x2},${y2}`;
}

function svgEl(name, attrs) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', name);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

/**
 * opts: {commits, head, defaultBranch, wip: {count, branch} | null, builds, onSelect(sha|'WIP'),
 *        contextMenu(commit) → items, selected, compare: (a, b) → void, branchColor}
 */
export function historyGraph(opts) {
  const commits = opts.commits;
  const wip = opts.wip;
  const list = wip ? [{ sha: 'WIP', parents: [commits.find((c) => c.head)?.sha || (commits[0] && commits[0].sha)].filter(Boolean), wip: true, refs: [], subject: '', ts: Date.now() / 1000 }, ...commits] : commits;
  const L = layout(list);
  const width = x(L.lanes - 1) + PAD + 4;
  const root = h('div.graph');
  const toolbar = h('div.graph-toolbar');
  const search = h('input.input.sm', { placeholder: 'Поиск по описанию, автору, номеру…', type: 'search' });
  const compareBtn = h('button.btn.sm', { title: 'Выберите две версии, чтобы сравнить', onclick: () => toggleCompare() }, icon('layers', 14), 'Сравнить');
  const legend = h('div.graph-legend');
  toolbar.append(h('div.search-wrap', icon('search', 14), search), compareBtn, legend);
  const body = h('div.graph-body');
  const svg = svgEl('svg', { width, height: list.length * ROW, class: 'graph-svg' });
  const rowsEl = h('div.graph-rows', { style: { marginLeft: `-${width}px`, paddingLeft: `${width}px` } });
  const highlightG = svgEl('g', {});
  body.append(h('div.graph-canvas', { style: { width: `${width}px` } }, svg), rowsEl);
  root.append(toolbar, body);

  // ---- линии
  const color = (k) => LANE_COLORS[k % LANE_COLORS.length];
  const lines = svgEl('g', { class: 'g-lines' });
  const dots = svgEl('g', { class: 'g-dots' });
  const laneOfSha = new Map();
  L.rows.forEach((r, i) => {
    const c = list[i];
    laneOfSha.set(c.sha, r.col);
    const y0 = i * ROW, ym = y0 + ROW / 2, y1 = y0 + ROW;
    r.top.forEach((s, k) => {
      if (s == null) return;
      if (s === c.sha) {
        lines.appendChild(svgEl('path', { d: k === r.col ? `M${x(k)},${y0} L${x(k)},${ym}` : curve(x(k), y0, x(r.col), ym), stroke: color(k), class: 'g-line', 'data-lane': k }));
      } else if (r.after[k] === s) {
        lines.appendChild(svgEl('path', { d: `M${x(k)},${y0} L${x(k)},${y1}`, stroke: color(k), class: 'g-line', 'data-lane': k }));
      } else {
        // дорожка сдвинулась (освобождённое место заняла другая)
        const nk = r.after.indexOf(s);
        if (nk >= 0) lines.appendChild(svgEl('path', { d: curve(x(k), y0, x(nk), y1), stroke: color(k), class: 'g-line' }));
      }
    });
    if (r.after[r.col] != null) lines.appendChild(svgEl('path', { d: `M${x(r.col)},${ym} L${x(r.col)},${y1}`, stroke: color(r.col), class: 'g-line' + (c.wip ? ' dashed' : ''), 'data-lane': r.col }));
    r.outs.forEach((k) => lines.appendChild(svgEl('path', { d: curve(x(r.col), ym, x(k), y1), stroke: color(k), class: 'g-line' })));
    const merge = c.parents && c.parents.length > 1;
    if (c.wip) {
      dots.appendChild(svgEl('circle', { cx: x(r.col), cy: ym, r: R + 1, class: 'g-dot wip', stroke: color(r.col) }));
    } else if (merge) {
      dots.appendChild(svgEl('circle', { cx: x(r.col), cy: ym, r: R, class: 'g-dot merge', stroke: color(r.col), 'data-sha': c.sha }));
    } else {
      dots.appendChild(svgEl('circle', { cx: x(r.col), cy: ym, r: R, class: 'g-dot', fill: color(r.col), stroke: color(r.col), 'data-sha': c.sha }));
    }
    if (c.head) dots.appendChild(svgEl('circle', { cx: x(r.col), cy: ym, r: R + 4, class: 'g-head', stroke: color(r.col) }));
  });
  svg.append(highlightG, lines, dots);

  // ---- строки
  let selected = opts.selected || null;
  let compareMode = false;
  let compareA = null;
  const rowEls = new Map();
  list.forEach((c, i) => {
    const r = L.rows[i];
    let row;
    if (c.wip) {
      row = h('div.g-row.wip', { tabIndex: -1 },
        h('div.g-msg', h('span.wip-badge', icon('edit', 12), 'Несохранённые изменения'), h('span.muted', `${wip.count} ${wip.count === 1 ? 'файл' : wip.count < 5 ? 'файла' : 'файлов'} · ветка ${wip.branch || '—'}`)),
        h('div.g-author'), h('div.g-date'), h('div.g-sha'));
    } else {
      const refs = (c.refs || []).filter((x) => !(x.type === 'remote' && (c.refs || []).some((y) => y.type === 'branch' && 'origin/' + y.name === x.name)));
      const synced = new Set((c.refs || []).filter((x) => x.type === 'remote').map((x) => x.name.replace(/^origin\//, '')));
      const pills = refs.map((ref) => {
        const isHead = ref.type === 'branch' && ref.name === opts.head;
        const cls = 'ref-pill' + (ref.type === 'tag' ? '.tag' : ref.type === 'remote' ? '.remote' : '') + (isHead ? '.head' : '');
        const label = ref.type === 'remote' ? ref.name.replace(/^origin\//, '') : ref.name;
        return h('span.' + cls, { style: { '--c': color(r.col) }, title: ref.type === 'remote' ? 'Ветка на сервере (у вас её нет)' : ref.type === 'tag' ? 'Метка' : (state.mode === 'local' ? (synced.has(ref.name) ? 'Совпадает с сервером' : 'Ветка на этом компьютере') : 'Ветка'),
          onclick: (e) => { e.stopPropagation(); if (ref.type !== 'tag') highlightBranch(label, c.sha); } },
        icon(ref.type === 'tag' ? 'tag' : 'branch', 11), label,
        state.mode === 'local' && ref.type === 'branch' && synced.has(ref.name) ? icon('check', 11, 'synced') : null,
        state.mode === 'local' && ref.type === 'remote' ? icon('upload', 11, 'remote-ic') : null);
      });
      const build = opts.builds && opts.builds[c.sha];
      row = h('div.g-row', { tabIndex: -1, 'data-sha': c.sha },
        h('div.g-msg', pills, c.parents.length > 1 ? h('span.merge-ic', { title: 'Слияние веток' }, icon('merge', 13)) : null,
          h('span.g-subject', c.subject),
          build === 'done' ? h('span.build-dot.ok', { title: '3D и STEP готовы' }) : build === 'building' || build === 'queued' ? h('span.build-dot.busy', { title: 'Выгружаются модели' }) : null),
        h('div.g-author', { title: c.user ? c.user.name : c.author }, h('span', shortName(c.user ? c.user.name : c.author))),
        h('div.g-date', { title: fullDate(c.ts) }, ago(c.ts).replace(' назад', '')),
        h('div.g-sha', short(c.sha)));
    }
    row.addEventListener('click', () => click(c));
    row.addEventListener('dblclick', () => opts.onOpen && !c.wip && opts.onOpen(c));
    row.addEventListener('contextmenu', (e) => {
      if (c.wip || !opts.contextMenu) return;
      e.preventDefault();
      select(c.sha);
      contextAt(e.clientX, e.clientY, opts.contextMenu(c));
    });
    row.addEventListener('mouseenter', () => hoverLane(r.col, true));
    row.addEventListener('mouseleave', () => hoverLane(r.col, false));
    rowEls.set(c.sha, row);
    rowsEl.appendChild(row);
  });

  function hoverLane(k, on) {
    lines.querySelectorAll(`[data-lane="${k}"]`).forEach((p) => p.classList.toggle('hl', on));
  }

  function click(c) {
    if (compareMode && !c.wip) {
      if (!compareA) { compareA = c.sha; rowEls.get(c.sha).classList.add('cmp'); legend.textContent = 'Теперь выберите вторую версию'; return; }
      const a = compareA, b = c.sha;
      toggleCompare(false);
      opts.compare && opts.compare(a, b);
      return;
    }
    select(c.sha);
    opts.onSelect && opts.onSelect(c.wip ? 'WIP' : c.sha, c);
  }

  function select(sha) {
    if (selected && rowEls.get(selected)) rowEls.get(selected).classList.remove('sel');
    selected = sha === 'WIP' ? 'WIP' : sha;
    const el = rowEls.get(selected);
    if (el) { el.classList.add('sel'); el.focus({ preventScroll: true }); }
    dots.querySelectorAll('.g-dot.sel').forEach((d) => d.classList.remove('sel'));
    const d = dots.querySelector(`[data-sha="${sha}"]`);
    if (d) d.classList.add('sel');
  }

  function toggleCompare(on = !compareMode) {
    compareMode = on;
    compareA = null;
    root.classList.toggle('comparing', on);
    compareBtn.classList.toggle('primary', on);
    rowsEl.querySelectorAll('.cmp').forEach((r) => r.classList.remove('cmp'));
    legend.textContent = on ? 'Выберите первую версию для сравнения' : '';
  }

  // Подсветка ветки: её собственные версии (которых нет в основной)
  function ancestors(sha) {
    const res = new Set();
    const idx = new Map(list.map((c) => [c.sha, c]));
    const stack = [sha];
    while (stack.length) {
      const s = stack.pop();
      if (res.has(s) || !idx.has(s)) continue;
      res.add(s);
      stack.push(...idx.get(s).parents);
    }
    return res;
  }
  let hlBranch = null;
  function highlightBranch(name, tipSha) {
    if (hlBranch === name) { clearHighlight(); return; }
    hlBranch = name;
    const tip = tipSha || findTip(name);
    if (!tip) return;
    let set = ancestors(tip);
    const base = findTip(opts.defaultBranch);
    if (name !== opts.defaultBranch && base) {
      const main = ancestors(base);
      const own = new Set([...set].filter((s) => !main.has(s)));
      if (own.size) set = own;
    } else {
      // основная ветка: первая родительская цепочка
      set = new Set();
      let s = tip;
      const idx = new Map(list.map((c) => [c.sha, c]));
      while (s && idx.has(s)) { set.add(s); s = idx.get(s).parents[0]; }
    }
    root.classList.add('dimmed');
    rowEls.forEach((el, sha) => el.classList.toggle('lit', set.has(sha)));
    dots.querySelectorAll('[data-sha]').forEach((d) => d.classList.toggle('lit', set.has(d.getAttribute('data-sha'))));
    legend.replaceChildren(h('span.hl-chip', icon('branch', 12), name, ` · ${set.size} ${set.size === 1 ? 'версия' : set.size < 5 ? 'версии' : 'версий'}`, h('button.icon-btn.xs', { onclick: clearHighlight, title: 'Снять подсветку' }, icon('x', 12))));
  }
  function clearHighlight() {
    hlBranch = null;
    root.classList.remove('dimmed');
    rowEls.forEach((el) => el.classList.remove('lit'));
    dots.querySelectorAll('.lit').forEach((d) => d.classList.remove('lit'));
    legend.textContent = '';
  }
  function findTip(name) {
    for (const c of list) for (const r of c.refs || []) if ((r.type === 'branch' && r.name === name) || (r.type === 'remote' && r.name === 'origin/' + name)) return c.sha;
    return null;
  }

  search.addEventListener('input', debounce(() => {
    const q = search.value.trim().toLowerCase();
    if (!q) { root.classList.remove('searching'); rowEls.forEach((el) => el.classList.remove('match')); return; }
    root.classList.add('searching');
    let first = null;
    list.forEach((c) => {
      const hit = !c.wip && ((c.subject || '').toLowerCase().includes(q) || (c.author || '').toLowerCase().includes(q) || c.sha.startsWith(q) || (c.refs || []).some((r) => r.name.toLowerCase().includes(q)));
      rowEls.get(c.sha).classList.toggle('match', hit);
      if (hit && !first) first = c.sha;
    });
    if (first) rowEls.get(first).scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }, 150));

  root.tabIndex = 0;
  root.addEventListener('keydown', (e) => {
    if (e.target === search) return;
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    e.preventDefault();
    const i = list.findIndex((c) => (c.wip ? 'WIP' : c.sha) === selected);
    const n = list[Math.max(0, Math.min(list.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)))];
    if (n) { click(n); rowEls.get(n.sha).scrollIntoView({ block: 'nearest' }); }
  });

  if (selected) setTimeout(() => { select(selected); const el = rowEls.get(selected); if (el) el.scrollIntoView({ block: 'center' }); }, 0);
  root.api = { select, highlightBranch, clearHighlight, toggleCompare };
  return root;
}

// Компактная полоса «впереди/позади» основной ветки (как на GitHub)
export function aheadBehind(vs) {
  if (!vs) return null;
  const max = Math.max(vs.ahead, vs.behind, 1);
  return h('div.ab', { title: `${vs.behind} позади основной · ${vs.ahead} впереди` },
    h('div.ab-side.behind', h('span', vs.behind), h('div.ab-bar', h('i', { style: { width: `${Math.min(100, (vs.behind / max) * 100)}%` } }))),
    h('div.ab-side.ahead', h('div.ab-bar', h('i', { style: { width: `${Math.min(100, (vs.ahead / max) * 100)}%` } })), h('span', vs.ahead)));
}

export function emptyGraph(text) { return h('div.empty-state.small', icon('history', 32), h('p', text)); }
export { clear };
