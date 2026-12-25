// cadv — общие утилиты интерфейса: элементы, запросы, маршруты, всплывающие окна.

export const state = { meta: null, mode: 'server' };

// ---------------------------------------------------------------- DOM ----
export function h(tag, attrs, ...children) {
  const [name, ...cls] = tag.split('.');
  const el = name === 'svg' || name === 'path' ? document.createElementNS('http://www.w3.org/2000/svg', name) : document.createElement(name || 'div');
  if (cls.length) el.className = cls.join(' ');
  if (attrs != null && attrs !== false && (typeof attrs !== 'object' || attrs instanceof Node || Array.isArray(attrs))) { children.unshift(attrs); attrs = null; }
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'class') el.className += (el.className ? ' ' : '') + v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k === 'html') el.innerHTML = v;
    else if (k in el && !(el instanceof SVGElement) && k !== 'list' && k !== 'form') el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

export function clear(el, ...children) { el.replaceChildren(); append(el, children); return el; }

// ------------------------------------------------------------- icons ----
const P = {
  sun: 'M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4',
  moon: 'M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z',
  branch: 'M6 3v12M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 9a9 9 0 0 1-9 9',
  commit: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM3 12h6M15 12h6',
  merge: 'M18 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 9v12M6 9a9 9 0 0 0 9 9',
  pr: 'M18 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 9v12M13 6h3a2 2 0 0 1 2 2v7',
  history: 'M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2',
  folder: 'M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2z',
  file: 'M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6',
  cube: 'M21 16V8a2 2 0 0 0-1-1.7l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.7l7 4a2 2 0 0 0 2 0l7-4a2 2 0 0 0 1-1.7zM3.3 7 12 12l8.7-5M12 22V12',
  users: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8',
  user: 'M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z',
  settings: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z',
  download: 'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3',
  upload: 'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12',
  sync: 'M21 12a9 9 0 0 1-15 6.7L3 16M3 12a9 9 0 0 1 15-6.7L21 8M21 3v5h-5M3 21v-5h5',
  plus: 'M12 5v14M5 12h14',
  check: 'M20 6 9 17l-5-5',
  x: 'M18 6 6 18M6 6l12 12',
  down: 'm6 9 6 6 6-6',
  right: 'm9 18 6-6-6-6',
  more: 'M12 13a1 1 0 1 0 0-2 1 1 0 0 0 0 2zM19 13a1 1 0 1 0 0-2 1 1 0 0 0 0 2zM5 13a1 1 0 1 0 0-2 1 1 0 0 0 0 2z',
  search: 'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3',
  external: 'M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6M15 3h6v6M10 14 21 3',
  copy: 'M20 9h-9a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2v-9a2 2 0 0 0-2-2zM5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1',
  trash: 'M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2',
  edit: 'M12 20h9M16.5 3.5a2.1 2.1 0 1 1 3 3L7 19l-4 1 1-4z',
  eye: 'M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z',
  home: 'M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM9 22V12h6v10',
  activity: 'M22 12h-4l-3 9L9 3l-3 9H2',
  shield: 'M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z',
  layers: 'm12 2 10 5-10 5L2 7zM2 17l10 5 10-5M2 12l10 5 10-5',
  clock: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 6v6l4 2',
  undo: 'M3 7v6h6M21 17a9 9 0 0 0-15-6.7L3 13',
  save: 'M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2zM17 21v-8H7v8M7 3v5h8',
  alert: 'M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0zM12 9v4M12 17h.01',
  lock: 'M19 11H5a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7a2 2 0 0 0-2-2zM7 11V7a5 5 0 0 1 10 0v4',
  logout: 'M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9',
  monitor: 'M20 3H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2zM8 21h8M12 17v4',
  maximize: 'M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3',
  target: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 18a6 6 0 1 0 0-12 6 6 0 0 0 0 12zM12 14a2 2 0 1 0 0-4 2 2 0 0 0 0 4z',
  tag: 'M20.6 13.4 13.4 20.6a2 2 0 0 1-2.8 0L2 12V2h10l8.6 8.6a2 2 0 0 1 0 2.8zM7 7h.01',
  zap: 'M13 2 3 14h9l-1 8 10-12h-9z',
  terminal: 'M4 17l6-6-6-6M12 19h8',
  chat: 'M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z',
  box: 'M21 8 12 3 3 8v8l9 5 9-5zM3 8l9 5 9-5M12 13v8',
  grid: 'M3 3h7v7H3zM14 3h7v7h-7zM14 14h7v7h-7zM3 14h7v7H3z',
  star: 'm12 2 3.1 6.3 6.9 1-5 4.9 1.2 6.8-6.2-3.2-6.2 3.2L7 14.2 2 9.3l6.9-1z',
};
export function icon(name, size = 16, cls = '') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', size); svg.setAttribute('height', size);
  svg.setAttribute('class', 'ic ' + cls);
  svg.setAttribute('fill', 'none'); svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '2'); svg.setAttribute('stroke-linecap', 'round'); svg.setAttribute('stroke-linejoin', 'round');
  const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  p.setAttribute('d', P[name] || P.file);
  svg.appendChild(p);
  return svg;
}

