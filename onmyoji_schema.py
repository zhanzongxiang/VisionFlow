# SPDX-License-Identifier: GPL-3.0-only
"""Data-only task schemas; safe to use in the GUI without importing OAS."""

from __future__ import annotations

import copy
from datetime import datetime, time
from functools import lru_cache
import json
from pathlib import Path
import re
import sys


TASK_NAMES = {
    "Restart": "登录与重启", "GotoMain": "返回庭院",
    "Orochi": "御魂速刷", "Sougenbi": "业原火", "FallenSun": "日轮之陨",
    "EternitySea": "永生之海", "SixRealms": "六道之门", "OtherWorldTwilight": "异闻夕照",
    "DailyTrifles": "每日琐事", "AreaBoss": "地域鬼王", "GoldYoukai": "金币妖怪",
    "ExperienceYoukai": "经验妖怪", "Nian": "年兽", "TalismanPass": "花合战领取",
    "DemonEncounter": "逢魔之时", "Pets": "宠物投喂", "SoulsTidy": "御魂整理",
    "Delegation": "式神委派", "WantedQuests": "悬赏封印", "Tako": "石距",
    "AutoCheckinBigGod": "大神签到", "BondlingFairyland": "契灵之境",
    "EvoZone": "觉醒速刷", "GoryouRealm": "御灵之境", "Exploration": "探索",
    "Hyakkiyakou": "百鬼夜行", "HeroTest": "式神试炼", "FindJade": "小号勾协",
    "MemoryScrolls": "追忆绘卷", "KekkaiUtilize": "结界收取", "KekkaiActivation": "结界卡激活",
    "RealmRaid": "个人结界突破", "RyouToppa": "寮结界突破", "Dokan": "道馆突破",
    "CollectiveMissions": "集体任务", "Hunt": "狩猎战", "AbyssShadows": "阴界之门",
    "GuildBanquet": "阴阳寮宴会", "DemonRetreat": "首领退治", "GuildActivityMonitor": "寮活动监控",
    "TrueOrochi": "真八岐大蛇", "RichMan": "杂货铺采购", "Secret": "秘闻副本",
    "WeeklyTrifles": "每周琐事", "MysteryShop": "神秘商店", "Duel": "斗技",
    "ActivityShikigami": "式神活动", "MetaDemon": "超鬼王", "FrogBoss": "对弈竞猜",
    "FloatParade": "花车巡游", "Quiz": "答题活动", "KittyShop": "猫咪商店",
    "DyeTrials": "染色试炼", "BudokaiTournament": "武道大会",
}
CATEGORY_NAMES = {
    "Utilities": "辅助",
    "Soul Zones": "御魂", "Daily Task": "日常", "Liver Emperor Exclusive": "刷本",
    "Guild": "阴阳寮", "Weekly Task": "每周", "Activity Task": "活动",
}
FIELD_NAMES = {
    "leader": "队长", "member": "队员", "alone": "单人", "wild": "野队",
    "accept": "接受", "reject": "拒绝", "ignore": "忽略", "only_jade": "仅勾玉",
    "jade_and_food": "勾玉和粮食", "soul_buff_enable": "开启副本加成",
    "check_true_orochi_enable": "完成后检查真蛇", "green_mark": "绿标位置",
    "green_mark_type": "绿标方式", "green_mark_name": "绿标式神名",
    "random_click_swipt_enable": "战斗随机操作", "pets_feast": "快速投喂",
    "pets_happy": "玩耍（上游停用）", "harvest_soul": "领取 1500 签御魂",
    "level_reward": "等级奖励", "switch_group_team": "分组与队伍",
    "enable_switch_by_name": "按名称换御魂", "group_name": "分组名", "team_name": "队伍名",
    "scheduler": "调度", "global_game": "全局游戏设置", "restart": "登录与重启",
    "script": "运行设置", "enable": "启用", "limit_count": "次数上限",
    "limit_time": "时长上限", "user_status": "组队身份", "layer": "层数",
    "kirin_type": "麒麟类型", "general_battle_config": "战斗设置",
    "invite_config": "邀请设置", "switch_soul": "御魂预设",
    "switch_soul_config": "御魂预设", "orochi_config": "御魂参数",
    "evo_zone_config": "觉醒参数", "preset_enable": "切换预设队伍",
    "preset_group": "预设分组", "preset_team": "预设队伍", "green_enable": "绿标",
    "lock_team_enable": "锁定阵容", "friend_love": "收取友情点", "luck_msg": "吉闻祝福",
    "store_sign": "商店签到", "one_summon": "每日召唤", "summon_type": "召唤类型",
    "draw_mystery_pattern": "神秘图案", "buy_sushi_count": "体力购买次数",
    "guild_wish": "寮祈愿（上游空实现）", "success_interval": "成功间隔",
    "failure_interval": "失败间隔", "server_update": "刷新时间", "float_time": "随机延迟",
    "next_run": "下次运行时间", "priority": "优先级", "delay_date": "延后天数",
    "costume_config": "界面皮肤", "emergency": "邀请与异常", "team_flow": "队伍通信",
    "device": "设备参数", "desktop": "桌面客户端", "error": "日志与通知",
    "optimization": "执行间隔", "anti_ban": "运行策略", "sup_account_list": "小号列表",
    "serial": "设备序列号", "handle": "窗口句柄", "package_name": "游戏包名",
    "screenshot_method": "截图方式", "control_method": "操作方式",
    "adb_restart": "重启 ADB", "emulatorinfo_type": "模拟器类型",
    "emulatorinfo_name": "模拟器实例名", "emulatorinfo_path": "模拟器路径",
    "emulator_window_minimize": "最小化模拟器", "run_background_only": "仅后台运行",
    "game_path": "游戏路径", "profile_dir": "配置目录", "window_pos": "窗口位置",
    "window_title": "窗口标题", "launch_instance": "启动实例",
    "restart_when_window_exists": "窗口已存在时重启",
    "handle_error": "处理异常", "error_repeated": "重复异常处理",
    "save_error": "保存异常记录", "screenshot_length": "截图保留数量",
    "notify_enable": "启用通知", "notify_config": "通知配置",
    "screenshot_interval": "截图间隔", "combat_screenshot_interval": "战斗截图间隔",
    "task_hoarding_duration": "任务等待时长", "when_task_queue_empty": "队列空闲时",
    "schedule_rule": "调度规则", "queue_mode": "队列模式", "queue_idle_threshold": "空闲阈值",
    "invite_number": "邀请人数", "default_invite": "默认邀请",
    "friend_1": "好友一", "friend_2": "好友二", "find_mode": "查找方式",
    "wait_time": "等待时间", "auto_switch_soul": "自动切换御魂",
    "ten_switch": "十层御魂预设", "eleven_switch": "十一层御魂预设",
    "twelve_switch": "十二层御魂预设", "thirteen_switch": "十三层御魂预设",
    "sougenbi_config": "业原火参数", "sougenbi_class": "业原火难度",
    "buff_enable": "开启加成", "buff_exp_100_click": "经验加成 100% 点击次数",
    "buff_exp_50_click": "经验加成 50% 点击次数",
    "buff_gold_100_click": "金币加成 100% 点击次数",
    "buff_gold_50_click": "金币加成 50% 点击次数",
}


