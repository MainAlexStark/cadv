// Общие блоки: подробности версии, список моделей с открытием в CAD, файлы и различия.
import { h, icon, agentChip, api, avatar, userName, userShort, ago, fullDate, short, clear, toast, showError, modal, confirmDialog, menu, copy, busy, spinner, markdown, nplural, state, bytes } from './core.js';
import { viewer3d } from './viewer.js';

const KIND_ICON = { assembly: 'layers', part: 'cube', vendor: 'box', script: 'terminal', file: 'file' };
const KIND_LABEL = { assembly: 'сборка', part: 'деталь', vendor: 'покупная', script: 'скрипт build123d', file: 'файл' };
const FMT_LABEL = { step: 'STEP', stl: 'STL', iges: 'IGES', brep: 'BREP', glb: 'GLB', original: 'Исходный файл' };
const GEO = { changed: ['изменена', 'chg'], added: ['новая', 'add'], removed: ['удалена', 'del'], same: ['без изменений', 'same'] };

export function modelUrl(ctx, sha, id, fmt) {
  return `${ctx.base}/models/${sha}/file?model=${encodeURIComponent(id)}&fmt=${fmt}`;
}

function bbox(m) {
  const b = m.summary && m.summary.bbox;
  if (!b) return null;
  return b.map((v) => (Math.abs(v) >= 100 ? Math.round(v) : Math.round(v * 10) / 10)).join(' × ') + ' мм';
}

export function appLabel(ctx) {
  const id = ctx.defaultApp;
  const a = (ctx.apps || []).find((x) => x.id === id);
  return a ? a.name : null;
}

// Кнопка «Открыть в CAD» (программа на компьютере) или «Скачать STEP» (сайт)
export function openButton(ctx, sha, m, opts = {}) {
  if (m.error) return h('button.chip.warn', { title: 'Почему не строится', onclick: () => buildError(m) }, icon('alert', 12), 'не строится');
  if (state.mode === 'local') {
    const def = appLabel(ctx);
    const main = h('button.btn.sm' + (opts.primary ? '.primary' : ''), {
      title: def ? `Открыть в ${def}` : 'Открыть программой по умолчанию для STEP',
      onclick: (e) => openInCad(ctx, sha, m, ctx.defaultApp, e.currentTarget),
    }, opts.compact ? 'Открыть' : def ? `Открыть в ${def}` : 'Открыть в CAD');
    const more = h('button.btn.sm.caret' + (opts.primary ? '.primary' : ''), { title: 'Выбрать программу или формат', onclick: (e) => appMenu(ctx, sha, m, e.currentTarget) }, '▾');
    return h('div.btn-group', main, more);
  }
  const fmt = m.native ? 'original' : 'step';
  const main = h('a.btn.sm' + (opts.primary ? '.primary' : ''), { href: modelUrl(ctx, sha, m.id, fmt), download: '', title: 'Скачать и открыть в Fusion, SolidWorks, КОМПАС…' }, m.native ? `.${m.ext}` : 'STEP');
  const more = h('button.btn.sm.caret' + (opts.primary ? '.primary' : ''), { title: 'Другие форматы', onclick: (e) => appMenu(ctx, sha, m, e.currentTarget) }, '▾');
  return h('div.btn-group', main, more);
}

// Ошибка сборки модели: текст и место в коде
function buildError(m) {
  modal(`«${m.name}» не строится`, h('div.form',
    h('p', h('code', m.error || '')),
    m.trace ? h('pre.build-trace', m.trace) : null,
    m.source ? h('p.muted.small', 'Исходник: ', h('span.mono', m.source), '. Исправьте код и соберите ещё раз.') : null), [], { wide: true });
}

function fmtTime(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  return sec < 60 ? `${sec} с` : `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`;
}

async function openInCad(ctx, sha, m, app, btn, fmt, remember) {
  const p = api(`${ctx.base}/open`, { body: { ref: sha, model: m.id, app: app || undefined, fmt, remember } });
  if (btn) busy(btn, p);
  try {
    const r = await p;
    toast(`Открываю «${m.name}» в ${r.app}`, 'ok');
  } catch (e) { showError(e); }
}

