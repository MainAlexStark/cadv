// Программа cadv на компьютере: проекты, рабочее место с ветками и деревом истории.
import {
  h, icon, api, route, go, page, setShell, state, clear, avatar, ago, short, toast, showError, modal, confirmDialog, prompt,
  menu, popover, copy, copyBox, busy, spinner, nplural, plural, translit, query, setQuery, isCurrent, closePopovers, seg, themeButton,
} from './core.js';
import { historyGraph, aheadBehind } from './graph.js';
import { commitPanel, modelsBlock, fileStatus, diffView } from './commit.js';
import { workbench } from './workbench.js';

const L = () => state.meta;
const field = (label, input, hint) => h('label.field', h('span', label), input, hint ? h('small.muted', hint) : null);

function shell(content, opts = {}) {
  const m = L();
  const header = h('header.topbar.local',
    h('a.brand', { href: '/' }, h('span.logo', 'c'), h('span.brand-name', 'cadv'), m.company && m.company.name !== 'cadv' ? h('span.muted.small.brand-co', m.company.name) : null),
    opts.crumb ? h('div.top-crumb', icon('right', 14), opts.crumb) : h('div'),
    h('div.top-right', themeButton(),
      m.server && m.user ? h('a.btn.sm.ghost', { href: m.server, target: '_blank' }, icon('external', 14), 'Сайт компании') : null,
      h('button.user-btn', { onclick: (e) => accountMenu(e.currentTarget) }, m.user ? avatar({ ...m.user, login: null }, 30) : h('span.btn.sm', 'Войти'))));
  return h('div.layout' + (opts.app ? '.app' : ''), header, h('main.main' + (opts.full ? '.fullw' : '') + (opts.app ? '.app' : ''), content));
}

function accountMenu(anchor) {
  const m = L();
  menu(anchor, [
    m.user ? { node: h('div.menu-user', avatar({ ...m.user, login: null }, 36), h('div', h('b', m.user.name), h('div.muted.small', m.server))) } : { label: 'Войти на сервер компании', icon: 'user', onclick: () => loginDialog() },
    'sep',
    { label: 'Программы CAD и настройки', icon: 'settings', onclick: () => go('/prefs') },
    m.user ? { label: 'Выйти', icon: 'logout', onclick: async () => { await api('/api/logout', { body: {} }); location.reload(); } } : null,
  ], { alignRight: true });
}

function loginDialog(onDone) {
  const m = L();
  const server = h('input.input', { value: m.server || '', placeholder: 'cad.company.ru' });
  const login = h('input.input', { autocomplete: 'username' });
  const pw = h('input.input', { type: 'password', autocomplete: 'current-password' });
  const err = h('div.form-error');
  const btn = h('button.btn.primary', { type: 'submit' }, 'Войти');
  const form = h('form.form', {
    onsubmit: async (e) => {
      e.preventDefault();
      try {
        await busy(btn, api('/api/login', { body: { server: server.value, login: login.value, password: pw.value } }));
        md.close();
        state.meta = await api('/api/meta');
        toast(`Вы вошли как ${state.meta.user.name}`);
        onDone ? onDone() : go(location.pathname, true);
      } catch (e2) { err.textContent = e2.message; }
    },
  }, field('Сайт компании', server, 'Адрес, который вам прислал администратор'), field('Логин', login), field('Пароль', pw), err, h('div.right', btn));
  const md = modal('Вход на сервер компании', form);
}

