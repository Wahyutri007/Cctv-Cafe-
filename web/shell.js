'use strict';
(() => {
  const navigation = document.querySelector('#workspace-navigation');
  const mobileToggle = document.querySelector('#toggle-navigation');
  const modules = new Map();
  const posRoutes = new Set(['kasir', 'pesanan', 'menu', 'keranjang']);
  function routeName() {
    return location.hash.slice(1) || (new URL(location.href).searchParams.get('view') === 'pos' ? 'kasir' : 'pantauan');
  }
  function expand(group, expanded) {
    group.querySelector('button').setAttribute('aria-expanded', String(expanded));
    group.querySelector('.nav-submenu').hidden = !expanded;
  }
  document.querySelectorAll('.nav-group').forEach(group => {
    group.querySelector('button').addEventListener('click', () => expand(group, group.querySelector('.nav-submenu').hidden));
  });
  mobileToggle.addEventListener('click', () => {
    const opened = navigation.classList.toggle('mobile-open');
    mobileToggle.setAttribute('aria-expanded', String(opened));
  });
  navigation.addEventListener('click', event => {
    if (!event.target.closest('a')) return;
    if (navigation.classList.contains('mobile-open')) {
      navigation.classList.remove('mobile-open'); mobileToggle.setAttribute('aria-expanded', 'false');
      document.querySelector('#main').focus({preventScroll: true});
    }
  });
  async function mount(kind) {
    if (modules.has(kind)) return modules.get(kind);
    const host = document.querySelector(kind === 'pos' ? '#pos-host' : '#availability-host');
    const loading = (async () => {
      const response = await fetch(`/static/${kind === 'pos' ? 'pos' : 'display'}.html`, {cache: 'no-store'});
      if (!response.ok) throw new Error('Halaman belum bisa dimuat.');
      const source = new DOMParser().parseFromString(await response.text(), 'text/html');
      if (kind === 'pos') {
        const nodes = [...source.querySelector('main').children];
        host.replaceChildren(...nodes);
        for (const selector of ['#order-dialog', '#pos-toast']) document.body.append(source.querySelector(selector));
        const link = host.querySelector('.pos-header-actions a');
        link.href = '#ketersediaan'; link.removeAttribute('target'); link.removeAttribute('rel');
      } else {
        host.replaceChildren(source.querySelector('.display-header'), ...source.querySelector('main').children, source.querySelector('footer'));
      }
      await import(`/static/${kind === 'pos' ? 'pos' : 'display'}.js?v=unified-20261211`);
      host.dataset.loaded = 'true';
    })().catch(error => {
      modules.delete(kind);
      const note = document.createElement('p'); note.className = 'inline-error'; note.textContent = `${error.message} Coba muat kembali.`;
      const retry = document.createElement('button'); retry.type = 'button'; retry.className = 'button secondary'; retry.textContent = 'Coba lagi';
      retry.addEventListener('click', () => location.reload()); host.replaceChildren(note, retry);
    });
    modules.set(kind, loading);
    return loading;
  }
  function sync() {
    const route = routeName(), active = posRoutes.has(route) ? 'pos' : 'cctv';
    document.querySelectorAll('.nav-group').forEach(group => {
      const selected = group.dataset.navGroup === active;
      group.classList.toggle('current', selected); expand(group, selected);
    });
    if (active === 'pos') mount('pos');
    else if (route === 'ketersediaan') mount('availability');
  }
  window.addEventListener('hashchange', sync);
  sync();
})();