// -------------------------------------------------------------- API ----
export class ApiError extends Error { constructor(msg, status, data) { super(msg); this.status = status; this.data = data; } }

export async function api(path, opts = {}) {
  const init = { method: opts.method || (opts.body !== undefined ? 'POST' : 'GET'), headers: { 'X-Cadv': '1' }, credentials: 'same-origin' };
  if (opts.body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.body); }
  let r;
  try { r = await fetch(path, init); } catch (e) { throw new ApiError('Нет связи с ' + (state.mode === 'local' ? 'программой cadv' : 'сервером'), 0); }
  let data = null;
  const ct = r.headers.get('content-type') || '';
  if (ct.includes('json')) data = await r.json(); else data = await r.text();
  if (!r.ok) {
    if (r.status === 401 && state.mode === 'server' && !opts.noRedirect) { go('/login?next=' + encodeURIComponent(location.pathname + location.search)); }
    throw new ApiError((data && data.error) || `Ошибка ${r.status}`, r.status, data);
  }
  return data;
}

// ------------------------------------------------------------- routing ----
const routes = [];
let current = null;
export function route(pattern, handler) {
  const keys = [];
  const re = new RegExp('^' + pattern.replace(/:(\w+)(\*)?/g, (_, k, star) => { keys.push(k); return star ? '(.+)' : '([^/]+)'; }) + '/?$');
  routes.push({ re, keys, handler });
}
export function go(url, replace = false) {
  if (replace) history.replaceState({}, '', url); else history.pushState({}, '', url);
  render();
}
export function setQuery(params, replace = true) {
  const u = new URL(location.href);
  for (const [k, v] of Object.entries(params)) { if (v == null || v === '') u.searchParams.delete(k); else u.searchParams.set(k, v); }
  if (replace) history.replaceState({}, '', u); else history.pushState({}, '', u);
}
export const query = () => Object.fromEntries(new URL(location.href).searchParams);

export async function render() {
  const path = decodeURI(location.pathname);
  for (const r of routes) {
    const m = path.match(r.re);
    if (!m) continue;
    const params = Object.fromEntries(r.keys.map((k, i) => [k, decodeURIComponent(m[i + 1])]));
    const token = current = {};
    closePopovers();
    try {
      await r.handler(params, query(), token);
    } catch (e) {
      if (token !== current) return;
      console.error(e);
      if (e.status === 401 && state.mode === 'server') return;
      page(h('div.empty-state', icon('alert', 40), h('h2', 'Не получилось открыть страницу'), h('p.muted', e.message), h('a.btn', { href: '/' }, 'На главную')));
    }
    return;
  }
  page(h('div.empty-state', h('h2', 'Страница не найдена'), h('a.btn', { href: '/' }, 'На главную')));
}
export const isCurrent = (token) => token === current;

