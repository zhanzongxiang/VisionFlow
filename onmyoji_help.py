# SPDX-License-Identifier: GPL-3.0-only
"""Plain-language captions and help for the pinned task configuration."""

from __future__ import annotations

from functools import lru_cache
import re
import xml.etree.ElementTree as ET

from onmyoji_environment import resource_root
from onmyoji_schema import label


FIELD_TITLES = {
    "limit_count": "战斗次数上限", "limit_time": "刷本时长上限",
    "green_enable": "标记己方式神", "green_mark": "己方标记位置",
    "green_mark_type": "选择标记目标的方式", "green_mark_name": "要标记的式神名",
    "random_click_swipt_enable": "战斗中随机点击或滑动",
    "buff_gold_50_click": "开启 50% 金币加成", "buff_gold_100_click": "开启 100% 金币加成",
    "buff_exp_50_click": "开启 50% 经验加成", "buff_exp_100_click": "开启 100% 经验加成",
    "boss": "地域鬼王设置", "boss_reward": "挑战奖励鬼王", "reward_floor": "挑战难度",
    "use_collect": "使用收藏列表", "box_buy_config": "逢魔宝箱",
    "box_buy_sushi": "购买宝箱中的体力", "best_demon_boss_config": "极逢魔首领",
    "demon_soul_config": "普通逢魔御魂预设", "best_demon_soul_config": "极逢魔御魂预设",
    "pets_config": "宠物设置", "simple_tidy": "御魂整理", "enable_greed": "使用贪吃鬼",
    "enable_maneki": "奉纳御魂", "delegation_config": "委派选择",
    "miyoshino_painting": "弥助的画", "bird_feather": "鸟之羽", "find_earring": "寻找耳环",
    "cat_boss": "猫老大", "miyoshino": "接送弥助", "strange_trace": "奇怪的痕迹",
    "wanted_quests_config": "悬赏设置", "before_end": "距悬赏结束多久开始",
    "invite_friend_name": "协作邀请好友", "cooperation_type": "协作奖励类型",
    "battle_priority": "悬赏战斗顺序", "cooperation_only": "只处理协作悬赏",
    "unwanted_boss_names": "跳过的悬赏妖怪", "layer_limit": "不挑战的最低秘闻层数",
    "usage": "签到使用说明", "bondling_config": "契灵设置",
    "bondling_mode": "契灵刷取方式", "bondling_stone_class": "目标契灵",
    "bondling_stone_enable": "使用鸣契石购买契灵", "bondling_search_enable": "缺少契灵时自动探查",
    "check_enable": "检查契忆数量", "limit_num": "契忆数量上限",
    "bondling_switch_soul": "契灵御魂预设", "search_switch": "探查御魂预设",
    "tomb_guard_switch": "镇墓兽御魂预设", "snowball_switch": "火灵御魂预设",
    "little_kuro_switch": "小黑御魂预设", "azure_basan_switch": "茨球御魂预设",
    "bondling_2_1_switch": "针女御魂预设", "bondling_2_2_switch": "薙魂御魂预设",
    "bondling_2_3_switch": "月魔兔御魂预设", "bondling_2_4_switch": "狐火御魂预设",
    "goryou_config": "御灵设置", "goryou_class": "御灵类型",
    "exploration_config": "探索设置", "minions_cnt": "小怪挑战数量",
    "exploration_level": "探索章节", "auto_rotate": "自动更换满级狗粮",
    "choose_rarity": "替换式神类型", "up_type": "优先挑战的小怪加成",
    "scrolls": "探索期间检查绘卷", "scrolls_enable": "启用绘卷检查",
    "scrolls_cd": "绘卷检查间隔", "scrolls_threshold": "触发检查的小怪数量",
    "hyakkiyakou_config": "百鬼夜行设置", "hya_limit_time": "百鬼时长上限",
    "hya_limit_count": "百鬼次数上限", "hya_invite_friend": "邀请好友",
    "hya_auto_bean": "自动调整撒豆数量", "hya_priorities": "优先撒豆的式神",
    "hyakkiyakou_models": "百鬼识别模型", "conf_threshold": "识别可信度门槛",
    "iou_threshold": "重复目标合并门槛", "model_precision": "模型精度",
    "inference_engine": "模型运行引擎", "debug_config": "百鬼调试",
    "hya_show": "显示识别结果", "hya_info": "输出识别详情",
    "continuous_learning": "持续学习（暂不支持）", "hya_save_result": "保存识别结果图片",
    "hya_interval": "百鬼截图间隔", "hya_screenshot_method": "百鬼截图方式",
    "hya_control_method": "百鬼操作方式", "herotest": "试炼设置",
    "exp_50_buff_enable_help": "开启 50% 经验加成",
    "exp_100_buff_enable_help": "开启 100% 经验加成",
    "find_jade_config": "勾协设置", "invite_info_count": "协作邀请配置数量",
    "sup_account_count": "小号数量", "invite_info_list": "协作邀请列表",
    "memory_scrolls_config": "绘卷设置", "auto_contribute_memoryscrolls": "自动捐献绘卷碎片",
    "double_scrolls": "绘卷活动选择", "scroll_number": "要捐献的绘卷",
    "auto_close_exploration": "绘卷结束后关闭探索", "notification_95": "绘卷到 95% 时通知",
    "memory_scrolls_finish": "绘卷完成后的安排", "auto_finish_exploration": "小绘卷满后停止探索",
    "next_exploration_time": "下一次探索时间", "utilize_config": "结界收取与寄养",
    "utilize_rule": "寄养结界卡选择规则", "select_friend_list": "寄养好友范围",
    "shikigami_class": "寄养式神类型", "shikigami_order": "寄养式神序号",
    "harvest_guild_max_times": "收取失败重试次数", "utilize_enable": "寄养到好友结界",
    "guild_ap_enable": "收取寮体力", "guild_assets_enable": "收取寮资金",
    "box_ap_enable": "收取体力食盒", "box_exp_enable": "收取经验酒壶",
    "box_exp_waste": "允许经验溢出", "activation_config": "结界卡激活",
    "card_type": "优先使用的结界卡", "min_taiko_num": "太鼓每小时最低收益",
    "min_fish_num": "斗鱼每小时最低收益", "exchange_before": "提前更换结界卡",
    "exchange_max": "优先更换高收益卡", "card_not_found_count": "未找到结界卡的次数",
    "raid_config": "突破设置", "number_attack": "本次突破次数上限",
    "number_base": "开始突破所需的最低票数", "exit_four": "打九退四",
    "order_attack": "对手勋章选择顺序", "three_refresh": "打满三个后刷新",
    "when_attack_fail": "突破失败后的处理", "next_ryoutoppa_time": "下一日寮突破时间",
    "skip_difficult": "跳过难打的对手", "ryou_access": "自动开启寮突破",
    "random_delay": "操作前随机等待", "dokan_config": "道馆设置",
    "dokan_attack_priority": "道馆挑战顺序", "dokan_auto_cheering_while_cd": "冷却期间自动加油",
    "anti_detect_click_fixed_random_area": "使用固定的随机点击区域",
    "monday_to_thursday": "周一至周四模式", "try_start_dokan": "尝试宣战道馆",
    "find_dokan_score": "宣战道馆评分门槛", "min_people_num": "道馆最低人数",
    "min_bounty": "道馆最低赏金", "find_dokan_refresh_count": "道馆搜索刷新次数",
    "switch_preset_enable": "按对手切换阵容", "preset_group_1": "速攻阵容",
    "preset_group_2": "挂机阵容", "green_mark_shikigami_name": "道馆绿标式神",
    "attack_count_config": "道馆挑战次数", "remain_attack_count": "剩余宣战次数记录",
    "attack_date": "挑战记录日期", "daily_attack_count": "每日计划挑战次数",
    "attack_dokan_master": "两次挑战的馆主次数", "missions_config": "集体任务设置",
    "missions_rule": "集体任务选择顺序", "setup_when_bondling": "契灵任务使用专用设置",
    "missions_select": "指定集体任务", "hunt_time": "狩猎时间",
    "kirin_time": "麒麟战开始时间", "netherworld_time": "阴界之门开始时间",
    "hunt_config": "狩猎御魂预设", "kirin_group_team": "麒麟战御魂预设",
    "netherworld_group_team": "阴界之门御魂预设", "abyss_shadows_time": "阴界运行时间",
    "custom_run_time_friday": "周五运行时间", "custom_run_time_saturday": "周六运行时间",
    "custom_run_time_sunday": "周日运行时间", "abyss_shadows_combat_time": "阴界战斗时间",
    "CombatTime_enable": "按战斗时长切换目标", "boss_combat_time": "首领战斗时长",
    "general_combat_time": "副将战斗时长", "elite_combat_time": "精英战斗时长",
    "guild_banquet_time": "宴会时间", "day_1": "第一次宴会星期",
    "run_time_1": "第一次宴会时间", "day_2": "第二次宴会星期",
    "run_time_2": "第二次宴会时间", "demon_retreat_time": "退治时间",
    "custom_run_time": "指定运行时间", "detection_interval": "通知检测间隔",
    "monitor_duration": "本次监控时长", "recheck_interval": "活动后再次检测的间隔",
    "run_days": "监控星期", "use_ocr": "用画面文字检测通知",
    "Dokan": "监控道馆", "AbyssShadows": "监控阴界之门",
    "GuildBanquet": "监控寮宴会", "DemonRetreat": "监控首领退治",
    "true_orochi_config": "真蛇设置", "find_true_orochi": "未发现真蛇时刷十层",
    "special_room": "杂货铺", "honor_room": "荣誉商店", "friendship_points": "友情点商店",
    "medal_room": "勋章商店", "charisma": "魅力商店", "thousand_things": "万事屋",
    "consignment": "寄售屋", "scales": "秘卷屋", "bondlings": "契灵商店",
    "shrine": "神龛", "guild_store": "寮商店", "totem_pass": "御灵境之钥",
    "medium_bondling_discs": "中级式盘", "low_bondling_discs": "低级式盘",
    "mystery_amulet": "神秘的符咒", "black_daruma_scrap": "御行达摩碎片",
    "white_daruma": "奉为达摩", "red_daruma": "招福达摩", "broken_amulet": "破碎的符咒",
    "black_daruma": "御行达摩", "ap_100": "100 点体力", "random_soul": "随机御魂",
    "challenge_pass": "挑战券", "black_daruma_fragment": "御行达摩碎片",
    "ap": "体力", "buy_sale_ticket": "兑换寄售券", "orochi_scales": "大蛇逆鳞兑换数量",
    "demon_souls": "首领御魂兑换数量", "demon_class": "首领御魂种类",
    "demon_position": "首领御魂号位", "picture_book_scrap": "御魂礼盒兑换数量",
    "picture_book_rule": "御魂礼盒选择规则", "bondling_stone": "鸣契石",
    "high_bondling_discs": "高级式盘", "white_daruma_five": "五星奉为达摩",
    "white_daruma_four": "四星奉为达摩", "skin_ticket": "皮肤券",
    "secret_config": "秘闻设置", "secret_gold_50": "低层开启 50% 金币加成",
    "secret_gold_100": "低层开启 100% 金币加成", "layer_10": "挑战第十层",
    "layer_9": "挑战第九层", "trifles": "每周领取与分享",
    "share_collect": "分享式神图鉴", "share_area_boss": "分享地域鬼王",
    "share_secret": "分享秘闻战绩", "shop_config": "神秘商店",
    "time_of_mystery": "神秘商店下次运行时刻", "shop_kaiko_3": "购买三星太鼓",
    "shop_kaiko_4": "购买四星太鼓", "share_config": "商店分享好友",
    "duel_config": "斗技设置", "switch_enabled": "切换阴阳师",
    "switch_onmyoji": "使用的阴阳师", "switch_all_soul": "导入全套御魂",
    "target_score": "目标斗技分数", "honor_full_exit": "周荣誉满后退出",
    "duel_celeb_config": "名士斗技", "celeb_battle": "开启名士战斗",
    "ban_name": "第五手式神名称", "initial_score": "名士初始分值",
    "general_climb": "活动刷取", "pass_limit": "门票挑战上限",
    "ap_limit": "体力挑战上限", "boss_limit": "首领挑战上限",
    "ap100_limit": "100 体力挑战上限", "run_sequence": "活动挑战顺序",
    "active_souls_clean": "活动结束后整理御魂", "random_sleep": "挑战前随机休息",
    "general_battle": "活动战斗设置", "meta_demon_config": "超鬼王设置",
    "meta_crafting_card": "合成活动卡", "auto_tea": "自动喝茶",
    "md_strategy_count": "自定义策略数量", "md_use_strategy": "使用自定义策略",
    "md_default_strategy": "默认超鬼王阵容", "md_preset_group_team_default_1": "默认群体阵容",
    "md_preset_group_team_default_2": "默认单体阵容", "md_strategies": "超鬼王策略列表",
    "frog_boss_config": "对弈竞猜设置", "before_end_frog": "距竞猜结束多久下注",
    "strategy_frog": "竞猜选择策略", "float_parade": "花车巡游奖励",
    "level_reward1": "第一组等级奖励", "level_reward2": "第二组等级奖励",
    "quiz_config": "答题设置", "quiz_cnt": "答题轮数", "quiz_per_round": "每轮题数",
    "kitty_shop_config": "猫咪商店设置", "kitty_attempts": "尝试次数",
    "kitty_quit_when_finished": "完成后退出", "daily_training": "武道大会",
    "tasks_config_reset": "任务时间重置", "reset_task_datetime_enable": "重置任务运行时间",
    "reset_task_datetime": "统一重置到的时间", "harvest_config": "登录后领取",
    "enable_jade": "领取勾玉", "enable_sign": "每日签到", "enable_sign_999": "领取累计签到奖励",
    "enable_mail": "收取邮件", "enable_soul": "领取御魂", "enable_ap": "领取体力",
    "login_character_config": "登录角色", "character": "指定登录角色",
    "friend_invitation": "收到好友邀请时", "when_network_abnormal": "网络异常时",
    "when_network_error": "网络错误时", "home_client_clear": "处理庭院缓存清理提示",
    "costume_main_type": "庭院皮肤", "costume_realm_type": "结界皮肤",
    "costume_theme_type": "界面主题", "costume_shikigami_type": "式神录皮肤",
    "costume_sign_type": "签到界面皮肤", "costume_battle_type": "战斗界面皮肤",
    "broker": "队伍通信服务器", "port": "服务器端口", "transport": "连接协议",
    "ca": "证书路径", "username": "通信用户名", "password": "通信密码",
    "talisman": "花合战奖励", "battle_config": "战斗设置", "trifles_config": "每日琐事设置",
    "switch_soul_config_1": "第一阶段御魂预设", "switch_soul_config_2": "第二阶段御魂预设",
    "six_realms_gate": "六道之门设置", "gold_youkai": "金币妖怪设置",
    "experience_youkai": "经验妖怪设置", "nian_config": "年兽设置",
    "tako_config": "石距设置", "fallen_sun_config": "日轮参数",
    "eternity_sea_config": "永生之海参数",
}

