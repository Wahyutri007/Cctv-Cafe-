#!/usr/bin/env python3
"""Jalankan webcam untuk area berbeda dengan zona dan hasil terpisah per kamera."""
import argparse
import multiprocessing as mp
import re
import sys
import time
from pathlib import Path

import cafe_monitor as monitor


CONFIG = {
    "DATA_DIR": monitor.CONFIG["DATA_DIR"],
    "OUTPUT_DIR": monitor.CONFIG["OUTPUT_DIR"],
    "CAMERAS": [
        {"ID": "cam0", "NAME": "Kamera 1", "SOURCE": "0",
         "OVERRIDES": {"CAM_BACKEND": "dshow", "MODE": "presence"}},
        {"ID": "cam1", "NAME": "Kamera 2", "SOURCE": "1",
         "OVERRIDES": {"CAM_BACKEND": "msmf", "MODE": "presence"}},
    ],
    "CHOOSE_MODE_ON_START": True,  # pilih mode tiap kamera; --mode/--camera-mode melewati menu
    "SHUTDOWN_TIMEOUT_SEC": 15.0,
}


def camera_configs(settings):
    """Validasi sumber/ID dan bangun konfigurasi tanpa mengubah CONFIG monitor."""
    result, seen_ids, seen_sources = [], set(), set()
    for camera in settings["CAMERAS"]:
        camera_id = camera["ID"]
        if not isinstance(camera_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", camera_id):
            raise ValueError("ID kamera hanya boleh berisi huruf, angka, garis bawah, atau tanda minus.")
        source = str(camera["SOURCE"]).strip()
        source_key = str(int(source)) if source.isdigit() else source
        if not source:
            raise ValueError(f"Sumber kamera {camera_id} belum diisi.")
        if camera_id.casefold() in seen_ids or source_key in seen_sources:
            raise ValueError("ID dan sumber setiap kamera harus berbeda.")
        seen_ids.add(camera_id.casefold())
        seen_sources.add(source_key)
        overrides = camera.get("OVERRIDES", {})
        unknown = set(overrides) - monitor.CONFIG.keys()
        if unknown:
            raise ValueError(f"Konfigurasi kamera {camera_id} tidak dikenal: {', '.join(sorted(unknown))}")
        cfg = dict(monitor.CONFIG)
        cfg.update(overrides)
        # Nama berkas mengikuti CONFIG; setiap kamera selalu mendapat folder sendiri.
        cfg.update(SOURCE=source,
                   DATA_DIR=Path(settings["DATA_DIR"]) / camera_id,
                   OUTPUT_DIR=Path(settings["OUTPUT_DIR"]) / camera_id,
                   WINDOW_NAME=f"{camera.get('NAME', camera_id)} [{camera_id}] - Cafe Monitor")
        for key in ("TABLES_FILE", "SESSIONS_CSV", "SUMMARY_CSV"):
            relative = Path(cfg[key])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError(f"{key} pada mode beberapa kamera harus relatif terhadap folder kamera.")
        cfg["MODE"] = monitor.resolve_mode(cfg)
        cfg["USE_POSE"] = cfg["MODE"] != "presence"
        result.append((camera_id, cfg))
    if not result:
        raise ValueError("Daftar CAMERAS belum diisi.")
    return result


def select_camera_modes(cameras, common=None, assignments=(), choose=False):
    """Terapkan pilihan umum, pilihan per kamera, lalu menu jika diminta."""
    by_camera = {}
    known_ids = {camera_id for camera_id, _ in cameras}
    for assignment in assignments:
        if "=" not in assignment:
            raise ValueError("Gunakan --camera-mode cam0=presence, cam1=pose, atau cam1=hybrid.")
        camera_id, mode = assignment.split("=", 1)
        if camera_id not in known_ids or camera_id in by_camera:
            raise ValueError(f"ID kamera tidak dikenal atau diulang pada --camera-mode: {camera_id}")
        by_camera[camera_id] = monitor.resolve_mode({"MODE": mode})
    result = []
    for camera_id, original in cameras:
        cfg = dict(original)
        mode = monitor.resolve_mode({"MODE": by_camera.get(camera_id, common or monitor.resolve_mode(cfg))})
        if choose:
            mode = monitor.choose_mode(cfg["WINDOW_NAME"], mode)
            if mode is None:
                return None
        cfg.update(MODE=mode, USE_POSE=mode != "presence")
        result.append((camera_id, cfg))
    return result


def ensure_zones(cameras, force=False):
    """Setup dilakukan bergiliran supaya pengguna tahu kamera yang sedang diatur."""
    for camera_id, cfg in cameras:
        monitor.prepare_dirs(cfg)
        path = monitor.resolve_file(cfg["DATA_DIR"], cfg["TABLES_FILE"])
        if not force and path.exists():
            continue
        previous = path.stat().st_mtime_ns if path.exists() else None
        print(f"\nAtur {cfg['WINDOW_NAME']} | sumber {cfg['SOURCE']}", flush=True)
        print("SPASI: bekukan | gambar meja lalu ENTER | ulangi untuk meja lain | S: simpan semua", flush=True)
        monitor.run_setup(cfg)
        if not path.exists() or (previous is not None and path.stat().st_mtime_ns == previous):
            print(f"Setup {camera_id} dibatalkan. Peluncuran dihentikan.", flush=True)
            return False
    return True


def camera_worker(camera_id, cfg, stop_event):
    cfg = dict(cfg, STOP_EVENT=stop_event)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    try:
        print(f"[{camera_id}] Monitor dimulai. Hasil: {cfg['OUTPUT_DIR']}", flush=True)
        monitor.run_monitor(cfg)
    except KeyboardInterrupt:
        pass


def run_cameras(cameras, shutdown_timeout):
    context = mp.get_context("spawn")
    stop_event = context.Event()
    processes = []
    failed = False
    try:
        for camera_id, cfg in cameras:
            process = context.Process(target=camera_worker, args=(camera_id, cfg, stop_event), name=camera_id)
            process.start()
            processes.append(process)
        print("\nSemua monitor dibuka. Q menutup kamera pada jendela yang aktif.", flush=True)
        print("Ctrl+C pada terminal peluncur menutup semua kamera dan mencatat sesi yang berjalan.", flush=True)
        remaining = set(processes)
        while remaining:
            for process in tuple(remaining):
                if process.exitcode is not None:
                    remaining.remove(process)
                    failed = failed or process.exitcode != 0
                    print(f"[{process.name}] berhenti (kode {process.exitcode}).", flush=True)
            if remaining:
                time.sleep(0.2)
    except KeyboardInterrupt:
        print("\nMenutup semua kamera...", flush=True)
    finally:
        stop_event.set()
        deadline = time.monotonic() + shutdown_timeout
        for process in processes:
            process.join(max(0.0, deadline - time.monotonic()))
        for process in processes:
            if process.is_alive():
                print(f"[{process.name}] tidak merespons; proses dihentikan paksa. Sesi aktif mungkin belum tercatat.", flush=True)
                process.terminate()
                process.join()
                failed = True
            elif process.exitcode not in (None, 0):
                failed = True
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup", action="store_true", help="gambar ulang zona kamera, bergiliran")
    parser.add_argument("--camera", action="append", help="pilih ID kamera; boleh diulang, bawaan semua kamera")
    parser.add_argument("--list-cams", action="store_true", help="cari indeks webcam; tutup monitor dahulu")
    parser.add_argument("--mode", choices=monitor.MODES, help="mode untuk semua kamera yang dipilih")
    parser.add_argument("--camera-mode", action="append", default=[], metavar="ID=MODE",
                        help="mode per kamera, contoh cam0=presence dan cam1=hybrid; boleh diulang")
    parser.add_argument("--choose-mode", action="store_true", help="pilih mode setiap kamera melalui menu")
    args = parser.parse_args()
    try:
        cameras = camera_configs(CONFIG)
    except (ValueError, KeyError) as exc:
        parser.error(str(exc))
    if args.camera:
        unknown = set(args.camera) - {camera_id for camera_id, _ in cameras}
        if unknown:
            parser.error(f"ID kamera tidak dikenal: {', '.join(sorted(unknown))}")
        cameras = [(camera_id, cfg) for camera_id, cfg in cameras if camera_id in args.camera]
    if args.list_cams:
        monitor.run_list_cams()
        return 0
    if not args.setup:
        choose = args.choose_mode or (CONFIG["CHOOSE_MODE_ON_START"] and args.mode is None and not args.camera_mode)
        try:
            cameras = select_camera_modes(cameras, args.mode, args.camera_mode, choose=choose)
        except ValueError as exc:
            parser.error(str(exc))
        if cameras is None:
            print("Pemilihan mode dibatalkan. Monitor belum dijalankan.", flush=True)
            return 0
    if not ensure_zones(cameras, force=args.setup):
        return 1
    if args.setup:
        return 0
    # Pastikan bobot tersedia sebelum proses kamera mengunduh model yang sama bersamaan.
    loaded = set()
    for _, cfg in cameras:
        name = cfg["MODEL_POSE"] if cfg["USE_POSE"] else cfg["MODEL_DETECT"]
        model_key = (str(cfg["MODELS_DIR"]), str(name), bool(cfg["USE_POSE"]))
        if model_key not in loaded:
            model, _ = monitor.load_model(cfg, cfg["USE_POSE"])
            del model
            loaded.add(model_key)
    return run_cameras(cameras, CONFIG["SHUTDOWN_TIMEOUT_SEC"])


if __name__ == "__main__":
    mp.freeze_support()
    sys.exit(main())
