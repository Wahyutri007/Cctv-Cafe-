"""Status kesiapan meja dari okupansi dan pemeriksaan permukaan yang berulang."""
import queue
import math
import threading
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

from cafe_ai import AIUnavailable


LABELS = {
    "occupied": "Terisi",
    "away": "Ditinggal sebentar",
    "dirty": "Kosong perlu dibersihkan",
    "ready": "Siap digunakan",
    "unknown": "Belum dapat dipastikan",
}


@dataclass
class TableReadiness:
    away_seconds: float = 180
    occupied: bool = False
    blocked: bool = False
    last_presence: float | None = None
    epoch: int = 0
    candidate: str = "unknown"
    confirmations: int = 0
    checked_at: float = float("-inf")
    requested_at: float = float("-inf")
    reason: str = "Permukaan meja belum diperiksa."
    reference: np.ndarray | None = field(default=None, repr=False)
    last_status: str = "unknown"
    ready_at: int | None = None
    used: bool = False

    def invalidate(self, reason):
        self.epoch += 1
        self.candidate = "unknown"
        self.confirmations = 0
        self.checked_at = float("-inf")
        self.reason = reason
        self.ready_at = None

    def observe(self, occupied, blocked, now):
        if (occupied, blocked) != (self.occupied, self.blocked):
            self.invalidate("Menunggu pemeriksaan saat meja tidak terhalang.")
        self.occupied, self.blocked = occupied, blocked
        if occupied:
            self.last_presence = now
            self.used = True

    def scene_changed(self, image):
        thumbnail = cv2.resize(image, (48, 48))
        changed = self.reference is not None and float(
            np.abs(thumbnail.astype(np.float32) - self.reference.astype(np.float32)).mean()
        ) > 18
        if changed:
            self.invalidate("Permukaan berubah. Menunggu pemeriksaan ulang.")
        self.reference = thumbnail

    def accept(self, epoch, result, requested, now):
        # Hasil untuk gambar sebelum pelanggan datang tidak boleh mengubah keadaan berikutnya.
        if self.epoch != epoch or self.occupied or self.blocked or now - requested > 45:
            return
        state = result["state"]
        if now - self.checked_at > 90:
            self.confirmations = 0
        self.confirmations = self.confirmations + 1 if state == self.candidate else 1
        self.candidate, self.checked_at = state, now
        self.reason = result["reason"]
        if state == "dirty" and self.confirmations >= 2:
            self.used = True

    def status(self, now, *, online, configured):
        status = "unknown"
        reason = self.reason
        if not online:
            reason = "Pemantauan kamera belum aktif atau gambar sudah kedaluwarsa."
        elif self.occupied:
            status, reason = "occupied", "Orang terdeteksi memakai area kursi."
        elif self.blocked:
            reason = "Area meja terhalang atau deteksi orang belum pasti."
        elif self.last_presence is not None and now - self.last_presence < self.away_seconds:
            remaining = math.ceil(self.away_seconds - (now - self.last_presence))
            status, reason = "away", f"Jeda pelanggan tersisa {remaining // 60:02d}:{remaining % 60:02d}. Meja belum ditawarkan."
        elif not configured:
            reason = "Area permukaan meja belum diatur."
        elif now - self.checked_at > 90:
            reason = "Menunggu hasil pemeriksaan permukaan terbaru."
        elif self.confirmations >= 2 and self.candidate in ("clean", "dirty"):
            status = "ready" if self.candidate == "clean" else "dirty"
        elif self.candidate == "personal_items":
            reason = "Barang pribadi masih terlihat. Pemakaian meja belum dapat dipastikan."
        if status == "ready" and self.last_status != "ready" and self.used:
            self.ready_at = round(time.time() * 1000)
        if status != "ready":
            self.ready_at = None
        self.last_status = status
        return {"status": status, "label": LABELS[status], "reason": reason, "ready_at": self.ready_at}


def table_crop(frame, points):
    polygon = np.array(points, np.float32) * (frame.shape[1], frame.shape[0])
    polygon = np.rint(polygon).astype(np.int32)
    x, y, width, height = cv2.boundingRect(polygon)
    x, y = max(0, x), max(0, y)
    width, height = min(width, frame.shape[1] - x), min(height, frame.shape[0] - y)
    if min(width, height) < 24:
        return None
    crop = frame[y:y + height, x:x + width].copy()
    mask = np.zeros(crop.shape[:2], np.uint8)
    cv2.fillPoly(mask, [polygon - (x, y)], 255)
    crop[mask == 0] = 128
    scale = min(1, 512 / max(crop.shape[:2]))
    return cv2.resize(crop, (round(width * scale), round(height * scale))) if scale < 1 else crop


class TableInspections:
    """Satu permintaan AI per giliran, tanpa menahan pengambilan frame kamera."""
    def __init__(self, assistant):
        self.assistant = assistant
        self.queue = queue.Queue(maxsize=1)
        self.lock = threading.Lock()
        self.thread = None
        self.closed = False

    def submit(self, image, callback):
        with self.lock:
            if self.closed or self.queue.full():
                return False
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, daemon=True, name="table-inspections")
                self.thread.start()
            self.queue.put_nowait((image.copy(), callback))
            return True

    def _run(self):
        while True:
            item = self.queue.get()
            if item is None:
                return
            image, callback = item
            result = {"state": "unknown", "reason": "Pemeriksaan AI belum tersedia."}
            try:
                ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 82])
                if ok:
                    result = self.assistant.inspect_table(encoded.tobytes())
            except (AIUnavailable, OSError, ValueError, cv2.error) as exc:
                result["reason"] = str(exc)[:180]
            callback(result)

    def close(self):
        with self.lock:
            self.closed = True
            while not self.queue.empty():
                self.queue.get_nowait()
            if self.thread is not None:
                self.queue.put_nowait(None)
