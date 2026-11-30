"""Configured, bounded game-entry recognition with read-only preview by default."""

from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import uuid

from visual_rules import ResolutionMapping, validate_region, validate_resolution


ROLES = {"start", "loading", "ready", "blocked"}


def _number(value, name, minimum, maximum):
    if (
        isinstance(value, bool) or not isinstance(value, (int, float))
        or not math.isfinite(value) or not minimum <= value <= maximum
    ):
        raise ValueError(f"{name} 必须在 {minimum} 到 {maximum} 之间")
    return float(value)


def load_entry_profile(path: Path) -> dict:
    path = Path(path).expanduser().resolve()
    document = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(document, dict) or isinstance(document.get("version"), bool)
        or document.get("version") != 1
    ):
        raise ValueError("游戏进入配置版本必须为 1")
    if not isinstance(document.get("name"), str) or not document["name"].strip():
        raise ValueError("配置需要游戏名称 name")
    size, mode = validate_resolution(document.get("reference_size"), document.get("scale_mode", "fit"))
    if not size:
        raise ValueError("游戏进入配置必须指定基准分辨率")
    states = document.get("states")
    if not isinstance(states, list) or not 2 <= len(states) <= 32:
        raise ValueError("states 需要 2 到 32 个状态")
    normalized, ids = [], set()
    for state in states:
        if not isinstance(state, dict):
            raise ValueError("状态必须是对象")
        state_id = state.get("id")
        if not isinstance(state_id, str) or not state_id.strip() or state_id in ids:
            raise ValueError("状态 id 必须非空且唯一")
        ids.add(state_id)
        role = state.get("role")
        if not isinstance(role, str) or role not in ROLES:
            raise ValueError("状态 role 必须为 start、loading、ready 或 blocked")
        targets = state.get("targets")
        if not isinstance(targets, list) or not 1 <= len(targets) <= 8:
            raise ValueError("每个状态需要 1 到 8 个同时命中的目标")
        if role in {"start", "ready"} and len(targets) < 2:
            raise ValueError("开始和成功状态至少需要两个独立特征，不能只靠一个按钮判断")
        specs, used_targets = [], set()
        for target in targets:
            if not isinstance(target, dict) or not isinstance(target.get("image"), str):
                raise ValueError("目标需要 image 模板路径")
            image = (path.parent / target["image"]).expanduser().resolve()
            if not image.is_file():
                raise ValueError(f"模板不存在: {image}")
            region = validate_region(target.get("search_region"))
            if not region or region[0] + region[2] > size[0] or region[1] + region[3] > size[1]:
                raise ValueError("每个目标必须设置基准分辨率内的搜索范围")
            key = (image, tuple(region))
            if key in used_targets:
                raise ValueError("同一状态不能重复使用相同特征和搜索范围")
            used_targets.add(key)
            specs.append({
                "image": str(image), "search_region": region,
                "confidence": _number(target.get("confidence", 0.9), "confidence", 0.5, 0.99),
                "pixel_similarity": _number(
                    target.get("pixel_similarity", 0.9), "pixel_similarity", 0.5, 1.0
                ),
                "reference_size": size, "scale_mode": mode,
            })
        normalized.append({
            "id": state_id, "name": str(state.get("name") or state_id),
            "role": role, "targets": specs,
        })
    if sum(state["role"] == "start" for state in normalized) != 1:
        raise ValueError("必须且只能配置一个 start 状态")
    if sum(state["role"] == "ready" for state in normalized) != 1:
        raise ValueError("必须且只能配置一个 ready 状态")
    window = document.get("window", {})
    if not isinstance(window, dict):
        raise ValueError("window 必须为对象")
    return {
        "name": document["name"].strip(), "states": normalized,
        "reference_size": size, "scale_mode": mode, "source": str(path),
        "window": {
            "title_contains": str(window.get("title_contains", "")),
            "process_name": str(window.get("process_name", "")),
        },
        "max_seconds": _number(document.get("max_seconds", 90), "max_seconds", 1, 600),
        "unknown_seconds": _number(document.get("unknown_seconds", 8), "unknown_seconds", 0.5, 60),
        "start_response_seconds": _number(
            document.get("start_response_seconds", 15), "start_response_seconds", 1, 60
        ),
        "poll_seconds": _number(document.get("poll_seconds", 0.5), "poll_seconds", 0.1, 5),
    }


