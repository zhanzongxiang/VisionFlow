from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import app
from image_color_tool import ImageColorPage, write_png
from visual_rules import ResolutionMapping, find_color_pattern, resize_image, validate_resolution


BASE_SIZE = [320, 180]
POINTS = [
    {"dx": 0, "dy": 0, "rgb": [240, 30, 20]},
    {"dx": -12, "dy": 8, "rgb": [10, 220, 80]},
    {"dx": 8, "dy": -4, "rgb": [90, 20, 230]},
]
CASES = (
    ([160, 90], "fit"),
    ([640, 360], "fit"),
    ([400, 400], "fit"),
    ([640, 240], "stretch"),
    ([191, 107], "fit"),
)


def template_fixture(size, mode):
    frame = np.zeros((size[1], size[0], 3), np.uint8)
    step = {"reference_size": BASE_SIZE, "scale_mode": mode, "search_region": [100, 50, 100, 70]}
    mapping = ResolutionMapping.for_frame(frame, step)
    template = np.random.default_rng(12).integers(0, 256, (24, 32, 3), dtype=np.uint8)
    candidate = mapping.template(cv2, template)
    x, y = mapping.point(120, 64)
    height, width = candidate.shape[:2]
    frame[y:y + height, x:x + width] = candidate
    return frame, template, mapping, step, (x, y, width, height)


def color_fixture(size, mode):
    frame = np.zeros((size[1], size[0], 3), np.uint8)
    step = {
        "reference_size": BASE_SIZE, "scale_mode": mode, "color_points": POINTS,
        "search_region": [100, 50, 100, 70], "color_tolerance": 0, "require_unique": True,
    }
    mapping = ResolutionMapping.for_frame(frame, step)
    x, y = mapping.point(120, 64)
    for point in mapping.color_points(POINTS):
        frame[y + point["dy"], x + point["dx"]] = point["rgb"][::-1]
    return frame, mapping, step, (x, y)


class ResolutionMappingTests(unittest.TestCase):
    def test_missing_resolution_and_invalid_modes_are_rejected(self):
        for size, mode in (
            ([], "fit"), ([0, 180], "fit"), ([320.5, 180], "stretch"),
            ([True, 180], "fit"), ([320, 180], "other"), ([320], "none"),
            ([100001, 180], "fit"),
        ):
            with self.subTest(size=size, mode=mode), self.assertRaises(ValueError):
                validate_resolution(size, mode)
        self.assertEqual(validate_resolution(), ([], "none"))

    def test_fit_maps_letterbox_edges_and_negative_offsets_without_translation(self):
        mapping = ResolutionMapping.for_frame(
            np.zeros((400, 400, 3), np.uint8),
            {"reference_size": BASE_SIZE, "scale_mode": "fit"},
        )
        self.assertEqual(mapping.content_rect, (0, 87, 400, 225))
        self.assertEqual(mapping.region([0, 0, 320, 180]), [0, 87, 400, 225])
        self.assertEqual(mapping.point(120, 64), (150, 167))
        self.assertEqual(mapping.offset(-12, 8), (-15, 10))
        self.assertEqual(mapping.inverse_point(150, 167), (120, 64))
        self.assertEqual(mapping.inverse_region([0, 87, 400, 225]), [0, 0, 320, 180])
        with self.assertRaisesRegex(ValueError, "留边"):
            mapping.inverse_region([0, 0, 100, 100])
        with self.assertRaises(ValueError):
            mapping.inverse_point(150, 20)
        with self.assertRaisesRegex(ValueError, "基准"):
            mapping.region([300, 0, 40, 10])

    def test_stretch_has_independent_axes_and_pixel_mode_is_unchanged(self):
        frame = np.zeros((270, 640, 3), np.uint8)
        step = {"reference_size": BASE_SIZE, "scale_mode": "stretch"}
        mapping = ResolutionMapping.for_frame(frame, step)
        self.assertEqual(mapping.scales, (2.0, 1.5))
        self.assertEqual(mapping.point(120, 64), (240, 96))
        self.assertEqual(mapping.region([100, 50, 100, 70]), [200, 75, 200, 105])
        native = ResolutionMapping.for_frame(frame, {**step, "scale_mode": "none"})
        self.assertEqual(native.scales, (1.0, 1.0))
        self.assertEqual(native.point(120, 64), (120, 64))
        self.assertEqual(native.region([500, 0, 20, 20]), [500, 0, 20, 20])
        self.assertEqual(native.region(), [])

    def test_rounding_keeps_one_pixel_search_region_nonempty(self):
        frame = np.zeros((107, 191, 3), np.uint8)
        mapping = ResolutionMapping.for_frame(frame, {"reference_size": BASE_SIZE, "scale_mode": "fit"})
        region = mapping.region([319, 179, 1, 1])
        self.assertGreaterEqual(region[2], 1)
        self.assertGreaterEqual(region[3], 1)
        self.assertLessEqual(region[0] + region[2], 191)
        self.assertLessEqual(region[1] + region[3], 107)

    def test_color_point_collisions_fail_instead_of_weakening_rule(self):
        frame = np.zeros((18, 32, 3), np.uint8)
        mapping = ResolutionMapping.for_frame(frame, {"reference_size": BASE_SIZE, "scale_mode": "fit"})
        with self.assertRaisesRegex(ValueError, "重叠"):
            mapping.color_points([
                {"dx": 0, "dy": 0, "rgb": [255, 0, 0]},
                {"dx": 1, "dy": 0, "rgb": [0, 255, 0]},
            ])

    def test_fit_full_search_excludes_black_bars(self):
        frame = np.zeros((400, 400, 3), np.uint8)
        mapping = ResolutionMapping.for_frame(frame, {"reference_size": BASE_SIZE, "scale_mode": "fit"})
        x, y, width, height = mapping.content_rect
        frame[y:y + height, x:x + width] = 160
        points = [{"dx": 0, "dy": 0, "rgb": [0, 0, 0]}]
        self.assertIsNone(find_color_pattern(frame, points, 0, mapping.region()).location)
        self.assertGreater(find_color_pattern(frame, points, 0).count, 0)

    def test_oversized_adaptation_is_rejected_before_native_allocation(self):
        frame = np.zeros((10, 10, 3), np.uint8)
        with patch.object(cv2, "resize") as resize:
            with self.assertRaisesRegex(ValueError, "图像过大"):
                resize_image(cv2, frame, (100000, 100000))
            resize.assert_not_called()


class ResolutionRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def test_template_and_scaled_click_offsets_use_actual_coordinates_for_all_modes(self):
        for size, mode in CASES:
            for kind, capture in (
                ("window_click_image", "_capture_window"), ("click_image", "_capture"),
            ):
                with self.subTest(size=size, mode=mode, kind=kind):
                    frame, template, mapping, step, rect = template_fixture(size, mode)
                    path = self.root / "开始.png"
                    write_png(path, template)
                    worker = app.ScriptWorker([], self.root)
                    origin = (-400, 300)
                    setattr(worker, capture, Mock(return_value=(cv2, frame, origin)))
                    worker._mouse_action = Mock()
                    worker.execute_step({
                        **step, "type": kind, "image": str(path), "confidence": 0.99,
                        "pixel_similarity": 0.99, "offset_x": 8, "offset_y": -4,
                    })
                    dx, dy = mapping.offset(8, -4)
                    expected = (origin[0] + rect[0] + rect[2] // 2 + dx,
                                origin[1] + rect[1] + rect[3] // 2 + dy)
                    worker._mouse_action.assert_called_once_with("click", *expected)
                    self.assertEqual(worker._visual_mapping, mapping)

    def test_color_points_and_offsets_are_scaled_once_and_include_window_origin(self):
        for size, mode in CASES:
            with self.subTest(size=size, mode=mode):
                frame, mapping, step, anchor = color_fixture(size, mode)
                worker = app.ScriptWorker([], self.root)
                worker._capture_window = Mock(return_value=(cv2, frame, (-400, 300)))
                worker._mouse_action = Mock()
                worker.execute_step({**step, "type": "window_click_color", "offset_x": 8, "offset_y": -4})
                dx, dy = mapping.offset(8, -4)
                worker._mouse_action.assert_called_once_with("click", anchor[0] - 400 + dx, anchor[1] + 300 + dy)

    def test_resolution_change_between_steps_recomputes_mapping(self):
        small = color_fixture([160, 90], "fit")
        large = color_fixture([640, 360], "fit")
        worker = app.ScriptWorker([], self.root)
        worker._capture_window = Mock(side_effect=[(cv2, small[0], (0, 0)), (cv2, large[0], (0, 0))])
        worker._mouse_action = Mock()
        step = {**small[2], "type": "window_click_color", "offset_x": 8, "offset_y": -4}
        worker.execute_step(step)
        worker.execute_step(step)
        self.assertEqual(worker._mouse_action.call_args_list[0].args, ("click", 64, 30))
        self.assertEqual(worker._mouse_action.call_args_list[1].args, ("click", 256, 120))

    def test_adb_mapping_does_not_apply_resolution_scale_twice(self):
        frame, template, mapping, step, rect = template_fixture([400, 400], "fit")
        path = self.root / "template.png"
        write_png(path, template)
        worker = app.ScriptWorker([], self.root)
        origin = (-400, 300)
        worker.last_window = {
            "adb_content_rect": mapping.content_rect, "adb_capture_origin": origin,
            "adb_source_size": tuple(BASE_SIZE),
        }
        worker._last_capture_backend = "ADB"
        worker._capture_window = Mock(return_value=(cv2, frame, origin))
        mapped_inputs = []
        worker._mouse_action = Mock(side_effect=lambda _action, x, y: mapped_inputs.append(worker._adb_input_point(x, y)))
        worker.execute_step({
            **step, "type": "window_click_image", "image": str(path),
            "offset_x": 8, "offset_y": -4,
        })
        self.assertEqual(mapped_inputs, [(144, 72)])

    def test_scaled_click_outside_content_and_ambiguous_colors_never_send_input(self):
        frame, _mapping, step, _anchor = color_fixture([400, 400], "fit")
        worker = app.ScriptWorker([], self.root)
        worker._capture_window = Mock(return_value=(cv2, frame, (0, 0)))
        worker._mouse_action = Mock()
        with self.assertRaisesRegex(app.AutomationError, "点击坐标超出"):
            worker.execute_step({**step, "type": "window_click_color", "offset_y": -100})
        worker._mouse_action.assert_not_called()
        mapping = ResolutionMapping.for_frame(frame, step)
        x, y = mapping.point(160, 64)
        for point in mapping.color_points(POINTS):
            frame[y + point["dy"], x + point["dx"]] = point["rgb"][::-1]
        with self.assertRaisesRegex(app.AutomationError, "候选 2"):
            worker.execute_step({**step, "type": "window_click_color", "timeout": 0.1})
        worker._mouse_action.assert_not_called()

    def test_template_color_verification_rejects_overlay_after_large_resize(self):
        frame, template, _mapping, step, _rect = template_fixture([640, 360], "fit")
        worker = app.ScriptWorker([], self.root)
        match, pixel = worker._test_template_rule(frame, template, step)
        self.assertGreaterEqual(match.score, 0.99)
        self.assertGreaterEqual(pixel, 0.99)
        covered = (frame.astype(np.float32) * 0.35 + 145).astype(np.uint8)
        match, pixel = worker._test_template_rule(covered, template, step)
        self.assertGreaterEqual(match.score, 0.95)
        self.assertLess(pixel, 0.9)

    def test_matching_real_resized_raster_frames_handles_sampling_boundaries(self):
        base = np.full((180, 320, 3), 30, np.uint8)
        cv2.rectangle(base, (120, 64), (183, 103), (40, 200, 120), -1)
        cv2.circle(base, (131, 84), 5, (240, 40, 40), -1)
        cv2.putText(base, "GO", (142, 89), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (10, 20, 30), 2)
        template = base[64:104, 120:184].copy()
        worker = app.ScriptWorker([], self.root)
        for size, mode in CASES:
            with self.subTest(size=size, mode=mode):
                if mode == "fit":
                    frame, _content = app.fit_frame_to_size(cv2, base, *size)
                else:
                    frame = cv2.resize(base, tuple(size), interpolation=cv2.INTER_CUBIC)
                step = {"reference_size": BASE_SIZE, "scale_mode": mode}
                mapping = ResolutionMapping.for_frame(frame, step)
                match, pixel = worker._test_template_rule(frame, template, step)
                expected = mapping.point(120, 64)
                self.assertGreaterEqual(match.score, 0.85)
                self.assertGreaterEqual(pixel, 0.9)
                self.assertLessEqual(abs(match.location[0] - expected[0]), 1)
                self.assertLessEqual(abs(match.location[1] - expected[1]), 1)


class ResolutionPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.page = ImageColorPage(
            app.ScriptWorker, QSettings(str(self.root / "state.ini"), QSettings.IniFormat),
            lambda: self.root, lambda: self.root,
        )
        self.addCleanup(self.page.deleteLater)

    def drain(self):
        deadline = time.monotonic() + 5
        while self.page.thread is not None and time.monotonic() < deadline:
            self.application.processEvents()
            QTest.qWait(10)
        self.assertIsNone(self.page.thread)

    def test_reference_is_preserved_when_testing_a_different_resolution(self):
        base, template, _mapping, _step, rect = template_fixture(BASE_SIZE, "fit")
        self.page.set_frame(base)
        self.page._rectangle_selected("crop", list(rect))
        self.page._rectangle_selected("region", [100, 50, 100, 70])
        self.page.resolution_editor.mode_box.setCurrentIndex(1)
        self.page.offset_x_spin.setValue(8)
        frame, _template, _mapping, _step, rect = template_fixture([400, 400], "fit")
        self.page.set_frame(frame)
        self.assertEqual(self.page.resolution_editor.value()["reference_size"], BASE_SIZE)
        self.assertEqual(self.page.canvas.region, [125, 149, 125, 88])
        with patch.object(app.ScriptWorker, "_mouse_action") as mouse:
            self.page._test()
            self.drain()
            mouse.assert_not_called()
        self.assertTrue(self.page.test_passed)
        self.assertEqual(self.page.canvas.hit_rect, list(rect))
        self.assertEqual(self.page.canvas.hit_click, (180, 182))
        self.assertIn("基准 320x180", self.page.mapping_label.text())
        self.page.resolution_editor.mode_box.setCurrentIndex(2)
        self.assertFalse(self.page.test_passed)

    def test_sampling_and_cropping_scaled_frame_store_reference_pixels(self):
        frame, template, mapping, _step, rect = template_fixture([640, 360], "fit")
        self.page.set_frame(frame)
        self.page.resolution_editor.set_config(BASE_SIZE, "fit")
        self.page._rule_changed()
        x, y = mapping.point(124, 68)
        self.page._add_sample({"x": x, "y": y, "rgb": frame[y, x, ::-1].tolist()})
        self.assertEqual((self.page.samples[0]["x"], self.page.samples[0]["y"]), (124, 68))
        self.assertEqual((self.page.canvas.samples[0]["x"], self.page.canvas.samples[0]["y"]), (248, 136))
        self.page._rectangle_selected("crop", list(rect))
        self.assertEqual(self.page.template.shape, template.shape)
        self.page._rectangle_selected("region", [200, 100, 200, 140])
        self.assertEqual(self.page.search_region(), [100, 50, 100, 70])
        self.assertEqual(self.page.canvas.region, [200, 100, 200, 140])

    def test_adapted_rule_export_import_keeps_reference_and_rejects_bad_config_atomically(self):
        frame, _mapping, step, _anchor = color_fixture(BASE_SIZE, "fit")
        self.page.set_frame(frame)
        for point in POINTS:
            x, y = 120 + point["dx"], 64 + point["dy"]
            self.page._add_sample({"x": x, "y": y, "rgb": point["rgb"]})
        self.page.resolution_editor.set_config(BASE_SIZE, "fit")
        self.page._rectangle_selected("region", step["search_region"])
        path = self.root / "rule.json"
        with patch("image_color_tool.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            self.page._save_rule()
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 2)
        self.page.load_rule(path)
        previous = self.page.build_step()
        self.assertEqual(previous["reference_size"], BASE_SIZE)
        self.assertEqual(previous["scale_mode"], "fit")
        for changes in (
            {"reference_size": []}, {"reference_size": [10, 10]}, {"scale_mode": "unknown"},
        ):
            with self.subTest(changes=changes):
                path.write_text(json.dumps({
                    **payload, "step": {**payload["step"], **changes},
                }), encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.page.load_rule(path)
                self.assertEqual(self.page.build_step(), previous)

    def test_flow_inspector_export_and_import_preserve_resolution_settings(self):
        with patch.object(app, "QSettings", return_value=QSettings(
            str(self.root / "main.ini"), QSettings.IniFormat,
        )):
            window = app.MainWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window._autosave_timer.stop)
        step = {
            "type": "window_click_color", "color_points": POINTS,
            "reference_size": BASE_SIZE, "scale_mode": "fit",
            "search_region": [100, 50, 100, 70],
        }
        window._insert_visual_step(step)
        self.assertEqual(window.resolution_editor.value()["reference_size"], BASE_SIZE)
        window.resolution_editor.mode_box.setCurrentIndex(2)
        self.assertEqual(window.steps[-1]["scale_mode"], "stretch")
        path = self.root / "script.json"
        with patch.object(app.QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.assertTrue(window._export_json())
        saved = json.loads(path.read_text(encoding="utf-8"))
        task = window._normalize_window_task(saved["window_tasks"][0], 1)
        restored = task["steps"][-1]
        self.assertEqual(restored["reference_size"], BASE_SIZE)
        self.assertEqual(restored["scale_mode"], "stretch")
        self.assertEqual(restored["search_region"], step["search_region"])
        old = window._normalize_step({"type": "window_click_image"})
        self.assertEqual(old["scale_mode"], "none")
        self.assertEqual(old["reference_size"], [])


if __name__ == "__main__":
    unittest.main()
