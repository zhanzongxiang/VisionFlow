"""Pixel-coordinate regions and RGB patterns shared by tools and runtime."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Callable

import cv2
import numpy as np


MAX_COLOR_POINTS = 64
SCALE_MODES = (
    ("none", "原始像素"),
    ("fit", "等比居中"),
    ("stretch", "拉伸适配"),
)


def _integer(value) -> int:
    if isinstance(value, bool):
        raise ValueError("坐标和颜色必须是整数")
    try:
        number = int(value)
        if float(value) != number:
            raise ValueError
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("坐标和颜色必须是整数") from exc
    return number


def validate_region(value) -> list[int]:
    if value is None or value == []:
        return []
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError("搜索范围必须为 [x, y, 宽, 高]")
    x, y, width, height = [_integer(item) for item in value]
    if x < 0 or y < 0 or width <= 0 or height <= 0:
        raise ValueError("搜索范围的起点不能为负数，宽高必须大于零")
    return [x, y, width, height]


def frame_region(frame, value=None) -> tuple[int, int, int, int]:
    height, width = frame.shape[:2]
    region = validate_region(value)
    if not region:
        return 0, 0, width, height
    x, y, region_width, region_height = region
    if x + region_width > width or y + region_height > height:
        raise ValueError("搜索范围超出当前截图，请重新框选")
    return x, y, region_width, region_height


def validate_resolution(reference_size=None, scale_mode="none") -> tuple[list[int], str]:
    if not isinstance(scale_mode, str) or scale_mode not in {item[0] for item in SCALE_MODES}:
        raise ValueError("缩放适配方式无效")
    if reference_size is None or reference_size == []:
        if scale_mode != "none":
            raise ValueError("启用缩放适配前必须设置基准分辨率")
        return [], scale_mode
    if not isinstance(reference_size, (list, tuple)) or len(reference_size) != 2:
        raise ValueError("基准分辨率必须为 [宽, 高]")
    size = [_integer(item) for item in reference_size]
    if any(not 1 <= item <= 100000 for item in size):
        raise ValueError("基准分辨率宽高必须在 1 到 100000 之间")
    return size, scale_mode


def resize_image(cv2_module, image, size):
    if size[0] <= 0 or size[1] <= 0:
        raise ValueError("适配图像尺寸必须大于零")
    if size[0] * size[1] > 64_000_000:
        raise ValueError("适配后的图像过大，请检查基准分辨率")
    if size == (image.shape[1], image.shape[0]):
        return image
    shrinking = size[0] <= image.shape[1] and size[1] <= image.shape[0]
    interpolation = cv2_module.INTER_AREA if shrinking else cv2_module.INTER_CUBIC
    return cv2_module.resize(image, size, interpolation=interpolation)


@dataclass(frozen=True)
class ResolutionMapping:
    """Map reference pixels into the current screenshot, never screen coordinates."""

    reference_size: tuple[int, int]
    frame_size: tuple[int, int]
    content_rect: tuple[int, int, int, int]
    mode: str = "none"

    @classmethod
    def for_frame(cls, frame, step: dict):
        reference, mode = validate_resolution(step.get("reference_size"), step.get("scale_mode", "none"))
        height, width = frame.shape[:2]
        if width <= 0 or height <= 0:
            raise ValueError("截图尺寸无效")
        if mode == "none":
            return cls((width, height), (width, height), (0, 0, width, height))
        base_width, base_height = reference
        if mode == "fit":
            scale = min(width / base_width, height / base_height)
            content_width = max(1, min(width, round(base_width * scale)))
            content_height = max(1, min(height, round(base_height * scale)))
            content = (
                (width - content_width) // 2, (height - content_height) // 2,
                content_width, content_height,
            )
        else:
            content = (0, 0, width, height)
        return cls(tuple(reference), (width, height), content, mode)

    @property
    def scales(self) -> tuple[float, float]:
        return (
            self.content_rect[2] / self.reference_size[0],
            self.content_rect[3] / self.reference_size[1],
        )

    def offset(self, dx, dy) -> tuple[int, int]:
        sx, sy = self.scales
        return round(dx * sx), round(dy * sy)

    def point(self, x, y) -> tuple[int, int]:
        dx, dy = self.offset(x, y)
        return self.content_rect[0] + dx, self.content_rect[1] + dy

    def inverse_point(self, x, y) -> tuple[int, int]:
        left, top, width, height = self.content_rect
        if not (left <= x < left + width and top <= y < top + height):
            raise ValueError("选点位于适配内容区域之外")
        sx, sy = self.scales
        return (
            min(self.reference_size[0] - 1, round((x - left) / sx)),
            min(self.reference_size[1] - 1, round((y - top) / sy)),
        )

    def region(self, value=None) -> list[int]:
        region = validate_region(value)
        if not region:
            return [] if self.mode == "none" else list(self.content_rect)
        x, y, width, height = region
        if x + width > self.reference_size[0] or y + height > self.reference_size[1]:
            target = "当前截图" if self.mode == "none" else "基准分辨率"
            raise ValueError(f"搜索范围超出{target}，请重新框选")
        if self.mode == "none":
            return region
        left, top, content_width, content_height = self.content_rect
        sx, sy = self.scales
        start_x, start_y = math.floor(x * sx), math.floor(y * sy)
        end_x = min(content_width, math.ceil((x + width) * sx))
        end_y = min(content_height, math.ceil((y + height) * sy))
        return [left + start_x, top + start_y, end_x - start_x, end_y - start_y]

    def inverse_region(self, value) -> list[int]:
        x, y, width, height = validate_region(value)
        left, top, content_width, content_height = self.content_rect
        if x < left or y < top or x + width > left + content_width or y + height > top + content_height:
            raise ValueError("选区超出适配内容区域，请避开留边")
        sx, sy = self.scales
        start_x, start_y = math.floor((x - left) / sx), math.floor((y - top) / sy)
        end_x = min(self.reference_size[0], math.ceil((x + width - left) / sx))
        end_y = min(self.reference_size[1], math.ceil((y + height - top) / sy))
        return [start_x, start_y, end_x - start_x, end_y - start_y]

    def template(self, cv2_module, template):
        if self.mode == "none":
            return template
        height, width = template.shape[:2]
        if width > self.reference_size[0] or height > self.reference_size[1]:
            raise ValueError("模板尺寸超出基准分辨率，请检查素材和基准尺寸")
        sx, sy = self.scales
        size = (max(1, round(width * sx)), max(1, round(height * sy)))
        return resize_image(cv2_module, template, size)

    def color_points(self, points) -> list[dict]:
        points = validate_color_points(points)
        mapped = []
        used = set()
        for point in points:
            dx, dy = self.offset(point["dx"], point["dy"])
            if (dx, dy) in used:
                raise ValueError("缩放后颜色点重叠，请减少过近的颜色点")
            used.add((dx, dy))
            mapped.append({"dx": dx, "dy": dy, "rgb": list(point["rgb"])})
        return validate_color_points(mapped)

    def summary(self) -> str:
        if self.mode == "none":
            return "原始像素"
        sx, sy = self.scales
        return (
            f"基准 {self.reference_size[0]}x{self.reference_size[1]} | "
            f"当前 {self.frame_size[0]}x{self.frame_size[1]}\n"
            f"缩放 X {sx:.3f} / Y {sy:.3f} | 留边 {self.content_rect[0]}, {self.content_rect[1]}"
        )


def validate_color_points(value, *, allow_empty: bool = False) -> list[dict]:
    if not isinstance(value, list) or len(value) > MAX_COLOR_POINTS:
        raise ValueError(f"颜色规则必须是最多 {MAX_COLOR_POINTS} 个点的数组")
    if not value and not allow_empty:
        raise ValueError("颜色规则至少需要一个点")
    points = []
    seen = set()
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("颜色点格式无效")
        rgb = item.get("rgb")
        if not isinstance(rgb, (list, tuple)) or len(rgb) != 3:
            raise ValueError("颜色必须是 RGB 三通道")
        rgb = [_integer(channel) for channel in rgb]
        if any(channel < 0 or channel > 255 for channel in rgb):
            raise ValueError("RGB 通道必须在 0 到 255 之间")
        dx, dy = _integer(item.get("dx", 0)), _integer(item.get("dy", 0))
        if abs(dx) > 100000 or abs(dy) > 100000:
            raise ValueError("颜色点偏移超出允许范围")
        if (dx, dy) in seen:
            raise ValueError("颜色规则不能包含重复坐标")
        seen.add((dx, dy))
        points.append({"dx": dx, "dy": dy, "rgb": rgb})
    if points and (points[0]["dx"] != 0 or points[0]["dy"] != 0):
        raise ValueError("第一个颜色点必须是偏移为 (0, 0) 的基准点")
    return points


@dataclass(frozen=True)
class ColorMatch:
    location: tuple[int, int] | None
    score: float = 0.0
    count: int = 0


def find_color_pattern(
    frame,
    points: list[dict],
    tolerance: int = 10,
    region=None,
    check_cancelled: Callable | None = None,
) -> ColorMatch:
    """Intersect OpenCV color masks over all valid anchor positions."""
    points = validate_color_points(points)
    tolerance = _integer(tolerance)
    if not 0 <= tolerance <= 255:
        raise ValueError("颜色容差必须在 0 到 255 之间")
    if frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] != 3 or not frame.size:
        raise ValueError("找色需要非空 BGR 图像")
    x, y, width, height = frame_region(frame, region)
    offsets_x = [point["dx"] for point in points]
    offsets_y = [point["dy"] for point in points]
    # Every feature point, not just the anchor, must lie inside the search region.
    left = x + max(0, -min(offsets_x))
    top = y + max(0, -min(offsets_y))
    right = x + width - max(0, max(offsets_x))
    bottom = y + height - max(0, max(offsets_y))
    if right <= left or bottom <= top:
        return ColorMatch(None)
    mask = np.full((bottom - top, right - left), 255, dtype=np.uint8)
    for point in points:
        if check_cancelled is not None:
            check_cancelled()
        dx, dy = point["dx"], point["dy"]
        bgr = np.array(point["rgb"][::-1], dtype=np.int16)
        low = np.clip(bgr - tolerance, 0, 255).astype(np.uint8)
        high = np.clip(bgr + tolerance, 0, 255).astype(np.uint8)
        patch = frame[top + dy:bottom + dy, left + dx:right + dx]
        cv2.bitwise_and(mask, cv2.inRange(patch, low, high), dst=mask)
        if not cv2.countNonZero(mask):
            return ColorMatch(None)
    count = cv2.countNonZero(mask)
    row, column = divmod(int(mask.argmax()), mask.shape[1])
    anchor = (left + column, top + row)
    maximum_error = 0
    for point in points:
        actual = frame[anchor[1] + point["dy"], anchor[0] + point["dx"]].astype(np.int16)
        expected = np.array(point["rgb"][::-1], dtype=np.int16)
        maximum_error = max(maximum_error, int(np.abs(actual - expected).max()))
    return ColorMatch(anchor, 1.0 - maximum_error / 255.0, count)


def match_in_region(cv2_module, frame, template, matcher, region=None):
    x, y, width, height = frame_region(frame, region)
    match = matcher(cv2_module, frame[y:y + height, x:x + width], template)
    return match._replace(location=(match.location[0] + x, match.location[1] + y))
