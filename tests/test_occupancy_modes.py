"""Uji mode, toleransi pose, pilihan kamera, dan menu tanpa webcam."""
import unittest
from unittest.mock import patch

import cafe_monitor as monitor
import multi_camera
from occupancy_modes import PosturePolicy, resolve_mode


def person(posture=None, identity=1):
    return {"id": identity, "posture": posture, "anchor": (50, 50), "box": (10, 10, 90, 90)}


class PolicyTests(unittest.TestCase):
    def test_legacy_and_explicit_mode_precedence(self):
        self.assertEqual(resolve_mode({"USE_POSE": True}), "pose")
        self.assertEqual(resolve_mode({"USE_POSE": False}), "presence")
        self.assertEqual(resolve_mode({"USE_POSE": True, "MODE": "presence"}), "presence")
        with self.assertRaises(ValueError):
            resolve_mode({"MODE": "typo"})

    def test_presence_counts_standing_and_unknown(self):
        policy = PosturePolicy("presence")
        result = policy.update([person("berdiri"), person(None, 2)], 0)
        self.assertTrue(all(p["counted"] for p in result))
        self.assertFalse(any(p["pose_unknown"] for p in result))

    def test_pose_requires_stable_sitting(self):
        policy = PosturePolicy("pose", confirm_sec=1)
        self.assertFalse(policy.update([person("duduk")], 0)[0]["counted"])
        self.assertFalse(policy.update([person("duduk")], 0.9)[0]["counted"])
        self.assertTrue(policy.update([person("duduk")], 1)[0]["counted"])

    def test_unknown_never_starts_hybrid_sitting(self):
        policy = PosturePolicy("hybrid")
        for now in range(20):
            result = policy.update([person()], now)[0]
            self.assertFalse(result["counted"])
            self.assertTrue(result["pose_unknown"])

    def test_hybrid_holds_only_briefly_after_confirmed_sitting(self):
        policy = PosturePolicy("hybrid", confirm_sec=1, hold_sec=1.5)
        policy.update([person("duduk")], 0)
        policy.update([person("duduk")], 1)
        held = policy.update([person()], 2.5)[0]
        self.assertTrue(held["counted"])
        self.assertTrue(held["held"])
        expired = policy.update([person()], 2.51)[0]
        self.assertFalse(expired["counted"])
        self.assertTrue(expired["pose_unknown"])

    def test_pose_does_not_hold_unknown(self):
        policy = PosturePolicy("pose", confirm_sec=0)
        self.assertTrue(policy.update([person("duduk")], 0)[0]["counted"])
        self.assertFalse(policy.update([person()], 0.1)[0]["counted"])

    def test_standing_stops_counting_even_during_hybrid_grace(self):
        policy = PosturePolicy("hybrid", confirm_sec=1)
        policy.update([person("duduk")], 0)
        policy.update([person("duduk")], 1)
        self.assertFalse(policy.update([person("berdiri")], 1.1)[0]["counted"])

    def test_different_person_cannot_inherit_seated_status(self):
        policy = PosturePolicy("hybrid", confirm_sec=0)
        policy.update([person("duduk")], 0)
        self.assertFalse(policy.update([person(None, 2)], 0.1)[0]["counted"])

    def test_untracked_ids_do_not_inherit_state(self):
        policy = PosturePolicy("hybrid", confirm_sec=0)
        policy.update([person("duduk", -1)], 0)
        self.assertFalse(policy.update([person(None, -1)], 0.1)[0]["counted"])

    def test_expired_identity_is_forgotten(self):
        policy = PosturePolicy("hybrid", confirm_sec=0)
        policy.update([person("duduk")], 0)
        policy.update([], 11)
        self.assertNotIn(1, policy.states)

    def test_invalid_timing_is_rejected(self):
        for value in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                PosturePolicy("hybrid", hold_sec=value)


class SelectionTests(unittest.TestCase):
    def test_common_mode_and_camera_override_use_correct_model_type(self):
        cameras = multi_camera.camera_configs(multi_camera.CONFIG)
        chosen = multi_camera.select_camera_modes(cameras, "hybrid", ["cam0=presence"])
        self.assertEqual(chosen[0][1]["MODE"], "presence")
        self.assertFalse(chosen[0][1]["USE_POSE"])
        self.assertEqual(chosen[1][1]["MODE"], "hybrid")
        self.assertTrue(chosen[1][1]["USE_POSE"])
        self.assertEqual(cameras[1][1]["MODE"], "presence")

    def test_bad_camera_assignment_is_rejected(self):
        cameras = multi_camera.camera_configs(multi_camera.CONFIG)
        for assignments in (["cam9=pose"], ["cam0=bad"], ["cam0"], ["cam0=pose", "cam0=hybrid"]):
            with self.assertRaises(ValueError):
                multi_camera.select_camera_modes(cameras, assignments=assignments)

    def test_menu_choice_is_independent_for_each_camera(self):
        cameras = multi_camera.camera_configs(multi_camera.CONFIG)
        with patch.object(monitor, "choose_mode", side_effect=["pose", "hybrid"]) as menu:
            chosen = multi_camera.select_camera_modes(cameras, choose=True)
        self.assertEqual(menu.call_count, 2)
        self.assertEqual([cfg["MODE"] for _, cfg in chosen], ["pose", "hybrid"])

    def test_menu_cancel_stops_before_launching_monitors(self):
        with patch.object(monitor, "choose_mode", return_value=None):
            self.assertIsNone(multi_camera.select_camera_modes(
                multi_camera.camera_configs(multi_camera.CONFIG), choose=True))

    def test_gui_accepts_numeric_keys_and_cancel(self):
        for key, expected in ((ord("1"), "presence"), (ord("2"), "pose"),
                              (ord("3"), "hybrid"), (27, None)):
            with patch.object(monitor.cv2, "namedWindow"), \
                    patch.object(monitor.cv2, "setMouseCallback"), \
                    patch.object(monitor.cv2, "imshow"), \
                    patch.object(monitor.cv2, "waitKey", return_value=key), \
                    patch.object(monitor.cv2, "getWindowProperty", return_value=1), \
                    patch.object(monitor.cv2, "destroyWindow"):
                self.assertEqual(monitor.choose_mode("Kamera uji"), expected)


if __name__ == "__main__":
    unittest.main()