@lru_cache(maxsize=1)
def catalog():
    from onmyoji_environment import resource_root
    root = resource_root()
    path = root / "onmyoji_pack" / "task-catalog.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != 1 or data.get("commit") != "f1ba2a5c504876b200a8bf4416a94c5631a870bb":
        raise ValueError("完整任务参数版本不匹配")
    return data


def label(key):
    if key in FIELD_NAMES:
        return FIELD_NAMES[key]
    value = catalog()["labels"].get(key, "")
    return value if value and "\ufffd" not in value else key.replace("_", " ")


def task_rows():
    return {**catalog()["tasks"], **catalog().get("utilities", {})}


def merge_config(defaults, values):
    if isinstance(defaults, dict) and isinstance(values, dict):
        return {key: merge_config(defaults.get(key), value) if key in values else copy.deepcopy(value)
                for key, value in {**defaults, **values}.items()}
    return copy.deepcopy(values)


def strict_schema(schema):
    schema = copy.deepcopy(schema)

    def visit(node):
        if not isinstance(node, dict):
            return
        if node.get("type") in {"time", "time_delta", "date_time", "multi_line"}:
            custom = node["type"]
            node["type"] = "string"
            node["x-oas-type"] = custom
        if node.get("type") == "object" and "properties" in node:
            node["additionalProperties"] = False
        for child in node.values():
            if isinstance(child, dict):
                visit(child)
            elif isinstance(child, list):
                for item in child:
                    visit(item)
    visit(schema)
    return schema