function appMenu(ctx, sha, m, anchor) {
  const items = [];
  if (state.mode === 'local') {
    const apps = (ctx.apps || []).filter((a) => a.kind === 'cad');
    const slicers = (ctx.apps || []).filter((a) => a.kind === 'slicer');
    if (apps.length) items.push({ header: 'Открыть в программе' });
    for (const a of apps) items.push({ label: a.name, icon: 'external', right: a.id === ctx.defaultApp ? '✓' : '', onclick: () => openInCad(ctx, sha, m, a.id, null, null, true) });
    if (slicers.length) items.push({ header: 'На печать' });
    for (const a of slicers) items.push({ label: a.name, icon: 'external', onclick: () => openInCad(ctx, sha, m, a.id, null, 'stl') });
    items.push({ label: 'Программой по умолчанию', icon: 'external', onclick: () => openInCad(ctx, sha, m, 'default', null, m.native ? 'original' : 'step') });
    if (m.kind === 'part') {
      items.push('sep', { header: 'Изменить деталь (рабочая папка)' });
      if (!m.cad_edit) items.push({ label: 'Размеры…', icon: 'edit', hint: 'параметры из кода, без Python', onclick: () => paramsDialog(ctx, m) });
      items.push({ label: 'Вернуть из CAD…', icon: 'upload', hint: 'STEP, который вы поправили', onclick: () => cadEditDialog(ctx, m) });
      if (m.cad_edit) items.push({ label: 'Отказаться от правки из CAD', icon: 'undo', onclick: () => rejectCadEdit(ctx, m) });
    }
    items.push('sep', { header: 'Файл' });
    if (!m.native) items.push({ label: 'Скачать STEP', icon: 'download', onclick: () => { location.href = modelUrl(ctx, sha, m.id, 'step') + '&download=1'; } });
    for (const f of m.native ? ['original'] : ['step', 'stl', 'iges']) items.push({ label: `Сохранить ${FMT_LABEL[f]} и показать в папке`, icon: 'download', onclick: () => saveAndReveal(ctx, sha, m, f) });
  } else {
    items.push({ header: 'Скачать' });
    const fmts = m.native ? ['original'] : m.kind === 'file' && m.ext === 'stl' ? ['stl'] : ['step', 'stl', 'iges', 'brep'];
    for (const f of fmts) items.push({ label: FMT_LABEL[f], icon: 'download', hint: f === 'step' ? 'Fusion, SolidWorks, КОМПАС, Inventor, FreeCAD' : f === 'stl' ? 'печать, слайсеры' : f === 'iges' ? 'старые CAD' : f === 'brep' ? 'OpenCascade, FreeCAD' : '', onclick: () => { location.href = modelUrl(ctx, sha, m.id, f); } });
    items.push('sep', { label: 'Открыть в программе cadv на компьютере', icon: 'monitor', hint: 'сразу в Fusion / SolidWorks…', onclick: () => openViaClient(ctx, sha, m) });
  }
  menu(anchor, items, { alignRight: true });
}

const partUrl = (ctx, m) => `${ctx.base}/parts/${encodeURIComponent(m.id)}`;
const changed = () => window.dispatchEvent(new Event('cadv-changed'));

