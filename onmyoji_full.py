# SPDX-License-Identifier: GPL-3.0-only
"""Isolated adapter for the complete pinned OAS task implementation.

Original task authors and source are recorded in onmyoji_pack/NOTICE.md.
Only a task subprocess may activate this module's upstream import environment.
"""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import importlib
import json
import os
from pathlib import Path
from enum import Enum
import shutil
import sys
import time
from types import ModuleType, SimpleNamespace

import cv2
import numpy as np

from onmyoji_catalog import COMMIT
from onmyoji_runtime import Cancelled, RecognitionError, TaskTimeout, pack_root


class RuntimeHalt(BaseException):
    """Upstream broad Exception handlers must not swallow cancellation."""

    def __init__(self, cause):
        self.cause = cause
        super().__init__(str(cause))


def dump_model(value):
    """Keep real list fields; FindJade's GUI serializer flattens them."""
    from pydantic import BaseModel
    if isinstance(value, BaseModel):
        return {name: dump_model(getattr(value, name)) for name in type(value).model_fields}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (list, tuple)):
        return [dump_model(v) for v in value]
    if isinstance(value, dict):
        return {key: dump_model(v) for key, v in value.items()}
    if isinstance(value, timedelta):
        hours, remainder = divmod(value.seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{value.days:02d} {hours:02d}:{minutes:02d}:{seconds:02d}"
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def runtime_manifest(root=None, *, verify=True):
    root = Path(root or pack_root())
    payload = (root / "runtime-manifest.json").read_bytes()
    manifest = json.loads(payload)
    if manifest.get("schema") != 1 or manifest.get("commit") != COMMIT:
        raise ValueError("完整任务包版本不匹配")
    if verify:
        for relative, digest in manifest["files"].items():
            path = (root / "runtime" / relative).resolve()
            if not path.is_relative_to((root / "runtime").resolve()):
                raise ValueError("完整任务包含无效路径")
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest["sha256"]:
                raise ValueError(f"完整任务包文件校验失败：{relative}")
    dependencies = (root / "dependencies-manifest.json").read_bytes()
    dependency_manifest = json.loads(dependencies)
    if verify:
        dependency_root = (root / "dependencies").resolve()
        for relative, digest in dependency_manifest["files"].items():
            path = (dependency_root / relative).resolve()
            if not path.is_relative_to(dependency_root):
                raise ValueError("外部任务依赖路径无效")
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f"外部任务依赖校验失败：{relative}")
    return manifest, hashlib.sha256(
        payload + dependencies + (root / "task-catalog.json").read_bytes()).hexdigest()


class TaskLogger:
    def __init__(self, emit):
        self.emit = emit

    def _log(self, level, message, *args, **kwargs):
        try:
            message = str(message) % args if args else str(message)
        except (TypeError, ValueError):
            message = " ".join(map(str, (message, *args)))
        self.emit("log", {"level": level, "message": message[:4000]})

    def __getattr__(self, name):
        return lambda message="", *args, **kwargs: self._log(name, message, *args, **kwargs)

    def attr(self, name="", text="", **kwargs):
        self._log("info", f"{name}: {text}")

    def hr(self, title, *args, **kwargs):
        self._log("info", title)


@dataclass
class BoxedResult:
    box: object
    ocr_text: str
    score: float


