"""Uji pemisahan konfigurasi dan pembatalan setup beberapa kamera."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import cafe_monitor as monitor
import multi_camera


class MultiCameraTests(unittest.TestCase):
    def settings(self, directory, cameras=None):
        return dict(multi_camera.CONFIG, DATA_DIR=Path(directory) / "data",
                    OUTPUT_DIR=Path(directory) / "output",
                    CAMERAS=cameras if cameras is not None else multi_camera.CONFIG["CAMERAS"])

    def test_each_camera_has_independent_zones_results_and_window(self):
        with tempfile.TemporaryDirectory() as directory:
            cameras = multi_camera.camera_configs(self.settings(directory))
            first, second = cameras[0][1], cameras[1][1]
            self.assertEqual(first["SOURCE"], "0")
            self.assertEqual(second["SOURCE"], "1")
            for key in ("DATA_DIR", "OUTPUT_DIR", "WINDOW_NAME"):
                self.assertNotEqual(first[key], second[key])
            self.assertEqual(first["OUTPUT_DIR"].name, "cam0")
            self.assertEqual(second["OUTPUT_DIR"].name, "cam1")
            first["CONF"] = 0.9
            self.assertNotEqual(first["CONF"], second["CONF"])

    def test_duplicate_source_or_id_is_rejected(self):
        for cameras in ([{"ID": "cam0", "SOURCE": "0"}, {"ID": "CAM0", "SOURCE": "1"}],
                        [{"ID": "cam0", "SOURCE": "0"}, {"ID": "cam1", "SOURCE": "00"}]):
            with self.assertRaises(ValueError):
                multi_camera.camera_configs(self.settings("unused", cameras))

    def test_path_escape_and_shared_absolute_result_are_rejected(self):
        with self.assertRaises(ValueError):
            multi_camera.camera_configs(self.settings("unused", [{"ID": "../other", "SOURCE": "0"}]))
        with self.assertRaises(ValueError):
            multi_camera.camera_configs(self.settings("unused", [
                {"ID": "cam0", "SOURCE": "0", "OVERRIDES": {"SESSIONS_CSV": "../shared.csv"}}]))

    def test_per_camera_overrides_leave_other_camera_unchanged(self):
        cameras = multi_camera.camera_configs(self.settings("unused", [
            {"ID": "teras", "SOURCE": "0", "OVERRIDES": {"IMGSZ": 480}},
            {"ID": "indoor", "SOURCE": "1", "OVERRIDES": {"IMGSZ": 960}}]))
        self.assertEqual(cameras[0][1]["IMGSZ"], 480)
        self.assertEqual(cameras[1][1]["IMGSZ"], 960)
        self.assertEqual(monitor.CONFIG["IMGSZ"], 640)

    def test_setup_runs_sequentially_and_stops_on_cancel(self):
        with tempfile.TemporaryDirectory() as directory:
            cameras = multi_camera.camera_configs(self.settings(directory))
            calls = []

            def setup(cfg):
                calls.append(cfg["SOURCE"])
                if cfg["SOURCE"] == "0":
                    (cfg["DATA_DIR"] / cfg["TABLES_FILE"]).write_text('{}')

            with patch.object(monitor, "run_setup", side_effect=setup):
                self.assertFalse(multi_camera.ensure_zones(cameras))
            self.assertEqual(calls, ["0", "1"])

    def test_existing_zones_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            cameras = multi_camera.camera_configs(self.settings(directory))
            for _, cfg in cameras:
                monitor.prepare_dirs(cfg)
                (cfg["DATA_DIR"] / cfg["TABLES_FILE"]).write_text('{}')
            with patch.object(monitor, "run_setup") as setup:
                self.assertTrue(multi_camera.ensure_zones(cameras))
                setup.assert_not_called()

    def test_stop_event_is_optional_and_respected(self):
        self.assertFalse(monitor.stop_requested(dict(monitor.CONFIG)))
        event = threading.Event()
        cfg = dict(monitor.CONFIG, STOP_EVENT=event)
        self.assertFalse(monitor.stop_requested(cfg))
        event.set()
        self.assertTrue(monitor.stop_requested(cfg))


if __name__ == "__main__":
    unittest.main()