for _number in range(1, 6):
    FIELD_TITLES[f"share_friend_{_number}"] = f"分享好友 {_number}"
for _rarity in ("sp", "ssr", "sr", "r", "n", "g"):
    FIELD_TITLES[f"hya_{_rarity}"] = f"{'呱太' if _rarity == 'g' else _rarity.upper()} 撒豆权重"
for _name, _title in {
    "kiryou_utahime": "鬼灵歌姬", "shinkirou": "蜃气楼", "tsuchigumo": "土蜘蛛",
    "gashadokuro": "荒骷髅", "namazu": "地震鲇", "oboroguruma": "胧车",
    "nightly_aramitama": "夜荒魂", "nightly_aramitamau": "夜荒魂",
}.items():
    for _prefix, _kind in (("demon_", ""), ("best_demon_", "极")):
        FIELD_TITLES[_prefix + _name] = f"{_kind}{_title}御魂预设"
        FIELD_TITLES[_prefix + _name + "_select"] = f"挑战{_kind}{_title}"
        FIELD_TITLES[_prefix + _name + "_enable"] = f"切换{_kind}{_title}阵容"
for _mode, _title in {
    "daily_training": "日常训练", "cultivation_drills": "修行合训",
}.items():
    for _prefix, _suffix in {
        "group_team_": "御魂分组与队伍", "enable_switch_by_name_": "按名称换御魂",
        "group_team_name_": "御魂分组名与队伍名", "enable_preset_": "切换预设阵容",
        "enable_green_": "开启己方绿标", "green_mark_": "绿标位置",
        "enable_anti_detect_": "随机点击或滑动",
    }.items():
        FIELD_TITLES[_prefix + _mode] = _title + _suffix


