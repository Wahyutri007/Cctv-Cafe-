"""Data tampilan dan riwayat; tidak menyimpan gambar kamera."""
import csv
from pathlib import Path


STATUS_LABELS = {
    "free": "Kosong", "occupied": "Terisi", "confirming": "Memeriksa",
    "uncertain": "Belum yakin", "offline": "Tidak dipantau",
}


def table_status(table):
    if table.uncertain:
        return "uncertain"
    if table.occupied:
        return "occupied"
    return "confirming" if table.confirming else "free"


def snapshot(tables, people, now, fps, stats, clock, ui, source_size, connection="online"):
    return {
        "connection": connection, "mode": ui["mode"], "fps": float(fps),
        "paused": ui["paused"], "recording": ui["rec"], "boxes": ui["boxes"],
        "stamp": clock.stamp(now), "now": now, "source_size": list(source_size),
        "sessions": stats.n, "average": stats.avg, "people": people,
        "tables": [{"name": table.name, "status": table_status(table),
                    "elapsed": table.elapsed(now), "people": table.last_count,
                    "session_active": table.occupied,
                    "polygon": table.poly.tolist()} for table in tables],
    }


def load_history(cameras, limit=200):
    """Baca CSV asli, gabungkan identitas kamera, lalu urutkan sesi terbaru."""
    result, errors = [], []
    for camera_id, cfg in cameras:
        path = Path(cfg["SESSIONS_CSV"])
        if not path.is_absolute():
            path = Path(cfg["OUTPUT_DIR"]) / path
        if not path.exists():
            continue
        try:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                if not {"meja", "mulai", "selesai", "durasi_detik"}.issubset(reader.fieldnames or []):
                    raise ValueError("Kolom CSV tidak sesuai format sesi.")
                for row in reader:
                    if not row.get("meja") or not row.get("mulai"):
                        continue
                    result.append(dict(row, camera_id=camera_id, camera_name=cfg["WINDOW_NAME"].split(" [")[0]))
        except (OSError, UnicodeError, csv.Error, ValueError) as exc:
            errors.append(f"{camera_id}: {exc}")
    result.sort(key=lambda row: (row.get("selesai", ""), row.get("mulai", "")), reverse=True)
    return result[:limit], errors
