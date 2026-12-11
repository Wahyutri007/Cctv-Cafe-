#!/usr/bin/env python3
"""
Cafe Table Monitor  (versi final)
=================================
Menghitung berapa lama customer duduk di tiap meja, menampilkan meja kosong/terisi,
dan menyimpan data tiap sesi duduk ke CSV.  YOLO11 + ByteTrack + zona poligon per meja.

STRUKTUR FOLDER (dibuat otomatis, boleh diubah di blok CONFIG di bawah)
    cafe-monitor/
      cafe_monitor.py
      requirements.txt
      models/    <- yolo11s.pt, yolo11s-pose.pt  (otomatis terunduh bila belum ada)
      videos/    <- file rekaman untuk uji coba
      data/      <- tables.json (zona meja hasil --setup)
      output/    <- sessions.csv, summary.csv, snapshots/, recordings/

LANGKAH CEPAT
    python cafe_monitor.py --check                 # cek Python, PyTorch/GPU, OpenCV, model
    python cafe_monitor.py --list-cams             # cari nomor webcam yang aktif
    python cafe_monitor.py --setup                 # gambar zona meja (sekali per posisi kamera)
    python cafe_monitor.py                         # jalankan monitor
  Semua nilai di CONFIG bisa ditimpa lewat argumen, contoh:
    python cafe_monitor.py --source rekaman.mp4 --pose --conf 0.4
    python cafe_monitor.py --source rtsp://user:pass@192.168.1.10:554/stream1

TOMBOL (jendela monitor)
    q/ESC keluar | p jeda | s foto | r mulai/stop rekam | b kotak orang | h bantuan

MODE --setup
    Klik kiri: titik | klik kanan / u: undo titik | Enter / n: selesai 1 meja
    d: hapus meja terakhir | t: nama meja terakhir | s: simpan & keluar | q: batal
    (webcam/RTSP: tekan SPASI dulu untuk membekukan gambar)
    Nama meja default T1, T2, ...; tekan t untuk mengganti nama meja terakhir.
"""
import os

# RTSP lebih stabil lewat TCP (harus di-set sebelum cv2 dipakai)
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")

import argparse
import csv
import json
import math
import shutil
import sys
import time
from contextlib import nullcontext
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
from occupancy_modes import MODES, MODE_LABELS, PosturePolicy, resolve_mode
from monitor_state import snapshot as monitor_snapshot

# =============================================================================
# CONFIG  -  UBAH DI SINI  (path boleh absolut, mis. r"D:\yolo\models")
# =============================================================================
BASE_DIR = Path(__file__).resolve().parent

CONFIG = {
    # --- Lokasi folder ---
    "MODELS_DIR": BASE_DIR / "models",   # tempat file YOLO (.pt)
    "DATA_DIR":   BASE_DIR / "data",     # tempat tables.json
    "OUTPUT_DIR": BASE_DIR / "output",   # hasil CSV, foto, rekaman
    "VIDEOS_DIR": BASE_DIR / "videos",   # file rekaman uji (bila SOURCE hanya nama file)

    # --- Sumber video ---
    "SOURCE": "0",         # "0"/"1" = webcam | "rekaman.mp4" | "rtsp://user:pass@ip:554/..."
    "CAM_WIDTH": 1280,     # hanya webcam; 0 = bawaan kamera
    "CAM_HEIGHT": 720,
    "CAM_BACKEND": "auto",  # Windows: auto (DSHOW lalu MSMF), dshow, msmf, any
    "RESIZE_WIDTH": 0,     # >0: perkecil frame sebelum diproses (berguna untuk RTSP 1080p/4K)

    # --- Model & performa ---
    "MODEL_DETECT": "yolo11s.pt",       # lebih ringan: yolo11n.pt | lebih akurat: yolo11m.pt
    "MODEL_POSE":   "yolo11s-pose.pt",  # dipakai bila USE_POSE = True
    "USE_POSE": False,     # True = deteksi berdiri/duduk (cocok kamera samping setinggi meja)
    "MODE": None,          # presence | pose | hybrid; None mengikuti USE_POSE lama
    "CHOOSE_MODE_ON_START": False,  # True = menu pilihan mode sebelum monitor dimulai
    "POSTURE_CONFIRM_SEC": 0.8,  # durasi pose konsisten sebelum duduk terkonfirmasi
    "HYBRID_HOLD_SEC": 1.5,      # toleransi pose hilang setelah duduk terkonfirmasi
    "DEVICE": None,        # None = otomatis | "0" = GPU pertama | "cpu"
    "HALF": True,          # FP16: lebih cepat di GPU NVIDIA (otomatis mati di CPU)
    "IMGSZ": 640,          # kecil = cepat (480), besar = lebih akurat untuk orang jauh (960)
    "CONF": 0.35,          # ambang keyakinan deteksi
    "TRACKER": "bytetrack.yaml",   # atau "botsort.yaml"
    "PROCESS_EVERY_N": 1,  # 2 = jalankan YOLO tiap 2 frame (hemat GPU)
    "ANCHOR": "center",    # titik orang yang dicek masuk meja: "center" (tengah kotak) | "bottom" (kaki)

    # --- Logika meja ---
    "ENTER_SEC": 3.0,      # orang ada X detik di meja -> dianggap duduk
    "LEAVE_SEC": 5.0,      # meja kosong X detik -> sesi dianggap selesai

    # --- File hasil (relatif = di dalam DATA_DIR / OUTPUT_DIR) ---
    "TABLES_FILE": "tables.json",
    "SESSIONS_CSV": "sessions.csv",
    "SUMMARY_CSV": "summary.csv",

    # --- Tampilan ---
    "SHOW_BOXES": True,
    "SHOW_WINDOW": True,  # jendela OpenCV; antarmuka desktop memakai penghubung frame sendiri
    "WINDOW_NAME": "Cafe Table Monitor",
    "SETUP_PREVIEW_WIDTH": 960,  # lebar gambar saat menggambar zona; 0 = ukuran asli
}

