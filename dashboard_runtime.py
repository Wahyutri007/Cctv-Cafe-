"""Jalankan mesin monitoring yang sama dan kirim gambar ke browser melalui memori."""
import json
import os
import queue
import re
import shutil
import threading
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import cv2
import numpy as np

import cafe_monitor as monitor
from multi_camera import camera_configs
from monitor_state import load_history
from cafe_ai import CafeAssistant
from table_readiness import TableInspections, TableReadiness, table_crop


COLORS = {"free": (101, 143, 43), "occupied": (78, 95, 203),
          "confirming": (47, 157, 203), "uncertain": (47, 157, 203), "offline": (143, 143, 143)}


def normalize_camera_source(source):
    source = str(source).strip()
    if source.isascii() and source.isdecimal() and len(source) <= 2:
        return str(int(source))
    try:
        address = urlsplit(source)
        valid_port = address.port is None or address.port > 0
    except ValueError:
        valid_port = False
    if (valid_port and address.scheme in ("rtsp", "rtsps", "http", "https")
            and address.hostname and not address.fragment
            and not any(char.isspace() or ord(char) < 32 for char in source)):
        return address.geturl()
    raise ValueError("Isi indeks webcam 0–99 atau URL stream RTSP, RTSPS, HTTP, atau HTTPS yang valid.")


def discover_webcams():
    if os.name != "nt":
        return {"devices": [], "count": 0, "message": "Pada sistem ini, masukkan indeks webcam secara manual."}
    from cv2_enumerate_cameras import enumerate_cameras

    devices, identities = [], set()
    for backend, api in (("dshow", cv2.CAP_DSHOW), ("msmf", cv2.CAP_MSMF)):
        for info in enumerate_cameras(api):
            identity = re.split(r"#\{", info.path or "", maxsplit=1)[0].casefold()
            identities.add(identity or (backend, info.index))
            devices.append({"index": info.index, "name": info.name, "backend": backend})
    count = len(identities)
    message = (f"{count} perangkat video terdeteksi oleh Windows." if count else
               "Windows belum menampilkan perangkat video. Periksa sambungan dan Device Manager.")
    return {"devices": devices, "count": count, "message": message}


def source_label(source):
    try:
        address = urlsplit(str(source))
        if address.hostname:
            return f"{address.scheme}://{address.hostname}" + (f":{address.port}" if address.port else "")
    except ValueError:
        return "Sumber video"
    return str(source) if str(source).isdigit() else "File video"


