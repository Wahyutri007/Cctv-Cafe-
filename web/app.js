'use strict';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const icon = name => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const el = (tag, className = '', text = '') => {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
};
const labels = {free: 'Kosong', occupied: 'Terisi', confirming: 'Memeriksa', uncertain: 'Belum yakin', offline: 'Tidak dipantau'};
const phases = {online: 'Langsung', paused: 'Dijeda', starting: 'Memuat kamera…', stopped: 'Dihentikan', error: 'Kamera bermasalah', reconnecting: 'Menyambungkan…', setup_needed: 'Perlu zona'};
const url = new URL(location.href);
const state = {cameras: [], camera: url.searchParams.get('camera'), table: url.searchParams.get('table'),
  all: url.searchParams.get('view') === 'all', filter: 'all', historyCameras: [], connected: false,
  historyPage: 1, historyPages: 1, settingsPage: 1, ready: false};
const cards = new Map(), rows = new Map(), tabs = new Map(), settingsRows = new Map();
const settingPageSize = 5;
const formatCount = new Intl.NumberFormat('id-ID');
let toastTimer, globalBusy = false, lastDataAt = 0;
let historySequence = 0, historySearchTimer;

function duration(seconds) {
  const value = Math.max(0, Math.round(Number(seconds) || 0));
  return [Math.floor(value / 3600), Math.floor(value / 60) % 60, value % 60].map(v => String(v).padStart(2, '0')).join(':');
}
function notify(message, error = false) {
  const toast = $('#toast');
  clearTimeout(toastTimer);
  toast.textContent = message;
  toast.className = `toast${error ? ' error' : ''}`;
  toast.hidden = false;
  toastTimer = setTimeout(() => { toast.hidden = true; }, error ? 7000 : 4500);
}
async function api(path, method = 'GET', body) {
  const response = await fetch(path, {method, headers: body ? {'Content-Type': 'application/json'} : {},
    body: body ? JSON.stringify(body) : undefined, cache: 'no-store'});
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Periksa isian, lalu coba kembali.');
  return result;
}
function syncUrl() {
  const next = new URL(location.href);
  if (state.camera) next.searchParams.set('camera', state.camera); else next.searchParams.delete('camera');
  if (state.table) next.searchParams.set('table', state.table); else next.searchParams.delete('table');
  if (state.all) next.searchParams.set('view', 'all'); else next.searchParams.delete('view');
  history.replaceState(null, '', next);
}
function chooseCamera(id, table = null) {
  state.camera = id;
  state.table = table;
  state.all = false;
  syncUrl();
  render();
}