/** Размеры детали: числа из part.py. Сохранение проверяет сборку и делает версию. */
async function paramsDialog(ctx, m) {
  let r;
  try { r = await api(`${partUrl(ctx, m)}/params`); } catch (e) { showError(e); return; }
  if (r.cad_edit) { toast('Деталь поправлена в CAD: размеры заработают, когда правка перейдёт в код', 'info', 6000); return; }
  if (!r.params.length) { toast('В коде этой детали нет именованных размеров'); return; }
  const inputs = new Map();
  const rows = r.params.map((p) => {
    const inp = h('input.input.sm.mono', { value: String(p.value), inputMode: 'decimal', 'aria-label': p.name });
    inputs.set(p.name, [inp, String(p.value)]);
    return h('tr', h('td.mono', p.name), h('td', inp), h('td.muted', p.note));
  });
  const err = h('div.form-error');
  const btn = h('button.btn.primary', {
    onclick: async () => {
      err.textContent = '';
      const values = {};
      for (const [k, [inp, was]] of inputs) if (inp.value.trim() !== was) values[k] = inp.value;
      try {
        await busy(btn, api(`${partUrl(ctx, m)}/params`, { body: { values } }));
        md.close(); toast('Размеры изменены, версия сохранена', 'ok'); changed();
      } catch (e) { err.textContent = e.message; }
    },
  }, 'Проверить и сохранить');
  const md = modal(`Размеры: ${m.number} ${m.name}`, h('div.form', h('table.tbl.params', h('thead', h('tr', h('th', 'Имя'), h('th', 'Значение'), h('th', 'Пояснение'))), h('tbody', rows)), err), [btn]);
}

/** Деталь, поправленная в Fusion, SolidWorks или КОМПАС, возвращается файлом STEP. */
function cadEditDialog(ctx, m) {
  const file = h('input.input', { type: 'file', accept: '.step,.stp,.STEP,.STP' });
  const err = h('div.form-error');
  const btn = h('button.btn.primary', {
    onclick: async () => {
      err.textContent = '';
      const f = file.files[0];
      if (!f) { err.textContent = 'Выберите файл'; return; }
      try {
        const r = await busy(btn, (async () => {
          const resp = await fetch(`${partUrl(ctx, m)}/cad-edit?name=${encodeURIComponent(f.name)}`, { method: 'POST', headers: { 'X-Cadv': '1' }, body: f });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || `Ошибка ${resp.status}`);
          return data;
        })());
        md.close();
        if (!r.changed) { toast('Форма та же, что в проекте'); return; }
        toast(`Правка принята${r.what ? `: ${r.what}` : ''}. Если менялось что-то лишнее, файл был от старой версии`, 'ok', 8000); changed();
      } catch (e) { err.textContent = e.message; }
    },
  }, 'Принять правку');
  const md = modal(`Вернуть из CAD: ${m.number} ${m.name}`, h('div.form',
    h('p', 'Сохраните поправленную деталь в STEP и выберите файл. Не сдвигайте её от начала координат: по нему она стоит в сборке.'),
    file,
    h('p.muted.small', 'Новая форма сразу появится в сборке. Чтобы параметры снова заработали, попросите Claude: «перенеси правку из CAD в код».'), err), [btn]);
}

async function rejectCadEdit(ctx, m) {
  if (!await confirmDialog('Отказаться от правки из CAD?', `${m.number} снова станет такой, как в коде. Правка останется в истории.`, 'Отказаться', true)) return;
  try { await api(`${partUrl(ctx, m)}/cad-edit/reject`, { body: {} }); toast('Деталь снова как в коде'); changed(); } catch (e) { showError(e); }
}

export function cadEditChip(m) {
  return m && m.cad_edit ? h('span.chip.warn', { title: 'Деталь поправлена в CAD, в код правка ещё не перенесена' }, 'правка из CAD') : null;
}

async function saveAndReveal(ctx, sha, m, fmt) {
  try {
    const r = await api(`${ctx.base}/open`, { body: { ref: sha, model: m.id, app: 'default', fmt, reveal_only: true } });
    toast(`Сохранено: ${r.path}`);
  } catch (e) { showError(e); }
}

function openViaClient(ctx, sha, m) {
  const url = `cadv://open?server=${encodeURIComponent(location.origin)}&project=${encodeURIComponent(ctx.slug)}&sha=${sha}&model=${encodeURIComponent(m.id)}`;
  location.href = url;
  toast('Если ничего не открылось — установите программу cadv (кнопка «Установить» на главной)', 'info', 6000);
}

