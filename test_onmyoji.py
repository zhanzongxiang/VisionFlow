# SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import copy
import json
import os
from pathlib import Path
import subprocess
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
from PySide6.QtWidgets import QApplication

import app
from onmyoji_bridge import MuMuBackend, OnmyojiThread, worker_command
from onmyoji_catalog import RunLedger, validate_limits, validate_options
from onmyoji_replay import ReplayBackend, ReplayClock, replay
from onmyoji_runtime import (
    Cancelled, RecognitionError, RuleBook, Snapshot, TaskEngine, normalize_frame,
)
from onmyoji_ui import OnmyojiPage
from onmyoji_worker import read_json, write_json


RULES = None


def rules():
    global RULES
    if RULES is None:
        RULES = RuleBook()
    return RULES


def frame(*names):
    image = np.full((720, 1280, 3), 23, dtype=np.uint8)
    for name in names:
        x, y, _, _ = rules().rules[name]["roi_front"]
        template = rules().templates[name]
        h, w = template.shape[:2]
        image[y:y + h, x:x + w] = template
    return image


def state(*names, actions=None, after=None):
    result = {"frame": frame(*names), "actions": actions or {}}
    if after:
        result["after"] = {"seconds": after[0], "next": after[1]}
    return result


def courtyard(actions=None):
    return state("I_CHECK_MAIN", "I_MAIN_GOTO_FRIENDS", "I_MAIN_GOTO_DAILY",
                 "I_MAIN_GOTO_MALL", "I_PET_HOUSE", actions=actions)


class FakeOCR:
    def __init__(self, text="1"):
        self.text = text

    def read(self, *_):
        return [] if self.text is None else [
            ([[0, 0], [40, 0], [40, 20], [0, 20]], self.text, .99)
        ]