function makeCard(camera) {
  const card = el('article', 'camera-card');
  card.innerHTML = `<div class="camera-card-header"><div class="camera-title"><h3></h3><span class="camera-fps"></span></div><span class="camera-phase"></span></div>
    <div class="video-stage"><img width="1280" height="720" decoding="async"><svg class="video-overlay" aria-hidden="true" preserveAspectRatio="xMidYMid meet"></svg><div class="video-placeholder">${icon('camera')}<p></p><small></small></div><span class="video-state-label" hidden></span></div>
    <div class="focus-caption" hidden>${icon('zone')}<span></span></div>
    <div class="camera-controls"><div class="field"><label>Mode pemantauan</label><select><option value="presence">Presence</option><option value="pose">Pose ketat</option><option value="hybrid">Hybrid</option></select></div><div class="camera-actions"><button class="button secondary pause-control">${icon('pause')}<span>Jeda</span></button><button class="button secondary photo-control">${icon('photo')}<span>Foto</span></button><button class="button secondary record-control" aria-pressed="false">${icon('record')}<span>Rekam</span></button></div></div>
    <div class="camera-card-footer"><label class="box-label"><input type="checkbox"> Kotak orang</label><button class="button quiet zone-control">${icon('zone')}Atur zona</button><button class="button quiet start-control">Mulai kamera</button></div><div class="camera-error" hidden></div>`;
  const ref = {card, img: $('img', card), stage: $('.video-stage', card), overlay: $('.video-overlay', card),
    placeholder: $('.video-placeholder', card), phase: $('.camera-phase', card), title: $('h3', card), fps: $('.camera-fps', card),
    mode: $('select', card), pause: $('.pause-control', card), photo: $('.photo-control', card), record: $('.record-control', card),
    boxes: $('input', card), zone: $('.zone-control', card), start: $('.start-control', card),
    caption: $('.focus-caption', card), error: $('.camera-error', card), label: $('.video-state-label', card),
    streamGeneration: null, busy: false, pendingMode: false};
  ref.mode.id = `mode-${camera.id}`;
  $('label', card).htmlFor = ref.mode.id;
  ref.boxes.id = `boxes-${camera.id}`;
  ref.img.addEventListener('load', () => { ref.img.classList.add('loaded'); renderCard(currentCamera(camera.id), ref); });
  ref.img.addEventListener('error', () => {
    ref.img.classList.remove('loaded');
    setTimeout(() => {
      const latest = currentCamera(camera.id);
      if (latest && !card.hidden && ['online', 'paused', 'setup_needed'].includes(latest.phase)) {
        ref.streamGeneration = null;
        renderCard(latest, ref);
      }
    }, 1800);
  });
  ref.mode.addEventListener('change', () => changeMode(camera.id, ref.mode.value));
  ref.pause.addEventListener('click', () => command(camera.id, 'pause'));
  ref.photo.addEventListener('click', () => command(camera.id, 'snapshot'));
  ref.record.addEventListener('click', () => command(camera.id, 'record'));
  ref.boxes.addEventListener('change', () => command(camera.id, 'boxes'));
  ref.zone.addEventListener('click', () => openZones(camera.id));
  ref.start.addEventListener('click', () => command(camera.id, ['stopped', 'error'].includes(currentCamera(camera.id)?.phase) ? 'start' : 'stop'));
  $('#camera-grid').append(card);
  cards.set(camera.id, ref);
  return ref;
}
function currentCamera(id) { return state.cameras.find(camera => camera.id === id); }
function renderCard(camera, ref) {
  if (!camera) return;
  const visible = !document.hidden && !$('#pantauan').hidden && (state.all || state.camera === camera.id);
  ref.card.hidden = !visible;
  if (ref.title.textContent !== camera.name) {
    ref.card.setAttribute('aria-label', camera.name);
    ref.mode.setAttribute('aria-label', `Mode pemantauan ${camera.name}`);
    ref.boxes.setAttribute('aria-label', `Tampilkan kotak orang ${camera.name}`);
    ref.img.alt = `Gambar kamera ${camera.name}`;
  }
  ref.title.textContent = camera.name;
  ref.title.title = camera.name;
  ref.fps.textContent = camera.phase === 'online' ? `${Math.round(camera.fps || 0)} FPS` : '';
  ref.phase.textContent = phases[camera.phase] || 'Menunggu';
  ref.phase.className = `camera-phase ${camera.phase}`;
  if (visible && !['stopped', 'error'].includes(camera.phase)) {
    if (ref.streamGeneration !== camera.generation) {
      ref.img.classList.remove('loaded');
      ref.img.src = `/api/cameras/${camera.id}/stream?v=${camera.generation}&t=${Date.now()}`;
      ref.streamGeneration = camera.generation;
    }
  } else if (ref.img.hasAttribute('src')) {
    ref.img.removeAttribute('src');
    ref.img.classList.remove('loaded');
    ref.streamGeneration = null;
  }
  const displayable = ['online', 'paused', 'setup_needed'].includes(camera.phase) && camera.frame_seq > 0;
  ref.placeholder.hidden = displayable && ref.img.classList.contains('loaded');
  $('p', ref.placeholder).textContent = camera.phase === 'error' ? 'Kamera belum dapat ditampilkan' :
    camera.phase === 'stopped' ? 'Pemantauan dihentikan' : camera.phase === 'reconnecting' ? 'Gambar kamera belum diperbarui' : 'Menyiapkan gambar kamera…';
  $('small', ref.placeholder).textContent = camera.phase === 'error' ? 'Periksa sambungan kamera, lalu pilih Mulai kamera.' :
    camera.phase === 'stopped' ? 'Pilih Mulai kamera untuk melanjutkan.' :
    camera.phase === 'reconnecting' ? 'Periksa kabel webcam. Penyambungan ulang sedang dicoba.' : 'Model dan webcam sedang dimuat. Status meja akan muncul setelah gambar siap.';
  ref.label.hidden = !camera.paused && !camera.recording && camera.phase !== 'setup_needed';
  ref.label.textContent = camera.recording ? 'Sedang merekam' : camera.paused ? 'Pemantauan dijeda' : 'Atur zona untuk mulai menghitung meja';
  ref.label.classList.toggle('recording', camera.recording);
  ref.error.hidden = !camera.error;
  ref.error.textContent = camera.error;
  if (!ref.pendingMode && document.activeElement !== ref.mode) ref.mode.value = camera.mode;
  const ready = ['online', 'paused'].includes(camera.phase);
  ref.pause.disabled = ref.photo.disabled = ref.record.disabled = ref.boxes.disabled = !ready || ref.busy;
  ref.zone.disabled = !displayable || ref.busy;
  ref.start.disabled = ref.busy || camera.phase === 'starting';
  ref.start.textContent = ['stopped', 'error'].includes(camera.phase) ? 'Mulai kamera' : 'Hentikan';
  $('span', ref.pause).textContent = camera.paused ? 'Lanjutkan' : 'Jeda';
  ref.pause.setAttribute('aria-label', `${camera.paused ? 'Lanjutkan' : 'Jeda'} ${camera.name}`);
  $('use', ref.pause).setAttribute('href', camera.paused ? '#i-play' : '#i-pause');
  ref.photo.setAttribute('aria-label', `Simpan foto ${camera.name}`);
  ref.record.setAttribute('aria-label', `${camera.recording ? 'Hentikan rekaman' : 'Mulai rekam'} ${camera.name}`);
  ref.record.setAttribute('aria-pressed', String(camera.recording));
  $('span', ref.record).textContent = camera.recording ? 'Stop rekam' : 'Rekam';
  ref.record.classList.toggle('danger-quiet', camera.recording);
  ref.boxes.checked = camera.boxes;
  const focused = state.camera === camera.id && camera.tables?.find(table => table.name === state.table);
  ref.caption.hidden = !focused;
  $('span', ref.caption).textContent = focused ? `Zona ${focused.name} sedang disorot` : '';
  ref.overlay.replaceChildren();
  if (focused?.polygon?.length) {
    ref.overlay.setAttribute('viewBox', `0 0 ${(camera.source_size || [1280, 720]).join(' ')}`);
    const shape = document.createElementNS('http://www.w3.org/2000/svg', 'polygon');
    shape.setAttribute('points', focused.polygon.map(point => point.join(',')).join(' '));
    ref.overlay.append(shape);
  }
}

