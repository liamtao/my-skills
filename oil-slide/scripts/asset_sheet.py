#!/usr/bin/env python3
"""Prepare image-to-image asset sheet prompts and slice transparent PNGs."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

_GRID = {
    1: (1, 1, "1024x1024"),
    2: (2, 1, "1536x1024"),
    3: (3, 1, "1536x1024"),
    4: (2, 2, "1536x1024"),
    5: (3, 2, "1536x1024"),
    6: (3, 2, "1536x1024"),
}
_GRID_BY_RATIO = {
    "16:9": _GRID,
    "3:4": {
        1: (1, 1, "1104x1472"),
        2: (1, 2, "1104x1472"),
        3: (1, 3, "1104x1472"),
        4: (2, 2, "1104x1472"),
        5: (2, 3, "1104x1472"),
        6: (2, 3, "1104x1472"),
    },
    "9:16": {
        1: (1, 1, "864x1536"),
        2: (1, 2, "864x1536"),
        3: (1, 3, "864x1536"),
        4: (2, 2, "1104x1472"),
        5: (2, 3, "1104x1472"),
        6: (2, 3, "1104x1472"),
    },
    "1:1": {
        1: (1, 1, "1024x1024"),
        2: (2, 1, "1536x1024"),
        3: (3, 1, "1536x1024"),
        4: (2, 2, "1024x1024"),
        5: (3, 2, "1536x1024"),
        6: (3, 2, "1536x1024"),
    },
}
_SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_SOLID_RUN = re.compile(rb"\xff+")
_EDGE_MARGIN = 4


def _normalize_ratio(ratio: str | None) -> str:
    if not ratio:
        return "16:9"
    tok = str(ratio).strip().lower().replace("×", "x").replace("/", ":")
    aliases = {
        "1920x1080": "16:9",
        "1536x864": "16:9",
        "1536x1024": "16:9",
        "1080x1440": "3:4",
        "1104x1472": "3:4",
        "1080x1920": "9:16",
        "864x1536": "9:16",
        "1440x1440": "1:1",
        "1024x1024": "1:1",
    }
    tok = aliases.get(tok, tok)
    if tok not in _GRID_BY_RATIO:
        raise ValueError(f"Unsupported ratio: {ratio!r} (expected '16:9', '3:4', '9:16', or '1:1').")
    return tok


def grid_for(n: int, ratio: str | None = None) -> tuple[int, int, str]:
    table = _GRID_BY_RATIO[_normalize_ratio(ratio)]
    if n not in table:
        raise ValueError("Expected 1–6 items per asset sheet.")
    return table[n]


def _valid_grids_for(n: int) -> set[tuple[int, int]]:
    return {tbl[n][:2] for tbl in _GRID_BY_RATIO.values() if n in tbl}


def _validate_names(names: list[str]) -> None:
    if any(not isinstance(name, str) or not _SAFE_NAME.fullmatch(name) for name in names):
        raise ValueError("Names must start with an ASCII letter or digit and contain only letters, digits, underscores, or hyphens (up to 64 characters).")
    if len({name.lower() for name in names}) != len(names):
        raise ValueError("Item names must be unique, ignoring case.")


def build_prompt(items: list[dict[str, str]], cols: int, rows: int) -> str:
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ValueError("items must be a list of objects with name and description.")
    if (cols, rows) not in _valid_grids_for(len(items)):
        raise ValueError("Grid dimensions do not match the number of items.")
    _validate_names([item.get("name") for item in items])
    lines = [
        "图 1 是一页幻灯片设计稿，仅作物件参考。将下列物件重画成透明背景上的独立素材。",
        f"按从左到右、从上到下的顺序排成 {cols} 列 × {rows} 行的网格：",
    ]
    for index, item in enumerate(items):
        description = item.get("description")
        if not isinstance(description, str) or not description.strip():
            raise ValueError(f"Item {item['name']!r} needs a non-empty description.")
        row, col = divmod(index, cols)
        lines.append(f"第{'一二三'[row]}行第 {col + 1} 格（{item['name']}）：{description.strip()}。")
    if len(items) < cols * rows:
        lines.append("未指定物件的格子保持完全透明。")
    lines.extend([
        "每个物件完整地居中放在自己的格子里，四周留足透明空白，不碰格子边缘，彼此不重叠。",
        "画法、配色、线条粗细、材质与图 1 一致。原稿边缘切掉的部分，用同样的画法补全。",
        "保持边缘干净，不要外发光、彩色光晕、投影或额外的底座和卡片。仅保留物件描述明确要求的文字，不添加素材名、标签或编号。",
    ])
    return "\n".join(lines)


def _component_runs(mask: Image.Image) -> list[list[tuple[int, int, int]]]:
    """Group horizontal foreground runs by 8-connectedness."""
    pixels = mask.tobytes()
    width, height = mask.size
    parents: list[int] = []
    runs: list[tuple[int, int, int]] = []
    previous: list[int] = []

    def root(index: int) -> int:
        while index != parents[index]:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    for y in range(height):
        offset = y * width
        current = []
        start = 0
        for match in _SOLID_RUN.finditer(pixels, offset, offset + width):
            left, right = match.start() - offset, match.end() - offset
            index = len(runs)
            runs.append((left, y, right))
            parents.append(index)
            current.append(index)
            while start < len(previous) and runs[previous[start]][2] < left:
                start += 1
            for neighbor_index in range(start, len(previous)):
                neighbor = previous[neighbor_index]
                if runs[neighbor][0] > right:
                    break
                parents[root(neighbor)] = root(index)
        previous = current

    components: dict[int, list[tuple[int, int, int]]] = {}
    for index, run in enumerate(runs):
        components.setdefault(root(index), []).append(run)
    return list(components.values())


def slice_sheet(sheet_path, names, cols, rows, out_dir, pad=24) -> list[dict]:
    if (cols, rows) not in _valid_grids_for(len(names)):
        raise ValueError("Grid dimensions do not match the number of items.")
    _validate_names(names)
    if pad < 0:
        raise ValueError("pad must be non-negative.")
    with Image.open(sheet_path) as source:
        sheet = source.convert("RGBA")
    width, height = sheet.size
    alpha = sheet.getchannel("A")
    if alpha.getextrema()[0] == 255:
        raise ValueError("Asset sheet is fully opaque. The image backend did not return transparency.")

    solid = alpha.point(lambda value: 255 if value > 16 else 0)
    solid_pixels = solid.tobytes()
    cell_runs: list[list[tuple[int, int, int]]] = [[] for _ in names]
    for component in _component_runs(solid.filter(ImageFilter.MaxFilter(3))):
        # Dilation joins narrow gaps and keeps a one-pixel antialiased fringe.
        # Count original foreground pixels to discard specks.
        area = sum(solid_pixels.count(b"\xff", y * width + left, y * width + right) for left, y, right in component)
        if area < 6:
            continue
        run_area = sum(right - left for left, _, right in component)
        cx = sum((left + right) * (right - left) for left, _, right in component) / (2 * run_area)
        cy = sum((y + 0.5) * (right - left) for left, y, right in component) / run_area
        index = int(cy * rows / height) * cols + int(cx * cols / width)
        if index < len(names):
            cell_runs[index].extend(component)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for index, (name, runs) in enumerate(zip(names, cell_runs)):
        if not runs:
            results.append({"name": name, "path": None, "size": None, "flags": ["empty"]})
            continue
        mask = Image.new("L", sheet.size)
        draw = ImageDraw.Draw(mask)
        for left, y, right in runs:
            draw.line((left, y, right - 1, y), fill=255)
        left, top, right, bottom = ImageChops.multiply(solid, mask).getbbox()
        row, col = divmod(index, cols)
        flags = []
        if (
            left - col * width / cols <= _EDGE_MARGIN
            or (col + 1) * width / cols - right <= _EDGE_MARGIN
            or top - row * height / rows <= _EDGE_MARGIN
            or (row + 1) * height / rows - bottom <= _EDGE_MARGIN
        ):
            flags.append("touches_cell_edge")
        if min(left, top, width - right, height - bottom) <= _EDGE_MARGIN:
            flags.append("touches_canvas_edge")

        box = (max(0, left - pad), max(0, top - pad), min(width, right + pad), min(height, bottom + pad))
        asset = sheet.crop(box)
        asset.putalpha(ImageChops.multiply(asset.getchannel("A"), mask.crop(box)))
        path = out_dir / f"{name}.png"
        asset.save(path)
        results.append({"name": name, "path": str(path), "size": list(asset.size), "flags": flags})
    return results


def contact_sheet(paths, out_path) -> None:
    """Show every asset on light and dark mats with a filename label."""
    tile_w, tile_h, label_h = 240, 176, 34
    columns = min(2, max(1, len(paths)))
    rows = max(1, (len(paths) + columns - 1) // columns)
    canvas = Image.new("RGB", (columns * 2 * tile_w, rows * (tile_h + label_h)), "white")
    draw = ImageDraw.Draw(canvas)
    for index, path in enumerate(paths):
        row, col = divmod(index, columns)
        x, y = col * 2 * tile_w, row * (tile_h + label_h)
        draw.text((x + tile_w, y + label_h / 2), Path(path).stem, fill="#242830", anchor="mm")
        with Image.open(path) as image:
            asset = ImageOps.contain(image.convert("RGBA"), (tile_w - 24, tile_h - 24), Image.Resampling.LANCZOS)
        for mat_index, color in enumerate(("#EEF2F8", "#3C4048")):
            mat = Image.new("RGB", (tile_w, tile_h), color)
            mat.paste(asset, ((tile_w - asset.width) // 2, (tile_h - asset.height) // 2), asset)
            canvas.paste(mat, (x + mat_index * tile_w, y + label_h))
    if not paths:
        draw.text((tile_w, label_h / 2), "No assets extracted", fill="#242830", anchor="mm")
        draw.rectangle((0, label_h, tile_w - 1, canvas.height - 1), fill="#EEF2F8")
        draw.rectangle((tile_w, label_h, canvas.width - 1, canvas.height - 1), fill="#3C4048")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prompt = commands.add_parser("prompt")
    prompt.add_argument("--items", required=True, type=Path)
    prompt.add_argument("--ratio", "--aspect-ratio", dest="ratio", default=None, type=str)
    slicer = commands.add_parser("slice")
    slicer.add_argument("--items", required=True, type=Path)
    slicer.add_argument("--sheet", required=True, type=Path)
    slicer.add_argument("--out-dir", required=True, type=Path)
    slicer.add_argument("--ratio", "--aspect-ratio", dest="ratio", default=None, type=str)
    args = parser.parse_args()
    try:
        items = json.loads(args.items.read_text(encoding="utf-8"))
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise ValueError("items must be a JSON list of objects.")
        eff_ratio = args.ratio
        if args.command == "slice" and not eff_ratio and args.sheet.is_file():
            with Image.open(args.sheet) as im:
                if im.height > im.width:
                    eff_ratio = "3:4"
        cols, rows, size = grid_for(len(items), ratio=eff_ratio)
        if args.command == "prompt":
            result = {"prompt": build_prompt(items, cols, rows), "size": size}
        else:
            result = slice_sheet(args.sheet, [item.get("name") for item in items], cols, rows, args.out_dir)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"asset_sheet: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
