'use strict';

const labels = {occupied: 'Terisi', away: 'Ditinggal sebentar', dirty: 'Kosong perlu dibersihkan',
  ready: 'Siap digunakan', unknown: 'Belum dapat dipastikan'};
const phases = {online: 'Langsung', paused: 'Pemantauan dijeda', stopped: 'Kamera dihentikan',
  starting: 'Memuat kamera…', error: 'Kamera tidak tersedia', reconnecting: 'Menyambungkan ulang…',
  setup_needed: 'Zona meja belum diatur'};
const $ = selector => document.querySelector(selector);
const shellHost = document.querySelector('#availability-host');
const visible = () => !document.hidden && (!shellHost || !shellHost.hidden);
const views = new Map();
const seen = new Set();
let cameras = [], lastSuccess = 0, initialized = false, pending = false;

function node(tag, className, text = '') {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
}

function svgNode(tag, attributes) {
  const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  return element;
}

function duration(seconds) {
  const value = Math.max(0, Math.floor(Number(seconds) || 0));
  return [Math.floor(value / 3600), Math.floor(value / 60) % 60, value % 60]
    .map(part => String(part).padStart(2, '0')).join(':');
}

function makeCamera(camera) {
  const card = node('article', 'display-camera');
  const header = node('header', 'camera-heading');
  const heading = node('div', 'camera-location');
  const title = node('h2', '');
  const name = node('p', 'camera-name');
  const state = node('span', 'camera-state');
  const stage = node('div', 'camera-stage');
  const image = node('img', 'camera-image');
  const overlay = svgNode('svg', {class: 'camera-zones', viewBox: '0 0 1000 1000',
    preserveAspectRatio: 'none', 'aria-hidden': 'true'});
  const zoneLabels = node('div', 'camera-zone-labels');
  zoneLabels.setAttribute('aria-hidden', 'true');
  const placeholder = node('p', 'camera-placeholder', 'Menghubungkan gambar…');
  const summary = node('p', 'camera-summary');
  const tableList = node('div', 'camera-tables');
  const view = {card, title, name, state, stage, image, overlay, zoneLabels, placeholder, summary, tableList,
    generation: null, loaded: false, failed: false, retryAt: 0, selected: null, signature: ''};
  image.alt = `Gambar CCTV ${camera.name}`;
  image.decoding = 'async';
  image.addEventListener('load', () => {
    if (view.generation === null) return;
    view.loaded = true;
    view.failed = false;
    draw();
  });
  image.addEventListener('error', () => {
    if (view.generation === null) return;
    view.loaded = false;
    view.failed = true;
    view.generation = null;
    view.retryAt = Date.now() + 3000;
    draw();
  });
  heading.append(title, name);
  header.append(heading, state);
  stage.append(image, overlay, zoneLabels, placeholder);
  card.append(header, stage, summary, tableList);
  $('#display-cameras').append(card);
  views.set(camera.id, view);
  return view;
}

function updateStream(camera, view, stale) {
  const streaming = !stale && visible() && camera.frame_seq > 0 &&
    ['online', 'setup_needed'].includes(camera.phase);
  if (!streaming) {
    view.generation = null;
    view.loaded = false;
    view.failed = false;
    if (view.image.hasAttribute('src')) view.image.removeAttribute('src');
  } else if (view.generation !== camera.generation && Date.now() >= view.retryAt) {
    view.generation = camera.generation;
    view.loaded = false;
    view.image.src = `/api/cameras/${encodeURIComponent(camera.id)}/stream?annotations=false&v=${camera.generation}&t=${Date.now()}`;
  }
  view.stage.style.aspectRatio = camera.source_size.join(' / ');
  view.image.hidden = view.overlay.hidden = view.zoneLabels.hidden = !view.loaded;
  view.placeholder.hidden = view.loaded;
  if (stale) view.placeholder.textContent = 'Data terputus. Menunggu pemantauan kembali.';
  else if (!streaming) view.placeholder.textContent = phases[camera.phase] || 'Gambar kamera belum tersedia.';
  else view.placeholder.textContent = view.failed ? 'Menyambungkan ulang gambar…' : 'Menghubungkan gambar…';
  const live = streaming && view.loaded && camera.phase === 'online';
  view.state.textContent = live ? 'Langsung' : stale ? 'Koneksi terputus' :
    !view.loaded && streaming ? 'Menghubungkan…' : phases[camera.phase] || 'Belum tersedia';
  view.state.classList.toggle('live', live);
  return live;
}