// ------------------------------------------------------------- главная ----
route('/', async (p, q, tok) => {
  const m = L();
  const local = await api('/api/local/projects');
  let remote = null, remoteErr = null;
  if (m.user) { try { remote = await api('/api/remote/projects'); } catch (e) { remoteErr = e.message; } }
  if (!isCurrent(tok)) return;
  const localCards = local.projects.map((x) => h('a.lp-card', { href: `/l/${x.id}` },
    h('div.lp-top', h('span.proj-ic.lg', (x.name || '?').slice(0, 1).toUpperCase()), h('div.grow', h('b', x.name), h('div.muted.small.mono.ellipsis', x.path))),
    h('div.lp-status',
      x.branch ? h('span.ref-pill.small', icon('branch', 11), x.branch) : null,
      x.merging ? h('span.chip.warn', 'идёт слияние') : null,
      x.dirty ? h('span.chip.chg', nplural(x.dirty, 'несохранённый', 'несохранённых', 'несохранённых')) : h('span.chip.same', 'всё сохранено'),
      x.slug ? (x.ahead || x.behind ? h('span.chip.acc', x.ahead ? `↑${x.ahead}` : '', x.behind ? ` ↓${x.behind}` : '') : h('span.chip.same', icon('check', 11), 'как на сервере')) : h('span.chip', 'только на компьютере')),
    x.last ? h('div.muted.small.ellipsis', `${x.last.subject} · ${ago(x.last.ts)}`) : h('div.muted.small', 'нет версий')));
  const remoteList = remote ? remote.projects.filter((x) => !x.local_id && !x.archived) : [];
  page(h('div.home',
    !m.user ? h('div.card.login-cta', h('div.grow', h('h2', 'Подключитесь к серверу компании'), h('p.muted', 'Чтобы скачивать проекты коллег, отправлять свои версии и видеть, кто что делает.')), h('button.btn.primary', { onclick: () => loginDialog() }, 'Войти')) : null,
    h('div.page-head', h('h1', 'Мои проекты'), h('div.row-gap',
      h('button.btn', { onclick: () => addFolderDialog() }, icon('folder', 15), 'Добавить папку'),
      h('button.btn.primary', { onclick: () => newProjectDialog() }, icon('plus', 15), 'Новый проект'))),
    local.projects.length ? h('div.lp-grid', localCards) : h('div.card.empty-state.small', icon('folder', 32), h('p', 'На этом компьютере пока нет проектов cadv'), h('p.muted.small', m.user ? 'Скачайте проект с сервера ниже или создайте новый.' : 'Войдите на сервер компании или создайте проект.')),
    m.user ? h('div',
      h('div.page-head', h('h2', 'На сервере компании'), h('span.muted', remote ? `${remote.projects.length} ${plural(remote.projects.length, 'проект', 'проекта', 'проектов')}` : '')),
      remoteErr ? h('div.card.muted', remoteErr) : remoteList.length ? h('div.remote-list.card.flush', remoteList.map((x) => {
        const btn = h('button.btn.sm.primary', {
          onclick: async () => {
            try { const r = await busy(btn, api('/api/local/clone', { body: { slug: x.slug } })); toast(`«${x.name}» скачан`); go(`/l/${r.id}`); } catch (e) { showError(e); }
          },
        }, icon('download', 14), 'Скачать');
        return h('div.remote-row', h('span.proj-ic', x.name.slice(0, 1).toUpperCase()), h('div.grow', h('b', x.name), h('div.muted.small', x.description || x.slug)), h('span.muted.small', x.last_push ? `обновлён ${ago(x.last_push)}` : ''), h('div.avatars', (x.contributors || []).map((u) => avatar({ ...u, login: null }, 22))), btn);
      })) : h('p.muted', 'Все проекты сервера уже на этом компьютере.')) : null));
});

function newProjectDialog() {
  const m = L();
  const name = h('input.input', { placeholder: 'Кронштейн двигателя' });
  const slug = h('input.input.mono');
  name.addEventListener('input', () => { if (!slug.dataset.touched) slug.value = translit(name.value); });
  slug.addEventListener('input', () => { slug.dataset.touched = '1'; });
  const tpl = h('select.input', h('option', { value: 'build123d' }, 'Модель build123d (пример на Python)'), h('option', { value: 'cadv' }, 'Изделие cadv (номера деталей, ревизии)'), h('option', { value: 'empty' }, 'Пустой (файлы Fusion, SolidWorks, КОМПАС, STEP…)'));
  const onServer = h('input', { type: 'checkbox', checked: !!m.user, disabled: !m.user });
  const err = h('div.form-error');
  const btn = h('button.btn.primary', {
    onclick: async () => {
      try { const r = await busy(btn, api('/api/local/create', { body: { name: name.value, slug: slug.value, template: tpl.value, server: onServer.checked } })); md.close(); toast('Проект создан'); go(`/l/${r.id}`); } catch (e) { err.textContent = e.message; }
    },
  }, 'Создать');
  const md = modal('Новый проект', h('div.form', field('Название', name), field('Адрес', slug, `Папка: ${m.workspace}/${'<адрес>'}`), field('С чего начать', tpl),
    h('label.check', onServer, h('div', h('b', 'Сразу на сервер компании'), h('div.muted.small', m.user ? 'Коллеги увидят проект на сайте' : 'Войдите, чтобы создавать проекты на сервере'))), err), [btn]);
}

