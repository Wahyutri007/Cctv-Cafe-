"""Kasus yang dapat keliru menawarkan meja kepada pengunjung."""
import json
import unittest
from unittest.mock import patch

import numpy as np

from cafe_ai import AIUnavailable, CafeAssistant
from dashboard_runtime import validated_zones
from table_readiness import TableReadiness, table_crop


class ReadinessTests(unittest.TestCase):
    def status(self, state, now, online=True, configured=True):
        return state.status(now, online=online, configured=configured)

    def reading(self, state, value, now):
        state.accept(state.epoch, {"state": value, "reason": "Hasil pengamatan."}, now - 1, now)

    def test_unknown_until_two_recent_matching_readings(self):
        state = TableReadiness()
        self.assertEqual(self.status(state, 0)["status"], "unknown")
        self.reading(state, "clean", 2)
        self.assertEqual(self.status(state, 2)["status"], "unknown")
        self.reading(state, "clean", 18)
        self.assertEqual(self.status(state, 18)["status"], "ready")
        self.assertEqual(self.status(state, 109)["status"], "unknown")
        self.reading(state, "clean", 110)
        self.assertEqual(self.status(state, 110)["status"], "unknown")

    def test_hold_countdown_does_not_clear_unknown_by_time_alone(self):
        state = TableReadiness()
        state.observe(True, False, 0)
        state.observe(False, False, 1)
        held = self.status(state, 30, configured=False)
        self.assertEqual(held['status'], 'away')
        self.assertIn('02:30', held['reason'])
        self.assertEqual(self.status(state, 180, configured=False)['status'], 'unknown')
        self.assertEqual(self.status(state, 3600, configured=False)['status'], 'unknown')
        self.assertEqual(self.status(state, 3600, configured=True)['status'], 'unknown')

    def test_absence_holds_table_and_arrival_prevents_old_results(self):
        state = TableReadiness(away_seconds=30)
        state.observe(True, False, 1)
        self.assertEqual(self.status(state, 1)["status"], "occupied")
        state.observe(False, False, 2)
        self.reading(state, "dirty", 3)
        self.reading(state, "dirty", 18)
        self.assertEqual(self.status(state, 25)["status"], "away")
        self.assertEqual(self.status(state, 32)["status"], "dirty")
        old_epoch = state.epoch
        state.observe(True, False, 33)
        state.accept(old_epoch, {"state": "clean", "reason": "Bersih"}, 30, 34)
        self.assertEqual(self.status(state, 34)["status"], "occupied")
        self.assertEqual(state.confirmations, 0)

    def test_ready_highlight_occurs_once_after_dirty_is_cleared(self):
        state = TableReadiness()
        self.reading(state, "dirty", 2)
        self.reading(state, "dirty", 18)
        self.assertEqual(self.status(state, 18)["status"], "dirty")
        self.reading(state, "clean", 34)
        self.assertEqual(self.status(state, 34)["status"], "unknown")
        self.reading(state, "clean", 50)
        first = self.status(state, 50)
        self.assertIsNotNone(first["ready_at"])
        self.assertEqual(self.status(state, 51)["ready_at"], first["ready_at"])

    def test_personal_items_obstruction_and_disconnected_camera_cannot_be_ready(self):
        for reading in ("personal_items", "unknown"):
            state = TableReadiness()
            self.reading(state, reading, 2)
            self.reading(state, reading, 18)
            self.assertEqual(self.status(state, 18)["status"], "unknown")
        state = TableReadiness()
        self.reading(state, "clean", 2)
        self.reading(state, "clean", 18)
        self.assertEqual(self.status(state, 18, online=False)["status"], "unknown")
        self.assertEqual(self.status(state, 18, configured=False)["status"], "unknown")
        state.observe(False, True, 20)
        self.assertEqual(self.status(state, 20)["status"], "unknown")

    def test_scene_change_and_late_result_invalidate_previous_clearance(self):
        state = TableReadiness()
        state.scene_changed(np.zeros((100, 100, 3), np.uint8))
        old_epoch = state.epoch
        state.scene_changed(np.full((100, 100, 3), 255, np.uint8))
        state.accept(old_epoch, {"state": "clean", "reason": "Bersih"}, 1, 2)
        self.assertEqual(state.confirmations, 0)
        state.accept(state.epoch, {"state": "clean", "reason": "Bersih"}, 1, 50)
        self.assertEqual(state.confirmations, 0)

    def test_surface_validation_round_trips_existing_zones_and_metadata(self):
        points = [[.1, .1], [.8, .1], [.8, .8], [.1, .8]]
        old = {"name": "A", "points": points}
        self.assertEqual(validated_zones({"tables": [old]})["tables"], [old])
        configured = dict(old, surface=points, floor="Lantai 2", away_seconds=180)
        self.assertEqual(validated_zones({"tables": [configured]})["tables"], [configured])
        with self.assertRaises(ValueError):
            validated_zones({"tables": [dict(configured, surface=[[0, 0], [1, 0]])]})

    def test_crop_masks_out_pixels_away_from_the_selected_surface(self):
        crop = table_crop(np.zeros((160, 200, 3), np.uint8), [[.1, .1], [.9, .1], [.1, .9]])
        self.assertTrue(np.all(crop[-1, -1] == 128))
        self.assertIsNone(table_crop(np.zeros((100, 100, 3), np.uint8), [[.1, .1], [.11, .1], [.1, .11]]))

    def test_vision_requires_local_api_and_valid_structured_answer(self):
        assistant = CafeAssistant(use_bionic=True, environ={})
        payload = {"choices": [{"message": {"content": json.dumps({"state": "clean", "reason": "Permukaan terlihat jelas."})}}]}
        with patch.object(assistant, "_json", return_value=payload) as send:
            self.assertEqual(assistant.inspect_table(b"jpeg")["state"], "clean")
        request = send.call_args.args[1]
        self.assertIn("data:image/jpeg;base64,", request["messages"][0]["content"][1]["image_url"]["url"])
        with patch.object(assistant, "_json", return_value={"choices": [{"message": {"content": "Saya kira bersih"}}]}):
            with self.assertRaises(AIUnavailable):
                assistant.inspect_table(b"jpeg")
        remote = CafeAssistant(use_bionic=True, environ={"BIONIC_BASE_URL": "https://example.com/v1"})
        with patch.object(remote, "_json") as send, self.assertRaises(AIUnavailable):
            remote.inspect_table(b"jpeg")
        send.assert_not_called()