function renderTables() {
  const list = $('#tables-list');
  if (!state.cameras.length) return;
  $('.empty-state', list)?.remove();
  const desired = new Set();
  let visibleRows = 0, total = 0;
  for (const camera of state.cameras) {
    let group = $(`[data-camera-group="${camera.id}"]`, list);
    if (!group) {
      group = el('div', 'camera-group-label');
      group.dataset.cameraGroup = camera.id;
      list.append(group);
    }
    group.textContent = camera.name;
    let groupVisible = false;
    let previousRow = group;
    for (const table of camera.tables || []) {
      total += 1;
      const key = `${camera.id}\u0000${table.name}`;
      desired.add(key);
      let ref = rows.get(key);
      if (!ref) {
        const button = el('button', 'table-row');
        button.innerHTML = '<span><span class="table-name"></span><span class="table-meta"></span><span class="table-readiness"></span></span><span class="table-state"><span class="badge"></span><span class="table-timer"></span></span>';
        button.addEventListener('click', () => {
          chooseCamera(camera.id, table.name);
          if (window.matchMedia('(max-width:650px)').matches) {
            const cameraTabs = $('#camera-tabs');
            const selectedCamera = tabs.get(camera.id);
            selectedCamera?.focus({preventScroll: true});
            cameraTabs.scrollIntoView({block: 'start'});
          }
        });
        ref = {button, name: $('.table-name', button), meta: $('.table-meta', button), badge: $('.badge', button), timer: $('.table-timer', button),
          readiness: $('.table-readiness', button)};
        rows.set(key, ref);
        list.insertBefore(button, previousRow.nextSibling);
      }
      previousRow = ref.button;
      ref.name.textContent = table.name;
      const readinessStatus = table.readiness?.status || 'unknown';
      ref.readiness.textContent = table.readiness?.reason || 'Menunggu pemeriksaan meja.';
      ref.readiness.title = table.readiness?.reason || '';
      ref.readiness.className = `table-readiness ${table.readiness?.status || 'unknown'}`;
      ref.meta.textContent = camera.phase === 'paused' ? 'Pemantauan dijeda' : table.status === 'occupied' ?
        (table.people > 0 ? `${table.people} orang terhitung` : 'Memastikan meja kosong') : camera.name;
      ref.badge.textContent = table.readiness?.label || 'Belum dapat dipastikan';
      const badgeStyle = {ready: 'free', occupied: 'occupied', dirty: 'occupied', away: 'confirming', unknown: 'offline'};
      ref.badge.className = `badge ${badgeStyle[readinessStatus] || 'offline'}`;
      ref.timer.textContent = table.status === 'occupied' ? duration(table.elapsed) : '—';
      const selected = state.camera === camera.id && state.table === table.name;
      ref.button.classList.toggle('selected', selected);
      ref.button.classList.toggle('is-paused', camera.phase === 'paused');
      ref.button.setAttribute('aria-pressed', String(selected));
      const status = table.readiness?.label || 'Belum dapat dipastikan';
      const pauseNote = camera.phase === 'paused' ? ', pemantauan dijeda' : '';
      ref.button.setAttribute('aria-label', `${table.name}, ${camera.name}, ${status}${pauseNote}`);
      const filterStatus = readinessStatus === 'ready' ? 'free' : readinessStatus;
      ref.button.hidden = state.filter !== 'all' && filterStatus !== state.filter;
      if (!ref.button.hidden) { visibleRows += 1; groupVisible = true; }
    }
    group.hidden = !groupVisible;
  }
  for (const [key, ref] of rows) if (!desired.has(key)) { ref.button.remove(); rows.delete(key); }
  let empty = $('.filter-empty', list);
  if (!visibleRows) {
    if (!empty) { empty = el('div', 'empty-state filter-empty'); list.append(empty); }
    empty.textContent = total ? 'Tidak ada meja dengan status ini.' : 'Zona belum ada. Mulai kamera lalu pilih Atur zona.';
  } else empty?.remove();
  $('#table-count').textContent = String(total);
}

function makeSettings(camera) {
  const row = el('div', 'settings-camera');
  row.innerHTML = '<div><h3></h3><p></p><span class="camera-phase"></span><details><summary>Informasi kamera</summary><p></p></details></div><div class="field"><label>Mode pemantauan</label><select><option value="presence">Presence</option><option value="pose">Pose ketat</option><option value="hybrid">Hybrid</option></select></div><div class="settings-camera-actions"><button class="button secondary camera-edit">Edit kamera</button><button class="button secondary camera-zone">Atur zona</button><button class="button danger-quiet camera-remove">Hapus kamera</button></div>';
  const select = $('select', row);
  select.id = `settings-mode-${camera.id}`;
  $('label', row).htmlFor = select.id;
  select.addEventListener('change', () => changeMode(camera.id, select.value));
  $('.camera-edit', row).addEventListener('click', () =>
    document.dispatchEvent(new CustomEvent('edit-camera', {detail: camera.id})));
  $('.camera-zone', row).addEventListener('click', () => openZones(camera.id));
  $('.camera-remove', row).addEventListener('click', () => removeCamera(camera.id));
  $('#settings-cameras').append(row);
  settingsRows.set(camera.id, row);
  return row;
}

async function removeCamera(id) {
  const camera = currentCamera(id);
  const button = $('.camera-remove', settingsRows.get(id));
  if (!camera || button.disabled) return;
  if (!window.confirm(`Hapus ${camera.name} dari daftar? Pemantauan kamera ini dihentikan dan riwayat sesi tetap tersedia.`)) return;
  button.disabled = true;
  try {
    await api(`/api/cameras/${id}`, 'DELETE');
    state.cameras = state.cameras.filter(camera => camera.id !== id);
    state.historyCameras = state.historyCameras.map(camera => camera.id === id ? {...camera, removed: true} : camera);
    render();
    $('#show-add-camera').focus();
    notify(`${camera.name} dihapus dari daftar. Riwayat sesi tetap tersedia.`);
    refreshStatus().catch(() => {});
  } catch (error) {
    notify(error.message, true);
  } finally {
    button.disabled = false;
  }
}

