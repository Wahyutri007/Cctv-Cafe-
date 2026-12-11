"""Pilihan mode dan penyaringan pose per identitas orang, tanpa dependensi model."""
import math
from dataclasses import dataclass


MODES = ("presence", "pose", "hybrid")
MODE_LABELS = {"presence": "Presence", "pose": "Pose ketat", "hybrid": "Hybrid"}


def resolve_mode(cfg):
    """MODE eksplisit diutamakan; USE_POSE tetap didukung untuk konfigurasi lama."""
    mode = cfg.get("MODE")
    if mode is None:
        mode = "pose" if cfg.get("USE_POSE", False) else "presence"
    if not isinstance(mode, str) or mode.strip().lower() not in MODES:
        raise ValueError("MODE harus presence, pose, atau hybrid.")
    return mode.strip().lower()


@dataclass
class PersonState:
    candidate: str | None = None
    candidate_since: float = 0.0
    confirmed: str | None = None
    last_reliable: float = float("-inf")
    last_seen: float = 0.0


class PosturePolicy:
    def __init__(self, mode, confirm_sec=0.8, hold_sec=1.5):
        self.mode = resolve_mode({"MODE": mode})
        for name, value in (("POSTURE_CONFIRM_SEC", confirm_sec), ("HYBRID_HOLD_SEC", hold_sec)):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} harus angka berhingga dan tidak negatif.")
        self.confirm_sec = confirm_sec
        self.hold_sec = hold_sec
        self.states = {}

    def update(self, people, now):
        """Hybrid hanya menoleransi pose hilang setelah duduk pernah terkonfirmasi.

        Pose berdiri langsung menghentikan penghitungan orang duduk. Toleransi
        Hybrid berlaku untuk keypoint tidak terbaca, bukan untuk pose berdiri.
        ID sementara negatif tidak dipakai untuk mewariskan status antarframe.
        """
        ttl = max(10.0, self.hold_sec, self.confirm_sec)
        self.states = {key: state for key, state in self.states.items() if now - state.last_seen <= ttl}
        result = []
        for original in people:
            person = dict(original)
            raw = person.get("posture")
            if self.mode == "presence":
                person.update(counted=True, pose_unknown=False, state_label=None, held=False)
                result.append(person)
                continue
            identity = person["id"]
            if identity < 0:
                # Tanpa identitas stabil, ambang ENTER_SEC pada meja tetap berlaku.
                person.update(counted=raw == "duduk", pose_unknown=raw is None,
                              state_label=raw or "belum yakin", held=False)
                result.append(person)
                continue
            state = self.states.setdefault(identity, PersonState())
            state.last_seen = now
            if raw in ("duduk", "berdiri"):
                if raw != state.candidate:
                    state.candidate, state.candidate_since = raw, now
                if now - state.candidate_since >= self.confirm_sec:
                    state.confirmed = raw
                if raw == state.confirmed:
                    state.last_reliable = now
            else:
                state.candidate = None
            seated = raw == "duduk" and state.confirmed == "duduk"
            held = (self.mode == "hybrid" and raw is None and state.confirmed == "duduk"
                    and now - state.last_reliable <= self.hold_sec)
            unknown = raw is None or raw != state.confirmed
            label = "duduk (toleransi)" if held else (raw if not unknown else "belum yakin")
            person.update(counted=seated or held, pose_unknown=unknown,
                          state_label=label, held=held)
            result.append(person)
        return result
