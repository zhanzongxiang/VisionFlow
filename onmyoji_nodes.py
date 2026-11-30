# SPDX-License-Identifier: GPL-3.0-only
"""Serializable task nodes and their synchronous automation-worker adapter."""

from __future__ import annotations

import copy
from pathlib import Path

from onmyoji_catalog import TASKS, validate_limits, validate_options
from onmyoji_schema import catalog, validate_full_options


def full_node_options(task, options):
    """Preserve the standalone page's three legacy option sets on insertion."""
    values = validate_options(task, copy.deepcopy(options))
    if "config" in values:
        result = values
    else:
        if task == "Pets":
            config = {"pets_config": values}
        elif task == "DailyTrifles":
            config = {"trifles_config": values}
        else:
            levels = {"ONE": "蛇皮/青吉鬼", "TWO": "金币/勾玉", "THREE": "体力/樱饼"}
            config = {"talisman": {**values, "level_reward": levels[values["level_reward"]]}}
        result = validate_full_options(task, {"config": config})
    for name, row in catalog()["shared"].items():
        result["shared"].setdefault(name, copy.deepcopy(row["defaults"]))
    return result


def task_node(task="Orochi", options=None, **attributes):
    if not isinstance(task, str) or task not in TASKS:
        raise ValueError("未知的阴阳师任务")
    return {
        "type": "onmyoji_task", "enabled": True, "label": "",
        "task": task, "options": full_node_options(task, options if options is not None else {"config": {}}),
        "mode": "execute", "account": "默认", "max_seconds": 3600,
        "max_clicks": 5000, "force": False, **attributes,
    }


def normalize_task_node(value):
    task = value.get("task", "Orochi")
    result = task_node(task)
    for name in result:
        if name in value:
            result[name] = copy.deepcopy(value[name])
    if result["type"] != "onmyoji_task":
        raise ValueError("阴阳师节点类型无效")
    result["options"] = full_node_options(task, result["options"])
    if result["mode"] not in ("preview", "execute"):
        raise ValueError("阴阳师节点运行模式无效")
    if not isinstance(result["account"], str) or not result["account"].strip():
        raise ValueError("账号记录名不能为空")
    if len(result["account"]) > 80:
        raise ValueError("账号记录名不能超过 80 个字符")
    result["account"] = result["account"].strip()
    for name in ("force", "enabled"):
        if not isinstance(result[name], bool):
            raise ValueError(f"{name} 必须是布尔值")
    result["label"] = str(result["label"] or "").strip()
    validate_limits(result["max_seconds"], result["max_clicks"])
    return result


def node_title(step):
    return TASKS.get(step.get("task"), {}).get("name", "阴阳师任务")


def node_summary(step):
    mode = "只读" if step.get("mode") == "preview" else "执行"
    config = step.get("options", {}).get("config", {})
    for group in ("orochi_config", "evo_zone_config"):
        if group in config:
            count = config[group].get("limit_count", 0)
            return f"{mode} · {count} 次"
    return f"{mode} · {step.get('max_seconds', 3600):g} 秒"


def run_task_node(worker, value, *, root=None, runner_type=None):
    from PySide6.QtCore import QStandardPaths, Qt
    from onmyoji_bridge import OnmyojiThread

    step = normalize_task_node(value)
    worker._check_stopped()
    if worker.last_window is None:
        raise RuntimeError("阴阳师节点需要先绑定 MuMu 窗口")
    directory = Path(root) if root is not None else (
        Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)) / "onmyoji")
    runner_type = runner_type or OnmyojiThread

    def phase(mode, expected=None):
        worker._check_stopped()
        # Each bridge owns a separate device worker; reusing the outer worker
        # would connect its log back to itself through notice.
        runner = runner_type(
            type(worker), worker.last_window, step["task"], copy.deepcopy(step["options"]),
            mode, directory, account=step["account"], force=step["force"],
            max_seconds=min(60, step["max_seconds"]) if mode == "preview" else step["max_seconds"],
            max_clicks=step["max_clicks"], expected=expected, fixed_options=True)
        runner.cancel = worker.stop_event
        results = []
        runner.notice.connect(worker.log.emit, Qt.DirectConnection)
        runner.result.connect(results.append, Qt.DirectConnection)
        # Already on ScriptWorker's thread: no nested QThread or GUI event loop.
        runner.run()
        worker._check_stopped()
        if not results:
            raise RuntimeError("阴阳师节点没有返回结果")
        result = results[-1]
        if result.get("directory"):
            worker.log.emit(f"阴阳师任务记录 | {result['directory']}")
        return result

    preview = phase("preview")
    if preview.get("status") != "preview" or not preview.get("can_execute") or not preview.get("token"):
        raise RuntimeError("阴阳师只读检查未通过：" + str(preview.get("message", "未识别到可执行的游戏画面")))
    if step["mode"] == "preview":
        worker.log.emit(f"阴阳师只读检查通过 | {node_title(step)}")
        return preview
    result = phase("execute", preview["token"])
    if result.get("status") not in {"success", "completed", "no_reward"}:
        raise RuntimeError(f"阴阳师任务未完成：{result.get('message') or result.get('status', '未知结果')}")
    worker.log.emit(f"阴阳师任务完成 | {node_title(step)} | {result.get('message', '')}")
    return result