function renderSettingsPage() {
  const pages = Math.max(1, Math.ceil(state.cameras.length / settingPageSize));
  state.settingsPage = Math.min(pages, Math.max(1, state.settingsPage));
  const start = (state.settingsPage - 1) * settingPageSize;
  state.cameras.forEach((camera, index) => {
    settingsRows.get(camera.id).hidden = index < start || index >= start + settingPageSize;
  });
  $('#settings-pagination').hidden = pages < 2;
  $('#settings-page').textContent = `Halaman ${state.settingsPage} dari ${pages} · ${state.cameras.length} kamera`;
  $('#settings-prev').disabled = state.settingsPage === 1;
  $('#settings-next').disabled = state.settingsPage === pages;
}
$('#settings-prev').addEventListener('click', () => { state.settingsPage -= 1; renderSettingsPage(); });
$('#settings-next').addEventListener('click', () => { state.settingsPage += 1; renderSettingsPage(); });

function render() {
  if (!state.ready) return;
  for (const [id, ref] of cards) {
    if (currentCamera(id)) continue;
    ref.img.removeAttribute('src');
    ref.card.remove();
    tabs.get(id)?.remove();
    settingsRows.get(id)?.remove();
    cards.delete(id);
    tabs.delete(id);
    settingsRows.delete(id);
  }
  if (!currentCamera(state.camera)) {
    state.camera = state.cameras[0]?.id || null;
    state.table = null;
    syncUrl();
  }
  $('#settings-empty').hidden = $('#no-cameras').hidden = state.cameras.length > 0;
  $('#view-toggle').hidden = !state.cameras.length;
  const tables = state.cameras.flatMap(camera => camera.tables || []);
  const count = status => tables.filter(table => table.readiness?.status === status).length;
  $('#total-tables').textContent = tables.length;
  $('#total-free').textContent = count('ready');
  $('#total-occupied').textContent = count('occupied');
  $('#total-uncertain').textContent = tables.length - count('ready') - count('occupied');
  $('#overview').setAttribute('aria-busy', 'false');
  const online = state.cameras.filter(camera => ['online', 'paused', 'setup_needed'].includes(camera.phase)).length;
  $('#camera-summary').textContent = `${online} dari ${state.cameras.length} kamera terhubung`;
  $('#camera-grid').classList.toggle('all-cameras', state.all);
  $('#view-toggle').setAttribute('aria-pressed', String(state.all));
  $('span', $('#view-toggle')).textContent = state.all ? 'Satu kamera' : 'Semua kamera';
  const running = state.cameras.filter(camera => !['stopped', 'error'].includes(camera.phase));
  const allPaused = running.length > 0 && running.every(camera => camera.paused);
  const primary = $('#all-primary');
  $('span', primary).textContent = !running.length ? 'Mulai semua' : allPaused ? 'Lanjutkan semua' : 'Jeda semua';
  $('use', primary).setAttribute('href', !running.length || allPaused ? '#i-play' : '#i-pause');
  primary.disabled = globalBusy || !state.cameras.length || running.some(camera => camera.phase === 'starting');
  $('#stop-all').disabled = globalBusy || !running.length;
  for (const camera of state.cameras) {
    const ref = cards.get(camera.id) || makeCard(camera);
    renderCard(camera, ref);
    let tab = tabs.get(camera.id);
    if (!tab) {
      tab = el('button', 'camera-tab');
      tab.addEventListener('click', () => chooseCamera(camera.id));
      $('#camera-tabs').append(tab);
      tabs.set(camera.id, tab);
    }
    tab.textContent = camera.name;
    tab.classList.toggle('active', camera.id === state.camera);
    tab.setAttribute('aria-pressed', String(camera.id === state.camera));
    const row = settingsRows.get(camera.id) || makeSettings(camera);
    $('h3', row).textContent = camera.name;
    $('p', row).textContent = `${camera.tables?.length || 0} zona meja tersimpan`;
    $('.camera-phase', row).textContent = phases[camera.phase];
    $('.camera-phase', row).className = `camera-phase ${camera.phase}`;
    $('details p', row).textContent = `Sumber ${camera.source} · Backend ${camera.backend.toUpperCase()} · Pemrosesan ${Math.round(camera.fps || 0)} FPS · Pratinjau maksimal ${camera.stream_fps_limit || 20} FPS`;
    $('.camera-phase', row).title = camera.error || '';
    const mode = $('select', row);
    mode.disabled = ref.pendingMode;
    if (!ref.pendingMode && document.activeElement !== mode) mode.value = camera.mode;
    $('.camera-zone', row).disabled = !camera.frame_seq || ref.busy;
  }
  renderTables();
  renderSettingsPage();
  const signature = JSON.stringify(state.historyCameras);
  if ($('#history-camera').dataset.signature !== signature) {
    const selected = new URL(location.href).searchParams.get('historyCamera') || '';
    $('#history-camera').replaceChildren(new Option('Semua kamera', ''), ...state.historyCameras.map(camera =>
      new Option(camera.removed ? `${camera.name} · dihapus` : camera.name, camera.id)));
    $('#history-camera').value = state.historyCameras.some(camera => camera.id === selected) ? selected : '';
    $('#history-camera').dataset.signature = signature;
    document.dispatchEvent(new Event('cameras-updated'));
  }
}

