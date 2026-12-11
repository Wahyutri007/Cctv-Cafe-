"""Uji data dashboard, penyimpanan zona, dan API tanpa membuka webcam."""
import csv
import io
import json
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
from fastapi.testclient import TestClient

import cafe_monitor as monitor
import multi_camera
from cafe_analytics import WIB
from dashboard_runtime import CameraRuntime, MonitorManager, validated_zones
from dashboard_server import CONFIG, create_app
from monitor_state import load_history, snapshot
from network_cameras import NetworkCameras


VALID_ZONE = {"source_size": [1280, 720], "tables": [
    {"name": "Teras A", "points": [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5], [0.1, 0.5]]}]}


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.settings = dict(CONFIG, PREFERENCES_FILE=self.root / "preferences.json", AUTO_START=False)
        configs = multi_camera.camera_configs(dict(multi_camera.CONFIG, DATA_DIR=self.root / "data",
                                                    OUTPUT_DIR=self.root / "output"))
        self.manager = MonitorManager(configs, self.settings)
        self.camera = self.manager.cameras["cam0"]
        self.camera.zones_path.parent.mkdir(parents=True)
        self.camera.zones_path.write_text(json.dumps(VALID_ZONE), encoding="utf-8")
        self.client = TestClient(create_app(self.manager, self.settings))

    def tearDown(self):
        self.directory.cleanup()

    def test_zones_reject_duplicate_names_invalid_points_and_crossings(self):
        bad_cases = [
            {"tables": []},
            {"tables": VALID_ZONE["tables"] * 2},
            {"tables": [{"name": "A", "points": [[0, 0], [1, 0], [2, 1]]}]},
            {"tables": [{"name": "A", "points": [[0, 0], [0.5, 0.5], [1, 1]]}]},
            {"tables": [{"name": "A", "points": [[0, 0], [1, 0.8], [0, 1], [0.8, 0]]}]},
            {"tables": [{"name": "A", "points": [[0, 0], [float("nan"), 1], [1, 0]]}]},
        ]
        for data in bad_cases:
            with self.subTest(data=data), self.assertRaises(ValueError):
                validated_zones(data)

    def test_concave_zone_remains_supported(self):
        data = {"tables": [{"name": "Sudut", "points": [[0, 0], [1, 0], [0.5, 0.5], [1, 1], [0, 1]]}]}
        self.assertEqual(len(validated_zones(data)["tables"][0]["points"]), 5)

    def test_invalid_save_does_not_stop_camera_or_replace_file(self):
        before = self.camera.zones_path.read_bytes()
        with patch.object(self.camera, "stop") as stop:
            with self.assertRaises(ValueError):
                self.camera.save_zones({"tables": []})
        stop.assert_not_called()
        self.assertEqual(self.camera.zones_path.read_bytes(), before)

    def test_valid_save_keeps_backup_and_normalized_coordinates(self):
        old = self.camera.zones_path.read_text()
        updated = json.loads(json.dumps(VALID_ZONE))
        updated["tables"][0]["name"] = "Teras B"
        self.camera.save_zones(updated)
        self.assertEqual(self.camera.zones_path.with_suffix(".json.bak").read_text(), old)
        self.assertEqual(self.camera.zones()["tables"][0]["name"], "Teras B")

    def test_stale_and_stopped_tables_are_not_reported_as_available(self):
        self.camera.data = {"tables": [{"name": "T1", "status": "free"}]}
        self.assertEqual(self.camera.status()["tables"][0]["status"], "offline")
        self.camera.phase = "online"
        self.camera.last_frame = time.monotonic() - 20
        self.assertEqual(self.camera.status()["phase"], "reconnecting")
        self.assertEqual(self.camera.status()["tables"][0]["status"], "offline")
        self.assertEqual(self.camera.data["tables"][0]["status"], "free")

    def test_frames_are_jpeg_in_memory_and_not_saved_automatically(self):
        data = {"mode": "presence", "paused": False, "recording": False, "boxes": False, "tables": [], "people": [], "fps": 20}
        self.camera.publish(np.zeros((90, 160, 3), np.uint8), data)
        self.assertTrue(self.camera.jpeg.startswith(b"\xff\xd8"))
        self.assertTrue(self.camera.raw_jpeg.startswith(b"\xff\xd8"))
        self.assertEqual(self.camera.frame_seq, 1)
        self.assertFalse(list(self.root.rglob("*.jpg")))
        self.assertFalse(list(self.root.rglob("*.mp4")))

    def test_mode_preferences_round_trip_without_changing_other_camera(self):
        self.camera.change_mode("hybrid")
        self.manager.save_preferences()
        configs = [(key, camera.cfg) for key, camera in self.manager.cameras.items()]
        restored = MonitorManager(configs, self.settings)
        self.assertEqual(restored.cameras["cam0"].cfg["MODE"], "hybrid")
        self.assertEqual(restored.cameras["cam1"].cfg["MODE"], "presence")

    def test_api_status_and_missing_camera(self):
        response = self.client.get("/api/status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["cameras"]), 2)
        self.assertFalse(response.json()["recording_automatic"])
        self.assertEqual(self.client.get("/api/cameras/other/frame").status_code, 404)
        self.assertEqual(self.client.get("/api/cameras/cam0/frame").status_code, 409)

    def test_visitor_display_is_uncertain_when_stopped_and_includes_camera_metadata(self):
        response = self.client.get("/api/display")
        self.assertEqual(response.status_code, 200)
        tables = response.json()["tables"]
        self.assertEqual(tables[0]["status"], "unknown")
        self.assertEqual(set(tables[0]), {"id", "name", "floor", "status", "label", "reason", "ready_at",
                                         "elapsed", "session_active"})
        public_camera = response.json()["cameras"][0]
        self.assertEqual(public_camera["id"], "cam0")
        self.assertEqual(public_camera["phase"], "stopped")
        self.assertNotIn("source", public_camera)
        self.assertNotIn("jpeg", public_camera)
        self.assertEqual(self.client.get("/display").status_code, 200)

    def test_old_inspection_cannot_offer_table_after_new_customer_arrives(self):
        zone = json.loads(json.dumps(VALID_ZONE))
        zone["tables"][0].update(floor="Lantai 2", surface=zone["tables"][0]["points"])
        self.camera.save_zones(zone)
        inspector = Mock()
        inspector.submit.return_value = True
        self.camera.inspections = inspector
        frame = np.zeros((100, 100, 3), np.uint8)
        data = {"tables": [{"name": "Teras A", "status": "free", "people": 0,
                             "polygon": [[10, 10], [50, 10], [50, 50], [10, 50]]}],
                "people": [], "mode": "presence", "fps": 20, "source_size": [100, 100]}
        self.camera.publish(frame, data)
        callback = inspector.submit.call_args.args[1]
        data["tables"][0].update(status="occupied", people=1)
        data["people"] = [{"id": 1, "anchor": [20, 20], "box": [10, 10, 30, 30]}]
        self.camera.publish(frame, data)
        callback({"state": "clean", "reason": "Hasil lama"})
        public = self.manager.display_status()["tables"][0]
        self.assertEqual((public["status"], public["floor"]), ("occupied", "Lantai 2"))
        self.assertIsNone(public["ready_at"])
        display_camera = self.manager.display_status()["cameras"][0]
        self.assertEqual(display_camera["tables"][0]["polygon"], [[.1, .1], [.5, .1], [.5, .5], [.1, .5]])

    def test_api_invalid_mode_and_zone_do_not_modify_settings(self):
        self.assertEqual(self.client.post("/api/cameras/cam0/mode", json={"mode": "wrong"}).status_code, 422)
        response = self.client.put("/api/cameras/cam0/zones", json={"source_size": [1280, 720], "tables": []})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.camera.cfg["MODE"], "presence")

    def test_api_mode_changes_persist_without_starting_a_stopped_camera(self):
        response = self.client.post("/api/cameras/cam0/mode", json={"mode": "hybrid"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.camera.cfg["MODE"], "hybrid")
        self.assertIsNone(self.camera.thread)
        self.assertTrue(Path(self.settings["PREFERENCES_FILE"]).exists())

    def test_cross_origin_control_is_rejected(self):
        with patch.object(self.manager, "start_all") as start:
            response = self.client.post("/api/control-all", json={"action": "start"}, headers={"Origin": "https://unrelated.example"})
        self.assertEqual(response.status_code, 403)
        start.assert_not_called()

    def test_camera_registration_persists_with_unique_paths_and_does_not_start_unless_requested(self):
        response = self.client.post("/api/cameras", json={"name": "Teras belakang", "source": "02", "start": False})
        self.assertEqual(response.status_code, 201)
        added = response.json()["camera"]
        self.assertEqual((added["id"], added["source"], added["phase"]), ("cam2", "2", "stopped"))
        self.assertEqual(self.client.get("/api/cameras/cam2/zones").json()["tables"], [])
        self.assertEqual(self.client.post("/api/cameras", json={"name": "Kamera lain", "source": "2"}).status_code, 409)
        self.assertEqual(self.client.post("/api/cameras", json={"name": "Kamera RTSP", "source": "rtsp://host:abc/path"}).status_code, 409)
        original = [(key, camera.cfg) for key, camera in self.manager.camera_items() if key != "cam2"]
        restarted = MonitorManager(original, self.settings)
        self.assertEqual(restarted.cameras["cam2"].zones_path, self.root / "data" / "cam2" / "tables.json")
        self.assertEqual(restarted.cameras["cam2"].cfg["OUTPUT_DIR"], self.root / "output" / "cam2")

    def test_removed_camera_keeps_history_after_restart_and_releases_source(self):
        recorded = datetime.now(WIB).strftime("%Y-%m-%d %H:%M:%S")
        sessions = self.camera.cfg["OUTPUT_DIR"] / self.camera.cfg["SESSIONS_CSV"]
        sessions.parent.mkdir(parents=True)
        monitor.append_csv(sessions, monitor.CSV_HEADER, ["Teras", recorded, recorded, 8, "", 1, ""])
        original = [(key, camera.cfg) for key, camera in self.manager.camera_items()]
        response = self.client.delete("/api/cameras/cam0")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.post("/api/cameras/cam0/control", json={"action": "start"}).status_code, 404)
        self.assertTrue(self.camera.zones_path.exists())
        self.assertEqual(self.client.get("/api/analytics?camera_id=cam0").json()["totals"]["sessions"], 1)
        restored = MonitorManager(original, self.settings)
        self.assertNotIn("cam0", restored.cameras)
        self.assertEqual(restored.history(camera_id="cam0")[0][0]["camera_name"], "Kamera 1")
        self.assertNotEqual(restored.add_camera("Webcam baru", "0").camera_id, "cam0")

    def test_filtered_history_paginates_and_exports_past_the_recent_limit(self):
        self.manager.settings["HISTORY_LIMIT"] = 1
        sessions = self.camera.cfg["OUTPUT_DIR"] / self.camera.cfg["SESSIONS_CSV"]
        sessions.parent.mkdir(parents=True)
        for index in range(7):
            recorded = f"2026-12-01 18:00:{index:02d}"
            monitor.append_csv(sessions, monitor.CSV_HEADER, [
                "Teras" if index < 6 else "Dalam", recorded, recorded, 4, "", 1, ""])
        page = self.client.get("/api/history?page=2&page_size=2&camera_id=cam0&search=TERAS").json()
        self.assertEqual((page["total"], page["page_count"], page["page"]), (6, 3, 2))
        self.assertEqual([row["mulai"][-2:] for row in page["sessions"]], ["03", "02"])
        csv_result = self.client.get("/api/history.csv?camera_id=cam0&search=teras").text
        self.assertEqual(len(list(csv.DictReader(io.StringIO(csv_result)))), 6)

    def test_stream_credentials_are_not_echoed_in_camera_status(self):
        response = self.client.post("/api/cameras", json={
            "name": "CCTV", "source": "http://example.test:8080/live?key=secret", "start": False})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["camera"]["source"], "http://example.test:8080")
        self.assertNotIn("secret", self.client.get("/api/status").text)

    def test_onvif_registration_uses_resolved_stream_and_hides_credentials(self):
        selection = {"id": "a" * 32, "username": "cam-user", "password": "cam-password"}
        with patch.object(NetworkCameras, "source", return_value="rtsp://cam-user:cam-password@192.168.1.20/live") as source:
            response = self.client.post("/api/cameras", json={"name": "CCTV", "onvif": selection, "start": False})
        source.assert_called_once_with(selection["id"], selection["username"], selection["password"])
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["camera"]["source"], "rtsp://192.168.1.20")
        self.assertNotIn("cam-password", self.client.get("/api/status").text)

    def test_camera_edit_keeps_zones_history_and_identity_after_restart(self):
        configs = [(key, worker.cfg) for key, worker in self.manager.camera_items()]
        zone = self.camera.zones_path.read_bytes()
        recorded = datetime.now(WIB).strftime("%Y-%m-%d %H:%M:%S")
        sessions = self.camera.cfg["OUTPUT_DIR"] / self.camera.cfg["SESSIONS_CSV"]
        sessions.parent.mkdir(parents=True)
        monitor.append_csv(sessions, monitor.CSV_HEADER, ["Teras", recorded, recorded, 9, "", 1, ""])
        self.assertEqual(self.client.patch("/api/cameras/cam0", json={"source": "1"}).status_code, 409)
        response = self.client.patch("/api/cameras/cam0", json={
            "name": "Teras", "source": "02", "backend": "msmf", "mode": "hybrid", "start": False})
        self.assertEqual(response.status_code, 200)
        restored = MonitorManager(configs, self.settings)
        self.assertEqual(restored.cameras["cam0"].zones_path.read_bytes(), zone)
        updated = restored.cameras["cam0"].status()
        self.assertEqual((updated["name"], updated["source"], updated["backend"], updated["mode"]),
                         ("Teras", "2", "msmf", "hybrid"))
        self.assertEqual(restored.history(camera_id="cam0")[0][0]["camera_name"], "Teras")

    def test_edit_existing_stream_keeps_saved_credentials_without_returning_them(self):
        worker = self.manager.add_camera("CCTV", "rtsp://cam-user:cam-password@192.168.1.20/live")
        response = self.client.patch(f"/api/cameras/{worker.camera_id}", json={"name": "Pintu depan"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("cam-password", response.text)
        self.assertEqual(worker.cfg["SOURCE"], "rtsp://cam-user:cam-password@192.168.1.20/live")

    def test_camera_edit_restarts_previous_source_if_persistence_fails(self):
        self.camera.thread = Mock()
        self.camera.thread.is_alive.return_value = True
        with patch.object(self.manager, "save_preferences", side_effect=OSError), patch.object(
                self.camera, "stop") as stop, patch.object(self.camera, "start") as start:
            response = self.client.patch("/api/cameras/cam0", json={"source": "2"})
        self.assertEqual(response.status_code, 500)
        stop.assert_called_once()
        start.assert_called_once()
        self.assertEqual(self.camera.cfg["SOURCE"], "0")
        self.assertNotIn("cam0", self.manager.camera_edits)

    def test_bluetooth_pair_uses_the_selected_scan_result(self):
        details = {"name": "Perangkat", "protocol": "Classic", "present": True,
                   "connected": False, "paired": False, "can_pair": True}
        with patch("bluetooth_cameras._radio_status", new=AsyncMock(return_value=("on", ""))), patch(
                "bluetooth_cameras._discover_devices", new=AsyncMock(return_value=[("windows-radio-id", details)])), patch(
                "bluetooth_cameras._pair_device", new=AsyncMock(return_value=True)) as pair:
            failed = self.client.post("/api/cameras/bluetooth/pair", json={"id": "b" * 32})
            self.assertEqual(failed.status_code, 409)
            scanned = self.client.post("/api/cameras/bluetooth/scan").json()["devices"][0]
            self.assertNotEqual(scanned["id"], "windows-radio-id")
            result = self.client.post("/api/cameras/bluetooth/pair", json={"id": scanned["id"]})
            self.assertEqual(result.status_code, 200)
            pair.assert_awaited_once_with("windows-radio-id")

    def test_analytics_uses_full_history_and_chat_receives_filtered_aggregates(self):
        recorded = datetime.now(WIB).strftime("%Y-%m-%d %H:%M:%S")
        self.manager.settings["HISTORY_LIMIT"] = 1
        for camera_id, worker in self.manager.camera_items():
            sessions = Path(worker.cfg["OUTPUT_DIR"]) / worker.cfg["SESSIONS_CSV"]
            sessions.parent.mkdir(parents=True)
            for length in (4, 16):
                monitor.append_csv(sessions, monitor.CSV_HEADER,
                                   ["Teras", recorded, recorded, length, "", 1, "mode=hybrid"])
        assistant = Mock(provider="Bionic", model="qwen2.5-vl-7b-instruct")
        assistant.ask.return_value = "Ada 2 sesi."
        client = TestClient(create_app(self.manager, self.settings, assistants={"bionic": assistant}))
        self.assertEqual(len(client.get("/api/history").json()["sessions"]), 1)
        self.assertEqual(client.get("/api/analytics").json()["totals"]["sessions"], 4)
        response = client.post("/api/ai/chat", json={"question": "Berapa sesi?", "camera_id": "cam0"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["sessions"], 2)
        report = assistant.ask.call_args.args[2]
        self.assertEqual(report["totals"]["average_seconds"], 10)
        self.assertEqual([item["camera_id"] for item in report["by_camera"]], ["cam0"])

    def test_pause_all_does_not_resume_a_camera_already_paused(self):
        first, second = self.manager.cameras.values()
        first.phase, second.phase = "paused", "online"
        first.data["paused"], second.data["paused"] = True, False
        with patch.object(first, "control") as one, patch.object(second, "control") as two:
            response = self.client.post("/api/control-all", json={"action": "pause"})
        self.assertEqual(response.status_code, 200)
        one.assert_not_called()
        two.assert_called_once_with("pause")

    def test_history_partial_failure_and_export_follow_camera_filter(self):
        for camera_id, camera in self.manager.cameras.items():
            path = Path(camera.cfg["OUTPUT_DIR"]) / camera.cfg["SESSIONS_CSV"]
            path.parent.mkdir(parents=True)
            if camera_id == "cam1":
                path.write_text("incorrect,columns\n1,2\n")
            else:
                monitor.append_csv(path, monitor.CSV_HEADER,
                                   ["=Teras", "2026-11-27 10:00:00", "2026-11-27 10:00:10", 10, "00:00:10", 1, "mode=presence"])
        result = self.client.get("/api/history").json()
        self.assertEqual(len(result["sessions"]), 1)
        self.assertEqual(len(result["errors"]), 1)
        response = self.client.get("/api/history.csv?camera_id=cam0")
        exported = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual(exported[0]["meja"], "'=Teras")
        self.assertEqual(response.headers["cache-control"], "no-store")


if __name__ == "__main__":
    unittest.main()