class OCRModel:
    """Preserve OAS OCR modes/postprocessing with VisionFlow's local engine."""

    def __init__(self):
        self.engine = None
        self.text_detector = SimpleNamespace(box_thresh=.6)
        self._recognizer = None

    def _engine(self):
        if self.engine is None:
            from rapidocr_onnxruntime import RapidOCR
            self.engine = RapidOCR()
        return self.engine

    @property
    def text_recognizer(self):
        if self._recognizer is None:
            self._recognizer = self._engine().text_rec
        return self._recognizer

    @text_recognizer.setter
    def text_recognizer(self, value):
        self._recognizer = value

    def ocr_single_line(self, image):
        if image is None or image.size == 0:
            return "", 0.0
        result, _ = self._engine()(cv2.cvtColor(image, cv2.COLOR_RGB2BGR),
                                   use_det=False, use_cls=False, use_rec=True)
        if not result:
            return "", 0.0
        return "".join(str(item[0]) for item in result), min(float(item[1]) for item in result)

    def detect_and_ocr(self, image, drop_score=.5, *, box_thresh=None, vertical=False, **kwargs):
        if image is None or image.size == 0:
            return []
        engine = self._engine()
        recognizer = self.text_recognizer
        original_recognizer = engine.text_rec
        original_score = engine.text_score
        postprocess = engine.text_det.postprocess_op
        original_threshold, original_ratio = postprocess.box_thresh, postprocess.unclip_ratio

        def recognize(crops, *args):
            if vertical:
                crops = [np.rot90(crop) if crop.shape[0] >= 1.5 * crop.shape[1] else crop
                         for crop in crops]
            return recognizer(crops)

        try:
            engine.text_rec = recognize
            result, _ = engine(
                cv2.cvtColor(image, cv2.COLOR_RGB2BGR), use_det=True, use_cls=False, use_rec=True,
                box_thresh=self.text_detector.box_thresh if box_thresh is None else box_thresh,
                text_score=drop_score, unclip_ratio=original_ratio)
        finally:
            engine.text_rec, engine.text_score = original_recognizer, original_score
            postprocess.box_thresh, postprocess.unclip_ratio = original_threshold, original_ratio
        return [BoxedResult(np.asarray(item[0], dtype=np.int32), str(item[1]), float(item[2]))
                for item in result or [] if float(item[2]) >= drop_score]

    def ocr_lines(self, images):
        return [self.ocr_single_line(image) for image in images]


def _module(name, **exports):
    result = ModuleType(name)
    result.__dict__.update(exports)
    sys.modules[name] = result
    return result


class Configuration:
    def __init__(self, model, directory, emit, task):
        self.model, self.directory, self.emit = model, Path(directory), emit
        self.config_name = "visionflow"
        self.task = SimpleNamespace(command=task)
        self.pending_task = [
            SimpleNamespace(command=field.replace("_", " ").title().replace(" ", ""))
            for field in type(model).model_fields
            if hasattr(getattr(model, field, None), "scheduler")
            and getattr(model, field).scheduler.enable
            and getattr(model, field).scheduler.next_run <= datetime.now()
        ]
        self.schedules = []
        self.calls = []
        self.notifier = TaskNotifier(model, emit)

    def __getattr__(self, name):
        return getattr(self.model, name)

    def save(self):
        from onmyoji_worker import write_json
        write_json(self.directory / "configuration.json", dump_model(self.model))

    def reload(self):
        # The child is the sole owner; reloading an older job would lose changes.
        return self.model

    def task_delay(self, task, start_time=None, success=None, server=True, target=None):
        from module.config.utils import convert_to_underscore, nearest_future, parse_tomorrow_server
        import random
        key = convert_to_underscore(task or self.task.command)
        scheduler = getattr(self.model, key).scheduler
        candidates = []
        if success is not None:
            interval = scheduler.success_interval if success else scheduler.failure_interval
            candidates.append((start_time or datetime.now()) + interval)
        if target is not None:
            candidates.append(nearest_future(target if isinstance(target, list) else [target]))
        if not candidates:
            raise ValueError("任务没有提供下一次时间")
        next_run = min(candidates).replace(microsecond=0)
        if server:
            spread = scheduler.float_time
            jitter = random.randint(0, spread.hour * 3600 + spread.minute * 60 + spread.second)
            if scheduler.server_update.isoformat() == "09:00:00":
                next_run += timedelta(seconds=jitter)
            else:
                next_run = parse_tomorrow_server(scheduler.server_update, scheduler.delay_date, jitter)
        scheduler.next_run = next_run
        self.schedules.append({"task": task, "next_run": next_run.astimezone().isoformat(),
                               "success": success})
        self.save()
        self.emit("schedule", self.schedules[-1])

    def task_call(self, task=None, force_call=True):
        from module.config.utils import convert_to_underscore
        scheduler = getattr(self.model, convert_to_underscore(task)).scheduler
        if force_call or scheduler.enable:
            scheduler.next_run = datetime.now().replace(microsecond=0)
            self.calls.append({"task": task, "force": bool(force_call)})
            self.save()
            self.emit("task_call", self.calls[-1])
            return True
        return False


