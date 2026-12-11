'use strict';
const $ = selector => document.querySelector(selector);
const shellHost = document.querySelector('#pos-host');
const visible = () => !document.hidden && (!shellHost || !shellHost.hidden);
const tableLabels = {ready: 'Siap digunakan', occupied: 'Terisi', away: 'Ditinggal sebentar', dirty: 'Perlu dibersihkan', unknown: 'Belum dapat dipastikan'};
const money = value => new Intl.NumberFormat('id-ID', {style: 'currency', currency: 'IDR', maximumFractionDigits: 0}).format(value);
const dateText = value => new Intl.DateTimeFormat('id-ID', {timeZone: 'Asia/Jakarta', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'}).format(new Date(value));
const state = {products: [], tables: [], allTables: [], cart: new Map(), category: '', page: 1, pages: 1,
  tableUpdated: 0, connected: true, busy: false, order: null, pending: null, tablesBusy: false};
let toastTimer, catalogSignature = '', manageSignature = '', ordersSignature = '', tableSignature = '', previewSignature = '', productSaving = false;

function element(tag, className = '', text = '') {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text) item.textContent = text;
  return item;
}
function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'icon'); svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(svg.namespaceURI, 'use'); use.setAttribute('href', `#i-${name}`);
  svg.append(use); return svg;
}
function message(selector, text = '') { $(selector).textContent = text; $(selector).hidden = !text; }
function focusedKey(...containers) {
  return containers.some(container => container.contains(document.activeElement)) ? document.activeElement.dataset.focusKey : null;
}
function restoreFocus(key, containers, fallback) {
  if (!key) return;
  const replacement = containers.flatMap(container => [...container.querySelectorAll('[data-focus-key]')])
    .find(control => control.dataset.focusKey === key);
  (replacement || fallback).focus({preventScroll: true});
}
function toast(text) {
  clearTimeout(toastTimer); message('#pos-toast', text);
  toastTimer = setTimeout(() => message('#pos-toast'), 5000);
}
async function api(path, method = 'GET', body) {
  const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch(path, {method, signal: controller.signal,
      headers: body === undefined ? {} : {'Content-Type': 'application/json'}, body: body === undefined ? undefined : JSON.stringify(body)});
    const data = await response.json();
    if (!response.ok) {
      const error = new Error(typeof data.detail === 'string' ? data.detail : 'Periksa kembali isian formulir.');
      error.status = response.status; throw error;
    }
    return data;
  } catch (error) {
    if (!error.status) error.message = 'Koneksi belum berhasil. Periksa server lalu coba kembali.';
    throw error;
  } finally { clearTimeout(timeout); }
}
function productFor(id) { return state.products.find(item => item.id === Number(id)); }
function total() {
  return [...state.cart].reduce((sum, [id, quantity]) => sum + (productFor(id)?.price || 0) * quantity, 0);
}
function persist() {
  try {
    localStorage.setItem('cafe-pos-draft', JSON.stringify({cart: [...state.cart], service: service(), table: $('#table-select').value,
      customer: $('#customer-name').value, note: $('#order-note').value, pending: state.pending}));
  } catch { /* Penyimpanan server tetap menjadi sumber data transaksi. */ }
}
function restore() {
  try {
    const saved = JSON.parse(localStorage.getItem('cafe-pos-draft') || '{}');
    if (Array.isArray(saved.cart)) for (const [id, quantity] of saved.cart) {
      if (Number.isInteger(id) && Number.isInteger(quantity) && quantity > 0 && quantity <= 100) state.cart.set(id, quantity);
    }
    if (saved.service === 'takeaway') $('[name="service"][value="takeaway"]').checked = true;
    $('#customer-name').value = String(saved.customer || '').slice(0, 100);
    $('#order-note').value = String(saved.note || '').slice(0, 500);
    if (saved.pending?.request_id && Array.isArray(saved.pending.items)) state.pending = saved.pending;
    return String(saved.table || '');
  } catch { return ''; }
}
function service() { return $('[name="service"]:checked').value; }
function renderCatalog() {
  const signature = JSON.stringify([state.products, state.category, $('#menu-search').value, Boolean(state.pending), state.busy]);
  if (catalogSignature === signature) return;
  catalogSignature = signature;
  const focused = focusedKey($('#category-filters'), $('#catalog-items'));
  const query = $('#menu-search').value.toLocaleLowerCase('id-ID').trim();
  const categories = [...new Set(state.products.filter(item => item.available).map(item => item.category).filter(Boolean))];
  const filters = [];
  for (const category of ['', ...categories]) {
    const button = element('button', `filter${state.category === category ? ' active' : ''}`, category || 'Semua');
    button.dataset.focusKey = `category:${category}`;
    button.type = 'button'; button.setAttribute('aria-pressed', String(state.category === category));
    button.addEventListener('click', () => { state.category = category; renderCatalog(); }); filters.push(button);
  }
  $('#category-filters').replaceChildren(...filters);
  const visible = state.products.filter(item => item.available && (!state.category || item.category === state.category) &&
    `${item.name} ${item.category}`.toLocaleLowerCase('id-ID').includes(query));
  const nodes = visible.map(item => {
    const button = element('button', 'menu-item'); button.type = 'button'; button.disabled = state.busy || Boolean(state.pending);
    button.dataset.focusKey = `product:${item.id}`;
    button.setAttribute('aria-label', `Tambahkan ${item.name}, ${money(item.price)}`);
    button.append(element('strong', '', item.name));
    if (item.category) button.append(element('small', '', item.category));
    const bottom = element('span', 'menu-item-bottom'); bottom.append(element('span', 'numeric', money(item.price)), icon('plus'));
    button.append(bottom); button.addEventListener('click', () => changeQuantity(item.id, 1)); return button;
  });
  if (!visible.length && state.products.length) nodes.push(element('p', 'subtle', 'Tidak ada menu tersedia yang cocok. Periksa pencarian atau Kelola Menu.'));
  $('#catalog-items').replaceChildren(...nodes); $('#catalog-items').setAttribute('aria-busy', 'false');
  $('#catalog-empty').hidden = state.products.length > 0;
  restoreFocus(focused, [$('#category-filters'), $('#catalog-items')], $('#menu-search'));
}
function changeQuantity(id, delta) {
  if (state.busy || state.pending) return;
  const quantity = (state.cart.get(id) || 0) + delta;
  if (quantity > 100) { toast('Maksimal 100 untuk setiap menu.'); return; }
  if (quantity <= 0) state.cart.delete(id); else state.cart.set(id, quantity);
  renderCart(); persist();
}
function renderCart() {
  const rows = [];
  for (const [id, quantity] of state.cart) {
    const product = productFor(id);
    if (!product) continue;
    const row = element('div', 'cart-item');
    const title = element('div', 'cart-item-title'); title.append(element('strong', '', product.name), element('span', 'numeric', money(product.price * quantity)));
    const controls = element('div', 'cart-item-controls'), quantityControls = element('div', 'quantity-controls');
    for (const [delta, label, symbol] of [[-1, 'Kurangi', 'minus'], [1, 'Tambah', 'plus']]) {
      const button = element('button'); button.type = 'button'; button.setAttribute('aria-label', `${label} ${product.name}`);
      button.disabled = state.busy || Boolean(state.pending) || (delta === 1 && quantity >= 100); button.append(icon(symbol));
      button.addEventListener('click', () => changeQuantity(id, delta)); quantityControls.append(button);
      if (delta === -1) quantityControls.append(element('span', '', String(quantity)));
    }
    controls.append(element('small', 'numeric', `${money(product.price)} / menu`), quantityControls); row.append(title, controls); rows.push(row);
  }
  if (!rows.length) rows.push(element('p', 'subtle cart-empty', 'Pilih menu untuk mulai membuat pesanan.'));
  const focused = $('#cart-items').contains(document.activeElement) ? document.activeElement.getAttribute('aria-label') : '';
  $('#cart-items').replaceChildren(...rows);
  if (focused) [...$('#cart-items').querySelectorAll('button')].find(button => button.getAttribute('aria-label') === focused)?.focus({preventScroll: true});
  $('#cart-total').textContent = money(total());
  $('#cart-jump').textContent = `Keranjang (${[...state.cart.values()].reduce((a, b) => a + b, 0)})`;
  $('#clear-cart').disabled = !state.cart.size || state.busy || Boolean(state.pending);
  updateCheckout();
}
function updateCheckout() {
  const pending = Boolean(state.pending), fresh = Date.now() - state.tableUpdated < 8000;
  const dineIn = service() === 'dine_in';
  $('#table-field').hidden = !dineIn;
  $('#table-select').required = dineIn && !pending;
  $('#table-select').disabled = state.busy || pending || !fresh || !state.allTables.length;
  document.querySelectorAll('[name="service"], #customer-name, #order-note').forEach(input => { input.disabled = state.busy || pending; });
  $('#save-order').disabled = state.busy || (!pending && (!state.cart.size || !state.connected ||
    [...state.cart.keys()].some(id => !productFor(id)?.available) || (dineIn && (!fresh || !state.tables.some(table => table.id === $('#table-select').value)))));
  $('#save-order').textContent = state.busy ? 'Menyimpan…' : pending ? 'Coba simpan kembali' : 'Simpan pesanan';
}
function renderTables(selected) {
  const fresh = Date.now() - state.tableUpdated < 8000;
  const signature = JSON.stringify([state.allTables.map(table => [table.id, table.name, table.floor, table.status, table.reserved, table.reason]), fresh]);
  if (tableSignature !== signature) {
    tableSignature = signature;
    const previous = selected ?? $('#table-select').value;
    const placeholder = element('option', '', fresh ? state.tables.length ? 'Pilih meja siap' : 'Belum ada meja siap' : 'Menunggu koneksi CCTV'); placeholder.value = '';
    const choices = [...state.allTables].sort((a, b) => Number(b.status === 'ready' && !b.reserved) - Number(a.status === 'ready' && !a.reserved));
    const options = [placeholder, ...choices.map(table => {
      const label = table.reserved ? 'Dipilih pesanan lain' : tableLabels[table.status] || tableLabels.unknown;
      const option = element('option', '', `${table.floor} · ${table.name} — ${label}`);
      option.value = table.id; option.disabled = table.reserved || table.status !== 'ready' || !fresh; return option;
    })];
    $('#table-select').replaceChildren(...options);
    if (state.tables.some(table => table.id === previous)) $('#table-select').value = previous;
    else if (previous) message('#checkout-error', 'Meja yang dipilih sudah tidak tersedia. Pilih meja lain.');
    const diagnostics = $('#table-diagnostic-list');
    if (diagnostics) {
      const focused = focusedKey(diagnostics);
      diagnostics.replaceChildren(...state.allTables.map(table => {
        const entry = element('div', 'table-diagnostic');
        entry.append(element('strong', '', `${table.floor} · ${table.name} — ${table.reserved ? 'Dipilih pesanan lain' : tableLabels[table.status] || tableLabels.unknown}`),
          element('p', '', table.reserved ? 'Meja sedang ditahan untuk pesanan yang sudah tersimpan.' : table.reason || 'Menunggu informasi pemantauan terbaru.'));
        if (table.status === 'unknown') {
          const setup = element('button', 'button secondary', 'Atur permukaan meja'); setup.type = 'button';
          setup.dataset.focusKey = `setup:${table.id}`;
          setup.setAttribute('aria-label', `Atur zona meja ${table.name} di ${table.floor}`);
          setup.addEventListener('click', () => {
            if (shellHost) window.dispatchEvent(new CustomEvent('cafe:edit-zones', {detail: {cameraId: table.id.split('/')[0], tableName: table.name, area: 'surface'}}));
            else location.href = '/#pengaturan';
          }); entry.append(setup);
        }
        return entry;
      }));
      restoreFocus(focused, [diagnostics], $('#table-select'));
      $('#table-diagnostics').hidden = !state.allTables.length;
    }
  }
  const unavailable = state.allTables.length - state.tables.length;
  $('#table-hint').textContent = !fresh ? 'Status CCTV belum terbaru. Pilihan meja ditahan sampai terhubung kembali.' :
    state.tables.length ? `${state.tables.length} meja siap. ${unavailable} lainnya sedang dipakai, ditahan, atau belum terkonfirmasi.` :
    state.allTables.length ? `${state.allTables.length} meja terdeteksi, belum ada yang siap. Buka daftar untuk melihat status, atau lihat alasannya di bawah.` :
    'Belum ada zona meja terdaftar. Atur zona meja dari menu CCTV.';
  $('#table-preview').hidden = !$('#table-select').value;
  updateCheckout(); updatePreview();
}
async function loadTables(selected) {
  if (state.tablesBusy) return;
  state.tablesBusy = true;
  try {
    const result = await api('/api/pos/tables');
    state.tables = result.tables; state.allTables = result.all_tables; state.tableUpdated = Date.now();
    renderTables(selected); persist();
  } catch { renderTables(); }
  finally { state.tablesBusy = false; }
}
function updatePreview(force = false) {
  const id = $('#table-select').value, details = $('#table-preview');
  if (!visible() || !id || !details.open || Date.now() - state.tableUpdated >= 8000) {
    $('#table-camera').hidden = true; $('#table-camera').removeAttribute('src'); previewSignature = ''; return;
  }
  if (id === previewSignature && !force) return;
  previewSignature = id;
  message('#preview-error'); $('#table-camera').hidden = false;
  $('#table-camera').src = `/api/cameras/${encodeURIComponent(id.split('/')[0])}/frame?t=${Date.now()}`;
}
async function loadProducts() {
  const data = await api('/api/pos/products');
  const before = total(); state.products = data.products; let changed = false;
  // Uncertain POST attempts retain their exact payload until the server acknowledges it.
  if (!state.pending) for (const id of state.cart.keys()) if (!productFor(id)) { state.cart.delete(id); changed = true; }
  if (changed || before && before !== total()) toast('Menu atau harga diperbarui. Periksa kembali keranjang.');
  renderCatalog(); renderCart(); renderManage(); persist(); state.connected = true; $('#pos-connection').hidden = true;
}
function renderManage() {
  const signature = JSON.stringify([state.products, $('#manage-search').value]);
  if (manageSignature === signature) return;
  manageSignature = signature;
  const focused = focusedKey($('#manage-list'));
  const query = $('#manage-search').value.trim().toLocaleLowerCase('id-ID');
  const rows = state.products.filter(item => item.name.toLocaleLowerCase('id-ID').includes(query)).map(item => {
    const row = element('div', 'manage-item'), info = element('div', 'manage-item-info');
    info.append(element('strong', '', item.name), element('small', '', `${item.category ? `${item.category} · ` : ''}${money(item.price)} · ${item.available ? 'Tersedia' : 'Tidak tersedia'}`));
    const actions = element('div', 'manage-item-actions'), edit = element('button', 'button secondary', 'Edit');
    edit.type = 'button'; edit.setAttribute('aria-label', `Edit ${item.name}`); edit.addEventListener('click', () => editProduct(item));
    edit.dataset.focusKey = `edit:${item.id}`;
    const remove = element('button', 'button danger-quiet', 'Hapus'); remove.type = 'button'; remove.setAttribute('aria-label', `Hapus ${item.name}`);
    remove.dataset.focusKey = `remove:${item.id}`;
    remove.addEventListener('click', async () => {
      if (!confirm(`Hapus ${item.name} dari daftar menu? Catatan pesanan lama tetap tersimpan.`)) return;
      const restoreAfterDelete = document.activeElement === remove;
      remove.disabled = true;
      try { await api(`/api/pos/products/${item.id}`, 'DELETE'); await loadProducts(); toast('Menu dihapus dari katalog.'); }
      catch (error) { message('#pos-error', error.message); remove.disabled = false; }
      finally {
        if (restoreAfterDelete && document.activeElement === document.body && !$('#menu').hidden) {
          (remove.isConnected ? remove : $('#manage-search')).focus({preventScroll: true});
        }
      }
    });
    actions.append(edit, remove); row.append(info, actions); return row;
  });
  if (!rows.length) rows.push(element('p', 'subtle', state.products.length ? 'Menu tidak ditemukan.' : 'Belum ada menu tersimpan. Isi formulir untuk menambahkan menu pertama.'));
  $('#manage-list').replaceChildren(...rows);
  restoreFocus(focused, [$('#manage-list')], $('#manage-search'));
  $('#category-options').replaceChildren(...[...new Set(state.products.map(item => item.category).filter(Boolean))].map(category => {
    const option = element('option'); option.value = category; return option;
  }));
}
function editProduct(product = null) {
  if (productSaving) return;
  $('#product-id').value = product?.id || ''; $('#product-name').value = product?.name || '';
  $('#product-category').value = product?.category || ''; $('#product-price').value = product?.price ?? '';
  $('#product-available').checked = product?.available ?? true;
  $('#product-heading').textContent = product ? 'Edit menu' : 'Tambah menu'; message('#product-error');
  $('#product-name').focus();
}
async function saveOrder(event) {
  event.preventDefault();
  if (state.busy) return;
  const payload = state.pending || {request_id: crypto.randomUUID(), service: service(),
    table_id: service() === 'dine_in' ? $('#table-select').value : null,
    customer: $('#customer-name').value.trim(), note: $('#order-note').value.trim(), expected_total: total(),
    items: [...state.cart].map(([product_id, quantity]) => ({product_id, quantity}))};
  state.pending = payload; state.busy = true; persist(); renderCart(); renderCatalog(); message('#checkout-error');
  let saved;
  try {
    saved = await api('/api/pos/orders', 'POST', payload);
    state.pending = null; state.cart.clear(); $('#customer-name').value = ''; $('#order-note').value = ''; $('#table-select').value = '';
    persist(); toast(`Pesanan ${saved.number} tersimpan.`);
  } catch (error) {
    if (error.status && error.status < 500) state.pending = null;
    message('#checkout-error', state.pending ? `${error.message} Coba simpan kembali agar pesanan yang sama diperiksa tanpa membuat duplikat.` : error.message);
    persist();
  } finally { state.busy = false; renderCart(); renderCatalog(); }
  if (saved) { await loadTables(); openOrder(saved); }
  else { await Promise.allSettled([loadProducts(), loadTables()]); }
}
async function loadOrders() {
  const data = await api(`/api/pos/orders?page=${state.page}&state=${encodeURIComponent($('#order-filter').value)}`);
  state.page = data.page; state.pages = data.pages;
  $('#today-sales').textContent = money(data.summary.sales); $('#today-paid').textContent = data.summary.paid_orders;
  $('#unpaid-count').textContent = data.summary.unpaid_orders;
  const signature = JSON.stringify([data.orders, data.page, data.pages, data.total]);
  if (ordersSignature === signature) return;
  ordersSignature = signature;
  const focused = focusedKey($('#orders-list'));
  const rows = data.orders.map(order => {
    const button = element('button', 'order-row'); button.type = 'button';
    button.dataset.focusKey = `order:${order.id}`;
    const info = element('span'); info.append(element('strong', '', `${order.number}${order.customer ? ` · ${order.customer}` : ''}`),
      element('small', '', `${order.service === 'takeaway' ? 'Bungkus' : `${order.floor} · ${order.table_name}`} · ${dateText(order.created_at)}`));
    const status = order.state === 'cancelled' ? 'Dibatalkan' : order.state === 'completed' ? 'Selesai' : order.paid ? 'Sudah dibayar' : 'Belum dibayar';
    const badge = element('span', `badge ${order.state === 'cancelled' ? 'offline' : order.paid ? 'free' : 'confirming'}`, status);
    button.append(info, element('span', 'numeric', money(order.total)), badge);
    button.addEventListener('click', async () => {
      try { openOrder(await api(`/api/pos/orders/${order.id}`)); }
      catch (error) { message('#pos-error', error.message); }
    }); return button;
  });
  if (!rows.length) rows.push(element('p', 'subtle', 'Belum ada pesanan untuk status ini. Pesanan yang disimpan dari kasir akan muncul di sini.'));
  $('#orders-list').replaceChildren(...rows);
  restoreFocus(focused, [$('#orders-list')], $('#order-filter'));
  $('#orders-page').textContent = `Halaman ${state.page} dari ${state.pages} · ${data.total} pesanan`;
  $('#orders-prev').disabled = state.page <= 1; $('#orders-next').disabled = state.page >= state.pages;
}
function openOrder(order) {
  state.order = order; const dialog = $('#order-dialog');
  $('#receipt-number').textContent = order.number; $('#receipt-date').textContent = dateText(order.created_at);
  $('#receipt-location').textContent = order.service === 'takeaway' ? 'Bungkus' : `${order.floor} · Meja ${order.table_name}`;
  $('#receipt-customer').textContent = order.customer ? `Pelanggan: ${order.customer}` : '';
  $('#receipt-note').textContent = order.note ? `Catatan: ${order.note}` : '';
  $('#receipt-items').replaceChildren(...order.items.map(item => {
    const line = element('div', 'receipt-line'), info = element('span');
    info.append(element('strong', '', item.name), element('small', 'numeric', `${item.quantity} × ${money(item.price)}`));
    line.append(info, element('span', 'numeric', money(item.price * item.quantity))); return line;
  }));
  $('#receipt-total').textContent = money(order.total);
  const payment = order.state === 'cancelled' ? `Dibatalkan. ${order.cancel_reason}` : order.paid ?
    `Lunas · ${order.method === 'cash' ? 'Tunai' : 'Non tunai'} · ${dateText(order.paid_at)}. Diterima ${money(order.received)}. Kembalian ${money(order.change_amount)}.` : 'Belum dibayar';
  $('#receipt-payment').textContent = payment;
  $('#payment-form').hidden = order.paid || order.state !== 'open';
  $('#complete-order').hidden = !order.paid || order.state !== 'open';
  $('#cancel-order').hidden = order.paid || order.state !== 'open';
  $('#cancel-form').hidden = true; $('#cancel-reason').value = ''; $('#payment-method').value = 'cash';
  $('#payment-received').value = order.total; $('#payment-received').min = order.total;
  message('#payment-error'); paymentPreview();
  if (!dialog.open) dialog.showModal();
}
function paymentPreview() {
  if (!state.order) return;
  const noncash = $('#payment-method').value === 'noncash';
  $('#payment-received').readOnly = noncash;
  if (noncash) $('#payment-received').value = state.order.total;
  $('#payment-help').textContent = noncash ? 'Pastikan pembayaran sudah diterima pada aplikasi bank atau QRIS Anda sebelum mencatat. Tombol ini tidak memproses pembayaran elektronik.' : 'Masukkan uang yang diterima dari pelanggan.';
  const received = Number($('#payment-received').value);
  $('#payment-change').textContent = received >= state.order.total ? `Kembalian ${money(received - state.order.total)}` : `Kurang ${money(state.order.total - received)}`;
}
async function orderAction(path, body, button) {
  button.disabled = true; message('#payment-error');
  try {
    const updated = await api(`/api/pos/orders/${state.order.id}/${path}`, 'POST', body);
    openOrder(updated); toast(path === 'pay' ? 'Pembayaran tercatat.' : path === 'cancel' ? 'Pesanan dibatalkan.' : 'Pesanan selesai.');
    await loadTables(); if (location.hash === '#pesanan') await loadOrders();
  } catch (error) { message('#payment-error', error.message); }
  finally { button.disabled = false; }
}
function route() {
  if (shellHost && shellHost.hidden) {
    if ($('#order-dialog').open) $('#order-dialog').close();
    updatePreview(); return;
  }
  const hash = location.hash.slice(1), section = ['pesanan', 'menu'].includes(hash) ? hash : 'kasir';
  for (const id of ['kasir', 'pesanan', 'menu']) $(`#${id}`).hidden = id !== section;
  if (!shellHost) document.querySelectorAll('.nav-link').forEach(link => {
    const active = link.getAttribute('href') === `#${section}`;
    link.classList.toggle('active', active); if (active) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
  });
  const titles = {kasir: ['Kasir', 'Pilih menu, lalu tempat duduknya.'], pesanan: ['Pesanan', 'Catatan pesanan dan pembayaran kafe.'], menu: ['Kelola menu', 'Menu dan harga sesuai kafe Anda.']};
  $('#pos-title').textContent = titles[section][0]; $('#pos-subtitle').textContent = titles[section][1];
  $('#cart-jump').hidden = section !== 'kasir';
  if (section === 'pesanan') loadOrders().catch(error => message('#pos-error', error.message));
  if (hash === 'keranjang') requestAnimationFrame(() => $('#keranjang').focus());
  document.title = `${titles[section][0]} — Cafe Monitor`;
}