CHOICE_TITLES = {
    "one": "1 位队友", "two": "2 位队友", "auto_find": "自动查找", "recent_friend": "最近队友",
    "choose": "按站位选择", "name": "按式神名称", "auto": "自动选择",
    "default": "默认规则", "same_server": "同区好友", "different_server": "跨区好友",
    "kaiko": "优先太鼓", "fish": "优先斗鱼", "wait_10s": "先等待 10 秒",
    "Filter": "固定任务顺序", "FIFO": "先到期先执行", "Priority": "优先级优先",
    "Exit": "退出任务", "Continue": "继续挑战其他对手", "Refresh": "刷新对手列表",
    "green_main": "阴阳师", "MATERIAL": "素材", "up_all": "不限加成",
    "up_exp": "经验加成", "up_coin": "金币加成", "up_daruma": "达摩加成",
    "frog_majority": "跟随多数", "frog_minority": "选择少数",
    "frog_bilibili": "参考哔哩哔哩", "frog_dashen": "参考网易大神",
    "frog_oas": "原脚本推荐", "frog_always_red": "始终红方", "frog_always_blue": "始终蓝方",
    "handoff1": "切换方案一", "handoff2": "切换方案二", "goto_main": "返回庭院",
    "close_game": "关闭游戏", "FP32": "标准精度（FP32）",
    "INT8": "低精度（暂不支持）", "TensorRT": "TensorRT（暂不支持）",
    "window_background": "窗口后台截图", "window_message": "窗口消息操作",
    "nemu_ipc": "MuMu 截图接口", "PVE": "副本技能", "PVP": "斗技技能",
    "NoInvite": "不邀请", "Any": "任意奖励",
}
for _index in range(1, 6):
    CHOICE_TITLES[f"green_left{_index}"] = f"从左第 {_index} 位"