class TaskNotifier:
    def __init__(self, model, emit):
        self.model, self.emit = model, emit
        self.delegate = None

    def push(self, **message):
        self.emit("notification", message)
        if not self.model.script.error.notify_enable:
            return False
        if self.delegate is None:
            from module.notify.notify import Notifier
            self.delegate = Notifier(self.model.script.error.notify_config, enable=True)
            self.delegate.config_name = "VisionFlow"
        return self.delegate.push(**message)


class RuntimeDevice:
    """Every upstream input path, including fast paths, crosses parent IPC."""

    is_desktop = False

    def __init__(self, backend, guard, *, sleep=time.sleep, clock=time.monotonic):
        self.backend, self.guard = backend, guard
        self.sleep, self.clock = sleep, clock
        self.image = None
        self.last = None
        self.sent = 0
        self.click_record = deque(maxlen=100)
        self.detect_record = set()
        self.screenshot_deque = deque(maxlen=10)
        self.screenshot_interval = .3
        self.last_capture = -float("inf")
        self.input_since_capture = False
        self.config = None
        self._stuck_timer_long = None

    def screenshot(self):
        self.guard()
        delay = self.screenshot_interval - (self.clock() - self.last_capture)
        if delay > 0:
            self.sleep(delay)
        self.last = self.backend.capture()
        self.image = cv2.cvtColor(self.last.image, cv2.COLOR_BGR2RGB)
        self.last_capture = self.clock()
        self.input_since_capture = False
        self.guard()
        return self.image

    screenshot_nemu_ipc = screenshot
    screenshot_window_background = screenshot

    def _action(self, kind, *, points=(), duration=.1, name="", **data):
        self.guard()
        if self.last is None:
            raise RecognitionError("没有截图依据，已拒绝任务输入")
        if self.input_since_capture:
            self.screenshot()
        if self.sent >= getattr(self, "max_actions", 100000):
            raise RuntimeHalt(TaskTimeout("达到任务输入上限"))
        normalized = []
        for point in points:
            if len(point) != 2 or any(isinstance(v, bool) or not np.isfinite(v) for v in point):
                raise ValueError("任务坐标无效")
            x, y = (int(round(float(v))) for v in point)
            if not 0 <= x < 1280 or not 0 <= y < 720:
                raise RecognitionError(f"任务坐标超出画面：{x}, {y}")
            normalized.append([x, y])
        if not .001 <= duration <= 10:
            raise ValueError("任务输入持续时间无效")
        self.backend.runtime_action(self.last, kind, points=normalized,
                                    duration=duration, name=str(name)[:200], **data)
        self.sent += 1
        self.input_since_capture = True
        self.click_record.append(str(name))
        self.guard()

    def click(self, x, y, control_name="", **kwargs):
        self._action("tap", points=[(x, y)], name=control_name)

    click_minitouch = click
    click_window_message = click

    def long_click(self, x, y, duration=1, control_name="", **kwargs):
        self._action("hold", points=[(x, y)], duration=float(duration), name=control_name)

    def swipe(self, p1, p2, duration=.3, control_name="", **kwargs):
        self._action("swipe", points=[p1, p2], duration=float(duration), name=control_name)

    swipe_adb = swipe

    def draw_adb(self, points, interval=.01):
        self._action("draw", points=points, duration=max(.01, min(10, interval * len(points))),
                     name="summon_pattern")

    def screenshot_interval_set(self, interval=None):
        if interval == "combat":
            interval = self.config.script.optimization.combat_screenshot_interval
        elif interval is None:
            interval = self.config.script.optimization.screenshot_interval
        self.screenshot_interval = max(.05, float(interval))

    def click_record_clear(self):
        self.click_record.clear()

    def click_record_remove(self, name):
        self.click_record = deque((v for v in self.click_record if v != str(name)), maxlen=100)

    def stuck_record_add(self, name):
        self.detect_record.add(str(name))

    def stuck_record_clear(self):
        self.detect_record.clear()

    @property
    def stuck_timer_long(self):
        from module.base.timer import Timer
        if self._stuck_timer_long is None:
            self._stuck_timer_long = Timer(900).start()
        return self._stuck_timer_long

    @stuck_timer_long.setter
    def stuck_timer_long(self, value):
        self._stuck_timer_long = value

    def get_orientation(self):
        return 0

    def check_screen_size_sample(self):
        self.screenshot()
        return True

    def adb_shell(self, cmd, **kwargs):
        return self.backend.runtime_command("shell", arguments=cmd)

    def app_is_running(self):
        self.guard()
        return self.backend.runtime_command("app_running",
                                            package=getattr(self.config.script.device.package_name,
                                                            "value", self.config.script.device.package_name))

    def app_start(self):
        return self._app_command("app_start")

    def app_stop(self):
        return self._app_command("app_stop")

    def _app_command(self, kind):
        self.guard()
        if self.sent >= getattr(self, "max_actions", 100000):
            raise RuntimeHalt(TaskTimeout("达到任务输入上限"))
        result = self.backend.runtime_command(
            kind, package=getattr(self.config.script.device.package_name,
                                  "value", self.config.script.device.package_name))
        self.sent += 1
        self.input_since_capture = True
        self.guard()
        return result

    def app_lost_login(self):
        return False

    def uninstall_minicap(self):
        # This adapter captures via ADB and never installs minicap.
        self.guard()