document.addEventListener('click', (e) => {
  const a = e.target.closest('a[href]');
  if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || a.target || a.hasAttribute('download')) return;
  const href = a.getAttribute('href');
  if (!href.startsWith('/') || href.startsWith('/api/') || href.startsWith('/git/') || href.startsWith('/static/') || href.startsWith('/install')) return;
  e.preventDefault();
  go(href);
});
window.addEventListener('popstate', render);

// ----------------------------------------------------------- shell ----
let shellBuilder = null;
export function setShell(fn) { shellBuilder = fn; }
export function page(content, opts = {}) {
  const root = document.getElementById('app');
  if (opts.bare || !shellBuilder) { clear(root, content); return content; }
  clear(root, shellBuilder(content, opts));
  window.scrollTo(0, 0);
  return content;
}

// ------------------------------------------------------- formatting ----
const MONTHS = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
export function ago(ts) {
  if (!ts) return '—';
  const d = Date.now() / 1000 - ts;
  if (d < 45) return 'только что';
  if (d < 3600) return `${Math.round(d / 60)} мин назад`;
  if (d < 86400) return `${Math.round(d / 3600)} ч назад`;
  if (d < 86400 * 2) return 'вчера';
  if (d < 86400 * 7) return `${Math.round(d / 86400)} ${plural(Math.round(d / 86400), 'день', 'дня', 'дней')} назад`;
  return dateStr(ts);
}
export function dateStr(ts, withTime = false) {
  const d = new Date(ts * 1000);
  const now = new Date();
  let s = `${d.getDate()} ${MONTHS[d.getMonth()]}`;
  if (d.getFullYear() !== now.getFullYear()) s += ` ${d.getFullYear()}`;
  if (withTime) s += `, ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  return s;
}
export function fullDate(ts) { return new Date(ts * 1000).toLocaleString('ru-RU'); }
export function time(ts) { return h('time', { title: fullDate(ts) }, ago(ts)); }
export function plural(n, one, few, many) {
  const m10 = n % 10, m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 10 || m100 >= 20)) return few;
  return many;
}
export const nplural = (n, one, few, many) => `${n} ${plural(n, one, few, many)}`;
export function bytes(n) {
  if (n == null) return '';
  if (n < 1024) return `${n} Б`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} КБ`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} МБ`;
  return `${(n / 1024 ** 3).toFixed(2)} ГБ`;
}
export const short = (sha) => (sha || '').slice(0, 7);
export function initials(name) {
  const parts = (name || '?').trim().split(/\s+/);
  return ((parts[0] || '?')[0] + (parts[1] ? parts[1][0] : (parts[0][1] || ''))).toUpperCase();
}
const COLORS = ['#1d1a15', '#a8231b', '#24407a', '#9a6a12', '#2e5a34', '#6b3a5e'];
export function colorFor(s) { let x = 0; for (const c of s || '') x = (x * 31 + c.charCodeAt(0)) >>> 0; return COLORS[x % COLORS.length]; }
export function avatar(user, size = 24, fallbackName) {
  const name = user ? user.name : fallbackName || '?';
  const color = (user && user.color) || colorFor(name);
  const el = h('span.avatar', { title: name, style: { width: size + 'px', height: size + 'px', background: color, fontSize: Math.round(size * 0.42) + 'px' } }, initials(name));
  if (user && user.login && state.mode === 'server') return h('a.avatar-link', { href: `/u/${user.login}` }, el);
  return el;
}
// «Иван Петров» → «И. Петров»: в таблицах и журнале фамилия с инициалом, полное имя — во всплывающей подсказке
/** Пометка версии, которую сделала LLM (метка Cadv-Agent в git). */
export function agentChip(c) {
  return c && c.agent ? h('span.chip.agent', { title: `Правку сделал ${c.agent} по просьбе автора` }, c.agent) : null;
}

export function shortName(name) {
  const p = (name || '').trim().split(/\s+/);
  return p.length >= 2 ? `${p[0][0]}. ${p.slice(1).join(' ')}` : (name || '');
}
export function userShort(user, fallback) {
  const n = user ? user.name : fallback || '—';
  if (user && user.login && state.mode === 'server') return h('a.user-link', { href: `/u/${user.login}`, title: n }, shortName(n));
  return h('span.user-link', { title: n }, shortName(n));
}
export function userName(user, fallback) {
  if (user && user.login && state.mode === 'server') return h('a.user-link', { href: `/u/${user.login}` }, user.name);
  return h('span.user-link', user ? user.name : fallback || '—');
}
export function translit(s) {
  const map = { а: 'a', б: 'b', в: 'v', г: 'g', д: 'd', е: 'e', ё: 'e', ж: 'zh', з: 'z', и: 'i', й: 'y', к: 'k', л: 'l', м: 'm', н: 'n', о: 'o', п: 'p', р: 'r', с: 's', т: 't', у: 'u', ф: 'f', х: 'h', ц: 'c', ч: 'ch', ш: 'sh', щ: 'sch', ъ: '', ы: 'y', ь: '', э: 'e', ю: 'yu', я: 'ya' };
  return (s || '').toLowerCase().split('').map((c) => (c in map ? map[c] : c)).join('').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);
}

// ---------------------------------------------------------- feedback ----
export function toast(msg, kind = 'ok', ms = 3800) {
  let box = document.getElementById('toasts');
  if (!box) { box = h('div#toasts.toasts'); box.id = 'toasts'; document.body.appendChild(box); }
  const t = h('div.toast.' + kind, icon(kind === 'error' ? 'alert' : kind === 'info' ? 'clock' : 'check', 16), h('span', msg));
  box.appendChild(t);
  setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 300); }, ms);
}
export function showError(e) { toast(e.message || String(e), 'error', 6000); }

export function modal(title, body, actions = [], opts = {}) {
  const close = () => { ov.remove(); document.removeEventListener('keydown', onKey); if (opts.onClose) opts.onClose(); };
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  const box = h('div.modal' + (opts.wide ? '.wide' : '') + (opts.full ? '.full' : ''),
    h('div.modal-head', h('h3', title), h('button.icon-btn', { onclick: close, title: 'Закрыть' }, icon('x', 18))),
    h('div.modal-body', body),
    actions.length ? h('div.modal-foot', actions) : null);
  const ov = h('div.overlay', { onmousedown: (e) => { if (e.target === ov) close(); } }, box);
  document.body.appendChild(ov);
  document.addEventListener('keydown', onKey);
  setTimeout(() => { const f = box.querySelector('input:not([type=checkbox]),textarea,select'); if (f) f.focus(); }, 30);
  return { close, box };
}

export function confirmDialog(title, text, okLabel = 'Да', danger = false) {
  return new Promise((resolve) => {
    let done = false;
    const m = modal(title, h('p', text), [
      h('button.btn', { onclick: () => { done = true; m.close(); resolve(false); } }, 'Отмена'),
      h('button.btn.' + (danger ? 'danger' : 'primary'), { onclick: () => { done = true; m.close(); resolve(true); } }, okLabel),
    ], { onClose: () => { if (!done) resolve(false); } });
  });
}

export function prompt(title, label, value = '', okLabel = 'OK', hint = '') {
  return new Promise((resolve) => {
    let done = false;
    const inp = h('input.input', { value });
    const submit = () => { done = true; m.close(); resolve(inp.value.trim()); };
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') submit(); });
    const m = modal(title, h('label.field', h('span', label), inp, hint ? h('small.muted', hint) : null), [
      h('button.btn', { onclick: () => { done = true; m.close(); resolve(null); } }, 'Отмена'),
      h('button.btn.primary', { onclick: submit }, okLabel),
    ], { onClose: () => { if (!done) resolve(null); } });
  });
}

// Всплывающее меню у кнопки: items = [{label, icon, onclick, danger, hint}] | 'sep' | {header}
export function menu(anchor, items, opts = {}) {
  closePopovers();
  const el = h('div.popover.menu', items.filter(Boolean).map((it) => {
    if (it === 'sep') return h('div.menu-sep');
    if (it.header) return h('div.menu-header', it.header);
    if (it.node) return it.node;
    return h('button.menu-item' + (it.danger ? '.danger' : '') + (it.disabled ? '.disabled' : ''), {
      onclick: (e) => { e.stopPropagation(); if (it.disabled) return; closePopovers(); it.onclick && it.onclick(); },
      title: it.title || '',
    }, it.icon ? icon(it.icon, 15) : h('span.ic-space'), h('span.menu-label', it.label, it.hint ? h('small', it.hint) : null), it.right ? h('span.menu-right', it.right) : null);
  }));
  return popover(anchor, el, opts);
}

export function popover(anchor, el, opts = {}) {
  closePopovers();
  document.body.appendChild(el);
  const r = anchor.getBoundingClientRect();
  const w = el.offsetWidth, hh = el.offsetHeight;
  let left = opts.alignRight ? r.right - w : r.left;
  left = Math.max(8, Math.min(left, window.innerWidth - w - 8));
  let top = r.bottom + 6;
  if (top + hh > window.innerHeight - 8 && r.top - hh - 6 > 8) top = r.top - hh - 6;
  el.style.left = left + window.scrollX + 'px';
  el.style.top = top + window.scrollY + 'px';
  setTimeout(() => document.addEventListener('mousedown', outside), 0);
  function outside(e) { if (!el.contains(e.target) && !anchor.contains(e.target)) closePopovers(); }
  el._cleanup = () => document.removeEventListener('mousedown', outside);
  return el;
}
export function closePopovers() { document.querySelectorAll('.popover').forEach((p) => { p._cleanup && p._cleanup(); p.remove(); }); }
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closePopovers(); });

export function contextAt(x, y, items) {
  const fake = { getBoundingClientRect: () => ({ left: x, right: x, top: y, bottom: y }), contains: () => false };
  return menu(fake, items);
}

export async function copy(text, msg = 'Скопировано') {
  try { await navigator.clipboard.writeText(text); }
  catch { const t = h('textarea', { value: text }); document.body.appendChild(t); t.select(); document.execCommand('copy'); t.remove(); }
  toast(msg);
}

export function copyBox(text, opts = {}) {
  return h('div.copybox' + (opts.big ? '.big' : ''), h('code', text), h('button.icon-btn', { title: 'Скопировать', onclick: () => copy(text, opts.msg) }, icon('copy', 15)));
}

export function busy(btn, promise) {
  btn.disabled = true; btn.classList.add('loading');
  return Promise.resolve(promise).finally(() => { btn.disabled = false; btn.classList.remove('loading'); });
}

export function spinner(text = 'Загрузка…') { return h('div.loading-row', h('span.spin'), text); }

export function tabs(items, active) {
  return h('nav.tabs', items.filter(Boolean).map((t) => h('a.tab' + (t.id === active ? '.active' : ''), { href: t.href, onclick: t.onclick }, t.icon ? icon(t.icon, 16) : null, t.label, t.count != null && t.count !== '' ? h('span.count', t.count) : null)));
}

export function seg(options, value, onchange) {
  const el = h('div.seg');
  for (const o of options) {
    el.appendChild(h('button' + (o.value === value ? '.on' : ''), { onclick: (e) => { el.querySelectorAll('button').forEach((b) => b.classList.remove('on')); e.currentTarget.classList.add('on'); onchange(o.value); } }, o.icon ? icon(o.icon, 14) : null, o.label));
  }
  return el;
}

export function debounce(fn, ms = 200) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

export function markdown(src) {
  // Небольшой и безопасный Markdown: заголовки, списки, код, ссылки, жирный/курсив, таблицы
  const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const inline = (s) => esc(s)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
    .replace(/(^|\W)\*([^*]+)\*(?=\W|$)/g, '$1<i>$2</i>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+|\/[^)\s]*)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  const lines = (src || '').split('\n');
  let out = '', i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (l.startsWith('```')) { let code = ''; i++; while (i < lines.length && !lines[i].startsWith('```')) code += lines[i++] + '\n'; i++; out += `<pre><code>${esc(code)}</code></pre>`; continue; }
    const hm = l.match(/^(#{1,4})\s+(.*)/);
    if (hm) { out += `<h${hm[1].length + 1}>${inline(hm[2])}</h${hm[1].length + 1}>`; i++; continue; }
    if (/^\s*[-*]\s+/.test(l)) { out += '<ul>'; while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) out += `<li>${inline(lines[i++].replace(/^\s*[-*]\s+/, ''))}</li>`; out += '</ul>'; continue; }
    if (/^\s*\d+\.\s+/.test(l)) { out += '<ol>'; while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) out += `<li>${inline(lines[i++].replace(/^\s*\d+\.\s+/, ''))}</li>`; out += '</ol>'; continue; }
    if (l.startsWith('|') && i + 1 < lines.length && /^\|[\s:|-]+\|$/.test(lines[i + 1].trim())) {
      const row = (r) => r.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
      out += '<table><thead><tr>' + row(l).map((c) => `<th>${inline(c)}</th>`).join('') + '</tr></thead><tbody>'; i += 2;
      while (i < lines.length && lines[i].startsWith('|')) out += '<tr>' + row(lines[i++]).map((c) => `<td>${inline(c)}</td>`).join('') + '</tr>';
      out += '</tbody></table>'; continue;
    }
    if (l.startsWith('>')) { out += `<blockquote>${inline(l.replace(/^>\s?/, ''))}</blockquote>`; i++; continue; }
    if (!l.trim()) { i++; continue; }
    let para = l; i++;
    while (i < lines.length && lines[i].trim() && !/^(#|```|\s*[-*]\s|\s*\d+\.\s|\||>)/.test(lines[i])) para += ' ' + lines[i++];
    out += `<p>${inline(para)}</p>`;
  }
  return h('div.markdown', { html: out });
}