class EngineTests(unittest.TestCase):
    def engine(self, states, *, ocr=None, max_seconds=180, max_clicks=80):
        clock = ReplayClock()
        backend = ReplayBackend(states, "main", clock)
        engine = TaskEngine(backend, rules(), clock=clock, sleep=clock.sleep,
                            ocr=ocr or FakeOCR(), max_seconds=max_seconds, max_clicks=max_clicks)
        return engine, backend, clock

    def pet_states(self, *, animate=True):
        return {
            "main": courtyard({"I_PET_HOUSE": "house"}),
            "house": state("I_PET_CLAW", actions={"I_PET_CLAW": "feast"}),
            "feast": state("I_PET_FEAST", "I_PET_EXIT",
                           actions={"I_PET_FEAST": "feed", "I_PET_EXIT": "done"}),
            "feed": state("I_PET_FEED", "I_PET_EXIT",
                          actions={"I_PET_FEED": "animation", "I_PET_EXIT": "done"}),
            "animation": state("I_PET_SKIP", after=(1, "fed") if animate else None),
            "fed": state("I_PET_FEAST", "I_PET_EXIT", actions={"I_PET_EXIT": "done"}),
            "done": courtyard(),
        }

    def test_pet_feeding_matches_actions_and_waits_for_final_page(self):
        engine, backend, _ = self.engine(self.pet_states())
        result = engine.run("Pets", {})
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(backend.state, "done")
        self.assertEqual([a["rule"] for a in backend.actions], [
            "I_PET_HOUSE", "I_PET_CLAW", "I_PET_FEAST", "I_PET_FEED", "I_PET_EXIT",
        ])

    def test_pet_zero_is_no_reward_and_never_feeds(self):
        engine, backend, _ = self.engine(self.pet_states(), ocr=FakeOCR("0"))
        result = engine.run("Pets", {})
        self.assertEqual(result["status"], "no_reward", result)
        self.assertNotIn("I_PET_FEED", [a["rule"] for a in backend.actions])
        self.assertEqual(backend.state, "done")

    def test_pet_ambiguous_ocr_never_feeds(self):
        for text in (None, "?", "1/2", "-1", "1O"):
            with self.subTest(text=text):
                engine, backend, _ = self.engine(self.pet_states(), ocr=FakeOCR(text))
                result = engine.run("Pets", {})
                self.assertEqual(result["status"], "failed", result)
                self.assertNotIn("I_PET_FEED", [a["rule"] for a in backend.actions])

    def test_pet_unending_animation_is_timeout(self):
        engine, _, _ = self.engine(self.pet_states(animate=False))
        self.assertEqual(engine.run("Pets", {})["status"], "timeout")

    def friend_states(self, *, reward=True, collect=True):
        return {
            "main": courtyard({"I_MAIN_GOTO_FRIENDS": "friends"}),
            "friends": state("I_CHECK_FRIENDS", "I_L_FRIENDS",
                             actions={"I_L_FRIENDS": "love"}),
            "love": state("I_L_LOVE", "I_UI_BACK_RED", *(
                ("I_L_COLLECT",) if collect else ()),
                actions={"I_L_COLLECT": "reward" if reward else "waiting",
                         "I_UI_BACK_RED": "done"}),
            "reward": state("I_UI_REWARD", actions={"I_UI_REWARD": "claimed"}),
            "claimed": state("I_L_LOVE", "I_UI_BACK_RED", actions={"I_UI_BACK_RED": "done"}),
            "waiting": state("I_L_LOVE", "I_L_COLLECT"),
            "done": courtyard(),
        }

    def test_friend_love_requires_reward_receipt(self):
        engine, backend, _ = self.engine(self.friend_states())
        result = engine.run("DailyTrifles", {"friend_love": True})
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(result["receipts"], 1)
        self.assertEqual(backend.state, "done")

    def test_reward_timeout_does_not_report_success(self):
        engine, _, _ = self.engine(self.friend_states(reward=False))
        result = engine.run("DailyTrifles", {"friend_love": True})
        self.assertEqual(result["status"], "timeout", result)
        self.assertEqual(result["receipts"], 0)

    def test_known_love_page_without_collect_is_no_reward(self):
        engine, backend, _ = self.engine(self.friend_states(collect=False))
        result = engine.run("DailyTrifles", {"friend_love": True})
        self.assertEqual(result["status"], "no_reward", result)
        self.assertEqual(backend.state, "done")

    def test_unknown_page_is_not_no_reward(self):
        states = self.friend_states()
        states["friends"] = state()
        engine, _, _ = self.engine(states, max_seconds=8)
        result = engine.run("DailyTrifles", {"friend_love": True})
        self.assertEqual(result["status"], "timeout")

    def test_luck_message_uses_ocr_and_confirms_blessing(self):
        states = {
            "main": courtyard({"I_MAIN_GOTO_FRIENDS": "friends"}),
            "friends": state("I_CHECK_FRIENDS", actions={"I_CHECK_FRIENDS": "luck"}),
            "luck": state("I_LUCK_TITLE", "I_ONE_CLICK_BLESS",
                          actions={"I_ONE_CLICK_BLESS": "reward"}),
            "reward": state("I_UI_REWARD", actions={"I_UI_REWARD": "claimed"}),
            "claimed": state("I_LUCK_TITLE", "I_UI_BACK_RED", actions={"I_UI_BACK_RED": "done"}),
            "done": courtyard(),
        }
        engine, backend, _ = self.engine(states, ocr=FakeOCR("吉闻"))
        result = engine.run("DailyTrifles", {"luck_msg": True})
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(backend.state, "done")
        self.assertEqual(backend.actions[1]["point"], [35, 48])

    def test_luck_message_handles_both_blessing_steps(self):
        states = {
            "main": courtyard({"I_MAIN_GOTO_FRIENDS": "friends"}),
            "friends": state("I_CHECK_FRIENDS", actions={"I_CHECK_FRIENDS": "luck"}),
            "luck": state("I_LUCK_TITLE", "I_CLICK_BLESS", actions={"I_CLICK_BLESS": "all"}),
            "all": state("I_LUCK_TITLE", "I_ONE_CLICK_BLESS",
                         actions={"I_ONE_CLICK_BLESS": "reward"}),
            "reward": state("I_UI_REWARD", actions={"I_UI_REWARD": "claimed"}),
            "claimed": state("I_LUCK_TITLE", "I_UI_BACK_RED", actions={"I_UI_BACK_RED": "done"}),
            "done": courtyard(),
        }
        engine, backend, _ = self.engine(states, ocr=FakeOCR("吉闻"))
        result = engine.run("DailyTrifles", {"luck_msg": True})
        self.assertEqual(result["status"], "success", result)
        self.assertIn("I_CLICK_BLESS", [a["rule"] for a in backend.actions])
        self.assertIn("I_ONE_CLICK_BLESS", [a["rule"] for a in backend.actions])

    def test_store_sign_navigates_and_confirms_receipt(self):
        states = {
            "main": courtyard({"I_MAIN_GOTO_MALL": "mall"}),
            "mall": state("I_CHECK_MALL", "I_ROOM_GIFT", "I_UI_BACK_YELLOW",
                          actions={"I_ROOM_GIFT": "gift"}),
            "gift": state("I_GIFT_RECOMMEND", "I_GIFT_SIGN",
                          actions={"I_GIFT_SIGN": "reward"}),
            "reward": state("I_UI_REWARD", actions={"I_UI_REWARD": "claimed"}),
            "claimed": state("I_GIFT_RECOMMEND", "I_UI_BACK_YELLOW",
                             actions={"I_UI_BACK_YELLOW": "mall_back"}),
            "mall_back": state("I_CHECK_MALL", "I_UI_BACK_YELLOW",
                               actions={"I_UI_BACK_YELLOW": "done"}),
            "done": courtyard(),
        }
        engine, backend, _ = self.engine(states)
        result = engine.run("DailyTrifles", {"store_sign": True})
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(backend.state, "done")

    def talisman_states(self, level="TWO", soul=False):
        name = {"ONE": "I_TP_LEVEL_1", "TWO": "I_TP_LEVEL_2", "THREE": "I_TP_LEVEL_3"}[level]
        return {
            "main": courtyard({"I_MAIN_GOTO_DAILY": "daily"}),
            "daily": state("I_CHECK_DAILY", "I_TP_TASK_TAB",
                           actions={"I_TP_TASK_TAB": "tasks"}),
            "tasks": state("I_CHECK_DAILY", "I_TP_GOTO", "I_TP_GET_ALL",
                           actions={"I_TP_GET_ALL": "task_reward"}),
            "task_reward": state("I_UI_REWARD", actions={"I_UI_REWARD": "task_done"}),
            "task_done": state("I_CHECK_DAILY", "I_TP_GOTO", "I_RED_POINT_LEVEL",
                               actions={"I_RED_POINT_LEVEL": "levels"}),
            "levels": state("I_CHECK_DAILY", "I_TP_GET_ALL",
                            actions={"I_TP_GET_ALL": "select"}),
            "select": state("I_CHECK_DAILY", name, actions={name: "overflow"}),
            "overflow": state("I_OVERFLOW_CONFIRME",
                              actions={"I_OVERFLOW_CONFIRME": "level_reward"}),
            "level_reward": state("I_UI_REWARD", actions={"I_UI_REWARD": "level_done"}),
            "level_done": state("I_CHECK_DAILY", "I_BACK_DAILY",
                                actions={"I_BACK_DAILY": "soul" if soul else "done"}),
            "soul": state("I_CHECK_MAIN", "I_TP_SOUL_1", actions={"I_TP_SOUL_1": "soul_pick"}),
            "soul_pick": state("I_TP_SOUL_2", actions={"I_TP_SOUL_2": "soul_result"}),
            "soul_result": state("I_TP_SOUL_3", actions={"I_TP_SOUL_3": "done"}),
            "done": courtyard(),
        }

    def test_all_three_level_reward_options(self):
        for level in ("ONE", "TWO", "THREE"):
            with self.subTest(level=level):
                engine, backend, _ = self.engine(self.talisman_states(level))
                result = engine.run("TalismanPass", {"level_reward": level})
                self.assertEqual(result["status"], "success", result)
                self.assertEqual(result["receipts"], 2)
                self.assertEqual(backend.state, "done")

    def test_talisman_harvest_soul_option(self):
        engine, backend, _ = self.engine(self.talisman_states(soul=True))
        result = engine.run("TalismanPass", {"harvest_soul": True})
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(result["details"]["harvest_soul"], "success")
        self.assertEqual(backend.state, "done")

    def test_talisman_no_reward_returns_home(self):
        states = {
            "main": courtyard({"I_MAIN_GOTO_DAILY": "tasks"}),
            "tasks": state("I_CHECK_DAILY", "I_TP_GOTO", "I_BACK_DAILY",
                           actions={"I_BACK_DAILY": "done"}),
            "done": courtyard(),
        }
        engine, backend, _ = self.engine(states)
        result = engine.run("TalismanPass", {})
        self.assertEqual(result["status"], "no_reward", result)
        self.assertEqual(backend.state, "done")

    def test_cancel_at_before_action_prevents_all_late_input(self):
        engine, backend, _ = self.engine(self.pet_states())
        cancelled = threading.Event()
        def check():
            if cancelled.is_set():
                raise Cancelled()
        engine.check_cancel = check
        engine.notify = lambda *_: cancelled.set()
        result = engine.run("Pets", {})
        self.assertEqual(result["status"], "cancelled", result)
        self.assertEqual(backend.actions, [])

    def test_changed_geometry_during_revalidation_prevents_click(self):
        engine, backend, _ = self.engine(self.pet_states())
        original = backend.capture
        def capture():
            shot = original()
            if backend.sequence >= 6:
                shot.geometry = (1920, 1080)
            return shot
        backend.capture = capture
        result = engine.run("Pets", {})
        self.assertEqual(result["status"], "failed", result)
        self.assertFalse(backend.actions)

    def test_click_limit_is_bounded(self):
        engine, backend, _ = self.engine(self.pet_states(), max_clicks=1)
        self.assertEqual(engine.run("Pets", {})["status"], "timeout")
        self.assertEqual(len(backend.actions), 1)

    def test_ambiguous_initial_page_never_clicks(self):
        engine, backend, _ = self.engine({"main": state("I_CHECK_MAIN", "I_UI_REWARD")})
        self.assertEqual(engine.run("Pets", {})["status"], "failed")
        self.assertFalse(backend.actions)

    def test_preview_never_sends_input(self):
        engine, backend, _ = self.engine(self.pet_states())
        result = engine.run("Pets", {}, preview=True)
        self.assertEqual(result["status"], "preview", result)
        self.assertIn("庭院", result["pages"])
        self.assertFalse(backend.actions)

    def test_dimmed_courtyard_does_not_arm_or_click_through_modal(self):
        dimmed = (courtyard()["frame"].astype(np.float32) * .5).astype(np.uint8)
        engine, backend, _ = self.engine({"main": {"frame": dimmed, "actions": {}}})
        preview = engine.run("Pets", {}, preview=True)
        self.assertNotIn("庭院", preview["pages"])
        engine, backend, _ = self.engine({"main": {"frame": dimmed, "actions": {}}})
        self.assertEqual(engine.run("Pets", {})["status"], "timeout")
        self.assertFalse(backend.actions)

    def test_replay_file_enforces_expected_state_and_action_sequence(self):
        states = self.friend_states(collect=False)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            document = {"schema": 1, "task": "DailyTrifles", "options": {"friend_love": True},
                        "initial": "main", "states": {}, "expected": {
                            "status": "no_reward", "state": "done",
                            "actions": ["I_MAIN_GOTO_FRIENDS", "I_L_FRIENDS", "I_UI_BACK_RED"],
                        }}
            for name, data in states.items():
                cv2.imencode(".png", data["frame"])[1].tofile(str(root / f"{name}.png"))
                document["states"][name] = {"image": f"{name}.png", "actions": data["actions"]}
            path = root / "replay.json"
            write_json(path, document)
            result = replay(path, rules=rules())
            self.assertTrue(result["matched"], result)
            document["expected"]["actions"] = []
            write_json(path, document)
            self.assertFalse(replay(path, rules=rules())["matched"])