function addFolderDialog() {
  const path = h('input.input.mono', { placeholder: '/Users/я/Documents/мой-проект' });
  const err = h('div.form-error');
  const btn = h('button.btn.primary', {
    onclick: async () => {
      try { const r = await busy(btn, api('/api/local/add', { body: { path: path.value } })); md.close(); toast('Папка добавлена: версии будут храниться в ней'); go(`/l/${r.id}`); } catch (e) { err.textContent = e.message; }
    },
  }, 'Добавить');
  const md = modal('Добавить папку с моделями', h('div.form', h('p.muted', 'Любая папка: скрипты build123d, файлы Fusion, SolidWorks, КОМПАС, STEP. cadv начнёт хранить её версии (в скрытой папке .git внутри). Перетащите папку сюда из Finder или вставьте путь.'), field('Путь к папке', path), err), [btn]);
  path.addEventListener('drop', (e) => { e.preventDefault(); const f = e.dataTransfer.files[0]; if (f && f.path) path.value = f.path; });
}

// ---------------------------------------------------------- настройки ----
route('/prefs', async (p, q, tok) => {
  const r = await api('/api/apps');
  if (!isCurrent(tok)) return;
  const m = L();
  const found = new Set(r.apps.map((a) => a.id));
  const def = h('select.input', h('option', { value: '' }, 'Программа по умолчанию для STEP'), r.apps.map((a) => h('option', { value: a.id, selected: a.id === r.default_app }, a.name)));
  const ws = h('input.input.mono', { value: m.workspace });
  const save = h('button.btn.primary', { onclick: async () => { await busy(save, api('/api/prefs', { body: { default_app: def.value || null, workspace: ws.value } })); state.meta = await api('/api/meta'); toast('Сохранено'); } }, 'Сохранить');
  page(h('div.narrow',
    h('h1', 'Настройки'),
    h('div.card.form', h('h3', icon('external', 16), 'Чем открывать модели'),
      field('Кнопка «Открыть в CAD»', def, 'Любую версию модели cadv выгружает в STEP и открывает этой программой'),
      h('div.apps-grid', r.catalog.map((a) => h('div.app-item' + (found.has(a.id) ? '.on' : ''), icon(found.has(a.id) ? 'check' : 'x', 14), a.name, h('span.muted.small', a.kind === 'slicer' ? ' · печать' : '')))),
      h('p.muted.small', 'Найдены программы, установленные в стандартные папки. Нет нужной — выберите «по умолчанию»: файл откроется программой, назначенной для .step в системе.'),
      field('Папка для новых проектов', ws), h('div.right', save)),
    h('div.card', h('h3', icon('user', 16), 'Сервер компании'),
      m.user ? h('div', h('p', 'Вы вошли как ', h('b', m.user.name), ' на ', h('a', { href: m.server, target: '_blank' }, m.server)), h('button.btn', { onclick: async () => { await api('/api/logout', { body: {} }); location.reload(); } }, icon('logout', 14), 'Выйти'))
        : h('button.btn.primary', { onclick: () => loginDialog() }, 'Войти')),
    h('p.muted.small', `cadv ${m.version} · ${m.os}`)), { crumb: 'Настройки' });
});