export function view3d(ctx, sha, m, prevSha) {
  const v = viewer3d();
  const fmt = m.files && m.files.glb ? 'glb' : m.ext === 'stl' ? 'stl' : 'glb';
  const head = h('div.v3d-head', h('div', h('b', m.number ? `${m.number} ` : ''), m.name, h('span.muted', ` · ${KIND_LABEL[m.kind] || ''}`, bbox(m) ? ` · ${bbox(m)}` : '')),
    h('div.row-gap', prevSha ? h('label.check', h('input', { type: 'checkbox', onchange: (e) => v.api.compare(e.target.checked ? modelUrl(ctx, prevSha, m.id, fmt) : null) }), 'сравнить с предыдущей') : null, openButton(ctx, sha, m, { primary: true })));
  const md = modal(m.name, h('div.v3d-modal', head, v), [], { full: true, onClose: () => v.api.dispose() });
  v.api.load(modelUrl(ctx, sha, m.id, fmt));
  return md;
}

/** Модели версии: группы, 3D, открытие в CAD. opts: {affected, geometry, compact, prevSha, onBuilt, build}
 *  build — кнопка «Собрать STEP» с ходом сборки (программа на компьютере; по умолчанию для рабочей папки) */
export function modelsBlock(ctx, sha, opts = {}) {
  const el = h('div.models-block');
  let timer = null;
  let stopped = false;
  const ref = sha || 'WORK';
  const withBuild = state.mode === 'local' && (opts.build ?? ref === 'WORK');
  async function startBuild(btn) {
    clearTimeout(timer);
    try { await busy(btn, api(`${ctx.base}/build`, { body: { ref, retry: true } })); } catch (e) { showError(e); }
    load();
  }
  async function cancelBuild(btn) {
    try { await busy(btn, api(`${ctx.base}/build/cancel`, { body: { ref } })); toast('Сборка остановлена'); } catch (e) { showError(e); }
  }
  function buildBar(r, building) {
    if (!withBuild) return null;
    const p = r.progress;
    let text = null;
    if (building && p) {
      if (p.phase === 'waiting' || p.phase === 'preparing' || p.total == null) text = 'Готовлю сборку…';
      else if (!p.total) text = 'Проверяю, что изменилось…';
      else text = [`Собираю ${Math.min(p.done + 1, p.total)} из ${p.total}`, p.current ? h('b', ` «${p.current.name || p.current.id}»`) : null];
    } else if (p && p.phase === 'finished' && p.total) {
      text = `Собрано за ${fmtTime(p.seconds)}: ${p.total - p.failed.length} из ${p.total}` + (p.failed.length ? `, с ошибкой ${p.failed.length}` : '');
    }
    const ready = (r.models || []).filter((m) => m.files && m.files.step && !m.native).length;
    return h('div.build-bar',
      building ? h('button.btn.sm', { onclick: (e) => cancelBuild(e.currentTarget) }, icon('x', 13), 'Остановить')
        : h('button.btn.sm.primary', { title: 'Выполнить код build123d текущей рабочей папки (и несохранённые правки) и выгрузить детали и сборки в STEP', onclick: (e) => startBuild(e.currentTarget) }, icon('cube', 13), 'Собрать STEP'),
      building ? h('span.spin') : null,
      text ? h('span.build-text', text) : null,
      building && p ? h('span.muted', fmtTime(p.elapsed)) : null,
      h('span.grow'),
      !building && ready ? h('a.btn.sm.ghost', { href: `${ctx.base}/models/${encodeURIComponent(ref)}/zip?fmt=step`, download: '', title: 'Все готовые STEP одним архивом' }, icon('download', 13), `Скачать все STEP (${ready})`) : null,
      building && p && p.log && p.log.length ? h('div.build-log.muted.small.mono', p.log[p.log.length - 1]) : null);
  }
  async function load() {
    try {
      const r = await api(`${ctx.base}/models?ref=${encodeURIComponent(sha || 'WORK')}`);
      if (stopped || !el.isConnected && timer) return;
      draw(r);
      if (r.state === 'queued' || r.state === 'building') timer = setTimeout(load, 2500);
      else if (opts.onBuilt) opts.onBuilt(r);
    } catch (e) { clear(el, h('div.muted', e.message)); }
  }
  function draw(r) {
    const models = r.models || (r.fallback && r.fallback.models) || [];
    const real = r.sha || sha;
    const building = r.state === 'queued' || r.state === 'building';
    const bar = buildBar(r, building);
    const top = building && withBuild ? (r.fallback && r.fallback.sha ? h('div.build-note.muted', `пока показана версия ${short(r.fallback.sha)}`) : null)
      : building ? h('div.build-note', h('span.spin'), r.models ? 'Обновляю модели…' : (state.mode === 'local' ? 'Строю модели этой версии…' : 'Сервер готовит STEP и 3D этой версии…'), r.fallback && r.fallback.sha ? h('span.muted', ` пока показана версия ${short(r.fallback.sha)}`) : null)
      : r.state === 'failed' ? h('div.build-note.err', icon('alert', 14), 'Модели не выгрузились: ', h('code', (r.error || '').split('\n').slice(-3).join(' '))) : null;
    if (!models.length) {
      clear(el, bar, top, building ? null : h('div.empty-state.small', icon('cube', 28), h('p', 'В этой версии нет моделей'), h('p.muted.small', 'Модели — это скрипты build123d, файлы STEP/STL и родные файлы CAD (Fusion, SolidWorks, КОМПАС…)')));
      return;
    }
    const aff = new Set(opts.affected || []);
    let list = models;
    if (opts.onlyAffected) list = models.filter((m) => aff.has(m.id) || (opts.geometry && opts.geometry[m.id] && opts.geometry[m.id] !== 'same'));
    const groups = new Map();
    for (const m of list) { const g = m.group || 'Модели'; if (!groups.has(g)) groups.set(g, []); groups.get(g).push(m); }
    // Спецификация (по образцу ГОСТ 2.106): раздел — строкой-рубрикой, вид модели не повторяется в каждой строке
    const fromFallback = !r.models;
    const hasMat = list.some((m) => m.material);
    const hasSrc = list.some((m) => m.source && m.kind !== 'part' && m.kind !== 'vendor');
    const cols = 4 + (hasMat ? 1 : 0) + (hasSrc ? 1 : 0) + 1;
    const rows = [];
    let pos = 0;
    for (const [g, ms] of groups) {
      if (groups.size > 1 || g !== 'Модели') rows.push(h('tr.grp', h('td', { colSpan: cols }, g, h('span.count', ms.length))));
      for (const m of ms) {
        pos += 1;
        const geo = opts.geometry && opts.geometry[m.id];
        const canView = !m.native && !m.error && !fromFallback && (m.files && (m.files.glb || m.files.stl));
        const mark = geo && GEO[geo] && geo !== 'same' ? h('span.chip.' + GEO[geo][1], GEO[geo][0]) : aff.has(m.id) ? h('span.chip.chg', { title: 'Изменились исходники модели' }, 'затронута') : null;
        rows.push(h('tr' + (aff.has(m.id) ? '.affected' : ''),
          h('td.pos', pos),
          h('td.pn', m.number || ''),
          h('td.nm', { onclick: canView ? () => view3d(ctx, real, m, opts.prevSha) : null, class: canView ? 'clickable' : '', title: canView ? 'посмотреть в 3D' : '' },
            m.name, m.native ? h('span.muted', ` (${m.app || m.ext})`) : null, groups.size === 1 && g === 'Модели' && m.kind !== 'file' ? h('span.muted', `, ${KIND_LABEL[m.kind]}`) : null, mark, cadEditChip(m)),
          h('td.dim', bbox(m) ? bbox(m).replace(' мм', '') : '—'),
          hasMat ? h('td.mat', m.material || '—') : null,
          hasSrc ? h('td.src', { title: m.source || '' }, m.source && m.kind !== 'part' && m.kind !== 'vendor' ? m.source : '') : null,
          h('td.act', canView ? h('button.btn.sm.ghost', { onclick: () => view3d(ctx, real, m, opts.prevSha), title: 'Посмотреть в 3D' }, '3D') : null, fromFallback ? null : openButton(ctx, real, m, { compact: true }))));
      }
    }
    const blocks = h('table.tbl.spec', h('thead', h('tr', h('th.num', 'Поз.'), h('th', 'Обозначение'), h('th', 'Наименование'), h('th.num', 'Габарит, мм'), hasMat ? h('th.mat', 'Материал') : null, hasSrc ? h('th.src', 'Исходник') : null, h('th'))),
      h('tbody', rows));
    clear(el, bar, top, blocks);
  }
  el.appendChild(spinner('Ищу модели…'));
  load();
  el.stop = () => { stopped = true; clearTimeout(timer); };
  return el;
}