export const EVENT_KIND = {
  push: 'отправил(а) версии', branch_create: 'создал(а) ветку', branch_delete: 'удалил(а) ветку', merge: 'слил(а)',
  merge_request: 'открыл(а) запрос на слияние', merge_close: 'закрыл(а) запрос', merge_reopen: 'переоткрыл(а) запрос',
  comment: 'прокомментировал(а)', project_create: 'создал(а) проект', project_import: 'перенёс(ла) проект',
  project_update: 'изменил(а) настройки проекта', project_delete: 'удалил(а) проект', member_add: 'добавил(а) в проект',
  member_remove: 'убрал(а) из проекта', user_add: 'добавил(а) сотрудника', user_join: 'присоединился(лась) к команде',
  user_disable: 'отключил(а) сотрудника', user_enable: 'включил(а) сотрудника', server_setup: 'запустил(а) сервер',
  download: 'скачал(а)', client_login: 'вошёл(ла) с компьютера', tag: 'отметил(а) версию', settings: 'изменил(а) настройки сервера',
};

// ------------------------------------------------------------- тема ----
// Светлая или тёмная. Без выбора — как в системе; выбор хранится в браузере (localStorage cadv-theme).
const sysDark = () => window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
export function isDark() {
  const t = document.documentElement.dataset.theme;
  return t ? t === 'dark' : sysDark();
}
export function setTheme(t) {
  if (t === 'auto' || (t === 'dark') === sysDark()) { delete document.documentElement.dataset.theme; localStorage.removeItem('cadv-theme'); }
  else { document.documentElement.dataset.theme = t; localStorage.setItem('cadv-theme', t); }
  window.dispatchEvent(new Event('cadv-theme'));
}
export function themeButton() {
  const b = h('button.icon-btn.theme-btn');
  const draw = () => { b.title = isDark() ? 'Светлая тема' : 'Тёмная тема'; clear(b, icon(isDark() ? 'sun' : 'moon', 16)); };
  b.addEventListener('click', () => { setTheme(isDark() ? 'light' : 'dark'); draw(); });
  window.addEventListener('cadv-theme', draw);
  draw();
  return b;
}
