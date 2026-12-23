#!/usr/bin/env python3
"""Deterministic, zero-credit Pillow region cropper for oil-slide reference assets.

Crops photographic, portrait, product, or character regions directly out of
reference slides (e.g. `assets/reference/s4.png`) using `1920x1080`, `native`,
or `pct` coordinates, with optional geometric alpha masks (`rect`, `circle`,
`pill`, `rounded:R`), neutral background box removal (`none`, `auto`, `white`,
`black`), background blending (`blend`), and smooth edge alpha fades
(e.g. `bottom:30,left:15`).

CLI:
    python3 scripts/crop_asset.py --src assets/reference/s4.png \
        --bbox 1180,140,560,720 --coord-space 1920x1080 \
        --mask pill --fade-edge bottom:28 --out assets/crops/portrait.png --json
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from statistics import median
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

CANVAS_W = 1920.0
CANVAS_H = 1080.0

_RATIO_TO_CANVAS: dict[str, tuple[float, float]] = {
    "16:9": (1920.0, 1080.0),
    "3:4": (1080.0, 1440.0),
    "9:16": (1080.0, 1920.0),
    "1:1": (1440.0, 1440.0),
    "1920x1080": (1920.0, 1080.0),
    "1080x1440": (1080.0, 1440.0),
    "1080x1920": (1080.0, 1920.0),
    "1440x1440": (1440.0, 1440.0),
}
_COORD_SPACE_CHOICES = [
    "1920x1080",
    "1080x1440",
    "1080x1920",
    "1440x1440",
    "16:9",
    "3:4",
    "9:16",
    "1:1",
    "canvas",
    "stage",
    "native",
    "pct",
]


def infer_canvas_for_image(
    src_w: int,
    src_h: int,
    *,
    ratio: str | None = None,
) -> tuple[float, float]:
    """Resolve canvas dimensions (w, h) from an explicit ratio or image aspect ratio."""
    if ratio:
        tok = str(ratio).strip().lower().replace("×", "x").replace("/", ":")
        if tok in _RATIO_TO_CANVAS:
            return _RATIO_TO_CANVAS[tok]
        m = re.fullmatch(r"(\d+)\s*x\s*(\d+)", tok)
        if m and int(m.group(1)) > 0 and int(m.group(2)) > 0:
            return float(m.group(1)), float(m.group(2))
        raise ValueError(f"Unsupported ratio: {ratio!r}")
    if (CANVAS_W, CANVAS_H) != (1920.0, 1080.0):
        return float(CANVAS_W), float(CANVAS_H)
    if src_w >= 256 and src_h >= 256:
        aspect = float(src_w) / float(src_h)
        if aspect < 0.65:
            return (1080.0, 1920.0)
        if aspect < 0.88:
            return (1080.0, 1440.0)
        if aspect <= 1.15:
            return (1440.0, 1440.0)
    return float(CANVAS_W), float(CANVAS_H)


def parse_bbox(raw: str | list[float] | tuple[float, ...]) -> tuple[float, float, float, float]:
    if isinstance(raw, (list, tuple)):
        if len(raw) != 4:
            raise ValueError(f"bbox must have exactly 4 numbers (x,y,w,h), got {len(raw)}")
        vals = [float(v) for v in raw]
    else:
        text = str(raw).strip()
        parsed_seq: Any = None
        if text.startswith("[") and text.endswith("]"):
            try:
                parsed_seq = json.loads(text)
            except Exception:
                parsed_seq = None
        if isinstance(parsed_seq, list) and len(parsed_seq) == 4:
            vals = [float(v) for v in parsed_seq]
        else:
            cleaned = text.strip("[]() ")
            parts = [p.strip() for p in re.split(r"[,\s]+", cleaned) if p.strip()]
            if len(parts) != 4:
                raise ValueError(f"bbox must be 'x,y,w,h' or [x,y,w,h] (4 numbers), got {raw!r}")
            vals = [float(p) for p in parts]
    x, y, w, h = vals
    if w <= 0 or h <= 0:
        raise ValueError(f"bbox width and height must be positive, got w={w}, h={h}")
    return x, y, w, h


class CropBoundsError(ValueError):
    def __init__(self, details):
        self.details = details
        super().__init__(f"bbox {details['requested_bbox']} outside {details['coord_bounds']}. "
                         f"Intersection in native pixels: {details['actual_crop_px']}. "
                         "Use --clamp to accept a non-empty intersection.")


def _resolve_crop_box(
    src_w: int,
    src_h: int,
    bbox: tuple[float, float, float, float],
    coord_space: str,
    *,
    ratio: str | None = None,
    clamp: bool = False,
    details: dict | None = None,
) -> tuple[tuple[int, int, int, int], float]:
    """Map bbox from coord_space into clamped native (x0, y0, x1, y1) pixels and return (box, radius_scale)."""
    x, y, w, h = bbox
    cs = (coord_space or "1920x1080").strip().lower().replace("×", "x").replace("/", ":")
    if cs == "native":
        cw, ch = src_w, src_h
        x0 = round(x)
        y0 = round(y)
        x1 = round(x + w)
        y1 = round(y + h)
        r_scale = 1.0
    elif cs == "pct":
        cw, ch = 100, 100
        x0 = round((x / 100.0) * src_w)
        y0 = round((y / 100.0) * src_h)
        x1 = round(((x + w) / 100.0) * src_w)
        y1 = round(((y + h) / 100.0) * src_h)
        r_scale = min(src_w, src_h) / 100.0
    else:
        if ratio:
            cw, ch = infer_canvas_for_image(src_w, src_h, ratio=ratio)
        elif cs in ("canvas", "stage"):
            cw, ch = infer_canvas_for_image(src_w, src_h)
        elif cs == "1920x1080" and (CANVAS_W, CANVAS_H) != (1920.0, 1080.0):
            cw, ch = float(CANVAS_W), float(CANVAS_H)
        elif cs in _RATIO_TO_CANVAS:
            cw, ch = _RATIO_TO_CANVAS[cs]
        else:
            m = re.fullmatch(r"(\d+)\s*x\s*(\d+)", cs)
            if m and int(m.group(1)) > 0 and int(m.group(2)) > 0:
                cw, ch = float(m.group(1)), float(m.group(2))
            else:
                raise ValueError(
                    f"Unsupported coord_space: {coord_space!r} (expected '1920x1080', '1080x1440', '1080x1920', '1440x1440', 'canvas', 'native', or 'pct')"
                )
        sx = src_w / cw
        sy = src_h / ch
        x0 = round(x * sx)
        y0 = round(y * sy)
        x1 = round((x + w) * sx)
        y1 = round((y + h) * sy)
        r_scale = (sx + sy) * 0.5

    outside = x < 0 or y < 0 or x+w > cw or y+h > ch
    empty = x >= cw or y >= ch or x+w <= 0 or y+h <= 0
    requested_px = [x0, y0, x1, y1]
    x0 = max(0, min(src_w - 1, x0))
    y0 = max(0, min(src_h - 1, y0))
    x1 = max(x0 + 1, min(src_w, x1))
    y1 = max(y0 + 1, min(src_h, y1))
    result = dict(requested_bbox=list(bbox), coord_bounds=[cw, ch], requested_crop_px=requested_px,
                  actual_crop_px=None if empty else [x0, y0, x1, y1], clamped=outside and clamp and not empty)
    if empty or (outside and not clamp):
        raise CropBoundsError(result)
    if details is not None:
        details.update(result)
    return (x0, y0, x1, y1), r_scale


def _remove_outer_bg(rgba: Image.Image, mode: str) -> Image.Image:
    """Border flood-fill removal of uniform neutral box background with anti-aliased edge feathering."""
    m = (mode or "none").strip().lower()
    if m == "none":
        return rgba
    if m not in ("auto", "white", "black"):
        raise ValueError(f"Unsupported remove_bg mode: {mode!r} (expected none|auto|white|black)")

    w, h = rgba.size
    if w < 4 or h < 4:
        return rgba

    px = rgba.load()
    border_pixels: list[tuple[int, int, int, int]] = []
    step_x = max(1, w // 48)
    step_y = max(1, h // 48)
    for x in range(0, w, step_x):
        border_pixels.append(px[x, 0])
        border_pixels.append(px[x, h - 1])
    for y in range(0, h, step_y):
        border_pixels.append(px[0, y])
        border_pixels.append(px[w - 1, y])

    opaque_border = [p for p in border_pixels if p[3] >= 220]
    if not opaque_border:
        return rgba

    if m == "white":
        candidates = [
            p for p in opaque_border
            if (0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2]) >= 205
            and (max(p[:3]) - min(p[:3])) <= 32
        ]
        if candidates:
            rs = sorted(p[0] for p in candidates)
            gs = sorted(p[1] for p in candidates)
            bs = sorted(p[2] for p in candidates)
            mid = len(candidates) // 2
            bg_r, bg_g, bg_b = rs[mid], gs[mid], bs[mid]
        else:
            bg_r, bg_g, bg_b = 255, 255, 255
        tol = 32
    elif m == "black":
        candidates = [
            p for p in opaque_border
            if (0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2]) <= 48
            and (max(p[:3]) - min(p[:3])) <= 32
        ]
        if candidates:
            rs = sorted(p[0] for p in candidates)
            gs = sorted(p[1] for p in candidates)
            bs = sorted(p[2] for p in candidates)
            mid = len(candidates) // 2
            bg_r, bg_g, bg_b = rs[mid], gs[mid], bs[mid]
        else:
            bg_r, bg_g, bg_b = 0, 0, 0
        tol = 32
    else:  # auto
        if len(opaque_border) < len(border_pixels) * 0.80:
            return rgba
        rs = sorted(p[0] for p in opaque_border)
        gs = sorted(p[1] for p in opaque_border)
        bs = sorted(p[2] for p in opaque_border)
        mid = len(opaque_border) // 2
        bg_r, bg_g, bg_b = rs[mid], gs[mid], bs[mid]
        bg_lum = 0.2126 * bg_r + 0.7152 * bg_g + 0.0722 * bg_b
        bg_chroma = max(bg_r, bg_g, bg_b) - min(bg_r, bg_g, bg_b)
        if bg_chroma > 24 or not (bg_lum <= 45 or bg_lum >= 215):
            return rgba
        uniform_count = sum(
            1 for r, g, b, _ in opaque_border
            if abs(r - bg_r) <= 24 and abs(g - bg_g) <= 24 and abs(b - bg_b) <= 24
        )
        if uniform_count < len(opaque_border) * 0.80:
            return rgba
        tol = 28

    out = rgba.copy()
    opx = out.load()
    visited = [[False] * w for _ in range(h)]
    bg_mask = [[False] * w for _ in range(h)]
    q: deque[tuple[int, int]] = deque()
    for x in range(w):
        q.append((x, 0))
        q.append((x, h - 1))
    for y in range(h):
        q.append((0, y))
        q.append((w - 1, y))

    while q:
        x, y = q.popleft()
        if visited[y][x]:
            continue
        visited[y][x] = True
        r, g, b, a = opx[x, y]
        if a < 20 or (abs(r - bg_r) <= tol and abs(g - bg_g) <= tol and abs(b - bg_b) <= tol):
            bg_mask[y][x] = True
            opx[x, y] = (0, 0, 0, 0)
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if 0 <= nx < w and 0 <= ny < h and not visited[ny][nx]:
                    q.append((nx, ny))

    # Anti-alias 2-pixel boundary feathering along stripped edges
    feather_max = tol + 32
    ring1: list[tuple[int, int]] = []
    for y in range(h):
        for x in range(w):
            if bg_mask[y][x]:
                continue
            r, g, b, a = opx[x, y]
            if a == 0:
                continue
            adj = (
                (y > 0 and bg_mask[y - 1][x])
                or (y + 1 < h and bg_mask[y + 1][x])
                or (x > 0 and bg_mask[y][x - 1])
                or (x + 1 < w and bg_mask[y][x + 1])
            )
            if adj:
                ring1.append((x, y))
                dist = max(abs(r - bg_r), abs(g - bg_g), abs(b - bg_b))
                if dist < feather_max:
                    factor = max(0.0, min(1.0, (dist - tol * 0.5) / max(1.0, feather_max - tol * 0.5)))
                    opx[x, y] = (r, g, b, int(round(a * factor)))

    if ring1:
        ring1_set = set(ring1)
        for x, y in ring1:
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if 0 <= nx < w and 0 <= ny < h and not bg_mask[ny][nx] and (nx, ny) not in ring1_set:
                    r, g, b, a = opx[nx, ny]
                    dist = max(abs(r - bg_r), abs(g - bg_g), abs(b - bg_b))
                    if dist < tol + 18:
                        factor = max(0.35, min(1.0, dist / max(1.0, tol + 18)))
                        opx[nx, ny] = (r, g, b, int(round(a * factor)))

    return out


_SIDES = ("left", "top", "right", "bottom")
_BLEND_NOISE = 4
_BLEND_FADE = 3
_Box = tuple[int, int, int, int]
_Color = tuple[int, int, int]
_Background = Callable[[int, int], _Color]


def _blend_background(rgb: Image.Image, box: _Box, limits: list[int]) -> _Background:
    """Estimate a mild RGB plane from robust samples around the requested region."""
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    pixels = rgb.load()
    samples = []
    slopes = ([], [])
    for side, edge in enumerate(box):
        axis = side % 2
        direction = -1 if side < 2 else 1
        boundary = edge if direction < 0 else edge - 1
        room = edge if direction < 0 else rgb.size[axis] - edge
        # Sample beyond the allowed growth where possible, so a tight crop's
        # own shadow does not set the paper color. Sample inward at image edges.
        sample_at = limits[side] + min(48, limits[side] // 2)
        distances = range(min(sample_at + 1, room), min(sample_at + 8, room) + 1)
        if not room:
            distances = range(0, -min(5, (width, height)[axis]), -1)
        cross_start = (top, left)[axis]
        cross_size = (height, width)[axis]
        strip = []
        for part in range(5):
            start = cross_start + part * cross_size // 5
            end = cross_start + (part + 1) * cross_size // 5
            colors = []
            for offset in distances:
                parallel = boundary + direction * offset
                for cross in range(start, end, max(1, (end - start) // 16)):
                    colors.append(pixels[parallel, cross] if axis == 0 else pixels[cross, parallel])
            if colors:
                cross_position = (start + end - 1) / 2
                parallel_position = boundary + direction * (distances[0] + distances[-1]) / 2
                x, y = (parallel_position, cross_position) if axis == 0 else (cross_position, parallel_position)
                color = tuple(median(channel) for channel in zip(*colors))
                samples.append((x, y, color))
                strip.append((cross_position, color))
        # Use long differences along a strip to keep texture out of the slope.
        # An image-edge strip can contain the subject and is only a fallback.
        if room:
            for index, (start, first) in enumerate(strip):
                for end, last in strip[index + 2:]:
                    slopes[1 - axis].append(tuple((b - a) / (end - start) for a, b in zip(first, last)))

    dx, dy = [
        tuple(max(-24 / span, min(24 / span, median(channel))) for channel in zip(*axis_slopes))
        if axis_slopes else (0.0, 0.0, 0.0)
        for axis_slopes, span in zip(slopes, (width, height))
    ]
    origin = tuple(median(c[i] - dx[i] * x - dy[i] * y for x, y, c in samples) for i in range(3))

    def background(x: int, y: int) -> _Color:
        return tuple(max(0, min(255, round(v + sx * x + sy * y))) for v, sx, sy in zip(origin, dx, dy))

    background._plane = (origin, dx, dy)  # type: ignore[attr-defined]
    local_card_bg = _detect_local_card_background(rgb, box, background)
    if local_card_bg is not None:
        return local_card_bg
    return background


def _detect_local_card_background(rgb: Image.Image, box: _Box, far_background: _Background) -> _Background | None:
    """Detect when `box` sits inside a uniform card whose surface differs from the outer canvas.

    `_blend_background` samples beyond `limits` (~50px out), which can jump across a card
    border onto a differently tinted slide canvas. When >=65% of the requested box's own
    4-side perimeter (and >=60% of the immediate 2px exterior ring) shares a uniform local
    surface that differs from `far_background` by >6 RGB, return a constant local-surface
    background plane so we never treat the card interior as foreground.
    """
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    if min(width, height) < 8:
        return None
    pixels = rgb.load()
    room = (left, top, rgb.width - right, rgb.height - bottom)
    in_pts: list[tuple[int, int, _Color]] = []
    out_pts: list[_Color] = []

    for side in range(4):
        step = max(1, (height if side % 2 == 0 else width) // 40)
        direction = -1 if side < 2 else 1
        dx, dy = (direction, 0) if side % 2 == 0 else (0, direction)
        for x, y in _blend_boundary(box, side, step=step):
            in_pts.append((x, y, pixels[x, y]))
            if room[side] >= 2:
                out_pts.append(pixels[x + dx * 2, y + dy * 2])

    if len(in_pts) < 12:
        return None

    med0: _Color = tuple(round(median(c)) for c in zip(*(p[2] for p in in_pts)))  # type: ignore[assignment]
    inliers = [p for p in in_pts if _color_distance(p[2], med0) <= 10]
    if not inliers:
        return None
    local_bg: _Color = tuple(round(median(c)) for c in zip(*(p[2] for p in inliers)))  # type: ignore[assignment]
    inliers = [p for p in in_pts if _color_distance(p[2], local_bg) <= 10]
    if (len(inliers) / float(len(in_pts))) < 0.65:
        return None

    # Ensure the local surface actually continues outside `box` (rejects hard-edged full-rect cards/photos).
    if out_pts:
        out_match = sum(1 for col in out_pts if _color_distance(col, local_bg) <= 10) / float(len(out_pts))
        if out_match < 0.60:
            return None

    local_err = sorted(_color_distance(col, local_bg) for _, _, col in inliers)
    far_err = sorted(_color_distance(col, far_background(x, y)) for x, y, col in inliers)
    if not far_err:
        return None
    p75_local = local_err[int(0.75 * (len(local_err) - 1))]
    p75_far = far_err[int(0.75 * (len(far_err) - 1))]
    med_local = median(local_err)
    med_far = median(far_err)
    # Only override far_background with a constant local card surface when the perimeter itself
    # is tightly uniform (p75 <= 5 RGB), far_background has clear error along the perimeter
    # (p75 > 6 RGB), and local_bg fits strictly tighter than far_background (so smooth linear
    # gradient slides preserve their fitted linear plane).
    if p75_local > 5 or p75_far <= 6 or (p75_local + 4 >= p75_far) or (med_local + 2.5 >= med_far):
        return None

    origin = (float(local_bg[0]), float(local_bg[1]), float(local_bg[2]))
    zero = (0.0, 0.0, 0.0)

    def local_background(x: int, y: int) -> _Color:
        return local_bg

    local_background._plane = (origin, zero, zero)  # type: ignore[attr-defined]
    local_background._is_local_card = True  # type: ignore[attr-defined]
    return local_background


def _blend_boundary(box: _Box | list[int], side: int, step: int = 1) -> Iterator[tuple[int, int]]:
    left, top, right, bottom = box
    if side % 2 == 0:
        x = left if side == 0 else right - 1
        return ((x, y) for y in range(top, bottom, step))
    y = top if side == 1 else bottom - 1
    return ((x, y) for x in range(left, right, step))


def _color_distance(a: _Color, b: _Color) -> int:
    return max(abs(r - s) for r, s in zip(a, b))


def _inspect_blend_background(rgb: Image.Image, box: _Box, limits: list[int], background: _Background) -> tuple[bool, bool]:
    """Return `(can_blend, is_hard_rect)` for the requested crop border."""
    pixels = rgb.load()
    room = (box[0], box[1], rgb.width - box[2], rgb.height - box[3])
    width, height = box[2] - box[0], box[3] - box[1]
    count = matches = falls_off = 0
    hard_sides = 0
    for side in range(4):
        if not room[side]:
            continue
        direction = -1 if side < 2 else 1
        dx, dy = (direction, 0) if side % 2 == 0 else (0, direction)
        limit = limits[side]
        step = max(1, (height, width)[side % 2] // 100)
        side_count = abrupt = 0
        for x, y in _blend_boundary(box, side, step):
            count += 1
            side_count += 1
            color = pixels[x, y]
            distance = _color_distance(color, background(x, y))
            outer = pixels[x + dx, y + dy]
            adjacent_change = _color_distance(color, outer)
            if adjacent_change > 9:
                if room[side] == 1 or adjacent_change > 2 * _color_distance(outer, pixels[x + 2 * dx, y + 2 * dy]) + 4:
                    abrupt += 1
            if distance <= 13:
                matches += 1
            elif limit and distance <= 80 and adjacent_change <= 9:
                end_x, end_y = x + dx * limit, y + dy * limit
                if _color_distance(pixels[end_x, end_y], background(end_x, end_y)) <= 13:
                    falls_off += 1
        if abrupt >= 0.55 * side_count:
            hard_sides += 1
    # Straight transitions across several sides indicate a full rectangular image.
    if not count or hard_sides >= 2:
        return False, hard_sides >= 2
    can_blend = matches >= 0.15 * count or matches + falls_off >= 0.5 * count
    return can_blend, False


def _has_blend_background(rgb: Image.Image, box: _Box, limits: list[int], background: _Background) -> bool:
    """Look for paper or a smooth falloff into paper at the requested border."""
    can_blend, _ = _inspect_blend_background(rgb, box, limits, background)
    return can_blend


def _blend_exterior(rgb: Image.Image, background: Image.Image) -> tuple[bytearray, bytes]:
    """Flood through smoothly varying background, shadow and glow pixels."""
    width, height = rgb.size
    total = width * height
    differences = ImageChops.difference(rgb, background)
    r, g, b = differences.split()
    distance = ImageChops.lighter(ImageChops.lighter(r, g), b).tobytes()
    source = rgb.tobytes()
    paper = background.tobytes()
    r, g, b = rgb.split()
    white_core = ImageChops.darker(ImageChops.darker(r, g), b).filter(ImageFilter.MinFilter(3)).tobytes()
    exterior = bytearray(total)
    queue: deque[int] = deque()
    q_append = queue.append
    q_popleft = queue.popleft
    noise = _BLEND_NOISE

    def _seed(index: int) -> None:
        if exterior[index] or distance[index] > 80:
            return
        cur = index * 3
        s0 = source[cur]
        s1 = source[cur + 1]
        s2 = source[cur + 2]
        p0 = paper[cur]
        p1 = paper[cur + 1]
        p2 = paper[cur + 2]
        if white_core[index] >= 253 and s0 - p0 >= 2 and s1 - p1 >= 2 and s2 - p2 >= 2:
            return
        if distance[index] > noise:
            if (s0 if s0 < s1 else s1) >= 250 and s2 >= 250 and (s0 + s1 + s2) - (p0 + p1 + p2) >= 12:
                return
        exterior[index] = 255
        q_append(index)

    for side in range(4):
        for x, y in _blend_boundary((0, 0, width, height), side):
            index = y * width + x
            if distance[index] <= 10:
                _seed(index)

    last_row_start = total - width
    w_minus_1 = width - 1
    while queue:
        index = q_popleft()
        x = index % width
        prev_dist = distance[index]
        prev_off = index * 3
        pr = source[prev_off]
        pg = source[prev_off + 1]
        pb = source[prev_off + 2]

        # Inline 4-connected neighbors to avoid per-neighbor function-call/slice overhead.
        n0 = index - 1 if x else -1
        n1 = index + 1 if x < w_minus_1 else -1
        n2 = index - width if index >= width else -1
        n3 = index + width if index < last_row_start else -1
        for nb in (n0, n1, n2, n3):
            if nb < 0 or exterior[nb]:
                continue
            d_nb = distance[nb]
            if d_nb > 80:
                continue
            cur = nb * 3
            s0 = source[cur]
            s1 = source[cur + 1]
            s2 = source[cur + 2]
            if white_core[nb] >= 253:
                if s0 - paper[cur] >= 2 and s1 - paper[cur + 1] >= 2 and s2 - paper[cur + 2] >= 2:
                    continue
            if d_nb > noise or prev_dist > noise:
                if s0 >= 250 and s1 >= 250 and s2 >= 250:
                    if (s0 + s1 + s2) - (paper[cur] + paper[cur + 1] + paper[cur + 2]) >= 12:
                        continue
                dr = s0 - pr
                if dr < 0:
                    dr = -dr
                dg = s1 - pg
                if dg < 0:
                    dg = -dg
                db = s2 - pb
                if db < 0:
                    db = -db
                if dr > 9 or dg > 9 or db > 9 or (dr + dg + db) > 17:
                    continue
            exterior[nb] = 255
            q_append(nb)

    if exterior.count(255) > 0.75 * total:
        # Low-contrast subjects can leak at a short gap in their outline.
        # Keep interiors enclosed once those gaps are closed, without using
        # the outlines themselves as part of the opaque subject.
        closed = _enclosed_blend_interior(rgb)
        exterior = bytearray(ImageChops.subtract(Image.frombytes("L", rgb.size, bytes(exterior)), closed).tobytes())
    return exterior, distance


def _floodfill_l_seeds(
    img: Image.Image,
    seeds: list[tuple[int, int]],
    target: int,
    fill: int,
) -> Image.Image:
    """Fast flat-bytearray 4-connected floodfill on an 'L' image (10-100x faster than PIL.ImageDraw.floodfill)."""
    w, h = img.size
    buf = bytearray(img.tobytes())
    q: deque[int] = deque()
    q_append = q.append
    q_popleft = q.popleft
    for sx, sy in seeds:
        if 0 <= sx < w and 0 <= sy < h:
            idx = sy * w + sx
            if buf[idx] == target:
                buf[idx] = fill
                q_append(idx)
    total = w * h
    last_row = total - w
    w_minus_1 = w - 1
    while q:
        idx = q_popleft()
        x = idx % w
        if x and buf[idx - 1] == target:
            buf[idx - 1] = fill
            q_append(idx - 1)
        if x < w_minus_1 and buf[idx + 1] == target:
            buf[idx + 1] = fill
            q_append(idx + 1)
        if idx >= w and buf[idx - w] == target:
            buf[idx - w] = fill
            q_append(idx - w)
        if idx < last_row and buf[idx + w] == target:
            buf[idx + w] = fill
            q_append(idx + w)
    return Image.frombytes("L", (w, h), bytes(buf))


def _enclosed_blend_interior(rgb: Image.Image) -> Image.Image:
    width, height = rgb.size
    smoothed = rgb.filter(ImageFilter.GaussianBlur(0.55))
    edges = []
    for dx, dy in ((2, 0), (0, 2)):
        shifted = ImageChops.offset(smoothed, dx, dy)
        opposite = ImageChops.offset(smoothed, -dx, -dy)
        r, g, b = ImageChops.difference(shifted, opposite).split()
        strength = ImageChops.add(ImageChops.add(r, g), b)
        contour = strength.point(lambda value: 255 if value >= 15 else 0)
        # Suppress gradients caused by the wrapping offset at the image boundary.
        if dx:
            contour.paste(0, (0, 0, dx, height))
            contour.paste(0, (width - dx, 0, width, height))
        else:
            contour.paste(0, (0, 0, width, dy))
            contour.paste(0, (0, height - dy, width, height))
        edges.append(contour)
    contour = ImageChops.lighter(*edges).filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.MinFilter(7))
    padded = ImageOps.expand(contour, border=1, fill=0)
    padded = _floodfill_l_seeds(padded, [(0, 0)], 0, 128)
    inside = padded.crop((1, 1, width + 1, height + 1)).point(lambda value: 255 if value == 0 else 0)
    return inside.filter(ImageFilter.MinFilter(9)).filter(ImageFilter.MaxFilter(9))


def _blend_color(source: _Color, background: _Color) -> tuple[int, int, int, int]:
    """Uncomposite the pixel with the least alpha that keeps RGB in gamut."""
    differences = [color - base for color, base in zip(source, background)]
    distance = max(map(abs, differences))
    if distance <= _BLEND_NOISE:
        return 0, 0, 0, 0
    # Suppress paper grain without introducing a jump at the noise threshold.
    strength = min(1.0, (distance - _BLEND_NOISE) / _BLEND_NOISE)
    delta = [change * strength for change in differences]
    alpha = math.ceil(255 * max(
        change / (255 - base) if change > 0 else -change / base if change < 0 else 0
        for change, base in zip(delta, background)
    ))
    color = tuple(max(0, min(255, round(base + change * 255 / alpha))) for base, change in zip(background, delta))
    return (*color, alpha)


def _grow_blend_box(rgb: Image.Image, original: _Box, limits: list[int], background: _Background) -> _Box:
    # Grow independently and leave room for the final taper past the last
    # coherent non-background run on each side, stopping before card borders
    # or disconnected neighboring marks (such as card titles) across quiet gaps.
    smoothed = rgb.filter(ImageFilter.BoxBlur(1)).load()
    is_local_card = bool(getattr(background, "_is_local_card", False))
    grown = list(original)
    for side, limit in enumerate(limits):
        if not limit:
            continue
        direction = -1 if side < 2 else 1
        quiet = 0
        prev_non_bg_frac = 0.0
        for amount in range(limit + 1):
            probe = list(original)
            probe[side] += direction * amount
            run = 0
            has_run = False
            side_len = 0
            non_bg_count = 0
            border_shift_count = 0
            for x, y in _blend_boundary(probe, side):
                side_len += 1
                distance = _color_distance(smoothed[x, y], background(x, y))
                if distance > _BLEND_NOISE + 1:
                    non_bg_count += 1
                    if distance > _BLEND_NOISE + 2:
                        border_shift_count += 1
                    run += 1
                    if run >= 4:
                        has_run = True
                else:
                    run = 0

            non_bg_frac = non_bg_count / float(max(1, side_len))
            border_shift_frac = border_shift_count / float(max(1, side_len))

            # Stop BEFORE a sudden broad surface shift (card border / container edge).
            if amount >= 1 and border_shift_frac >= 0.40:
                if border_shift_frac > prev_non_bg_frac + 0.15 or (is_local_card and amount >= 2 and prev_non_bg_frac < 0.35):
                    break

            if has_run:
                # Once we have exited the subject through a clean quiet gap, never re-enter
                # a disconnected mark (e.g. neighboring card text or adjacent illustration).
                if quiet >= 1:
                    break
                quiet = 0
            else:
                quiet += 1
                if quiet == 1 and amount == 0:
                    break

            grown[side] = probe[side]
            prev_non_bg_frac = non_bg_frac
            if quiet > _BLEND_FADE:
                break

    return tuple(grown)


def _blend_margin_fill(
    src_bytes: bytes,
    known_bytes: bytes,
    width: int,
    height: int,
    x: int,
    y: int,
    background: _Color,
) -> _Color:
    """Interpolate nearby exterior colors across a removed mark in the margin."""
    w_sum = 0.0
    r_sum = 0.0
    g_sum = 0.0
    b_sum = 0.0
    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        for distance in range(1, 49):
            nx = x + dx * distance
            ny = y + dy * distance
            if nx < 0 or nx >= width or ny < 0 or ny >= height:
                break
            n_idx = ny * width + nx
            if known_bytes[n_idx]:
                inv = 1.0 / distance
                off = n_idx * 3
                r_sum += src_bytes[off] * inv
                g_sum += src_bytes[off + 1] * inv
                b_sum += src_bytes[off + 2] * inv
                w_sum += inv
                break
    if w_sum <= 0.0:
        return background
    return (round(r_sum / w_sum), round(g_sum / w_sum), round(b_sum / w_sum))


def _render_background_plane(background: _Background, box: _Box) -> Image.Image:
    """Render linear RGB plane over `box` in C via exact float bilinear resize (<=1 LSB everywhere incl. borders)."""
    x0, y0, x1, y1 = box
    width, height = x1 - x0, y1 - y0
    plane = getattr(background, "_plane", None)
    if plane is not None:
        origin, dx, dy = plane
        o0, o1, o2 = origin
        dx0, dx1, dx2 = dx
        dy0, dy1, dy2 = dy
        if dx0 == 0.0 and dx1 == 0.0 and dx2 == 0.0 and dy0 == 0.0 and dy1 == 0.0 and dy2 == 0.0:
            c0 = max(0, min(255, round(o0)))
            c1 = max(0, min(255, round(o1)))
            c2 = max(0, min(255, round(o2)))
            return Image.new("RGB", (width, height), (c0, c1, c2))
        if width >= 2 and height >= 2:
            # Map output pixel centers x=0..width-1 strictly onto input centers 0.5..1.5 so edges never clamp.
            bx0 = 0.5 - 0.5 / (width - 1)
            bx1 = 1.5 + 0.5 / (width - 1)
            by0 = 0.5 - 0.5 / (height - 1)
            by1 = 1.5 + 0.5 / (height - 1)
            xa, xb = float(x0), float(x1 - 1)
            ya, yb = float(y0), float(y1 - 1)
            bands: list[Image.Image] = []
            for o_c, sx_c, sy_c in ((o0, dx0, dy0), (o1, dx1, dy1), (o2, dx2, dy2)):
                if sx_c == 0.0 and sy_c == 0.0:
                    bands.append(Image.new("L", (width, height), max(0, min(255, round(o_c)))))
                    continue
                im_f = Image.new("F", (2, 2))
                im_f.putdata(
                    [
                        o_c + sx_c * xa + sy_c * ya,
                        o_c + sx_c * xb + sy_c * ya,
                        o_c + sx_c * xa + sy_c * yb,
                        o_c + sx_c * xb + sy_c * yb,
                    ]
                )
                resized = im_f.resize((width, height), Image.Resampling.BILINEAR, box=(bx0, by0, bx1, by1))
                bands.append(resized.point(lambda v: v + 0.5).convert("L"))
            return Image.merge("RGB", bands)
    background_bytes = bytearray(width * height * 3)
    pos = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            c0, c1, c2 = background(x, y)
            background_bytes[pos] = c0
            background_bytes[pos + 1] = c1
            background_bytes[pos + 2] = c2
            pos += 3
    return Image.frombytes("RGB", (width, height), bytes(background_bytes))


def _blend_crop_with_meta(raw: Image.Image, original: _Box) -> tuple[Image.Image, _Box, str | None]:
    """Crop against the surrounding page and return (image, final_box, skip_reason)."""
    left, top, right, bottom = original
    width, height = right - left, bottom - top
    crop = raw.crop(original)
    if min(width, height) < 4 or crop.convert("RGBA").getchannel("A").getextrema()[0] < 255:
        return crop, original, None

    rgb = raw.convert("RGB")
    room = (left, top, rgb.width - right, rgb.height - bottom)
    limits = [min(96, round(span * 0.15), space) for span, space in zip((width, height, width, height), room)]
    background = _blend_background(rgb, original, limits)
    can_blend, is_hard_rect = _inspect_blend_background(rgb, original, limits, background)
    if not can_blend:
        # A full-rectangle photo or screenshot has hard edges on >=2 sides and should keep its box;
        # a gradient/textured non-hard-rect region can safely fall back to soft edge feathering.
        return crop, original, ("hard_rect" if is_hard_rect else "non_uniform_bg")

    final = _grow_blend_box(rgb, original, limits, background)
    local = rgb.crop(final)
    paper = _render_background_plane(background, final)
    exterior, distances = _blend_exterior(local, paper)
    if not any(exterior):
        return crop, original, "non_uniform_bg"

    width, height = local.size
    detached = None
    known_bytes: bytes = b""
    if final != original:
        # Discard unrelated marks that enter the grown margin without touching
        # the requested box (for example, neighboring slide text).
        solids = ImageChops.invert(Image.frombytes("L", local.size, bytes(exterior)))
        rx0, ry0, rx1, ry1 = left - final[0], top - final[1], right - final[0], bottom - final[1]
        requested = (rx0, ry0, rx1, ry1)
        solids.paste(128, requested)
        # Seed only the 1px exterior ring bordering `requested` so we never re-flood the interior.
        margin_seeds: list[tuple[int, int]] = []
        if ry0 > 0:
            margin_seeds.extend((x, ry0 - 1) for x in range(rx0, rx1))
        if ry1 < height:
            margin_seeds.extend((x, ry1) for x in range(rx0, rx1))
        if rx0 > 0:
            margin_seeds.extend((rx0 - 1, y) for y in range(ry0, ry1))
        if rx1 < width:
            margin_seeds.extend((rx1, y) for y in range(ry0, ry1))
        if margin_seeds:
            solids = _floodfill_l_seeds(solids, margin_seeds, 255, 128)
        detached = solids.point(lambda value: 255 if value == 255 else 0).filter(ImageFilter.MaxFilter(7))
        detached.paste(0, requested)
        if detached.getbbox():
            # Interpolate the surrounding halo through excluded marks so the
            # transparent result does not have text-shaped holes.
            known = ImageChops.multiply(
                Image.frombytes("L", local.size, bytes(exterior)), ImageChops.invert(detached)
            )
            known_bytes = known.tobytes()

    out = local.convert("RGBA")
    rgba_buf = bytearray(out.tobytes())
    src_bytes = local.tobytes()
    base_bytes = paper.tobytes()
    has_excluded = bool(known_bytes and detached is not None)
    excluded = detached.tobytes() if has_excluded else b""
    noise = _BLEND_NOISE

    if has_excluded:
        for index in range(width * height):
            if excluded[index]:
                y, x = divmod(index, width)
                off3 = index * 3
                b_col = (base_bytes[off3], base_bytes[off3 + 1], base_bytes[off3 + 2])
                fill = _blend_margin_fill(src_bytes, known_bytes, width, height, x, y, b_col)
                r, g, b, a = _blend_color(fill, b_col)
                off4 = index * 4
                rgba_buf[off4] = r
                rgba_buf[off4 + 1] = g
                rgba_buf[off4 + 2] = b
                rgba_buf[off4 + 3] = a
            elif exterior[index]:
                off4 = index * 4
                if distances[index] <= noise:
                    rgba_buf[off4] = 0
                    rgba_buf[off4 + 1] = 0
                    rgba_buf[off4 + 2] = 0
                    rgba_buf[off4 + 3] = 0
                else:
                    off3 = index * 3
                    r, g, b, a = _blend_color(
                        (src_bytes[off3], src_bytes[off3 + 1], src_bytes[off3 + 2]),
                        (base_bytes[off3], base_bytes[off3 + 1], base_bytes[off3 + 2]),
                    )
                    rgba_buf[off4] = r
                    rgba_buf[off4 + 1] = g
                    rgba_buf[off4 + 2] = b
                    rgba_buf[off4 + 3] = a
    else:
        for index in range(width * height):
            if not exterior[index]:
                continue
            off4 = index * 4
            if distances[index] <= noise:
                rgba_buf[off4] = 0
                rgba_buf[off4 + 1] = 0
                rgba_buf[off4 + 2] = 0
                rgba_buf[off4 + 3] = 0
            else:
                off3 = index * 3
                r, g, b, a = _blend_color(
                    (src_bytes[off3], src_bytes[off3 + 1], src_bytes[off3 + 2]),
                    (base_bytes[off3], base_bytes[off3 + 1], base_bytes[off3 + 2]),
                )
                rgba_buf[off4] = r
                rgba_buf[off4 + 1] = g
                rgba_buf[off4 + 2] = b
                rgba_buf[off4 + 3] = a

    out = Image.frombytes("RGBA", (width, height), bytes(rgba_buf))
    pixels = out.load()

    for side, edge in enumerate(final):
        if edge == (0, 0, rgb.width, rgb.height)[side]:
            continue
        direction = 1 if side < 2 else -1
        # A capped halo can still be visible at the edge. Ease its falloff
        # within the added margin, keeping the three-pixel taper on solids.
        growth = abs(edge - original[side])
        soft_span = max(_BLEND_FADE, min(growth // 2, 24)) if growth == limits[side] else _BLEND_FADE
        for offset in range(min(soft_span, (width, height)[side % 2])):
            strip = [0, 0, width, height]
            strip[side] += direction * offset
            for x, y in _blend_boundary(strip, side):
                r, g, b, a = pixels[x, y]
                idx_xy = y * width + x
                if exterior[idx_xy] or (has_excluded and excluded[idx_xy]):
                    factor = offset / soft_span
                    factor = factor * factor * (3 - 2 * factor)
                else:
                    factor = min(1.0, offset / _BLEND_FADE)
                pixels[x, y] = (r, g, b, round(a * factor))
    return out, final, None


def _blend_crop(raw: Image.Image, original: _Box) -> tuple[Image.Image, _Box]:
    """Crop against the surrounding page and return the crop and final box."""
    out, final, _ = _blend_crop_with_meta(raw, original)
    return out, final


def _apply_shape_mask(rgba: Image.Image, mask_spec: str, r_scale: float) -> Image.Image:
    """Apply anti-aliased 4x supersampled geometric alpha mask (`rect|circle|pill|rounded:R`)."""
    spec = (mask_spec or "rect").strip().lower()
    if spec == "rect":
        return rgba

    w, h = rgba.size
    ss = 4
    sw, sh = w * ss, h * ss
    mask_hi = Image.new("L", (sw, sh), 0)
    draw = ImageDraw.Draw(mask_hi)

    if spec == "circle":
        diam = min(sw, sh)
        x0 = (sw - diam) // 2
        y0 = (sh - diam) // 2
        draw.ellipse([x0, y0, x0 + diam - 1, y0 + diam - 1], fill=255)
    elif spec == "pill":
        # True stadium capsule: radius = min(w, h) / 2 on BOTH top and bottom (and left/right)
        radius = min(sw, sh) / 2.0
        draw.rounded_rectangle([0, 0, sw - 1, sh - 1], radius=radius, fill=255)
    elif spec.startswith("rounded:"):
        raw_r = spec.split(":", 1)[1].strip()
        try:
            r_val = float(raw_r)
        except ValueError as exc:
            raise ValueError(f"Invalid rounded mask radius in {mask_spec!r}") from exc
        if r_val < 0:
            raise ValueError(f"Rounded mask radius must be >= 0, got {r_val}")
        radius = min(min(sw, sh) / 2.0, r_val * r_scale * ss)
        draw.rounded_rectangle([0, 0, sw - 1, sh - 1], radius=radius, fill=255)
    else:
        raise ValueError(f"Unsupported mask: {mask_spec!r} (expected rect|circle|pill|rounded:R)")

    shape_alpha = mask_hi.resize((w, h), Image.Resampling.LANCZOS)
    existing_alpha = rgba.getchannel("A")
    combined_alpha = ImageChops.multiply(existing_alpha, shape_alpha)
    out = rgba.copy()
    out.putalpha(combined_alpha)
    return out


def _apply_fade_edges(rgba: Image.Image, fade_spec: str | None) -> Image.Image:
    """Smoothly fade alpha to 0 over outer percentage of specified edges (e.g. 'bottom:30,left:15')."""
    if not fade_spec or not str(fade_spec).strip():
        return rgba

    edges: list[tuple[str, float]] = []
    for chunk in str(fade_spec).split(","):
        part = chunk.strip()
        if not part:
            continue
        if ":" not in part:
            raise ValueError(f"Invalid fade-edge token {part!r}; expected '<side>:<pct>' e.g. 'bottom:30'")
        side, pct_s = part.split(":", 1)
        side = side.strip().lower()
        if side not in ("top", "bottom", "left", "right"):
            raise ValueError(f"Invalid fade-edge side {side!r}; expected top|bottom|left|right")
        pct = float(pct_s.strip().rstrip("%"))
        if pct <= 0 or pct > 100:
            raise ValueError(f"fade-edge percentage must be in (0, 100], got {pct}")
        edges.append((side, pct))

    if not edges:
        return rgba

    w, h = rgba.size
    row_mult = [1.0] * h
    col_mult = [1.0] * w

    def _smoothstep(t: float) -> float:
        t = max(0.0, min(1.0, t))
        return t * t * (3.0 - 2.0 * t)

    for side, pct in edges:
        if side in ("top", "bottom"):
            span = max(1, int(round(h * (pct / 100.0))))
            denom = max(1.0, float(span - 1)) if span > 1 else 1.0
            for i in range(span):
                t = (i / denom) if span > 1 else 0.0
                f = _smoothstep(t)
                y = i if side == "top" else (h - 1 - i)
                row_mult[y] *= f
        else:
            span = max(1, int(round(w * (pct / 100.0))))
            denom = max(1.0, float(span - 1)) if span > 1 else 1.0
            for i in range(span):
                t = (i / denom) if span > 1 else 0.0
                f = _smoothstep(t)
                x = i if side == "left" else (w - 1 - i)
                col_mult[x] *= f

    alpha = rgba.getchannel("A")
    row_img = Image.frombytes("L", (1, h), bytes(int(round(m * 255)) for m in row_mult)).resize(
        (w, h), Image.Resampling.NEAREST
    )
    col_img = Image.frombytes("L", (w, 1), bytes(int(round(m * 255)) for m in col_mult)).resize(
        (w, h), Image.Resampling.NEAREST
    )
    fade_mask = ImageChops.multiply(row_img, col_img)
    new_alpha = ImageChops.multiply(alpha, fade_mask)
    out = rgba.copy()
    out.putalpha(new_alpha)
    return out


def _detect_bleed_edges(work: Image.Image, crop_px: _Box, src_w: int, src_h: int) -> list[str]:
    """Return canvas edges ('top','bottom','left','right') where the crop is flush-clipped at the source border."""
    x0, y0, x1, y1 = crop_px
    touched: list[str] = []
    if y0 <= 2:
        touched.append("top")
    if y1 >= src_h - 2:
        touched.append("bottom")
    if x0 <= 2:
        touched.append("left")
    if x1 >= src_w - 2:
        touched.append("right")
    if not touched or work.mode != "RGBA":
        return touched

    w, h = work.size
    if w < 8 or h < 8:
        return []
    alpha = work.getchannel("A")
    px = alpha.load()
    bleed: list[str] = []
    for side in touched:
        if side == "top":
            vals = [int(px[x, 0]) for x in range(w)]
        elif side == "bottom":
            vals = [int(px[x, h - 1]) for x in range(w)]
        elif side == "left":
            vals = [int(px[0, y]) for y in range(h)]
        else:
            vals = [int(px[w - 1, y]) for y in range(h)]
        max_run = 0
        cur = 0
        for a in vals:
            if a >= 160:
                cur += 1
                if cur > max_run:
                    max_run = cur
            else:
                cur = 0
        if max_run >= 16 and (max_run / float(max(1, len(vals)))) >= 0.08:
            bleed.append(side)
    return bleed


def detect_residual_crop_text(img: Image.Image) -> dict[str, Any]:
    """Detect detached horizontal text-glyph bands near the top or bottom edge of a transparent crop.

    Pure-Pillow, zero-OCR detector designed to catch neighboring slide titles/captions
    accidentally sliced into transparent/blended cutouts (`<= 22%` height band separated
    by a `>= 3px` transparent gap from the main visual body, with `>= 3` horizontally
    aligned opaque glyph-like components of height `7-44px`).
    """
    clean: dict[str, Any] = {"has_residual_text": False, "edges": [], "bands": []}
    if "A" not in img.getbands() and "transparency" not in img.info:
        return clean
    rgba = img if img.mode == "RGBA" else img.convert("RGBA")
    w, h = rgba.size
    if w < 60 or h < 60:
        return clean

    alpha = rgba.getchannel("A")
    min_a, max_a = alpha.getextrema()
    if min_a >= 245 or max_a < 128:
        return clean

    ink_bytes = alpha.point(lambda v: 255 if v >= 128 else 0).tobytes()
    gray_bytes = rgba.convert("L").tobytes()
    row_counts = [ink_bytes[y * w : (y + 1) * w].count(255) for y in range(h)]

    min_row_px = min(4, max(2, int(w * 0.003)))
    raw_bands: list[tuple[int, int]] = []
    y = 0
    while y < h:
        if row_counts[y] >= min_row_px:
            y0 = y
            while y < h and row_counts[y] >= min_row_px:
                y += 1
            y1 = y
            if raw_bands and (y0 - raw_bands[-1][1]) <= 2:
                raw_bands[-1] = (raw_bands[-1][0], y1)
            else:
                raw_bands.append((y0, y1))
        else:
            y += 1

    bands = [
        (y0, y1)
        for (y0, y1) in raw_bands
        if (y1 - y0) >= 3 or sum(row_counts[y0:y1]) >= 12
    ]
    if len(bands) < 2:
        return clean

    oy0, oy1 = bands[0][0], bands[-1][1]
    if (oy1 - oy0) < 40:
        return clean

    band_inks = [sum(row_counts[y0:y1]) for y0, y1 in bands]
    dom_idx = max(range(len(bands)), key=lambda i: (bands[i][1] - bands[i][0], band_inks[i]))

    max_band_h = min(52, int(h * 0.22))
    flagged_edges: list[str] = []
    flagged_bands: list[dict[str, Any]] = []

    candidates: list[tuple[str, tuple[int, int], int, int, int, int]] = []
    if dom_idx > 0:
        candidates.append(
            (
                "top",
                bands[0],
                bands[1][0] - bands[0][1],
                oy1 - bands[1][0],
                band_inks[0],
                sum(band_inks[1:]),
            )
        )
    if dom_idx < len(bands) - 1:
        candidates.append(
            (
                "bottom",
                bands[-1],
                bands[-1][0] - bands[-2][1],
                bands[-2][1] - oy0,
                band_inks[-1],
                sum(band_inks[:-1]),
            )
        )

    for edge_name, (by0, by1), gap_px, rest_h, band_ink, rest_ink in candidates:
        bh = by1 - by0
        if gap_px < 3 or bh < 7 or bh > max_band_h:
            continue
        if edge_name == "top" and (by0 > int(h * 0.16) or by1 > int(h * 0.28)):
            continue
        if edge_name == "bottom" and ((h - by1) > int(h * 0.16) or (h - by0) > int(h * 0.28)):
            continue
        if rest_h < max(32, int(bh * 1.8)) or rest_ink < max(160, int(band_ink * 1.3)):
            continue

        # Segment glyph-like components via column projection within the detached band
        comps: list[tuple[int, int, int, int, int]] = []
        in_run = False
        cx0 = 0
        ymin = by1
        ymax = by0
        cnt = 0
        for x in range(w):
            first_y = -1
            last_y = -1
            col_cnt = 0
            for yy in range(by0, by1):
                if ink_bytes[yy * w + x] == 255:
                    if first_y < 0:
                        first_y = yy
                    last_y = yy
                    col_cnt += 1
            if col_cnt:
                if not in_run:
                    in_run = True
                    cx0 = x
                    ymin = first_y
                    ymax = last_y
                    cnt = col_cnt
                else:
                    if first_y < ymin:
                        ymin = first_y
                    if last_y > ymax:
                        ymax = last_y
                    cnt += col_cnt
            elif in_run:
                comps.append((cx0, x, ymin, ymax + 1, cnt))
                in_run = False
        if in_run:
            comps.append((cx0, w, ymin, ymax + 1, cnt))

        glyphs: list[dict[str, Any]] = []
        for x0, x1, gy0, gy1, px_cnt in comps:
            cw = x1 - x0
            ch = gy1 - gy0
            if not (7 <= ch <= 44):
                continue
            if cw < 2 or cw > max(48, int(ch * 3.0)):
                continue
            if (cw / float(ch)) > 3.2:
                continue
            area = cw * ch
            if px_cnt < max(8, int(area * 0.10)):
                continue
            # Count rows/cols with >=2 disjoint ink runs (holes, concavities, or multi-strokes).
            # When exterior flood-fill (e.g. remove-bg blend) leaves trapped paper inside closed
            # glyph counters ('O', 'D', '日', '田', '国'), recover internal counters via luminance
            # contrast against the component's outer stroke ink.
            border_lums: list[int] = []
            comp_min_lum = 255
            comp_max_lum = 0
            for yy in range(gy0, gy1):
                row_off = yy * w
                for xx in range(x0, x1):
                    idx_p = row_off + xx
                    if ink_bytes[idx_p] != 255:
                        continue
                    lv = gray_bytes[idx_p]
                    if lv < comp_min_lum:
                        comp_min_lum = lv
                    if lv > comp_max_lum:
                        comp_max_lum = lv
                    if (
                        xx == x0
                        or xx == x1 - 1
                        or yy == gy0
                        or yy == gy1 - 1
                        or ink_bytes[idx_p - 1] == 0
                        or ink_bytes[idx_p + 1] == 0
                        or ink_bytes[idx_p - w] == 0
                        or ink_bytes[idx_p + w] == 0
                    ):
                        border_lums.append(lv)
            use_lum_counter = (comp_max_lum - comp_min_lum) >= 70 and bool(border_lums)
            stroke_lum = int(median(border_lums)) if use_lum_counter else 0

            def _is_stroke_px(idx_p: int) -> bool:
                if ink_bytes[idx_p] != 255:
                    return False
                if use_lum_counter and abs(gray_bytes[idx_p] - stroke_lum) >= 55:
                    return False
                return True

            stroke_px_cnt = 0
            multi_h_rows = 0
            for yy in range(gy0, gy1):
                row_off = yy * w
                r_runs = 0
                prev_on = False
                for xx in range(x0, x1):
                    on = _is_stroke_px(row_off + xx)
                    if on:
                        stroke_px_cnt += 1
                        if not prev_on:
                            r_runs += 1
                    prev_on = on
                if r_runs >= 2:
                    multi_h_rows += 1
            multi_v_cols = 0
            for xx in range(x0, x1):
                c_runs = 0
                prev_on = False
                for yy in range(gy0, gy1):
                    on = _is_stroke_px(yy * w + xx)
                    if on and not prev_on:
                        c_runs += 1
                    prev_on = on
                if c_runs >= 2:
                    multi_v_cols += 1
            eff_fill = (stroke_px_cnt / float(area)) if use_lum_counter else (px_cnt / float(area))
            glyphs.append(
                {
                    "x0": x0,
                    "x1": x1,
                    "y0": gy0,
                    "y1": gy1,
                    "w": cw,
                    "h": ch,
                    "px": px_cnt,
                    "fill": eff_fill,
                    "mid_y": (gy0 + gy1) * 0.5,
                    "has_strokes": (multi_h_rows >= 2 or multi_v_cols >= 2),
                }
            )

        if len(glyphs) < 3:
            continue

        runs: list[list[dict[str, Any]]] = []
        for g in glyphs:
            if not runs:
                runs.append([g])
                continue
            prev = runs[-1][-1]
            gap_x = g["x0"] - prev["x1"]
            ref_h = max(prev["h"], g["h"])
            if gap_x <= max(18, int(ref_h * 1.45)):
                runs[-1].append(g)
            else:
                runs.append([g])

        for run in runs:
            if len(run) < 3:
                continue
            med_h = float(median(g["h"] for g in run))
            if not (7.0 <= med_h <= 44.0):
                continue
            consistent = [g for g in run if 0.55 * med_h <= g["h"] <= 1.55 * med_h]
            if len(consistent) < 3:
                continue
            # Reject uniform wide solid horizontal dashed rules
            if all(g["w"] > g["h"] * 1.9 and g["fill"] > 0.88 for g in consistent):
                continue
            # Tighten inter-glyph spacing for 3-component runs so widely spaced decorative stars/dots don't pass
            gaps = [consistent[i + 1]["x0"] - consistent[i]["x1"] for i in range(len(consistent) - 1)]
            if len(consistent) == 3 and max(gaps) > max(14, int(med_h * 1.15)):
                continue
            # Require genuine multi-stroke / concave / hollow glyph structure (rejects solid circles, squares, diamonds, 4-point sparkles)
            complex_count = sum(1 for g in consistent if g["has_strokes"])
            med_fill = float(median(g["fill"] for g in consistent))
            if complex_count < max(2, math.ceil(len(consistent) * 0.20)):
                continue
            if med_fill >= 0.72 and complex_count < math.ceil(len(consistent) * 0.50):
                continue
            mids = [g["mid_y"] for g in consistent]
            if (max(mids) - min(mids)) > max(10.0, med_h * 0.75):
                continue
            span_w = consistent[-1]["x1"] - consistent[0]["x0"]
            if span_w < max(28.0, med_h * 1.6):
                continue
            run_ink = sum(g["px"] for g in consistent)
            if band_ink > 0 and (run_ink / float(band_ink)) < 0.25:
                continue
            flagged_edges.append(edge_name)
            flagged_bands.append(
                {
                    "edge": edge_name,
                    "y0": by0,
                    "y1": by1,
                    "band_height": bh,
                    "gap_px": gap_px,
                    "glyph_count": len(consistent),
                    "median_glyph_h": round(med_h, 1),
                    "span_px": span_w,
                }
            )
            break

    return {
        "has_residual_text": bool(flagged_edges),
        "edges": flagged_edges,
        "bands": flagged_bands,
    }


def _parse_hex_rgb(raw: str) -> tuple[int, int, int]:
    """Parse '#RGB' or '#RRGGBB' (with or without leading '#') into an (R, G, B) tuple."""
    s = str(raw or "").strip().lstrip("#")
    if len(s) == 3 and all(c in "0123456789abcdefABCDEF" for c in s):
        s = "".join(c * 2 for c in s)
    if len(s) != 6 or not all(c in "0123456789abcdefABCDEF" for c in s):
        raise ValueError(f"Invalid --matte-bg hex color {raw!r}; expected '#RRGGBB' or '#RGB'")
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def crop_asset(
    src_path: Path | str,
    bbox: str | list[float] | tuple[float, ...],
    out_path: Path | str,
    *,
    coord_space: str = "1920x1080",
    ratio: str | None = None,
    mask: str = "rect",
    remove_bg: str = "none",
    fade_edge: str | None = None,
    matte_bg: str | None = None,
    output_format: str = "auto",
    quality: int = 88,
    clamp: bool = False,
) -> dict[str, Any]:
    """Crop a region from a reference image and save as PNG, WebP, or opaque JPEG with optional mask/bg-removal/edge-fade/matte."""
    src_abs = Path(src_path).resolve()
    if not src_abs.is_file():
        raise FileNotFoundError(f"Source image not found: {src_abs}")

    bbox_tuple = parse_bbox(bbox)
    out_abs = Path(out_path).resolve()
    fmt_tok = (output_format or "auto").strip().lower()
    if fmt_tok == "jpeg":
        fmt_tok = "jpg"
    if fmt_tok not in ("auto", "png", "webp", "jpg"):
        raise ValueError(f"Unsupported output format: {output_format!r} (expected auto|png|webp|jpg)")
    ext_low = out_abs.suffix.lower()
    use_webp = fmt_tok == "webp" or (fmt_tok == "auto" and ext_low == ".webp")
    use_jpg = fmt_tok == "jpg" or (fmt_tok == "auto" and ext_low in (".jpg", ".jpeg"))
    if use_webp and ext_low != ".webp":
        out_abs = out_abs.with_suffix(".webp")
    elif use_jpg and ext_low not in (".jpg", ".jpeg"):
        out_abs = out_abs.with_suffix(".jpg")

    matte_rgb = _parse_hex_rgb(matte_bg) if (matte_bg and str(matte_bg).strip()) else None
    matte_hex = f"#{matte_rgb[0]:02X}{matte_rgb[1]:02X}{matte_rgb[2]:02X}" if matte_rgb is not None else None

    bg_mode = (remove_bg or "none").strip().lower()
    needs_alpha = (
        (mask or "rect").strip().lower() != "rect"
        or bg_mode not in ("none", "blend")
        or bool(fade_edge and str(fade_edge).strip())
    )

    with Image.open(src_abs) as raw:
        src_w, src_h = raw.size
        src_has_alpha = ("A" in raw.getbands()) or ("transparency" in raw.info)
        details = {}
        crop_px, r_scale = _resolve_crop_box(src_w, src_h, bbox_tuple, coord_space, ratio=ratio,
                                             clamp=clamp, details=details)
        out_abs.parent.mkdir(parents=True, exist_ok=True)
        original_px = crop_px
        blend_skip_reason: str | None = None
        if bg_mode == "blend":
            cropped, crop_px, blend_skip_reason = _blend_crop_with_meta(raw, crop_px)
            if src_has_alpha and crop_px != original_px:
                original_alpha = raw.crop(crop_px).convert("RGBA").getchannel("A")
                cropped.putalpha(ImageChops.multiply(cropped.getchannel("A"), original_alpha))
        else:
            cropped = raw.crop(crop_px)
        work = cropped.convert("RGBA") if (needs_alpha or src_has_alpha or cropped.mode == "RGBA") else cropped.convert("RGB")

    blend_fallback: str | None = None
    applied_fade_edge: str | None = None
    if work.mode == "RGBA":
        if bg_mode not in ("none", "blend"):
            work = _remove_outer_bg(work, remove_bg)
        if (mask or "rect").strip().lower() != "rect":
            work = _apply_shape_mask(work, mask, r_scale)
        if fade_edge and str(fade_edge).strip():
            work = _apply_fade_edges(work, fade_edge)
            applied_fade_edge = str(fade_edge).strip()

    has_alpha = False
    if work.mode == "RGBA":
        min_a, _ = work.getchannel("A").getextrema()
        has_alpha = bool(min_a < 255)

    # Automatic soft fade-edge fallback when blend background removal could not separate a
    # gradient/textured background (never applied to hard-edged photos/screenshots or when mask/fade_edge was explicit).
    if (
        bg_mode == "blend"
        and not has_alpha
        and (mask or "rect").strip().lower() == "rect"
        and not (fade_edge and str(fade_edge).strip())
    ):
        if blend_skip_reason == "hard_rect":
            blend_fallback = "kept_hard_rect"
        elif blend_skip_reason == "non_uniform_bg":
            x0, y0, x1, y1 = crop_px
            auto_sides: list[str] = []
            if x0 > 4:
                auto_sides.append("left:10")
            if y0 > 4:
                auto_sides.append("top:10")
            if x1 < src_w - 4:
                auto_sides.append("right:10")
            if y1 < src_h - 4:
                auto_sides.append("bottom:10")
            if auto_sides:
                auto_fade = ",".join(auto_sides)
                work = _apply_fade_edges(work.convert("RGBA"), auto_fade)
                min_a, _ = work.getchannel("A").getextrema()
                has_alpha = bool(min_a < 255)
                blend_fallback = "fade_edge"
                applied_fade_edge = auto_fade

    # Optional solid canvas matte flatten (eliminates alpha halos on uniform solid slide backgrounds)
    if matte_rgb is not None:
        if work.mode == "RGBA":
            bg_canvas = Image.new("RGBA", work.size, (*matte_rgb, 255))
            work = Image.alpha_composite(bg_canvas, work).convert("RGB")
        else:
            work = work.convert("RGB")
        has_alpha = False

    if use_jpg:
        if has_alpha:
            raise ValueError(
                "JPEG output does not support alpha transparency; pass --matte-bg '#RRGGBB' to flatten onto a canvas color, or use .png/.webp."
            )
        q = max(40, min(100, int(quality)))
        work.convert("RGB").save(out_abs, format="JPEG", quality=q, optimize=True)
    elif use_webp:
        q = max(40, min(100, int(quality)))
        work.save(out_abs, format="WEBP", quality=q, method=4)
    elif bg_mode == "none" and not needs_alpha and (work.width * work.height) <= 250_000:
        work.save(out_abs, format="PNG", optimize=True)
    else:
        work.save(out_abs, format="PNG", compress_level=1)
    bleed_edges = (
        _detect_bleed_edges(work, crop_px, src_w, src_h)
        if has_alpha and (mask or "rect").strip().lower() == "rect"
        else []
    )
    residual_text = (
        detect_residual_crop_text(work)
        if has_alpha
        else {"has_residual_text": False, "edges": [], "bands": []}
    )
    result = {
        "ok": True,
        "path": str(out_abs),
        "size": [work.width, work.height],
        "mode": work.mode,
        "has_alpha": has_alpha,
        "src_size": [src_w, src_h],
        "crop_px": list(crop_px),
        **details,
    }
    if matte_hex is not None:
        result["matte_bg"] = matte_hex
    if applied_fade_edge and bg_mode != "blend":
        result["applied_fade_edge"] = applied_fade_edge
    if bleed_edges:
        result["bleed_edges"] = bleed_edges
        result["anchor_css"] = " ".join(f"{s}: 0;" for s in bleed_edges)
    if residual_text["has_residual_text"]:
        result["residual_text_edges"] = residual_text["edges"]
        edge_str = "/".join(residual_text["edges"])
        result["residual_text_warning"] = (
            f"Detached glyph-like text band detected near {edge_str} edge; "
            "tighten --bbox away from neighboring slide text or re-extract cleanly."
        )
    if bg_mode == "blend":
        result["grown_px"] = dict(zip(_SIDES, (abs(a - b) for a, b in zip(crop_px, original_px))))
        if blend_fallback:
            result["blend_fallback"] = blend_fallback
        if applied_fade_edge:
            result["applied_fade_edge"] = applied_fade_edge
    return result


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            try:
                if not stream.isatty() and hasattr(stream, "reconfigure"):
                    stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main() -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Deterministic zero-credit Pillow cropper for extracting visual assets from reference slides."
    )
    parser.add_argument("--src", required=True, type=Path, help="Input image path (e.g. assets/reference/s4.png)")
    parser.add_argument("--clamp", action="store_true", help="Explicitly intersect an out-of-bounds bbox with the image")
    parser.add_argument("--bbox", required=True, type=str, help="Crop bounding box 'x,y,w,h'")
    parser.add_argument(
        "--coord-space",
        default="1920x1080",
        choices=_COORD_SPACE_CHOICES,
        help="Coordinate system for --bbox (default: 1920x1080; also accepts 1080x1440, 1080x1920, 1440x1440, 16:9, 3:4, 9:16, 1:1, canvas, native, pct)",
    )
    parser.add_argument(
        "--ratio",
        "--aspect-ratio",
        dest="ratio",
        default=None,
        type=str,
        help="Optional canvas aspect ratio override (16:9, 3:4, 9:16, 1:1)",
    )
    parser.add_argument("--out", required=True, type=Path, help="Output PNG path")
    parser.add_argument(
        "--mask",
        default="rect",
        type=str,
        help="Alpha shape mask: rect | circle | pill | rounded:R (default: rect)",
    )
    parser.add_argument(
        "--remove-bg",
        default="none",
        choices=["none", "auto", "white", "black", "blend"],
        help="Remove a neutral border or blend the surrounding page into transparency (default: none)",
    )
    parser.add_argument(
        "--fade-edge",
        default=None,
        type=str,
        help="Optional comma-separated edge alpha fade, e.g. 'bottom:30' or 'bottom:28,left:15'",
    )
    parser.add_argument(
        "--matte-bg",
        default=None,
        type=str,
        help="Optional solid canvas hex color (e.g. '#F5F7FA') to composite alpha onto, producing an opaque RGB image without Keynote/PowerPoint alpha halos",
    )
    parser.add_argument(
        "--format",
        dest="output_format",
        default="auto",
        choices=["auto", "png", "webp", "jpg", "jpeg"],
        help="Output image format: auto (follows --out extension), png, webp, or jpg (default: auto)",
    )
    parser.add_argument(
        "--quality",
        default=88,
        type=int,
        help="Encoding quality 40-100 when saving .webp or .jpg (default: 88)",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON result to stdout")
    # argparse mistakes e.g. "-5,0,10,20" for an option.
    argv = sys.argv[1:]
    if "--bbox" in argv:
        i = argv.index("--bbox")
        if i+1 < len(argv) and re.match(r"^-([0-9]|\.)", argv[i+1]):
            argv[i:i+2] = ["--bbox="+argv[i+1]]
    args = parser.parse_args(argv)

    try:
        res = crop_asset(
            src_path=args.src,
            bbox=args.bbox,
            clamp=args.clamp,
            out_path=args.out,
            coord_space=args.coord_space,
            ratio=args.ratio,
            mask=args.mask,
            remove_bg=args.remove_bg,
            fade_edge=args.fade_edge,
            matte_bg=args.matte_bg,
            output_format=args.output_format,
            quality=args.quality,
        )
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc), **getattr(exc, "details", {})}, ensure_ascii=False))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(
            f"crop_asset: ok=True size={res['size'][0]}x{res['size'][1]} "
            f"requested_bbox={res['requested_bbox']} actual_crop_px={res['actual_crop_px']} "
            f"mode={res['mode']} has_alpha={res['has_alpha']} out={res['path']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
