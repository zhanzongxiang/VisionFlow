from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PySide6.QtCore import QSettings
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import app
from game_entry import (
    EntryMatcher, EntryObservation, EntryRecorder, EntryRunner, load_entry_profile,
)
from game_entry_ui import EntryThread, GameEntryPage
from image_color_tool import write_png
from tools.build_entry_profile import build_profile


def make_profile(root):
    rng = np.random.default_rng(900)
    frames = {}
    document = {
        "version": 1, "name": "测试游戏", "reference_size": [100, 80], "scale_mode": "fit",
        "window": {"title_contains": "Game"},
        "max_seconds": 5, "unknown_seconds": 0.5, "start_response_seconds": 1,
        "poll_seconds": 0.1, "states": [],
    }
    for role, positions in (
        ("start", [(15, 45), (15, 10)]),
        ("ready", [(65, 10), (65, 45)]),
        ("loading", [(40, 62)]),
        ("blocked", [(38, 30)]),
    ):
        frame = np.full((80, 100, 3), 80, np.uint8)
        state = {"id": role, "role": role, "name": role, "targets": []}
        for index, (x, y) in enumerate(positions):
            template = rng.integers(0, 256, (8, 10, 3), dtype=np.uint8)
            filename = f"{role}-{index}.png"
            write_png(root / filename, template)
            frame[y:y + 8, x:x + 10] = template
            state["targets"].append({
                "image": filename, "search_region": [x - 5, y - 5, 25, 18],
                "confidence": 0.95, "pixel_similarity": 0.98,
            })
        document["states"].append(state)
        frames[role] = frame
    frames["unknown"] = np.full((80, 100, 3), 80, np.uint8)
    path = root / "profile.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path, document, frames


class EntryProfileTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.path, self.document, self.frames = make_profile(self.root)

    def write(self, document):
        self.path.write_text(json.dumps(document), encoding="utf-8")
        return load_entry_profile(self.path)

    def test_profile_resolves_paths_and_preserves_adaptation(self):
        profile = load_entry_profile(self.path)
        self.assertEqual(profile["reference_size"], [100, 80])
        self.assertEqual(profile["scale_mode"], "fit")
        self.assertEqual(Path(profile["states"][0]["targets"][0]["image"]), self.root / "start-0.png")

    def test_invalid_and_unbounded_profiles_are_rejected(self):
        cases = [
            {"version": True}, {"version": 2}, {"name": ""}, {"states": []},
            {"reference_size": []}, {"max_seconds": float("nan")},
            {"unknown_seconds": float("inf")}, {"poll_seconds": 0},
            {"max_seconds": 10000}, {"window": []},
        ]
        for values in cases:
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.write({**self.document, **values})

    def test_requires_one_start_one_ready_and_independent_features(self):
        for change in ("one_target", "duplicate", "missing_start", "duplicate_id", "invalid_role"):
            document = copy.deepcopy(self.document)
            if change == "one_target":
                document["states"][0]["targets"].pop()
            elif change == "duplicate":
                document["states"][0]["targets"][1] = copy.deepcopy(document["states"][0]["targets"][0])
            elif change == "missing_start":
                document["states"][0]["role"] = "loading"
            elif change == "duplicate_id":
                document["states"][1]["id"] = "start"
            else:
                document["states"][0]["role"] = []
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.write(document)

    def test_missing_assets_and_invalid_search_bounds_fail(self):
        for changes in (
            {"image": "missing.png"}, {"search_region": []},
            {"search_region": [80, 0, 30, 20]}, {"confidence": True},
            {"pixel_similarity": 0},
        ):
            document = copy.deepcopy(self.document)
            document["states"][0]["targets"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.write(document)

    def test_recorder_writes_events_and_final_result_without_training(self):
        recorder = EntryRecorder(self.root / "reports", load_entry_profile(self.path), "digest", "execute")
        observation = EntryObservation("start", "开始", "start", (20, 49))
        for kind in ("observe", "observe", "before_action", "action_sent"):
            recorder.event(kind, observation, self.frames["start"], {"clicks": 0})
        recorder.finish("failed", "未确认进入")
        rows = [
            json.loads(row) for row in (recorder.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual([row["event"] for row in rows], ["observe", "before_action", "action_sent"])
        self.assertEqual(len(list(recorder.directory.glob("*.png"))), 3)
        self.assertEqual(
            json.loads((recorder.directory / "session.json").read_text(encoding="utf-8"))["status"], "failed"
        )
        self.assertFalse(list(recorder.directory.glob("*.onnx")))

    def test_builder_crops_into_separate_directory_without_changing_sources(self):
        source = self.root / "source"
        source.mkdir()
        recipe = copy.deepcopy(self.document)
        for state in recipe["states"]:
            name = f"{state['id']}.png"
            write_png(source / name, self.frames[state["id"]])
            for target in state["targets"]:
                region = target["search_region"]
                target["source"] = name
                target["crop"] = [region[0] + 5, region[1] + 5, 10, 8]
                target.pop("image")
        recipe_path = self.root / "recipe.json"
        recipe_path.write_text(json.dumps(recipe), encoding="utf-8")
        before = {path.name: path.read_bytes() for path in source.iterdir()}
        generated = build_profile(recipe_path, source, self.root / "kit")
        self.assertEqual(load_entry_profile(generated)["name"], "测试游戏")
        self.assertEqual(before, {path.name: path.read_bytes() for path in source.iterdir()})
        with self.assertRaisesRegex(ValueError, "已存在"):
            build_profile(recipe_path, source, self.root / "kit")
        with self.assertRaisesRegex(ValueError, "原始"):
            build_profile(recipe_path, source, source / "kit")


class EntryMatcherTests(unittest.TestCase):
    setUp = EntryProfileTests.setUp
    write = EntryProfileTests.write

    def matcher(self):
        return EntryMatcher(load_entry_profile(self.path), app.ScriptWorker([], self.root))

    def test_all_known_states_and_unknown(self):
        matcher = self.matcher()
        for state, frame in self.frames.items():
            with self.subTest(state=state):
                self.assertEqual(matcher.observe(frame).role, state)
        self.assertEqual(matcher.observe(self.frames["start"]).point, (20, 49))

    def test_one_feature_cannot_mark_start_or_success(self):
        for role in ("start", "ready"):
            frame = self.frames[role].copy()
            x, y, width, height = self.document["states"][0 if role == "start" else 1]["targets"][1]["search_region"]
            frame[y:y + height, x:x + width] = 80
            with self.subTest(role=role):
                self.assertEqual(self.matcher().observe(frame).role, "unknown")

    def test_dim_overlay_is_rejected_even_if_structure_matches(self):
        matcher = self.matcher()
        for role in ("start", "ready"):
            dimmed = (self.frames[role].astype(np.float32) * 0.4).astype(np.uint8)
            with self.subTest(role=role):
                self.assertEqual(matcher.observe(dimmed).role, "unknown")

    def test_ambiguous_states_fail_closed_and_blocker_takes_priority(self):
        combined = self.frames["start"].copy()
        for role in ("ready", "blocked"):
            frame = self.frames[role]
            combined[frame != 80] = frame[frame != 80]
            observation = self.matcher().observe(combined)
            self.assertEqual(observation.role, "unknown" if role == "ready" else "blocked")

    def test_scaled_and_letterboxed_frames_use_current_coordinates(self):
        document = copy.deepcopy(self.document)
        for state in document["states"]:
            for target in state["targets"]:
                target.update({"confidence": 0.9, "pixel_similarity": 0.9})
        self.write(document)
        scaled = cv2.resize(self.frames["start"], (200, 160), interpolation=cv2.INTER_CUBIC)
        letterboxed = cv2.copyMakeBorder(scaled, 20, 20, 0, 0, cv2.BORDER_CONSTANT)
        observation = self.matcher().observe(letterboxed)
        self.assertEqual(observation.role, "start")
        self.assertLessEqual(abs(observation.point[0] - 40), 1)
        self.assertLessEqual(abs(observation.point[1] - 118), 1)

    def test_template_snapshot_and_fingerprint_change_on_edit(self):
        matcher = self.matcher()
        changed = np.random.default_rng(123).integers(0, 256, (8, 10, 3), dtype=np.uint8)
        write_png(self.root / "start-0.png", changed)
        self.assertEqual(matcher.observe(self.frames["start"]).role, "start")
        self.assertNotEqual(matcher.fingerprint, self.matcher().fingerprint)

    def test_identical_template_copies_cannot_bypass_independence_check(self):
        document = copy.deepcopy(self.document)
        copied = self.root / "copied.png"
        copied.write_bytes((self.root / "start-0.png").read_bytes())
        document["states"][0]["targets"][1] = {
            **document["states"][0]["targets"][0], "image": copied.name,
        }
        self.write(document)
        with self.assertRaisesRegex(ValueError, "独立"):
            self.matcher()

    def test_cancelled_matcher_exits_without_returning_hit(self):
        worker = app.ScriptWorker([], self.root)
        matcher = EntryMatcher(load_entry_profile(self.path), worker)
        worker.stop()
        with self.assertRaisesRegex(app.AutomationError, "停止"):
            matcher.observe(self.frames["start"])

    def test_flat_color_templates_are_rejected(self):
        write_png(self.root / "start-0.png", self.frames["unknown"][:8, :10])
        with self.assertRaisesRegex(ValueError, "缺少"):
            self.matcher()


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeBackend:
    def __init__(self, states):
        self.states = iter(states)
        self.last = 0
        self.clicks = []
        self.origin = (200, 300)
        self.size = (80, 100)

    def capture(self):
        self.last = next(self.states, self.last)
        frame = np.zeros((*self.size, 3), np.uint8)
        frame[0, 0, 0] = self.last
        return frame, self.origin

    def click(self, x, y):
        self.clicks.append((x, y))


class FakeMatcher:
    def observe(self, frame):
        role = {0: "unknown", 1: "start", 2: "loading", 3: "ready", 4: "blocked"}[int(frame[0, 0, 0])]
        return EntryObservation(role, role, role, (20, 49) if role == "start" else None)


class EntryRunnerTests(unittest.TestCase):
    def runner(self, states):
        clock = FakeClock()
        backend = FakeBackend(states)
        profile = {
            "max_seconds": 5, "unknown_seconds": 0.5, "poll_seconds": 0.1,
            "start_response_seconds": 1, "reference_size": [100, 80], "scale_mode": "fit",
        }
        runner = EntryRunner(profile, backend, FakeMatcher(), clock=clock, sleep=clock.sleep)
        return runner, backend, clock

    def test_preview_never_dispatches_input(self):
        for state in range(5):
            runner, backend, _clock = self.runner([state])
            self.assertEqual(runner.run().status, "preview")
            self.assertEqual(backend.clicks, [])

    def test_start_loading_and_two_ready_frames_complete_once(self):
        runner, backend, _clock = self.runner([1, 1, 1, 2, 3, 3])
        self.assertEqual(runner.run(execute=True).clicks, 1)
        self.assertEqual(backend.clicks, [(220, 349)])

    def test_already_ready_requires_consecutive_confirmations_and_zero_clicks(self):
        runner, backend, _clock = self.runner([3, 0, 3, 3])
        result = runner.run(execute=True)
        self.assertEqual(result.status, "ready")
        self.assertEqual(backend.clicks, [])

    def test_single_ready_frame_does_not_claim_success(self):
        runner, backend, _clock = self.runner([3, 0])
        with self.assertRaisesRegex(RuntimeError, "未知"):
            runner.run(execute=True)
        self.assertFalse(backend.clicks)

    def test_blocker_before_click_stops(self):
        runner, backend, _clock = self.runner([4])
        with self.assertRaisesRegex(RuntimeError, "人工处理"):
            runner.run(execute=True)
        self.assertFalse(backend.clicks)

    def test_popup_on_pre_click_recapture_cancels_click(self):
        runner, backend, _clock = self.runner([1, 1, 4])
        with self.assertRaisesRegex(RuntimeError, "取消点击"):
            runner.run(execute=True)
        self.assertFalse(backend.clicks)

    def test_ready_on_pre_click_recapture_skips_action(self):
        runner, backend, _clock = self.runner([1, 1, 3, 3, 3])
        self.assertEqual(runner.run(execute=True).status, "ready")
        self.assertFalse(backend.clicks)

    def test_nonresponsive_start_is_not_clicked_twice(self):
        runner, backend, _clock = self.runner([1])
        with self.assertRaisesRegex(RuntimeError, "不会重复"):
            runner.run(execute=True)
        self.assertEqual(len(backend.clicks), 1)

    def test_unknown_timeout_and_total_timeout_stop_without_input(self):
        for state, error, text in ((0, RuntimeError, "未知"), (2, TimeoutError, "总时限")):
            runner, backend, _clock = self.runner([state])
            with self.subTest(state=state), self.assertRaisesRegex(error, text):
                runner.run(execute=True)
            self.assertFalse(backend.clicks)

    def test_cancellation_after_before_action_record_prevents_input(self):
        runner, backend, _clock = self.runner([1])
        cancel = threading.Event()

        def check():
            if cancel.is_set():
                raise RuntimeError("cancelled")

        runner.check_cancelled = check
        runner.notify = lambda kind, *_args: cancel.set() if kind == "before_action" else None
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            runner.run(execute=True)
        self.assertFalse(backend.clicks)

    def test_timeout_during_recapture_or_match_never_clicks(self):
        for during in ("capture", "match"):
            runner, backend, clock = self.runner([1])
            original = backend.capture if during == "capture" else runner.matcher.observe

            def delayed(*args):
                result = original(*args)
                clock.now += 10
                return result

            if during == "capture":
                backend.capture = delayed
            else:
                runner.matcher.observe = delayed
            with self.subTest(during=during), self.assertRaises(TimeoutError):
                runner.run(execute=True)
            self.assertFalse(backend.clicks)

    def test_fresh_origin_is_added_once_including_negative_desktop_coords(self):
        runner, backend, _clock = self.runner([1, 1, 1, 3, 3])
        captures = []
        original = backend.capture

        def capture():
            captures.append(True)
            backend.origin = (-400, 50) if len(captures) >= 3 else (200, 300)
            return original()

        backend.capture = capture
        runner.run(execute=True)
        self.assertEqual(backend.clicks, [(-380, 99)])

    def test_outside_content_or_frame_click_is_rejected(self):
        for point in ((500, 49), (20, 1)):
            runner, backend, _clock = self.runner([1])
            if point[1] == 1:
                backend.size = (100, 100)
            runner.matcher.observe = lambda _frame: EntryObservation("start", "start", "start", point)
            with self.subTest(point=point), self.assertRaises(ValueError):
                runner.run(execute=True)
            self.assertFalse(backend.clicks)

    def test_recording_failure_before_action_never_dispatches_input(self):
        runner, backend, _clock = self.runner([1])

        def notify(kind, *_args):
            if kind == "before_action":
                raise OSError("disk full")

        runner.notify = notify
        with self.assertRaisesRegex(OSError, "disk full"):
            runner.run(execute=True)
        self.assertFalse(backend.clicks)


class EntryUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.path, self.document, self.frames = make_profile(self.root)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.IniFormat)
        self.page = GameEntryPage(app.ScriptWorker, self.settings)
        self.addCleanup(self.page.deleteLater)
        self.window = {"hwnd": 123, "title": "Game", "process_name": "MuMu.exe"}

    def load(self):
        with patch.object(app.ScriptWorker, "_enumerate_windows", return_value=[self.window]):
            self.page.load_profile(self.path)

    def drain(self):
        deadline = time.monotonic() + 5
        while self.page.thread is not None and time.monotonic() < deadline:
            self.application.processEvents()
            QTest.qWait(10)
        self.assertIsNone(self.page.thread)

    def live_patches(self, frame):
        return (
            patch.object(app.ScriptWorker, "_enumerate_windows", return_value=[self.window]),
            patch.object(app.ScriptWorker, "_resolve_background_input_handle"),
            patch.object(app.ScriptWorker, "_resolve_emulator_capture_backend"),
            patch.object(app.ScriptWorker, "_capture_window", return_value=(cv2, frame, (0, 0))),
        )

    def test_live_preview_is_read_only_and_window_change_disarms_execution(self):
        self.load()
        windows, handles, emulator, capture = self.live_patches(self.frames["start"])
        with windows, handles, emulator, capture, patch.object(app.ScriptWorker, "_mouse_action") as mouse:
            self.page._start("preview")
            self.drain()
            mouse.assert_not_called()
        self.assertTrue(self.page.execute_button.isEnabled())
        self.page.window_box.setCurrentIndex(0)
        self.assertFalse(self.page.execute_button.isEnabled())
        self.assertIsNone(self.page.preview_fingerprint)

    def test_unknown_or_blocked_preview_never_arms_execution(self):
        self.load()
        for role in ("unknown", "blocked"):
            windows, handles, emulator, capture = self.live_patches(self.frames[role])
            with windows, handles, emulator, capture, patch.object(app.ScriptWorker, "_mouse_action") as mouse:
                self.page._start("preview")
                self.drain()
                mouse.assert_not_called()
            self.assertFalse(self.page.execute_button.isEnabled())

    def test_offline_batch_does_not_click_or_arm_and_preserves_labels(self):
        self.load()
        images = self.root / "images"
        images.mkdir()
        for role, frame in self.frames.items():
            write_png(images / f"{role}.png", frame)
        label = images / "start.txt"
        label.write_text("original label", encoding="utf-8")
        with patch.object(app.ScriptWorker, "_mouse_action") as mouse:
            self.page._start("offline", images=images)
            self.drain()
            mouse.assert_not_called()
        self.assertFalse(self.page.execute_button.isEnabled())
        self.assertEqual(label.read_text(), "original label")
        self.assertEqual(self.page.table.rowCount(), 5)
        self.assertIn("5 张", self.page.status_label.text())

    def test_changed_assets_invalidate_preview_before_backend_or_input(self):
        self.load()
        profile = load_entry_profile(self.path)
        fingerprint = EntryMatcher(profile, app.ScriptWorker([], self.root)).fingerprint
        changed = np.random.default_rng(123).integers(0, 256, (8, 10, 3), dtype=np.uint8)
        write_png(self.root / "start-0.png", changed)
        thread = EntryThread(
            app.ScriptWorker, self.path, "execute", window=self.window,
            output_root=self.root / "reports", expected_fingerprint=fingerprint,
        )
        results = []
        thread.result.connect(results.append)
        with patch.object(app.ScriptWorker, "_mouse_action") as mouse, patch.object(
            app.ScriptWorker, "_enumerate_windows"
        ) as windows:
            thread.run()
            mouse.assert_not_called()
            windows.assert_not_called()
        self.assertFalse(results[0]["success"])
        self.assertIn("已改变", results[0]["message"])

    def test_stale_selected_window_stops_before_capture(self):
        thread = EntryThread(
            app.ScriptWorker, self.path, "preview", window=self.window,
            output_root=self.root / "reports",
        )
        results = []
        thread.result.connect(results.append)
        changed = {**self.window, "process_name": "Other.exe"}
        with patch.object(app.ScriptWorker, "_enumerate_windows", return_value=[changed]), patch.object(
            app.ScriptWorker, "_capture_window"
        ) as capture:
            thread.run()
            capture.assert_not_called()
        self.assertFalse(results[0]["success"])

    def test_cancelled_job_discards_late_results(self):
        self.page.thread = SimpleNamespace(cancel=threading.Event(), mode="preview")
        self.page.thread.cancel.set()
        self.page._result({
            "success": True, "mode": "preview", "message": "late",
            "fingerprint": "digest", "observation": {"role": "start"},
        })
        self.assertIsNone(self.page.preview_fingerprint)
        self.assertNotEqual(self.page.status_label.text(), "late")
        self.page.thread = None

    def test_execute_requires_preview_and_other_tasks_to_be_stopped(self):
        self.load()
        self.page._start("execute")
        self.assertIsNone(self.page.thread)
        self.page.preview_fingerprint = "digest"
        self.page.can_execute = lambda: False
        with patch("game_entry_ui.QMessageBox.warning") as warning:
            self.page._execute()
            warning.assert_called_once()
        self.assertIsNone(self.page.thread)

    def test_main_window_navigation_and_close_wait_for_entry_thread(self):
        with patch.object(app, "QSettings", return_value=self.settings):
            window = app.MainWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window._autosave_timer.stop)
        self.addCleanup(window._close_timer.stop)
        window.nav_game_entry_button.click()
        self.assertIs(window.main_tabs.currentWidget(), window.game_entry_page)
        thread = SimpleNamespace(mode="preview", stop=Mock(), cancel=threading.Event())
        window.game_entry_page.thread = thread
        event = QCloseEvent()
        with patch.object(window, "_confirm_discard", return_value=True):
            window.closeEvent(event)
        self.assertFalse(event.isAccepted())
        thread.stop.assert_called_once()
        self.assertTrue(window._has_running_threads())
        window.game_entry_page.thread = None

    def test_main_task_runner_cannot_send_input_during_entry_execution(self):
        with patch.object(app, "QSettings", return_value=self.settings):
            window = app.MainWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window._autosave_timer.stop)
        window.game_entry_page.thread = SimpleNamespace(mode="execute")
        with patch.object(app.QMessageBox, "information") as message:
            window._start_window_task(0)
            message.assert_called_once()
        self.assertFalse(window.window_task_runs)
        window.game_entry_page.thread = None


if __name__ == "__main__":
    unittest.main()
