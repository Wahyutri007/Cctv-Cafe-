"""Uji logika meja/jam dan alur setup tanpa kamera atau model asli."""
import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

import cafe_monitor as monitor


class TableTests(unittest.TestCase):
    def setUp(self):
        self.table = monitor.Table("Teras", np.array([[0, 0], [100, 0], [0, 100]], np.int32), 3, 5)

    def test_confirm_and_finish_at_last_detection(self):
        t = self.table
        self.assertIsNone(t.update(0, 1))
        self.assertTrue(t.confirming)
        self.assertIsNone(t.update(2.9, 1))
        self.assertEqual(t.update(3, 1), ("mulai", 0))
        t.update(10, 2)
        self.assertIsNone(t.update(14.9, 0))
        self.assertEqual(t.update(15, 0), ("selesai", 0, 10, 2))
        self.assertFalse(t.occupied)

    def test_short_visit_never_starts_session(self):
        t = self.table
        t.update(0, 1)
        t.update(1, 0)
        t.update(2, 0)
        self.assertFalse(t.confirming)
        self.assertFalse(t.occupied)

    def test_return_after_long_pending_gap_requires_confirmation(self):
        t = self.table
        t.update(0, 3)
        t.update(0.5, 0)
        self.assertIsNone(t.update(4, 1))
        self.assertEqual(t.present_since, 4)
        self.assertEqual(t.update(7, 1), ("mulai", 4))
        self.assertEqual(t.max_people, 1)

    def test_short_detection_gap_preserves_candidate(self):
        t = self.table
        t.update(0, 1)
        t.update(0.5, 0)
        t.update(1, 1)
        self.assertEqual(t.update(3, 1), ("mulai", 0))

    def test_peak_people_includes_confirmation(self):
        t = self.table
        t.update(0, 4)
        t.update(3, 1)
        self.assertEqual(t.max_people, 4)

    def test_timer_stops_during_leave_confirmation(self):
        t = self.table
        t.update(0, 1)
        t.update(3, 1)
        t.update(10, 1)
        t.update(11, 0)
        self.assertEqual(t.elapsed(14), 10)
        t.update(14, 1)
        self.assertEqual(t.elapsed(14), 14)

    def test_polygon_boundary_is_inside(self):
        self.assertTrue(self.table.contains((0, 0)))
        self.assertTrue(self.table.contains((20, 20)))
        self.assertFalse(self.table.contains((90, 90)))

    def test_return_within_hold_resumes_same_timer_excluding_empty_intervals(self):
        t = monitor.Table("Teras", self.table.poly, 3, 5, hold_sec=180)
        t.update(0, 1)
        t.update(3, 1)
        t.update(10, 1)
        t.update(11, 0)
        self.assertIsNone(t.update(80, 0))
        self.assertEqual(t.elapsed(80), 10)
        self.assertIsNone(t.update(90, 1))
        self.assertEqual(t.session_start, 0)
        self.assertEqual(t.elapsed(90), 10)
        t.update(100, 1)
        t.update(101, 0)
        t.update(130, 1)
        t.update(140, 1)
        self.assertEqual(t.elapsed(140), 30)
        self.assertEqual(t.update(320, 0), ("selesai", 0, 140, 1, 30))

    def test_first_frame_after_hold_expires_starts_a_new_session(self):
        t = monitor.Table("Teras", self.table.poly, 3, 5, hold_sec=15)
        t.update(0, 1)
        t.update(3, 1)
        t.update(10, 1)
        self.assertEqual(t.update(25, 1), ("selesai", 0, 10, 1, 10))
        self.assertEqual(t.present_since, 25)
        self.assertFalse(t.occupied)
        self.assertEqual(t.update(28, 1), ("mulai", 25))
        self.assertEqual(t.elapsed(28), 3)

    def test_hold_duration_is_loaded_per_table(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "tables.json"
            path.write_text(json.dumps({"tables": [
                {"name": "A", "points": [[0, 0], [1, 0], [0, 1]], "away_seconds": 30},
                {"name": "B", "points": [[0, 0], [1, 0], [0, 1]]},
            ]}))
            tables = monitor.load_tables(path, 100, 100, 3, 5, hold_sec=180)
            self.assertEqual([table.leave_sec for table in tables], [30, 180])
            self.assertTrue(all(table.pause_on_absence for table in tables))


class ClockTests(unittest.TestCase):
    @patch("cafe_monitor.time.monotonic")
    def test_live_pause_is_frozen_and_idempotent(self, tick):
        tick.return_value = 100
        clock = monitor.Clock(True, 30)
        tick.return_value = 110
        clock.pause()
        tick.return_value = 120
        clock.pause()
        self.assertEqual(clock.now(999), 10)
        clock.resume()
        tick.return_value = 125
        self.assertEqual(clock.now(999), 15)
        clock.resume()
        self.assertEqual(clock.now(999), 15)

    def test_file_clock_uses_frame_time(self):
        self.assertEqual(monitor.Clock(False, 25).now(50), 2)
        self.assertEqual(monitor.Clock(False, 0).now(30), 1)


class WorkflowTests(unittest.TestCase):
    def test_browser_callbacks_do_not_open_or_poll_opencv_windows(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            cfg = dict(monitor.CONFIG, DATA_DIR=folder, OUTPUT_DIR=folder, ENTER_SEC=0,
                       HALF=False, SHOW_WINDOW=False)
            (folder / "tables.json").write_text(json.dumps({"tables": [
                {"name": "T1", "points": [[0, 0], [1, 0], [1, 1]]}]}))
            cap, model, sink = Mock(), Mock(), Mock()
            cap.isOpened.return_value = True
            cap.get.return_value = 25
            cap.read.return_value = (True, np.zeros((100, 100, 3), np.uint8))
            model.track.return_value = [Mock()]
            cfg.update(FRAME_CALLBACK=sink, KEY_CALLBACK=lambda delay: ord("q"))
            with patch.object(monitor, "open_source", return_value=(cap, False)), \
                    patch.object(monitor, "load_model", return_value=(model, "model_uji")), \
                    patch.object(monitor, "cuda_info", return_value=(False, "CPU")), \
                    patch.object(monitor, "parse_people", return_value=[]), \
                    patch.object(monitor.cv2, "namedWindow") as window, \
                    patch.object(monitor.cv2, "imshow") as show, \
                    patch.object(monitor.cv2, "waitKey") as keys:
                monitor.run_monitor(cfg)
            window.assert_not_called()
            show.assert_not_called()
            keys.assert_not_called()
            self.assertEqual(sink.call_count, 1)
            self.assertEqual(sink.call_args.args[1]["tables"][0]["status"], "free")
            cap.release.assert_called_once()

    def test_modes_produce_different_sessions_and_mark_uncertainty(self):
        for mode, expected in (("presence", 6.0), ("pose", 2.9), ("hybrid", 3.3)):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                cfg = dict(monitor.CONFIG, DATA_DIR=folder, OUTPUT_DIR=folder, MODE=mode,
                           ENTER_SEC=0, LEAVE_SEC=0.5, POSTURE_CONFIRM_SEC=0,
                           HYBRID_HOLD_SEC=0.45, HALF=False)
                (folder / "tables.json").write_text(json.dumps({"tables": [
                    {"name": "Teras", "points": [[0, 0], [1, 0], [1, 1], [0, 1]]}]}))
                cap, model = Mock(), Mock()
                frame = np.zeros((100, 100, 3), np.uint8)
                cap.isOpened.return_value = True
                cap.get.return_value = 10
                cap.read.side_effect = [(True, frame.copy()) for _ in range(61)] + [(False, None)]
                observations = [[{"id": 1, "anchor": (50, 50), "box": (20, 20, 70, 70),
                                  "posture": "duduk" if 10 <= index < 40 else None}] for index in range(61)]
                uncertain = []

                def draw(frame, tables, *args):
                    uncertain.append(tables[0].uncertain)
                    return frame

                model.track.return_value = [Mock()]
                with patch.object(monitor, "open_source", return_value=(cap, False)), \
                        patch.object(monitor, "load_model", return_value=(model, "model_uji")) as load, \
                        patch.object(monitor, "cuda_info", return_value=(False, "CPU")), \
                        patch.object(monitor, "parse_people", side_effect=observations), \
                        patch.object(monitor, "draw", side_effect=draw), \
                        patch.object(monitor.cv2, "namedWindow"), \
                        patch.object(monitor.cv2, "imshow"), \
                        patch.object(monitor.cv2, "destroyAllWindows"), \
                        patch.object(monitor.cv2, "waitKey", return_value=-1):
                    monitor.run_monitor(cfg)
                with (folder / "sessions.csv").open(encoding="utf-8-sig", newline="") as stream:
                    rows = list(csv.DictReader(stream))
                self.assertEqual(len(rows), 1)
                self.assertAlmostEqual(float(rows[0]["durasi_detik"]), expected)
                self.assertIn(f"mode={mode}", rows[0]["catatan"])
                self.assertEqual(load.call_args.args[1], mode != "presence")
                self.assertEqual(any(uncertain), mode != "presence")

    def test_csv_contains_actual_duration_and_custom_name(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sessions.csv"
            clock = monitor.Clock(False, 25)
            self.assertEqual(monitor.log_session(path, "Teras A", clock, 1, 11.5, 2), 10.5)
            monitor.log_session(path, "Teras A", clock, 20, 30, 1)
            with path.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["meja"], "Teras A")
            self.assertEqual(rows[0]["durasi_detik"], "10.5")

    def test_runtime_hold_keeps_one_session_and_writes_active_duration_on_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            cfg = dict(monitor.CONFIG, DATA_DIR=folder, OUTPUT_DIR=folder, MODE="presence",
                       ENTER_SEC=0, SESSION_HOLD_SEC=180, HALF=False, SHOW_WINDOW=False)
            (folder / "tables.json").write_text(json.dumps({"tables": [
                {"name": "Teras", "points": [[0, 0], [1, 0], [1, 1], [0, 1]]}]}))
            frame = np.zeros((100, 100, 3), np.uint8)
            cap, model = Mock(), Mock()
            cap.isOpened.return_value = True
            cap.get.return_value = 2
            cap.read.side_effect = [(True, frame) for _ in range(61)] + [(False, None)]
            model.track.return_value = [Mock()]
            person = {"id": 1, "anchor": (50, 50), "box": (20, 20, 70, 70), "posture": None}
            observations = [[person] if index <= 10 or 41 <= index <= 50 else [] for index in range(61)]
            frames = []
            cfg["FRAME_CALLBACK"] = lambda frame, data: frames.append(data)
            cfg["KEY_CALLBACK"] = lambda delay: -1
            with patch.object(monitor, "open_source", return_value=(cap, False)), patch.object(
                    monitor, "load_model", return_value=(model, "model_uji")), patch.object(
                    monitor, "cuda_info", return_value=(False, "CPU")), patch.object(
                    monitor, "parse_people", side_effect=observations), patch.object(
                    monitor, "draw", return_value=frame):
                monitor.run_monitor(cfg)
            self.assertEqual(frames[40]["tables"][0]["elapsed"], 5)
            self.assertEqual(frames[41]["tables"][0]["elapsed"], 5)
            self.assertEqual(frames[50]["tables"][0]["elapsed"], 9.5)
            self.assertTrue(frames[60]["tables"][0]["session_active"])
            with (folder / "sessions.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 1)
            self.assertEqual(float(rows[0]["durasi_detik"]), 9.5)
            self.assertIn("waktu kosong tidak dihitung", rows[0]["catatan"])

    def test_setup_saves_custom_name_and_normalized_zone(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = dict(monitor.CONFIG, DATA_DIR=Path(directory))
            cap = Mock()
            cap.isOpened.return_value = True
            cap.read.return_value = (True, np.zeros((100, 200, 3), np.uint8))

            def draw_zone(win, callback):
                for x, y in ((20, 10), (180, 10), (180, 90)):
                    callback(monitor.cv2.EVENT_LBUTTONDOWN, x, y, 0, None)

            # Meja pertama selesai, nama T1 dihapus lalu diganti dengan Teras.
            keys = [ord("n"), ord("t"), 8, 8, *map(ord, "Teras"), 13, ord("s")]
            with patch.object(monitor, "open_source", return_value=(cap, False)), \
                    patch.object(monitor.cv2, "namedWindow"), \
                    patch.object(monitor.cv2, "resizeWindow"), \
                    patch.object(monitor.cv2, "imshow"), \
                    patch.object(monitor.cv2, "destroyAllWindows"), \
                    patch.object(monitor.cv2, "setMouseCallback", side_effect=draw_zone), \
                    patch.object(monitor.cv2, "waitKey", side_effect=keys):
                monitor.run_setup(cfg)
            data = json.loads((Path(directory) / "tables.json").read_text())
            self.assertEqual(data["tables"][0]["name"], "Teras")
            self.assertEqual(data["tables"][0]["points"][0], [0.1, 0.1])
            tables = monitor.load_tables(Path(directory) / "tables.json", 400, 200, 3, 5)
            self.assertEqual(tables[0].name, "Teras")
            np.testing.assert_array_equal(tables[0].poly[0], [40, 20])

    def test_auto_backend_falls_back_when_first_cannot_open(self):
        unavailable, available = Mock(), Mock()
        unavailable.isOpened.return_value = False
        available.isOpened.return_value = True
        with patch.object(monitor.os, "name", "nt"), \
                patch.object(monitor.cv2, "VideoCapture", side_effect=[unavailable, available]) as capture:
            self.assertIs(monitor.open_webcam(0), available)
            self.assertEqual(capture.call_args_list[1].args, (0, monitor.cv2.CAP_MSMF))
        unavailable.release.assert_called_once()

    def test_setup_accepts_multiple_tables_and_ignores_guide_clicks(self):
        with tempfile.TemporaryDirectory() as directory:
            cfg = dict(monitor.CONFIG, DATA_DIR=Path(directory))
            cap = Mock()
            cap.isOpened.return_value = True
            cap.read.return_value = (True, np.zeros((200, 400, 3), np.uint8))
            callback = None

            def attach(win, handler):
                nonlocal callback
                callback = handler

            keys = iter([ord("n"), ord("n"), ord("s")])

            def next_key(delay):
                key = next(keys)
                if key == ord("n"):
                    for x, y in ((10, 10), (100, 10), (100, 100), (450, 10)):
                        callback(monitor.cv2.EVENT_LBUTTONDOWN, x, y, 0, None)
                return key

            with patch.object(monitor, "open_source", return_value=(cap, False)), \
                    patch.object(monitor.cv2, "namedWindow"), \
                    patch.object(monitor.cv2, "resizeWindow"), \
                    patch.object(monitor.cv2, "imshow"), \
                    patch.object(monitor.cv2, "destroyAllWindows"), \
                    patch.object(monitor.cv2, "setMouseCallback", side_effect=attach), \
                    patch.object(monitor.cv2, "waitKey", side_effect=next_key):
                monitor.run_setup(cfg)
            data = json.loads((Path(directory) / "tables.json").read_text())
            self.assertEqual([t["name"] for t in data["tables"]], ["T1", "T2"])
            self.assertTrue(all(len(t["points"]) == 3 for t in data["tables"]))

    def test_skipped_frames_do_not_extend_session(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            cfg = dict(monitor.CONFIG, DATA_DIR=folder, OUTPUT_DIR=folder, PROCESS_EVERY_N=3,
                       ENTER_SEC=0, HALF=False)
            zone = {"tables": [{"name": "Teras", "points": [[0, 0], [1, 0], [1, 1], [0, 1]]}]}
            (folder / "tables.json").write_text(json.dumps(zone))
            cap, model = Mock(), Mock()
            frame = np.zeros((100, 100, 3), np.uint8)
            cap.isOpened.return_value = True
            cap.get.return_value = 10
            cap.read.side_effect = [(True, frame.copy()) for _ in range(5)] + [(False, None)]
            people = [{"id": 1, "anchor": (50, 50), "box": (20, 20, 70, 70), "posture": None}]
            model.track.return_value = [Mock()]
            with patch.object(monitor, "open_source", return_value=(cap, False)), \
                    patch.object(monitor, "load_model", return_value=(model, "model_uji")), \
                    patch.object(monitor, "cuda_info", return_value=(False, "CPU")), \
                    patch.object(monitor, "parse_people", return_value=people), \
                    patch.object(monitor.cv2, "namedWindow"), \
                    patch.object(monitor.cv2, "imshow"), \
                    patch.object(monitor.cv2, "destroyAllWindows"), \
                    patch.object(monitor.cv2, "waitKey", return_value=-1):
                monitor.run_monitor(cfg)
            with (folder / "sessions.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(rows[0]["durasi_detik"], "0.2")
            self.assertEqual(model.track.call_count, 2)
            self.assertFalse((folder / "snapshots").exists())
            self.assertFalse((folder / "recordings").exists())


if __name__ == "__main__":
    unittest.main()