async function command(id, action) {
  const ref = cards.get(id);
  if (ref?.busy) return;
  if (ref) ref.busy = true;
  render();
  try {
    await api(`/api/cameras/${id}/control`, 'POST', {action});
    if (action === 'snapshot') notify('Permintaan foto dikirim. Foto disimpan di folder hasil kamera.');
    if (action === 'stop') notify('Pemantauan kamera dihentikan. Sesi yang berjalan dicatat.');
    await refreshStatus();
  } catch (error) { notify(error.message, true); }
  finally { if (ref) ref.busy = false; render(); }
}
async function changeMode(id, mode) {
  const ref = cards.get(id);
  if (!ref || ref.pendingMode) return;
  ref.pendingMode = true;
  ref.mode.disabled = true;
  render();
  try {
    await api(`/api/cameras/${id}/mode`, 'POST', {mode});
    notify('Mode tersimpan. Kamera sedang memulai pemantauan kembali.');
    await refreshStatus();
  } catch (error) { notify(error.message, true); }
  finally { ref.pendingMode = false; ref.mode.disabled = false; render(); }
}
async function allCommand(action) {
  if (globalBusy) return;
  globalBusy = true;
  render();
  try { await api('/api/control-all', 'POST', {action}); await refreshStatus(); }
  catch (error) { notify(error.message, true); }
  finally { globalBusy = false; render(); }
}
$('#all-primary').addEventListener('click', () => allCommand(state.cameras.some(camera => !['stopped', 'error'].includes(camera.phase)) ? 'pause' : 'start'));
$('#stop-all').addEventListener('click', () => allCommand('stop'));
$('#view-toggle').addEventListener('click', () => { state.all = !state.all; syncUrl(); render(); });
$$('[data-filter]').forEach(button => button.addEventListener('click', () => {
  state.filter = button.dataset.filter;
  $$('[data-filter]').forEach(item => { item.classList.toggle('active', item === button); item.setAttribute('aria-pressed', String(item === button)); });
  renderTables();
}));

function sectionFromHash() {
  const titles = {
    pantauan: ['Pantauan meja', 'Lihat mejanya. Pastikan lewat kameranya.'],
    riwayat: ['Riwayat sesi', 'Catatan pemantauan yang dapat ditelusuri.'],
    analitik: ['Analitik CCTV', 'Lihat pola penggunaan meja dari sesi yang tercatat.'],
    pengaturan: ['Pengaturan', 'Sesuaikan pemantauan dengan sudut kamera Anda.'],
    ketersediaan: ['Ketersediaan meja', 'Lihat meja dan statusnya langsung dari CCTV.'],
    kasir: ['Kasir', 'Pilih menu, lalu tempat duduknya.'],
    pesanan: ['Pesanan', 'Catatan pesanan dan pembayaran kafe.'],
    menu: ['Kelola menu', 'Menu dan harga sesuai kafe Anda.'],
  };
  const target = location.hash.slice(1);
  if (target === 'main') return;
  const section = target === 'keranjang' ? 'kasir' : Object.hasOwn(titles, target) ? target :
    new URL(location.href).searchParams.get('view') === 'pos' ? 'kasir' : 'pantauan';
  const posView = ['kasir', 'pesanan', 'menu'].includes(section);
  const viewId = posView ? 'pos-host' : section === 'ketersediaan' ? 'availability-host' : section;
  $$('.page-section').forEach(node => { node.hidden = node.id !== viewId; });
  $('#monitor-header').hidden = posView || section === 'ketersediaan';
  $$('.nav-link').forEach(node => { const active = node.hash === `#${section}`; node.classList.toggle('active', active); if (active) node.setAttribute('aria-current', 'page'); else node.removeAttribute('aria-current'); });
  $('#page-title').textContent = titles[section][0];
  $('#page-subtitle').textContent = titles[section][1];
  document.title = `Cafe Monitor — ${titles[section][0]}`;
  if (section === 'riwayat') loadHistory();
  $('#all-primary').hidden = section === 'analitik';
  render();
  window.dispatchEvent(new CustomEvent('cafe:viewchange', {detail: {section}}));
  if (target === section) requestAnimationFrame(() => window.scrollTo(0, 0));
}
window.addEventListener('hashchange', sectionFromHash);
sectionFromHash();
window.addEventListener('cafe:edit-zones', event => {
  const id = event.detail?.cameraId;
  if (id && currentCamera(id)) openZones(id, event.detail);
});

function renderHistory(result) {
  const fragment = document.createDocumentFragment();
  for (const row of result.sessions) {
    const tr = el('tr');
    for (const [index, value] of [row.meja, row.camera_name, row.mulai, row.selesai, duration(row.durasi_detik), row.orang_maks || '—', row.catatan || '—'].entries()) {
      const td = el('td', index === 4 || index === 5 ? 'numeric' : '', String(value));
      tr.append(td);
    }
    fragment.append(tr);
  }
  $('#history-body').replaceChildren(fragment);
  $('#history-empty').hidden = result.total > 0;
  const first = (result.page - 1) * result.page_size + 1;
  const last = first + result.sessions.length - 1;
  $('#history-count').textContent = result.total ?
    `${formatCount.format(first)}–${formatCount.format(last)} dari ${formatCount.format(result.total)} sesi` : '0 sesi';
  $('#history-page').textContent = `Halaman ${result.page} dari ${result.page_count}`;
  $('#history-prev').disabled = result.page <= 1;
  $('#history-next').disabled = result.page >= result.page_count;
}

async function loadRecent() {
  let result;
  try { result = await api('/api/history?page=1&page_size=3'); } catch { return; }
  const recent = document.createDocumentFragment();
  for (const row of result.sessions) {
    const item = el('div', 'recent-row'), details = el('div');
    details.append(el('strong', '', row.meja), el('small', '', row.camera_name));
    item.append(details, el('span', 'recent-duration', duration(row.durasi_detik)), el('time', 'recent-time', row.selesai?.slice(11) || '—'));
    recent.append(item);
  }
  if (!result.sessions.length) recent.append(el('p', 'subtle', 'Sesi yang sudah selesai akan muncul di sini.'));
  $('#recent-list').replaceChildren(recent);
}