@contextmanager
def activated(directory, emit=lambda *_: None, *, materialize=True):
    """Keep imports, CWD, patched sleep and writes inside a disposable child."""
    _, fingerprint = runtime_manifest()
    source = pack_root() / "runtime"
    destination = Path(directory).resolve() / "runtime"
    if materialize:
        shutil.copytree(source, destination, dirs_exist_ok=True)
    else:
        destination = source
    previous_cwd, previous_path = Path.cwd(), list(sys.path)
    before = dict(sys.modules)
    try:
        sys.path.insert(0, str(destination))
        sys.path.insert(0, str(pack_root() / "dependencies"))
        os.chdir(destination)
        logger = TaskLogger(emit)
        _module("module.logger", logger=logger)
        deploy = _module("deploy")
        deploy.__path__ = []
        deploy.logger = _module("deploy.logger", logger=logger)
        _module("module.config.config", Config=Configuration)
        _module("module.device.device", Device=RuntimeDevice)
        _module("module.device.screenshot", Screenshot=RuntimeDevice)
        _module("winerror", NOERROR=0)
        ppocr = _module("ppocronnx")
        ppocr.__path__ = []
        ppocr.predict_system = _module("ppocronnx.predict_system", BoxedResult=BoxedResult)
        model = OCRModel()
        _module("module.ocr.models", get_ocr_model=lambda lang="ch": model)
        _module("module.ocr.ppocr", TextSystem=OCRModel)
        yield destination, fingerprint
    finally:
        os.chdir(previous_cwd)
        sys.path[:] = previous_path
        for name in list(set(sys.modules) - before.keys()):
            if name.startswith(("module", "tasks", "deploy", "ppocronnx")):
                sys.modules.pop(name, None)
        for name in ("module.logger", "module.config.config", "module.device.device",
                     "module.device.screenshot", "module.ocr.models", "module.ocr.ppocr",
                     "deploy", "deploy.logger", "ppocronnx", "ppocronnx.predict_system", "winerror"):
            if name in before:
                sys.modules[name] = before[name]
            else:
                sys.modules.pop(name, None)