COL_FREE = (0, 200, 0)       # BGR hijau
COL_BUSY = (0, 0, 230)       # BGR merah
COL_WAIT = (0, 200, 255)     # BGR kuning (sedang memastikan duduk)
GAP_TOLERANCE = 1.5          # detik; deteksi hilang sebentar sebelum sesi terkonfirmasi diabaikan
VIDEO_URL_PREFIX = ("rtsp://", "rtsps://", "rtmp://", "http://", "https://")


# =============================================================================
# Utilitas
# =============================================================================
def hms(sec):
    sec = int(round(max(0, sec)))
    return f"{sec // 3600:02d}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"


def put(img, text, org, scale=0.6, color=(255, 255, 255), thick=1):
    """Teks dengan outline hitam agar terbaca di background apa pun."""
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thick + 2, cv2.LINE_AA)
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


def resolve_file(base_dir, name):
    p = Path(name)
    return p if p.is_absolute() else Path(base_dir) / p


def prepare_dirs(cfg):
    for k in ("MODELS_DIR", "DATA_DIR", "OUTPUT_DIR", "VIDEOS_DIR"):
        cfg[k] = Path(cfg[k])
        cfg[k].mkdir(parents=True, exist_ok=True)
    (cfg["OUTPUT_DIR"] / "snapshots").mkdir(exist_ok=True)
    (cfg["OUTPUT_DIR"] / "recordings").mkdir(exist_ok=True)


def resolve_source(cfg):
    """Return (source, live). live=True untuk webcam / RTSP / stream."""
    src = str(cfg["SOURCE"]).strip()
    if src.isdigit():
        return int(src), True
    if src.lower().startswith(VIDEO_URL_PREFIX):
        return src, True
    p = Path(src)
    if not p.exists():
        alt = Path(cfg["VIDEOS_DIR"]) / p
        if alt.exists():
            p = alt
        else:
            sys.exit(f"File video tidak ditemukan: {src}\n(dicari juga di {cfg['VIDEOS_DIR']})")
    return str(p), False


def open_webcam(index, backend="auto"):
    """Coba backend Windows alternatif bila backend pertama tidak dapat dibuka."""
    choices = {"dshow": cv2.CAP_DSHOW, "msmf": cv2.CAP_MSMF, "any": cv2.CAP_ANY}
    if backend not in ("auto", *choices):
        raise ValueError("CAM_BACKEND harus auto, dshow, msmf, atau any.")
    backends = ([cv2.CAP_DSHOW, cv2.CAP_MSMF] if os.name == "nt" else [cv2.CAP_ANY])
    if backend != "auto":
        backends = [choices[backend]]
    for api in backends:
        cap = cv2.VideoCapture(index, api)
        if cap.isOpened():
            return cap
        cap.release()
    return cap


def open_source(cfg):
    src, live = resolve_source(cfg)
    if isinstance(src, int):
        cap = open_webcam(src, cfg["CAM_BACKEND"])
        if cfg["CAM_WIDTH"]:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg["CAM_WIDTH"])
        if cfg["CAM_HEIGHT"]:
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg["CAM_HEIGHT"])
    elif live:
        cap = cv2.VideoCapture(src, cv2.CAP_FFMPEG, [
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 6000,
            cv2.CAP_PROP_READ_TIMEOUT_MSEC, 6000,
        ])
    else:
        cap = cv2.VideoCapture(src)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap, live


def prep(frame, cfg):
    """Perkecil frame bila RESIZE_WIDTH diisi (zona meja disimpan ternormalisasi, jadi aman)."""
    rw = cfg["RESIZE_WIDTH"]
    if rw and frame.shape[1] > rw:
        s = rw / frame.shape[1]
        frame = cv2.resize(frame, (rw, int(frame.shape[0] * s)), interpolation=cv2.INTER_AREA)
    return frame


def stop_requested(cfg):
    """Peluncur beberapa kamera memakai event untuk keluar dan menutup sesi dengan rapi."""
    event = cfg.get("STOP_EVENT")
    return event is not None and event.is_set()


class Clock:
    """Live: jam nyata. File rekaman: waktu video (frame/fps), jadi durasi tetap benar
    walau diproses lebih lambat/cepat dari real-time."""

    def __init__(self, live, fps):
        self.live = live
        self.fps = fps if fps and fps > 1 else 30.0
        self.t0 = time.monotonic()
        self.base = datetime.now()
        self._pause_t = None

    def now(self, frame_idx):
        tick = self._pause_t if self._pause_t is not None else time.monotonic()
        return tick - self.t0 if self.live else frame_idx / self.fps

    def stamp(self, t):
        return (self.base + timedelta(seconds=t)).strftime("%Y-%m-%d %H:%M:%S")

    def pause(self):
        if self._pause_t is None:
            self._pause_t = time.monotonic()

    def resume(self):  # waktu saat jeda tidak dihitung sebagai durasi duduk
        if self._pause_t is not None:
            self.t0 += time.monotonic() - self._pause_t
            self._pause_t = None