def validate_full_options(task, options):
    from jsonschema import Draft202012Validator, FormatChecker
    if task not in task_rows():
        raise ValueError("未知的完整任务")
    if not isinstance(options, dict) or options.keys() - {
            "config", "shared", "task_configs", "follow_task_calls"}:
        raise ValueError("完整任务参数无效")
    if not isinstance(options.get("follow_task_calls", True), bool):
        raise ValueError("follow_task_calls 必须是布尔值")
    if not isinstance(options.get("config", {}), dict):
        raise ValueError("config 必须是对象")
    shared = options.get("shared", {})
    others = options.get("task_configs", {})
    if not isinstance(shared, dict) or shared.keys() - catalog()["shared"].keys():
        raise ValueError("未知的共享设置组")
    if not isinstance(others, dict) or others.keys() - task_rows().keys():
        raise ValueError("未知的关联任务设置")

    def validate(row, value):
        if not isinstance(value, dict):
            raise ValueError("任务配置必须是对象")
        result = merge_config(row["defaults"], value)
        schema = strict_schema(row["schema"])
        validator = Draft202012Validator(schema, format_checker=FormatChecker())
        errors = sorted(validator.iter_errors(result), key=lambda e: str(list(e.path)))
        if errors:
            error = errors[0]
            raise ValueError(f"{'.'.join(map(str, error.path))}: {error.message}")
        # Upstream silently replaces malformed interval strings; reject them here.
        def check(node, item):
            if "$ref" in node:
                node = schema["$defs"][node["$ref"].split("/")[-1]]
            kind = node.get("x-oas-type")
            if kind == "time_delta" and not re.fullmatch(r"\d{1,2} \d{2}:[0-5]\d:[0-5]\d", item):
                raise ValueError("时间间隔应为 DD HH:MM:SS")
            if kind == "time":
                time.fromisoformat(item)
            if kind == "date_time":
                datetime.fromisoformat(item)
            if isinstance(item, dict):
                for key, value in item.items():
                    check(node.get("properties", {}).get(key, {}), value)
            if isinstance(item, list):
                for value in item:
                    check(node.get("items", {}), value)
        check(schema, result)
        return result
    result = {"config": validate(task_rows()[task], options.get("config", {}))}
    result["shared"] = {name: validate(catalog()["shared"][name], value)
                        for name, value in shared.items()}
    result["task_configs"] = {name: validate(task_rows()[name], value)
                              for name, value in others.items()}
    result["follow_task_calls"] = options.get("follow_task_calls", True)
    if task == "EvoZone" and result["config"]["evo_zone_config"]["user_status"] == "wild":
        raise ValueError("觉醒野队模式在固定上游版本中为空实现；请选择单人、队长或队员")
    if task == "DailyTrifles" and result["config"]["trifles_config"]["guild_wish"]:
        raise ValueError("寮祈愿在固定上游版本中为空实现")
    if task == "Hyakkiyakou":
        models = result["config"]["hyakkiyakou_models"]
        if models["inference_engine"] != "Onnxruntime" or models["model_precision"] != "FP32":
            raise ValueError("固定上游百鬼检测器仅实现 Onnxruntime / FP32")
        if result["config"]["debug_config"]["continuous_learning"]:
            raise ValueError("固定上游配置会强制停用百鬼持续学习")
    script = result["shared"].get("script", {})
    if script.get("desktop", {}).get("enable"):
        raise ValueError("当前任务设备接口使用所选 MuMu 实例，请关闭桌面客户端模式")
    return result