// ------------------------------------------------------------ файлы ----
const STATUS = { added: ['A', 'добавлен'], deleted: ['D', 'удалён'], modified: ['M', 'изменён'], renamed: ['R', 'переименован'], copied: ['C', 'скопирован'], conflict: ['!', 'конфликт'] };
export function fileStatus(st) { const s = STATUS[st] || ['M', st]; return h('span.fstat.' + st, { title: s[1] }, s[0]); }

export function diffView(text) {
  if (!text) return h('div.muted.small.pad', 'Нет текстовых различий (двоичный файл или только права)');
  const rows = [];
  let a = 0, b = 0;
  for (const line of text.split('\n')) {
    if (line.startsWith('diff --git') || line.startsWith('index ') || line.startsWith('--- ') || line.startsWith('+++ ') || line.startsWith('new file') || line.startsWith('deleted file') || line.startsWith('similarity') || line.startsWith('rename ')) continue;
    const m = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)/);
    if (m) { a = +m[1]; b = +m[2]; rows.push(h('tr.hunk', h('td.ln'), h('td.ln'), h('td.code', line))); continue; }
    if (line.startsWith('\\')) continue;
    const t = line[0];
    if (t === '+') rows.push(h('tr.add', h('td.ln'), h('td.ln', b++), h('td.code', line.slice(1))));
    else if (t === '-') rows.push(h('tr.del', h('td.ln', a++), h('td.ln'), h('td.code', line.slice(1))));
    else rows.push(h('tr', h('td.ln', a++), h('td.ln', b++), h('td.code', line.slice(1))));
  }
  return h('div.diff', h('table', h('tbody', rows)));
}