function renderTables(view, tables, highlighted) {
  const signature = JSON.stringify([tables.map(table =>
    [table.id, table.name, table.floor, table.status, table.polygon, table.session_active,
      Math.floor(table.elapsed)]), [...highlighted], view.selected]);
  view.card.classList.toggle('new-ready', tables.some(table => highlighted.has(table.id)));
  view.summary.textContent = `${tables.filter(table => table.status === 'ready').length} dari ${tables.length} meja siap`;
  if (view.signature === signature) return;
  view.signature = signature;
  const focused = view.tableList.contains(document.activeElement) ? document.activeElement.dataset.tableId : null;
  const polygons = [], captions = [], rows = [];
  for (const table of tables) {
    const selected = view.selected === table.id;
    const fresh = highlighted.has(table.id);
    const showDuration = table.session_active && ['occupied', 'away'].includes(table.status);
    if (table.polygon?.length >= 3) {
      const polygon = svgNode('polygon', {
        points: table.polygon.map(([x, y]) => `${x * 1000},${y * 1000}`).join(' '),
        class: `zone-shape ${table.status}${selected ? ' selected' : ''}${fresh ? ' new-ready' : ''}`,
        'vector-effect': 'non-scaling-stroke',
      });
      polygons.push(polygon);
      const caption = node('span', `zone-label ${table.status}${fresh ? ' new-ready' : ''}`);
      const left = Math.min(...table.polygon.map(([x]) => x)) * 100;
      const top = Math.min(...table.polygon.map(([, y]) => y)) * 100;
      caption.style.left = `${Math.max(2, Math.min(64, left))}%`;
      caption.style.top = `${Math.max(2, Math.min(showDuration ? 64 : 78, top))}%`;
      caption.append(node('strong', '', table.name), node('span', '', labels[table.status]));
      if (showDuration) caption.append(node('span', 'zone-duration', duration(table.elapsed)));
      captions.push(caption);
    }
    const row = node('button', `display-table ${table.status}${fresh ? ' new-ready' : ''}`);
    row.type = 'button';
    row.dataset.tableId = table.id;
    row.title = table.reason || labels[table.status];
    row.setAttribute('aria-pressed', String(selected));
    const sessionLabel = showDuration ? ` Durasi sesi ${duration(table.elapsed)}${table.status === 'away' ? ', berhenti sementara' : ''}.` : '';
    row.setAttribute('aria-label', `${table.name}, ${table.floor}, ${labels[table.status]}.${sessionLabel} Sorot zona di kamera.`);
    const status = node('span', `table-status ${table.status}`);
    const dot = node('i', `dot ${table.status}`);
    dot.setAttribute('aria-hidden', 'true');
    status.append(dot, node('span', '', labels[table.status]));
    const details = node('span', 'table-status-details');
    details.append(status);
    if (showDuration) details.append(node('span', 'table-duration', duration(table.elapsed)));
    row.append(node('span', 'table-name', table.name), details);
    row.addEventListener('click', () => {
      view.selected = selected ? null : table.id;
      draw();
      view.tableList.querySelectorAll('button')[tables.indexOf(table)]?.focus({preventScroll: true});
    });
    rows.push(row);
  }
  view.overlay.replaceChildren(...polygons);
  view.zoneLabels.replaceChildren(...captions);
  view.tableList.replaceChildren(...rows);
  if (focused) rows.find(row => row.dataset.tableId === focused)?.focus({preventScroll: true});
}

function draw() {
  const stale = Date.now() - lastSuccess > 8000;
  const wanted = new Set(cameras.map(camera => camera.id));
  for (const [id, view] of views) {
    if (wanted.has(id)) continue;
    view.generation = null;
    view.image.removeAttribute('src');
    view.card.remove();
    views.delete(id);
  }
  const highlights = [], available = [];
  for (const camera of cameras) {
    const view = views.get(camera.id) || makeCamera(camera);
    const live = updateStream(camera, view, stale);
    const floors = [...new Set(camera.tables.map(table => table.floor))];
    view.title.textContent = floors.join(' · ') || `Area ${camera.name}`;
    view.name.textContent = camera.name;
    view.name.hidden = view.title.textContent === camera.name || view.title.textContent === `Area ${camera.name}`;
    const tables = camera.tables.map(table => live ? table : {...table, status: 'unknown', ready_at: null});
    available.push(...tables);
    const highlighted = new Set(tables.filter(table => table.status === 'ready' && table.ready_at &&
      !seen.has(table.id + table.ready_at) && Date.now() - table.ready_at < 20000).map(table => table.id));
    highlights.push(...tables.filter(table => highlighted.has(table.id)));
    renderTables(view, tables, highlighted);
  }
  $('#ready-count').textContent = String(available.filter(table => table.status === 'ready').length);
  if (stale) $('#display-updated').textContent = 'Menunggu data terbaru. Ketersediaan belum dapat dipastikan.';
  $('#ready-announcement').hidden = !highlights.length;
  $('#ready-announcement').textContent = highlights.length ?
    'Baru siap · ' + highlights.map(table => `${table.floor} · ${table.name}`).join(' / ') : '';
  $('#display-empty').hidden = cameras.length > 0;
}

async function refresh() {
  if (pending || !visible()) return;
  pending = true;
  try {
    const response = await fetch('/api/display', {cache: 'no-store', signal: AbortSignal.timeout(5000)});
    if (!response.ok) throw new Error('Pemantauan belum tersedia.');
    const result = await response.json();
    if (!Array.isArray(result.cameras)) throw new Error('Informasi kamera belum tersedia.');
    cameras = result.cameras;
    if (!initialized) cameras.forEach(camera => camera.tables.forEach(table => {
      if (table.ready_at) seen.add(table.id + table.ready_at);
    }));
    initialized = true;
    lastSuccess = Date.now();
    $('#display-updated').textContent = 'Diperbarui ' + new Intl.DateTimeFormat('id-ID', {
      hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: 'Asia/Jakarta',
    }).format(new Date(result.updated_at));
    draw();
  } catch {
    draw();
  } finally {
    pending = false;
  }
}

$('#fullscreen').addEventListener('click', async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await (shellHost || document.documentElement).requestFullscreen();
  } catch {
    $('#display-updated').textContent = 'Gunakan F11 untuk layar penuh pada browser ini.';
  }
});
document.addEventListener('fullscreenchange', () => {
  const active = Boolean(document.fullscreenElement);
  $('#fullscreen').textContent = active ? 'Keluar layar penuh' : 'Layar penuh';
  $('#fullscreen').setAttribute('aria-pressed', String(active));
});
function tick() {
  $('#display-clock').textContent = new Intl.DateTimeFormat('id-ID', {
    hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Jakarta',
  }).format(new Date());
  draw();
}
document.addEventListener('visibilitychange', () => {
  if (document.hidden) draw();
  else refresh();
});
if (shellHost) window.addEventListener('cafe:viewchange', () => { if (visible()) refresh(); else draw(); });
tick();
refresh();
setInterval(tick, 1000);
setInterval(refresh, 3000);
