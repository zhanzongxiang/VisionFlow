"""Crop reviewed screenshot features into an independent game-entry profile."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import ScriptWorker
from game_entry import EntryMatcher, load_entry_profile
from image_color_tool import write_png
from visual_rules import validate_region


def build_profile(recipe_path: Path, images: Path, output: Path) -> Path:
    recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
    # Refuse to overwrite a previous profile or write into the source collection.
    output, images = output.resolve(), images.resolve()
    if output == images or images in output.parents:
        raise ValueError("输出目录不能放在原始图片目录内")
    if output.exists():
        raise ValueError("输出目录已存在，请指定新的空目录")
    prepared = []
    for state_index, state in enumerate(recipe["states"]):
        for index, target in enumerate(state["targets"]):
            source = (images / target["source"]).resolve()
            if source.parent != images:
                raise ValueError("source 必须为采集目录内的图片文件名")
            _cv2, frame = ScriptWorker._read_color_image(source)
            if [frame.shape[1], frame.shape[0]] != recipe["reference_size"]:
                raise ValueError("截图尺寸与配方基准分辨率不同")
            crop = validate_region(target["crop"])
            x, y, width, height = crop
            if x + width > frame.shape[1] or y + height > frame.shape[0]:
                raise ValueError("裁剪范围超出截图")
            filename = f"assets/state-{state_index}-{index}.png"
            prepared.append((filename, frame[y:y + height, x:x + width].copy()))
            target["image"] = filename
            target.pop("source")
            target.pop("crop")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="entry-profile-", dir=output.parent) as temporary:
        staging = Path(temporary).resolve()
        for filename, frame in prepared:
            write_png(staging / filename, frame)
        candidate = staging / "profile.json"
        candidate.write_text(json.dumps(recipe, ensure_ascii=False, indent=2), encoding="utf-8")
        EntryMatcher(load_entry_profile(candidate), ScriptWorker([], staging))
    output.mkdir(parents=True, exist_ok=False)
    for filename, frame in prepared:
        write_png(output / filename, frame)
    path = output / "profile.json"
    path.write_text(json.dumps(recipe, ensure_ascii=False, indent=2), encoding="utf-8")
    load_entry_profile(path)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recipe", type=Path)
    parser.add_argument("images", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        print(build_profile(args.recipe, args.images, args.output))
        return 0
    except (ValueError, KeyError, OSError) as exc:
        print(f"未生成配置: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
