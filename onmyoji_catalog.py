# SPDX-License-Identifier: GPL-3.0-only
"""OAS task catalog, option validation and persistent run history."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import uuid


COMMIT = "f1ba2a5c504876b200a8bf4416a94c5631a870bb"
TASKS = {
    "Pets": {
        "name": "宠物投喂", "interval_hours": 24,
        "defaults": {"pets_feast": True},
        "options": {"pets_feast": "快速投喂"},
        "pending": "玩耍：上游未接通",
    },
    "DailyTrifles": {
        "name": "每日琐事", "interval_hours": 24,
        "defaults": {"friend_love": False, "luck_msg": False, "store_sign": False},
        "options": {"friend_love": "收取友情点", "luck_msg": "吉闻祝福", "store_sign": "商店签到"},
        "pending": "更多选项见完整任务参数；寮祈愿上游为空实现",
    },
    "TalismanPass": {
        "name": "花合战领取", "interval_hours": 6,
        "defaults": {"level_reward": "TWO", "harvest_soul": False},
        "options": {"harvest_soul": "收获 1500 签御魂"},
        "pending": "",
    },
}
LEVELS = {"ONE": "蛇皮 / 青吉鬼", "TWO": "金币 / 勾玉", "THREE": "体力 / 樱饼"}
from onmyoji_schema import TASK_NAMES, task_rows, validate_full_options

for _id, _row in task_rows().items():
    if _id not in TASKS:
        TASKS[_id] = {
            "name": TASK_NAMES.get(_id, _id), "interval_hours": 24,
            "defaults": {"config": {}}, "options": {}, "pending": "待实机验证",
            "runtime": True,
        }
    TASKS[_id]["category"] = _row["category"]
TASKS["GotoMain"]["interval_hours"] = 0

RESULT_NAMES = {
    "success": "已确认完成", "no_reward": "无可领取奖励", "timeout": "超时",
    "cancelled": "已停止", "failed": "失败", "preview": "只读检查完成",
    "running": "运行中 / 上次中断",
    "completed": "任务已结束", "needs_attention": "需要处理",
}


def validate_options(task: str, options: dict) -> dict:
    if task not in TASKS:
        raise ValueError("该任务尚未迁移")
    if not isinstance(options, dict):
        raise ValueError("任务参数必须是对象")
    if "config" in options or TASKS[task].get("runtime"):
        return validate_full_options(task, options)
    defaults = TASKS[task]["defaults"]
    unknown = options.keys() - defaults.keys()
    if unknown:
        raise ValueError("不支持的选项：" + ", ".join(sorted(unknown)))
    result = {**defaults, **options}
    for key, value in result.items():
        if key == "level_reward":
            if not isinstance(value, str) or value not in LEVELS:
                raise ValueError("等级奖励类型无效")
        elif not isinstance(value, bool):
            raise ValueError(f"{key} 必须是布尔值")
    return result


def validate_limits(seconds, clicks):
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 5 <= seconds <= 86400:
        raise ValueError("任务时限必须在 5 到 86400 秒之间")
    if isinstance(clicks, bool) or not isinstance(clicks, int) or not 1 <= clicks <= 100000:
        raise ValueError("输入上限必须在 1 到 100000 次之间")


def utc_now():
    return datetime.now(timezone.utc)


class RunLedger:
    """The GUI owns this file; the task child never writes scheduling state."""

    def __init__(self, root: Path):
        self.path = Path(root) / "history.json"

    def load(self):
        if not self.path.exists():
            return {"schema": 1, "tasks": {}}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if data.get("schema") != 1 or not isinstance(data.get("tasks"), dict):
            raise ValueError("任务记录损坏，请检查 history.json")
        return data

    @staticmethod
    def key(serial, account, task):
        return hashlib.sha256(json.dumps([serial, account, task], ensure_ascii=True).encode()).hexdigest()

    def due(self, serial, account, task, now=None):
        record = self.load()["tasks"].get(self.key(serial, account, task), {})
        timestamp = record.get("next_run")
        if timestamp and datetime.fromisoformat(timestamp) > (now or utc_now()):
            return False, record
        return True, record

    def record(self, serial, account, task, result, *, directory="", now=None, started=None):
        now = now or utc_now()
        hours = TASKS[task]["interval_hours"]
        # OAS default 09:00 is a sentinel: use the interval, not a daily reset.
        base = started if task == "DailyTrifles" and started else now
        if result["status"] in {"success", "no_reward", "completed", "running"} or result.get("clicks", 0):
            next_run = base + timedelta(hours=hours)
        else:
            next_run = now + timedelta(minutes=1)
        if result["status"] == "completed":
            requested = [row for row in result.get("schedules", []) if row.get("task") == task]
            if requested:
                next_run = datetime.fromisoformat(requested[-1]["next_run"])
        data = self.load()
        row = {
            **result, "task": task, "account": account, "serial": serial,
            "finished": now.isoformat(), "next_run": next_run.isoformat(),
            "directory": str(directory), "source_commit": COMMIT,
        }
        data["tasks"][self.key(serial, account, task)] = row
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".history-{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)
        return row