class CatalogTests(unittest.TestCase):
    def test_unsupported_or_mistyped_options_fail_explicitly(self):
        for task, value in (
            ("DailyTrifles", {"one_summon": True}),
            ("DailyTrifles", {"buy_sushi_count": 1}),
            ("DailyTrifles", {"guild_wish": True}),
            ("Pets", {"pets_feast": 1}),
            ("TalismanPass", {"level_reward": "四"}),
        ):
            with self.subTest(task=task, value=value), self.assertRaises(ValueError):
                validate_options(task, value)

    def test_limits_reject_nan_and_unbounded_values(self):
        for seconds, clicks in ((float("nan"), 80), (86401, 1), (True, 1), (10, 0), (10, True)):
            with self.assertRaises(ValueError):
                validate_limits(seconds, clicks)

    def test_ledger_persists_intervals_per_instance_account_and_task(self):
        now = datetime(2026, 11, 14, 8, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            ledger = RunLedger(Path(folder))
            ledger.record("a", "one", "Pets", {"status": "success", "clicks": 5}, now=now)
            self.assertFalse(RunLedger(Path(folder)).due("a", "one", "Pets", now)[0])
            self.assertTrue(ledger.due("a", "two", "Pets", now)[0])
            self.assertTrue(ledger.due("b", "one", "Pets", now)[0])
            self.assertTrue(ledger.due("a", "one", "Pets", now + timedelta(days=1))[0])
            row = ledger.record("a", "one", "TalismanPass", {"status": "no_reward"}, now=now)
            self.assertEqual(datetime.fromisoformat(row["next_run"]), now + timedelta(hours=6))

    def test_cancelled_input_and_interrupted_run_hold_schedule(self):
        now = datetime(2026, 11, 14, 10, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            ledger = RunLedger(Path(folder))
            for result in ({"status": "running"}, {"status": "cancelled", "clicks": 1}):
                ledger.record("a", "one", "Pets", result, now=now)
                self.assertFalse(ledger.due("a", "one", "Pets", now)[0])

    def test_raw_geometry_maps_once_and_rejects_portrait(self):
        image = np.zeros((1080, 1920, 3), np.uint8)
        normalized, mapping = normalize_frame(image)
        self.assertEqual(normalized.shape, (720, 1280, 3))
        self.assertEqual(mapping.point(640, 360), (960, 540))
        with self.assertRaises(RecognitionError):
            normalize_frame(np.zeros((1280, 720, 3), np.uint8))

    def test_frozen_resource_root(self):
        import onmyoji_runtime
        with patch.object(onmyoji_runtime.sys, "_MEIPASS", str(Path.cwd()), create=True):
            self.assertEqual(onmyoji_runtime.pack_root(), Path.cwd() / "onmyoji_pack")
            self.assertEqual(RuleBook().fingerprint, rules().fingerprint)

    def test_static_image_checker_counts_recognised_pages_and_unknowns(self):
        from tools.check_oas_images import check_images
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, image in (("gift", frame("I_GIFT_RECOMMEND")), ("unknown", frame())):
                cv2.imencode(".png", image)[1].tofile(str(root / f"{name}.png"))
            report = check_images(root)
            self.assertEqual(report["images"], 2)
            self.assertEqual(report["counts"], {"礼包屋": 1, "未知画面": 1})
            self.assertEqual(report["errors"], [])


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name) / "阴阳师 任务"
        self.root.mkdir()
        self.window = {"hwnd": 123, "title": "MuMu Test", "process_name": "MuMu.exe",
                       "process_path": "test.exe", "x": 10, "y": 20,
                       "width": 725, "height": 430, "client_width": 725, "client_height": 408}

    def worker(self, image=None):
        worker = app.ScriptWorker([], self.root)
        worker._enumerate_windows = Mock(return_value=[dict(self.window)])
        worker._resolve_background_input_handle = Mock()
        worker._resolve_emulator_capture_backend = Mock(return_value={
            "kind": "adb", "serial": "127.0.0.1:5555", "adb": "unused-adb.exe",
        })
        worker._capture_emulator_frame = Mock(return_value=image if image is not None else courtyard()["frame"])
        worker._run_cancellable_command = Mock(return_value=SimpleNamespace(returncode=0))
        return worker

    def backend(self, worker):
        with patch.object(MuMuBackend, "_window_pid", return_value=444):
            return MuMuBackend(worker, self.window, rules=rules())

    def test_adb_input_uses_raw_dimensions_once(self):
        worker = self.worker(cv2.resize(courtyard()["frame"], (1920, 1080)))
        backend = self.backend(worker)
        with patch.object(backend, "_window_pid", return_value=444):
            shot = backend.capture()
            target = rules().find(shot, "I_PET_HOUSE")
            backend.click(shot.id, shot.geometry, list(target.point), "I_PET_HOUSE")
        command = worker._run_cancellable_command.call_args.args[0]
        self.assertEqual(command[:7], ["unused-adb.exe", "-s", "127.0.0.1:5555",
                                      "shell", "input", "tap", str(round(target.point[0] * 1.5))])
        worker._capture_emulator_frame.assert_called_with(0, 0)

    def test_missing_binding_never_falls_back_to_global_mouse(self):
        worker = self.worker()
        worker._resolve_emulator_capture_backend.return_value = None
        with self.assertRaisesRegex(RuntimeError, "MuMu"), patch.object(
            MuMuBackend, "_window_pid", return_value=444
        ):
            MuMuBackend(worker, self.window)
        worker._run_cancellable_command.assert_not_called()

    def test_final_capture_target_disappearance_cancels_input(self):
        worker = self.worker()
        backend = self.backend(worker)
        with patch.object(backend, "_window_pid", return_value=444):
            shot = backend.capture()
            worker._capture_emulator_frame.return_value = frame()
            with self.assertRaisesRegex(RecognitionError, "消失"):
                backend.click(shot.id, shot.geometry, [1040, 426], "I_PET_HOUSE")
        worker._run_cancellable_command.assert_not_called()

    def test_window_resize_or_process_change_prevents_input(self):
        for change in ("size", "pid"):
            worker = self.worker()
            backend = self.backend(worker)
            with patch.object(backend, "_window_pid", return_value=444):
                shot = backend.capture()
            worker._enumerate_windows.return_value = [
                {**self.window, "width": 900 if change == "size" else self.window["width"]}
            ]
            with patch.object(backend, "_window_pid", return_value=999 if change == "pid" else 444):
                with self.assertRaises(RecognitionError):
                    backend.click(shot.id, shot.geometry, [1040, 426], "I_PET_HOUSE")
            worker._run_cancellable_command.assert_not_called()

    def test_stale_or_cancelled_snapshot_never_taps(self):
        worker = self.worker()
        backend = self.backend(worker)
        with patch.object(backend, "_window_pid", return_value=444):
            shot = backend.capture()
            shot.captured -= 3
            with self.assertRaises(RecognitionError):
                backend.click(shot.id, shot.geometry, [1040, 426], "I_PET_HOUSE")
            worker.stop()
            with self.assertRaises(app.AutomationError):
                backend.click(shot.id, shot.geometry, [1040, 426], "I_PET_HOUSE")
        worker._run_cancellable_command.assert_not_called()

    def run_thread(self, *, cancel=False, mode="preview", expected=None):
        worker = self.worker()
        thread = OnmyojiThread(lambda *_: worker, self.window, "Pets", {}, mode, self.root,
                              expected=expected, max_seconds=10)
        results = []
        thread.result.connect(results.append)
        timer = threading.Timer(.2, thread.stop) if cancel else None
        with patch.object(MuMuBackend, "_window_pid", return_value=444):
            if timer:
                timer.start()
            try:
                thread.run()
            finally:
                if timer:
                    timer.join()
        return thread, results[0], worker

    def test_real_child_preview_is_read_only_and_reaped(self):
        thread, result, worker = self.run_thread()
        self.assertEqual(result["status"], "preview", result)
        self.assertEqual(result["pages"].keys(), {"庭院"})
        self.assertIsNotNone(thread.child.poll())
        worker._run_cancellable_command.assert_not_called()

    def test_real_child_cancel_is_reaped_without_input(self):
        thread, result, worker = self.run_thread(cancel=True)
        self.assertEqual(result["status"], "cancelled", result)
        if thread.child:
            self.assertIsNotNone(thread.child.poll())
        worker._run_cancellable_command.assert_not_called()

    def test_cancel_still_reaps_child_if_cancel_file_cannot_be_written(self):
        with patch("onmyoji_bridge.Path.touch", side_effect=PermissionError("read-only report")):
            thread, result, worker = self.run_thread(cancel=True)
        self.assertEqual(result["status"], "cancelled", result)
        if thread.child:
            self.assertIsNotNone(thread.child.poll())
        worker._run_cancellable_command.assert_not_called()

    def test_real_child_executes_deterministic_actions_and_records_schedule(self):
        states = EngineTests().friend_states()
        worker = self.worker(states["main"]["frame"])
        current = ["main"]
        expected = ["I_MAIN_GOTO_FRIENDS", "I_L_FRIENDS", "I_L_COLLECT",
                    "I_UI_REWARD", "I_UI_BACK_RED"]
        sent = []
        def send(command, **_):
            name = expected[len(sent)]
            sent.append(name)
            current[0] = states[current[0]]["actions"][name]
            return SimpleNamespace(returncode=0)
        worker._capture_emulator_frame.side_effect = lambda *_: states[current[0]]["frame"]
        worker._run_cancellable_command.side_effect = send
        geometry = [1280, 720, 10, 20, 725, 430, 725, 408]
        token = {"serial": "127.0.0.1:5555", "geometry": geometry,
                 "fingerprint": rules().fingerprint}
        results = []
        with patch.object(MuMuBackend, "_window_pid", return_value=444):
            for _ in range(2):
                thread = OnmyojiThread(lambda *_: worker, self.window, "DailyTrifles",
                                      {"friend_love": True}, "execute", self.root,
                                      max_seconds=25, expected=token)
                thread.result.connect(results.append)
                thread.run()
        self.assertEqual(results[0]["status"], "success", results)
        self.assertEqual(results[0]["clicks"], 5)
        self.assertEqual(sent, expected)
        self.assertEqual(results[1]["status"], "failed")
        self.assertIn("下次", results[1]["message"])
        self.assertEqual(RunLedger(self.root).load()["tasks"].popitem()[1]["status"], "success")

    def test_execution_changed_preview_binding_blocks_child_launch(self):
        thread, result, worker = self.run_thread(mode="execute", expected={"serial": "another"})
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(thread.child)
        worker._run_cancellable_command.assert_not_called()

    def test_frozen_command_uses_explicit_dispatch_mode(self):
        with patch("onmyoji_bridge.sys.frozen", True, create=True):
            self.assertEqual(worker_command(self.root)[1:], [
                "--visionflow-onmyoji-worker", str(self.root),
            ])

    def test_full_worker_parent_preview_execution_and_profile_persistence(self):
        from onmyoji_full import runtime_manifest
        worker = self.worker()
        results = []
        with patch.object(MuMuBackend, "_window_pid", return_value=444):
            for mode in ("preview", "execute"):
                thread = OnmyojiThread(lambda *_: worker, self.window, "GotoMain",
                                      {"config": {}}, mode, self.root, max_seconds=25,
                                      expected=results[-1]["token"] if results else None)
                thread.result.connect(results.append)
                thread.run()
                self.assertIsNotNone(thread.child.poll())
        self.assertEqual(results[0]["status"], "preview", results)
        self.assertEqual(results[1]["status"], "completed", results)
        self.assertEqual(results[1]["clicks"], 0)
        self.assertEqual(results[0]["token"]["runtime_fingerprint"], runtime_manifest()[1])
        profile = self.root / "profiles" / (
            RunLedger.key("127.0.0.1:5555", "默认", "shared") + ".json")
        self.assertIn("GotoMain", read_json(profile)["options_by_task"])
        self.assertEqual(next(iter(RunLedger(self.root).load()["tasks"].values()))["task"], "GotoMain")
        worker._run_cancellable_command.assert_not_called()

    def test_app_worker_mode_exits_without_starting_gui(self):
        import sys
        write_json(self.root / "job.json", {
            "task": "Pets", "options": {}, "mode": "preview",
            "max_seconds": 10, "max_clicks": 80, "fingerprint": rules().fingerprint,
        })
        (self.root / "cancel").touch()
        process = subprocess.run(
            [sys.executable, str(Path(app.__file__)), "--visionflow-onmyoji-worker", str(self.root)],
            timeout=15, capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads((self.root / "result.json").read_text(encoding="utf-8"))["status"],
                         "cancelled")


class UITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.IniFormat)
        self.page = OnmyojiPage(app.ScriptWorker, self.settings, root=self.root)
        self.addCleanup(self.page.deleteLater)

    def test_option_changes_invalidate_preview_and_persist(self):
        self.page.preview = {"fake": True}
        self.page.option_widgets["pets_feast"].setChecked(False)
        self.assertIsNone(self.page.preview)
        page = OnmyojiPage(app.ScriptWorker, self.settings, root=self.root)
        self.addCleanup(page.deleteLater)
        self.assertFalse(page.options()["pets_feast"])

    def test_execute_requires_live_preview_and_exclusion(self):
        self.page.window_box.addItem("MuMu", {"hwnd": 123})
        self.page.window_box.setCurrentIndex(1)
        self.page._start("execute")
        self.assertIsNone(self.page.thread)
        self.page.preview, self.page.preview_time = {"fake": True}, time.monotonic()
        self.page.can_execute = lambda: False
        self.page._start("execute")
        self.assertIsNone(self.page.thread)

    def test_preview_expiration_and_ambiguous_page_disarm(self):
        self.page.window_box.addItem("MuMu", {"hwnd": 123})
        self.page.window_box.setCurrentIndex(1)
        self.page.preview, self.page.preview_time = {"fake": True}, time.monotonic() - 61
        self.page._start("execute")
        self.assertIsNone(self.page.thread)
        self.assertIsNone(self.page.preview)
        self.page._result({"status": "preview", "message": "", "pages": {"庭院": [], "奖励": []}})
        self.assertIsNone(self.page.preview)

    def test_cancelled_preview_cannot_rearm_with_late_result(self):
        self.page.thread = SimpleNamespace(cancel=threading.Event(), mode="preview")
        self.page.thread.cancel.set()
        try:
            self.page._result({"status": "preview", "message": "late",
                               "pages": {"庭院": []}, "token": {"late": True}})
            self.assertIsNone(self.page.preview)
        finally:
            self.page.thread = None

    def test_main_window_navigation_exclusion_and_close(self):
        with patch.object(app, "QSettings", return_value=self.settings):
            window = app.MainWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window._autosave_timer.stop)
        self.addCleanup(window._close_timer.stop)
        with patch.object(window.onmyoji_page, "refresh_windows"):
            window.nav_onmyoji_button.click()
        self.assertIs(window.main_tabs.currentWidget(), window.onmyoji_page)
        thread = SimpleNamespace(mode="execute", stop=Mock(), cancel=threading.Event())
        window.onmyoji_page.thread = thread
        try:
            self.assertFalse(window._can_start_game_entry())
            with patch.object(app.QMessageBox, "information") as message:
                window._start_window_task(0)
                message.assert_called_once()
            event = QCloseEvent()
            with patch.object(window, "_confirm_discard", return_value=True):
                window.closeEvent(event)
            self.assertFalse(event.isAccepted())
            self.assertTrue(window._has_running_threads())
            self.assertTrue(thread.stop.called)
        finally:
            window.onmyoji_page.thread = None


if __name__ == "__main__":
    unittest.main()
