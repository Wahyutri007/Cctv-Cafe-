"""Pemindaian dan pemasangan Bluetooth melalui Windows."""
import asyncio
import sys
import time
from contextlib import suppress
from uuid import uuid4


PROTOCOLS = {"Classic": "e0cbf06c-cd8b-4647-bb8a-263b43f0f974",
             "LE": "bb7bb05e-5972-42b5-94fc-76eaa7084d49"}
PRESENT = "System.Devices.Aep.IsPresent"
CONNECTED = "System.Devices.Aep.IsConnected"
PROPERTIES = [PRESENT, CONNECTED]


class BluetoothError(RuntimeError):
    pass


async def _radio_status():
    if sys.platform != "win32":
        return "unsupported", "Pemindai Bluetooth tersedia di Windows."
    from winrt.windows.devices.radios import Radio, RadioKind, RadioState

    radios = await asyncio.wait_for(Radio.get_radios_async(), timeout=5)
    bluetooth = [radio for radio in radios if radio.kind == RadioKind.BLUETOOTH]
    if not bluetooth:
        return "unavailable", "Windows belum mendeteksi adaptor Bluetooth."
    if not any(radio.state == RadioState.ON for radio in bluetooth):
        return "off", "Aktifkan Bluetooth di Windows, lalu pindai ulang."
    return "on", ""


def _property(device, key):
    from winrt.system import unbox_boolean

    try:
        value = device.properties[key]
        return value if isinstance(value, bool) else unbox_boolean(value)
    except (KeyError, OSError, TypeError):
        return False


async def _discover_devices():
    from winrt.windows.devices.enumeration import DeviceInformation, DeviceInformationKind, DeviceWatcherStatus

    loop = asyncio.get_running_loop()
    devices = {}
    watchers = []

    def add(device, protocol):
        if len(devices) < 100 or device.id in devices:
            devices[device.id] = device, protocol

    def update(change):
        found = devices.get(change.id)
        if found:
            found[0].update(change)

    try:
        for protocol, guid in PROTOCOLS.items():
            selector = f'System.Devices.Aep.ProtocolId:="{{{guid}}}"'
            watcher = DeviceInformation.create_watcher(selector, PROPERTIES, DeviceInformationKind.ASSOCIATION_ENDPOINT)
            added = watcher.add_added(lambda _sender, device, kind=protocol: loop.call_soon_threadsafe(add, device, kind))
            updated = watcher.add_updated(lambda _sender, change: loop.call_soon_threadsafe(update, change))
            removed = watcher.add_removed(lambda _sender, change: loop.call_soon_threadsafe(devices.pop, change.id, None))
            watchers.append((watcher, added, updated, removed))
            watcher.start()
        await asyncio.sleep(11)
        if all(watcher.status == DeviceWatcherStatus.ABORTED for watcher, *_ in watchers):
            raise BluetoothError("Windows menghentikan pemindaian Bluetooth. Periksa pengaturan lalu coba lagi.")
        result = []
        for device, protocol in devices.values():
            paired, can_pair = device.pairing.is_paired, device.pairing.can_pair
            connected, present = _property(device, CONNECTED), _property(device, PRESENT)
            if paired or present or connected or can_pair:
                name = " ".join(device.name.split()).replace(" [", " (")[:50] or "Perangkat tanpa nama"
                result.append((device.id, {"name": name, "protocol": protocol, "present": present,
                                           "connected": connected, "paired": paired, "can_pair": can_pair}))
        return sorted(result, key=lambda item: (
            not item[1]["connected"], not item[1]["present"], not item[1]["paired"], item[1]["name"].casefold()))
    finally:
        for watcher, added, updated, removed in watchers:
            watcher.remove_added(added)
            watcher.remove_updated(updated)
            watcher.remove_removed(removed)
            if watcher.status in (DeviceWatcherStatus.STARTED, DeviceWatcherStatus.ENUMERATION_COMPLETED):
                with suppress(OSError):
                    watcher.stop()


async def _pair_device(device_id):
    from winrt.windows.devices.enumeration import DeviceInformation, DeviceInformationKind, DevicePairingResultStatus

    device = await asyncio.wait_for(
        DeviceInformation.create_from_id_async(device_id, PROPERTIES, DeviceInformationKind.ASSOCIATION_ENDPOINT),
        timeout=8,
    )
    if device is None or not (device.pairing.can_pair or device.pairing.is_paired):
        raise BluetoothError("Perangkat tidak siap dipasangkan. Aktifkan mode dapat ditemukan lalu pindai ulang.")
    if not device.pairing.is_paired:
        operation = device.pairing.pair_async()
        try:
            result = await asyncio.wait_for(operation, timeout=45)
        except TimeoutError:
            with suppress(OSError):
                operation.cancel()
            raise BluetoothError("Waktu konfirmasi habis. Coba lagi dan terima permintaan di Windows dan perangkat.") from None
        if result.status not in (DevicePairingResultStatus.PAIRED, DevicePairingResultStatus.ALREADY_PAIRED):
            raise BluetoothError("Pemasangan belum berhasil. Periksa permintaan izin di Windows dan perangkat.")
    return True


class BluetoothCameras:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.devices = {}
        self.expires = 0.0

    async def scan(self):
        if self.lock.locked():
            raise BluetoothError("Bluetooth sedang memindai atau memasangkan perangkat.")
        async with self.lock:
            try:
                radio, message = await _radio_status()
                if radio != "on":
                    self.devices = {}
                    return {"radio": radio, "message": message, "devices": []}
                discovered = await _discover_devices()
            except (ImportError, OSError, TimeoutError) as exc:
                raise BluetoothError("Pemindai Bluetooth Windows belum tersedia. Periksa adaptor dan pengaturan Bluetooth.") from exc
            devices = []
            self.devices = {}
            for device_id, details in discovered[:50]:
                key = uuid4().hex
                self.devices[key] = device_id
                devices.append(dict(details, id=key))
            self.expires = time.monotonic() + 300
            message = (f"{len(devices)} perangkat dilaporkan Windows." if devices else
                       "Belum ada perangkat ditemukan. Aktifkan mode dapat ditemukan lalu pindai ulang.")
            return {"radio": "on", "message": message, "devices": devices}

    async def pair(self, key):
        if self.lock.locked():
            raise BluetoothError("Bluetooth sedang memindai atau memasangkan perangkat.")
        async with self.lock:
            device = self.devices.get(key)
            if device is None or time.monotonic() > self.expires:
                raise BluetoothError("Pindai ulang lalu pilih perangkat yang akan dipasangkan.")
            try:
                return await _pair_device(device)
            except (ImportError, OSError, TimeoutError) as exc:
                raise BluetoothError("Windows tidak dapat memasangkan perangkat. Periksa adaptor dan ulangi pemindaian.") from exc
