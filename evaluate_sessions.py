#!/usr/bin/env python3
"""Bandingkan CSV sesi monitor dengan catatan manual, tanpa dependensi tambahan."""
import argparse
import csv
import json
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
CONFIG = {
    "SESSIONS_CSV": BASE_DIR / "output" / "sessions.csv",
    "GROUND_TRUTH_CSV": BASE_DIR / "data" / "ground_truth.csv",
    "REPORT_JSON": BASE_DIR / "output" / "evaluation.json",
    "MATCH_TOLERANCE_SEC": 5.0,
}


@dataclass(frozen=True)
class Session:
    table: str
    start: datetime
    end: datetime
    duration: float
    line: int


def load_sessions(path):
    """Terima kolom meja,mulai,selesai; durasi_detik boleh disertakan."""
    sessions = []
    with open(path, newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        if not {"meja", "mulai", "selesai"}.issubset(reader.fieldnames or []):
            raise ValueError(f"{path}: wajib ada kolom meja,mulai,selesai.")
        for row in reader:
            line = reader.line_num
            try:
                name = row["meja"].strip()
                start = datetime.fromisoformat(row["mulai"].strip())
                end = datetime.fromisoformat(row["selesai"].strip())
                if not name or start.tzinfo is not None or end.tzinfo is not None:
                    raise ValueError("nama meja wajib diisi; gunakan waktu lokal tanpa zona waktu")
                if end < start:
                    raise ValueError("selesai harus sama atau sesudah mulai")
                raw_duration = (row.get("durasi_detik") or "").strip()
                duration = float(raw_duration) if raw_duration else (end - start).total_seconds()
                if not math.isfinite(duration) or duration < 0:
                    raise ValueError("durasi_detik harus angka berhingga dan tidak negatif")
            except (ValueError, TypeError, AttributeError) as exc:
                raise ValueError(f"{path}, baris {line}: {exc}") from exc
            sessions.append(Session(name, start, end, duration, line))
    return sessions


def eligible(actual, truth, tolerance):
    """Cocok bila interval tumpang tindih, atau kedua batas dekat dalam toleransi."""
    overlap = min(actual.end, truth.end) > max(actual.start, truth.start)
    close = (abs((actual.start - truth.start).total_seconds()) <= tolerance
             and abs((actual.end - truth.end).total_seconds()) <= tolerance)
    return overlap or close


def match_table(actual, truth, tolerance):
    """Cocokkan berurutan, maksimalkan jumlah pasangan lalu minimalkan galat batas.

    Sesi satu meja diurutkan menurut waktu mulai. Setiap sesi hanya boleh dipakai
    sekali; dua sesi pecahan tidak boleh dihitung sebagai dua keberhasilan.
    """
    actual = sorted(actual, key=lambda s: (s.start, s.end, s.line))
    truth = sorted(truth, key=lambda s: (s.start, s.end, s.line))
    n, m = len(actual), len(truth)
    scores = [[(0, 0.0) for _ in range(m + 1)] for _ in range(n + 1)]
    actions = {}
    for i in range(n + 1):
        for j in range(m + 1):
            if i == j == 0:
                continue
            choices = []
            if i:
                choices.append((scores[i - 1][j], "palsu"))
            if j:
                choices.append((scores[i][j - 1], "terlewat"))
            if i and j and eligible(actual[i - 1], truth[j - 1], tolerance):
                a, g = actual[i - 1], truth[j - 1]
                cost = abs((a.start - g.start).total_seconds()) + abs((a.end - g.end).total_seconds())
                count, neg_cost = scores[i - 1][j - 1]
                choices.append(((count + 1, neg_cost - cost), "cocok"))
            score, action = max(choices, key=lambda choice: choice[0])
            scores[i][j], actions[i, j] = score, action
    pairs, false, missed = [], [], []
    i, j = n, m
    while i or j:
        action = actions[i, j]
        if action == "cocok":
            pairs.append((actual[i - 1], truth[j - 1]))
            i, j = i - 1, j - 1
        elif action == "palsu":
            false.append(actual[i - 1])
            i -= 1
        else:
            missed.append(truth[j - 1])
            j -= 1
    return pairs[::-1], false[::-1], missed[::-1]


def describe(session):
    return {"meja": session.table, "baris": session.line,
            "mulai": session.start.isoformat(sep=" "), "selesai": session.end.isoformat(sep=" "),
            "durasi_detik": session.duration}


def evaluate(actual, truth, tolerance=5.0):
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Toleransi harus angka berhingga dan tidak negatif.")
    matches, false, missed = [], [], []
    for table in sorted({s.table for s in actual + truth}):
        pairs, extras, missing = match_table([s for s in actual if s.table == table],
                                            [s for s in truth if s.table == table], tolerance)
        for a, g in pairs:
            matches.append({"meja": table, "deteksi": describe(a), "manual": describe(g),
                            "selisih_mulai_detik": (a.start - g.start).total_seconds(),
                            "selisih_selesai_detik": (a.end - g.end).total_seconds(),
                            "selisih_durasi_detik": round(a.duration - g.duration, 6)})
        false.extend(describe(s) for s in extras)
        missed.extend(describe(s) for s in missing)
    summary = {"sesi_deteksi": len(actual), "sesi_manual": len(truth), "cocok": len(matches),
               "sesi_palsu": len(false), "sesi_terlewat": len(missed),
               "presisi": len(matches) / len(actual) if actual else None,
               "recall": len(matches) / len(truth) if truth else None}
    for field in ("mulai", "selesai", "durasi"):
        summary[f"mae_{field}_detik"] = (sum(abs(r[f"selisih_{field}_detik"]) for r in matches)
                                           / len(matches) if matches else None)
    return {"ringkasan": summary, "toleransi_detik": tolerance,
            "aturan_pencocokan": "Per meja, berurutan, satu-ke-satu; interval tumpang tindih atau kedua batas dalam toleransi.",
            "pasangan": matches, "palsu": false, "terlewat": missed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sessions", type=Path, default=CONFIG["SESSIONS_CSV"])
    parser.add_argument("--truth", type=Path, default=CONFIG["GROUND_TRUTH_CSV"])
    parser.add_argument("--report", type=Path, default=CONFIG["REPORT_JSON"])
    parser.add_argument("--tolerance-sec", type=float, default=CONFIG["MATCH_TOLERANCE_SEC"])
    args = parser.parse_args()
    try:
        actual, truth = load_sessions(args.sessions), load_sessions(args.truth)
        if not truth:
            raise ValueError("Catatan manual masih kosong. Isi sesi pengamatan sebelum menghitung akurasi.")
        if args.report.resolve() in (args.sessions.resolve(), args.truth.resolve()):
            raise ValueError("Path laporan harus berbeda dari file masukan.")
        report = evaluate(actual, truth, args.tolerance_sec)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
    summary = report["ringkasan"]
    print(f"Cocok: {summary['cocok']} | Sesi palsu: {summary['sesi_palsu']} | Sesi terlewat: {summary['sesi_terlewat']}")
    for pair in report["pasangan"]:
        print(f"  {pair['meja']} (deteksi baris {pair['deteksi']['baris']}, manual baris {pair['manual']['baris']}): "
              f"mulai {pair['selisih_mulai_detik']:+.2f}s | selesai {pair['selisih_selesai_detik']:+.2f}s | "
              f"durasi {pair['selisih_durasi_detik']:+.2f}s")
    for label in ("palsu", "terlewat"):
        for session in report[label]:
            print(f"  {label.upper()}: {session['meja']} | {session['mulai']} -> {session['selesai']}")
    for field in ("mulai", "selesai", "durasi"):
        value = summary[f"mae_{field}_detik"]
        print(f"MAE {field}: {value:.2f} detik" if value is not None else f"MAE {field}: belum dapat dihitung")
    print("Selisih = deteksi - manual; nilai positif berarti lebih lambat/lebih lama.")
    print(f"Laporan: {args.report}")


if __name__ == "__main__":
    main()
