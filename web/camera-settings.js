'use strict';

(() => {
  const cameraForm = $('#add-camera');
  const addTrigger = $('#show-add-camera');
  const sourceType = $('#camera-source-type');
  const indexInput = $('#camera-source-index');
  const streamInput = $('#camera-source-url');
  const devicesField = $('#discovered-camera');
  const scanButton = $('#scan-cameras');
  const networkField = $('#discovered-network-camera');
  const networkButton = $('#scan-network-cameras');
  const onvifUser = $('#onvif-username');
  const onvifPassword = $('#onvif-password');
  const bluetoothField = $('#discovered-bluetooth');
  const bluetoothScan = $('#scan-bluetooth');
  const bluetoothPair = $('#pair-bluetooth');
  const bluetoothStatus = $('#bluetooth-status');
  const replaceSource = $('#replace-camera-source');
  const save = $('#save-new-camera');
  const cancel = $('#cancel-add-camera');
  const startCamera = $('#camera-start-on-add');
  let devices = [];
  let networkDevices = new Map();
  let bluetoothDevices = new Map();
  let bluetoothBusy = false;
  let lastDiscoveredUrl = '';
  let scanComplete = false;
  let editing = null;
  let saving = false;

  function showFormError(message = '') {
    const node = $('#add-camera-error');
    node.textContent = message;
    node.hidden = !message;
  }

  function changeSourceType() {
    const sourceEditable = !editing || replaceSource.checked;
    const webcam = sourceEditable && sourceType.value === 'usb';
    const network = sourceEditable && sourceType.value === 'network';
    const bluetooth = sourceEditable && sourceType.value === 'bluetooth';
    const onvif = network && networkDevices.get(networkField.value)?.kind === 'onvif';
    const showUrl = bluetooth || (network && !onvif);
    $('#camera-type-field').hidden = !sourceEditable;
    $('#replace-camera-note').hidden = !editing || !sourceEditable;
    $('#camera-index-field').hidden = $('#camera-backend-field').hidden = !webcam;
    $('#camera-discovery').hidden = !webcam;
    $('#network-discovery').hidden = !network;
    $('#bluetooth-discovery').hidden = !bluetooth;
    $('#onvif-login').hidden = !onvif;
    onvifUser.disabled = onvifPassword.disabled = !onvif;
    $('#camera-stream-field').hidden = !showUrl;
    indexInput.required = webcam;
    indexInput.disabled = !webcam;
    streamInput.required = showUrl;
    streamInput.disabled = !showUrl;
  }

  function chooseNetworkDevice() {
    const device = networkDevices.get(networkField.value);
    onvifUser.value = onvifPassword.value = '';
    if (streamInput.value === lastDiscoveredUrl) streamInput.value = '';
    lastDiscoveredUrl = device?.url || '';
    if (lastDiscoveredUrl) streamInput.value = lastDiscoveredUrl;
    if (device && !$('#camera-name').value.trim()) $('#camera-name').value = device.name;
    changeSourceType();
  }

  async function scanNetwork() {
    if (networkButton.disabled) return;
    networkButton.disabled = true;
    const status = $('#network-scan-result');
    status.textContent = 'Mencari ONVIF dan stream yang diumumkan di jaringan…';
    try {
      const result = await api('/api/cameras/network/scan', 'POST');
      networkDevices = new Map(result.devices.map(device => [device.id, device]));
      networkField.replaceChildren(new Option('Masukkan URL manual', ''), ...result.devices.map(device =>
        new Option(`${device.name} · ${device.host} · ${device.kind === 'onvif' ? 'ONVIF' : 'Stream'}`, device.id)
      ));
      networkField.disabled = !result.devices.length;
      if (sourceType.value === 'network') chooseNetworkDevice();
      status.textContent = result.message;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      networkButton.disabled = false;
    }
  }
  networkButton.addEventListener('click', scanNetwork);
  networkField.addEventListener('change', chooseNetworkDevice);

  function bluetoothLabel(device) {
    const state = device.connected ? 'Terhubung' : device.paired ? 'Dipasangkan' :
      device.present ? 'Terdeteksi' : 'Bisa dipasangkan';
    return `${device.name} · ${device.protocol} · ${state}`;
  }

  function syncBluetooth() {
    const selected = bluetoothDevices.get(bluetoothField.value);
    bluetoothField.disabled = bluetoothBusy || !bluetoothDevices.size;
    bluetoothScan.disabled = bluetoothBusy;
    bluetoothPair.disabled = bluetoothBusy || !selected?.can_pair || selected.paired;
  }

  bluetoothScan.addEventListener('click', async () => {
    bluetoothBusy = true;
    syncBluetooth();
    bluetoothStatus.textContent = 'Mencari perangkat yang dapat ditemukan Windows…';
    try {
      const result = await api('/api/cameras/bluetooth/scan', 'POST');
      bluetoothDevices = new Map(result.devices.map(device => [device.id, device]));
      bluetoothField.replaceChildren(new Option('Pilih perangkat', ''), ...result.devices.map(device =>
        new Option(bluetoothLabel(device), device.id)));
      bluetoothStatus.textContent = result.message;
    } catch (error) {
      bluetoothStatus.textContent = error.message;
    } finally {
      bluetoothBusy = false;
      syncBluetooth();
    }
  });

  bluetoothField.addEventListener('change', () => {
    const selected = bluetoothDevices.get(bluetoothField.value);
    if (selected && !$('#camera-name').value.trim()) $('#camera-name').value = selected.name;
    syncBluetooth();
  });

  bluetoothPair.addEventListener('click', async () => {
    const id = bluetoothField.value;
    const selected = bluetoothDevices.get(id);
    if (!selected || bluetoothBusy) return;
    bluetoothBusy = true;
    bluetoothStatus.textContent = 'Konfirmasikan pemasangan di Windows dan perangkat jika diminta.';
    syncBluetooth();
    try {
      await api('/api/cameras/bluetooth/pair', 'POST', {id});
      selected.paired = true;
      const option = [...bluetoothField.options].find(item => item.value === id);
      if (option) option.textContent = bluetoothLabel(selected);
      bluetoothStatus.textContent = 'Perangkat dipasangkan. Sambungkan PAN di Windows, lalu masukkan URL video.';
    } catch (error) {
      bluetoothStatus.textContent = error.message;
    } finally {
      bluetoothBusy = false;
      syncBluetooth();
    }
  });

  function showDevices() {
    const selected = devicesField.value;
    const used = new Set(state.cameras.filter(camera => camera.id !== editing?.id).map(camera => camera.source));
    devicesField.replaceChildren(new Option('Pilih perangkat', ''), ...devices.map((device, index) => {
      const taken = used.has(String(device.index));
      const backend = device.backend === 'dshow' ? 'DirectShow' : 'MSMF';
      const option = new Option(`${device.name} · ${backend} · indeks ${device.index}${taken ? ' · terdaftar' : ''}`, String(index));
      option.disabled = taken;
      return option;
    }));
    devicesField.disabled = !devices.length;
    const option = [...devicesField.options].find(option => option.value === selected && !option.disabled);
    devicesField.value = option?.value || '';
  }
  function showIndexHint() {
    const index = indexInput.value;
    const backend = $('#camera-new-backend').value;
    const found = devices.some(device => String(device.index) === index &&
      (backend === 'auto' || backend === 'any' || backend === device.backend));
    $('#camera-source-hint').textContent = scanComplete && index && !found ?
      `Indeks ${index} tidak muncul pada backend ini. Pindai ulang setelah menyambungkan webcam.` :
      'Pilih dari hasil pindai atau masukkan indeks secara manual.';
  }
  async function scanCameras() {
    if (scanButton.disabled) return;
    scanButton.disabled = true;
    $('#scan-result').textContent = 'Membaca perangkat video Windows…';
    try {
      const result = await api('/api/cameras/devices');
      devices = result.devices;
      scanComplete = true;
      $('#scan-result').textContent = result.message;
      devicesField.value = '';
      showDevices();
    } catch (error) {
      devices = [];
      scanComplete = false;
      showDevices();
      $('#scan-result').textContent = error.message;
    } finally {
      scanButton.disabled = false;
      showIndexHint();
    }
  }
  scanButton.addEventListener('click', scanCameras);
  devicesField.addEventListener('change', () => {
    if (!devicesField.value) return;
    const device = devices[Number(devicesField.value)];
    indexInput.value = device.index;
    $('#camera-new-backend').value = device.backend;
    if (!$('#camera-name').value.trim()) $('#camera-name').value = device.name.slice(0, 50);
    showIndexHint();
  });
  function setManualDevice() {
    devicesField.value = '';
    showIndexHint();
  }
  indexInput.addEventListener('input', setManualDevice);
  $('#camera-new-backend').addEventListener('change', setManualDevice);
  document.addEventListener('cameras-updated', () => { if (!cameraForm.hidden) showDevices(); });

  function openCameraForm(camera = null) {
    editing = camera;
    cameraForm.reset();
    showFormError();
    $('#edit-source').hidden = !camera;
    $('#camera-form-title').textContent = camera ? 'Edit kamera' : 'Daftarkan sumber kamera';
    save.textContent = camera ? 'Simpan perubahan' : 'Simpan kamera';
    if (camera) {
      const usb = /^\d+$/.test(camera.source);
      $('#camera-name').value = camera.name;
      $('#current-source').textContent = `Sumber saat ini · ${camera.source}${usb ? ` · ${camera.backend.toUpperCase()}` : ''}`;
      sourceType.value = usb ? 'usb' : 'network';
      indexInput.value = usb ? camera.source : '';
      $('#camera-new-backend').value = camera.backend;
      $('#camera-new-mode').value = camera.mode;
      startCamera.checked = !['stopped', 'error'].includes(camera.phase);
    }
    cameraForm.hidden = false;
    addTrigger.setAttribute('aria-expanded', String(!camera));
    changeSourceType();
    showDevices();
    if (!camera) scanCameras();
    cameraForm.scrollIntoView({block: 'nearest'});
    $('#camera-name').focus({preventScroll: true});
  }

  function closeCameraForm() {
    cameraForm.reset();
    cameraForm.hidden = true;
    addTrigger.setAttribute('aria-expanded', 'false');
    const editRow = editing ? settingsRows.get(editing.id) : null;
    editing = null;
    (editRow && !editRow.hidden ? $('.camera-edit', editRow) : addTrigger).focus();
  }

  addTrigger.addEventListener('click', () => {
    if (saving) return;
    if (cameraForm.hidden || editing) openCameraForm();
    else closeCameraForm();
  });
  document.addEventListener('edit-camera', event => {
    const camera = currentCamera(event.detail);
    if (!saving && camera) openCameraForm(camera);
  });
  cancel.addEventListener('click', closeCameraForm);
  replaceSource.addEventListener('change', () => {
    changeSourceType();
    if (replaceSource.checked && sourceType.value === 'usb') scanCameras();
  });
  sourceType.addEventListener('change', () => {
    changeSourceType();
    if (sourceType.value === 'usb') scanCameras();
  });
  cameraForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (saving) return;
    const target = editing;
    saving = true;
    save.disabled = cancel.disabled = true;
    save.textContent = 'Menyimpan…';
    showFormError();
    try {
      const webcam = sourceType.value === 'usb';
      const onvif = sourceType.value === 'network' && networkDevices.get(networkField.value)?.kind === 'onvif';
      const payload = {name: $('#camera-name').value.trim(), mode: $('#camera-new-mode').value, start: startCamera.checked};
      if (!target || replaceSource.checked) {
        payload.backend = $('#camera-new-backend').value;
        if (onvif) payload.onvif = {id: networkField.value, username: onvifUser.value, password: onvifPassword.value};
        else payload.source = webcam ? indexInput.value : streamInput.value.trim();
      }
      const path = target ? `/api/cameras/${target.id}` : '/api/cameras';
      const result = await api(path, target ? 'PATCH' : 'POST', payload);
      const index = state.cameras.findIndex(camera => camera.id === result.camera.id);
      if (index === -1) state.cameras.push(result.camera);
      else state.cameras[index] = result.camera;
      if (!target) {
        state.camera = result.camera.id;
        state.table = null;
        state.all = false;
        state.settingsPage = Math.ceil(state.cameras.length / settingPageSize);
        syncUrl();
      }
      render();
      closeCameraForm();
      notify(target ? `Perubahan ${result.camera.name} tersimpan.` :
        `${result.camera.name} tersimpan. Buka Pantauan untuk melihat gambar dan mengatur zona.`);
      refreshStatus().catch(() => {});
    } catch (error) {
      showFormError(error.message);
    } finally {
      saving = false;
      save.disabled = cancel.disabled = false;
      save.textContent = editing ? 'Simpan perubahan' : 'Simpan kamera';
    }
  });
})();