def export_catalog(inventory, output):
    """Build UI data from the actual Pydantic models without game input."""
    inventory = json.loads(Path(inventory).read_text(encoding="utf-8"))
    output = Path(output).resolve()
    with activated(output.parent, materialize=False):
        from module.config.config_model import ConfigModel
        model = ConfigModel()
        menu = inventory["menu"]
        groups = {row["id"]: row for row in inventory["groups"]}
        tasks = {}
        for category, names in menu.items():
            for name in names:
                if name not in groups or name in {"Script", "Restart", "GlobalGame"}:
                    continue
                row = groups[name]
                config = getattr(model, row["config_field"])
                config = type(config).model_validate(dump_model(config))
                tasks[name] = {
                    "id": name, "name": row.get("label") or name,
                    "category": category, "field": row["config_field"],
                    "defaults": dump_model(config),
                    "schema": config.model_json_schema(),
                }
        shared = {}
        for name in ("global_game", "restart", "script"):
            value = getattr(model, name)
            shared[name] = {"defaults": dump_model(value),
                            "schema": value.model_json_schema()}
        from module.server.i18n import I18n
        from module.config.config_manual import ConfigManual
        result = {"schema": 1, "commit": COMMIT, "tasks": tasks, "shared": shared,
                  "scheduler_priority": [part.strip() for part in
                                         ConfigManual.SCHEDULER_PRIORITY.split(">")],
                  "utilities": {
                      "Restart": {"id": "Restart", "field": "restart", "category": "Utilities",
                                  **shared["restart"]},
                      "GotoMain": {"id": "GotoMain", "field": None, "category": "Utilities",
                                   "defaults": {}, "schema": {"type": "object", "properties": {}}},
                  },
                  "labels": {**I18n.load_zh_cn(), **I18n.load_additions().get("zh-CN", {})}}
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
        return result


def _apply_changes(saved, previous, requested):
    """Retain runtime history unless the user actually edited its option."""
    if isinstance(saved, dict) and isinstance(previous, dict) and isinstance(requested, dict):
        result = dict(saved)
        for key, value in requested.items():
            if key not in previous:
                result[key] = value
            else:
                result[key] = _apply_changes(saved.get(key), previous[key], value)
        return result
    return requested if requested != previous else saved


def build_configuration(task, options, directory, emit, serial):
    from module.config.config_model import ConfigModel
    from onmyoji_schema import task_rows
    state_path = Path(directory) / "previous-state.json"
    previous = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
    model = ConfigModel()
    for name, value in previous.get("model", {}).items():
        existing = getattr(model, name, None)
        if hasattr(existing, "model_validate"):
            model.__dict__[name] = type(existing).model_validate(value)
    previous_options = previous.get("options_by_task", {}).get(task, {})
    values = {**options.get("task_configs", {}), task: options["config"]}
    for name, value in values.items():
        field = task_rows()[name]["field"]
        if field is None:
            continue
        earlier = previous_options.get("config", task_rows()[name]["defaults"]) if name == task else (
            previous_options.get("task_configs", {}).get(name, task_rows()[name]["defaults"]))
        value = _apply_changes(dump_model(getattr(model, field)), earlier, value)
        model.__dict__[field] = type(getattr(model, field)).model_validate(value)
    for name, value in options.get("shared", {}).items():
        from onmyoji_schema import catalog
        value = _apply_changes(dump_model(getattr(model, name)),
                               previous_options.get("shared", {}).get(
                                   name, catalog()["shared"][name]["defaults"]), value)
        model.__dict__[name] = type(getattr(model, name)).model_validate(value)
    model.__dict__["running_task"] = task
    model.script.device.serial = serial
    config = Configuration(model, directory, emit, task)
    config.save()
    return config


def _main_visible(owner, device):
    target = owner.I_CHECK_MAIN
    if not owner.appear(target):
        return False
    candidates = getattr(target, "targets", None) or [target]
    for candidate in candidates:
        if not candidate.match(device.image):
            continue
        x, y, w, h = map(int, candidate.roi_front)
        template = candidate.image
        patch = device.image[y:y + h, x:x + w]
        if patch.shape == template.shape:
            similarity = 1 - float(np.mean(np.abs(
                patch.astype(np.float32) - template.astype(np.float32)))) / 255
            if similarity >= .85:
                return True
    return False