async function loadHistory() {
  const sequence = ++historySequence;
  const params = new URL(location.href).searchParams;
  const query = new URLSearchParams({page: state.historyPage, page_size: 20,
    camera_id: params.get('historyCamera') || '', search: params.get('q') || ''});
  try {
    const result = await api(`/api/history?${query}`);
    if (sequence !== historySequence) return;
    state.historyPage = result.page;
    state.historyPages = result.page_count;
    $('#history-error').hidden = !result.errors.length;
    $('#history-error').textContent = result.errors.length ? `Sebagian riwayat tidak dapat dibaca: ${result.errors.join('; ')}` : '';
    renderHistory(result);
  } catch (error) {
    if (sequence !== historySequence) return;
    $('#history-error').hidden = false;
    $('#history-error').textContent = error.message;
  }
}
function historyFiltersChanged(event) {
  const next = new URL(location.href);
  for (const [key, value] of [['historyCamera', $('#history-camera').value], ['q', $('#history-search').value.trim()]]) {
    if (value) next.searchParams.set(key, value); else next.searchParams.delete(key);
  }
  history.replaceState(null, '', next);
  state.historyPage = 1;
  historySequence += 1;
  clearTimeout(historySearchTimer);
  if (event.type === 'input') historySearchTimer = setTimeout(loadHistory, 250);
  else loadHistory();
}
function flipHistory(delta) {
  const next = state.historyPage + delta;
  if (next < 1 || next > state.historyPages) return;
  state.historyPage = next;
  loadHistory();
}
$('#history-prev').addEventListener('click', () => flipHistory(-1));
$('#history-next').addEventListener('click', () => flipHistory(1));
$('#history-search').value = url.searchParams.get('q') || '';
$('#history-camera').addEventListener('change', historyFiltersChanged);
$('#history-search').addEventListener('input', historyFiltersChanged);
$('#refresh-history').addEventListener('click', loadHistory);
$('#export-history').addEventListener('click', () => {
  const query = new URLSearchParams({camera_id: $('#history-camera').value, search: $('#history-search').value.trim()});
  const anchor = el('a'); anchor.href = `/api/history.csv?${query}`; anchor.download = 'riwayat-sesi.csv'; anchor.click();
});