# =============================================================================
# Meja, sesi duduk, statistik
# =============================================================================
class Table:
    def __init__(self, name, poly, enter_sec, leave_sec, hold_sec=None):
        if hold_sec is not None and (isinstance(hold_sec, bool) or
                                    not isinstance(hold_sec, (int, float)) or
                                    not math.isfinite(hold_sec) or hold_sec <= 0):
            raise ValueError("Batas jeda sesi harus berupa angka positif.")
        self.name = name
        self.poly = poly  # np.int32 (N,2)
        self.enter_sec = enter_sec
        self.leave_sec = leave_sec if hold_sec is None else hold_sec
        self.pause_on_absence = hold_sec is not None
        self.reset()

    def reset(self):
        self.present_since = None
        self.last_seen = None
        self.session_start = None
        self.max_people = 0
        self.last_count = 0
        self.uncertain = False
        self.absent_since = None
        self.paused_seconds = 0.0

    @property
    def occupied(self):
        return self.session_start is not None

    @property
    def confirming(self):
        return self.present_since is not None and self.session_start is None

    def contains(self, pt):
        return cv2.pointPolygonTest(self.poly, (float(pt[0]), float(pt[1])), False) >= 0

    def elapsed(self, now):
        return max(0.0, min(now, self.last_seen) - self.session_start - self.paused_seconds) if self.occupied else 0.0

    def _finish(self):
        event = ("selesai", self.session_start, self.last_seen, self.max_people)
        if self.pause_on_absence:
            event += (self.elapsed(self.last_seen),)
        self.reset()
        return event

    def update(self, now, n_people):
        """Kembalikan event sesi. Mode jeda menambahkan durasi aktif pada event selesai."""
        completed = None
        # Periksa tenggat sebelum menerima deteksi yang kembali setelah gambar lama hilang.
        if self.pause_on_absence and self.occupied and now - self.last_seen >= self.leave_sec:
            completed = self._finish()
        # Deteksi yang kembali setelah jeda panjang harus dikonfirmasi ulang.
        if (self.confirming and self.last_count == 0
                and now - self.last_seen > GAP_TOLERANCE):
            self.reset()
        self.last_count = n_people
        if n_people > 0:
            if self.pause_on_absence and self.occupied and self.absent_since is not None:
                self.paused_seconds += max(0, now - self.absent_since)
                self.absent_since = None
            self.last_seen = now
            if self.present_since is None:
                self.present_since = now
            self.max_people = max(self.max_people, n_people)
            if self.session_start is None:
                if now - self.present_since >= self.enter_sec:  # terkonfirmasi duduk
                    self.session_start = self.present_since
                    return completed or ("mulai", self.session_start)
        else:
            if self.session_start is None:
                if self.present_since is not None and now - self.last_seen > GAP_TOLERANCE:
                    self.reset()  # hanya lewat / deteksi sesaat
            else:
                if self.pause_on_absence and self.absent_since is None:
                    self.absent_since = self.last_seen
                if now - self.last_seen >= self.leave_sec:
                    return self._finish()
        return completed


class Stats:
    def __init__(self, names):
        self.count = {n: 0 for n in names}
        self.total = {n: 0.0 for n in names}

    def add(self, name, dur):
        self.count[name] += 1
        self.total[name] += dur

    @property
    def n(self):
        return sum(self.count.values())

    @property
    def avg(self):
        return sum(self.total.values()) / self.n if self.n else 0.0


CSV_HEADER = ["meja", "mulai", "selesai", "durasi_detik", "durasi_hms", "orang_maks", "catatan"]


