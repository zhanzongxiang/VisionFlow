# SPDX-License-Identifier: GPL-3.0-only
"""Bounded adaptations of OAS Pets, DailyTrifles and TalismanPass.

Original authors: runhey and OAS contributors; see onmyoji_pack/NOTICE.md.
Modified 2026-11-14 for VisionFlow. Never imports the upstream runtime.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import sys
import time

import cv2
import numpy as np

from onmyoji_catalog import COMMIT, validate_limits, validate_options
from visual_rules import ResolutionMapping


class Cancelled(RuntimeError):
    pass


class TaskTimeout(RuntimeError):
    pass


class RecognitionError(RuntimeError):
    pass


def pack_root():
    from onmyoji_environment import resource_root
    root = resource_root()
    return root / "onmyoji_pack"


def read_image(path):
    frame = cv2.imdecode(np.frombuffer(Path(path).read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError(f"无法解析图片：{path}")
    return frame


def normalize_frame(frame):
    height, width = frame.shape[:2]
    if width < 640 or height < 360 or abs(width / height - 16 / 9) > .025:
        raise RecognitionError("首批任务需要横屏 16:9 游戏画面，至少 640×360；请调整模拟器分辨率")
    mapping = ResolutionMapping.for_frame(frame, {
        "reference_size": [1280, 720], "scale_mode": "stretch",
    })
    if (width, height) != (1280, 720):
        frame = cv2.resize(frame, (1280, 720), interpolation=cv2.INTER_AREA
                           if width >= 1280 else cv2.INTER_CUBIC)
    return frame, mapping


@dataclass
class Snapshot:
    image: object
    id: int
    geometry: tuple
    captured: float
    evidence: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Hit:
    rule: str
    score: float
    point: tuple[int, int]
    rect: tuple[int, int, int, int]
    pixel: float = 1.0


class RuleBook:
    def __init__(self, root=None):
        self.root = Path(root or pack_root())
        manifest_bytes = (self.root / "manifest.json").read_bytes()
        self.manifest = json.loads(manifest_bytes)
        if self.manifest["commit"] != COMMIT or self.manifest["schema"] != 1:
            raise ValueError("任务包版本不匹配")
        self.fingerprint = hashlib.sha256(manifest_bytes).hexdigest()
        self.rules = self.manifest["rules"]
        self.templates = {}
        # Validate source and template integrity before any device input.
        for relative, hashes in self.manifest["files"].items():
            payload = (self.root / "upstream" / relative).read_bytes()
            if hashlib.sha256(payload).hexdigest() != hashes["sha256"]:
                raise ValueError(f"任务包文件校验失败：{relative}")
        for name, rule in self.rules.items():
            if rule["kind"] != "RuleImage":
                continue
            if rule["method"] != "Template matching":
                raise ValueError(f"尚不支持的匹配算法：{name}")
            image = read_image(self.root / "upstream" / rule["file"])
            if np.all(np.std(image.reshape(-1, 3), axis=0) == 0):
                raise ValueError(f"模板没有有效特征：{name}")
            self.templates[name] = image

    def find(self, shot: Snapshot, name: str, *, multiscale=False):
        key = (name, multiscale)
        if key in shot.evidence:
            return shot.evidence[key]
        rule = self.rules[name]
        template = self.templates[name]
        x, y, width, height = rule["roi_back"]
        left, top = max(0, x - 2), max(0, y - 2)
        right, bottom = min(1280, x + width + 2), min(720, y + height + 2)
        crop = shot.image[top:bottom, left:right]
        best = None
        scales = np.linspace(.8, 1.1, 7) if multiscale else [1.0]
        best_score = -1.0
        for scale in scales:
            candidate = template if scale == 1 else cv2.resize(
                template, None, fx=float(scale), fy=float(scale), interpolation=cv2.INTER_CUBIC
            )
            th, tw = candidate.shape[:2]
            if tw > crop.shape[1] or th > crop.shape[0]:
                continue
            scores = cv2.matchTemplate(crop, candidate, cv2.TM_CCOEFF_NORMED)
            scores = np.nan_to_num(scores, nan=-1, posinf=-1, neginf=-1)
            _, score, _, location = cv2.minMaxLoc(scores)
            if score > best_score:
                best_score = score
                lx, ly = left + location[0], top + location[1]
                patch = shot.image[ly:ly + th, lx:lx + tw]
                pixel = 1.0 - float(np.mean(np.abs(
                    patch.astype(np.float32) - candidate.astype(np.float32)
                ))) / 255.0
                best = Hit(name, float(score), (lx + tw // 2, ly + th // 2),
                           (lx, ly, tw, th), pixel)
        hit = best if best is not None and best.score >= rule["threshold"] else None
        # Correlation alone still matches a courtyard behind a dark modal.
        if name == "I_CHECK_MAIN" and hit is not None and hit.pixel < .85:
            hit = None
        shot.evidence[key] = hit
        return hit

    def observe(self, shot):
        groups = {
            "庭院": ("I_CHECK_MAIN",), "宠物": ("I_PET_FEAST", "I_PET_CLAW"),
            "宠物投喂": ("I_PET_FEED",), "好友": ("I_CHECK_FRIENDS",),
            "友情点": ("I_L_LOVE",), "吉闻": ("I_LUCK_TITLE",),
            "花合战": ("I_CHECK_DAILY", "I_TP_GOTO", "I_TP_EXP"),
            "商店": ("I_CHECK_MALL", "I_CHECK_MALL_PURPLE", "I_CHECK_MALL_RECOMMEND"),
            "礼包屋": ("I_GIFT_RECOMMEND", "I_GIFT_SIGN"),
            "奖励": ("I_UI_REWARD",),
            "网络异常": ("I_NETWORK_ABNORMAL", "I_NETWORK_ERROR"),
        }
        found = {}
        for page, names in groups.items():
            hits = [hit for name in names if (hit := self.find(shot, name))]
            if hits:
                found[page] = [{"rule": h.rule, "score": h.score, "pixel": h.pixel,
                                "rect": h.rect} for h in hits]
        return found


class LocalOCR:
    def __init__(self):
        self.engine = None

    def read(self, image, roi):
        if self.engine is None:
            from rapidocr_onnxruntime import RapidOCR
            self.engine = RapidOCR()
        x, y, w, h = roi
        result, _ = self.engine(image[y:y + h, x:x + w])
        items = [item for item in result or [] if float(item[2]) >= .85]
        return items


class TaskEngine:
    def __init__(self, backend, rules, *, check=lambda: None, sleep=time.sleep,
                 clock=time.monotonic, notify=lambda *_: None, ocr=None,
                 max_seconds=180, max_clicks=80):
        validate_limits(max_seconds, max_clicks)
        self.backend, self.rules, self.check_cancel = backend, rules, check
        self.sleep_impl, self.clock, self.notify = sleep, clock, notify
        self.ocr = ocr or LocalOCR()
        self.deadline = clock() + max_seconds
        self.max_clicks, self.clicks = max_clicks, 0
        self.last = None
        self.details = {}
        self.receipts = 0

    def check(self):
        self.check_cancel()
        if self.clock() >= self.deadline:
            raise TaskTimeout("任务超过总时限")

    def pause(self, seconds=.25):
        end = self.clock() + seconds
        while self.clock() < end:
            self.check()
            self.sleep_impl(min(.05, max(0, end - self.clock())))
        self.check()

    def capture(self):
        self.check()
        shot = self.backend.capture()
        self.check()
        self.last = shot
        for name in ("I_NETWORK_ABNORMAL", "I_NETWORK_ERROR"):
            if self.rules.find(shot, name):
                raise RecognitionError("检测到网络异常，请处理后重试")
        return shot

    def hit(self, shot, name, **kwargs):
        return self.rules.find(shot, name, **kwargs)

    def click(self, shot, name, *, point=None, point_factory=None, multiscale=False):
        if not self.hit(shot, name, multiscale=multiscale):
            return False
        # Re-observe every target; never act on a coordinate cached by a rule.
        fresh = self.capture()
        if fresh.geometry != shot.geometry:
            raise RecognitionError("截图尺寸或窗口位置发生变化，已撤销旧坐标")
        target = self.hit(fresh, name, multiscale=multiscale)
        if target is None:
            return False
        self.check()
        if self.clicks >= self.max_clicks:
            raise TaskTimeout("达到点击次数上限")
        location = tuple(point_factory(fresh) if point_factory else point or target.point)
        self.check()
        self.notify("before_action", {"rule": name, "score": target.score,
                                     "pixel": target.pixel,
                                     "point": location, "frame_id": fresh.id})
        self.check()
        self.backend.click(fresh, location, name)
        self.clicks += 1
        self.notify("action", {"rule": name, "point": location, "clicks": self.clicks})
        self.pause(.5)
        return True

    def until(self, targets, actions=(), *, seconds=18, description="等待页面", stable=1):
        end, confirmed = self.clock() + seconds, 0
        while self.clock() < end:
            shot = self.capture()
            if any(self.hit(shot, name) for name in targets):
                confirmed += 1
                if confirmed >= stable:
                    return shot
                self.pause()
                continue
            confirmed = 0
            if not any(self.click(shot, name) for name in actions):
                self.pause()
        raise TaskTimeout(description + "超时")

    def main(self):
        # Only recognised exits from the first batch are supported.
        return self.until(
            ("I_CHECK_MAIN",),
            ("I_PET_EXIT", "I_UI_BACK_RED", "I_BACK_DAILY", "I_UI_BACK_YELLOW",
             "I_UI_BACK_CIRCLE"), description="返回庭院", stable=2,
        )

    def goto(self, page):
        targets, entry = {
            "friends": (("I_CHECK_FRIENDS", "I_L_LOVE"), "I_MAIN_GOTO_FRIENDS"),
            "daily": (("I_CHECK_DAILY",), "I_MAIN_GOTO_DAILY"),
            "mall": (("I_CHECK_MALL", "I_CHECK_MALL_PURPLE", "I_CHECK_MALL_RECOMMEND"),
                     "I_MAIN_GOTO_MALL"),
        }[page]
        self.main()
        end = self.clock() + 20
        while self.clock() < end:
            shot = self.capture()
            if any(self.hit(shot, name) for name in targets):
                return shot
            if self.hit(shot, "I_CHECK_MAIN"):
                if self.click(shot, entry):
                    continue
                # Recognised courtyard + recognised scroll affordance only.
                if self.click(shot, "I_MAIN_SCROLL_CLOSE"):
                    continue
            self.pause()
        raise TaskTimeout("从庭院进入目标页面超时")

    def dismiss_reward(self):
        # Outside the reward selection/content region, matching upstream C_UI_REWARD.
        self.until(("I_UI_REWARD",), seconds=2, description="确认奖励")
        end = self.clock() + 10
        absent = 0
        while self.clock() < end:
            shot = self.capture()
            if self.hit(shot, "I_UI_REWARD"):
                absent = 0
                self.click(shot, "I_UI_REWARD", point=(1023, 344))
            else:
                absent += 1
                if absent >= 2:
                    self.receipts += 1
                    return
                self.pause()
        raise TaskTimeout("奖励弹窗未消失")

    def claim(self, button, contexts, *, seconds=10):
        """An absent claim is no_reward only on a recognised stable page."""
        shot = self.capture()
        if self.hit(shot, "I_UI_REWARD"):
            self.dismiss_reward()
            return True
        if not self.hit(shot, button):
            if not any(self.hit(shot, name) for name in contexts):
                raise RecognitionError("未识别到领取页面，不能判定已经领取")
            self.pause(.5)
            shot = self.capture()
            if not self.hit(shot, button):
                if not any(self.hit(shot, name) for name in contexts):
                    raise RecognitionError("领取页面发生变化")
                return False
        if not self.click(shot, button):
            raise RecognitionError("领取按钮在操作前消失")
        self.until(("I_UI_REWARD",), seconds=seconds, description="领取后等待奖励")
        self.dismiss_reward()
        return True

    def pets(self, options):
        self.main()
        self.until(("I_PET_FEAST",), ("I_PET_HOUSE", "I_PET_CLAW"),
                   description="进入宠物小屋")
        result = False
        if options["pets_feast"]:
            shot = self.until(("I_PET_FEED",), ("I_PET_FEAST",), description="打开投喂")
            items = self.ocr.read(shot.image, self.rules.rules["O_PET_FEED_AP"]["roi"])
            self.check()
            digits = [str(item[1]).strip() for item in items]
            if len(digits) != 1 or not re.fullmatch(r"\d{1,6}", digits[0]):
                raise RecognitionError("投喂体力数字识别不确定，已停止")
            if int(digits[0]) > 0:
                if not self.click(shot, "I_PET_FEED"):
                    raise RecognitionError("投喂按钮发生变化")
                self.until(("I_PET_SKIP",), seconds=10, description="等待投喂动画")
                # Upstream waits for the animation; it does not click Skip.
                end = self.clock() + 25
                while self.clock() < end:
                    shot = self.capture()
                    if not self.hit(shot, "I_PET_SKIP") and self.hit(shot, "I_PET_FEAST"):
                        result = True
                        break
                    self.pause()
                else:
                    raise TaskTimeout("投喂动画结束后没有确认宠物页面")
        self.details["pets_feast"] = "success" if result else "no_reward"
        self.main()
        return result

    def friend_love(self):
        self.goto("friends")
        self.until(("I_L_LOVE",), ("I_FRIENDSHIP_UP", "I_L_FRIENDS", "I_FRIEND_TAB"),
                   description="打开友情点")
        result = self.claim("I_L_COLLECT", ("I_L_LOVE",))
        self.main()
        return result

    def luck_msg(self):
        self.goto("friends")
        end = self.clock() + 15
        while self.clock() < end:
            shot = self.capture()
            if self.hit(shot, "I_LUCK_TITLE"):
                break
            if self.click(shot, "I_FRIENDSHIP_UP"):
                continue
            items = self.ocr.read(shot.image, self.rules.rules["O_LUCK_MSG"]["roi"])
            self.check()
            hits = [item for item in items if "吉闻" in str(item[1])]
            if len(hits) == 1:
                # OCR is a page transition only, and requires a recognised friends page.
                if not self.hit(shot, "I_CHECK_FRIENDS"):
                    raise RecognitionError("吉闻文字没有好友页面佐证")
                def text_point(fresh):
                    roi = self.rules.rules["O_LUCK_MSG"]["roi"]
                    again = [item for item in self.ocr.read(fresh.image, roi)
                             if "吉闻" in str(item[1])]
                    if len(again) != 1:
                        raise RecognitionError("吉闻文字在操作前发生变化")
                    points = again[0][0]
                    return (roi[0] + round(sum(p[0] for p in points) / len(points)),
                            roi[1] + round(sum(p[1] for p in points) / len(points)))
                self.click(shot, "I_CHECK_FRIENDS", point_factory=text_point)
            else:
                self.pause()
        else:
            raise TaskTimeout("进入吉闻超时")
        result, end, idle = False, self.clock() + 15, self.clock() + 2
        clicked = set()
        while self.clock() < end:
            shot = self.capture()
            if self.hit(shot, "I_UI_REWARD"):
                self.dismiss_reward()
                result = True
                break
            acted = False
            for name in ("I_CLICK_BLESS", "I_ONE_CLICK_BLESS"):
                if name not in clicked and self.click(shot, name):
                    clicked.add(name)
                    idle, acted = self.clock() + 6, True
                    break
            if acted:
                continue
            if self.clock() >= idle:
                if clicked:
                    raise TaskTimeout("祝福后等待奖励超时")
                break
            if not self.hit(shot, "I_LUCK_TITLE"):
                raise RecognitionError("吉闻页面未确认")
            self.pause()
        self.main()
        return result

    def store_sign(self):
        self.goto("mall")
        self.until(("I_ROOM_GIFT", "I_GIFT_RECOMMEND", "I_GIFT_SIGN"),
                   ("I_AD_CLOSE_RED", "I_UI_BACK_YELLOW"),
                   description="确认商店主页面")
        self.until(("I_GIFT_RECOMMEND", "I_GIFT_SIGN"),
                   ("I_ROOM_GIFT",),
                   description="进入礼包屋")
        for _ in range(4):
            shot = self.capture()
            if self.hit(shot, "I_GIFT_SIGN"):
                break
            if not self.click(shot, "I_GIFT_RECOMMEND"):
                break
        result = self.claim("I_GIFT_SIGN", ("I_GIFT_RECOMMEND",), seconds=12)
        self.main()
        return result

    def daily(self, options):
        any_reward = False
        if not any(options.values()):
            raise ValueError("请至少选择一项每日琐事")
        for key, method in (("friend_love", self.friend_love), ("luck_msg", self.luck_msg),
                            ("store_sign", self.store_sign)):
            if options[key]:
                self.notify("step", {"message": key})
                result = method()
                self.details[key] = "success" if result else "no_reward"
                any_reward |= result
        return any_reward

    def talisman(self, options):
        self.goto("daily")
        shot = self.capture()
        if self.hit(shot, "I_TP_TASK_TAB"):
            self.click(shot, "I_TP_TASK_TAB")
        self.until(("I_TP_GOTO", "I_TP_EXP"), seconds=10, description="确认花合战任务页")
        result = self.claim("I_TP_GET_ALL", ("I_TP_GOTO", "I_TP_EXP"))
        self.details["task_reward"] = "success" if result else "no_reward"
        shot = self.capture()
        level_result = False
        if self.hit(shot, "I_RED_POINT_LEVEL"):
            self.click(shot, "I_RED_POINT_LEVEL")
            self.until(("I_TP_GET_ALL",), seconds=10, description="打开等级奖励")
            level = {"ONE": "I_TP_LEVEL_1", "TWO": "I_TP_LEVEL_2", "THREE": "I_TP_LEVEL_3"}[
                options["level_reward"]]
            end, idle, pending = self.clock() + 45, self.clock() + 2, False
            while self.clock() < end:
                shot = self.capture()
                if self.hit(shot, "I_UI_REWARD"):
                    self.dismiss_reward()
                    level_result, pending = True, False
                    idle = self.clock() + 2
                    continue
                if self.click(shot, level) or self.click(shot, "I_OVERFLOW_CONFIRME"):
                    pending, idle = True, self.clock() + 6
                    continue
                if not pending and self.click(shot, "I_TP_GET_ALL"):
                    pending, idle = True, self.clock() + 6
                    continue
                if self.clock() >= idle:
                    if pending:
                        raise TaskTimeout("等级奖励点击后未确认奖励")
                    if self.hit(shot, "I_CHECK_DAILY") or self.hit(shot, "I_TP_GET_ALL"):
                        break
                    raise RecognitionError("等级奖励最终页面不明确")
                self.pause()
            else:
                raise TaskTimeout("等级奖励处理超过时限")
        self.details["level_reward"] = "success" if level_result else "no_reward"
        self.main()
        soul_result = False
        if options["harvest_soul"]:
            idle, end = self.clock() + 5, self.clock() + 40
            while self.clock() < end:
                shot = self.capture()
                if self.hit(shot, "I_TP_SOUL_1", multiscale=True):
                    self.click(shot, "I_TP_SOUL_1", multiscale=True)
                    self.until(("I_TP_SOUL_2",), seconds=10, description="确认自选御魂")
                    self.until(("I_TP_SOUL_3",), ("I_TP_SOUL_2",),
                               description="确认御魂结果")
                    shot = self.capture()
                    self.click(shot, "I_TP_SOUL_3")
                    self.main()
                    soul_result = True
                    idle = self.clock() + 5
                    continue
                if self.clock() >= idle:
                    if not self.hit(shot, "I_CHECK_MAIN"):
                        raise RecognitionError("御魂领取后未回到庭院")
                    break
                self.pause()
            else:
                raise TaskTimeout("收取御魂超过时限")
            self.details["harvest_soul"] = "success" if soul_result else "no_reward"
        return result or level_result or soul_result

    def run(self, task, options, *, preview=False):
        try:
            options = validate_options(task, options)
            if preview:
                pages = self.rules.observe(self.capture())
                self.check()
                return {"status": "preview", "pages": pages, "clicks": 0,
                        "fingerprint": self.rules.fingerprint,
                        "message": "、".join(pages) or "未知画面"}
            # All execution starts from a positively identified courtyard.
            initial = self.until(("I_CHECK_MAIN",), seconds=3, description="确认初始庭院", stable=2)
            if set(self.rules.observe(initial)) != {"庭院"}:
                raise RecognitionError("初始画面存在遮挡或页面识别冲突，请重新检查")
            reward = {"Pets": self.pets, "DailyTrifles": self.daily,
                      "TalismanPass": self.talisman}[task](options)
            self.check()
            status, message = ("success", "已确认流程完成并返回庭院") if reward else (
                "no_reward", "已确认页面，当前没有可领取奖励")
        except Cancelled as exc:
            status, message = "cancelled", str(exc) or "已停止"
        except TaskTimeout as exc:
            status, message = "timeout", str(exc)
        except Exception as exc:
            status, message = "failed", str(exc)
        return {"status": status, "message": message, "clicks": self.clicks,
                "details": dict(self.details), "receipts": self.receipts}