def run_full_task(backend, task, options, directory, *, preview=False, serial="",
                  max_seconds=180, max_actions=80, require_ready=True):
    from onmyoji_schema import validate_full_options
    options = validate_full_options(task, options)
    original_sleep = time.sleep
    deadline = time.monotonic() + max_seconds
    device = None
    receipts = 0
    battles = {"attempted": 0, "won": 0, "lost": 0}
    config = None

    def guard():
        try:
            backend.check()
            if time.monotonic() >= deadline:
                raise TaskTimeout("完整任务超过总时限")
        except (Cancelled, TaskTimeout) as exc:
            raise RuntimeHalt(exc) from exc

    def sleep(seconds):
        end = time.monotonic() + max(0, float(seconds))
        while time.monotonic() < end:
            guard()
            original_sleep(min(.05, max(0, end - time.monotonic())))
        guard()

    def trace(frame, event, arg):
        # Also interrupt tight loops that neither capture nor sleep.
        if event == "line" and time.monotonic() >= trace.next_check:
            trace.next_check = time.monotonic() + .05
            guard()
        return trace
    trace.next_check = 0.0

    try:
        time.sleep = sleep
        with activated(directory, backend.notify):
            guard()
            from tasks.base_task import BaseTask
            _adapt_source_rules()
            from tasks.GameUi.game_ui import GameUi
            from tasks.GameUi.page import page_main, page_login
            from module.exception import TaskEnd, RequestHumanTakeover
            device = RuntimeDevice(backend, guard, sleep=sleep)
            device.max_actions = max_actions
            config = build_configuration(task, options, directory, backend.notify, serial)
            device.config = config
            device.screenshot_interval_set()
            observer = GameUi(config, device)
            device.screenshot()
            main = _main_visible(observer, device)
            if main:
                device.screenshot()
                main = _main_visible(observer, device)
            login = task == "Restart" and observer.match_page_once(page_login)
            blocked = any(observer.appear(getattr(observer, name)) for name in (
                "I_UI_REWARD", "I_G_ACCEPT") if hasattr(observer, name))
            returnable = False
            if task == "GotoMain" and not blocked:
                returnable = any(observer.match_page_once(page)
                                 for page in observer.navigator.all_pages())
            ready = (main or login or returnable) and not blocked
            if preview:
                message = "庭院" if main else "登录页" if login else (
                    "已识别页面" if returnable else "未知或遮挡画面")
                return {"status": "preview", "message": message,
                        "pages": {"庭院": []} if main else {},
                        "can_execute": ready, "clicks": 0, "runtime": True}
            if require_ready and not ready:
                raise RecognitionError("完整任务需要无遮挡庭院；请返回庭院后重新检查")

            def verified_reward(owner, click_image, click_interval=1):
                nonlocal receipts
                from module.atom.image import RuleImage
                from module.atom.ocr import RuleOcr
                end = time.monotonic() + 10
                seen = False
                while time.monotonic() < end:
                    owner.screenshot()
                    if owner.appear(owner.I_UI_REWARD, threshold=.6):
                        seen = True
                        owner.ui_reward_appear_click()
                        continue
                    if seen:
                        owner.screenshot()
                        if not owner.appear(owner.I_UI_REWARD, threshold=.6):
                            receipts += 1
                            return True
                    elif isinstance(click_image, RuleImage):
                        owner.appear_then_click(click_image, interval=click_interval)
                    elif isinstance(click_image, RuleOcr):
                        owner.ocr_appear_click(click_image, interval=click_interval)
                    else:
                        owner.click(click_image, interval=click_interval)
                raise TaskTimeout("领取后没有确认奖励弹窗及其关闭")
            BaseTask.ui_get_reward = verified_reward

            from tasks.Component.GeneralBattle.general_battle import GeneralBattle
            original_battle = GeneralBattle.run_general_battle

            def counted_battle(owner, *args, **kwargs):
                battles["attempted"] += 1
                won = original_battle(owner, *args, **kwargs)
                battles["won" if won else "lost"] += 1
                backend.notify("battle", dict(battles))
                return won
            GeneralBattle.run_general_battle = counted_battle
            time.sleep = sleep
            previous_trace = sys.gettrace()
            sys.settrace(trace)
            try:
                module = importlib.import_module(f"tasks.{task}.script_task")
                if task == "AutoCheckinBigGod":
                    _adapt_checkin_processes(module, device, backend)
                instance = module.ScriptTask(config, device)
                if task == "Pets":
                    def feed():
                        instance.ui_click(instance.I_PET_FEAST, instance.I_PET_FEED)
                        instance.screenshot()
                        number = instance.O_PET_FEED_AP.ocr(instance.device.image)
                        if isinstance(number, bool) or not isinstance(number, (int, np.integer)):
                            raise RecognitionError("投喂体力数字识别不确定")
                        if number < 0:
                            raise RecognitionError("投喂体力数字无效")
                        if number == 0:
                            return
                        instance.ui_click(instance.I_PET_FEED, instance.I_PET_SKIP)
                        instance.wait_until_disappear(instance.I_PET_SKIP)
                    instance._feed = feed
                try:
                    value = instance.run()
                except TaskEnd:
                    value = None
                finally:
                    if task == "AutoCheckinBigGod":
                        session = getattr(instance, "_frida_session", None)
                        if session is not None and session.poll() is None:
                            session.kill()
                            session.wait(timeout=2)
            finally:
                sys.settrace(previous_trace)
                time.sleep = original_sleep
            guard()
            current_schedules = [s for s in config.schedules if s["task"] == task]
            failed = value is False or (current_schedules and current_schedules[-1]["success"] is False)
            status = "failed" if failed else "completed"
            message = "上游任务报告失败" if failed else "任务流程已结束，详情见运行记录"
            config.save()
    except RuntimeHalt as exc:
        status = "cancelled" if isinstance(exc.cause, Cancelled) else "timeout"
        message = str(exc.cause)
    except BaseException as exc:
        status = "needs_attention" if type(exc).__name__ == "RequestHumanTakeover" else (
            "cancelled" if isinstance(exc, Cancelled) else
            "timeout" if isinstance(exc, TaskTimeout) else "failed")
        message = str(exc) or type(exc).__name__
    finally:
        time.sleep = original_sleep
    return {
        "status": status, "message": message, "runtime": True,
        "clicks": device.sent if device else 0, "receipts": receipts, "battles": battles,
        "schedules": config.schedules if config else [],
        "task_calls": config.calls if config else [],
    }