for _prefix, _names in {
    "costume_main": ("初语谧景", "织梦莲庭", "琼夜淬光", "烬夜韶阁", "笔墨山河", "枫色秋庭",
                     "暖池青苑", "盛夏幽庭", "远海航船", "结缘神社", "望月幽庭", "鏖刀禁府",
                     "龙吟溯玉", "云景阆苑", "雪月华庭", "茨心乐园", "狐栖归处", "玉岚狐庭"),
    "costume_carpbanner": ("吉鲤游风", "无垢莲台", "萤灯月夜", "鸢戏游鲤"),
    "costume_shikigami": ("静栖走廊", "妙音空境", "缘台樱垂", "启程之刻", "冥夜游火", "契光水境",
                          "月下火舞", "赤溟幽界", "童梦基地", "鹿眠之森", "今宵胧明", "花札幕台",
                          "拾光之窗", "梦隙闲花"),
    "costume_battle": ("简约主题", "雅乐之邦", "蝶寻花踪", "凛霜寒雪", "春缕含青", "祥夜幽芳",
                       "桂馥金秋", "笼梦之境", "藏金台阁", "莲华圣域", "流焰蝶舞", "辰烁奇夜",
                       "招财纳福", "登云问翠", "茸茨跃动", "灵狐寄愿"),
}.items():
    for _index, _name in enumerate(_names):
        _suffix = "" if _prefix == "costume_main" else "_default"
        CHOICE_TITLES[_prefix + (f"_{_index}" if _index else _suffix)] = _name
CHOICE_TITLES.update({
    "costume_realm_default": "妖扇结界", "costume_theme_default": "伊始之卷",
    "costume_theme_xinyu_mingxiao": "新语明霄", "costume_sign_default": "默认签到皮肤",
    "costume_battle_scene_default": "默认战斗场景", "costume_battle_scene_1": "鎏金圣域",
})
for _key in (
    "GoldOnly", "JadeOnly", "FoodOnly", "SushiOnly", "GoldAndJade", "GoldAndFood",
    "GoldAndSushi", "JadeAndFood", "JadeAndSushi", "FoodAndSushi", "GoldAndJadeAndFood",
    "GoldAndJadeAndSushi", "GoldAndFoodAndSushi", "JadeAndFoodAndSushi",
):
    CHOICE_TITLES[_key] = "、".join(
        {"Gold": "金币", "Jade": "勾玉", "Food": "粮食", "Sushi": "体力"}[part]
        for part in _key.removesuffix("Only").split("And"))
for _key, _counts in {
    "ATTACK_ZERO_ZERO": "0 / 0", "ATTACK_ZERO_ONE": "0 / 1", "ATTACK_ZERO_TWO": "0 / 2",
    "ATTACK_ONE_ZERO": "1 / 0", "ATTACK_ONE_ONE": "1 / 1", "ATTACK_ONE_TWO": "1 / 2",
    "ATTACK_TWO_TWO": "2 / 2",
}.items():
    CHOICE_TITLES[_key] = f"馆主次数：{_counts}"


def field_label(key):
    return FIELD_TITLES.get(key) or label(key)


def choice_label(key, value):
    text = str(value)
    if text == "restart":
        return "重启游戏"
    if text.startswith("com."):
        return text
    return CHOICE_TITLES.get(text) or field_label(text)


SCHEDULER_HELP = {
    "enable": "勾选后加入自动调度；还需在任务页面开启调度。未勾选也可以手动或用节点执行。",
    "next_run": "任务最早可再次运行的时间，例如 2026-11-14T18:00:00；已有账号运行记录也会参与判断，不能留空。",
    "priority": "仅选择“优先级优先”调度时生效。数字越小越先运行，同优先级先执行较早到期的任务。",
    "success_interval": "任务成功后等待多久再运行。格式：天 时:分:秒，例如 01 00:00:00 表示一天。",
    "failure_interval": "任务失败后等待多久再重试。格式：天 时:分:秒，例如 00 00:30:00 表示半小时。",
    "server_update": "09:00:00 是特殊默认值，表示按间隔计算；改成其他时间后，按延后天数和该时刻安排。",
    "delay_date": "配合自定义刷新时间使用，1 表示安排到明天；刷新时间保持 09:00:00 时不使用这一项。",
    "float_time": "在计划时间上再随机延后，最大不超过此时长。00:00:00 表示不延后，例如 00:05:00 最多延后五分钟。",
}