def _crossing(a, b, c, d):
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def validated_zones(data):
    """Cegah zona kosong, koordinat tidak valid, dan nama yang ambigu."""
    tables = data.get("tables")
    if not isinstance(tables, list) or not 1 <= len(tables) <= 100:
        raise ValueError("Tambahkan sedikitnya satu meja; maksimal 100 meja per kamera.")
    result, names = [], set()
    for table in tables:
        name = str(table.get("name", "")).strip()
        if not name or len(name) > 40 or any(ord(char) < 32 for char in name):
            raise ValueError("Nama meja wajib diisi, maksimal 40 karakter, tanpa baris baru.")
        if name.casefold() in names:
            raise ValueError(f"Nama meja {name} digunakan lebih dari sekali.")
        names.add(name.casefold())
        raw = table.get("points", [])
        if not isinstance(raw, list) or not 3 <= len(raw) <= 60:
            raise ValueError(f"Meja {name}: gunakan 3 sampai 60 titik.")
        points = []
        for point in raw:
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                raise ValueError(f"Koordinat meja {name} tidak sesuai format x,y.")
            try:
                x, y = map(float, point)
            except (ValueError, TypeError) as exc:
                raise ValueError(f"Koordinat meja {name} harus berupa angka.") from exc
            if not (0 <= x <= 1 and 0 <= y <= 1):
                raise ValueError(f"Koordinat meja {name} harus berada di dalam gambar.")
            points.append([round(x, 6), round(y, 6)])
        if len({tuple(point) for point in points}) < 3:
            raise ValueError(f"Meja {name} membutuhkan tiga titik yang berbeda.")
        if cv2.contourArea(np.array(points, np.float32)) < 0.00001:
            raise ValueError(f"Zona meja {name} terlalu kecil atau garisnya saling bersilangan.")
        for first in range(len(points)):
            for second in range(first + 2, len(points)):
                if first == 0 and second == len(points) - 1:
                    continue
                if _crossing(points[first], points[(first + 1) % len(points)],
                             points[second], points[(second + 1) % len(points)]):
                    raise ValueError(f"Garis zona meja {name} saling bersilangan. Geser titik agar membentuk satu area.")
        normalized = {"name": name, "points": points}
        if "surface" in table:
            surface = table["surface"]
            normalized["surface"] = (validated_zones({"tables": [{"name": name, "points": surface}]})
                                     ["tables"][0]["points"] if surface else [])
        if "floor" in table:
            floor = table["floor"]
            if not isinstance(floor, str) or len(floor.strip()) > 40 or any(ord(char) < 32 for char in floor):
                raise ValueError("Isi nama lantai hingga 40 karakter.")
            normalized["floor"] = floor.strip()
        if "away_seconds" in table:
            seconds = table["away_seconds"]
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 15 <= seconds <= 900:
                raise ValueError("Jeda meja harus 15 sampai 900 detik.")
            normalized["away_seconds"] = seconds
        result.append(normalized)
    size = data.get("source_size", [1280, 720])
    if not isinstance(size, list) or len(size) != 2 or any(not isinstance(v, int) or not 1 <= v <= 16384 for v in size):
        raise ValueError("Ukuran gambar sumber tidak valid.")
    return {"source_size": size, "tables": result}


