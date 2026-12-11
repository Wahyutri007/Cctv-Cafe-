import unittest
from datetime import date

from cafe_analytics import build_report


class AnalyticsTests(unittest.TestCase):
    def test_date_boundaries_utc_to_wib_and_incomplete_sessions(self):
        original = {"camera_id": "cam0", "camera_name": "Teras", "meja": "T1", "durasi_detik": "5"}
        data = [
            dict(original, mulai="2026-11-30T20:00:00+00:00", catatan="program ditutup saat sesi berjalan; mode=hybrid"),
            dict(original, mulai="2026-12-01 23:00:00", durasi_detik="15", catatan="mode=presence"),
            dict(original, mulai="2026-11-30 23:00:00"),
            dict(original, mulai="2026-12-01 23:00:00", durasi_detik="nan"),
            dict(original, mulai="2026-12-02 00:00:00"),
        ]
        report = build_report(data, days=1, today=date(2026, 12, 1))
        self.assertEqual(report["totals"]["sessions"], 2)
        self.assertEqual(report["totals"]["previous_sessions"], 1)
        self.assertEqual(report["totals"]["peak_hours"], [3, 23])
        self.assertEqual(report["totals"]["median_seconds"], 10)
        self.assertEqual(report["quality"], {"interrupted_sessions": 1, "invalid_rows": 1,
                                             "modes": {"hybrid": 1, "presence": 1}, "read_errors": 0})

    def test_empty_period_has_no_measured_duration_or_peak(self):
        report = build_report([], days=7, today=date(2026, 12, 1))
        self.assertIsNone(report["totals"]["average_seconds"])
        self.assertEqual(report["totals"]["peak_hours"], [])
        self.assertEqual(len(report["daily"]), 7)
        self.assertEqual(len(report["hourly"]), 24)