FIELD_HELP = {
    "user_status": "单人：自己刷；队长：创建队伍并邀请好友；队员：等待邀请。按实际身份选择。",
    "layer": "选择已经解锁、当前阵容能稳定通关的层数或难度。",
    "kirin_type": "选择需要刷取觉醒材料的麒麟类型；同时检查下方层数是否合适。",
    "limit_time": "本次刷本持续多久，格式为 时:分:秒，例如 00:30:00 表示 30 分钟。与次数限制先到者结束。",
    "limit_count": "本次最多挑战多少次；与时长限制先到者结束。建议先填少量测试，0 不代表无限刷。",
    "soul_buff_enable": "开始刷御魂前在庭院开启御魂掉落加成，会消耗游戏内加成时间。",
    "buff_enable": "开启任务使用的游戏内加成；下方选择的经验、金币加成会消耗对应加成时间。",
    "check_true_orochi_enable": "御魂结束后检查真八岐大蛇，并可能请求关联任务；需同时允许执行关联流程。",
    "invite_number": "队长要邀请的队友人数。选 1 位只使用好友一，选 2 位还需要填写好友二。",
    "friend_1": "填写第一位队友完整的游戏昵称，通过画面文字查找；组队身份为队长时使用。",
    "friend_2": "邀请 2 位队友时填写第二位队友的完整昵称；只邀请 1 位时可留空。",
    "find_mode": "自动查找会遍历好友等列表；最近队友只从最近组队列表查找，适合固定队。",
    "wait_time": "组队等待上限，格式为 时:分:秒，例如 00:02:00 表示等两分钟；建议小时部分保持 00。",
    "default_invite": "勾选游戏中的默认邀请，让后续轮次继续邀请原队友；固定队可以开启。",
    "lock_team_enable": "锁定当前阵容以减少准备操作；原脚本的预设切换和部分加成操作会受此设置影响。",
    "preset_enable": "在战斗准备时切换到游戏里已保存的预设阵容；先在游戏中保存好队伍。",
    "preset_group": "游戏预设阵容的分组序号，从 1 开始；与下方队伍序号一起使用。",
    "preset_team": "所选分组中的队伍序号，从 1 开始；确认这支队伍已在游戏中保存。",
    "green_enable": "战斗开始时点击己方式神，设置辅助技能的优先目标；目标由下方位置或名称决定。",
    "green_mark": "按画面从左到右选择己方目标，或选择阴阳师；仅开启绿标并按站位选择时使用。",
    "green_mark_type": "按站位：使用下方位置；按名称：识别下方填写的式神名。",
    "green_mark_name": "按名称标记时填写完整式神名；按站位标记时无需填写。",
    "random_click_swipt_enable": "战斗中插入随机点击或滑动，可能改变绿标目标；需要固定绿标时建议关闭。",
    "enable_switch_by_name": "通过游戏里的分组名、队伍名查找御魂预设；关闭时使用数字编号。",
    "group_name": "填写游戏御魂预设中的完整分组名，仅按名称换御魂时使用。",
    "team_name": "填写该分组下的完整队伍名，仅按名称换御魂时使用。",
    "auto_switch_soul": "按御魂层数选择下方对应的御魂预设；请先填好需要刷取层数的预设。",
    "sougenbi_class": "选择业原火的贪、嗔或痴难度，按当前阵容和持有门票选择。",
    "one_summon": "执行一次所选类型的召唤，可能消耗对应符咒；只需要领奖时可关闭。",
    "summon_type": "选择每日召唤使用的类型；需开启“每日召唤”，并持有相应资源。",
    "draw_mystery_pattern": "在召唤流程中绘制神秘图案；需要所选召唤流程支持。",
    "friend_love": "进入好友页面收取可领取的友情点。",
    "luck_msg": "执行每日的吉闻祝福流程。",
    "store_sign": "执行游戏商店的每日签到，用于累计签到奖励。",
    "guild_wish": "当前固定版本尚未实现寮祈愿，请保持关闭；开启后无法通过参数检查。",
    "buy_sushi_count": "使用游戏货币购买体力的次数。填 0 或负数不购买，正数可能消耗勾玉。",
    "pets_feast": "使用快速投喂照顾宠物；开启后可能消耗游戏内宠物食物。",
    "pets_happy": "当前固定版本未启用宠物玩耍，请保持关闭。",
    "level_reward": "等级奖励可选时优先领取这一组资源，不会购买未解锁的奖励。",
    "harvest_soul": "领取花合战 1500 签对应的御魂奖励；需已满足游戏内领取条件。",
    "boss_reward": "优先寻找并挑战带奖励标记的地域鬼王。",
    "reward_floor": "选择地域鬼王挑战难度；“不更改”沿用游戏当前设置。",
    "use_collect": "从游戏内已收藏的地域鬼王列表选择目标；请先在游戏中收藏。",
    "enable_greed": "按游戏里已设置的贪吃鬼方案整理御魂；先检查方案，避免处理仍需要的御魂。",
    "enable_maneki": "执行御魂奉纳；先检查游戏内筛选和锁定设置，奉纳会消耗所选御魂。",
    "before_end": "仅在悬赏剩余时间小于此值时处理；00:00:00 不限制。01:00:00 表示最后一小时。",
    "invite_friend_name": "填写接收协作悬赏的好友完整昵称；需要与游戏显示一致。",
    "cooperation_type": "选择要邀请好友的协作奖励类型；可选择不邀请或任意奖励。",
    "battle_priority": "按从左到右的顺序选择悬赏打法，使用 > 分隔；不熟悉时保留默认顺序。",
    "cooperation_only": "只处理协作类悬赏，跳过普通悬赏。",
    "unwanted_boss_names": "要跳过的悬赏妖怪名称，多个名称用英文逗号分隔，例如 酒吞童子,阎魔。",
    "layer_limit": "所选层数及以上的秘闻不挑战；选“无限制”时不按层数跳过。",
    "usage": "保留原脚本签到使用说明；大神签到另需游戏外应用和环境，填写此项不会自动完成安装。",
    "bondling_search_enable": "缺少契灵时自动探查，仅单人有效；已启用购买时先购买，探查也计入次数和时长。",
    "bondling_stone_class": "选择本次需要刷取的契灵种类，按实际需要和可用式盘设置。",
    "check_enable": "开始任务时检查契忆存量；达到下方数量上限则跳过本次刷取。",
    "minions_cnt": "本次探索计划挑战的小怪数量；按需要刷取的体力预算设置。",
    "auto_rotate": "开启后替换满级狗粮式神；先确认可用替换式神和游戏内排序。",
    "scrolls_cd": "两次绘卷检查至少间隔多久，格式：天 时:分:秒，例如 00 00:30:00 表示半小时。",
    "hya_limit_time": "百鬼本次运行时长，格式：时:分:秒，例如 00:20:00；与次数先到者结束。",
    "hya_limit_count": "本次最多进行多少轮百鬼；会消耗对应百鬼夜行券。",
    "hya_interval": "百鬼两次截图之间的间隔，单位毫秒；300 表示 0.3 秒，需大于 100 且小于 1000。",
    "hya_priorities": "优先撒豆的式神完整名称，多个名称用英文逗号分隔；留空按稀有度权重选择。",
    "hya_invite_friend": "百鬼入场时邀请好友；需要游戏中有可邀请的好友。",
    "hya_auto_bean": "根据识别结果调整每次撒豆数量；关闭时沿用默认撒豆策略。",
    "hya_save_result": "将百鬼识别结果保存为图片，便于排查漏识别；会增加磁盘占用。",
    "hya_info": "在任务日志中输出更详细的百鬼识别信息，排查问题时可开启。",
    "hya_onmyoji": "百鬼夜行使用的阴阳师；进入百鬼前会尝试切换到所选阴阳师。",
    "conf_threshold": "只保留可信度达到此值的识别结果。调高会更谨慎，也可能漏掉目标，建议保留默认。",
    "iou_threshold": "用来合并重复识别框的门槛，建议保留默认；这不是撒豆成功率。",
    "model_precision": "当前打包模型只支持 FP32，请保持标准精度；INT8 暂不可用。",
    "inference_engine": "当前百鬼识别只支持 Onnxruntime；TensorRT 暂不可用。",
    "continuous_learning": "当前固定版本不支持边运行边训练，请保持关闭。",
    "invite_info_count": "与下方协作邀请列表的条目数对应；修改后同步检查列表内容。",
    "sup_account_count": "与小号列表的条目数对应；每个小号需要单独的登录资料。",
    "invite_info_list": "高级列表：保留 JSON 的英文键名，每个对象代表一份邀请配置；昵称填 name，历史时间一般不改。",
    "sup_account_list": "高级列表：每个对象代表一个小号，保留 JSON 英文键名；角色、区服和登录资料需与实际账号一致。",
    "md_strategies": "高级 JSON 策略列表。保留对象结构与英文键名，并与策略数量对应；新手先关闭自定义策略。",
    "utilize_rule": "默认规则自动挑选寄养卡；也可优先太鼓或斗鱼。收益仍取决于好友实际挂卡。",
    "select_friend_list": "选择同区或跨区好友列表进行寄养，只查找所选范围。",
    "shikigami_order": "从左往右选择第几个可用式神，从 1 开始计数。",
    "box_exp_waste": "允许式神满级造成部分经验浪费时仍收取经验酒壶；关闭可能跳过这次领取。",
    "min_taiko_num": "太鼓每小时勾玉收益低于此数时不挂卡，例如 8 表示至少 8 勾玉/小时。",
    "min_fish_num": "斗鱼每小时体力收益低于此数时不挂卡，例如 16 表示至少 16 体力/小时。",
    "card_not_found_count": "任务维护的未找到结界卡次数记录；一般保留现值。",
    "number_attack": "本次个人突破最多挑战多少次；票不足时会提前结束。",
    "number_base": "现有突破券少于此数时跳过本次任务；0 表示不设最低票数门槛。",
    "exit_four": "使用打九退四的突破策略；不熟悉此玩法时可关闭。",
    "order_attack": "按对手显示的勋章数选择顺序，例如 5 > 4 > 3 > 2 > 1 > 0。",
    "three_refresh": "打满三个并领奖后刷新对手；刷新仍在冷却时可能结束本次任务。",
    "when_attack_fail": "失败后可直接退出、继续其他对手或刷新列表；刷新需要等待游戏内冷却。",
    "dokan_attack_priority": "道馆挑战目标的顺序编号，按原脚本策略使用；新手保留默认值。",
    "find_dokan_score": "自动寻找宣战目标的评分筛选值；仅尝试宣战开启时使用，新手保留默认。",
    "min_people_num": "自动寻找道馆时使用的人数筛选值；新手保留默认 -1。",
    "min_bounty": "自动寻找道馆时使用的最低赏金筛选值；0 表示不提高赏金门槛。",
    "preset_group_1": "速攻使用的游戏预设，格式：分组,队伍，例如 1,2；需开启按对手切换阵容。",
    "preset_group_2": "挂机使用的游戏预设，格式：分组,队伍，例如 1,3；需开启按对手切换阵容。",
    "green_mark_shikigami_name": "按名字标记己方式神，多个完整名称用英文逗号分隔；需开启绿标。",
    "dokan_auto_cheering_while_cd": "道馆战斗失败进入冷却时自动加油。",
    "monday_to_thursday": "只在周一至周四参加道馆；关闭后不使用这项星期限制。",
    "try_start_dokan": "道馆尚未开启时寻找目标并尝试宣战，需要当前游戏账号有相应寮权限。",
    "find_dokan_refresh_count": "寻找宣战目标时最多刷新多少次；未找到合适目标后可能选择其他道馆。",
    "remain_attack_count": "上次记录的剩余宣战次数，由任务自动更新，一般不要手动修改。",
    "attack_date": "剩余次数对应的记录日期，格式：年-月-日；由任务自动维护。",
    "daily_attack_count": "一天计划挑战道馆的次数，按寮内安排设置。",
    "attack_dokan_master": "分别指定第一次、第二次道馆挑战要打的馆主次数；0 / 1 表示先不打馆主，再打一次。",
    "missions_rule": "按从左到右的顺序选择集体任务，使用 > 分隔；不熟悉时保留默认。",
    "missions_select": "填写要指定的集体任务名称，需与游戏和原脚本使用的名称一致，例如 觉醒三。",
    "boss_combat_time": "分配给首领的战斗时间，单位秒；根据阵容实测调整。",
    "general_combat_time": "分配给副将的战斗时间，单位秒；根据阵容实测调整。",
    "elite_combat_time": "分配给精英的战斗时间，单位秒；根据阵容实测调整。",
    "detection_interval": "每隔多少秒检测一次活动通知；文字检测模式可先用 1 至 5 秒。",
    "monitor_duration": "本次持续监控多少分钟；需要在游戏中打开对应活动通知。",
    "recheck_interval": "拉起一次活动任务后，等待多少分钟再继续检测。",
    "run_days": "要监控的星期，1 至 7 对应周一至周日，用英文逗号分隔，例如 5,6,7。",
    "use_ocr": "勾选后识别屏幕通知文字；关闭时读取安卓系统通知。游戏需开启活动通知权限。",
    "find_true_orochi": "未发现真蛇时先挑战御魂十层以尝试触发；关闭则在未发现时结束。",
    "demon_class": "选择要兑换的首领御魂种类；一次只支持一种。",
    "demon_position": "选择要兑换的御魂号位，一次只支持一个号位。",
    "picture_book_rule": "御魂礼盒的筛选规则，通常保持 auto；具体兑换数量由上方数量项控制。",
    "secret_gold_50": "秘闻低层使用 50% 金币加成，消耗游戏内加成时间。",
    "secret_gold_100": "秘闻低层使用 100% 金币加成，消耗游戏内加成时间。",
    "time_of_mystery": "原脚本用于安排下次周三或周六的运行时刻，格式：时:分:秒，例如 12:30:00；一般保留默认。",
    "target_score": "斗技达到此分数后结束；目标应与阵容实力相符。",
    "initial_score": "名士分值计算的起点，由后续胜负增减；一般保留默认或按实际分值设置。",
    "run_sequence": "用英文逗号排序：pass 门票、ap100 百体、boss 首领、ap 体力；例如 pass,boss,ap。",
    "auto_tea": "超鬼王中自动喝茶补充疲劳相关资源，可能消耗游戏道具。",
    "md_strategy_count": "与超鬼王自定义策略列表的条目数对应；新手保持 0 并关闭自定义策略。",
    "before_end_frog": "距竞猜截止小于此时长时下注，例如 00:15:00 表示最后 15 分钟；可能消耗游戏货币。",
    "strategy_frog": "决定下注哪一方的策略，外部推荐依赖对应服务；任何策略都不能保证猜中。",
    "quiz_cnt": "本次进行的答题轮数，建议先用 1 轮测试。",
    "quiz_per_round": "每轮最多回答的题数，按活动实际题量设置。",
    "reset_task_datetime_enable": "登录重启流程中重置其他任务的运行时间；会影响后续调度，通常保持关闭。",
    "reset_task_datetime": "重置开关开启时使用，格式例如 2026-11-14T07:00:00；通常保留默认并关闭重置开关。",
    "character": "需要切换到的游戏角色名称；留空沿用当前角色，与外部的账号记录名不同。",
    "home_client_clear": "允许处理进入庭院时出现的客户端缓存清理提示。",
    "package_name": "游戏安卓包名。安装多个渠道客户端时选对应包名；auto 尝试自动识别。",
    "notify_enable": "允许任务发送消息通知；需要在通知配置中填写可用的推送服务。",
    "notify_config": "推送服务的 YAML 配置；冒号后留空格。新手可保留 provider: null 并关闭通知。",
    "screenshot_interval": "普通流程两次截图之间的最短间隔，单位秒；值越大检查越慢，建议保留默认。",
    "combat_screenshot_interval": "战斗中两次截图之间的最短间隔，单位秒；值越大响应越慢。",
    "schedule_rule": "固定顺序：按内置任务顺序；先到期：按下次时间；优先级：数字越小越先执行。",
    "goryou_class": "选择要刷的御灵类型；随机按当天可用类型选择，当前流程挑战第三层。",
    "scrolls_enable": "探索期间定期检查追忆绘卷；检查频率由间隔和小怪数量共同决定。",
    "scrolls_threshold": "探索挑战达到此小怪数量后触发绘卷检查；同时受检查间隔限制。",
    "min_run_interval": "两次结界收取或寄养之间的最小间隔，格式：天 时:分:秒；00 00:00:00 不额外等待。",
    "next_exploration_time": "绘卷流程结束后安排下一次探索的时刻，格式：时:分:秒，例如 07:00:00。",
    "auto_contribute_memoryscrolls": "将持有的绘卷碎片捐献到所选绘卷；会消耗碎片，请先确认目标绘卷。",
    "next_ryoutoppa_time": "安排下一天寮突破的运行时刻，格式：时:分:秒，例如 07:00:00。",
    "kitty_attempts": "本次猫咪商店流程的尝试次数，建议先用 1 次测试。",
    "kitty_quit_when_finished": "达到本次完成条件后退出猫咪商店流程。",
    "limit_daily_training": "本次日常训练的挑战次数上限，会受可用活动资源限制。",
    "limit_cultivation_drills": "本次修行合训要挑战的鬼王数量上限，会受可用活动资源限制。",
    "md_use_strategy": "按下方 JSON 策略列表选择超鬼王阵容；未配置策略时保持关闭。",
    "share_collect": "执行每周式神图鉴分享并领取可用奖励。",
    "share_area_boss": "执行每周地域鬼王分享；需要已有可分享的战绩。",
    "share_secret": "执行每周秘闻分享；建议先完成本周秘闻挑战。",
    "CombatTime_enable": "根据下方设置的战斗秒数决定切换目标的时机；需按阵容伤害调整。",
    "switch_enabled": "斗技前切换到下方选择的阴阳师；关闭则沿用游戏当前阴阳师。",
    "switch_onmyoji": "选择斗技使用的阴阳师；只有开启切换开关时才会切换。",
    "celeb_battle": "允许继续进行名士阶段战斗；需要阵容和第五手设置适合名士规则。",
    "friend_invitation": "收到好友组队或协作邀请时，按所选规则接受、拒绝或忽略；任务运行中也可能处理邀请。",
    "day_1": "选择每周第一次寮宴会的星期，配合第一次时间；应早于第二次宴会。",
    "day_2": "选择每周第二次寮宴会的星期，配合第二次时间。",
}