def _adapt_source_rules():
    """Use the identical shared summon rule for an upstream stale asset path."""
    from tasks.DailyTrifles.assets import DailyTriflesAssets
    from tasks.Component.Summon.assets import SummonAssets
    DailyTriflesAssets.I_SM_CONFIRM_2 = SummonAssets.I_SM_CONFIRM_2


def _adapt_checkin_processes(module, device, backend):
    """Keep packaged ADB/Frida operations pinned to the selected serial."""
    import subprocess
    import shutil
    from types import SimpleNamespace
    serial = device.config.script.device.serial
    original_popen = subprocess.Popen
    original_run = subprocess.run
    adb = str(pack_root() / "dependencies" / "oas_checkin_biggod" / "platform_tools" / "adb.exe")

    def bind(command):
        device.guard()
        if not isinstance(command, (list, tuple)) or not command:
            raise ValueError("不支持的签到进程命令")
        command = list(command)
        program = Path(str(command[0])).stem.lower()
        if program not in {"adb", "frida"}:
            raise ValueError("未登记的签到进程")
        if device.sent >= getattr(device, "max_actions", 100000):
            raise RuntimeHalt(TaskTimeout("达到任务输入上限"))
        backend.runtime_command("external_process", program=program)
        device.sent += 1
        if program == "adb":
            arguments = command[1:]
            if "-s" in arguments:
                index = arguments.index("-s")
                if arguments[index + 1] != serial:
                    raise RecognitionError("签到任务试图更换绑定设备")
                del arguments[index:index + 2]
            if arguments and arguments[0] == "devices":
                return [adb, "devices"]
            if arguments and arguments[0] == "connect":
                if len(arguments) != 2 or arguments[1] != serial:
                    raise RecognitionError("签到任务试图连接其他设备")
                return [adb, *arguments]
            return [adb, "-s", serial, *arguments]
        if program == "frida":
            if "-U" in command:
                index = command.index("-U")
                command[index:index + 1] = ["-D", serial]
            if "-D" not in command or command[command.index("-D") + 1] != serial:
                raise RecognitionError("Frida 未绑定到选定设备")
            return [sys.executable, "-m", "frida_tools.repl", *command[1:]]
        raise ValueError("未登记的签到进程")

    def popen(command, *args, **kwargs):
        return original_popen(bind(command), *args, **kwargs)

    def run(command, *args, **kwargs):
        device.guard()
        result = original_run(bind(command), *args, **kwargs)
        device.guard()
        return result

    module.subprocess = SimpleNamespace(
        **{name: getattr(subprocess, name) for name in
           ("PIPE", "STDOUT", "DEVNULL", "TimeoutExpired", "CREATE_NO_WINDOW")},
        Popen=popen, run=run,
    )
    module.ADB_PATH = adb