let editor = null;
const dialog = $('#zone-dialog'), canvas = $('#zone-canvas'), context = canvas.getContext('2d');
function zoneError(message = '') { $('#zone-error').textContent = message; $('#zone-error').hidden = !message; }
function saveUndo() { if (editor) editor.undo.push({tables: structuredClone(editor.tables), selected: editor.selected, draft: editor.draft, area: editor.area}); }
function dirty() { return editor && JSON.stringify(editor.tables) !== editor.original; }
async function openZones(id, options = {}) {
  try {
    const zones = await api(`/api/cameras/${id}/zones`);
    const response = await fetch(`/api/cameras/${id}/frame?t=${Date.now()}`, {cache: 'no-store'});
    if (!response.ok) throw new Error('Gambar belum tersedia. Mulai kamera dan tunggu gambar pertama.');
    const image = new Image(), imageUrl = URL.createObjectURL(await response.blob());
    image.src = imageUrl;
    await image.decode();
    editor = {id, tables: structuredClone(zones.tables), original: JSON.stringify(zones.tables), source_size: zones.source_size,
      image, imageUrl, selected: zones.tables.length ? 0 : -1, area: 'points', point: 0, draft: null, undo: [], dragging: false};
    if (options.tableName) editor.selected = Math.max(0, editor.tables.findIndex(table => table.name === options.tableName));
    if (options.area === 'surface') editor.area = 'surface';
    canvas.width = image.naturalWidth; canvas.height = image.naturalHeight;
    $('#zone-title').textContent = `Atur zona — ${currentCamera(id)?.name || id}`;
    zoneError(); renderZoneControls(); drawZones(); dialog.showModal();
    $(options.area === 'surface' ? '#zone-draw' : '#zone-add').focus();
  } catch (error) { notify(error.message, true); }
}
function closeZones() {
  if (dirty() && !confirm('Perubahan zona belum disimpan. Tutup dan buang perubahan?')) return;
  if (editor) URL.revokeObjectURL(editor.imageUrl);
  editor = null;
  dialog.close();
}
$('#zone-close').addEventListener('click', closeZones);
dialog.addEventListener('cancel', event => { event.preventDefault(); closeZones(); });
function renderZoneControls() {
  if (!editor) return;
  const fragment = document.createDocumentFragment();
  editor.tables.forEach((table, index) => {
    const button = el('button', `zone-choice${editor.selected === index ? ' active' : ''}`, table.name || 'Belum bernama');
    button.setAttribute('aria-pressed', String(editor.selected === index));
    button.addEventListener('click', () => { editor.selected = index; editor.point = 0; renderZoneControls(); drawZones(); });
    fragment.append(button);
  });
  $('#zone-list').replaceChildren(fragment);
  const table = editor.tables[editor.selected];
  $('#zone-name').disabled = !table;
  if (document.activeElement !== $('#zone-name')) $('#zone-name').value = table?.name || '';
  const points = table?.[editor.area] || [];
  $('#zone-area').value = editor.area;
  $('#zone-area').disabled = editor.draft !== null;
  for (const [id, value] of [['zone-floor', table?.floor || ''], ['zone-away', table?.away_seconds || 180]]) {
    $(`#${id}`).disabled = !table;
    if (document.activeElement !== $(`#${id}`)) $(`#${id}`).value = value;
  }
  $('#zone-point').replaceChildren(...points.map((_, index) => new Option(`Titik ${index + 1}`, String(index))));
  editor.point = Math.max(0, Math.min(editor.point, (points.length || 1) - 1));
  $('#zone-point').value = String(editor.point);
  const point = points[editor.point];
  $('#zone-point').disabled = !point;
  for (const [key, index] of [['x', 0], ['y', 1]]) {
    $(`#zone-${key}`).disabled = !point;
    if (document.activeElement !== $(`#zone-${key}`)) $(`#zone-${key}`).value = point ? point[index].toFixed(3) : '';
  }
  $('#zone-finish').disabled = editor.draft === null || (editor.tables[editor.draft]?.[editor.area]?.length || 0) < 3;
  $('#zone-draw').disabled = !table || editor.draft !== null;
  $('#zone-clear-surface').disabled = !table?.surface?.length || editor.draft !== null;
  $('#zone-delete').disabled = !table;
  $('#zone-undo').disabled = !editor.undo.length;
  const target = editor.area === 'points' ? 'area kursi' : 'permukaan meja';
  $('#zone-instruction').textContent = editor.draft !== null ?
    `Klik sedikitnya 3 titik mengelilingi ${target}, lalu pilih Selesaikan zona.` :
    `Mengedit ${target}. Geser titik atau pilih Gambar ulang area. Kuning menandai area yang dipilih.`;
}
function drawZones() {
  if (!editor) return;
  const w = canvas.width, h = canvas.height;
  context.clearRect(0, 0, w, h); context.drawImage(editor.image, 0, 0, w, h);
  editor.tables.forEach((table, index) => {
    const points = table[editor.area] || [];
    if (!points.length) return;
    const selected = index === editor.selected, color = selected ? '#f5d773' : '#94e3c4';
    context.beginPath();
    points.forEach(([x, y], number) => number ? context.lineTo(x * w, y * h) : context.moveTo(x * w, y * h));
    if (index !== editor.draft) context.closePath();
    context.fillStyle = selected ? 'rgba(245,215,115,.15)' : 'rgba(99,190,153,.10)';
    context.fill(); context.lineWidth = Math.max(2, w / 400); context.strokeStyle = color; context.stroke();
    if (selected) points.forEach(([x, y], point) => {
      context.beginPath(); context.arc(x * w, y * h, point === editor.point ? 9 : 6, 0, Math.PI * 2);
      context.fillStyle = color; context.fill(); context.lineWidth = 2; context.strokeStyle = '#254638'; context.stroke();
    });
    const [x, y] = points[0]; context.font = `600 ${Math.max(20, w / 40)}px Manrope, sans-serif`;
    const textWidth = context.measureText(table.name || 'Meja').width;
    context.fillStyle = '#203e32'; context.fillRect(x * w, Math.max(0, y * h - 35), textWidth + 18, 32);
    context.fillStyle = 'white'; context.fillText(table.name || 'Meja', x * w + 9, Math.max(24, y * h - 12));
  });
}
$('#zone-add').addEventListener('click', () => {
  if (!editor) return;
  if (editor.draft !== null) { zoneError('Selesaikan zona yang sedang digambar sebelum menambah meja lain.'); return; }
  saveUndo(); let number = 1;
  while (editor.tables.some(table => table.name.toLocaleLowerCase() === `t${number}`)) number += 1;
  editor.area = 'points';
  editor.tables.push({name: `T${number}`, points: []}); editor.selected = editor.draft = editor.tables.length - 1; editor.point = 0;
  zoneError(); renderZoneControls(); drawZones(); canvas.focus();
});
function finishZone() {
  if (!editor || editor.draft === null) return;
  if (editor.tables[editor.draft][editor.area].length < 3) { zoneError('Gunakan sedikitnya tiga titik untuk satu area.'); return; }
  saveUndo(); editor.draft = null; zoneError(); renderZoneControls(); drawZones();
}
$('#zone-finish').addEventListener('click', finishZone);
$('#zone-delete').addEventListener('click', () => {
  if (!editor || editor.selected < 0) return;
  saveUndo();
  if (editor.draft === editor.selected) editor.draft = null;
  else if (editor.draft !== null && editor.draft > editor.selected) editor.draft -= 1;
  editor.tables.splice(editor.selected, 1); editor.selected = editor.tables.length ? Math.max(0, editor.selected - 1) : -1;
  editor.point = 0; renderZoneControls(); drawZones();
});
$('#zone-undo').addEventListener('click', () => {
  if (!editor?.undo.length) return;
  Object.assign(editor, editor.undo.pop()); editor.point = 0; zoneError(); renderZoneControls(); drawZones();
});
$('#zone-name').addEventListener('change', () => {
  const table = editor?.tables[editor.selected]; if (!table) return;
  saveUndo(); table.name = $('#zone-name').value.trim(); renderZoneControls(); drawZones();
});
$('#zone-area').addEventListener('change', () => {
  if (!editor || editor.draft !== null) return;
  editor.area = $('#zone-area').value;
  editor.point = 0;
  renderZoneControls(); drawZones();
});
$('#zone-draw').addEventListener('click', () => {
  const table = editor?.tables[editor.selected];
  if (!table || editor.draft !== null) return;
  saveUndo(); table[editor.area] = []; editor.draft = editor.selected; editor.point = 0;
  renderZoneControls(); drawZones(); canvas.focus();
});
$('#zone-clear-surface').addEventListener('click', () => {
  const table = editor?.tables[editor.selected]; if (!table) return;
  saveUndo(); table.surface = []; editor.area = 'surface'; editor.point = 0;
  renderZoneControls(); drawZones();
});
for (const id of ['zone-floor', 'zone-away']) $(`#${id}`).addEventListener('change', () => {
  const table = editor?.tables[editor.selected]; if (!table) return;
  saveUndo();
  table.floor = $('#zone-floor').value.trim();
  table.away_seconds = Number($('#zone-away').value);
});
$('#zone-point').addEventListener('change', () => { if (editor) { editor.point = Number($('#zone-point').value); renderZoneControls(); drawZones(); } });
for (const [id, axis] of [['zone-x', 0], ['zone-y', 1]]) $(`#${id}`).addEventListener('change', () => {
  const table = editor?.tables[editor.selected], value = Number($(`#${id}`).value);
  if (!table?.[editor.area]?.[editor.point]) return;
  if (!Number.isFinite(value) || value < 0 || value > 1) { zoneError('Posisi titik harus berada antara 0 dan 1.'); return; }
  saveUndo(); table[editor.area][editor.point][axis] = value; zoneError(); drawZones(); renderZoneControls();
});
function canvasPoint(event) {
  const rect = canvas.getBoundingClientRect();
  return [Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)), Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height))];
}
canvas.addEventListener('pointerdown', event => {
  if (!editor || event.button !== 0) return;
  const point = canvasPoint(event), table = editor.tables[editor.selected];
  if (editor.draft !== null) {
    if (editor.tables[editor.draft][editor.area].length >= 60) { zoneError('Maksimal 60 titik untuk satu area.'); return; }
    saveUndo(); editor.selected = editor.draft; editor.tables[editor.draft][editor.area].push(point); editor.point = editor.tables[editor.draft][editor.area].length - 1;
  } else if (table) {
    const rect = canvas.getBoundingClientRect();
    const nearest = (table[editor.area] || []).findIndex(([x, y]) => Math.hypot((x - point[0]) * rect.width, (y - point[1]) * rect.height) < 18);
    if (nearest >= 0) { saveUndo(); editor.point = nearest; editor.dragging = true; canvas.setPointerCapture(event.pointerId); }
  }
  renderZoneControls(); drawZones();
});
canvas.addEventListener('pointermove', event => {
  if (!editor?.dragging) return;
  editor.tables[editor.selected][editor.area][editor.point] = canvasPoint(event); drawZones(); renderZoneControls();
});
canvas.addEventListener('pointerup', () => { if (editor) editor.dragging = false; });
canvas.addEventListener('pointercancel', () => { if (editor) editor.dragging = false; });
canvas.addEventListener('keydown', event => {
  if (!editor) return;
  if (event.key === 'Enter') { event.preventDefault(); finishZone(); return; }
  if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
  const point = editor.tables[editor.selected]?.[editor.area]?.[editor.point]; if (!point) return;
  event.preventDefault(); saveUndo();
  const axis = ['ArrowLeft', 'ArrowRight'].includes(event.key) ? 0 : 1;
  point[axis] = Math.max(0, Math.min(1, point[axis] + (event.shiftKey ? .01 : .002) * (['ArrowLeft', 'ArrowUp'].includes(event.key) ? -1 : 1)));
  renderZoneControls(); drawZones();
});
$('#zone-save').addEventListener('click', async () => {
  if (!editor) return;
  if (editor.draft !== null && editor.tables[editor.draft][editor.area].length < 3) { zoneError('Selesaikan zona dengan sedikitnya tiga titik.'); return; }
  const button = $('#zone-save'); button.disabled = true; button.textContent = 'Menyimpan…'; zoneError();
  try {
    await api(`/api/cameras/${editor.id}/zones`, 'PUT', {source_size: editor.source_size, tables: editor.tables});
    editor.original = JSON.stringify(editor.tables); closeZones(); notify('Zona meja tersimpan.'); await refreshStatus();
  } catch (error) { zoneError(error.message); }
  finally { button.disabled = false; button.innerHTML = `${icon('check')}Simpan zona`; }
});