// ------------------------------------------------------ рабочее место ----
route('/l/:id', async ({ id }, q, tok) => {
  const base = `/api/l/${id}`;
  const ctx = { mode: 'local', base, pid: id, apps: L().apps, defaultApp: L().default_app };
  let st;
  try { st = await api(`${base}/status`); } catch (e) {
    page(h('div.empty-state', icon('alert', 32), h('h2', 'Проект не найден'), h('p.muted', e.message), h('a.btn', { href: '/' }, 'К проектам'))); return;
  }
  if (!isCurrent(tok)) return;
  ctx.slug = st.slug;

  const topbar = h('div.ws-top');
  const sidebar = h('aside.ws-side');
  const center = h('section.ws-center');
  const detail = h('aside.ws-detail');
  const banner = h('div.ws-banner');
  let selected = q.sha || (st.files.length ? 'WIP' : null);
  let graphEl = null;
  let lastGraph = null;

  async function refresh(keepSel = true) {
    if (!isCurrent(tok)) return;
    try {
      const [s, g, b] = await Promise.all([api(`${base}/status`), api(`${base}/graph?limit=400`), api(`${base}/branches`)]);
      st = s;
      lastGraph = g;
      drawTop(s, b);
      drawBanner(s);
      drawSide(s, b);
      drawGraph(s, g, keepSel);
    } catch (e) { showError(e); }
  }

  // деталь поправили из меню модели (размеры, STEP из CAD)
  const onChanged = () => { if (isCurrent(tok)) refresh(false); else window.removeEventListener('cadv-changed', onChanged); };
  window.addEventListener('cadv-changed', onChanged);

  async function act(promise, okMsg, opts = {}) {
    try {
      const r = await promise;
      if (okMsg) toast(typeof okMsg === 'function' ? okMsg(r) : okMsg);
      await refresh(!opts.reselect);
      return r;
    } catch (e) {
      if (e.data && e.data.conflicts) { toast('Конфликт: выберите, какие версии файлов оставить', 'error', 6000); await refresh(); return null; }
      showError(e);
      return null;
    }
  }

  // ---- верхняя панель: ветка, синхронизация
  function drawTop(s, b) {
    const cur = s.branch || '(версия без ветки)';
    const branchBtn = h('button.branch-switch', { onclick: (e) => branchPicker(e.currentTarget, b) }, icon('branch', 16), h('span', cur), icon('down', 14));
    let syncBtn = null;
    if (s.slug) {
      const up = s.upstream;
      const label = !up ? ['Отправить ветку', 'upload'] : s.ahead && s.behind ? [`Синхронизировать ↑${s.ahead} ↓${s.behind}`, 'sync'] : s.ahead ? [`Отправить ↑${s.ahead}`, 'upload'] : s.behind ? [`Получить ↓${s.behind}`, 'download'] : ['Синхронизировано', 'check'];
      syncBtn = h('button.btn' + (s.ahead || s.behind || !up ? '.primary' : '.ghost'), {
        title: 'Получить изменения коллег и отправить свои',
        onclick: (e) => busy(e.currentTarget, act(api(`${base}/sync`, { body: { what: 'sync' } }), 'Синхронизировано с сервером')),
      }, icon(label[1], 15), label[0]);
    } else if (L().user) {
      syncBtn = h('button.btn', { onclick: () => publishDialog() }, icon('upload', 15), 'На сервер');
    }
    clear(topbar,
      h('div.ws-title', h('span.proj-ic', (s.name || '?').slice(0, 1).toUpperCase()), h('div', h('b', s.name), h('a.muted.small.mono.ellipsis', { href: '#', title: 'Открыть папку', onclick: (e) => { e.preventDefault(); api(`${base}/reveal`, { body: {} }); } }, s.path))),
      branchBtn,
      h('div.grow'),
      h('button.btn.ghost', { title: 'Обновить', onclick: (e) => busy(e.currentTarget, (async () => { if (s.slug) await api(`${base}/sync`, { body: { what: 'fetch' } }).catch(() => {}); await refresh(); })()) }, icon('sync', 15)),
      h('button.btn.ghost', { title: 'Модель, дерево состава и версии в одном окне', onclick: () => { const w = workbench(ctx, { branch: s.branch || null }); modal(s.name, h('div.v3d-modal', w), [], { full: true, onClose: () => w.api.viewer.api.dispose() }); } }, icon('layers', 15), '3D и состав'),
      h('button.btn.ghost', { title: 'Собрать STEP и 3D из кода рабочей папки, в том числе из несохранённых правок', onclick: () => buildDialog() }, icon('cube', 15), 'Собрать STEP'),
      h('button.btn.ghost', { onclick: () => api(`${base}/reveal`, { body: {} }) }, icon('folder', 15), 'Папка'),
      s.web_url ? h('a.btn.ghost', { href: s.web_url, target: '_blank' }, icon('external', 15), 'На сайте') : null,
      syncBtn);
  }

  function branchPicker(anchor, b) {
    const search = h('input.input.sm', { placeholder: 'Найти или создать ветку…' });
    const list = h('div.bp-list');
    const draw = () => {
      const f = search.value.trim().toLowerCase();
      const items = b.branches.filter((x) => !f || x.name.toLowerCase().includes(f));
      clear(list, items.map((x) => h('button.bp-item' + (x.current ? '.cur' : ''), { onclick: () => { closePopovers(); switchTo(x.name); } },
        icon(x.current ? 'check' : 'branch', 14), h('span.grow', x.name, x.default ? h('span.muted.small', ' · основная') : null, x.remote_only ? h('span.muted.small', ' · на сервере') : null),
        x.autosaved ? h('span.chip.chg', { title: 'Отложенные несохранённые правки этой ветки' }, icon('save', 11), x.autosaved) : null,
        h('span.muted.small', ago(x.ts)))),
      f && !items.some((x) => x.name === f) ? h('button.bp-item.create', { onclick: () => { closePopovers(); newBranch(search.value.trim()); } }, icon('plus', 14), h('span.grow', 'Создать ветку ', h('b', search.value.trim()))) : null);
    };
    search.addEventListener('input', draw);
    search.addEventListener('keydown', (e) => { if (e.key === 'Enter') { const f = search.value.trim(); const hit = b.branches.find((x) => x.name === f); closePopovers(); if (hit) switchTo(hit.name); else if (f) newBranch(f); } });
    draw();
    popover(anchor, h('div.popover.branch-pop', search, list, h('div.bp-foot', h('button.btn.sm.block', { onclick: () => { closePopovers(); newBranch(); } }, icon('plus', 14), 'Новая ветка…'))));
    setTimeout(() => search.focus(), 10);
  }

  async function switchTo(name) {
    const r = await act(api(`${base}/switch`, { body: { branch: name } }), (x) => `Вы в ветке «${name}»` + (x.saved ? ' · ваши правки отложены в прежней ветке' : '') + (x.restored ? ' · вернул отложенные правки этой ветки' : ''), { reselect: true });
    if (r) selected = null;
  }

  async function newBranch(name = '', from = null) {
    const nm = h('input.input', { value: name, placeholder: 'например: plita-z-tolshe' });
    const keep = h('input', { type: 'checkbox', checked: true });
    const pub = h('input', { type: 'checkbox', checked: !!st.slug });
    const err = h('div.form-error');
    const btn = h('button.btn.primary', {
      onclick: async () => {
        try {
          await busy(btn, api(`${base}/branch`, { body: { name: nm.value, from, keep_changes: keep.checked, publish: pub.checked } }));
          md.close(); toast(`Ветка «${nm.value}» создана — вы в ней`); selected = null; refresh(false);
        } catch (e) { err.textContent = e.message; }
      },
    }, icon('branch', 14), 'Создать и перейти');
    nm.addEventListener('keydown', (e) => { if (e.key === 'Enter') btn.click(); });
    const md = modal('Новая ветка', h('div.form',
      h('p.muted', from ? `Ветка начнётся с версии ${short(from)}.` : `Ветка начнётся с текущей версии ветки «${st.branch}». В ней можно пробовать что угодно — основная не изменится, пока вы не сольёте.`),
      field('Название', nm, 'латиница, цифры, «-», «/»'),
      !from && st.files.length ? h('label.check', keep, h('div', h('b', 'Взять с собой несохранённые правки'), h('div.muted.small', `${nplural(st.files.length, 'файл', 'файла', 'файлов')} переедут в новую ветку`))) : null,
      st.slug ? h('label.check', pub, h('div', h('b', 'Сразу показать ветку на сервере'), h('div.muted.small', 'Коллеги увидят, что вы над ней работаете'))) : null,
      err), [btn]);
  }

  // ---- конфликт слияния
  function drawBanner(s) {
    if (!s.merging) { clear(banner); banner.className = 'ws-banner'; return; }
    banner.className = 'ws-banner warn';
    const files = s.conflicts;
    clear(banner,
      h('div.bn-head', icon('alert', 18), h('div.grow', h('b', `Слияние ветки «${s.merge_from}» в «${s.branch}»`),
        h('div.small', files.length ? `${nplural(files.length, 'файл изменён', 'файла изменены', 'файлов изменены')} в обеих ветках — выберите, чью версию оставить:` : 'Все конфликты решены — завершите слияние.')),
        h('button.btn.sm', { onclick: () => act(api(`${base}/merge/abort`, { body: {} }), 'Слияние отменено') }, 'Отменить слияние'),
        h('button.btn.sm.primary', { disabled: files.length > 0, onclick: () => act(api(`${base}/merge/finish`, { body: {} }), 'Слияние завершено — новая версия сохранена') }, icon('check', 14), 'Завершить')),
      files.map((f) => h('div.conflict-row', fileStatus('conflict'), h('span.mono.grow', f),
        h('button.btn.sm', { onclick: () => act(api(`${base}/merge/resolve`, { body: { path: f, side: 'ours' } }), `Оставлена ваша версия ${f}`) }, `Моя (${s.branch})`),
        h('button.btn.sm', { onclick: () => act(api(`${base}/merge/resolve`, { body: { path: f, side: 'theirs' } }), `Взята версия из ${s.merge_from}`) }, `Из «${s.merge_from}»`))));
  }

  // ---- ветки слева
  function drawSide(s, b) {
    const rows = b.branches.map((x) => {
      const more = (e) => {
        e.stopPropagation();
        menu(e.currentTarget, [
          !x.current ? { label: 'Перейти в эту ветку', icon: 'branch', onclick: () => switchTo(x.name) } : null,
          { label: 'Подсветить в истории', icon: 'eye', onclick: () => graphEl && graphEl.api.highlightBranch(x.name) },
          !x.current ? { label: `Слить в текущую «${s.branch}»`, icon: 'merge', hint: 'взять её изменения себе', onclick: () => mergeDialog(x.name, s.branch) } : null,
          !x.default && b.default_branch !== s.branch && x.current ? { label: `Слить в «${b.default_branch}»`, icon: 'merge', hint: 'перенести работу в основную', onclick: () => mergeDialog(x.name, b.default_branch) } : null,
          !x.default && !x.current && !x.remote_only ? { label: `Слить в «${b.default_branch}»`, icon: 'merge', onclick: () => mergeDialog(x.name, b.default_branch) } : null,
          st.web_url && !x.default ? { label: 'Запрос на слияние на сайте', icon: 'pr', hint: 'чтобы коллеги посмотрели', onclick: () => window.open(`${st.web_url}/merges/new?source=${encodeURIComponent(x.name)}`, '_blank') } : null,
          { label: 'Новая ветка отсюда', icon: 'plus', onclick: () => newBranch('', x.remote_only ? `origin/${x.name}` : x.name) },
          !x.remote_only && !x.default ? { label: 'Переименовать', icon: 'edit', onclick: async () => { const n = await prompt('Переименовать ветку', 'Новое название', x.name, 'Переименовать'); if (n) act(api(`${base}/branch/rename`, { body: { name: x.name, new: n } }), 'Переименовано'); } } : null,
          !x.default && !x.current ? 'sep' : null,
          !x.default && !x.current && !x.remote_only ? { label: 'Удалить ветку', icon: 'trash', danger: true, onclick: () => deleteBranch(x) } : null,
        ]);
      };
      const sync = x.remote_only ? h('span.chip', { title: 'Есть только на сервере. Нажмите, чтобы перейти — скачается.' }, icon('download', 11), 'на сервере')
        : x.sync && (x.sync.ahead || x.sync.behind) ? h('span.chip.acc', { title: 'не отправлено / новое на сервере' }, x.sync.ahead ? `↑${x.sync.ahead}` : '', x.sync.behind ? `↓${x.sync.behind}` : '')
          : x.published === false && s.slug ? h('span.chip', { title: 'Ветка только на этом компьютере' }, 'не отправлена') : null;
      return h('div.side-branch' + (x.current ? '.cur' : ''), { onclick: () => (x.current ? graphEl && graphEl.api.highlightBranch(x.name) : switchTo(x.name)), title: x.current ? 'Текущая ветка' : 'Нажмите, чтобы перейти' },
        h('div.sb-line', icon(x.current ? 'check' : 'branch', 14), h('span.sb-name', x.name), x.default ? h('span.star', { title: 'Основная' }, icon('star', 11)) : null, h('div.grow'),
          x.autosaved ? h('span.chip.chg', { title: 'Отложенные правки этой ветки — вернутся, когда перейдёте в неё' }, icon('save', 11), x.autosaved) : null, sync,
          h('button.icon-btn.xs.sb-more', { onclick: more }, icon('more', 14))),
        h('div.sb-sub', h('span.ellipsis', x.subject), !x.default && x.vs_base ? aheadBehind(x.vs_base) : null));
    });
    clear(sidebar,
      h('div.side-head', h('h4', 'Ветки'), h('button.icon-btn', { title: 'Новая ветка', onclick: () => newBranch() }, icon('plus', 16))),
      h('div.side-branches', rows),
      h('div.side-hint.muted.small', icon('save', 12), ' Переключайтесь смело: несохранённые правки остаются в своей ветке.'));
  }

  async function deleteBranch(x) {
    const remote = h('input', { type: 'checkbox' });
    const unmerged = x.vs_base && x.vs_base.ahead;
    let ok = false;
    const md = modal('Удалить ветку?', h('div.form', h('p', `Ветка «${x.name}» будет удалена с этого компьютера.`),
      unmerged ? h('p.warn-text', icon('alert', 14), ` В ней ${nplural(x.vs_base.ahead, 'версия, которой', 'версии, которых', 'версий, которых')} нет в основной ветке — они пропадут.`) : null,
      x.published ? h('label.check', remote, 'Удалить и на сервере') : null), [
      h('button.btn', { onclick: () => md.close() }, 'Отмена'),
      h('button.btn.danger', { onclick: async () => { ok = true; md.close(); act(api(`${base}/branch/delete`, { body: { name: x.name, force: true, remote: remote.checked } }), 'Ветка удалена'); } }, 'Удалить')]);
    return ok;
  }

  function mergeDialog(source, into) {
    const push = h('input', { type: 'checkbox', checked: !!st.slug });
    const btn = h('button.btn.primary', {
      onclick: async () => {
        md.close();
        const r = await act(api(`${base}/merge`, { body: { source, into, push: push.checked } }), (x) => (x.up_to_date ? 'Нечего сливать — всё уже есть' : `Ветка «${source}» слита в «${into}»`) + (x.pushed ? ' и отправлена' : ''), { reselect: true });
        if (r) selected = null;
      },
    }, icon('merge', 14), 'Слить');
    const md = modal('Слияние веток', h('div.form',
      h('div.merge-visual', h('span.ref-pill', source), icon('right', 18), h('span.ref-pill', into)),
      h('p', `Все версии из «${source}» попадут в «${into}».`, into !== st.branch ? ` Вы перейдёте в «${into}» (ваши несохранённые правки останутся в «${st.branch}»).` : ''),
      h('p.muted.small', 'Если одни и те же файлы менялись в обеих ветках, cadv спросит, чью версию оставить.'),
      st.slug ? h('label.check', push, 'Сразу отправить на сервер') : null), [h('button.btn', { onclick: () => md.close() }, 'Отмена'), btn]);
  }

  function publishDialog() {
    const name = h('input.input', { value: st.name });
    const slug = h('input.input.mono', { value: translit(st.name) });
    const err = h('div.form-error');
    const btn = h('button.btn.primary', {
      onclick: async () => {
        try { await busy(btn, api(`${base}/publish`, { body: { name: name.value, slug: slug.value } })); md.close(); toast('Проект на сервере — коллеги могут его скачать'); refresh(); } catch (e) { err.textContent = e.message; }
      },
    }, icon('upload', 14), 'Отправить');
    const md = modal('Проект — на сервер компании', h('div.form', h('p.muted', 'Проект появится на сайте компании со всей историей версий и ветками.'), field('Название', name), field('Адрес', slug), err), [btn]);
  }

  // ---- дерево истории
  function drawGraph(s, g, keepSel) {
    const wip = s.files.length ? { count: s.files.length, branch: s.branch } : null;
    if (!keepSel || (selected === 'WIP' && !wip) || (selected && selected !== 'WIP' && !g.commits.some((c) => c.sha === selected))) selected = wip ? 'WIP' : (g.commits.find((c) => c.head) || g.commits[0] || {}).sha;
    if (!g.commits.length && !wip) {
      clear(center, h('div.empty-state', icon('history', 32), h('h3', 'Версий пока нет'), h('p.muted', 'Положите в папку проекта модели и нажмите «Сохранить версию».'), h('button.btn', { onclick: () => api(`${base}/reveal`, { body: {} }) }, icon('folder', 14), 'Открыть папку')));
      showDetail();
      return;
    }
    graphEl = historyGraph({
      commits: g.commits, head: g.head, defaultBranch: g.default_branch, wip, selected,
      onSelect: (sha) => { selected = sha; setQuery({ sha: sha === 'WIP' ? null : sha }); showDetail(); },
      compare: (a, b) => compareDialog(a, b),
      contextMenu: (c) => commitMenu(c),
    });
    clear(center, graphEl);
    showDetail();
  }

  function commitMenu(c) {
    const branchHere = (c.refs || []).find((r) => r.type === 'branch' && r.name !== st.branch);
    return [
      branchHere ? { label: `Перейти в ветку «${branchHere.name}»`, icon: 'branch', onclick: () => switchTo(branchHere.name) } : null,
      { label: 'Новая ветка от этой версии', icon: 'plus', onclick: () => newBranch('', c.sha) },
      { label: 'Откатить к этой версии', icon: 'undo', hint: 'новой версией, ничего не теряется', onclick: () => rollback(c) },
      'sep',
      { label: 'Открыть папку этой версии в CAD…', icon: 'external', onclick: () => { selected = c.sha; showDetail(); } },
      { label: 'Скопировать номер версии', icon: 'copy', onclick: () => copy(c.sha) },
    ];
  }

  async function rollback(c) {
    if (st.files.length) { toast('Сначала сохраните или отмените несохранённые правки', 'error'); return; }
    if (!await confirmDialog('Откатить к этой версии?', `В ветке «${st.branch}» появится новая версия с содержимым «${c.subject}» (${short(c.sha)}). Вся история сохранится — откат можно откатить.`, 'Откатить')) return;
    const r = await act(api(`${base}/restore`, { body: { sha: c.sha } }), 'Готово: проект как в выбранной версии', { reselect: true });
    if (r) selected = null;
  }

  function compareDialog(a, b) {
    const ca = lastGraph.commits.find((c) => c.sha === a);
    const cb = lastGraph.commits.find((c) => c.sha === b);
    const [old, neu] = ca.ts <= cb.ts ? [a, b] : [b, a];
    modal('Сравнение версий', h('div', h('p.muted', `${short(old)} → ${short(neu)}`), modelsBlock(ctx, neu, { prevSha: old })), [], { wide: true });
  }

  // ---- правая панель
  function showDetail() {
    if (selected === 'WIP') { clear(detail, changesPanel()); return; }
    if (!selected) { clear(detail, h('div.empty-state.small', icon('commit', 28), h('p.muted', 'Выберите версию в истории'))); return; }
    clear(detail, commitPanel(ctx, selected, {
      actions: (c) => {
        const branchHere = (lastGraph.commits.find((x) => x.sha === c.sha)?.refs || []).find((r) => r.type === 'branch' && r.name !== st.branch);
        return [
          branchHere ? h('button.btn.sm', { onclick: () => switchTo(branchHere.name) }, icon('branch', 14), `Перейти в «${branchHere.name}»`) : null,
          h('button.btn.sm', { onclick: () => newBranch('', c.sha) }, icon('plus', 14), 'Ветка отсюда'),
          h('button.btn.sm', { onclick: () => rollback(c) }, icon('undo', 14), 'Откатить к ней'),
        ];
      },
    }));
  }

  function changesPanel() {
    const files = st.files;
    const checked = new Set(files.filter((f) => f.status !== 'conflict').map((f) => f.path));
    const msg = h('textarea.input', { rows: 3, placeholder: 'Что изменилось? Например: «Плита Z толще, 18 мм»' });
    const push = h('input', { type: 'checkbox', checked: !!st.slug });
    const saveBtn = h('button.btn.primary.block', {
      onclick: async () => {
        if (!msg.value.trim()) { msg.focus(); toast('Опишите версию одной фразой', 'error'); return; }
        const paths = checked.size === files.length ? null : [...checked];
        const r = await busy(saveBtn, act(api(`${base}/save`, { body: { message: msg.value, paths, push: push.checked } }), (x) => (x.pushed ? 'Версия сохранена и отправлена' : x.push_error ? 'Версия сохранена, но не отправлена: ' + x.push_error : 'Версия сохранена'), { reselect: true }));
        if (r) { selected = null; }
      },
    }, icon('save', 15), 'Сохранить версию');
    const list = h('div.changes', files.map((f) => {
      const cb = h('input', { type: 'checkbox', checked: checked.has(f.path), onchange: (e) => { e.target.checked ? checked.add(f.path) : checked.delete(f.path); } });
      return h('div.change-row', cb, fileStatus(f.status), h('span.mono.grow.ellipsis.clickable', { title: f.path, onclick: () => showWorkDiff(f) }, f.path),
        h('button.icon-btn.xs', { title: 'Отменить правки этого файла', onclick: async () => { if (await confirmDialog('Отменить правки?', `${f.path} вернётся к последней сохранённой версии${f.untracked ? ' (новый файл будет удалён)' : ''}.`, 'Отменить правки', true)) act(api(`${base}/discard`, { body: { paths: [f.path] } }), 'Правки отменены'); } }, icon('undo', 13)));
    }));
    return h('div.changes-panel',
      h('h3', icon('edit', 16), 'Несохранённые изменения', h('span.count', files.length)),
      h('p.muted.small', `Ветка «${st.branch}». Отметьте файлы, опишите и сохраните — получится новая версия.`),
      list, msg,
      st.slug ? h('label.check.small', push, 'и отправить на сервер') : null,
      saveBtn,
      h('div.section-title', icon('cube', 15), 'Модели сейчас'),
      h('p.muted.small', 'Рабочая версия: откройте, поправьте в CAD, сохраните файл — и здесь появятся изменения.'),
      modelsBlock(ctx, 'WORK', {}));
  }

  // Сборка STEP из кода рабочей папки: ход сборки, ошибки, 3D и скачивание
  function buildDialog() {
    const block = modelsBlock(ctx, 'WORK', { build: true });
    modal('Собрать STEP из кода', h('div',
      h('p.muted.small', `Ветка «${st.branch || '—'}», рабочая папка${st.files.length ? ' с несохранёнными правками' : ''}. Детали и сборки строятся из кода build123d; неизменённые берутся готовыми. Большие сборки строятся минутами — окно можно закрыть, сборка продолжится.`),
      block), [], { wide: true, onClose: () => block.stop() });
  }

  async function showWorkDiff(f) {
    const body = h('div', spinner());
    modal(f.path, body, [], { wide: true });
    try { const r = await api(`${base}/diff?b=WORK&path=${encodeURIComponent(f.path)}`); clear(body, diffView(r.diff)); } catch (e) { clear(body, h('p.muted', e.message)); }
  }

  page(h('div.workspace', topbar, banner, h('div.ws-grid', sidebar, center, detail)), { app: true, crumb: st.name });
  await refresh(true);
  // обновлять, когда вернулись в окно (правили файлы в CAD)
  const onFocus = () => { if (isCurrent(tok)) refresh(true); else window.removeEventListener('focus', onFocus); };
  window.addEventListener('focus', onFocus);
});

export function startLocal() {
  setShell(shell);
  document.title = 'cadv';
}