$('#menu-search').addEventListener('input', renderCatalog);
$('#manage-search').addEventListener('input', renderManage);
$('#checkout-form').addEventListener('submit', saveOrder);
$('#clear-cart').addEventListener('click', () => {
  if (!state.busy && !state.pending && confirm('Kosongkan semua menu dalam keranjang ini?')) { state.cart.clear(); renderCart(); persist(); }
});
document.querySelectorAll('[name="service"]').forEach(input => input.addEventListener('change', () => { renderTables(); persist(); }));
for (const id of ['customer-name', 'order-note']) $(`#${id}`).addEventListener('input', persist);
$('#table-select').addEventListener('change', () => { message('#checkout-error'); renderTables(); persist(); });
$('#table-preview').addEventListener('toggle', () => updatePreview());
$('#table-camera').addEventListener('error', () => { $('#table-camera').hidden = true; message('#preview-error', 'Gambar belum tersedia. Periksa di pantauan CCTV.'); });
$('#new-product').addEventListener('click', () => editProduct());
$('#cancel-product').addEventListener('click', () => editProduct());
$('#product-form').addEventListener('submit', async event => {
  event.preventDefault(); if (productSaving) return;
  const id = $('#product-id').value, payload = {name: $('#product-name').value.trim(), category: $('#product-category').value.trim(),
    price: Number($('#product-price').value), available: $('#product-available').checked};
  productSaving = true; $('#save-product').disabled = true; message('#product-error');
  try { await api(`/api/pos/products${id ? `/${id}` : ''}`, id ? 'PUT' : 'POST', payload); await loadProducts(); toast('Menu tersimpan.'); productSaving = false; editProduct(); }
  catch (error) { message('#product-error', error.message); }
  finally { productSaving = false; $('#save-product').disabled = false; }
});
$('#refresh-orders').addEventListener('click', () => loadOrders().catch(error => message('#pos-error', error.message)));
$('#order-filter').addEventListener('change', () => { state.page = 1; loadOrders().catch(error => message('#pos-error', error.message)); });
$('#orders-prev').addEventListener('click', () => { state.page = Math.max(1, state.page - 1); loadOrders().catch(error => message('#pos-error', error.message)); });
$('#orders-next').addEventListener('click', () => { state.page = Math.min(state.pages, state.page + 1); loadOrders().catch(error => message('#pos-error', error.message)); });
$('#close-order').addEventListener('click', () => $('#order-dialog').close());
$('#print-order').addEventListener('click', () => window.print());
$('#payment-method').addEventListener('change', paymentPreview);
$('#payment-received').addEventListener('input', paymentPreview);
$('#payment-form').addEventListener('submit', event => {
  event.preventDefault(); orderAction('pay', {method: $('#payment-method').value, received: Number($('#payment-received').value)}, $('#pay-order'));
});
$('#complete-order').addEventListener('click', () => {
  if (confirm('Selesaikan pesanan ini? Penahanan meja POS akan dilepas; status CCTV tetap menentukan apakah meja boleh dipakai kembali.')) orderAction('complete', undefined, $('#complete-order'));
});
$('#cancel-order').addEventListener('click', () => { $('#cancel-form').hidden = !$('#cancel-form').hidden; if (!$('#cancel-form').hidden) $('#cancel-reason').focus(); });
$('#cancel-form').addEventListener('submit', event => { event.preventDefault(); orderAction('cancel', {reason: $('#cancel-reason').value.trim()}, $('#confirm-cancel')); });
window.addEventListener(shellHost ? 'cafe:viewchange' : 'hashchange', route);
if (shellHost) window.addEventListener('cafe:viewchange', () => { if (visible()) Promise.allSettled([loadProducts(), loadTables()]); });
document.addEventListener('visibilitychange', () => { if (visible()) Promise.allSettled([loadProducts(), loadTables()]); });
setInterval(() => { if (visible()) loadTables(); }, 3000);
setInterval(() => { renderTables(); }, 1000);
setInterval(() => { if (visible() && $('#table-preview').open) updatePreview(true); }, 5000);
setInterval(() => {
  if (visible()) {
    loadProducts().catch(() => { state.connected = false; $('#pos-connection').hidden = false; updateCheckout(); });
    if (location.hash === '#pesanan' && !$('#order-dialog').open) loadOrders().catch(() => {});
  }
}, 20000);
function clock() { $('#pos-clock').textContent = new Intl.DateTimeFormat('id-ID', {timeZone: 'Asia/Jakarta', hour: '2-digit', minute: '2-digit'}).format(new Date()); }
const restoredTable = restore(); route(); clock(); setInterval(clock, 1000);
Promise.allSettled([loadProducts(), loadTables(restoredTable)]).then(results => {
  if (results[0].status === 'rejected') { state.connected = false; message('#pos-error', results[0].reason.message); updateCheckout(); }
  if (state.pending) message('#checkout-error', 'Pesanan terakhir belum mendapat konfirmasi. Tekan Coba simpan kembali untuk memeriksa pesanan yang sama.');
});