def append_csv(path, header, row):
    path = Path(path)
    new = not path.exists() or path.stat().st_size == 0
    with open(path, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new:
            w.writerow(header)
        w.writerow(row)


def log_session(path, name, clock, t_start, t_end, max_people, note="", *, duration_seconds=None):
    dur = max(0.0, t_end - t_start)
    if duration_seconds is not None:
        dur = max(0.0, min(dur, duration_seconds))
        note += " | waktu kosong tidak dihitung"
    append_csv(path, CSV_HEADER,
               [name, clock.stamp(t_start), clock.stamp(t_end), round(dur, 1), hms(dur), max_people, note])
    return dur


def write_summary(path, stats):
    date = datetime.now().strftime("%Y-%m-%d")
    header = ["tanggal", "meja", "jumlah_sesi", "total_detik", "rata_rata_detik", "rata_rata_hms"]
    print("\nRingkasan:")
    for name in stats.count:
        c, tot = stats.count[name], stats.total[name]
        if c == 0:
            continue
        avg = tot / c
        print(f"  {name}: {c} sesi | total {hms(tot)} | rata-rata {hms(avg)}")
        append_csv(path, header, [date, name, c, round(tot, 1), round(avg, 1), hms(avg)])
    if stats.n == 0:
        print("  (belum ada sesi selesai)")


# =============================================================================
# Posture & parsing hasil YOLO
# =============================================================================
def posture(kxy, kconf, thr=0.5):
    """'berdiri' / 'duduk' / None (tidak yakin -> status tidak diubah). Paling akurat dari kamera samping."""

    def pt(a, b):
        ps = [kxy[i] for i in (a, b) if kconf[i] > thr]
        return np.mean(ps, axis=0) if ps else None

    sh, hip, knee, ank = pt(5, 6), pt(11, 12), pt(13, 14), pt(15, 16)
    if sh is None or hip is None:
        return None
    torso = hip[1] - sh[1]
    if torso < 15:
        return None
    if knee is not None:  # berdiri: lutut jauh di bawah pinggul; duduk: lutut ~sejajar pinggul
        return "berdiri" if (knee[1] - hip[1]) > 0.55 * torso else "duduk"
    if ank is not None:
        return "berdiri" if (ank[1] - hip[1]) > 1.3 * torso else "duduk"
    return None


def parse_people(res, use_pose, anchor_mode):
    people = []
    if res.boxes is None or len(res.boxes) == 0:
        return people
    xyxy = res.boxes.xyxy.cpu().numpy()
    n = len(xyxy)
    ids = res.boxes.id.int().cpu().tolist() if res.boxes.id is not None else [-(i + 1) for i in range(n)]
    kxy = kconf = None
    if use_pose and res.keypoints is not None and res.keypoints.xy is not None and len(res.keypoints.xy) == n:
        kxy = res.keypoints.xy.cpu().numpy()
        kconf = (res.keypoints.conf.cpu().numpy() if res.keypoints.conf is not None
                 else np.ones(kxy.shape[:2]))
    for i, (x1, y1, x2, y2) in enumerate(xyxy):
        ax = (x1 + x2) / 2
        ay = y2 if anchor_mode == "bottom" else (y1 + y2) / 2
        post = posture(kxy[i], kconf[i]) if kxy is not None else None
        people.append({"id": ids[i], "box": (int(x1), int(y1), int(x2), int(y2)),
                       "anchor": (ax, ay), "posture": post})
    return people


# =============================================================================
# Tampilan
# =============================================================================
def draw(frame, tables, people, now, fps, stats, clock, ui):
    H, W = frame.shape[:2]
    overlay = frame.copy()
    for t in tables:
        col = COL_WAIT if t.uncertain else (COL_BUSY if t.occupied else (COL_WAIT if t.confirming else COL_FREE))
        cv2.fillPoly(overlay, [t.poly], col)
    frame = cv2.addWeighted(overlay, 0.25, frame, 0.75, 0)

    if ui["boxes"]:
        for p in people:
            x1, y1, x2, y2 = p["box"]
            cv2.rectangle(frame, (x1, y1), (x2, y2), (255, 200, 0), 1)
            label = f"#{p['id']}" if p["id"] >= 0 else "orang"
            state_label = p.get("state_label", p["posture"])
            if state_label:
                label += f" {state_label}"
            put(frame, label, (x1, max(15, y1 - 5)), 0.45, (255, 200, 0))

    for t in tables:
        if t.uncertain:
            color, text = COL_WAIT, f"{t.name} BELUM YAKIN"
        elif t.occupied:
            color, text = COL_BUSY, f"{t.name} {hms(t.elapsed(now))}"
        elif t.confirming:
            color, text = COL_WAIT, f"{t.name} ..."
        else:
            color, text = COL_FREE, f"{t.name} KOSONG"
        cv2.polylines(frame, [t.poly], True, color, 2)
        cx, cy = t.poly.mean(axis=0).astype(int)
        (tw, _), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.7, 2)
        put(frame, text, (int(cx - tw / 2), int(cy)), 0.7, color, 2)

    free = [t.name for t in tables if not t.occupied and not t.uncertain]
    busy = [t.name for t in tables if t.occupied and not t.uncertain]
    unsure = [t.name for t in tables if t.uncertain]
    pct = 100.0 * len(busy) / max(1, len(tables))
    lines = [f"Meja kosong ({len(free)}/{len(tables)}): {', '.join(free) or '-'}",
             f"Meja terisi ({len(busy)}/{len(tables)}): {', '.join(busy) or '-'}",
             f"Okupansi {pct:.0f}% | Sesi selesai {stats.n} | Rata-rata {hms(stats.avg)}",
             f"FPS {fps:.1f} | Mode: {MODE_LABELS.get(ui.get('mode', 'presence'), 'Presence')}"]
    if unsure:
        lines.insert(2, f"Belum yakin ({len(unsure)}): {', '.join(unsure)}")
    w = max(cv2.getTextSize(s, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1)[0][0] for s in lines) + 16
    cv2.rectangle(frame, (6, 6), (6 + w, 12 + 24 * len(lines)), (0, 0, 0), -1)
    for i, s in enumerate(lines):
        put(frame, s, (14, 28 + 24 * i), 0.6)

    ts = clock.stamp(now)
    (tw, _), _ = cv2.getTextSize(ts, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1)
    put(frame, ts, (W - tw - 10, 24), 0.6)
    if ui["rec"]:
        cv2.circle(frame, (W - tw - 24, 18), 6, (0, 0, 255), -1)
        put(frame, "REC", (W - tw - 62, 24), 0.55, (0, 0, 255))
    if ui["paused"]:
        put(frame, "JEDA (tekan p)", (W // 2 - 90, 40), 0.8, (0, 255, 255), 2)
    if ui["help"]:
        put(frame, "[q] keluar  [p] jeda  [s] foto  [r] rekam  [b] kotak  [h] sembunyikan bantuan",
            (10, H - 12), 0.5, (200, 200, 200))
    return frame


# =============================================================================
# Setup zona meja
# =============================================================================
def setup_guide(frame, names, point_count=0, frozen=True, editing=False, name_buffer=""):
    """Panduan di samping gambar agar instruksi tidak menutupi area meja."""
    h, w = frame.shape[:2]
    panel = np.full((max(h, 700), w + 420, 3), (26, 26, 26), np.uint8)
    panel[:h, :w] = frame
    x = w + 20

    def line(text, y, color=(220, 220, 220), scale=0.53):
        cv2.putText(panel, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)

    line("PENGATURAN MEJA", 32, COL_WAIT, 0.75)
    line("Satu zona = satu meja", 61, scale=0.63)
    line("1. BEKUKAN GAMBAR", 106, COL_FREE if frozen else COL_WAIT, 0.61)
    line("Selesai. Gambar siap diberi zona." if frozen else "Arahkan kamera, lalu tekan SPASI.", 133)
    line("2. GAMBAR SATU MEJA", 182, COL_WAIT if frozen else (140, 140, 140), 0.61)
    line("Klik kiri di sudut-sudut area kursi.", 209)
    line("Minimal 3 titik membentuk satu zona.", 233)
    line("Tekan ENTER untuk menyelesaikan meja.", 257)
    line("3. TAMBAH MEJA BERIKUTNYA", 306, scale=0.61)
    line("Klik zona meja kedua, lalu ENTER.", 333)
    line("Ulangi untuk meja ketiga, dst.", 357)
    line("Tekan S setelah SEMUA meja selesai.", 381, COL_FREE)
    line(f"Meja selesai: {len(names)} | Titik: {point_count}", 429, COL_WAIT, 0.60)
    if editing:
        line("GANTI NAMA MEJA TERAKHIR", 465, COL_WAIT)
        # Geser tampilan teks panjang; nama lengkap tetap disimpan.
        line(name_buffer[-27:] + "_", 493, scale=0.65)
        line("Backspace: hapus | ENTER: setuju", 520)
        line("ESC: batal ganti nama", 544)
    else:
        for i, name in enumerate(names[-3:]):
            line(f"- {name[:31]}", 462 + i * 25, COL_FREE)
        if len(names) > 3:
            line(f"... dan {len(names) - 3} meja lainnya", 538)
    line("T: ganti nama meja terakhir", 583)
    line("U / klik kanan: hapus titik", 607)
    line("D: hapus meja terakhir", 631)
    line("S: simpan semua | Q / ESC: batal", 670, COL_WAIT)
    return panel


def run_setup(cfg):
    win = cfg["WINDOW_NAME"]
    cap, live = open_source(cfg)
    if not cap.isOpened():
        sys.exit(f"Gagal membuka sumber video: {cfg['SOURCE']}")

    frame = None
    setup_cfg = dict(cfg, RESIZE_WIDTH=cfg["SETUP_PREVIEW_WIDTH"])
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(win, 1280, 700)
    if live:
        fails = 0
        while True:
            if stop_requested(cfg):
                cap.release()
                cv2.destroyAllWindows()
                return
            ok, f = cap.read()
            if not ok:
                fails += 1
                if fails > 100:
                    sys.exit("Tidak bisa membaca gambar dari kamera/stream.")
                cv2.waitKey(50)
                continue
            fails = 0
            f = prep(prep(f, cfg), setup_cfg)
            prev = setup_guide(f, [], frozen=False)
            cv2.imshow(win, prev)
            k = cv2.waitKey(1) & 0xFF
            if k == ord(" "):
                frame = f
                break
            if k in (ord("q"), 27):
                sys.exit(0)
    else:
        ok, frame = cap.read()
        if not ok:
            sys.exit("Gagal membaca frame pertama dari file.")
        frame = prep(prep(frame, cfg), setup_cfg)
    cap.release()

    h, w = frame.shape[:2]
    tables, cur, names = [], [], []
    editing_name, name_buffer = False, ""

    def on_mouse(event, x, y, flags, param):
        if editing_name or not (0 <= x < w and 0 <= y < h):
            return
        if event == cv2.EVENT_LBUTTONDOWN:
            cur.append((x, y))
        elif event == cv2.EVENT_RBUTTONDOWN and cur:
            cur.pop()

    cv2.setMouseCallback(win, on_mouse)
    tables_path = resolve_file(cfg["DATA_DIR"], cfg["TABLES_FILE"])

    while True:
        if stop_requested(cfg):
            cv2.destroyAllWindows()
            return
        canvas = frame.copy()
        for i, poly in enumerate(tables):
            pts = np.array(poly, np.int32)
            cv2.polylines(canvas, [pts], True, COL_FREE, 2)
            c = pts.mean(axis=0).astype(int)
            put(canvas, names[i], (int(c[0]) - 12, int(c[1])), 0.8, COL_FREE, 2)
        if cur:
            cv2.polylines(canvas, [np.array(cur, np.int32)], False, (0, 255, 255), 2)
            for p in cur:
                cv2.circle(canvas, p, 4, (0, 255, 255), -1)
        canvas = setup_guide(canvas, names, len(cur), editing=editing_name, name_buffer=name_buffer)
        cv2.imshow(win, canvas)

        k = cv2.waitKey(30) & 0xFF
        if editing_name:
            if k == 27:
                editing_name = False
            elif k == 13:
                name = name_buffer.strip()
                if name and name not in names[:-1]:
                    names[-1] = name
                    editing_name = False
                else:
                    print("Nama meja harus diisi dan tidak boleh sama dengan meja lain.")
            elif k in (8, 127):
                name_buffer = name_buffer[:-1]
            elif 32 <= k <= 126 and len(name_buffer) < 40:
                name_buffer += chr(k)
            continue
        if k in (13, ord("n")):
            if len(cur) >= 3:
                tables.append(cur.copy())
                names.append(next(f"T{j}" for j in range(1, len(names) + 2) if f"T{j}" not in names))
                cur.clear()
        elif k == ord("u") and cur:
            cur.pop()
        elif k == ord("d") and tables:
            tables.pop()
            names.pop()
        elif k == ord("t") and tables:
            editing_name, name_buffer = True, names[-1]
        elif k == ord("s"):
            if len(cur) >= 3:
                tables.append(cur.copy())
                names.append(next(f"T{j}" for j in range(1, len(names) + 2) if f"T{j}" not in names))
                cur.clear()
            if not tables:
                print("Belum ada meja yang digambar.")
                continue
            data = {"source_size": [w, h],
                    "tables": [{"name": names[i],
                                "points": [[round(x / w, 5), round(y / h, 5)] for x, y in poly]}
                               for i, poly in enumerate(tables)]}
            if tables_path.exists():
                shutil.copy(tables_path, tables_path.with_suffix(".json.bak"))
            tables_path.parent.mkdir(parents=True, exist_ok=True)
            with open(tables_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            print(f"Tersimpan: {len(tables)} meja -> {tables_path}")
            break
        elif k in (ord("q"), 27):
            print("Dibatalkan, tidak ada yang disimpan.")
            break
    cv2.destroyAllWindows()


def load_tables(path, w, h, enter_sec, leave_sec, hold_sec=None):
    if not Path(path).exists():
        sys.exit(f"{path} belum ada. Jalankan dulu:  python cafe_monitor.py --setup")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    tables = []
    for t in data["tables"]:
        pts = np.array([[px * w, py * h] for px, py in t["points"]], np.int32)
        tables.append(Table(t["name"], pts, enter_sec, leave_sec, hold_sec=t.get("away_seconds", hold_sec)))
    return tables


# =============================================================================
# Model
# =============================================================================
def load_model(cfg, use_pose, override=None):
    from ultralytics import YOLO  # import di sini agar mode lain cepat

    name = override or (cfg["MODEL_POSE"] if use_pose else cfg["MODEL_DETECT"])
    p = Path(name)
    if p.is_absolute() and p.exists():
        return YOLO(str(p)), str(p)
    if p.exists():
        return YOLO(str(p)), str(p)
    local = Path(cfg["MODELS_DIR"]) / p.name
    if local.exists():
        return YOLO(str(local)), str(local)
    print(f"Model {p.name} belum ada di {cfg['MODELS_DIR']} -> mengunduh (butuh internet, sekali saja)...")
    old = os.getcwd()
    os.chdir(cfg["MODELS_DIR"])  # Ultralytics mengunduh ke folder kerja saat ini
    try:
        model = YOLO(p.name)
    finally:
        os.chdir(old)
    return model, str(local if local.exists() else p.name)


def cuda_info():
    try:
        import torch
        if torch.cuda.is_available():
            return True, torch.cuda.get_device_name(0)
        return False, "CPU saja (PyTorch CUDA belum terpasang?)"
    except Exception as e:  # noqa
        return False, f"PyTorch tidak terbaca: {e}"


# =============================================================================
# Monitor utama
# =============================================================================
def choose_mode(window_name, initial="presence"):
    """Pilih mode lewat klik kartu atau tombol angka; tidak membuka kamera."""
    initial = resolve_mode({"MODE": initial})
    selected = None
    win = f"Pilih mode - {window_name}"
    descriptions = [
        ("Presence", "Orang di zona dihitung terisi.", "Cocok untuk kamera atas atau tubuh tertutup."),
        ("Pose ketat", "Hanya pose duduk yang terkonfirmasi dihitung.", "Pose tidak terbaca ditandai belum yakin."),
        ("Hybrid", "Pose duduk + toleransi keypoint hilang sebentar.", "Toleransi hanya setelah pernah terkonfirmasi duduk."),
    ]

    def on_click(event, x, y, flags, param):
        nonlocal selected
        if event == cv2.EVENT_LBUTTONDOWN and 20 <= x <= 800:
            for index, mode in enumerate(MODES):
                if 100 + index * 100 <= y <= 190 + index * 100:
                    selected = mode

    cv2.namedWindow(win, cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback(win, on_click)
    try:
        while selected is None:
            canvas = np.full((470, 820, 3), (28, 28, 28), np.uint8)
            cv2.putText(canvas, "PILIH MODE DETEKSI", (24, 38), cv2.FONT_HERSHEY_SIMPLEX, 0.85, COL_WAIT, 2)
            cv2.putText(canvas, window_name[:62], (24, 72), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (220, 220, 220), 1)
            for index, (title, first, second) in enumerate(descriptions):
                top = 100 + index * 100
                color = COL_FREE if MODES[index] == initial else (100, 100, 100)
                cv2.rectangle(canvas, (20, top), (800, top + 90), color, 1)
                for text, y, scale in ((f"{index + 1}. {title}", top + 25, 0.7),
                                       (first, top + 51, 0.52), (second, top + 74, 0.52)):
                    cv2.putText(canvas, text, (36, y), cv2.FONT_HERSHEY_SIMPLEX, scale, (235, 235, 235), 1)
            cv2.putText(canvas, "Klik pilihan / tekan 1, 2, 3 | ENTER: pilihan hijau | Q/ESC: batal", (24, 435),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.52, COL_WAIT, 1)
            cv2.imshow(win, canvas)
            key = cv2.waitKey(30) & 0xFF
            if key in (ord("q"), 27) or cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                return None
            if key in (ord("1"), ord("2"), ord("3")):
                selected = MODES[key - ord("1")]
            elif key == 13:
                selected = initial
        return selected
    finally:
        try:
            cv2.destroyWindow(win)
        except cv2.error:
            pass


def run_monitor(cfg):
    mode = resolve_mode(cfg)
    policy = PosturePolicy(mode, cfg["POSTURE_CONFIRM_SEC"], cfg["HYBRID_HOLD_SEC"])
    win = cfg["WINDOW_NAME"]
    show_window = cfg["SHOW_WINDOW"]
    frame_callback = cfg.get("FRAME_CALLBACK")
    key_callback = cfg.get("KEY_CALLBACK")

    def read_key(delay):
        return key_callback(delay) if key_callback else (cv2.waitKey(delay) & 0xFF)
    cap, live = open_source(cfg)
    live_url = live and str(cfg["SOURCE"]).lower().startswith(VIDEO_URL_PREFIX)
    if not cap.isOpened():
        if live_url:
            sys.exit("Gagal membuka stream. Periksa alamat video, sambungan jaringan, dan akses kamera.")
        sys.exit(f"Gagal membuka sumber video: {cfg['SOURCE']}")
    ok, first = cap.read()
    if not ok:
        sys.exit("Gagal membaca frame pertama.")
    first = prep(first, cfg)
    h, w = first.shape[:2]

    tables_path = resolve_file(cfg["DATA_DIR"], cfg["TABLES_FILE"])
    sessions_csv = resolve_file(cfg["OUTPUT_DIR"], cfg["SESSIONS_CSV"])
    summary_csv = resolve_file(cfg["OUTPUT_DIR"], cfg["SUMMARY_CSV"])
    tables = load_tables(tables_path, w, h, cfg["ENTER_SEC"], cfg["LEAVE_SEC"], hold_sec=cfg.get("SESSION_HOLD_SEC"))
    stats = Stats([t.name for t in tables])
    src_fps = cap.get(cv2.CAP_PROP_FPS)
    clock = Clock(live, src_fps)

    use_pose = mode != "presence"
    with cfg.get("MODEL_LOAD_LOCK", nullcontext()):
        model, model_label = load_model(cfg, use_pose, cfg.get("MODEL_OVERRIDE"))
    has_cuda, dev_name = cuda_info()
    source = "stream jaringan" if live_url else cfg["SOURCE"]
    print(f"Model: {model_label} | device: {dev_name} | meja: {len(tables)} | sumber: {source}")
    print(f"Hasil sesi -> {sessions_csv}")
    print(f"Mode: {MODE_LABELS[mode]} | konfirmasi pose: {cfg['POSTURE_CONFIRM_SEC']} dtk | toleransi Hybrid: {cfg['HYBRID_HOLD_SEC']} dtk", flush=True)

    kw = dict(persist=True, tracker=cfg["TRACKER"], classes=[0], conf=cfg["CONF"],
              imgsz=cfg["IMGSZ"], verbose=False)
    if cfg["DEVICE"]:
        kw["device"] = cfg["DEVICE"]
    if cfg["HALF"] and has_cuda and str(cfg["DEVICE"] or "0") != "cpu":
        from ultralytics.cfg import DEFAULT_CFG_DICT
        # Ultralytics baru mengganti half dengan quantize; tetap dukung versi lama.
        if "quantize" in DEFAULT_CFG_DICT:
            kw["quantize"] = 16
        else:
            kw["half"] = True

    ui = {"boxes": cfg["SHOW_BOXES"], "rec": False, "paused": False, "help": True, "mode": mode}
    writer = None
    every_n = max(1, int(cfg["PROCESS_EVERY_N"]))
    if show_window:
        cv2.namedWindow(win, cv2.WINDOW_NORMAL)

    pending, frame_idx, fails, fps = first, 0, 0, 0.0
    people, vis, now = [], None, 0.0
    t_prev = time.perf_counter()
    quit_flag = False

    def handle_key(k):
        nonlocal writer, quit_flag
        if k in (ord("q"), 27):
            quit_flag = True
        elif k == ord("p"):
            ui["paused"] = not ui["paused"]
            clock.pause() if ui["paused"] else clock.resume()
        elif k == ord("b"):
            ui["boxes"] = not ui["boxes"]
        elif k == ord("h"):
            ui["help"] = not ui["help"]
        elif k == ord("s") and vis is not None:
            f = Path(cfg["OUTPUT_DIR"]) / "snapshots" / f"snap_{datetime.now():%Y%m%d_%H%M%S}.jpg"
            cv2.imwrite(str(f), vis)
            print(f"Foto tersimpan: {f}")
        elif k == ord("r"):
            if writer is None:
                f = Path(cfg["OUTPUT_DIR"]) / "recordings" / f"rec_{datetime.now():%Y%m%d_%H%M%S}.mp4"
                rec_fps = src_fps if (src_fps and src_fps > 1 and not live) else max(5.0, round(fps or 15.0))
                writer = cv2.VideoWriter(str(f), cv2.VideoWriter_fourcc(*"mp4v"), rec_fps, (w, h))
                ui["rec"] = True
                print(f"Mulai merekam: {f}")
            else:
                writer.release()
                writer, ui["rec"] = None, False
                print("Rekaman dihentikan.")

    try:
        while not quit_flag and not stop_requested(cfg):
            if ui["paused"]:
                if show_window and vis is not None:
                    cv2.imshow(win, vis)
                if frame_callback:
                    frame_callback(None, monitor_snapshot(tables, people, now, fps, stats, clock, ui, (w, h)))
                handle_key(read_key(30))
                continue

            if pending is not None:
                frame, ok, pending = pending, True, None
            else:
                ok, frame = cap.read()
                if ok:
                    frame = prep(frame, cfg)
            if not ok:
                if not live:
                    break  # file selesai
                fails += 1
                if frame_callback:
                    frame_callback(None, monitor_snapshot(tables, people, now, fps, stats, clock, ui,
                                                          (w, h), connection="reconnecting"))
                handle_key(read_key(100))
                if fails >= 30:  # sambung ulang webcam / RTSP
                    print("Stream terputus, mencoba menyambung ulang...")
                    cap.release()
                    time.sleep(2)
                    cap, _ = open_source(cfg)
                    fails = 0
                continue
            fails = 0
            frame_idx += 1
            now = clock.now(frame_idx - 1)

            if frame_idx % every_n == 0 or frame_idx == 1:
                res = model.track(frame, **kw)[0]
                people = policy.update(parse_people(res, use_pose, cfg["ANCHOR"]), now)

                # Frame yang dilewati bukan pengamatan baru; jangan memperpanjang last_seen.
                for t in tables:
                    nearby = [p for p in people if t.contains(p["anchor"])]
                    n = sum(p["counted"] for p in nearby)
                    ev = t.update(now, n)
                    t.uncertain = n == 0 and any(p["pose_unknown"] for p in nearby)
                    if ev and ev[0] == "mulai":
                        print(f"[{clock.stamp(ev[1])[11:]}] {t.name} TERISI")
                    elif ev and ev[0] == "selesai":
                        dur = log_session(sessions_csv, t.name, clock, ev[1], ev[2], ev[3], f"mode={mode}",
                                          duration_seconds=ev[4] if len(ev) > 4 else None)
                        stats.add(t.name, dur)
                        print(f"[{clock.stamp(ev[2])[11:]}] {t.name} KOSONG - durasi duduk {hms(dur)}")

            t_now = time.perf_counter()
            inst = 1.0 / max(1e-6, t_now - t_prev)
            fps = inst if fps == 0 else 0.9 * fps + 0.1 * inst
            t_prev = t_now

            vis = draw(frame, tables, people, now, fps, stats, clock, ui)
            if writer is not None:
                writer.write(vis)
            if frame_callback:
                frame_callback(frame, monitor_snapshot(tables, people, now, fps, stats, clock, ui, (w, h)))
            if show_window:
                cv2.imshow(win, vis)
            handle_key(read_key(1))
    finally:
        # sesi yang masih berjalan saat program ditutup tetap dicatat
        for t in tables:
            if t.occupied:
                dur = log_session(sessions_csv, t.name, clock, t.session_start, t.last_seen, t.max_people,
                                  f"program ditutup saat sesi berjalan; mode={mode}",
                                  duration_seconds=t.elapsed(now) if t.pause_on_absence else None)
                stats.add(t.name, dur)
                print(f"{t.name}: sesi berjalan dicatat saat keluar (durasi {hms(dur)})")
        if writer is not None:
            writer.release()
        cap.release()
        if show_window:
            cv2.destroyAllWindows()
    write_summary(summary_csv, stats)
    print(f"Selesai. Data tersimpan di {cfg['OUTPUT_DIR']}")


# =============================================================================
# Alat bantu: --check dan --list-cams
# =============================================================================
def run_check(cfg):
    import platform
    print(f"Python      : {platform.python_version()} ({platform.system()})")
    print(f"OpenCV      : {cv2.__version__}")
    no_display = (sys.platform.startswith("linux")
                  and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"))
    try:
        if no_display:
            print("Jendela GUI : dilewati (tidak ada layar di sesi ini)")
        else:
            cv2.namedWindow("t")
            cv2.destroyWindow("t")
            print("Jendela GUI : OK")
    except cv2.error:
        print("Jendela GUI : GAGAL -> pasang 'opencv-python' (bukan headless):"
              " pip uninstall opencv-python-headless && pip install opencv-python")
    try:
        import torch
        print(f"PyTorch     : {torch.__version__} | CUDA tersedia: {torch.cuda.is_available()}")
        if torch.cuda.is_available():
            print(f"GPU         : {torch.cuda.get_device_name(0)} | CUDA {torch.version.cuda}")
        else:
            print("  -> GPU tidak terpakai. Pasang PyTorch versi CUDA dari pytorch.org")
    except Exception as e:  # noqa
        print(f"PyTorch     : belum terpasang ({e})")
    try:
        import ultralytics
        print(f"Ultralytics : {ultralytics.__version__}")
    except Exception as e:  # noqa
        print(f"Ultralytics : belum terpasang ({e})")
    for key in ("MODEL_DETECT", "MODEL_POSE"):
        p = Path(cfg["MODELS_DIR"]) / Path(cfg[key]).name
        print(f"{cfg[key]:<16}: {'ada' if p.exists() else 'belum ada (otomatis terunduh saat pertama dijalankan)'}  [{p}]")
    t = resolve_file(cfg["DATA_DIR"], cfg["TABLES_FILE"])
    print(f"Zona meja   : {'ada' if t.exists() else 'belum ada -> jalankan --setup'}  [{t}]")


def run_list_cams(max_index=6, backend="auto"):
    print("Mencari webcam...")
    found = False
    for i in range(max_index):
        cap = open_webcam(i, backend)
        if cap.isOpened():
            ok, f = cap.read()
            if ok:
                print(f"  --source {i}  ->  {f.shape[1]}x{f.shape[0]}")
                found = True
        cap.release()
    if not found:
        print("  Tidak ada webcam yang terbaca. Tutup aplikasi Camera/rapat yang memakai webcam,"
              " lalu periksa izin kamera Windows dan coba --camera-backend msmf.")


# =============================================================================
# Main
# =============================================================================
def main():
    ap = argparse.ArgumentParser(description="Monitor meja kafe: lama duduk customer + meja kosong")
    ap.add_argument("--setup", action="store_true", help="gambar zona meja")
    ap.add_argument("--check", action="store_true", help="cek Python/PyTorch/GPU/OpenCV/model")
    ap.add_argument("--list-cams", action="store_true", help="cari nomor webcam yang aktif")
    ap.add_argument("--source", help="0/1 webcam | file video | rtsp://...")
    ap.add_argument("--camera-backend", choices=("auto", "dshow", "msmf", "any"),
                    help="backend webcam, menimpa CAM_BACKEND")
    ap.add_argument("--pose", action="store_true", help="aktifkan deteksi berdiri/duduk")
    ap.add_argument("--mode", choices=MODES, help="presence | pose (ketat) | hybrid; diutamakan atas --pose")
    ap.add_argument("--choose-mode", action="store_true", help="tampilkan menu pilihan mode sebelum monitor")
    ap.add_argument("--model", help="nama/path model, menimpa CONFIG")
    ap.add_argument("--device", help='mis. "0" atau "cpu"')
    ap.add_argument("--conf", type=float)
    ap.add_argument("--imgsz", type=int)
    ap.add_argument("--enter-sec", type=float)
    ap.add_argument("--leave-sec", type=float)
    ap.add_argument("--tables", help="nama/path file zona meja")
    ap.add_argument("--csv", help="nama/path file sessions.csv")
    args = ap.parse_args()

    cfg = dict(CONFIG)
    for arg, key in [("source", "SOURCE"), ("device", "DEVICE"), ("conf", "CONF"), ("imgsz", "IMGSZ"),
                     ("enter_sec", "ENTER_SEC"), ("leave_sec", "LEAVE_SEC"),
                     ("tables", "TABLES_FILE"), ("csv", "SESSIONS_CSV"),
                     ("camera_backend", "CAM_BACKEND")]:
        v = getattr(args, arg)
        if v is not None:
            cfg[key] = v
    if args.pose:
        cfg["USE_POSE"] = True
        if args.mode is None:
            cfg["MODE"] = "pose"
    if args.mode is not None:
        cfg["MODE"] = args.mode
    if args.model:
        cfg["MODEL_OVERRIDE"] = args.model
    prepare_dirs(cfg)

    if args.check:
        run_check(cfg)
    elif args.list_cams:
        run_list_cams(backend=cfg["CAM_BACKEND"])
    elif args.setup:
        run_setup(cfg)
    else:
        if args.choose_mode or (cfg["CHOOSE_MODE_ON_START"] and args.mode is None and not args.pose):
            selected = choose_mode(cfg["WINDOW_NAME"], resolve_mode(cfg))
            if selected is None:
                return
            cfg["MODE"] = selected
        run_monitor(cfg)


if __name__ == "__main__":
    main()