export function filesBlock(ctx, files, a, b, opts = {}) {
  if (!files.length) return h('div.muted.pad', 'Файлы не менялись');
  return h('div.files-list', files.map((f) => {
    const det = h('div.file-diff');
    let open = false;
    const head = h('div.file-row', {
      onclick: async () => {
        open = !open;
        row.classList.toggle('open', open);
        if (open && !det.childNodes.length) {
          det.appendChild(spinner());
          try {
            const r = await api(`${ctx.base}/diff?${a ? `a=${a}&` : ''}b=${b}&path=${encodeURIComponent(f.path)}`);
            clear(det, diffView(r.diff));
          } catch (e) { clear(det, h('div.muted', e.message)); }
        }
      },
    }, icon('right', 14, 'chev'), fileStatus(f.status), h('span.file-path', f.from ? h('span.muted', `${f.from} → `) : null, f.path),
    f.binary ? h('span.muted.small', 'двоичный') : h('span.stat', f.additions ? h('span.plus', `+${f.additions}`) : null, f.deletions ? h('span.minus', ` −${f.deletions}`) : null));
    const row = h('div.file' + (opts.compact ? '.compact' : ''), head, det);
    return row;
  }));
}

// --------------------------------------------------------- версия ----
/** Подробности версии. opts.actions(commit) → [кнопки]; opts.full — отдельная страница */
export function commitPanel(ctx, sha, opts = {}) {
  const el = h('div.commit-panel' + (opts.full ? '.full' : ''));
  el.appendChild(spinner());
  (async () => {
    let r;
    try { r = await api(`${ctx.base}/commits/${sha}`); } catch (e) { clear(el, h('div.empty-state.small', icon('alert', 24), e.message)); return; }
    const c = r.commit;
    const parent = c.parents[0];
    const lines = (c.body || '').trim();
    const branchesEl = c.branches && c.branches.length ? h('div.commit-branches', icon('branch', 13), c.branches.slice(0, 6).map((b) => h('span.ref-pill.small', b)), c.branches.length > 6 ? `+${c.branches.length - 6}` : null) : null;
    const actions = opts.actions ? opts.actions(c) : [];
    const geo = c.models && c.models.geometry;
    const affected = c.affected || [];
    // когда обе версии выгружены — верим сравнению геометрии, иначе грубой оценке по исходникам
    const geoKnown = geo && Object.values(geo).some((v) => v !== 'unknown');
    const changedModels = new Set(geoKnown ? Object.entries(geo).filter(([, v]) => v !== 'same' && v !== 'unknown').map(([k]) => k) : affected);
    const comments = c.comments ? commentsBlock(ctx, `${ctx.base}/commits/${c.sha}/comments`, c.comments) : null;
    const allModels = h('details.all-models', h('summary', icon('cube', 14), 'Все модели этой версии'));
    let allLoaded = false;
    allModels.addEventListener('toggle', () => { if (allModels.open && !allLoaded) { allLoaded = true; allModels.appendChild(modelsBlock(ctx, c.sha, { affected, geometry: geo, prevSha: parent })); } });
    clear(el,
      h('div.commit-head',
        h('h2.commit-title', c.subject),
        lines ? h('pre.commit-body', lines) : null,
        h('div.commit-meta', userName(c.user, c.author), agentChip(c), h('span.muted', ' · ', h('time', { title: fullDate(c.ts) }, ago(c.ts))),
          h('span.sha-chip', { title: 'Номер версии — нажмите, чтобы скопировать', onclick: () => copy(c.sha, 'Номер версии скопирован') }, icon('commit', 13), short(c.sha))),
        c.parents.length > 1 ? h('div.muted.small', icon('merge', 13), ' Слияние версий ', c.parents.map((p) => h('code', short(p))).reduce((a2, x2, i) => (i ? [...a2, ' и ', x2] : [x2]), [])) : null,
        branchesEl,
        actions.length ? h('div.commit-actions', actions) : null),
      h('div.section-title', icon('cube', 15), changedModels.size ? 'Затронутые модели' : 'Модели', changedModels.size ? h('span.count', changedModels.size) : null),
      changedModels.size ? modelsBlock(ctx, c.sha, { affected: [...changedModels], geometry: geo, onlyAffected: true, prevSha: parent }) : h('div.muted.small.pad', 'Изменения не затрагивают модели'),
      allModels,
      h('div.section-title', icon('file', 15), 'Файлы', h('span.count', c.files.length), h('span.stat', ' ', h('span.plus', `+${c.files.reduce((s, f) => s + (f.additions || 0), 0)}`), ' ', h('span.minus', `−${c.files.reduce((s, f) => s + (f.deletions || 0), 0)}`))),
      filesBlock(ctx, c.files, parent || null, c.sha),
      comments);
  })();
  return el;
}

export function commentsBlock(ctx, url, comments) {
  const list = h('div.comments');
  const drawList = (cs) => clear(list, cs.map((c) => h('div.comment', h('div.comment-body', h('div.comment-head', userShort(c.user), h('div.muted.small', { title: fullDate(c.ts) }, ago(c.ts))), markdown(c.body)))));
  drawList(comments);
  if (state.mode !== 'server') return comments.length ? h('div', h('div.section-title', icon('chat', 15), 'Обсуждение'), list) : null;
  const ta = h('textarea.input', { rows: 3, placeholder: 'Комментарий: что проверить, что не так, вопрос коллеге… (поддерживается Markdown)' });
  const btn = h('button.btn.primary.sm', {
    onclick: async () => {
      if (!ta.value.trim()) return;
      try { const r = await busy(btn, api(url, { body: { body: ta.value } })); ta.value = ''; drawList(r.comments); } catch (e) { showError(e); }
    },
  }, 'Отправить');
  return h('div', h('div.section-title', icon('chat', 15), 'Обсуждение'), list, h('div.comment-form', avatar(state.meta.user, 28), h('div.grow', ta, h('div.right', btn))));
}

export { KIND_LABEL, bytes, nplural };