class CameraRuntime:
    def __init__(self, camera_id, cfg, settings, model_lock, inspections=None):
        self.camera_id, self.cfg, self.settings = camera_id, dict(cfg), settings
        self.model_lock = model_lock
        self.lock = threading.RLock()
        self.operation_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.commands = queue.Queue()
        self.thread = None
        self.retired = False
        self.jpeg = self.raw_jpeg = None
        self.frame_seq = self.generation = 0
        self.last_frame = self.last_emit = 0.0
        self.phase, self.error = "stopped", ""
        self.data = {}
        self.readiness = {}
        self.zone_cache = None
        self.inspections = inspections
        self.available_for_readiness = False

    @property
    def zones_path(self):
        return monitor.resolve_file(self.cfg["DATA_DIR"], self.cfg["TABLES_FILE"])

    def zones(self):
        if not self.zones_path.exists():
            return {"source_size": [self.cfg["CAM_WIDTH"] or 1280, self.cfg["CAM_HEIGHT"] or 720], "tables": []}
        return json.loads(self.zones_path.read_text(encoding="utf-8"))

    def status(self):
        with self.lock:
            result = deepcopy(self.data)
            if self.zone_cache is None:
                try:
                    self.zone_cache = {table["name"]: table for table in self.zones()["tables"]}
                except (OSError, ValueError, KeyError, TypeError):
                    self.zone_cache = {}
            phase, error, last_frame = self.phase, self.error, self.last_frame
            generation, seq = self.generation, self.frame_seq
            online = phase == "online" and bool(last_frame) and time.monotonic() - last_frame <= self.settings["STALE_SEC"]
            for table in result.get("tables", []):
                zone = (self.zone_cache or {}).get(table["name"], {})
                readiness = self.readiness.get(table["name"])
                if readiness and not online and readiness.last_status != "unknown":
                    readiness.invalidate("Menunggu gambar dan pemeriksaan terbaru.")
                table["floor"] = zone.get("floor", "")
                table["readiness"] = (readiness or TableReadiness()).status(
                    time.monotonic(), online=online, configured=bool(zone.get("surface")))
        age = time.monotonic() - last_frame if last_frame else None
        if phase == "online" and age is not None and age > self.settings["STALE_SEC"]:
            phase = "reconnecting"
        if not result.get("tables"):
            try:
                result["tables"] = [{"name": table["name"], "status": "offline", "elapsed": 0,
                                     "people": 0, "polygon": [], "floor": table.get("floor", ""),
                                     "readiness": TableReadiness().status(time.monotonic(), online=False,
                                                                          configured=bool(table.get("surface")))}
                                    for table in self.zones()["tables"]]
            except (OSError, ValueError, KeyError):
                result["tables"] = []
        if phase in ("stopped", "starting", "error", "reconnecting"):
            for table in result["tables"]:
                table["status"] = "offline"
        result.pop("people", None)
        result.update(id=self.camera_id, name=self.cfg["WINDOW_NAME"].split(" [")[0],
                      source=source_label(self.cfg["SOURCE"]), backend=self.cfg["CAM_BACKEND"],
                      mode=monitor.resolve_mode(self.cfg), phase=phase, error=error,
                      generation=generation, frame_seq=seq, age_sec=round(age, 2) if age is not None else None,
                      fps=result.get("fps", 0), paused=result.get("paused", False),
                      recording=result.get("recording", False), boxes=result.get("boxes", self.cfg["SHOW_BOXES"]))
        result["stream_fps_limit"] = self.settings["STREAM_FPS"]
        return result

    def publish(self, frame, data):
        now = time.monotonic()
        with self.lock:
            self._update_readiness(frame, data, now)
            self.data = deepcopy(data)
            self.phase = ("setup_needed" if data.get("connection") == "setup_needed" else
                          "reconnecting" if data.get("connection") == "reconnecting" else
                          "paused" if data.get("paused") else "online")
        if frame is None or now - self.last_emit < 1 / self.settings["STREAM_FPS"]:
            return
        self.last_emit = now
        width = min(frame.shape[1], self.settings["STREAM_WIDTH"])
        scale = width / frame.shape[1]
        preview = cv2.resize(frame, (width, round(frame.shape[0] * scale))) if scale < 1 else frame.copy()
        ok, raw = cv2.imencode(".jpg", preview, [cv2.IMWRITE_JPEG_QUALITY, self.settings["JPEG_QUALITY"]])
        if not ok:
            return
        overlay = preview.copy()
        for table in data.get("tables", []):
            polygon = np.array(table["polygon"], np.float32) * scale
            if len(polygon) < 3:
                continue
            polygon = polygon.astype(np.int32)
            color = COLORS.get(table["status"], COLORS["offline"])
            cv2.fillPoly(overlay, [polygon], color)
        preview = cv2.addWeighted(overlay, 0.16, preview, 0.84, 0)
        for table in data.get("tables", []):
            polygon = (np.array(table["polygon"], np.float32) * scale).astype(np.int32)
            if len(polygon) >= 3:
                cv2.polylines(preview, [polygon], True, COLORS.get(table["status"], COLORS["offline"]), 2)
        if data.get("boxes"):
            for person in data.get("people", []):
                x1, y1, x2, y2 = [round(value * scale) for value in person["box"]]
                cv2.rectangle(preview, (x1, y1), (x2, y2), (213, 192, 92), 1)
                label = f"#{person['id']}"
                if person.get("state_label"):
                    label += f" {person['state_label']}"
                monitor.put(preview, label, (x1, max(18, y1 - 5)), 0.45, (235, 235, 235))
        ok, encoded = cv2.imencode(".jpg", preview, [cv2.IMWRITE_JPEG_QUALITY, self.settings["JPEG_QUALITY"]])
        if ok:
            with self.lock:
                self.jpeg, self.raw_jpeg = encoded.tobytes(), raw.tobytes()
                self.last_frame = now
                self.frame_seq += 1

    def _update_readiness(self, frame, data, now):
        available = frame is not None and not data.get("paused") and data.get("connection", "online") == "online"
        if not available:
            if self.available_for_readiness:
                for state in self.readiness.values():
                    state.invalidate("Pemantauan terhenti. Menunggu gambar baru.")
            self.available_for_readiness = False
            return
        self.available_for_readiness = True
        if self.zone_cache is None:
            try:
                self.zone_cache = {table["name"]: table for table in self.zones()["tables"]}
            except (OSError, ValueError, KeyError):
                self.zone_cache = {}
        for table in data.get("tables", []):
            name = table["name"]
            zone = self.zone_cache.get(name, {})
            state = self.readiness.setdefault(name, TableReadiness(away_seconds=zone.get("away_seconds", 180)))
            polygon = np.array(table.get("polygon", []), np.float32)
            nearby = [person for person in data.get("people", []) if len(polygon) >= 3 and
                      cv2.pointPolygonTest(polygon, tuple(map(float, person["anchor"])), False) >= 0]
            occupied = table.get("people", 0) > 0 and table.get("status") == "occupied"
            if self.last_frame and now - self.last_frame > self.settings["STALE_SEC"]:
                state.invalidate("Gambar sempat terputus. Menunggu pemeriksaan baru.")
            blocked = not occupied and (bool(nearby) or table.get("status") in ("confirming", "uncertain"))
            state.observe(occupied, blocked, now)
            if occupied or blocked or not zone.get("surface") or self.inspections is None:
                continue
            if now - state.requested_at < 15:
                continue
            crop = table_crop(frame, zone["surface"])
            if crop is None:
                state.invalidate("Permukaan meja terlalu kecil untuk diperiksa.")
                continue
            state.scene_changed(crop)
            epoch = state.epoch
            generation = self.generation

            def inspected(result, state=state, epoch=epoch, generation=generation, requested=now):
                with self.lock:
                    if self.generation == generation:
                        state.accept(epoch, result, requested, time.monotonic())

            if self.inspections.submit(crop, inspected):
                state.requested_at = now

    def read_key(self, delay):
        try:
            return self.commands.get(timeout=max(0.001, delay / 1000))
        except queue.Empty:
            return -1

    def _preview(self, cfg):
        cap, _ = monitor.open_source(cfg)
        network = str(cfg["SOURCE"]).lower().startswith(monitor.VIDEO_URL_PREFIX)
        if not cap.isOpened():
            cap.release()
            if network:
                raise RuntimeError("Stream tidak dapat dibuka. Periksa URL video, jaringan, dan akses kamera.")
            raise RuntimeError("Webcam tidak dapat dibuka. Tutup aplikasi lain yang memakai kamera.")
        try:
            started, count = time.monotonic(), 0
            while not self.stop_event.is_set():
                ok, frame = cap.read()
                if not ok:
                    if network:
                        raise RuntimeError("Stream berhenti mengirim gambar. Periksa koneksi lalu mulai kamera kembali.")
                    raise RuntimeError("Webcam tidak mengirim gambar. Periksa sambungan dan backend kamera.")
                count += 1
                self.publish(frame, {"connection": "setup_needed", "mode": cfg["MODE"], "tables": [],
                                     "people": [], "paused": False, "recording": False, "boxes": cfg["SHOW_BOXES"],
                                     "fps": count / max(0.001, time.monotonic() - started),
                                     "source_size": [frame.shape[1], frame.shape[0]], "sessions": 0, "average": 0})
        finally:
            cap.release()

    def _run(self):
        cfg = dict(self.cfg, SHOW_WINDOW=False, STOP_EVENT=self.stop_event, FRAME_CALLBACK=self.publish,
                   KEY_CALLBACK=self.read_key, MODEL_LOAD_LOCK=self.model_lock, SESSION_HOLD_SEC=180)
        try:
            monitor.prepare_dirs(cfg)
            if not self.zones_path.exists() or not self.zones().get("tables"):
                self._preview(cfg)
            else:
                monitor.run_monitor(cfg)
        except (Exception, SystemExit) as exc:
            with self.lock:
                self.phase, self.error = "error", str(exc) or "Kamera berhenti karena kesalahan."
            print(f"[{self.camera_id}] {self.error}", flush=True)
        finally:
            with self.lock:
                if self.phase != "error":
                    self.phase = "stopped"

    def start(self):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return False
            self.stop_event = threading.Event()
            self.commands = queue.Queue()
            self.phase, self.error, self.data = "starting", "", {}
            self.last_frame = self.last_emit = 0.0
            self.jpeg = self.raw_jpeg = None
            self.readiness = {}
            self.zone_cache = None
            self.available_for_readiness = False
            self.generation += 1
            self.thread = threading.Thread(target=self._run, name=self.camera_id, daemon=True)
            self.thread.start()
            return True

    def stop(self):
        self.stop_event.set()
        thread = self.thread
        if thread and thread.is_alive():
            thread.join(self.settings["SHUTDOWN_TIMEOUT_SEC"])
            if thread.is_alive():
                raise RuntimeError("Kamera belum berhenti. Tunggu pembacaan webcam selesai sebelum memulai ulang.")

    def control(self, action):
        with self.operation_lock:
            self.require_registered()
            if action == "start":
                self.start()
            elif action == "stop":
                self.stop()
            else:
                if not self.thread or not self.thread.is_alive() or self.phase in ("starting", "setup_needed"):
                    raise ValueError("Kamera belum siap. Mulai kamera dan atur zona terlebih dahulu.")
                self.commands.put(ord({"pause": "p", "boxes": "b", "snapshot": "s", "record": "r"}[action]))

    def require_registered(self):
        if self.retired:
            raise ValueError("Kamera sudah dihapus dari daftar.")

    def change_mode(self, mode):
        mode = monitor.resolve_mode({"MODE": mode})
        with self.operation_lock:
            self.require_registered()
            active = bool(self.thread and self.thread.is_alive())
            self.stop()
            with self.lock:
                self.cfg.update(MODE=mode, USE_POSE=mode != "presence")
            if active:
                self.start()

    def save_zones(self, data):
        normalized = validated_zones(data)
        with self.operation_lock:
            self.require_registered()
            active = bool(self.thread and self.thread.is_alive())
            self.stop()
            path = self.zones_path
            temporary = path.with_suffix(".json.tmp")
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists():
                    shutil.copy2(path, path.with_suffix(".json.bak"))
                temporary.write_text(json.dumps(normalized, indent=2, ensure_ascii=False), encoding="utf-8")
                os.replace(temporary, path)
                with self.lock:
                    self.zone_cache = None
                    self.readiness = {}
                    self.generation += 1
            finally:
                if active:
                    self.start()
        return normalized