def run_full_queue(backend, task, options, directory, *, max_seconds=180, max_actions=80,
                   serial="", preview=False, runner=run_full_task):
    """Resolve due cross-task requests under one cancellation/deadline budget."""
    from onmyoji_schema import task_rows
    from onmyoji_worker import read_json, write_json
    directory = Path(directory)
    deadline = time.monotonic() + max_seconds
    pending, completed, scheduled = [task], [], []
    total_actions = 0
    current_options = options
    visited = {}
    while pending:
        backend.check()
        current = pending.pop(0)
        visited[current] = visited.get(current, 0) + 1
        if visited[current] > 2 or len(completed) >= 54:
            return {"status": "failed", "message": "关联任务循环，已停止",
                    "clicks": total_actions, "tasks": completed, "runtime": True}
        remaining = deadline - time.monotonic()
        if remaining <= 0 or total_actions >= max_actions:
            return {"status": "timeout", "message": "任务队列达到时限或输入上限",
                    "clicks": total_actions, "tasks": completed, "runtime": True}
        result = runner(
            backend, current, current_options, directory, preview=preview, serial=serial,
            max_seconds=remaining, max_actions=max_actions - total_actions,
            require_ready=not completed)
        if preview:
            return result
        completed.append({"task": current, **result})
        total_actions += result.get("clicks", 0)
        scheduled.extend(result.get("schedules", []))
        configuration_path = directory / "configuration.json"
        if result["status"] != "completed" or not configuration_path.is_file():
            break
        model = read_json(configuration_path)
        old_state_path = directory / "previous-state.json"
        state = read_json(old_state_path) if old_state_path.is_file() else {}
        by_task = state.get("options_by_task", {})
        if current == task:
            by_task[current] = current_options
        write_json(old_state_path, {"model": model, "options_by_task": by_task})
        if not options.get("follow_task_calls", True):
            break
        calls = list(result.get("task_calls", []))
        for row in result.get("schedules", []):
            name = row["task"]
            if name == current or name not in task_rows():
                continue
            field = task_rows()[name]["field"]
            enabled = model.get(field, {}).get("scheduler", {}).get("enable", False)
            if enabled and datetime.fromisoformat(row["next_run"]).timestamp() <= time.time():
                calls.append({"task": name})
        for call in calls:
            name = call["task"]
            if name in task_rows() and visited.get(name, 0) >= 2:
                return {"status": "needs_attention", "message": f"关联任务反复触发：{name}",
                        "clicks": total_actions, "tasks": completed, "schedules": scheduled,
                        "runtime": True}
            if name in task_rows() and name not in pending:
                pending.append(name)
        if pending:
            row = task_rows()[pending[0]]
            current_options = {
                "config": model.get(row["field"], row["defaults"]),
                "shared": {name: model.get(name, data["defaults"])
                           for name, data in __import__("onmyoji_schema").catalog()["shared"].items()},
                "task_configs": {}, "follow_task_calls": True,
            }
    result = dict(completed[-1])
    result["task"] = task
    result["status"] = ("completed" if all(row["status"] == "completed" for row in completed)
                        else completed[-1]["status"])
    result["message"] = (f"任务队列已结束，共 {len(completed)} 项" if result["status"] == "completed"
                         else completed[-1]["message"])
    result["clicks"], result["tasks"], result["schedules"] = total_actions, completed, scheduled
    return result
