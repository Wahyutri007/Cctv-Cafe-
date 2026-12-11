"""Hitung analitik dari catatan sesi CCTV dalam waktu Jakarta."""
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import median


WIB = timezone(timedelta(hours=7), "WIB")


def _session(row):
    started = datetime.fromisoformat(row["mulai"])
    if started.tzinfo is None:
        started = started.replace(tzinfo=WIB)
    length = float(row["durasi_detik"])
    if not math.isfinite(length) or length < 0:
        raise ValueError("Durasi tidak valid.")
    note = (row.get("catatan") or "").casefold()
    mode = next((name for name in ("presence", "pose", "hybrid") if f"mode={name}" in note), "unknown")
    return started.astimezone(WIB), length, "program ditutup" in note, mode


def _group_values(groups, field):
    result = []
    for key, lengths in groups.items():
        result.append(dict(zip(field, key), sessions=len(lengths),
                           average_seconds=round(sum(lengths) / len(lengths), 1),
                           total_seconds=round(sum(lengths), 1)))
    return sorted(result, key=lambda group: (-group["sessions"], tuple(group[k] for k in field)))


def build_report(rows, errors=(), *, days=30, camera_id=None, today: date | None = None):
    today = today or datetime.now(WIB).date()
    beginning = today - timedelta(days=days - 1)
    preceding = beginning - timedelta(days=days)
    daily = {beginning + timedelta(days=index): 0 for index in range(days)}
    hours = [0] * 24
    cameras = defaultdict(list)
    tables = defaultdict(list)
    modes = defaultdict(int)
    lengths = []
    invalid = cut = previous = 0
    for row in rows:
        if camera_id and row["camera_id"] != camera_id:
            continue
        try:
            started, length, partial, mode = _session(row)
        except (KeyError, ValueError, TypeError, OverflowError):
            invalid += 1
            continue
        day = started.date()
        if preceding <= day < beginning:
            previous += 1
        if day not in daily:
            continue
        daily[day] += 1
        hours[started.hour] += 1
        camera_key = (row["camera_id"], row["camera_name"])
        cameras[camera_key].append(length)
        tables[(*camera_key, row["meja"])].append(length)
        modes[mode] += 1
        lengths.append(length)
        cut += partial

    busiest = max(hours, default=0)
    return {
        "period": {"from": beginning.isoformat(), "to": today.isoformat(), "days": days,
                   "previous_from": preceding.isoformat(), "previous_to": (beginning - timedelta(days=1)).isoformat(),
                   "timezone": "WIB", "camera_id": camera_id},
        "totals": {"sessions": len(lengths), "previous_sessions": previous,
                   "total_seconds": round(sum(lengths), 1),
                   "average_seconds": round(sum(lengths) / len(lengths), 1) if lengths else None,
                   "median_seconds": round(median(lengths), 1) if lengths else None,
                   "days_with_sessions": sum(value > 0 for value in daily.values()),
                   "peak_hours": [hour for hour, value in enumerate(hours) if value == busiest and value > 0],
                   "peak_sessions": busiest},
        "daily": [{"date": day.isoformat(), "sessions": count} for day, count in daily.items()],
        "hourly": [{"hour": hour, "sessions": count} for hour, count in enumerate(hours)],
        "by_camera": _group_values(cameras, ("camera_id", "camera_name")),
        "by_table": _group_values(tables, ("camera_id", "camera_name", "table")),
        "quality": {"interrupted_sessions": cut, "invalid_rows": invalid,
                    "modes": dict(modes), "read_errors": len(errors)},
    }
