// Сайт компании: проекты, история, ветки, слияния, файлы, люди, активность, администрирование.
import {
  h, icon, api, route, go, page, setShell, state, clear, avatar, userName, ago, time, dateStr, fullDate, short, toast, showError,
  userShort, shortName, modal, confirmDialog, prompt, menu, copy, copyBox, busy, spinner, tabs, seg, markdown, nplural, plural, bytes, translit, query, setQuery,
  EVENT_KIND, isCurrent, debounce, themeButton,
} from './core.js';
import { historyGraph, aheadBehind } from './graph.js';
import { commitPanel, modelsBlock, filesBlock, commentsBlock, diffView, view3d, modelUrl } from './commit.js';
import { viewer3d } from './viewer.js';

const me = () => state.meta.user;
const isAdmin = () => me() && me().role === 'admin';

// ------------------------------------------------------------ шапка ----
function shell(content, opts = {}) {
  const c = state.meta.company;
  const u = me();
  const nav = [['/', 'Обзор', 'home'], ['/projects', 'Проекты', 'folder'], ['/activity', 'Активность', 'activity'], ['/people', 'Команда', 'users']];
  if (isAdmin()) nav.push(['/admin', 'Управление', 'shield']);
  const path = location.pathname;
  const active = (href) => (href === '/' ? path === '/' : path.startsWith(href));
  const header = h('header.topbar',
    h('a.brand', { href: '/' }, h('span.logo', (c.name || 'c').slice(0, 1).toUpperCase()), h('span.brand-name', c.name)),
    h('nav.topnav', nav.map(([href, label, ic]) => h('a' + (active(href) ? '.active' : ''), { href }, icon(ic, 15), label))),
    h('div.top-right', themeButton(),
      h('button.btn.primary.sm', { onclick: (e) => newMenu(e.currentTarget) }, icon('plus', 15), 'Создать'),
      u ? h('button.user-btn', { onclick: (e) => userMenu(e.currentTarget) }, avatar({ ...u, login: null }, 30)) : null));
  return h('div.layout', header, h('main.main' + (opts.wide ? '.wide' : '') + (opts.full ? '.fullw' : ''), content));
}

function newMenu(anchor) {
  menu(anchor, [
    { label: 'Новый проект', icon: 'folder', hint: 'пустой, build123d или cadv', onclick: () => go('/new') },
    isAdmin() ? { label: 'Добавить сотрудника', icon: 'user', hint: 'ссылка-приглашение', onclick: () => addUserDialog() } : null,
    'sep',
    { label: 'Установить cadv на компьютер', icon: 'monitor', onclick: () => installDialog() },
  ], { alignRight: true });
}

function userMenu(anchor) {
  const u = me();
  menu(anchor, [
    { node: h('div.menu-user', avatar({ ...u, login: null }, 36), h('div', h('b', u.name), h('div.muted.small', u.login + (u.role === 'admin' ? ' · администратор' : '')))) },
    'sep',
    { label: 'Мой профиль', icon: 'user', onclick: () => go(`/u/${u.login}`) },
    { label: 'Настройки и пароль', icon: 'settings', onclick: () => go('/settings') },
    { label: 'Установить cadv на компьютер', icon: 'monitor', onclick: () => installDialog() },
    'sep',
    { label: 'Выйти', icon: 'logout', onclick: async () => { await api('/api/logout', { body: {} }); location.href = '/login'; } },
  ], { alignRight: true });
}

export function installBlock() {
  const url = state.meta.url;
  const mac = `curl -fsSL ${url}/install.sh | sh`;
  const win = `powershell -c "[Net.ServicePointManager]::SecurityProtocol='Tls12'; irm ${url}/install.ps1 | iex"`;
  const isWin = navigator.platform.toLowerCase().includes('win');
  // Программа при первом запуске подставит адрес сервера из буфера обмена
  const get = (os) => h('a.btn' + ((os === 'windows') === isWin ? '.primary' : ''), {
    href: `/app/${os}`, download: '',
    onclick: () => { navigator.clipboard?.writeText(url).catch(() => {}); },
  }, icon('download', 15), os === 'windows' ? 'Скачать для Windows' : 'Скачать для macOS');
  const box = h('div');
  const show = (os) => clear(box, copyBox(os === 'win' ? win : mac, { big: true, msg: 'Команда скопирована — вставьте её в терминал' }),
    h('p.note', os === 'win' ? 'PowerShell (Win → «PowerShell») → вставить → Enter.' : 'Терминал (⌘+Пробел → «Терминал») → вставить → Enter.',
      ' Через пару минут откроется cadv; логин тот же, что на сайте.'));
  show(isWin ? 'win' : 'mac');
  return h('div.install',
    h('div.install-get', isWin ? [get('windows'), get('macos')] : [get('macos'), get('windows')]),
    h('p.note', 'Запустите скачанный файл. Программа спросит адрес сервера — он уже скопирован: ', h('code', url),
      '. Первый раз она несколько минут скачивает всё нужное, потом открывает cadv в браузере. Логин тот же, что на сайте.'),
    h('p.note.muted', isWin
      ? 'Если Windows скажет «Система Windows защитила ваш компьютер» — «Подробнее» → «Выполнить в любом случае».'
      : 'Откройте .dmg и перетащите cadv в «Программы». Если macOS не даст открыть — «Системные настройки» → «Конфиденциальность и безопасность» → «Всё равно открыть».'),
    h('details.install-cli', h('summary.muted.small', 'Установить из терминала'),
      seg([{ value: 'mac', label: 'macOS / Linux' }, { value: 'win', label: 'Windows' }], isWin ? 'win' : 'mac', show), box));
}
function installDialog() {
  modal('Установить cadv на компьютер', h('div',
    h('p', 'Программа cadv на вашем компьютере: скачивает проекты, хранит версии, переключает ветки и открывает любую версию в Fusion, SolidWorks, КОМПАС, FreeCAD и других программах.'),
    installBlock()), [], { wide: true });
}

// ---------------------------------------------------- вход и настройка ----
function authPage(title, sub, form) {
  const c = state.meta.company;
  page(h('div.auth', h('div.auth-card',
    h('div.auth-brand', h('span.logo.lg', (c.name || 'c').slice(0, 1).toUpperCase()), h('div', h('div.auth-company', c.name), h('div.muted.small', 'cadv — версии CAD-проектов'))),
    h('h1', title), sub ? h('p.muted', sub) : null, form)), { bare: true });
}

function field(label, input, hint) { return h('label.field', h('span', label), input, hint ? h('small.muted', hint) : null); }

route('/login', async (p, q) => {
  if (me()) return go(q.next || '/', true);
  const login = h('input.input', { autocomplete: 'username', placeholder: 'логин или почта' });
  const pw = h('input.input', { type: 'password', autocomplete: 'current-password' });
  const err = h('div.form-error');
  const btn = h('button.btn.primary.block', { type: 'submit' }, 'Войти');
  const form = h('form', {
    onsubmit: async (e) => {
      e.preventDefault();
      err.textContent = '';
      try {
        const r = await busy(btn, api('/api/login', { body: { login: login.value, password: pw.value }, noRedirect: true }));
        state.meta.user = r.user;
        go(q.next && q.next.startsWith('/') ? q.next : '/', true);
      } catch (e2) { err.textContent = e2.message; }
    },
  }, field('Логин', login), field('Пароль', pw), err, btn, h('p.muted.small.center', 'Нет учётной записи? Попросите администратора прислать приглашение.'));
  authPage('Вход', null, form);
});

route('/setup', async () => {
  if (!state.meta.setup_needed) return go('/', true);
  const company = h('input.input', { placeholder: 'ООО «Станкострой»' });
  const name = h('input.input', { placeholder: 'Иван Петров' });
  const login = h('input.input', { placeholder: 'ivan' });
  const email = h('input.input', { type: 'email', placeholder: 'ivan@company.ru' });
  const pw = h('input.input', { type: 'password', autocomplete: 'new-password' });
  name.addEventListener('input', () => { if (!login.dataset.touched) login.value = translit(name.value.split(' ')[0]); });
  login.addEventListener('input', () => { login.dataset.touched = '1'; });
  const err = h('div.form-error');
  const btn = h('button.btn.primary.block', { type: 'submit' }, 'Запустить сервер');
  authPage('Добро пожаловать в cadv', 'Сервер установлен. Осталось назвать компанию и создать учётную запись администратора.', h('form', {
    onsubmit: async (e) => {
      e.preventDefault();
      try {
        const r = await busy(btn, api('/api/setup', { body: { company: company.value, name: name.value, login: login.value, email: email.value, password: pw.value } }));
        state.meta.user = r.user; state.meta.setup_needed = false; state.meta.company.name = company.value || state.meta.company.name;
        go('/?welcome=1', true);
      } catch (e2) { err.textContent = e2.message; }
    },
  }, field('Название компании', company), field('Ваше имя', name), h('div.grid2', field('Логин', login), field('Почта', email)), field('Пароль', pw, 'Не короче 8 символов'), err, btn));
});

route('/invite/:token', async ({ token }) => {
  let info;
  try { info = await api(`/api/invite/${token}`, { noRedirect: true }); } catch (e) {
    return authPage('Приглашение недействительно', e.message, h('a.btn.block', { href: '/login' }, 'Ко входу'));
  }
  const name = h('input.input', { value: info.user.name });
  const pw = h('input.input', { type: 'password', autocomplete: 'new-password' });
  const pw2 = h('input.input', { type: 'password', autocomplete: 'new-password' });
  const err = h('div.form-error');
  const btn = h('button.btn.primary.block', { type: 'submit' }, 'Присоединиться');
  authPage(`Приглашение в ${info.company.name}`, `Ваш логин: ${info.user.login}. Задайте пароль — и можно работать.`, h('form', {
    onsubmit: async (e) => {
      e.preventDefault();
      if (pw.value !== pw2.value) { err.textContent = 'Пароли не совпадают'; return; }
      try {
        const r = await busy(btn, api(`/api/invite/${token}`, { body: { name: name.value, password: pw.value } }));
        state.meta.user = r.user;
        go('/?welcome=1', true);
      } catch (e2) { err.textContent = e2.message; }
    },
  }, field('Имя', name), field('Пароль', pw, 'Не короче 8 символов'), field('Ещё раз', pw2), err, btn));
});