NODE_HELP = {
    "task": "选择这个节点要执行的完整游戏任务。",
    "mode": "执行任务会操作游戏；只读检查只检查画面和环境，不发送操作。",
    "account": "仅用于区分运行记录，例如“大号”；不会自动登录或切换游戏账号。",
    "max_seconds": "整项任务及关联流程共用的执行时限，单位秒；与刷本时长先到者停止。",
    "max_clicks": "最多允许的输入次数，包含点击、滑动等；一次战斗通常需要多次输入。",
    "force": "未到下次运行时间也再次执行；连续重刷时可开启。",
    "follow": "允许继续执行本任务请求的后续任务，例如刷完御魂后检查真蛇；仍共用总时限和输入上限。",
    "related": "在这里预设后续任务的参数。只有任务实际触发且允许关联流程时才执行，选择不会单独启动它。",
}


@lru_cache(maxsize=1)
def _original_help():
    path = resource_root() / "onmyoji_pack" / "runtime" / "module" / "config" / "i18n" / "zh_CN.xml"
    root = ET.parse(path)
    return {message.findtext("source"): message.findtext("translation", "").strip()
            for context in root.findall("context") if context.findtext("name") == "Args"
            for message in context.findall("message")}


def field_help(path, definition, *, context=""):
    """Explain a field without changing its saved value or upstream schema."""
    key, group = path[-1], path[0]
    kind = definition.get("type")
    title = field_label(key)
    if group == "scheduler":
        return SCHEDULER_HELP[key]
    if context == "script":
        if group == "device" and key != "package_name":
            return "当前由页面或窗口任务中选定的 MuMu 实例控制，此项保留兼容配置，不会切换设备或操作驱动。"
        if group == "desktop":
            return "当前任务通过 MuMu 运行，暂不支持原生桌面客户端；请关闭此组的启用开关，其他项保留默认。"
        if group == "anti_ban":
            return "原脚本宿主的休息策略，当前未接管自动调度；此项保留默认，不会自动暂停 VisionFlow。"
        if group == "optimization" and key not in {
                "screenshot_interval", "combat_screenshot_interval", "schedule_rule"}:
            return "原脚本宿主的队列或模拟器管理选项，当前未接管；此项保留默认，不控制 VisionFlow 队列。"
        if group == "error" and key not in {"notify_enable", "notify_config"}:
            return "保留原脚本异常处理配置。当前执行失败会停止任务，记录由 VisionFlow 自动保存；新手保留默认。"
    if group == "team_flow":
        return "原脚本队伍通信配置；当前未接管独立通信宿主，普通组队无需填写，请保留默认。"
    if group == "costume_config":
        return f"选择游戏当前实际使用的{title}，用于匹配画面；此项不会替你购买或更换游戏皮肤。"
    if key in {"hya_screenshot_method", "hya_control_method"}:
        return "保留百鬼兼容设置；实际截图和输入仍经过当前所选 MuMu 实例，不会切换到其他窗口。"
    if key == "enable":
        if group.startswith("switch_soul") or group == "switch_soul":
            return "勾选后才会切换御魂预设；请先在游戏中保存预设，并填好下方编号或名称。"
        return f"勾选后执行“{field_label(group)}”中的已选操作；关闭则跳过这一组。"
    if key == "user_status" and context == "EvoZone":
        return FIELD_HELP[key] + "觉醒野队暂未实现，请选单人、队长或队员。"
    if key == "soul_buff_enable" and context == "EvoZone":
        return "刷觉醒前在庭院开启觉醒材料加成，会消耗游戏内加成时间。"
    if key in FIELD_HELP:
        return FIELD_HELP[key]
    if group == "best_demon_boss_config" and kind == "boolean":
        return f"勾选后允许{title}；需活动已开放且当前阵容能应对对应首领。"
    if group in {"demon_battle_config", "best_demon_battle_config"} and kind == "boolean":
        return f"进入对应首领战斗时{title}，需提前配置游戏中的阵容预设。"
    if kind == "time":
        return f"设置{title}，格式：时:分:秒，例如 18:30:00 表示傍晚六点半；需与游戏内活动安排一致。"
    if key.startswith("buff_") or key in {"exp_50_buff_enable_help", "exp_100_buff_enable_help"}:
        return f"勾选后{title}，会消耗游戏内对应加成时间；关闭则不主动开启。"
    if key in {"group_name", "team_name"} or "group_team_name" in key:
        return "填写游戏中保存的分组名,队伍名，中间使用英文逗号；仅按名称切换时生效。"
    if (key.endswith("_switch") or "group_team" in key or
            key.startswith(("demon_", "best_demon_")) and kind == "string"):
        return "填写御魂预设的分组,队伍，例如 1,2。分组 1 至 7、队伍 1 至 4，使用英文逗号；先开启对应换御魂选项。"
    if key.startswith("share_friend_"):
        return "填写要分享给的好友完整游戏昵称，通过画面文字查找；留空不分享给这一位。"
    if "green_mark" in key:
        return "选择要标记的己方目标；仅该模式开启绿标后生效。按名称时填写完整式神名。"
    if "anti_detect" in key:
        return "战斗期间插入随机点击或滑动，可能干扰己方绿标；需要固定标记时建议关闭。"
    if key.startswith("hya_") and key[4:] in {"sp", "ssr", "sr", "r", "n", "g"}:
        return "此稀有度目标的撒豆权重，数值越高越优先；0 表示不主动选择该类，通常保留默认。"
    if "green" in key and kind == "boolean":
        return "在此模式下标记己方式神作为辅助技能的优先目标；配合对应的绿标位置设置。"
    if "preset" in key and kind == "boolean":
        return "在此模式的战斗准备阶段选择已保存的游戏阵容预设；先在游戏里配置队伍。"
    if "enable_switch" in key and kind == "boolean":
        return ("按游戏中保存的分组和队伍名称切换御魂，配合对应名称填写项使用。" if "name" in key else
                "此模式开始前切换御魂预设；先配置对应的分组、队伍编号或名称。")
    if context == "RichMan" and kind in {"boolean", "integer"}:
        return (f"勾选后购买或兑换{title}，会消耗此商店的货币或道具。" if kind == "boolean" else
                f"购买或兑换{title}的数量，0 表示不购买；会消耗此商店的货币或道具。")
    if context == "MysteryShop" and kind == "boolean" and group == "shop_config":
        return f"在神秘商店购买{title.removeprefix('购买')}，会消耗游戏货币；不需要时关闭。"
    if group == "delegation_config":
        return f"发现“{title}”委派时自动派遣；会消耗体力，需要有可派遣的式神。"
    if context == "GuildActivityMonitor" and group == "guild_activity":
        return f"检测到对应活动通知时请求{title.removeprefix('监控')}任务；还需允许执行关联流程。"
    if key in {"level_reward1", "level_reward2"}:
        return "此组等级奖励可选时优先领取所选资源；需已满足游戏内领取条件。"
    description = definition.get("description", "").strip()
    # Translation IDs must never leak into visible help.
    if re.search(r"[\u4e00-\u9fff]", description):
        explanation = description
    else:
        explanation = _original_help().get(description, "")
        if len(explanation) < 5 or explanation in {"同上", "必选项"}:
            explanation = ""
    if len(explanation) < 10:
        if kind == "boolean":
            explanation = f"勾选后执行“{title}”；关闭则跳过。"
        elif "enum" in definition:
            explanation = f"选择本次任务使用的{title}，按游戏中的实际设置选择。"
        elif kind in {"integer", "number"}:
            explanation = f"设置{title}；不确定时保留默认值，先用少量任务验证。"
        else:
            explanation = f"填写{title}，需与游戏内名称或原有配置一致；不确定时保留默认。"
    if kind == "time_delta":
        explanation += " 格式：天 时:分:秒，例如 00 00:30:00 表示半小时。"
    elif kind == "date_time":
        explanation += " 格式例如 2026-11-14T18:00:00，不能留空。"
    elif kind == "array" or "anyOf" in definition:
        explanation += " 保留 JSON 格式和英文键名。"
    elif kind in {"integer", "number"}:
        bounds = []
        if "minimum" in definition:
            bounds.append(f"最小 {definition['minimum']}")
        if "maximum" in definition:
            bounds.append(f"最大 {definition['maximum']}")
        if bounds:
            explanation += " " + "，".join(bounds) + "。"
    return explanation
