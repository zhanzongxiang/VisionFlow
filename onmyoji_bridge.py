# SPDX-License-Identifier: GPL-3.0-only
"""VisionFlow-owned device boundary and supervised OAS task process."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import uuid

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal

from onmyoji_catalog import RunLedger, utc_now, validate_limits, validate_options
from onmyoji_runtime import Cancelled, RecognitionError, RuleBook, Snapshot, TaskTimeout, normalize_frame
from onmyoji_worker import read_json, write_json


def worker_command(directory, *, full=False):
    if full:
        from onmyoji_environment import full_worker_command
        return full_worker_command(directory)
    if getattr(sys, "frozen", False):
        return [sys.executable, "--visionflow-onmyoji-worker", str(directory)]
    return [sys.executable, str(Path(__file__).with_name("onmyoji_worker.py")),
            "--job", str(directory)]


class MuMuBackend:
    def __init__(self, worker, window, *, guard=lambda: None, rules=None):
        self.worker, self.window = worker, dict(window)
        self.guard, self.rules = guard, rules
        self.binding = None
        self.last = None
        self.frame_id = 0
        self.sent = 0
        self.initial_geometry = None
        self.package = None
        self.window_pid = self._window_pid()
        self.validate_window()
        worker.last_window = dict(window)
        worker._resolve_background_input_handle(worker.last_window)
        self.binding = worker._resolve_emulator_capture_backend()
        if not self.binding or self.binding["kind"] != "adb":
            raise RuntimeError("首批任务仅支持与所选窗口明确绑定的 MuMu ADB 实例")
        self.serial = str(self.binding["serial"])

    def _window_pid(self):
        if sys.platform != "win32":
            return 0
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(int(self.window["hwnd"]), ctypes.byref(pid))
        return int(pid.value)

    def validate_window(self):
        self.guard()
        self.worker._check_stopped()
        if self.window_pid and self._window_pid() != self.window_pid:
            raise RecognitionError("目标窗口所属进程已变化")
        current = next((
            item for item in self.worker._enumerate_windows(include_hidden=True)
            if all(item.get(key) == self.window.get(key)
                   for key in ("hwnd", "title", "process_name", "process_path"))
        ), None)
        if current is None:
            raise RecognitionError("绑定窗口已关闭或发生变化，请刷新后重新检查")
        # Dimensions include the visible window, even though raw ADB pixels
        # do not depend on its size. Old observations are invalid after a move.
        return tuple(current.get(key, 0)
                     for key in ("x", "y", "width", "height", "client_width", "client_height"))

    def capture(self):
        window_geometry = self.validate_window()
        frame = self.worker._capture_emulator_frame(0, 0)
        self.worker._check_stopped()
        if frame is None:
            raise RuntimeError(self.worker._emulator_capture_error or "ADB 截图失败")
        normalized, mapping = normalize_frame(frame)
        geometry = (*mapping.frame_size, *window_geometry)
        self.frame_id += 1
        shot = Snapshot(normalized, self.frame_id, geometry, time.monotonic())
        self.last = shot
        self.mapping = mapping
        if self.initial_geometry is None:
            self.initial_geometry = geometry
        elif geometry != self.initial_geometry:
            raise RecognitionError("窗口或安卓分辨率发生变化，请重新进行只读检查")
        return shot

    def click(self, frame_id, geometry, point, rule):
        self.guard()
        self.worker._check_stopped()
        shot = self.last
        if (shot is None or frame_id != shot.id or tuple(geometry) != shot.geometry
                or time.monotonic() - shot.captured > 2.0):
            raise RecognitionError("点击依据的截图已失效")
        if len(point) != 2 or any(type(value) is not int for value in point):
            raise ValueError("点击坐标无效")
        x, y = point
        if not (0 <= x < 1280 and 0 <= y < 720):
            raise ValueError("点击超出基准画面")
        fresh = self.capture()
        if fresh.geometry != shot.geometry:
            raise RecognitionError("点击前尺寸变化")
        if self.rules is not None:
            target = self.rules.find(fresh, rule, multiscale=rule == "I_TP_SOUL_1")
            if target is None:
                raise RecognitionError("输入前目标已经消失")
            if rule == "I_UI_REWARD":
                if tuple(point) != (1023, 344):
                    raise RecognitionError("奖励关闭坐标无效")
            elif rule == "I_CHECK_FRIENDS":
                rx, ry, rw, rh = self.rules.rules["O_LUCK_MSG"]["roi"]
                if not (rx <= x < rx + rw and ry <= y < ry + rh):
                    raise RecognitionError("吉闻坐标超出文字区域")
            elif abs(target.point[0] - x) > 12 or abs(target.point[1] - y) > 12:
                raise RecognitionError("输入前目标位置变化")
        self.guard()
        self.worker._check_stopped()
        native = self.mapping.point(x, y)
        native = (min(self.mapping.frame_size[0] - 1, native[0]),
                  min(self.mapping.frame_size[1] - 1, native[1]))
        self.sent += 1
        result = self.worker._run_cancellable_command(
            [str(self.binding["adb"]), "-s", self.serial, "shell", "input", "tap",
             str(native[0]), str(native[1])], timeout=4,
        )
        if result.returncode:
            raise RuntimeError("ADB 点击失败：" + result.stderr.decode("utf-8", errors="replace")[:300])
        self.worker._check_stopped()

    def _adb(self, arguments, timeout=10, *, allowed_codes=(0,)):
        self.guard()
        result = self.worker._run_cancellable_command(
            [str(self.binding["adb"]), "-s", self.serial, *arguments], timeout=timeout)
        if result.returncode not in allowed_codes:
            raise RuntimeError("ADB 命令失败：" + result.stderr.decode("utf-8", errors="replace")[:300])
        return result.stdout.decode("utf-8", errors="replace").strip()

    def runtime_action(self, request):
        self.guard()
        shot = self.last
        if (shot is None or request.get("frame_id") != shot.id
                or tuple(request.get("geometry", ())) != shot.geometry
                or time.monotonic() - shot.captured > 10):
            raise RecognitionError("完整任务输入依据已失效")
        kind, points = request.get("kind"), request.get("points")
        expected = {"tap": (1, 1), "hold": (1, 1), "swipe": (2, 2), "draw": (2, 2000)}
        if kind not in expected or not isinstance(points, list):
            raise ValueError("未知的任务输入")
        lower, upper = expected[kind]
        if not lower <= len(points) <= upper:
            raise ValueError("任务输入点数无效")
        for point in points:
            if (not isinstance(point, list) or len(point) != 2
                    or any(type(value) is not int for value in point)
                    or not (0 <= point[0] < 1280 and 0 <= point[1] < 720)):
                raise ValueError("任务输入坐标无效")
        duration = request.get("duration")
        if (isinstance(duration, bool) or not isinstance(duration, (int, float))
                or not .001 <= duration <= 10):
            raise ValueError("任务输入时长无效")
        fresh = self.capture()
        # Fixed coordinates, OCR and moving targets also require a stable
        # observation at the final device boundary, including their local area.
        difference = cv2.absdiff(fresh.image, shot.image)
        if float(np.mean(difference)) > 20:
            raise RecognitionError("输入前游戏画面已切换")
        if kind != "draw":
            x, y = points[0]
            patch = difference[max(0, y - 24):min(720, y + 25),
                               max(0, x - 32):min(1280, x + 33)]
            if float(np.mean(patch)) > 35:
                raise RecognitionError("输入前目标区域发生变化")
        native = [self.mapping.point(*point) for point in points]
        self.guard()
        self.sent += 1
        if kind == "tap":
            self._adb(["shell", "input", "tap", *map(str, native[0])], timeout=4)
        elif kind in {"hold", "swipe"}:
            end = native[0] if kind == "hold" else native[1]
            self._adb(["shell", "input", "swipe", *map(str, native[0]),
                       *map(str, end), str(round(duration * 1000))], timeout=duration + 4)
        else:
            last = native[0]
            try:
                self._adb(["shell", "input", "motionevent", "DOWN", *map(str, last)])
                for point in native[1:]:
                    self.guard()
                    self._adb(["shell", "input", "motionevent", "MOVE", *map(str, point)])
                    last = point
            finally:
                # Release this task's touch even if its cancellation guard is set.
                subprocess.run(
                    [str(self.binding["adb"]), "-s", self.serial, "shell", "input",
                     "motionevent", "UP", *map(str, last)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=2, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        self.guard()

    def runtime_command(self, request):
        self.validate_window()
        kind = request.get("kind")
        if kind not in {"shell", "app_running", "app_start", "app_stop", "external_process"}:
            raise ValueError("未知的应用命令")
        if kind == "external_process":
            if request.get("program") not in {"adb", "frida"}:
                raise ValueError("未登记的外部任务进程")
            self.sent += 1
            return True
        if kind == "shell":
            arguments = request.get("arguments")
            if arguments != ["dumpsys", "notification", "--noredact"]:
                raise ValueError("该设备命令尚未登记：" + str(arguments)[:200])
            return self._adb(["shell", *arguments])
        package = str(request.get("package", "auto"))
        if package in {"auto", "PackageName.AUTO"}:
            if self.package is None:
                packages = self._adb(["shell", "pm", "list", "packages"]).splitlines()
                names = [line.removeprefix("package:") for line in packages
                         if line.removeprefix("package:").startswith("com.netease.onmyoji")]
                if len(names) != 1:
                    raise RecognitionError("请在运行设置中明确选择阴阳师包名")
                self.package = names[0]
            package = self.package
        if not package.startswith("com.netease.onmyoji") or any(
                c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._" for c in package):
            raise ValueError("无效的阴阳师应用包名")
        if kind == "app_running":
            return bool(self._adb(["shell", "pidof", package], allowed_codes=(0, 1)))
        self.sent += 1
        if kind == "app_start":
            return self._adb(["shell", "monkey", "-p", package,
                              "-c", "android.intent.category.LAUNCHER", "1"])
        if kind == "app_stop":
            return self._adb(["shell", "am", "force-stop", package])
        raise ValueError("未知的应用命令")


class OnmyojiThread(QThread):
    notice = Signal(str)
    observation = Signal(object)
    result = Signal(object)

    def __init__(self, worker_type, window, task, options, mode, root, *,
                 account="默认", force=False, max_seconds=180, max_clicks=80,
                 expected=None, parent=None, fixed_options=False):
        super().__init__(parent)
        self.worker_type, self.window = worker_type, dict(window)
        self.task, self.options, self.mode = task, dict(options), mode
        self.root, self.account, self.force = Path(root), account, force
        self.max_seconds, self.max_clicks, self.expected = max_seconds, max_clicks, expected
        self.fixed_options = fixed_options
        self.cancel = threading.Event()
        self.directory = None
        self.child = None
        self.deadline = None

    def stop(self):
        self.cancel.set()
        if self.directory is not None:
            try:
                (self.directory / "cancel").touch()
            except OSError:
                # Parent cancellation and owned-child termination still work
                # if the report directory has become unavailable.
                pass

    def check(self):
        if self.cancel.is_set():
            raise Cancelled("已停止")
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise TaskTimeout("工作进程超过时限")

    def run(self):
        backend, ledger, result = None, None, None
        owned_tree = None
        started, record_started, last_id = utc_now(), False, 0
        try:
            validate_limits(self.max_seconds, self.max_clicks)
            self.options = validate_options(self.task, self.options)
            if self.mode not in {"preview", "execute"}:
                raise ValueError("未知的任务运行模式")
            self.check()
            rules = RuleBook()
            worker = self.worker_type([], self.root)
            worker.stop_event = self.cancel
            worker.log.connect(self.notice.emit)
            backend = MuMuBackend(worker, self.window, guard=self.check, rules=rules)
            self.check()
            shot = backend.capture()
            token = {"serial": backend.serial, "geometry": list(shot.geometry),
                     "fingerprint": rules.fingerprint}
            if "config" in self.options:
                from onmyoji_full import runtime_manifest
                _, token["runtime_fingerprint"] = runtime_manifest()
            if self.mode == "execute" and token != self.expected:
                raise ValueError("目标实例、窗口尺寸或素材已变化，请重新进行只读检查")
            ledger = RunLedger(self.root)
            if self.mode == "execute":
                due, previous = ledger.due(backend.serial, self.account, self.task)
                if not due and not self.force:
                    raise ValueError(f"本任务尚未到下次时间：{previous['next_run']}；"
                                     "需要重试时可勾选立即重试")
            self.root.mkdir(parents=True, exist_ok=True)
            self.directory = self.root / "runs" / (
                datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
            )
            self.directory.mkdir(parents=True)
            job = {"schema": 1, "mode": self.mode, "task": self.task,
                   "options": self.options, "fingerprint": rules.fingerprint,
                   "max_seconds": self.max_seconds, "max_clicks": self.max_clicks,
                   "account": self.account, **token}
            if "config" in self.options:
                job["supervised"] = True
            write_json(self.directory / "job.json", job)
            if "config" in self.options:
                profile = self.root / "profiles" / (
                    ledger.key(backend.serial, self.account, "shared") + ".json")
                if profile.is_file():
                    previous = read_json(profile)
                    if self.fixed_options:
                        # Flow nodes explicitly own their settings. An empty
                        # edit baseline reapplies the snapshot while retaining
                        # unrelated runtime history from this account.
                        previous.setdefault("options_by_task", {})[self.task] = {
                            "config": {},
                            "shared": {name: {} for name in self.options.get("shared", {})},
                            "task_configs": {name: {} for name in self.options.get("task_configs", {})},
                        }
                    write_json(self.directory / "previous-state.json", previous)
                state = self.root / "state" / ledger.key(backend.serial, self.account, "shared")
                if (state / "data").is_dir():
                    shutil.copytree(state / "data", self.directory / "runtime" / "data")
            self.check()
            if self.mode == "execute":
                ledger.record(backend.serial, self.account, self.task,
                              {"status": "running", "clicks": 0}, directory=self.directory)
                record_started = True
            self.deadline = time.monotonic() + self.max_seconds
            self.child = subprocess.Popen(
                worker_command(self.directory, full="config" in self.options), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env=self._worker_env(),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if "config" in self.options:
                from onmyoji_process import OwnedProcessTree
                owned_tree = OwnedProcessTree(self.child)
                (self.directory / "ready").touch()
            while True:
                self.check()
                path = self.directory / f"request-{last_id + 1:06d}.json"
                if path.exists():
                    request = read_json(path)
                    sequence = request.get("id")
                    if type(sequence) is not int or sequence <= 0:
                        raise ValueError("工作进程请求编号无效")
                    if sequence > last_id:
                        if sequence != last_id + 1:
                            raise ValueError("工作进程请求顺序无效")
                        last_id = sequence
                        self._handle(request, backend, rules)
                result_path = self.directory / "result.json"
                if result_path.exists():
                    result = read_json(result_path)
                    break
                if self.child.poll() is not None:
                    raise RuntimeError(f"工作进程意外退出：{self.child.returncode}")
                self.cancel.wait(.025)
            if self.mode == "preview" and result["status"] == "preview":
                result["token"] = token
        except Exception as exc:
            status = "cancelled" if self.cancel.is_set() else (
                "timeout" if isinstance(exc, TaskTimeout) else "failed")
            result = {"status": status, "message": str(exc)}
        finally:
            if self.child is not None:
                if self.directory is not None:
                    try:
                        (self.directory / "cancel").touch()
                    except OSError:
                        pass
                try:
                    self.child.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    self.child.terminate()
                    try:
                        self.child.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        self.child.kill()
                        self.child.wait()
            if owned_tree is not None:
                owned_tree.close()
            result = result or {"status": "failed", "message": "工作进程没有返回结果"}
            if self.cancel.is_set():
                result.update(status="cancelled", message="已停止")
            result["clicks"] = backend.sent if backend is not None else 0
            result["mode"] = self.mode
            result["directory"] = str(self.directory or "")
            try:
                if record_started:
                    primary = next((row for row in result.get("tasks", [])
                                    if row["task"] == self.task), result)
                    row = ledger.record(backend.serial, self.account, self.task, primary,
                                        directory=self.directory, started=started)
                    result["next_run"] = row["next_run"]
                    for child_result in result.get("tasks", []):
                        child_task = child_result["task"]
                        if child_task != self.task:
                            ledger.record(backend.serial, self.account, child_task, child_result,
                                          directory=self.directory)
                if self.directory is not None:
                    write_json(self.directory / "result.json", result)
                    configuration = self.directory / "configuration.json"
                    if ("config" in self.options and self.mode == "execute"
                            and configuration.is_file()):
                        profile = self.root / "profiles" / (
                            ledger.key(backend.serial, self.account, "shared") + ".json")
                        profile.parent.mkdir(parents=True, exist_ok=True)
                        previous = read_json(profile) if profile.is_file() else {}
                        checkpoint = self.directory / "previous-state.json"
                        by_task = (read_json(checkpoint).get("options_by_task", {}) if checkpoint.is_file()
                                   else previous.get("options_by_task", {}))
                        by_task[self.task] = self.options
                        write_json(profile, {
                            "model": read_json(configuration), "options": self.options,
                            "options_by_task": by_task,
                        })
                        generated = self.directory / "runtime" / "data"
                        if generated.is_dir():
                            state = self.root / "state" / ledger.key(
                                backend.serial, self.account, "shared")
                            shutil.copytree(generated, state / "data", dirs_exist_ok=True)
            except Exception as exc:
                result["message"] += f"；记录写入失败：{exc}"
            self.result.emit(result)

    @staticmethod
    def _worker_env():
        import os
        from onmyoji_environment import resource_root
        return {**os.environ, "VISIONFLOW_RESOURCE_ROOT": str(resource_root()),
                "PYTHONIOENCODING": "utf-8"}

    def _handle(self, request, backend, rules):
        operation = request.get("operation")
        sequence = request["id"]
        self.check()
        try:
            if operation == "capture":
                shot = backend.capture()
                cv2.imencode(".png", shot.image)[1].tofile(str(self.directory / "current.png"))
                data = {"frame_id": shot.id, "geometry": shot.geometry, "captured": shot.captured}
                self.observation.emit({"frame": shot.image, **data})
            elif operation == "click":
                if self.mode != "execute":
                    raise ValueError("只读模式禁止输入")
                if backend.sent >= self.max_clicks:
                    raise ValueError("达到主进程点击次数上限")
                if request.get("rule") not in rules.templates:
                    raise ValueError("不支持的点击目标")
                frame_id = request["frame_id"]
                geometry = request["geometry"]
                point = request["point"]
                shot = backend.last
                if shot is None or frame_id != shot.id or tuple(geometry) != shot.geometry:
                    raise RecognitionError("点击对应的截图已失效")
                # Validate again in the input owner, including the actual
                # template, rather than trusting child coordinates alone.
                multiscale = request["rule"] == "I_TP_SOUL_1"
                target = rules.find(shot, request["rule"], multiscale=multiscale)
                if target is None:
                    raise RecognitionError("主进程没有识别到点击目标")
                evidence = self.directory / f"action-{backend.sent + 1:03d}.png"
                cv2.imencode(".png", shot.image)[1].tofile(str(evidence))
                backend.click(frame_id, geometry, point, request["rule"])
                with (self.directory / "actions.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({**request, "native_size": shot.geometry[:2],
                                             "time": utc_now().isoformat()}, ensure_ascii=False) + "\n")
                data = {"sent": backend.sent}
            elif operation in {"runtime_action", "runtime_command"}:
                if "config" not in self.options:
                    raise ValueError("本任务未启用完整运行接口")
                if self.mode != "execute":
                    raise ValueError("只读模式禁止设备命令")
                mutating = operation == "runtime_action" or request.get("kind") in {
                    "app_start", "app_stop", "external_process"}
                if mutating and backend.sent >= self.max_clicks:
                    raise TaskTimeout("达到主进程输入次数上限")
                if backend.last is not None:
                    evidence = self.directory / f"action-{backend.sent + 1:05d}.png"
                    cv2.imencode(".png", backend.last.image)[1].tofile(str(evidence))
                if operation == "runtime_action":
                    backend.runtime_action(request)
                    data = {"sent": backend.sent}
                else:
                    data = backend.runtime_command(request)
                with (self.directory / "actions.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({**request, "time": utc_now().isoformat()},
                                             ensure_ascii=False) + "\n")
            elif operation == "event":
                with (self.directory / "events.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(request, ensure_ascii=False) + "\n")
                self.notice.emit(str(request.get("data", {})))
                data = {}
            else:
                raise ValueError("未知的工作进程请求")
            self.check()
            write_json(self.directory / f"response-{sequence:06d}.json", {"id": sequence, "data": data})
        except Exception as exc:
            write_json(self.directory / f"response-{sequence:06d}.json", {"id": sequence, "error": str(exc)})
            raise
