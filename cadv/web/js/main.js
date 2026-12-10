// Точка входа: сайт компании или программа на компьютере — по ответу /api/meta.
import { api, render, state, h, page } from './core.js';

async function boot() {
  let meta;
  try {
    meta = await api('/api/meta');
  } catch (e) {
    page(h('div.empty-state', h('h2', 'cadv недоступен'), h('p.muted', e.message)), { bare: true });
    return;
  }
  state.meta = meta;
  state.mode = meta.mode;
  document.body.classList.add('mode-' + meta.mode);
  if (meta.mode === 'local') {
    const { startLocal } = await import('./local.js');
    startLocal();
  } else {
    const { startServer } = await import('./server.js');
    startServer();
    const p = location.pathname;
    if (meta.setup_needed && p !== '/setup') { history.replaceState({}, '', '/setup'); }
    else if (!meta.user && !p.startsWith('/login') && !p.startsWith('/invite/') && p !== '/setup') {
      history.replaceState({}, '', '/login' + (p !== '/' ? '?next=' + encodeURIComponent(p + location.search) : ''));
    }
  }
  render();
}
boot();
