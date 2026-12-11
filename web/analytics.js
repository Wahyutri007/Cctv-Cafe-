'use strict';

(() => {
  const count = new Intl.NumberFormat('id-ID');
  const dateFormat = new Intl.DateTimeFormat('id-ID', {day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Jakarta'});
  const shortDate = new Intl.DateTimeFormat('id-ID', {day: 'numeric', month: 'short', timeZone: 'Asia/Jakarta'});
  const formatDate = (date, format = dateFormat) => format.format(new Date(`${date}T00:00:00+07:00`));
  const hourLabel = hour => `${String(hour).padStart(2, '0')}.00`;
  const timeValue = seconds => seconds == null ? '—' : duration(seconds);
  const currentPeriod = period => `${formatDate(period.from)} – ${formatDate(period.to)} WIB`;
  const modeNames = {presence: 'Presence', pose: 'Pose ketat', hybrid: 'Hybrid', unknown: 'tanpa mode tercatat'};
  const cameraFilter = $('#analysis-camera');
  const analysisFilters = $('#analysis-filters');
  const providerField = $('#ai-provider');
  const chatForm = $('#chat-form');
  const questionField = $('#chat-question');
  const chatLog = $('#chat-log');
  const chatButton = $('#send-chat');
  let report = null;
  let reportSequence = 0;
  let modelSequence = 0;
  let modelReady = false;
  let chatBusy = false;
  let chatHistory = [];
  let lastChatScope = '';

  function showError(selector, message = '') {
    const node = $(selector);
    node.textContent = message;
    node.hidden = !message;
  }

  function copyCameras() {
    const value = cameraFilter.value;
    cameraFilter.replaceChildren(new Option('Semua kamera', ''), ...state.historyCameras.map(camera =>
      new Option(camera.removed ? `${camera.name} · dihapus` : camera.name, camera.id)));
    cameraFilter.value = [...cameraFilter.options].some(option => option.value === value) ? value : '';
  }

  function dataTable(captionText, headings, data, numericFrom = 1) {
    const table = el('table', 'analysis-table');
    const caption = table.createCaption();
    caption.textContent = captionText;
    const headers = table.createTHead().insertRow();
    headings.forEach((header, index) => {
      const th = el('th', index >= numericFrom ? 'numeric' : '', header);
      th.scope = 'col';
      headers.append(th);
    });
    const body = table.createTBody();
    data.forEach(values => {
      const row = body.insertRow();
      values.forEach((value, index) => {
        const cell = el('td', index >= numericFrom ? 'numeric' : '');
        cell.append(value);
        row.append(cell);
      });
    });
    return table;
  }

  function chart(kind, values, label, caption, firstHeading) {
    const chartNode = el('div', 'bar-chart');
    chartNode.setAttribute('role', 'group');
    chartNode.setAttribute('aria-label', caption);
    const plot = el('div', 'chart-plot');
    const guides = el('div', 'chart-guides');
    guides.setAttribute('aria-hidden', 'true');
    const columns = el('div', 'chart-columns');
    columns.classList.toggle('dense', values.length > 30);
    const max = Math.max(0, ...values.map(value => value.sessions));
    const step = Math.max(1, Math.ceil(max / 3));
    const scale = el('div', 'chart-scale');
    scale.setAttribute('aria-hidden', 'true');
    for (const level of [3, 2, 1, 0]) {
      scale.append(el('span', '', count.format(step * level)));
      guides.append(el('span'));
    }
    const bars = values.map((value, index) => {
      const button = el('button', 'chart-column');
      const bar = el('span', 'chart-bar');
      button.type = 'button';
      button.tabIndex = -1;
      button.setAttribute('aria-label', `${label(value)}, ${count.format(value.sessions)} sesi`);
      button.setAttribute('aria-pressed', 'false');
      bar.style.height = `${value.sessions / (step * 3) * 100}%`;
      button.append(bar);
      button.addEventListener('click', () => select(index));
      return button;
    });
    columns.append(...bars);
    plot.append(guides, columns);
    let chosen;
    const point = $(`#${kind}-point`);
    function select(index) {
      if (chosen === index) return;
      if (chosen != null) {
        bars[chosen].tabIndex = -1;
        bars[chosen].setAttribute('aria-pressed', 'false');
      }
      chosen = index;
      bars[index].tabIndex = 0;
      bars[index].setAttribute('aria-pressed', 'true');
      point.replaceChildren(el('strong', '', `${count.format(values[index].sessions)} sesi`),
        el('span', '', kind === 'hourly' ? `Pukul ${label(values[index])} WIB` : label(values[index])));
    }
    columns.addEventListener('keydown', event => {
      const index = {ArrowLeft: chosen - 1, ArrowRight: chosen + 1, Home: 0, End: values.length - 1}[event.key];
      if (!Number.isInteger(index)) return;
      event.preventDefault();
      select(Math.max(0, Math.min(index, values.length - 1)));
      bars[chosen].focus();
    });
    select(values.findIndex(value => value.sessions === max));
    const ticks = el('div', 'chart-ticks');
    ticks.setAttribute('aria-hidden', 'true');
    ticks.append(el('span', '', label(values[0])), el('span', '', label(values[Math.floor(values.length / 2)])),
      el('span', '', label(values.at(-1))));
    chartNode.append(scale, plot, ticks);
    $(`#${kind}-chart`).replaceChildren(chartNode);
    $(`#${kind}-values`).replaceChildren(dataTable(caption, [firstHeading, 'Sesi'], values.map(value => [label(value), count.format(value.sessions)])));
  }

  $$('[data-ranking]').forEach(button => button.addEventListener('click', () => {
    $$('[data-ranking]').forEach(tab => {
      const active = tab === button;
      tab.classList.toggle('active', active);
      tab.setAttribute('aria-pressed', String(active));
      $(`#${tab.dataset.ranking}-ranking`).hidden = !active;
    });
  }));

  function showReport(result) {
    const {period, totals, quality} = result;
    $('#analysis-period').textContent = `${currentPeriod(period)} · ${period.camera_name}`;
    $('#metric-sessions').textContent = count.format(totals.sessions);
    $('#metric-previous').textContent = `${count.format(totals.previous_sessions)} pada ${period.days} hari sebelumnya`;
    $('#metric-average').textContent = timeValue(totals.average_seconds);
    $('#metric-total-duration').textContent = totals.sessions ? duration(totals.total_seconds) : '—';
    $('#metric-median').textContent = totals.median_seconds == null ? '' : `Median ${timeValue(totals.median_seconds)}`;
    $('#metric-peak').textContent = totals.peak_hours.length ? hourLabel(totals.peak_hours[0]) : '—';
    const ties = totals.peak_hours.length - 1;
    $('#metric-peak-count').textContent = totals.peak_sessions ?
      `${totals.peak_sessions} sesi${ties ? ` · ${ties} jam lain seri` : ''}` : '';
    $('#analysis-empty').hidden = totals.sessions > 0;
    chart('daily', result.daily, value => formatDate(value.date, shortDate), 'Catatan harian', 'Tanggal mulai');
    chart('hourly', result.hourly, value => hourLabel(value.hour), 'Catatan per jam', 'Jam mulai WIB');
    const counters = row => [count.format(row.sessions), timeValue(row.average_seconds), timeValue(row.total_seconds)];
    const headers = ['Sesi', 'Rata-rata', 'Total durasi'];
    $('#camera-ranking').replaceChildren(result.by_camera.length ? dataTable('Per kamera', ['Kamera', ...headers],
      result.by_camera.map(row => [row.camera_name, ...counters(row)])) : el('p', 'subtle', 'Perbandingan kamera muncul setelah ada sesi.'));
    const tableRows = result.by_table.map(row => {
      const name = el('div', 'analysis-table-name');
      name.append(el('strong', '', row.table), el('small', '', row.camera_name));
      return [name, ...counters(row)];
    });
    $('#table-ranking').replaceChildren(tableRows.length ? dataTable('Per meja', ['Meja', ...headers], tableRows) :
      el('p', 'subtle', 'Peringkat meja muncul setelah ada sesi.'));
    const modes = Object.entries(quality.modes).map(([mode, value]) => `${count.format(value)} ${modeNames[mode]}`).join(', ');
    $('#analysis-quality').textContent = [
      `${totals.days_with_sessions} dari ${period.days} hari memiliki catatan sesi.`,
      quality.interrupted_sessions ? `${quality.interrupted_sessions} sesi ditutup saat program berhenti.` : '',
      quality.invalid_rows ? `${quality.invalid_rows} baris tidak valid dilewati.` : '',
      quality.read_errors ? `${quality.read_errors} CSV tidak bisa dibaca.` : '',
      modes ? `Mode sesi tercatat: ${modes}.` : '',
    ].filter(Boolean).join(' ');
    $('#assistant-context').textContent = `${period.camera_name} · ${currentPeriod(period)} · ${count.format(totals.sessions)} sesi`;
  }

  function syncChatControls() {
    chatButton.disabled = !report || !modelReady || chatBusy;
    providerField.disabled = chatBusy;
    $('#clear-chat').disabled = chatBusy || !chatLog.childElementCount;
    $$('[data-question]').forEach(button => { button.disabled = chatButton.disabled; });
  }

  async function refreshReport() {
    const sequence = ++reportSequence;
    const query = new URLSearchParams({days: $('#analysis-days').value});
    if (cameraFilter.value) query.set('camera_id', cameraFilter.value);
    report = null;
    $('#analysis-data').setAttribute('aria-busy', 'true');
    $('#assistant-context').textContent = 'Memuat periode data…';
    showError('#analysis-error');
    syncChatControls();
    try {
      const result = await api(`/api/analytics?${query}`);
      if (sequence !== reportSequence) return;
      report = result;
      showReport(result);
    } catch (error) {
      if (sequence !== reportSequence) return;
      $('#assistant-context').textContent = 'Ringkasan analitik tidak tersedia.';
      showError('#analysis-error', error.message);
    } finally {
      if (sequence === reportSequence) {
        $('#analysis-data').setAttribute('aria-busy', 'false');
        syncChatControls();
      }
    }
  }

  async function checkModel() {
    const sequence = ++modelSequence;
    modelReady = false;
    $('#check-ai').disabled = true;
    $('#ai-status').textContent = 'Memeriksa layanan AI…';
    syncChatControls();
    try {
      const service = await api(`/api/ai/status?provider=${providerField.value}`);
      if (sequence !== modelSequence) return;
      modelReady = service.ready;
      $('#ai-status').textContent = `${service.model} · ${service.message}`;
    } catch (error) {
      if (sequence !== modelSequence) return;
      $('#ai-status').textContent = error.message;
    }
    $('#check-ai').disabled = false;
    syncChatControls();
  }

  function appendMessage(role, author, message, context = '') {
    const entry = el('article', `chat-message ${role}`);
    entry.append(el('strong', '', author), el('p', '', message));
    if (context) entry.append(el('small', '', context));
    chatLog.hidden = false;
    chatLog.append(entry);
    chatLog.scrollTop = chatLog.scrollHeight;
    return entry;
  }

  chatForm.addEventListener('submit', async event => {
    event.preventDefault();
    const question = questionField.value.trim();
    if (!question || !report || !modelReady || chatBusy) return;
    const {days, camera_id, from, to} = report.period;
    const provider = providerField.value;
    const scope = JSON.stringify([days, camera_id, from, to, provider]);
    if (scope !== lastChatScope) chatHistory = [];
    lastChatScope = scope;
    chatBusy = true;
    showError('#chat-error');
    appendMessage('user', 'Anda', question);
    const pending = appendMessage('assistant', 'Asisten', 'Membaca ringkasan sesi…');
    questionField.value = '';
    chatButton.textContent = 'Menyiapkan jawaban…';
    syncChatControls();
    try {
      const result = await api('/api/ai/chat', 'POST', {question, provider, days, camera_id, history: chatHistory});
      pending.remove();
      appendMessage('assistant', result.model, result.answer,
        `${result.provider} · ${result.period.camera_name} · ${currentPeriod(result.period)} · ${count.format(result.sessions)} sesi`);
      chatHistory = [...chatHistory, {role: 'user', content: question}, {role: 'assistant', content: result.answer.slice(0, 2000)}].slice(-6);
    } catch (error) {
      pending.remove();
      questionField.value = question;
      showError('#chat-error', error.message);
    } finally {
      chatBusy = false;
      chatButton.textContent = 'Kirim pertanyaan';
      syncChatControls();
    }
  });

  $$('[data-question]').forEach(button => button.addEventListener('click', () => {
    questionField.value = button.dataset.question;
    chatForm.requestSubmit();
  }));
  $('#clear-chat').addEventListener('click', () => {
    chatHistory = [];
    chatLog.replaceChildren();
    chatLog.hidden = true;
    questionField.value = '';
    showError('#chat-error');
    syncChatControls();
    questionField.focus();
  });
  const assistant = $('#assistant-panel');
  const chatToggle = $('#analysis-jump');
  function showChat(open) {
    assistant.hidden = !open;
    chatToggle.setAttribute('aria-expanded', String(open));
    chatToggle.textContent = open ? 'Tutup asisten' : 'Tanya AI';
    if (open) {
      assistant.scrollIntoView({block: 'nearest'});
      $('#close-chat').focus({preventScroll: true});
      checkModel();
    } else {
      chatToggle.focus();
    }
  }
  chatToggle.addEventListener('click', () => showChat(assistant.hidden));
  $('#close-chat').addEventListener('click', () => showChat(false));
  assistant.addEventListener('keydown', event => { if (event.key === 'Escape') showChat(false); });
  analysisFilters.addEventListener('submit', event => { event.preventDefault(); refreshReport(); });
  $('#analysis-days').addEventListener('change', refreshReport);
  cameraFilter.addEventListener('change', refreshReport);
  providerField.addEventListener('change', checkModel);
  $('#check-ai').addEventListener('click', checkModel);
  document.addEventListener('cameras-updated', copyCameras);
  function openAnalytics() {
    if (location.hash !== '#analitik') return;
    copyCameras();
    refreshReport();
    if (!assistant.hidden) checkModel();
  }
  window.addEventListener('hashchange', openAnalytics);
  openAnalytics();
})();