@dataclass(frozen=True)
class EntryObservation:
    state_id: str
    name: str
    role: str
    point: tuple[int, int] | None = None
    evidence: tuple[dict, ...] = ()
    reason: str = ""

    def record(self) -> dict:
        return {
            "state": self.state_id, "name": self.name, "role": self.role,
            "point": list(self.point) if self.point is not None else None,
            "reason": self.reason, "evidence": list(self.evidence),
        }


class EntryMatcher:
    """Require all configured targets and reject ambiguous actionable states."""

    def __init__(self, profile: dict, worker):
        self.profile, self.worker = profile, worker
        self.templates = {}
        digest = hashlib.sha256()
        digest.update(json.dumps(profile, sort_keys=True, ensure_ascii=False).encode("utf-8"))
        digest.update(Path(profile["source"]).read_bytes())
        for state in profile["states"]:
            used_features = set()
            for target in state["targets"]:
                path = Path(target["image"])
                if path not in self.templates:
                    import cv2
                    import numpy as np

                    data = path.read_bytes()
                    digest.update(str(path).encode("utf-8"))
                    digest.update(data)
                    template = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                    if template is None:
                        raise ValueError(f"无法读取模板: {path}")
                    if float(cv2.cvtColor(template, cv2.COLOR_BGR2GRAY).std()) < 2:
                        raise ValueError(f"模板缺少可辨识的图像特征: {path}")
                    if template.shape[0] > profile["reference_size"][1] or template.shape[1] > profile["reference_size"][0]:
                        raise ValueError("模板尺寸超出基准分辨率")
                    self.templates[path] = template
                feature = (
                    hashlib.sha256(self.templates[path].tobytes()).hexdigest(),
                    self.templates[path].shape, tuple(target["search_region"]),
                )
                if feature in used_features:
                    raise ValueError("同一状态的独立特征不能是相同内容和搜索范围")
                used_features.add(feature)
        self.fingerprint = digest.hexdigest()

    def observe(self, frame) -> EntryObservation:
        self.worker._check_stopped()
        matches, evidence = [], []
        for state in self.profile["states"]:
            accepted, point = True, None
            for index, target in enumerate(state["targets"]):
                self.worker._check_stopped()
                match, pixel = self.worker._test_template_rule(
                    frame, self.templates[Path(target["image"])], target
                )
                hit = match.score >= target["confidence"] and pixel >= target["pixel_similarity"]
                evidence.append({
                    "state": state["id"], "target": index,
                    "score": round(float(match.score), 4), "pixel": round(float(pixel), 4),
                    "matched": bool(hit),
                })
                accepted = accepted and hit
                if index == 0:
                    point = (match.location[0] + match.size[0] // 2, match.location[1] + match.size[1] // 2)
            if accepted:
                matches.append(EntryObservation(
                    state["id"], state["name"], state["role"],
                    point if state["role"] == "start" else None,
                ))
        self.worker._check_stopped()
        blockers = [match for match in matches if match.role == "blocked"]
        if blockers:
            result = blockers[0]
        elif len(matches) == 1:
            result = matches[0]
        else:
            reason = "多个状态同时命中" if matches else "没有命中已配置状态"
            return EntryObservation("unknown", "未知画面", "unknown", evidence=tuple(evidence), reason=reason)
        return EntryObservation(
            result.state_id, result.name, result.role, result.point, tuple(evidence),
            "已配置的提示需要人工处理" if result.role == "blocked" else "",
        )


@dataclass(frozen=True)
class EntryResult:
    status: str
    message: str
    clicks: int
    observation: EntryObservation


class EntryRunner:
    """Observe, act once, then require positive evidence of entry."""

    def __init__(
        self, profile, backend, matcher, *, check_cancelled=lambda: None,
        sleep=time.sleep, clock=time.monotonic, notify=lambda *_args: None,
    ):
        self.profile, self.backend, self.matcher = profile, backend, matcher
        self.check_cancelled, self.sleep, self.clock, self.notify = check_cancelled, sleep, clock, notify
        self.last_frame = None
        self.last_observation = EntryObservation("unknown", "未观察", "unknown")
        self.clicks = 0

    def _check(self, deadline):
        self.check_cancelled()
        if self.clock() >= deadline:
            raise TimeoutError("进入游戏超过总时限，已停止")

    def _observe(self, deadline):
        self._check(deadline)
        frame, origin = self.backend.capture()
        self.last_frame = frame
        self._check(deadline)
        observation = self.matcher.observe(frame)
        self.last_observation = observation
        self._check(deadline)
        return frame, origin, observation

    def _point(self, frame, observation):
        point = observation.point
        if point is None or not 0 <= point[0] < frame.shape[1] or not 0 <= point[1] < frame.shape[0]:
            raise ValueError("进入按钮的点击位置超出截图范围")
        mapping = ResolutionMapping.for_frame(frame, self.profile)
        mapping.inverse_point(*point)
        return point

    def run(self, *, execute=False) -> EntryResult:
        deadline = self.clock() + self.profile["max_seconds"]
        consecutive, previous = 0, None
        unknown_since = None
        clicked_at = None
        while True:
            frame, origin, observation = self._observe(deadline)
            self.notify("observe", observation, frame, {})
            if not execute:
                return EntryResult("preview", f"只读预演：{observation.name}；未发送输入", 0, observation)
            self._check(deadline)
            if observation.role == "blocked":
                raise RuntimeError(f"{observation.name}，请人工处理后重新预演")
            if observation.role == "unknown":
                unknown_since = self.clock() if unknown_since is None else unknown_since
                if self.clock() - unknown_since >= self.profile["unknown_seconds"]:
                    raise RuntimeError("未知画面持续过久，已停止；请检查记录的截图")
            else:
                unknown_since = None
            consecutive = consecutive + 1 if previous == observation.state_id else 1
            previous = observation.state_id
            if observation.role == "ready" and consecutive >= 2:
                self._check(deadline)
                self.notify("success", observation, frame, {"clicks": self.clicks})
                return EntryResult("ready", f"已连续确认进入游戏，共点击 {self.clicks} 次", self.clicks, observation)
            if observation.role == "start" and consecutive >= 2:
                if self.clicks:
                    if self.clock() - clicked_at >= self.profile["start_response_seconds"]:
                        raise RuntimeError("点击进入后仍停留在开始界面，已停止；不会重复点击")
                else:
                    # Re-capture just before input; never reuse the preview's coordinates.
                    frame, origin, fresh = self._observe(deadline)
                    self.notify("revalidate", fresh, frame, {})
                    if fresh.role == "blocked":
                        raise RuntimeError(f"{fresh.name}，已取消点击")
                    if fresh.state_id == observation.state_id and fresh.role == "start":
                        point = self._point(frame, fresh)
                        screen_point = (origin[0] + point[0], origin[1] + point[1])
                        self.notify("before_action", fresh, frame, {"screen_point": list(screen_point)})
                        self._check(deadline)
                        self.backend.click(*screen_point)
                        self.clicks += 1
                        clicked_at = self.clock()
                        self.notify("action_sent", fresh, frame, {"screen_point": list(screen_point)})
                    else:
                        consecutive, previous = 0, None
            self._check(deadline)
            self.sleep(min(self.profile["poll_seconds"], max(0, deadline - self.clock())))


class EntryRecorder:
    """Append observations and action outcomes; these records are not model training."""

    def __init__(self, root: Path, profile: dict, fingerprint: str, mode: str):
        self.directory = Path(root) / (
            datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
        )
        self.directory.mkdir(parents=True, exist_ok=False)
        self.last_state = None
        self.index = 0
        self.metadata = {
            "version": 1, "game": profile["name"], "mode": mode,
            "profile": profile["source"], "fingerprint": fingerprint,
            "started_at": datetime.now().astimezone().isoformat(),
        }
        self.finish("running", "运行中")

    def event(self, kind, observation, frame, extra):
        if kind == "observe" and observation.state_id == self.last_state:
            return
        from image_color_tool import write_png

        self.index += 1
        filename = None
        if frame is not None:
            filename = f"{self.index:04d}-{kind}.png"
            write_png(self.directory / filename, frame)
        record = {
            "event": kind, "time": datetime.now().astimezone().isoformat(),
            **observation.record(), **extra, "image": filename,
        }
        with (self.directory / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.last_state = observation.state_id

    def finish(self, status, message):
        payload = {**self.metadata, "status": status, "message": message}
        if status != "running":
            payload["ended_at"] = datetime.now().astimezone().isoformat()
        path = self.directory / "session.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)
