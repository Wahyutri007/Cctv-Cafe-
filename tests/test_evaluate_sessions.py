"""Kasus evaluasi dengan jawaban yang diketahui, bukan data lapangan."""
import csv
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from evaluate_sessions import Session, evaluate, load_sessions


def session(start, end, table="Teras", line=2):
    base = datetime(2026, 11, 27, 10)
    return Session(table, base + timedelta(seconds=start), base + timedelta(seconds=end), end - start, line)


class EvaluationTests(unittest.TestCase):
    def test_signed_errors_false_and_missed_sessions(self):
        actual = [session(12, 75), session(200, 220, line=3)]
        truth = [session(10, 70), session(100, 130, line=3)]
        report = evaluate(actual, truth)
        self.assertEqual(report["ringkasan"]["cocok"], 1)
        self.assertEqual(report["ringkasan"]["sesi_palsu"], 1)
        self.assertEqual(report["ringkasan"]["sesi_terlewat"], 1)
        pair = report["pasangan"][0]
        self.assertEqual(pair["selisih_mulai_detik"], 2)
        self.assertEqual(pair["selisih_selesai_detik"], 5)
        self.assertEqual(pair["selisih_durasi_detik"], 3)

    def test_never_matches_different_tables(self):
        report = evaluate([session(0, 10, "A")], [session(0, 10, "B")])
        self.assertEqual(report["ringkasan"]["cocok"], 0)

    def test_split_session_matches_only_once_and_chooses_closest(self):
        report = evaluate([session(0, 30), session(35, 100, line=3)], [session(0, 100)])
        self.assertEqual(report["ringkasan"]["cocok"], 1)
        self.assertEqual(report["ringkasan"]["sesi_palsu"], 1)
        self.assertEqual(report["pasangan"][0]["deteksi"]["baris"], 3)

    def test_maximizes_pairs_before_minimizing_error(self):
        report = evaluate([session(0, 80), session(90, 100)], [session(0, 10), session(20, 100)])
        self.assertEqual(report["ringkasan"]["cocok"], 2)

    def test_zero_duration_can_match_within_tolerance(self):
        self.assertEqual(evaluate([session(10, 10)], [session(12, 12)], 2)["ringkasan"]["cocok"], 1)
        self.assertEqual(evaluate([session(10, 10)], [session(12, 12)], 1)["ringkasan"]["cocok"], 0)

    def test_empty_detections_are_all_missed_without_fabricated_mae(self):
        summary = evaluate([], [session(0, 10)])["ringkasan"]
        self.assertEqual(summary["sesi_terlewat"], 1)
        self.assertIsNone(summary["mae_durasi_detik"])

    def test_invalid_tolerance_is_rejected(self):
        for value in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                evaluate([], [], value)

    def test_bom_and_declared_duration_preserve_subsecond_precision(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sessions.csv"
            with path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["meja", "mulai", "selesai", "durasi_detik"])
                writer.writerow(["Teras A", "2026-11-27 10:00:00", "2026-11-27 10:00:01", "1.4"])
            loaded = load_sessions(path)
            self.assertEqual(loaded[0].duration, 1.4)
            self.assertEqual(loaded[0].table, "Teras A")

    def test_bad_csv_is_rejected_with_line_number(self):
        for end, duration in (("2026-11-27 09:00:00", ""), ("2026-11-27 10:01:00", "nan")):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "bad.csv"
                path.write_text("meja,mulai,selesai,durasi_detik\n"
                                f"A,2026-11-27 10:00:00,{end},{duration}\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "baris 2"):
                    load_sessions(path)


if __name__ == "__main__":
    unittest.main()