async function refreshStatus() {
  const result = await api('/api/status');
  applyStatus(result);
}
function applyStatus(result) {
  lastDataAt = Date.now();
  state.cameras = result.cameras;
  state.historyCameras = result.history_cameras || result.cameras;
  state.ready = true;
  if (!document.hidden) render();
}
const events = new EventSource('/api/events');
events.onmessage = event => {
  try { applyStatus(JSON.parse(event.data)); state.connected = true; $('#connection-banner').hidden = true; }
  catch { /* Pembaruan berikutnya akan mencoba data yang lengkap. */ }
};
events.onerror = () => { state.connected = false; $('#connection-banner').hidden = false; };
setInterval(() => { if (!state.connected) refreshStatus().catch(() => {}); }, 4000);
setInterval(() => {
  if (!state.connected && lastDataAt && Date.now() - lastDataAt > 6000) {
    for (const camera of state.cameras) {
      camera.phase = 'reconnecting';
      for (const table of camera.tables || []) table.status = 'offline';
    }
    if (!document.hidden) render();
  }
}, 1000);
document.addEventListener('visibilitychange', render);
setInterval(() => {
  if (location.hash === '#riwayat') loadHistory();
  else if (!$('#pantauan').hidden) loadRecent();
}, 10000);
function clock() {
  const now = new Date();
  $('#clock-time').textContent = new Intl.DateTimeFormat('id-ID', {timeZone: 'Asia/Jakarta', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false}).format(now);
  $('#clock-date').textContent = new Intl.DateTimeFormat('id-ID', {timeZone: 'Asia/Jakarta', day: 'numeric', month: 'short', year: 'numeric'}).format(now);
  $('#clock-time').dateTime = now.toISOString();
}
window.addEventListener('beforeunload', event => { if (dirty()) { event.preventDefault(); event.returnValue = ''; } });
clock(); setInterval(clock, 1000);
refreshStatus().catch(error => notify(error.message, true));
loadRecent();