class MonitorManager:
    def __init__(self, cameras, settings, mode=None):
        self.settings, self.model_lock = settings, threading.Lock()
        self.inspections = TableInspections(CafeAssistant(use_bionic=True))
        self.preferences_lock = threading.RLock()
        preferences = {}
        path = Path(settings["PREFERENCES_FILE"])
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    preferences = loaded
            except (OSError, ValueError):
                pass
        original_cameras = list(cameras)
        if not original_cameras:
            raise ValueError("Konfigurasikan setidaknya satu kamera awal.")
        first_cfg = original_cameras[0][1]
        self.camera_paths = {"DATA_DIR": Path(first_cfg["DATA_DIR"]).parent,
                             "OUTPUT_DIR": Path(first_cfg["OUTPUT_DIR"]).parent}
        self.cameras = {}
        self.extra_cameras = {}
        self.camera_edits = {}
        self.removed_cameras = {}
        removed = preferences.get("removed_cameras")
        if isinstance(removed, dict):
            for camera_id, entry in removed.items():
                if not re.fullmatch(r"[A-Za-z0-9_-]+", camera_id) or not isinstance(entry, dict):
                    continue
                name, filename = entry.get("name"), entry.get("sessions_csv")
                if (isinstance(name, str) and name and isinstance(filename, str) and filename
                        and not Path(filename).anchor and ".." not in Path(filename).parts):
                    self.removed_cameras[camera_id] = entry
        saved_modes = preferences.get("modes")
        if not isinstance(saved_modes, dict):
            saved_modes = {}
        edits = preferences.get("camera_edits")
        if not isinstance(edits, dict):
            edits = {}
        for camera_id, original in original_cameras:
            if camera_id in self.removed_cameras:
                continue
            cfg = dict(original)
            edit = edits.get(camera_id)
            if isinstance(edit, dict):
                try:
                    source = edit["SOURCE"]
                    if source != original["SOURCE"]:
                        source = normalize_camera_source(source)
                    entry = self._camera_entry(camera_id, edit["NAME"], source,
                                               edit["OVERRIDES"]["CAM_BACKEND"], edit["OVERRIDES"]["MODE"])
                    cfg = self._apply_camera_entry(cfg, entry)
                    self.camera_edits[camera_id] = entry
                except (KeyError, TypeError, ValueError):
                    print(f"Perubahan tersimpan untuk {camera_id} tidak terbaca.", flush=True)
            saved = saved_modes.get(camera_id)
            try:
                cfg["MODE"] = monitor.resolve_mode({"MODE": mode or saved or monitor.resolve_mode(cfg)})
            except ValueError:
                cfg["MODE"] = monitor.resolve_mode(original)
            cfg["USE_POSE"] = cfg["MODE"] != "presence"
            self.cameras[camera_id] = CameraRuntime(camera_id, cfg, settings, self.model_lock, self.inspections)
        for entry in preferences.get("extra_cameras") or []:
            try:
                normalized, cfg = self._extra_config(entry["ID"], entry["NAME"], entry["SOURCE"],
                                                     entry["OVERRIDES"]["CAM_BACKEND"],
                                                     mode or saved_modes.get(entry["ID"]) or entry["OVERRIDES"]["MODE"])
                self.extra_cameras[entry["ID"]] = normalized
                self.cameras[entry["ID"]] = CameraRuntime(entry["ID"], cfg, settings, self.model_lock, self.inspections)
            except (KeyError, TypeError, ValueError) as exc:
                print(f"Kamera tambahan di konfigurasi dilewati: {exc}", flush=True)

    def camera_items(self):
        with self.preferences_lock:
            return list(self.cameras.items())

    def _camera_entry(self, camera_id, name, source, backend, mode):
        name = str(name).strip()
        if not name or len(name) > 50 or " [" in name or any(ord(char) < 32 for char in name):
            raise ValueError("Isi nama kamera hingga 50 karakter tanpa baris baru atau penanda ID.")
        source = str(source).strip()
        if backend not in ("auto", "any", "dshow", "msmf"):
            raise ValueError("Backend kamera tidak dikenal.")
        mode = monitor.resolve_mode({"MODE": mode})
        for key, worker in self.cameras.items():
            if key == camera_id:
                continue
            existing = str(worker.cfg["SOURCE"]).strip()
            if (str(int(existing)) if existing.isdigit() else existing) == source:
                raise ValueError("Sumber ini sudah terdaftar. Pilih indeks atau alamat lain.")
            if worker.cfg["WINDOW_NAME"].split(" [")[0].casefold() == name.casefold():
                raise ValueError("Nama kamera sudah digunakan.")
        return {"ID": camera_id, "NAME": name, "SOURCE": source,
                "OVERRIDES": {"CAM_BACKEND": backend if source.isdigit() else "auto", "MODE": mode}}

    @staticmethod
    def _apply_camera_entry(cfg, entry):
        mode = entry["OVERRIDES"]["MODE"]
        return dict(cfg, SOURCE=entry["SOURCE"], WINDOW_NAME=f"{entry['NAME']} [{entry['ID']}] - Cafe Monitor",
                    CAM_BACKEND=entry["OVERRIDES"]["CAM_BACKEND"], MODE=mode, USE_POSE=mode != "presence")

    def _extra_config(self, camera_id, name, source, backend, mode):
        if camera_id in self.cameras or camera_id in self.removed_cameras:
            raise ValueError("ID kamera sudah digunakan.")
        entry = self._camera_entry(camera_id, name, normalize_camera_source(source), backend, mode)
        _, cfg = camera_configs(dict(self.camera_paths, CAMERAS=[entry]))[0]
        return entry, cfg

    def add_camera(self, name, source, backend="auto", mode="presence", *, start=False):
        with self.preferences_lock:
            number = 0
            while f"cam{number}" in self.cameras or f"cam{number}" in self.removed_cameras or any(
                (folder / f"cam{number}").exists() for folder in self.camera_paths.values()
            ):
                number += 1
            camera_id = f"cam{number}"
            entry, cfg = self._extra_config(camera_id, name, source, backend, mode)
            worker = CameraRuntime(camera_id, cfg, self.settings, self.model_lock, self.inspections)
            self.extra_cameras[camera_id] = entry
            self.cameras[camera_id] = worker
            try:
                self.save_preferences()
            except OSError:
                del self.extra_cameras[camera_id]
                del self.cameras[camera_id]
                raise
            if start:
                worker.start()
        return worker

    def edit_camera(self, camera_id, *, name=None, source=None, backend=None, mode=None, start=None):
        with self.preferences_lock:
            worker = self.cameras[camera_id]
            with worker.operation_lock:
                prev_cfg = worker.cfg
                entry = self._camera_entry(
                    camera_id, name if name is not None else prev_cfg["WINDOW_NAME"].split(" [")[0],
                    normalize_camera_source(source) if source is not None else prev_cfg["SOURCE"],
                    backend if backend is not None else prev_cfg["CAM_BACKEND"],
                    mode if mode is not None else monitor.resolve_mode(prev_cfg),
                )
                cfg = self._apply_camera_entry(prev_cfg, entry)
                connection_changed = any(cfg[key] != prev_cfg[key] for key in ("SOURCE", "CAM_BACKEND"))
                mode_changed = cfg["MODE"] != monitor.resolve_mode(prev_cfg)
                active = bool(worker.thread and worker.thread.is_alive())
                should_start = active if start is None else start
                stopped = active and (connection_changed or mode_changed or not should_start)
                if stopped:
                    worker.stop()
                entries = self.extra_cameras if camera_id in self.extra_cameras else self.camera_edits
                previous = entries.get(camera_id)
                with worker.lock:
                    worker.cfg = cfg
                entries[camera_id] = entry
                try:
                    self.save_preferences()
                except OSError:
                    with worker.lock:
                        worker.cfg = prev_cfg
                    if previous is None:
                        del entries[camera_id]
                    else:
                        entries[camera_id] = previous
                    if stopped:
                        worker.start()
                    raise
                if connection_changed:
                    with worker.lock:
                        worker.phase, worker.error, worker.data = "stopped", "", {}
                        worker.jpeg = worker.raw_jpeg = None
                        worker.last_frame = worker.last_emit = 0.0
                        worker.frame_seq = 0
                        worker.generation += 1
                        worker.readiness = {}
                        worker.zone_cache = None
                if should_start and (stopped or not active):
                    worker.start()
                return worker

    def remove_camera(self, camera_id):
        with self.preferences_lock:
            worker = self.cameras[camera_id]
            with worker.operation_lock:
                active = bool(worker.thread and worker.thread.is_alive())
                worker.stop()
                self.removed_cameras[camera_id] = {"name": worker.cfg["WINDOW_NAME"].split(" [")[0],
                                                  "sessions_csv": str(worker.cfg["SESSIONS_CSV"])}
                extra = self.extra_cameras.pop(camera_id, None)
                edit = self.camera_edits.pop(camera_id, None)
                del self.cameras[camera_id]
                try:
                    self.save_preferences()
                except OSError:
                    del self.removed_cameras[camera_id]
                    self.cameras[camera_id] = worker
                    if extra is not None:
                        self.extra_cameras[camera_id] = extra
                    if edit is not None:
                        self.camera_edits[camera_id] = edit
                    if active:
                        worker.start()
                    raise
                worker.retired = True

    def history_cameras(self):
        with self.preferences_lock:
            return [
                *({"id": key, "name": worker.cfg["WINDOW_NAME"].split(" [")[0], "removed": False}
                  for key, worker in self.cameras.items()),
                *({"id": key, "name": entry["name"], "removed": True} for key, entry in self.removed_cameras.items()),
            ]

    def status(self):
        return {"cameras": [camera.status() for _, camera in self.camera_items()],
                "history_cameras": self.history_cameras(),
                "server_time": datetime.now().astimezone().isoformat(), "recording_automatic": False}

    def display_status(self):
        tables, cameras = [], []
        for camera_id, worker in self.camera_items():
            status = worker.status()
            width, height = status.get("source_size") or (worker.cfg["CAM_WIDTH"] or 1280, worker.cfg["CAM_HEIGHT"] or 720)
            camera_tables = []
            for table in status.get("tables", []):
                readiness = table.get("readiness") or TableReadiness().status(
                    time.monotonic(), online=False, configured=False)
                public = dict(id=camera_id + "/" + table["name"], name=table["name"],
                              floor=table.get("floor") or "Area " + status["name"],
                              elapsed=table.get("elapsed", 0), session_active=table.get("session_active", False),
                              **readiness)
                tables.append(public)
                points = table.get("polygon") or []
                camera_tables.append(dict(public, polygon=[
                    [max(0, min(1, x / width)), max(0, min(1, y / height))] for x, y in points
                ]))
            cameras.append({"id": camera_id, "name": status["name"], "phase": status["phase"],
                            "generation": status["generation"], "frame_seq": status["frame_seq"],
                            "source_size": [width, height], "tables": camera_tables})
        return {"tables": tables, "cameras": cameras, "updated_at": datetime.now().astimezone().isoformat()}

    def history(self, full=False, camera_id=None):
        with self.preferences_lock:
            configs = [(key, camera.cfg) for key, camera in self.cameras.items()]
            configs.extend((key, {"WINDOW_NAME": entry["name"], "SESSIONS_CSV": entry["sessions_csv"],
                                  "OUTPUT_DIR": self.camera_paths["OUTPUT_DIR"] / key})
                           for key, entry in self.removed_cameras.items())
        if camera_id:
            configs = [(key, cfg) for key, cfg in configs if key == camera_id]
        return load_history(configs, None if full else self.settings["HISTORY_LIMIT"])

    def save_preferences(self):
        with self.preferences_lock:
            path = Path(self.settings["PREFERENCES_FILE"])
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".json.tmp")
            data = {"modes": {key: monitor.resolve_mode(camera.cfg) for key, camera in self.cameras.items()},
                    "extra_cameras": list(self.extra_cameras.values()),
                    "camera_edits": self.camera_edits,
                    "removed_cameras": self.removed_cameras}
            temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, path)

    def start_all(self):
        with self.preferences_lock:
            for camera in self.cameras.values():
                camera.control("start")

    def stop_all(self):
        # Kirim permintaan dulu agar semua kamera mulai menutup pada saat bersamaan.
        cameras = [camera for _, camera in self.camera_items()]
        for camera in cameras:
            camera.stop_event.set()
        errors = []
        for camera in cameras:
            try:
                camera.stop()
            except RuntimeError as exc:
                errors.append(str(exc))
        if errors:
            raise RuntimeError("; ".join(errors))