// ---------------------------------------------------------- активность ----
// Журнал — таблица: время · кто · событие · подробности · проект. Подпись события — одно-два слова,
// проект — отдельной графой (или вовсе не повторяется, если журнал уже внутри проекта).
const JOURNAL = {
  push: 'отправка', branch_create: 'новая ветка', branch_delete: 'ветка удалена', merge: 'слияние', merge_request: 'запрос',
  merge_close: 'запрос закрыт', merge_reopen: 'запрос открыт', comment: 'замечание', project_create: 'новый проект',
  project_import: 'перенос', project_update: 'настройки', project_delete: 'проект удалён', member_add: 'в проект',
  member_remove: 'из проекта', user_add: 'новый сотрудник', user_join: 'вход по ссылке', user_disable: 'доступ закрыт',
  user_enable: 'доступ открыт', server_setup: 'запуск сервера', download: 'скачивание', client_login: 'вход с компьютера',
  tag: 'отметка', settings: 'настройки сервера',
};
const hhmm = (ts) => { const d = new Date(ts * 1000); return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`; };

function eventDetails(e, opts = {}) {
  const d = e.data || {};
  const pslug = e.project && e.project.slug;
  const br = (b) => h('a.ref-pill.small', { href: `/p/${pslug}/history?branch=${encodeURIComponent(b)}` }, b);
  const mr = () => h('a', { href: `/p/${pslug}/merges/${d.number}` }, `№ ${d.number} «${d.title}»`);
  const n = opts.compact ? 2 : 4;
  switch (e.kind) {
    case 'push': return [br(d.branch), d.forced ? h('span.chip.warn', 'история переписана') : null,
      h('ul.ev-commits', (d.commits || []).slice(0, n).map((c) => h('li', h('a.mono', { href: `/p/${pslug}/commit/${c.sha}` }, short(c.sha)), c.subject)),
        (d.count || 0) > n ? h('li.muted', `и ещё ${d.count - n}`) : null)];
    case 'branch_create': return br(d.branch);
    case 'branch_delete': return h('code', d.branch);
    case 'merge': case 'merge_request': return [br(d.source), ' → ', br(d.target), ' ', mr()];
    case 'merge_close': case 'merge_reopen': return mr();
    case 'comment': return [d.number ? h('a', { href: `/p/${pslug}/merges/${d.number}` }, `к № ${d.number}`) : h('a.mono', { href: `/p/${pslug}/commit/${d.sha}` }, short(d.sha)), h('div.ev-quote', d.text)];
    case 'project_create': case 'project_import': return e.project && !opts.noProject ? (d.template && d.template !== 'none' ? h('span.muted', `шаблон ${d.template}`) : '') : h('b', d.name);
    case 'project_delete': return h('b', d.name);
    case 'member_add': case 'member_remove': case 'user_add': case 'user_join': case 'user_disable': case 'user_enable':
      return d.login ? h('a', { href: `/u/${d.login}` }, d.name) : (d.name || '');
    case 'download': return d.what === 'zip' ? `ZIP ${d.ref}` : `${d.name} (${(d.fmt || '').toUpperCase()})`;
    default: return '';
  }
}

function eventLine(e, opts = {}) {
  const P = e.project ? h('a', { href: `/p/${e.project.slug}` }, e.project.name) : '';
  const kind = JOURNAL[e.kind] || EVENT_KIND[e.kind] || e.kind;
  const t = h('td.t-time', { title: fullDate(e.ts) }, opts.compact ? ago(e.ts).replace(' назад', '') : hhmm(e.ts));
  const who = opts.ditto && opts.ditto.who ? h('td.t-who.ditto', '»') : h('td.t-who', userShort(e.user, '—'));
  if (opts.compact) return h('tr', t, who, h('td.ev-text', h('span.muted', kind, ' '), eventDetails(e, opts)));
  return h('tr', t, who, h('td.nw', kind), h('td.ev-text', eventDetails(e, opts)), opts.noProject ? null : opts.ditto && opts.ditto.project ? h('td.ditto', '»') : h('td', P));
}

function feed(params, opts = {}) {
  const el = h('div.feed');
  const cols = opts.compact ? h('colgroup', h('col', { style: 'width:48px' }), h('col', { style: 'width:96px' }), h('col')) : h('colgroup', h('col', { style: 'width:46px' }), h('col', { style: 'width:110px' }), h('col', { style: 'width:118px' }), h('col'), opts.noProject ? null : h('col', { style: 'width:150px' }));
  const head = opts.compact ? null : h('thead', h('tr', h('th', 'Время'), h('th', 'Кто'), h('th', 'Событие'), h('th', 'Подробности'), opts.noProject ? null : h('th', 'Проект')));
  const body = h('tbody');
  const table = h('table.tbl' + (opts.compact ? '.compact.plain' : ''), cols, head, body);
  let before = null;
  let prev = {};
  const more = h('button.btn.block.ghost', { onclick: () => load() }, 'Показать ещё');
  const span = opts.compact ? 3 : opts.noProject ? 4 : 5;
  async function load() {
    const qs = new URLSearchParams({ ...params, limit: opts.limit || 40, ...(before ? { before } : {}) });
    const r = await api(`/api/activity?${qs}`);
    if (!r.events.length && !before) { clear(el, h('div.empty-state.small', h('p', opts.empty || 'Пока ничего не происходило'))); return; }
    let lastDay = el.dataset.lastDay || '';
    for (const e of r.events) {
      const day = dateStr(e.ts);
      if (day !== lastDay) { if (!opts.compact) body.appendChild(h('tr.day', h('td', { colSpan: span }, Date.now() / 1000 - e.ts < 86400 && new Date(e.ts * 1000).getDate() === new Date().getDate() ? `Сегодня, ${day}` : day))); lastDay = day; prev = {}; }
      // как в старых таблицах: повтор значения из строки выше — кавычками «»», а не тем же текстом
      const who = e.user ? e.user.login : '', proj = e.project ? e.project.slug : '';
      body.appendChild(eventLine(e, { ...opts, ditto: { who: who && who === prev.who, project: proj && proj === prev.project } }));
      prev = { who, project: proj };
    }
    el.dataset.lastDay = lastDay;
    before = r.events.length ? r.events[r.events.length - 1].id : before;
    more.style.display = r.has_more && !opts.compact ? '' : 'none';
  }
  el.append(table, more);
  load().catch((e) => clear(el, h('div.muted', e.message)));
  return el;
}

// ---------------------------------------------------------- главная ----
route('/', async (p, q, tok) => {
  const [projects, users] = await Promise.all([api('/api/projects'), api('/api/users')]);
  if (!isCurrent(tok)) return;
  const filter = h('input.input.sm', { placeholder: 'Найти проект…', type: 'search' });
  const list = h('div.side-projects');
  const draw = () => {
    const f = filter.value.toLowerCase();
    const ps = projects.projects.filter((x) => !x.archived && (!f || x.name.toLowerCase().includes(f) || x.slug.includes(f)));
    ps.sort((a, b) => (b.mine - a.mine) || ((b.last_push || b.created) - (a.last_push || a.created)));
    clear(list, ps.map((x) => h('a.side-project', { href: `/p/${x.slug}` }, h('span.grow', h('b', x.name), h('small', x.last_push ? ago(x.last_push).replace(' назад', '') : 'новый')))),
      !ps.length ? h('div.muted.small.pad', 'Нет проектов') : null);
  };
  filter.addEventListener('input', draw);
  draw();
  const now = users.users.filter((u) => u.now);
  const welcome = q.welcome ? h('div.card.welcome', h('h2', `Добро пожаловать, ${me().name.split(' ')[0]}!`),
    h('ol.steps',
      h('li', h('b', 'Поставьте программу cadv'), ' на свой компьютер — команда ниже справа. Она скачивает проекты и открывает версии в CAD.'),
      isAdmin() ? h('li', h('b', 'Добавьте сотрудников'), ' — ', h('a', { href: '#', onclick: (e) => { e.preventDefault(); addUserDialog(); } }, 'ссылка-приглашение'), ', каждый сам задаст пароль.') : null,
      h('li', h('b', 'Создайте проект'), ' — ', h('a', { href: '/new' }, 'новый проект'), ' или перенесите готовую папку с моделями из программы cadv.')),
    h('button.icon-btn.close', { onclick: (e) => { e.currentTarget.parentElement.remove(); setQuery({ welcome: null }); } }, icon('x', 16))) : null;
  page(h('div.dash',
    h('aside.dash-left',
      h('div.side-head', h('h3', 'Проекты', h('span.count', projects.projects.filter((x) => !x.archived).length)), h('a.btn.sm.ghost', { href: '/new' }, '+ новый')),
      filter, list),
    h('section.dash-main', welcome,
      h('div.side-head', h('h3', 'Журнал работ'), h('a.small', { href: '/activity' }, 'весь журнал →')),
      feed({})),
    h('aside.dash-right',
      h('div.card', h('h3', 'Сейчас в программе cadv'),
        now.length ? h('table.tbl.compact.plain', h('tbody', now.map((u) => h('tr', h('td.t-who', userShort(u)), h('td', h('a', { href: `/p/${u.now.project}` }, u.now.project_name)), h('td', h('span.ref-pill.small', u.now.branch || '—'))))))
          : h('p.note', 'никого последние 15 минут')),
      h('div.card', h('div.card-head', h('h3', 'Сотрудники', h('span.count', users.users.length)), isAdmin() ? h('a.small', { href: '#', onclick: (e) => { e.preventDefault(); addUserDialog(); } }, '+ добавить') : null),
        h('table.tbl.compact', h('thead', h('tr', h('th', 'Ф. И. О.'), h('th.num', { title: 'действий за 30 дней' }, '30 дн.'))),
          h('tbody', users.users.map((u) => h('tr', h('td', userShort(u), u.role === 'admin' ? h('span.chip', 'адм.') : null, u.now ? h('span.pulse', { title: 'сейчас в программе' }) : null), h('td.num.mono', u.activity_30d || '—')))))),
      h('div.card', h('h3', 'Программа cadv'), h('p.note', 'Скачивает проекты, переключает ветки, открывает версии в Fusion, SolidWorks, КОМПАС.'), installBlock()))));
});

// --------------------------------------------------------- проекты ----
function projectRow(x) {
  return h('tr.link' + (x.archived ? '.disabled' : ''), { onclick: (e) => { if (!e.target.closest('a')) go(`/p/${x.slug}`); } },
    h('td', h('a.strong', { href: `/p/${x.slug}` }, x.name), x.archived ? h('span.chip', 'архив') : null, x.description ? h('span.muted', ' — ', x.description) : null),
    h('td.mono.small', x.slug),
    h('td.small', (x.contributors || []).map((u) => shortName(u.name)).join(', ') || '—'),
    h('td.nw.small', x.last_push ? ago(x.last_push) : h('span.muted', `создан ${ago(x.created)}`)));
}

route('/projects', async (p, q, tok) => {
  const r = await api('/api/projects');
  if (!isCurrent(tok)) return;
  const grid = h('tbody');
  const search = h('input.input', { placeholder: 'Поиск по названию…', type: 'search' });
  let mode = 'all';
  const draw = () => {
    const f = search.value.toLowerCase();
    const ps = r.projects.filter((x) => (mode === 'mine' ? x.mine : mode === 'archived' ? x.archived : !x.archived) && (!f || (x.name + x.slug + x.description).toLowerCase().includes(f)));
    clear(grid, ps.map(projectRow), !ps.length ? h('tr', h('td', { colSpan: 4 }, h('div.empty-state.small', h('p', 'Проектов нет')))) : null);
  };
  search.addEventListener('input', draw);
  draw();
  page(h('div',
    h('div.page-head', h('h1', 'Проекты'), h('a.btn.primary', { href: '/new' }, icon('plus', 15), 'Новый проект')),
    h('div.toolbar', search, seg([{ value: 'all', label: 'Все' }, { value: 'mine', label: 'Мои' }, { value: 'archived', label: 'Архив' }], 'all', (v) => { mode = v; draw(); })),
    h('table.tbl', h('thead', h('tr', h('th', 'Наименование и назначение'), h('th', 'Адрес'), h('th', 'Участники'), h('th', 'Обновлён'))), grid)));
});

route('/new', async () => {
  const users = await api('/api/users');
  const name = h('input.input', { placeholder: 'Фрезер v8' });
  const slug = h('input.input.mono', { placeholder: 'frezer-v8' });
  const desc = h('textarea.input', { rows: 2, placeholder: 'Пара слов о проекте' });
  name.addEventListener('input', () => { if (!slug.dataset.touched) slug.value = translit(name.value); });
  slug.addEventListener('input', () => { slug.dataset.touched = '1'; });
  let template = 'build123d';
  const tpl = (id, ic, title, text) => h('label.tpl' + (id === template ? '.on' : ''), { onclick: (e) => { document.querySelectorAll('.tpl').forEach((t) => t.classList.remove('on')); e.currentTarget.classList.add('on'); template = id; } },
    h('input', { type: 'radio', name: 'tpl', checked: id === template }), h('div.tpl-ic', icon(ic, 20)), h('div', h('b', title), h('p.muted.small', text)));
  const picked = new Set();
  const people = h('div.people-pick', users.users.filter((u) => u.login !== me().login).map((u) => h('label.person', h('input', { type: 'checkbox', onchange: (e) => (e.target.checked ? picked.add(u.login) : picked.delete(u.login)) }), avatar({ ...u, login: null }, 24), u.name)));
  const err = h('div.form-error');
  const btn = h('button.btn.primary', { type: 'submit' }, 'Создать проект');
  page(h('div.narrow',
    h('h1', 'Новый проект'),
    h('p.muted', 'Проект — это папка с моделями и вся её история версий. Все сотрудники компании видят проекты; отправлять изменения могут участники (или все, если так настроено).'),
    h('form.card.form', {
      onsubmit: async (e) => {
        e.preventDefault();
        try {
          const r = await busy(btn, api('/api/projects', { body: { name: name.value, slug: slug.value, description: desc.value, template, members: [...picked] } }));
          toast('Проект создан');
          go(`/p/${r.project.slug}?created=1`);
        } catch (e2) { err.textContent = e2.message; }
      },
    },
    h('div.grid2', field('Название', name), field('Адрес', slug, 'латиница и «-»: появится в ссылке и в программе')),
    field('Описание', desc),
    h('div.field', h('span', 'С чего начать'), h('div.tpls',
      tpl('build123d', 'terminal', 'Модель build123d', 'Пример кронштейна на Python: меняете размеры — cadv хранит версии и STEP.'),
      tpl('cadv', 'cube', 'Изделие cadv', 'Номера деталей ПРОЕКТ-УЗЕЛ-НН, ревизии, выпуски, маркировка. Детали делает Claude.'),
      tpl('empty', 'folder', 'Пустой', 'Для файлов Fusion, SolidWorks, КОМПАС, STEP — любых CAD-файлов.'))),
    users.users.length > 1 ? h('div.field', h('span', 'Участники'), people, h('small.muted', 'Вы станете администратором проекта')) : null,
    err, h('div.right', btn))));
});

// ------------------------------------------------------- проект ----
async function loadProject(slug) { return (await api(`/api/projects/${slug}`)).project; }
function ctxFor(project) { return { mode: 'server', base: `/api/projects/${project.slug}`, slug: project.slug, project }; }

function projectShell(project, active, content, opts = {}) {
  const t = [
    { id: 'overview', label: 'Обзор', icon: 'home', href: `/p/${project.slug}` },
    { id: 'history', label: 'История', icon: 'history', href: `/p/${project.slug}/history` },
    { id: 'branches', label: 'Ветки', icon: 'branch', href: `/p/${project.slug}/branches`, count: project.branches },
    { id: 'merges', label: 'Слияния', icon: 'pr', href: `/p/${project.slug}/merges`, count: project.open_merges || '' },
    { id: 'models', label: 'Модели', icon: 'cube', href: `/p/${project.slug}/models` },
    { id: 'files', label: 'Файлы', icon: 'file', href: `/p/${project.slug}/files` },
    { id: 'activity', label: 'Активность', icon: 'activity', href: `/p/${project.slug}/activity` },
    project.role === 'admin' ? { id: 'settings', label: 'Настройки', icon: 'settings', href: `/p/${project.slug}/settings` } : null,
  ];
  const head = h('div.project-head',
    h('div.ph-title', h('span.proj-ic.lg', project.name.slice(0, 1).toUpperCase()),
      h('div', h('div.crumbs', h('a', { href: '/projects' }, state.meta.company.name), ' / ', h('span.mono', project.slug)),
        h('h1', project.name, project.archived ? h('span.chip', 'архив') : null, project.protect_main ? h('span.chip', { title: 'В основную ветку — только через запрос на слияние' }, icon('lock', 11), 'основная защищена') : null))),
    h('div.ph-actions', getButton(project)));
  page(h('div.project', head, tabs(t, active), h('div.project-body', content)), { wide: true, ...opts });
}

function getButton(project) {
  return h('button.btn.primary', { onclick: (e) => getMenu(project, e.currentTarget) }, icon('download', 15), 'Скачать', icon('down', 14));
}
function getMenu(project, anchor) {
  const cmd = `cadv clone ${project.slug}`;
  const el = h('div.popover.get-pop',
    h('div.gp-sec', h('b', icon('monitor', 14), ' В программе cadv'), h('p.muted.small', 'Откройте cadv → «На сервере» → «Скачать». Или в терминале:'), copyBox(cmd)),
    h('div.gp-sec', h('b', icon('terminal', 14), ' Через git'), copyBox(project.clone_url), h('p.muted.small', 'логин и пароль — как на сайте')),
    h('div.gp-sec', h('a.btn.block', { href: `/api/projects/${project.slug}/archive?ref=${project.default_branch}` }, icon('download', 14), 'ZIP основной ветки')),
    h('div.gp-sec.muted.small', 'Нет программы? ', h('a', { href: '#', onclick: (e) => { e.preventDefault(); installDialog(); } }, 'Установить одной командой')));
  import('./core.js').then(({ popover }) => popover(anchor, el, { alignRight: true }));
}

// ---- обзор проекта
route('/p/:slug', async ({ slug }, q, tok) => {
  const project = await loadProject(slug);
  if (!isCurrent(tok)) return;
  const ctx = ctxFor(project);
  if (project.empty) {
    projectShell(project, 'overview', h('div.card.empty-project',
      h('h2', 'Проект пуст'), h('p', 'Отправьте сюда папку с моделями из программы cadv: «Мои проекты» → «Добавить папку» → «На сервер». Или через git:'),
      copyBox(`git remote add origin ${project.clone_url}\ngit push -u origin --all`)));
    return;
  }
  const hero = h('div.hero-3d');
  const modelsEl = modelsBlock(ctx, project.default_branch, {
    onBuilt: (r) => {
      const ms = (r.models || []).filter((m) => !m.error && !m.native && m.files && (m.files.glb || m.files.stl));
      const main = ms.find((m) => m.kind === 'assembly' && /frezer|main|изделие|общ/i.test(m.id + m.name)) || ms.find((m) => m.kind === 'assembly') || ms[0];
      if (!main || hero.dataset.loaded) return;
      hero.dataset.loaded = '1';
      const v = viewer3d();
      clear(hero, h('div.hero-cap', h('b', main.name), h('span.muted.mono.small', ` ${project.default_branch} · ${short(r.sha)}`), h('div.grow'), h('button.btn.sm.ghost', { onclick: () => view3d(ctx, r.sha, main) }, 'во весь экран')), v);
      v.api.load(modelUrl(ctx, r.sha, main.id, main.files.glb ? 'glb' : 'stl'));
    },
  });
  const tree = await api(`/api/projects/${slug}/tree?ref=${encodeURIComponent(project.default_branch)}`).catch(() => null);
  const [presence, branches] = await Promise.all([api(`/api/projects/${slug}/presence`), api(`/api/projects/${slug}/branches`)]);
  if (!isCurrent(tok)) return;
  const recentBranches = branches.branches.filter((b) => !b.default).slice(0, 5);
  projectShell(project, 'overview', h('div.overview',
    h('div.ov-main',
      q.created ? h('div.card.tip', icon('zap', 16), h('div', h('b', 'Проект создан. '), 'Скачайте его в программе cadv (кнопка «Скачать» справа сверху), работайте в своей ветке и нажимайте «Сохранить и отправить».')) : null,
      hero,
      h('div.card', h('div.card-head', h('h3', 'Спецификация', h('span.muted', { style: 'text-transform:none;letter-spacing:0;font-weight:400' }, ' · ', project.default_branch)), h('a.small', { href: `/p/${slug}/models` }, 'другие версии →')), modelsEl),
      tree && tree.readme ? h('div.card', h('h3', 'Пояснительная записка'), markdown(tree.readme)) : null),
    h('aside.ov-side',
      h('div.card', h('h3', 'Паспорт проекта'),
        h('table.tbl.kv', h('tbody',
          project.description ? h('tr', h('th', 'Назначение'), h('td', project.description)) : null,
          h('tr', h('th', 'Версий'), h('td', h('a', { href: `/p/${slug}/history` }, project.commits), h('span.muted', ' · ветка по умолчанию '), h('span.ref-pill.small', project.default_branch), project.protect_main ? h('span.chip', 'защищена') : null)),
          h('tr', h('th', 'Веток'), h('td', h('a', { href: `/p/${slug}/branches` }, project.branches), h('span.muted', ' · запросов на слияние '), h('a', { href: `/p/${slug}/merges` }, project.open_merges || 0))),
          h('tr', h('th', 'Создан'), h('td', dateStr(project.created), project.created_by ? [', ', userShort(project.created_by)] : null)),
          h('tr', h('th', 'Участники'), h('td', [...new Map([...(project.contributors || []), ...(project.members || [])].map((u) => [u.login || u.name, u])).values()].map((u, i) => [i ? ', ' : '', userShort(u)]))),
          h('tr', h('th', 'Сейчас'), h('td', presence.presence.length ? presence.presence.map((pr, i) => [i ? '; ' : '', userShort(pr.user), ' ', h('span.ref-pill.small', pr.branch || '—'), pr.dirty ? h('span.chip.warn', `${pr.dirty} несохр.`) : null]) : h('span.muted', 'никого в программе cadv')))))),
      recentBranches.length ? h('div.card', h('div.card-head', h('h3', 'Ветки в работе'), h('a.small', { href: `/p/${slug}/branches` }, 'все →')),
        h('table.tbl.compact', h('thead', h('tr', h('th', 'Ветка'), h('th', 'Автор'), h('th', { title: 'отстала от основной / новых версий' }, '− отст. · нов. +'), h('th', 'Когда'))),
          h('tbody', recentBranches.map((b) => h('tr', h('td', h('a.ref-pill.small', { href: `/p/${slug}/history?branch=${encodeURIComponent(b.name)}` }, b.name)), h('td.nw', b.user ? userShort(b.user) : shortName(b.author)), h('td', aheadBehind(b.vs_base)), h('td.t-time', ago(b.ts).replace(' назад', ''))))))) : null,
      h('div.card', h('div.card-head', h('h3', 'Журнал'), h('a.small', { href: `/p/${slug}/activity` }, 'весь →')), feed({ project: slug }, { compact: true, noProject: true, limit: 8 })))));
});

// ---- история
route('/p/:slug/history', async ({ slug }, q, tok) => {
  const project = await loadProject(slug);
  const ctx = ctxFor(project);
  const g = await api(`/api/projects/${slug}/graph?limit=500`);
  if (!isCurrent(tok)) return;
  const detail = h('div.split-detail');
  const showCommit = (sha) => {
    setQuery({ sha });
    clear(detail, commitPanel(ctx, sha, { actions: (c) => serverCommitActions(project, c) }));
  };
  if (!g.commits.length) { projectShell(project, 'history', h('div.empty-state', icon('history', 32), h('p', 'В проекте ещё нет версий'))); return; }
  const graph = historyGraph({
    commits: g.commits, head: null, defaultBranch: g.default_branch, builds: g.builds, selected: q.sha || g.commits[0].sha,
    onSelect: (sha) => showCommit(sha),
    onOpen: (c) => go(`/p/${slug}/commit/${c.sha}`),
    compare: (a, b) => go(`/p/${slug}/compare?base=${a}&head=${b}`),
    contextMenu: (c) => [
      { label: 'Открыть версию', icon: 'eye', onclick: () => go(`/p/${slug}/commit/${c.sha}`) },
      { label: 'Скачать ZIP этой версии', icon: 'download', onclick: () => { location.href = `/api/projects/${slug}/archive?ref=${c.sha}`; } },
      project.role !== 'read' ? { label: 'Создать ветку отсюда', icon: 'branch', onclick: () => createBranchFrom(project, c.sha) } : null,
      { label: 'Сравнить с основной веткой', icon: 'layers', onclick: () => go(`/p/${slug}/compare?base=${g.default_branch}&head=${c.sha}`) },
      { label: 'Скопировать номер версии', icon: 'copy', onclick: () => copy(c.sha) },
    ],
  });
  showCommit(q.sha || g.commits[0].sha);
  projectShell(project, 'history', h('div.split', h('div.split-graph', graph), detail), { full: true });
  if (q.branch) setTimeout(() => graph.api.highlightBranch(q.branch), 50);
});

function serverCommitActions(project, c) {
  return [
    h('a.btn.sm', { href: `/p/${project.slug}/commit/${c.sha}` }, icon('eye', 14), 'Подробно'),
    h('a.btn.sm', { href: `/api/projects/${project.slug}/archive?ref=${c.sha}` }, icon('download', 14), 'ZIP'),
    project.role !== 'read' ? h('button.btn.sm', { onclick: () => createBranchFrom(project, c.sha) }, icon('branch', 14), 'Ветка отсюда') : null,
  ];
}

async function createBranchFrom(project, sha) {
  const name = await prompt('Новая ветка', 'Название ветки', '', 'Создать', `от версии ${short(sha)}. Например: plita-z-tolshe`);
  if (!name) return;
  try { await api(`/api/projects/${project.slug}/branches`, { body: { name, from: sha } }); toast(`Ветка ${name} создана — скачайте её в программе cadv`); go(`/p/${project.slug}/branches`); } catch (e) { showError(e); }
}

route('/p/:slug/commit/:sha', async ({ slug, sha }, q, tok) => {
  const project = await loadProject(slug);
  if (!isCurrent(tok)) return;
  projectShell(project, 'history', h('div.narrow-wide', commitPanel(ctxFor(project), sha, { full: true, actions: (c) => serverCommitActions(project, c).slice(1) })));
});

// ---- ветки
route('/p/:slug/branches', async ({ slug }, q, tok) => {
  const project = await loadProject(slug);
  const r = await api(`/api/projects/${slug}/branches`);
  if (!isCurrent(tok)) return;
  const rows = r.branches.map((b) => h('tr' + (b.default ? '.sel' : ''),
    h('td.nw', h('a.ref-pill' + (b.default ? '.head' : ''), { href: `/p/${slug}/history?branch=${encodeURIComponent(b.name)}` }, b.name),
      b.working && b.working.length ? h('span.working', { title: 'Сейчас работают в программе cadv' }, h('span.pulse'), b.working.map((u) => shortName(u.name)).join(', ')) : null),
    h('td', h('a', { href: `/p/${slug}/commit/${b.sha}` }, b.subject)),
    h('td.nw', b.user ? userShort(b.user) : shortName(b.author), b.pushed_by && b.pushed_by.login !== (b.user && b.user.login) ? h('span.chip', { title: `отправил(а) ${b.pushed_by.name}` }, `отпр. ${shortName(b.pushed_by.name)}`) : null),
    h('td.t-time', { title: fullDate(b.ts) }, ago(b.ts).replace(' назад', '')),
    h('td', b.default ? h('span.muted.small', 'основная') : aheadBehind(b.vs_base)),
    h('td.nw.right',
      b.merge ? h('a', { href: `/p/${slug}/merges/${b.merge.number}` }, `№ ${b.merge.number}`) :
        !b.default && project.role !== 'read' && b.vs_base.ahead ? h('a.small', { href: `/p/${slug}/merges/new?source=${encodeURIComponent(b.name)}` }, 'слить…') : null,
      h('button.icon-btn.xs', {
        onclick: (e) => menu(e.currentTarget, [
          { label: 'История ветки', icon: 'history', onclick: () => go(`/p/${slug}/history?branch=${encodeURIComponent(b.name)}`) },
          { label: 'Сравнить с основной', icon: 'layers', onclick: () => go(`/p/${slug}/compare?base=${r.default_branch}&head=${encodeURIComponent(b.name)}`) },
          { label: 'Скачать ZIP', icon: 'download', onclick: () => { location.href = `/api/projects/${slug}/archive?ref=${encodeURIComponent(b.name)}`; } },
          project.role === 'admin' && !b.default ? { label: 'Сделать основной', icon: 'star', onclick: async () => { await api(`/api/projects/${slug}`, { method: 'PATCH', body: { default_branch: b.name } }); go(location.pathname, true); } } : null,
          !b.default && project.role !== 'read' ? 'sep' : null,
          !b.default && project.role !== 'read' ? { label: 'Удалить ветку', icon: 'trash', danger: true, onclick: async () => { if (await confirmDialog('Удалить ветку?', `Ветка «${b.name}» исчезнет с сервера. Версии, уже слитые в другие ветки, останутся.`, 'Удалить', true)) { try { await api(`/api/projects/${slug}/branches/${encodeURIComponent(b.name)}`, { method: 'DELETE' }); toast('Ветка удалена'); go(location.pathname, true); } catch (e2) { showError(e2); } } } } : null,
        ], { alignRight: true }),
      }, icon('more', 14)))));
  projectShell(project, 'branches', h('div',
    h('table.tbl.branch-table', h('thead', h('tr', h('th', 'Ветка'), h('th', 'Последняя версия'), h('th', 'Автор'), h('th', 'Когда'), h('th', { title: 'на сколько версий ветка отстала от основной и сколько в ней нового' }, '− отстала · новых +'), h('th.right', project.role !== 'read' ? h('a', { href: '#', onclick: (e) => { e.preventDefault(); createBranchFrom(project, r.default_branch); } }, '+ ветка') : ''))),
      h('tbody', rows)),
    h('p.fn', 'Ветка — отдельная линия работы: варианты пробуют, не мешая основной. Полосы: слева — отставание от основной, справа (красным) — новые версии ветки.')));
});

// ---- сравнение
route('/p/:slug/compare', async ({ slug }, q, tok) => {
  const project = await loadProject(slug);
  const ctx = ctxFor(project);
  const r = await api(`/api/projects/${slug}/compare?base=${encodeURIComponent(q.base)}&head=${encodeURIComponent(q.head)}`);
  if (!isCurrent(tok)) return;
  projectShell(project, 'history', h('div',
    h('div.page-head', h('h2', 'Сравнение версий'), h('div.cmp-refs', h('span.ref-pill', q.base), icon('right', 14), h('span.ref-pill', q.head))),
    compareBody(ctx, r)));
});

function compareBody(ctx, r) {
  return h('div',
    h('div.stats-row', h('span', icon('commit', 14), h('b', r.commits.length), ' ', plural(r.commits.length, 'версия', 'версии', 'версий')),
      h('span', icon('file', 14), h('b', r.files.length), ' ', plural(r.files.length, 'файл', 'файла', 'файлов')),
      h('span', icon('cube', 14), h('b', (r.affected || []).length), ' ', plural((r.affected || []).length, 'модель', 'модели', 'моделей'))),
    h('div.section-title', icon('cube', 15), 'Изменённые модели'),
    (r.affected || []).length ? modelsBlock(ctx, r.head, { affected: r.affected, geometry: r.models && r.models.geometry, onlyAffected: true, prevSha: r.merge_base }) : h('div.muted.pad', 'Модели не менялись'),
    h('div.section-title', icon('history', 15), 'Версии'),
    h('div.card.flush', r.commits.map((c) => h('a.commit-line', { href: `/p/${ctx.slug}/commit/${c.sha}` }, avatar(c.user, 22, c.author), h('span.grow', c.subject), h('span.muted.small', c.user ? c.user.name : c.author, ' · ', ago(c.ts)), h('code.muted', short(c.sha))))),
    h('div.section-title', icon('file', 15), 'Файлы'),
    filesBlock(ctx, r.files, r.merge_base, r.head));
}

// ---- слияния
route('/p/:slug/merges', async ({ slug }, q, tok) => {
  const project = await loadProject(slug);
  const st = q.state || 'open';
  const r = await api(`/api/projects/${slug}/merges?state=${st}`);
  if (!isCurrent(tok)) return;
  const c = r.counts || {};
  projectShell(project, 'merges', h('div',
    h('div.toolbar', project.role !== 'read' ? h('a.btn.primary.sm', { href: `/p/${slug}/merges/new` }, '+ запрос') : null, seg([{ value: 'open', label: `Открытые ${c.open || 0}` }, { value: 'merged', label: `Слитые ${c.merged || 0}` }, { value: 'closed', label: `Закрытые ${c.closed || 0}` }], st, (v) => go(`/p/${slug}/merges?state=${v}`)),
      h('span.note', 'Запрос — предложение перенести работу ветки в основную: смотрят модели в 3D, обсуждают, сливают.')),
    r.merges.length ? h('table.tbl', h('thead', h('tr', h('th.num', '№'), h('th', 'Предложение'), h('th', 'Из ветки → в ветку'), h('th', 'Автор'), h('th', 'Открыт'))),
      h('tbody', r.merges.map((m) => h('tr.link', { onclick: () => go(`/p/${slug}/merges/${m.number}`) },
        h('td.num.mono', m.number), h('td', h('a', { href: `/p/${slug}/merges/${m.number}` }, m.title)),
        h('td.nw', h('span.ref-pill.small', m.source), ' → ', h('span.ref-pill.small', m.target)),
        h('td.nw', userShort(m.author)), h('td.t-time', { title: fullDate(m.created) }, ago(m.created).replace(' назад', '')))))) :
      h('div.empty-state.small', h('p', st === 'open' ? 'Открытых запросов нет' : 'Пусто'))));
});

route('/p/:slug/merges/new', async ({ slug }, q, tok) => {
  const project = await loadProject(slug);
  const ctx = ctxFor(project);
  const br = await api(`/api/projects/${slug}/branches`);
  if (!isCurrent(tok)) return;
  const names = br.branches.filter((b) => !b.remote_only).map((b) => b.name);
  const src = h('select.input', names.filter((n) => n !== br.default_branch).map((n) => h('option', { value: n, selected: n === q.source }, n)));
  const dst = h('select.input', names.map((n) => h('option', { value: n, selected: n === br.default_branch }, n)));
  const title = h('input.input', { placeholder: 'Например: Плита Z толще на 3 мм' });
  const body = h('textarea.input', { rows: 4, placeholder: 'Что сделано и что проверить (Markdown)' });
  const preview = h('div');
  const err = h('div.form-error');
  const btn = h('button.btn.primary', { type: 'submit' }, icon('pr', 14), 'Создать запрос');
  const update = async () => {
    if (!src.value) { clear(preview, h('p.muted', 'Нет веток для слияния: создайте ветку в программе cadv и отправьте её.')); return; }
    clear(preview, spinner());
    try {
      const r = await api(`/api/projects/${slug}/compare?base=${encodeURIComponent(dst.value)}&head=${encodeURIComponent(src.value)}`);
      if (!title.dataset.touched && r.commits.length) title.value = r.commits.length === 1 ? r.commits[0].subject : `Ветка ${src.value}`;
      clear(preview, r.commits.length ? compareBody(ctx, r) : h('p.muted', 'В этой ветке нет ничего нового относительно целевой.'));
    } catch (e) { clear(preview, h('p.muted', e.message)); }
  };
  title.addEventListener('input', () => { title.dataset.touched = '1'; });
  src.addEventListener('change', update); dst.addEventListener('change', update);
  projectShell(project, 'merges', h('div',
    h('h2', 'Новый запрос на слияние'),
    h('form.card.form', {
      onsubmit: async (e) => {
        e.preventDefault();
        try { const r = await busy(btn, api(`/api/projects/${slug}/merges`, { body: { source: src.value, target: dst.value, title: title.value, body: body.value } })); go(`/p/${slug}/merges/${r.merge.number}`); } catch (e2) { err.textContent = e2.message; }
      },
    }, h('div.merge-pick', field('Из ветки', src), icon('right', 18), field('в ветку', dst)), field('Заголовок', title), field('Описание', body), err, h('div.right', btn)),
    preview));
  update();
});

route('/p/:slug/merges/:n', async ({ slug, n }, q, tok) => {
  const project = await loadProject(slug);
  const ctx = ctxFor(project);
  const r = (await api(`/api/projects/${slug}/merges/${n}`)).merge;
  if (!isCurrent(tok)) return;
  const stLabel = { open: 'Открыт', merged: 'Слит', closed: 'Закрыт' }[r.state];
  let box = null;
  if (r.state === 'open') {
    const m = r.mergeable || {};
    const del = h('input', { type: 'checkbox', checked: true });
    const mergeBtn = h('button.btn.success', {
      disabled: !m.ok || project.role === 'read',
      onclick: async () => {
        try { await busy(mergeBtn, api(`/api/projects/${slug}/merges/${n}/merge`, { body: { delete_branch: del.checked } })); toast('Слито!'); go(location.pathname, true); } catch (e) { showError(e); }
      },
    }, icon('merge', 15), 'Слить');
    box = h('div.merge-box' + (m.ok ? '.ok' : '.bad'),
      h('div.mb-ic', icon(m.ok ? 'check' : 'alert', 20)),
      h('div.grow', h('b', m.ok ? 'Можно сливать: конфликтов нет' : m.up_to_date ? 'Нечего сливать' : 'Есть конфликт'),
        h('div.muted.small', m.ok ? `${nplural(m.ahead, 'новая версия', 'новые версии', 'новых версий')} из «${r.source}» попадут в «${r.target}».` : m.reason),
        m.conflicts && m.conflicts.length ? h('div.small', 'Файлы с конфликтом: ', m.conflicts.map((f) => h('code', f + ' '))) : null,
        m.conflicts && m.conflicts.length ? h('div.muted.small', 'Решите в программе cadv: переключитесь на ветку «', r.source, '», нажмите «Слить в эту ветку» → «', r.target, '», выберите версии файлов, отправьте.') : null),
      h('div.mb-act', m.ok ? h('label.check.small', del, 'удалить ветку после слияния') : null, mergeBtn));
  }
  const actions = r.state !== 'merged' && project.role !== 'read' ? h('button.btn.sm', {
    onclick: async () => { await api(`/api/projects/${slug}/merges/${n}`, { method: 'PATCH', body: { state: r.state === 'open' ? 'closed' : 'open' } }); go(location.pathname, true); },
  }, r.state === 'open' ? 'Закрыть без слияния' : 'Открыть снова') : null;
  const tab = q.tab || 'talk';
  const content = h('div');
  const t = tabs([
    { id: 'talk', label: 'Обсуждение', icon: 'chat', href: `?tab=talk`, count: (r.comments || []).length || '' },
    { id: 'models', label: 'Модели', icon: 'cube', href: `?tab=models`, count: (r.affected || []).length },
    { id: 'commits', label: 'Версии', icon: 'history', href: `?tab=commits`, count: (r.commits || []).length },
    { id: 'files', label: 'Файлы', icon: 'file', href: `?tab=files`, count: (r.files || []).length },
  ], tab);
  if (tab === 'talk') {
    content.append(h('div.comment.op', h('div.comment-body', h('div.comment-head', userShort(r.author), h('div.muted.small', ago(r.created))), r.body ? markdown(r.body) : h('p.muted', 'Без описания'))),
      commentsBlock(ctx, `/api/projects/${slug}/merges/${n}/comments`, r.comments || []), box);
  } else if (tab === 'models') {
    content.append((r.affected || []).length ? modelsBlock(ctx, r.head_sha, { affected: r.affected, geometry: r.models && r.models.geometry, onlyAffected: true, prevSha: r.base_sha }) : h('p.muted', 'Модели не менялись'));
  } else if (tab === 'commits') {
    content.append(h('div.card.flush', (r.commits || []).map((c) => h('a.commit-line', { href: `/p/${slug}/commit/${c.sha}` }, h('code.muted', short(c.sha)), h('span.grow', c.subject), h('span.muted.small', c.user ? shortName(c.user.name) : shortName(c.author), ' · ', ago(c.ts))))));
  } else {
    content.append(filesBlock(ctx, r.files || [], r.base_sha, r.head_sha));
  }
  projectShell(project, 'merges', h('div.mr-page',
    h('div.mr-head', h('h1', h('span.red', `№ ${r.number}. `), r.title),
      h('div.mr-sub', h('span.state-badge.' + r.state, stLabel), userShort(r.author), ': ', h('span.ref-pill', r.source), ' → ', h('span.ref-pill', r.target),
        r.state === 'merged' ? [' · слил(а) ', userName(r.merged_by), ' ', ago(r.merged_at)] : null, h('div.grow'), actions)),
    t, content));
});

// ---- модели
route('/p/:slug/models', async ({ slug }, q, tok) => {
  const project = await loadProject(slug);
  const ctx = ctxFor(project);
  const br = await api(`/api/projects/${slug}/branches`);
  if (!isCurrent(tok)) return;
  const ref = q.ref || project.default_branch;
  const sel = h('select.input.sm', { onchange: () => go(`/p/${slug}/models?ref=${encodeURIComponent(sel.value)}`) }, br.branches.map((b) => h('option', { value: b.name, selected: b.name === ref }, b.name)),
    !br.branches.some((b) => b.name === ref) ? h('option', { value: ref, selected: true }, short(ref)) : null);
  const block = modelsBlock(ctx, ref, {
    onBuilt: (r) => {
      if (q.model) {
        const m = (r.models || []).find((x) => x.id === q.model || x.number === q.model);
        if (m) view3d(ctx, r.sha, m);
      }
    },
  });
  projectShell(project, 'models', h('div',
    h('div.page-head', h('h2', 'Модели'), h('div.row-gap', h('span.muted', 'Ветка или версия'), sel)),
    block,
    h('p.fn', 'Каждая версия на сервере выгружается в STEP (Fusion, SolidWorks, КОМПАС, Inventor, FreeCAD). Наименование — посмотреть в 3D. Габарит — X × Y × Z, мм.')));
});

// ---- файлы
route('/p/:slug/files', async ({ slug }, q, tok) => {
  const project = await loadProject(slug);
  const ref = q.ref || project.default_branch;
  const path = q.path || '';
  const br = await api(`/api/projects/${slug}/branches`);
  const t = await api(`/api/projects/${slug}/tree?ref=${encodeURIComponent(ref)}&path=${encodeURIComponent(path)}`);
  if (!isCurrent(tok)) return;
  const sel = h('select.input.sm', { onchange: () => go(`/p/${slug}/files?ref=${encodeURIComponent(sel.value)}&path=${encodeURIComponent(path)}`) },
    br.branches.map((b) => h('option', { value: b.name, selected: b.name === ref }, b.name)));
  const parts = path ? path.split('/') : [];
  const crumbs = h('div.path-crumbs', h('a', { href: `/p/${slug}/files?ref=${encodeURIComponent(ref)}` }, project.slug), parts.map((p2, i) => [' / ', h('a', { href: `/p/${slug}/files?ref=${encodeURIComponent(ref)}&path=${encodeURIComponent(parts.slice(0, i + 1).join('/'))}` }, p2)]));
  const rows = t.entries.map((e) => h('div.tree-row',
    h('span.tree-ic.' + e.type, icon(e.type === 'tree' ? 'folder' : 'file', 16)),
    e.type === 'tree' ? h('a.tree-name', { href: `/p/${slug}/files?ref=${encodeURIComponent(ref)}&path=${encodeURIComponent(e.path)}` }, e.name)
      : h('a.tree-name', { href: '#', onclick: (ev) => { ev.preventDefault(); showFile(project, ref, e); } }, e.name),
    h('a.tree-msg.muted', { href: e.last ? `/p/${slug}/commit/${e.last.sha}` : '#' }, e.last ? e.last.subject : ''),
    h('span.muted.small', e.size != null ? bytes(e.size) : ''),
    h('span.muted.small', e.last ? ago(e.last.ts) : '')));
  projectShell(project, 'files', h('div',
    h('div.toolbar', sel, crumbs, h('div.grow'), h('a.btn.sm', { href: `/api/projects/${slug}/archive?ref=${encodeURIComponent(ref)}` }, icon('download', 14), 'ZIP')),
    h('div.card.flush', path ? h('div.tree-row', h('span'), h('a.tree-name', { href: `/p/${slug}/files?ref=${encodeURIComponent(ref)}&path=${encodeURIComponent(parts.slice(0, -1).join('/'))}` }, '..')) : null, rows),
    t.readme ? h('div.card', markdown(t.readme)) : null));
});

async function showFile(project, ref, e) {
  const url = `/api/projects/${project.slug}/raw?ref=${encodeURIComponent(ref)}&path=${encodeURIComponent(e.path)}`;
  const ext = e.name.split('.').pop().toLowerCase();
  const textual = ['py', 'yaml', 'yml', 'md', 'txt', 'json', 'csv', 'gitignore', 'toml', 'cfg', 'ini', 'nc', 'gcode', 'svg', 'dxf'].includes(ext) || e.size < 200000 && !/\.(step|stp|stl|f3d|sldprt|sldasm|m3d|a3d|ipt|iam|png|jpg|pdf|zip|glb|3mf|fcstd|x_t|iges|igs)$/i.test(e.name);
  const body = h('div.file-view', spinner());
  const hist = h('div');
  modal(e.path, h('div', h('div.row-gap', h('a.btn.sm', { href: url + '&download=1' }, icon('download', 14), 'Скачать'), h('a.btn.sm.ghost', { href: `/p/${project.slug}/history` }, icon('history', 14), 'История')), body, hist), [], { wide: true });
  if (textual) {
    const txt = await (await fetch(url)).text();
    clear(body, h('pre.code-view', h('code', txt.split('\n').map((l, i) => h('div.cl', h('span.cln', i + 1), l || ' ')))));
  } else {
    clear(body, h('p.muted', 'Двоичный файл ', bytes(e.size), '. Модели смотрите на вкладке «Модели».'));
  }
  const log = await api(`/api/projects/${project.slug}/log?ref=${encodeURIComponent(ref)}&path=${encodeURIComponent(e.path)}&limit=15`);
  clear(hist, h('div.section-title', icon('history', 14), 'Кто менял этот файл'), log.log.map((c) => h('a.commit-line', { href: `/p/${project.slug}/commit/${c.sha}` }, avatar(c.user, 20, c.author), h('span.grow', c.subject), h('span.muted.small', c.user ? c.user.name : c.author, ' · ', ago(c.ts)))));
}

// ---- активность проекта
route('/p/:slug/activity', async ({ slug }, q, tok) => {
  const project = await loadProject(slug);
  if (!isCurrent(tok)) return;
  projectShell(project, 'activity', h('div.narrow-wide', feed({ project: slug }, { noProject: true })));
});

// ---- настройки проекта
route('/p/:slug/settings', async ({ slug }, q, tok) => {
  const project = await loadProject(slug);
  const users = await api('/api/users');
  const br = await api(`/api/projects/${slug}/branches`);
  if (!isCurrent(tok)) return;
  const name = h('input.input', { value: project.name });
  const desc = h('textarea.input', { rows: 2, value: project.description });
  const def = h('select.input', br.branches.filter((b) => !b.remote_only).map((b) => h('option', { value: b.name, selected: b.name === project.default_branch }, b.name)));
  const open = h('input', { type: 'checkbox', checked: project.open_write });
  const prot = h('input', { type: 'checkbox', checked: project.protect_main });
  const arch = h('input', { type: 'checkbox', checked: project.archived });
  const save = h('button.btn.primary', {
    onclick: async () => {
      try {
        await busy(save, api(`/api/projects/${slug}`, { method: 'PATCH', body: { name: name.value, description: desc.value, open_write: open.checked, protect_main: prot.checked, archived: arch.checked, ...(def.value && def.value !== project.default_branch ? { default_branch: def.value } : {}) } }));
        toast('Сохранено'); go(location.pathname, true);
      } catch (e) { showError(e); }
    },
  }, 'Сохранить');
  const memberSel = h('select.input', h('option', { value: '' }, 'Выберите сотрудника…'), users.users.filter((u) => !project.members.some((m) => m.login === u.login)).map((u) => h('option', { value: u.login }, `${u.name} (${u.login})`)));
  const roleSel = h('select.input', h('option', { value: 'write' }, 'может отправлять версии'), h('option', { value: 'read' }, 'только смотреть'), h('option', { value: 'admin' }, 'администратор проекта'));
  const ROLE = { read: 'смотрит', write: 'отправляет версии', admin: 'администратор' };
  projectShell(project, 'settings', h('div.settings',
    h('div.card.form', h('h3', 'Основное'), field('Название', name), field('Описание', desc), field('Основная ветка', def, 'Её видят на главной проекта; в неё сливают запросы'), h('div.right', save)),
    h('div.card.form', h('h3', 'Доступ'),
      h('label.check', open, h('div', h('b', 'Все сотрудники могут отправлять версии'), h('div.muted.small', 'Иначе — только участники проекта с правом «отправляет версии». Смотреть и скачивать могут все.'))),
      h('label.check', prot, h('div', h('b', 'Защитить основную ветку'), h('div.muted.small', 'Изменения в основную — только через запрос на слияние (кроме администраторов).'))),
      h('label.check', arch, h('div', h('b', 'Архив'), h('div.muted.small', 'Проект только для чтения, внизу списка.'))),
      h('div.right', h('button.btn', { onclick: () => save.click() }, 'Сохранить'))),
    h('div.card', h('h3', 'Участники'),
      project.members.map((m) => h('div.member-row', avatar(m, 28), h('div.grow', userName(m), h('div.muted.small', m.login)), h('span.chip', ROLE[m.project_role]),
        h('button.icon-btn', { title: 'Убрать из проекта', onclick: async () => { await api(`/api/projects/${slug}/members/${m.login}`, { method: 'DELETE' }); go(location.pathname, true); } }, icon('x', 16)))),
      h('div.add-member', memberSel, roleSel, h('button.btn', { onclick: async () => { if (!memberSel.value) return; try { await api(`/api/projects/${slug}/members`, { body: { login: memberSel.value, role: roleSel.value } }); go(location.pathname, true); } catch (e) { showError(e); } } }, icon('plus', 14), 'Добавить'))),
    h('div.card.danger-zone', h('h3', 'Удаление'), h('p.muted', 'Проект и вся его история будут удалены с сервера. Копии на компьютерах сотрудников останутся.'),
      h('button.btn.danger', {
        onclick: async () => {
          const s = await prompt('Удалить проект навсегда', `Введите адрес проекта «${slug}», чтобы подтвердить`, '', 'Удалить');
          if (s == null) return;
          try { await api(`/api/projects/${slug}`, { method: 'DELETE', body: { confirm: s } }); toast('Проект удалён'); go('/projects'); } catch (e) { showError(e); }
        },
      }, icon('trash', 14), 'Удалить проект'))));
});

// ------------------------------------------------------- активность ----
route('/activity', async (p, q, tok) => {
  const [users, projects] = await Promise.all([api('/api/users'), api('/api/projects')]);
  if (!isCurrent(tok)) return;
  const params = {};
  if (q.user) params.user = q.user;
  if (q.project) params.project = q.project;
  if (q.kind) params.kind = q.kind;
  const sel = (name, opts, cur) => h('select.input.sm', { onchange: (e) => { const u = new URL(location.href); if (e.target.value) u.searchParams.set(name, e.target.value); else u.searchParams.delete(name); go(u.pathname + u.search); } }, opts.map(([v, l]) => h('option', { value: v, selected: v === (cur || '') }, l)));
  page(h('div.narrow-wide',
    h('div.page-head', h('h1', 'Активность')),
    h('div.toolbar',
      sel('user', [['', 'Все сотрудники'], ...users.users.map((u) => [u.login, u.name])], q.user),
      sel('project', [['', 'Все проекты'], ...projects.projects.map((x) => [x.slug, x.name])], q.project),
      sel('kind', [['', 'Все события'], ['push', 'Отправка версий'], ['merge,merge_request,merge_close', 'Слияния'], ['branch_create,branch_delete', 'Ветки'], ['comment', 'Комментарии'], ['project_create,project_import,project_update,member_add,member_remove', 'Проекты'], ...(isAdmin() ? [['download', 'Скачивания'], ['client_login,user_add,user_join,user_disable', 'Учётные записи']] : [])], q.kind)),
    feed(params)));
});

// ------------------------------------------------------------- люди ----
route('/people', async (p, q, tok) => {
  const r = await api('/api/users');
  if (!isCurrent(tok)) return;
  page(h('div',
    h('div.page-head', h('h1', 'Команда'), isAdmin() ? h('button.btn.sm', { onclick: () => addUserDialog() }, '+ сотрудник') : null),
    h('table.tbl', h('thead', h('tr', h('th', 'Ф. И. О.'), h('th', 'Логин'), h('th', 'Роль'), h('th', 'Сейчас / последняя работа'), h('th.num', 'Действий за 30 дн.'))),
      h('tbody', r.users.map((u) => h('tr.link', { onclick: (e) => { if (!e.target.closest('a')) go(`/u/${u.login}`); } },
        h('td', h('a', { href: `/u/${u.login}` }, u.name)), h('td.mono.small', u.login),
        h('td.small', u.role === 'admin' ? 'администратор' : 'сотрудник', u.invite_pending ? h('span.chip.warn', 'ждёт входа') : null),
        h('td.small', u.now ? h('span.now-line', h('span.pulse'), ' ', u.now.project_name, ' · ', h('span.ref-pill.small', u.now.branch)) : h('span.muted', u.last_activity ? ago(u.last_activity) : u.last_seen ? `заходил(а) ${ago(u.last_seen)}` : 'ещё не заходил(а)')),
        h('td.num.mono', u.activity_30d || '—')))))));
});

function heatmap(days) {
  const weeks = 53;
  const end = new Date(); end.setHours(0, 0, 0, 0);
  const start = new Date(end); start.setDate(start.getDate() - (weeks * 7 - 1) - ((end.getDay() + 6) % 7 === 6 ? 0 : 6 - ((end.getDay() + 6) % 7)));
  const max = Math.max(1, ...Object.values(days));
  const cells = [];
  let total = 0;
  for (let w = 0; w < weeks; w++) {
    const col = h('div.hm-col');
    for (let d = 0; d < 7; d++) {
      const dt = new Date(start); dt.setDate(start.getDate() + w * 7 + d);
      if (dt > end) { col.appendChild(h('i.hm-cell.empty')); continue; }
      const key = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
      const n = days[key] || 0;
      total += n;
      const lvl = n === 0 ? 0 : Math.min(4, Math.ceil((n / max) * 4));
      col.appendChild(h('i.hm-cell.l' + lvl, { title: `${dt.toLocaleDateString('ru-RU')}: ${n ? nplural(n, 'действие', 'действия', 'действий') : 'ничего'}` }));
    }
    cells.push(col);
  }
  return h('div.heatmap', h('div.hm-title', h('b', nplural(total, 'действие', 'действия', 'действий')), ' за год'), h('div.hm-grid', cells),
    h('div.hm-legend', 'меньше', [0, 1, 2, 3, 4].map((l) => h('i.hm-cell.l' + l)), 'больше'));
}

route('/u/:login', async ({ login }, q, tok) => {
  const r = await api(`/api/users/${login}`);
  if (!isCurrent(tok)) return;
  const u = r.user;
  page(h('div.profile',
    h('aside.profile-side', avatar({ ...u, login: null }, 120), h('h1', u.name), h('div.muted', u.login), u.role === 'admin' ? h('span.chip', 'администратор') : null,
      u.email ? h('div.small', u.email) : null, h('div.muted.small', r.last_seen ? `Был(а) на сайте ${ago(r.last_seen)}` : ''),
      isAdmin() && u.login !== me().login ? h('button.btn.sm.block', { onclick: () => editUserDialog(u) }, icon('settings', 14), 'Управлять') : null,
      r.projects.length ? h('div.profile-projects', h('h3', 'Проекты'), r.projects.map((x) => h('a.side-project', { href: `/p/${x.slug}` }, h('span.proj-ic', x.name.slice(0, 1).toUpperCase()), h('span.grow', x.name), h('small.muted', x.n)))) : null),
    h('section.grow', h('div.card', heatmap(r.calendar)), h('h2', 'Что делал(а)'), feed({ user: login }))));
});

// ---------------------------------------------------- мои настройки ----
route('/settings', async (p, q, tok) => {
  const u = me();
  const tokens = await api('/api/me/tokens');
  if (!isCurrent(tok)) return;
  const name = h('input.input', { value: u.name });
  const email = h('input.input', { value: u.email || '' });
  const old = h('input.input', { type: 'password', autocomplete: 'current-password' });
  const pw = h('input.input', { type: 'password', autocomplete: 'new-password' });
  const save = h('button.btn.primary', { onclick: async () => { try { const r = await busy(save, api('/api/me', { method: 'PATCH', body: { name: name.value, email: email.value } })); state.meta.user = r.user; toast('Сохранено'); } catch (e) { showError(e); } } }, 'Сохранить');
  const savePw = h('button.btn', { onclick: async () => { try { await busy(savePw, api('/api/me', { method: 'PATCH', body: { old_password: old.value, password: pw.value } })); old.value = pw.value = ''; toast('Пароль изменён'); } catch (e) { showError(e); } } }, 'Сменить пароль');
  page(h('div.narrow',
    h('h1', 'Настройки'),
    h('div.card.form', h('h3', 'Профиль'), field('Имя', name), field('Почта', email, 'По почте версии из программы связываются с вами'), h('div.right', save)),
    h('div.card.form', h('h3', 'Пароль'), field('Текущий пароль', old), field('Новый пароль', pw, 'Не короче 8 символов'), h('div.right', savePw)),
    h('div.card', h('h3', 'Компьютеры с программой cadv'),
      tokens.tokens.length ? tokens.tokens.map((t) => h('div.member-row', icon('monitor', 18), h('div.grow', h('b', t.name || 'компьютер'), h('div.muted.small', `вход ${ago(t.created)}`, t.last_used ? ` · активен ${ago(t.last_used)}` : '')),
        h('button.btn.sm.danger.ghost', { onclick: async () => { await api(`/api/me/tokens/${t.id}`, { method: 'DELETE' }); go('/settings', true); } }, 'Отключить'))) : h('p.muted', 'Пока ни одного'),
      h('div.section-title', 'Установить на ещё один компьютер'), installBlock())));
});

// ------------------------------------------------------- администрирование ----
function addUserDialog() {
  const name = h('input.input', { placeholder: 'Иван Петров' });
  const login = h('input.input', { placeholder: 'ivan' });
  const email = h('input.input', { type: 'email', placeholder: 'ivan@company.ru' });
  const role = h('select.input', h('option', { value: 'member' }, 'Сотрудник'), h('option', { value: 'admin' }, 'Администратор'));
  name.addEventListener('input', () => { if (!login.dataset.touched) login.value = translit(name.value.split(' ')[0]) + (name.value.split(' ')[1] ? '.' + translit(name.value.split(' ')[1]).slice(0, 1) : ''); });
  login.addEventListener('input', () => { login.dataset.touched = '1'; });
  const err = h('div.form-error');
  const body = h('div.form', field('Имя и фамилия', name), h('div.grid2', field('Логин', login), field('Почта', email, 'необязательно')), field('Роль', role, 'Администратор добавляет людей и видит журнал'), err);
  const btn = h('button.btn.primary', {
    onclick: async () => {
      try {
        const r = await busy(btn, api('/api/users', { body: { name: name.value, login: login.value, email: email.value, role: role.value } }));
        clear(body, h('div.invite-done', icon('check', 32), h('h3', `${r.user.name} добавлен(а)`), h('p', 'Отправьте эту ссылку — по ней сотрудник задаст пароль (ссылка действует 7 дней):'), copyBox(r.invite_url, { big: true, msg: 'Ссылка скопирована' }),
          h('p.muted.small', 'Потом ему же: установить программу на компьютер командой с главной страницы.')));
        btn.remove();
        if (location.pathname.startsWith('/admin') || location.pathname === '/people') setTimeout(() => go(location.pathname + location.search, true), 100);
      } catch (e) { err.textContent = e.message; }
    },
  }, 'Добавить и получить ссылку');
  modal('Новый сотрудник', body, [btn]);
}

function editUserDialog(u) {
  const role = h('select.input', h('option', { value: 'member', selected: u.role !== 'admin' }, 'Сотрудник'), h('option', { value: 'admin', selected: u.role === 'admin' }, 'Администратор'));
  const out = h('div');
  const m = modal(`${u.name}`, h('div.form', field('Роль', role), out,
    h('div.row-gap',
      h('button.btn', { onclick: async () => { const r = await api(`/api/users/${u.login}`, { method: 'PATCH', body: { reset: true } }); clear(out, h('p', 'Новая ссылка для входа (старый пароль перестанет действовать, когда человек задаст новый):'), copyBox(r.invite_url, { big: true })); } }, icon('lock', 14), 'Ссылка для сброса пароля'),
      h('button.btn' + (u.disabled ? '' : '.danger.ghost'), { onclick: async () => { await api(`/api/users/${u.login}`, { method: 'PATCH', body: { disabled: !u.disabled } }); m.close(); toast(u.disabled ? 'Включён' : 'Отключён — вход закрыт'); go(location.pathname + location.search, true); } }, u.disabled ? 'Включить' : 'Отключить доступ'))),
  [h('button.btn.primary', { onclick: async () => { try { await api(`/api/users/${u.login}`, { method: 'PATCH', body: { role: role.value } }); m.close(); toast('Сохранено'); go(location.pathname + location.search, true); } catch (e) { showError(e); } } }, 'Сохранить')]);
}

route('/admin', async (p, q, tok) => {
  if (!isAdmin()) return go('/', true);
  const tab = q.tab || 'overview';
  const t = tabs([
    { id: 'overview', label: 'Обзор', icon: 'grid', href: '/admin' },
    { id: 'users', label: 'Сотрудники', icon: 'users', href: '/admin?tab=users' },
    { id: 'projects', label: 'Проекты', icon: 'folder', href: '/admin?tab=projects' },
    { id: 'log', label: 'Журнал', icon: 'activity', href: '/admin?tab=log' },
    { id: 'settings', label: 'Настройки', icon: 'settings', href: '/admin?tab=settings' },
  ], tab);
  let body;
  if (tab === 'overview') {
    const s = await api('/api/stats');
    if (!isCurrent(tok)) return;
    body = h('div',
      h('table.tbl.stat-line', h('thead', h('tr', ['Сотрудников', 'Проектов', 'Работали сегодня', 'Отправок за неделю', 'Хранилище', 'STEP и 3D'].map((t) => h('th', t)))),
        h('tbody', h('tr',
          h('td', h('a', { href: '/admin?tab=users' }, h('b', s.users))), h('td', h('a', { href: '/admin?tab=projects' }, h('b', s.projects))),
          h('td', h('a', { href: '/activity' }, h('b', s.active_today))), h('td', h('a', { href: '/activity?kind=push' }, h('b', s.pushes_week))),
          h('td', h('b', bytes(s.storage))), h('td', h('b', bytes(s.cache)))))),
      h('div.grid2.top',
        h('div.card', h('h3', 'Выгрузка моделей'), s.builds.length ? h('table.tbl.compact', h('thead', h('tr', h('th', 'Проект'), h('th', 'Версия'), h('th', 'Состояние'), h('th.num', 'Время, с'))),
          h('tbody', s.builds.map((b, i) => h('tr', i && s.builds[i - 1].slug === b.slug ? h('td.ditto', '»') : h('td', b.slug), h('td', h('a.mono', { href: `/p/${b.slug}/commit/${b.sha}` }, short(b.sha))),
            h('td', { title: b.error || '' }, h('span.build-dot.' + (b.status === 'done' ? 'ok' : b.status === 'failed' ? 'err' : 'busy')), ' ', { done: 'готово', failed: 'ошибка', building: 'строится', queued: 'в очереди' }[b.status]),
            h('td.num.mono', b.seconds ? Math.round(b.seconds) : '—'))))) : h('p.note', 'Пока не было')),
        h('div.card', h('h3', 'Действия'),
          h('table.tbl.plain.compact', h('tbody',
            h('tr', h('td', h('a', { href: '#', onclick: (e) => { e.preventDefault(); addUserDialog(); } }, 'Добавить сотрудника')), h('td.muted', 'ссылка-приглашение на 7 дней')),
            h('tr', h('td', h('a', { href: '/new' }, 'Создать проект')), h('td.muted', 'пустой, build123d или изделие cadv')),
            h('tr', h('td', h('a', { href: '#', onclick: (e) => { e.preventDefault(); installDialog(); } }, 'Команда установки')), h('td.muted', 'программа cadv для сотрудников')))))),
      h('p.fn', `cadv ${s.version}`));
  } else if (tab === 'users') {
    const r = await api('/api/users');
    if (!isCurrent(tok)) return;
    body = h('div',
      h('div.page-head', h('h2', nplural(r.users.length, 'сотрудник', 'сотрудника', 'сотрудников')), h('button.btn.primary', { onclick: () => addUserDialog() }, icon('plus', 14), 'Добавить')),
      h('div.card.flush', h('table.table', h('thead', h('tr', h('th', 'Сотрудник'), h('th', 'Роль'), h('th', 'Состояние'), h('th', 'Работа за 30 дней'), h('th', 'Последний вход'), h('th'))),
        h('tbody', r.users.map((u) => h('tr' + (u.disabled ? '.disabled' : ''),
          h('td', h('div.row-gap', avatar(u, 28), h('div', userName(u), h('div.muted.small', u.login, u.email ? ` · ${u.email}` : '')))),
          h('td', u.role === 'admin' ? h('span.chip.acc', 'администратор') : 'сотрудник'),
          h('td', u.disabled ? h('span.chip.del', 'отключён') : u.invite_pending ? h('span.chip.warn', 'ждёт входа по ссылке') : h('span.chip.add', 'активен')),
          h('td', u.activity_30d),
          h('td.muted', u.last_seen ? ago(u.last_seen) : '—'),
          h('td.right', u.login !== me().login ? h('button.btn.sm', { onclick: () => editUserDialog(u) }, 'Управлять') : h('span.muted.small', 'это вы'))))))));
  } else if (tab === 'projects') {
    const r = await api('/api/projects');
    if (!isCurrent(tok)) return;
    body = h('div',
      h('div.page-head', h('h2', nplural(r.projects.length, 'проект', 'проекта', 'проектов')), h('a.btn.primary', { href: '/new' }, icon('plus', 14), 'Новый проект')),
      h('div.card.flush', h('table.table', h('thead', h('tr', h('th', 'Проект'), h('th', 'Создан'), h('th', 'Последняя отправка'), h('th', 'Доступ'), h('th'))),
        h('tbody', r.projects.map((x) => h('tr',
          h('td', h('a.strong', { href: `/p/${x.slug}` }, x.name), h('div.muted.small.mono', x.slug)),
          h('td.muted', ago(x.created), x.created_by ? ` · ${x.created_by.name}` : ''),
          h('td.muted', x.last_push ? ago(x.last_push) : '—'),
          h('td', x.archived ? h('span.chip', 'архив') : x.open_write ? 'все пишут' : 'участники', x.protect_main ? h('span.chip', icon('lock', 11), 'защищён') : null),
          h('td.right', h('a.btn.sm', { href: `/p/${x.slug}/settings` }, 'Настройки'))))))));
  } else if (tab === 'log') {
    body = h('div', h('p.muted', 'Все события сервера, включая скачивания и входы с компьютеров.'), feed({ all: 1 }));
  } else {
    const s = await api('/api/settings');
    if (!isCurrent(tok)) return;
    const name = h('input.input', { value: s.name });
    const accent = h('input.input', { type: 'color', value: s.accent });
    const allow = h('input', { type: 'checkbox', checked: s.allow_create });
    const save = h('button.btn.primary', { onclick: async () => { try { const r = await busy(save, api('/api/settings', { method: 'PATCH', body: { name: name.value, accent: accent.value, allow_create: allow.checked } })); state.meta.company = r; applyAccent(r.accent); toast('Сохранено'); go('/admin?tab=settings', true); } catch (e) { showError(e); } } }, 'Сохранить');
    body = h('div.narrow', h('div.card.form', field('Название компании', name), field('Фирменный цвет', accent), h('label.check', allow, h('div', h('b', 'Сотрудники могут создавать проекты'), h('div.muted.small', 'Иначе — только администраторы'))), h('div.right', save)),
      h('div.card', h('h3', 'Сервер'), h('p.muted.small', 'Адрес: ', state.meta.url), h('p.muted.small', 'Обновление сервера: на сервере в папке cadv выполните ', h('code', 'docker compose pull && docker compose up -d'), '. Данные (проекты, пользователи) хранятся в томе cadv-data и не теряются.')));
  }
  page(h('div', h('div.page-head', h('h1', 'Управление сервером')), t, h('div.tab-body', body)));
});

export function applyAccent(c) {
  if (!c) return;
  document.documentElement.style.setProperty('--acc-brand', c);
}

export function startServer() {
  setShell(shell);
  applyAccent(state.meta.company.accent);
  document.title = `${state.meta.company.name} · cadv`;
}
