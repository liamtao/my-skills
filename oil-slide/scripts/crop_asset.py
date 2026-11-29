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


def _resolve_crop_box(
    src_w: int,
    src_h: int,
    bbox: tuple[float, float, float, float],
    coord_space: str,
    *,
    ratio: str | None = None,
) -> tuple[tuple[int, int, int, int], float]:
    """Map bbox from coord_space into clamped native (x0, y0, x1, y1) pixels and return (box, radius_scale)."""
    x, y, w, h = bbox
    cs = (coord_space or "1920x1080").strip().lower().replace("×", "x").replace("/", ":")
    if cs == "native":
        x0 = round(x)
        y0 = round(y)
        x1 = round(x + w)
        y1 = round(y + h)
        r_scale = 1.0
    elif cs == "pct":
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

    x0 = max(0, min(src_w - 1, x0))
    y0 = max(0, min(src_h - 1, y0))
    x1 = max(x0 + 1, min(src_w, x1))
    y1 = max(y0 + 1, min(src_h, y1))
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

    return background


def _blend_boundary(box: _Box | list[int], side: int, step: int = 1) -> Iterator[tuple[int, int]]:
    left, top, right, bottom = box
    if side % 2 == 0:
        x = left if side == 0 else right - 1
        return ((x, y) for y in range(top, bottom, step))
    y = top if side == 1 else bottom - 1
    return ((x, y) for x in range(left, right, step))


def _color_distance(a: _Color, b: _Color) -> int:
    return max(abs(r - s) for r, s in zip(a, b))


def _has_blend_background(rgb: Image.Image, box: _Box, limits: list[int], background: _Background) -> bool:
    """Look for paper or a smooth falloff into paper at the requested border."""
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
        return False
    return matches >= 0.15 * count or matches + falls_off >= 0.5 * count


def _blend_exterior(rgb: Image.Image, background: Image.Image) -> tuple[bytearray, bytes]:
    """Flood through smoothly varying background, shadow and glow pixels."""
    width, height = rgb.size
    differences = ImageChops.difference(rgb, background)
    r, g, b = differences.split()
    distance = ImageChops.lighter(ImageChops.lighter(r, g), b).tobytes()
    source = rgb.tobytes()
    paper = background.tobytes()
    r, g, b = rgb.split()
    white_core = ImageChops.darker(ImageChops.darker(r, g), b).filter(ImageFilter.MinFilter(3)).tobytes()
    exterior = bytearray(width * height)
    queue = deque()

    def enqueue(index: int, previous: int | None) -> None:
        if exterior[index] or distance[index] > 80:
            return
        current = index * 3
        if white_core[index] >= 253 and all(
            a - b >= 2 for a, b in zip(source[current:current + 3], paper[current:current + 3])
        ):
            return
        if distance[index] > _BLEND_NOISE or (previous is not None and distance[previous // 3] > _BLEND_NOISE):
            actual = source[current:current + 3]
            base = paper[current:current + 3]
            # Preserve white details on light paper even across low-contrast edges.
            if min(actual) >= 250 and sum(actual) - sum(base) >= 12:
                return
            if previous is not None:
                change = [abs(a - b) for a, b in zip(actual, source[previous:previous + 3])]
                if max(change) > 9 or sum(change) > 17:
                    return
        exterior[index] = 255
        queue.append(index)

    for side in range(4):
        for x, y in _blend_boundary((0, 0, width, height), side):
            index = y * width + x
            if distance[index] <= 10:
                enqueue(index, None)
    while queue:
        index = queue.popleft()
        x = index % width
        previous = index * 3
        if x:
            enqueue(index - 1, previous)
        if x < width - 1:
            enqueue(index + 1, previous)
        if index >= width:
            enqueue(index - width, previous)
        if index < width * (height - 1):
            enqueue(index + width, previous)
    if exterior.count(255) > 0.75 * len(exterior):
        # Low-contrast subjects can leak at a short gap in their outline.
        # Keep interiors enclosed once those gaps are closed, without using
        # the outlines themselves as part of the opaque subject.
        closed = _enclosed_blend_interior(rgb)
        exterior = bytearray(ImageChops.subtract(Image.frombytes("L", rgb.size, bytes(exterior)), closed).tobytes())
    return exterior, distance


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
    ImageDraw.floodfill(padded, (0, 0), 128)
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
    # coherent non-background run on each side.
    smoothed = rgb.filter(ImageFilter.BoxBlur(1)).load()
    grown = list(original)
    for side, limit in enumerate(limits):
        if not limit:
            continue
        direction = -1 if side < 2 else 1
        quiet = 0
        for amount in range(limit + 1):
            probe = list(original)
            probe[side] += direction * amount
            run = 0
            for x, y in _blend_boundary(probe, side):
                distance = _color_distance(smoothed[x, y], background(x, y))
                run = run + 1 if distance > _BLEND_NOISE + 1 else 0
                if run >= 4:
                    break
            quiet = 0 if run >= 4 else quiet + 1
            if quiet == 1 and amount == 0:
                break
            grown[side] = probe[side]
            if quiet > _BLEND_FADE:
                break

    return tuple(grown)


def _blend_margin_fill(rgb: Image.Image, known: Image.Image, x: int, y: int, background: _Color) -> _Color:
    """Interpolate nearby exterior colors across a removed mark in the margin."""
    samples = []
    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        for distance in range(1, 49):
            nx, ny = x + dx * distance, y + dy * distance
            if not (0 <= nx < rgb.width and 0 <= ny < rgb.height):
                break
            if known.getpixel((nx, ny)):
                samples.append((rgb.getpixel((nx, ny)), 1 / distance))
                break
    if not samples:
        return background
    total = sum(weight for _, weight in samples)
    return tuple(round(sum(color[i] * weight for color, weight in samples) / total) for i in range(3))


def _blend_crop(raw: Image.Image, original: _Box) -> tuple[Image.Image, _Box]:
    """Crop against the surrounding page and return the crop and final box."""
    left, top, right, bottom = original
    width, height = right - left, bottom - top
    crop = raw.crop(original)
    if min(width, height) < 4 or crop.convert("RGBA").getchannel("A").getextrema()[0] < 255:
        return crop, original

    rgb = raw.convert("RGB")
    room = (left, top, rgb.width - right, rgb.height - bottom)
    limits = [min(96, round(span * 0.15), space) for span, space in zip((width, height, width, height), room)]
    background = _blend_background(rgb, original, limits)
    if not _has_blend_background(rgb, original, limits, background):
        # A full-rectangle photo or screenshot has no paper reaching its border.
        return crop, original

    final = _grow_blend_box(rgb, original, limits, background)
    local = rgb.crop(final)
    background_bytes = bytearray()
    for y in range(final[1], final[3]):
        for x in range(final[0], final[2]):
            background_bytes.extend(background(x, y))
    paper = Image.frombytes("RGB", local.size, bytes(background_bytes))
    exterior, distances = _blend_exterior(local, paper)
    if not any(exterior):
        return crop, original

    width, height = local.size
    detached = None
    if final != original:
        # Discard unrelated marks that enter the grown margin without touching
        # the requested box (for example, neighboring slide text).
        solids = ImageChops.invert(Image.frombytes("L", local.size, bytes(exterior)))
        requested = (left - final[0], top - final[1], right - final[0], bottom - final[1])
        solids.paste(255, requested)
        ImageDraw.floodfill(solids, requested[:2], 128)
        detached = solids.point(lambda value: 255 if value == 255 else 0).filter(ImageFilter.MaxFilter(7))
        detached.paste(0, requested)
        if detached.getbbox():
            # Interpolate the surrounding halo through excluded marks so the
            # transparent result does not have text-shaped holes.
            known = ImageChops.multiply(
                Image.frombytes("L", local.size, bytes(exterior)), ImageChops.invert(detached)
            )

    out = local.convert("RGBA")
    pixels = out.load()
    base = paper.load()
    excluded = detached.tobytes() if detached else bytes(width * height)
    for index, outside in enumerate(exterior):
        y, x = divmod(index, width)
        if excluded[index]:
            fill = _blend_margin_fill(local, known, x, y, base[x, y])
            pixels[x, y] = _blend_color(fill, base[x, y])
        elif outside:
            pixels[x, y] = (0, 0, 0, 0) if distances[index] <= _BLEND_NOISE else _blend_color(pixels[x, y][:3], base[x, y])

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
                if exterior[y * width + x] or excluded[y * width + x]:
                    factor = offset / soft_span
                    factor = factor * factor * (3 - 2 * factor)
                else:
                    factor = min(1.0, offset / _BLEND_FADE)
                pixels[x, y] = (r, g, b, round(a * factor))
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
    alpha_bytes = bytearray(alpha.tobytes())
    for y in range(h):
        rm = row_mult[y]
        row_off = y * w
        if rm <= 0.0:
            for x in range(w):
                alpha_bytes[row_off + x] = 0
        elif rm < 0.9999:
            for x in range(w):
                alpha_bytes[row_off + x] = int(round(alpha_bytes[row_off + x] * rm * col_mult[x]))
        else:
            for x in range(w):
                cm = col_mult[x]
                if cm < 0.9999:
                    alpha_bytes[row_off + x] = int(round(alpha_bytes[row_off + x] * cm))

    new_alpha = Image.frombytes("L", (w, h), bytes(alpha_bytes))
    out = rgba.copy()
    out.putalpha(new_alpha)
    return out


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
) -> dict[str, Any]:
    """Crop a region from a reference image and save as a crisp PNG with optional mask/bg-removal/edge-fade."""
    src_abs = Path(src_path).resolve()
    if not src_abs.is_file():
        raise FileNotFoundError(f"Source image not found: {src_abs}")

    bbox_tuple = parse_bbox(bbox)
    out_abs = Path(out_path).resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)

    bg_mode = (remove_bg or "none").strip().lower()
    needs_alpha = (
        (mask or "rect").strip().lower() != "rect"
        or bg_mode not in ("none", "blend")
        or bool(fade_edge and str(fade_edge).strip())
    )

    with Image.open(src_abs) as raw:
        src_w, src_h = raw.size
        src_has_alpha = ("A" in raw.getbands()) or ("transparency" in raw.info)
        crop_px, r_scale = _resolve_crop_box(src_w, src_h, bbox_tuple, coord_space, ratio=ratio)
        original_px = crop_px
        if bg_mode == "blend":
            cropped, crop_px = _blend_crop(raw, crop_px)
            if src_has_alpha and crop_px != original_px:
                original_alpha = raw.crop(crop_px).convert("RGBA").getchannel("A")
                cropped.putalpha(ImageChops.multiply(cropped.getchannel("A"), original_alpha))
        else:
            cropped = raw.crop(crop_px)
        work = cropped.convert("RGBA") if (needs_alpha or src_has_alpha or cropped.mode == "RGBA") else cropped.convert("RGB")

    if work.mode == "RGBA":
        if bg_mode not in ("none", "blend"):
            work = _remove_outer_bg(work, remove_bg)
        if (mask or "rect").strip().lower() != "rect":
            work = _apply_shape_mask(work, mask, r_scale)
        if fade_edge and str(fade_edge).strip():
            work = _apply_fade_edges(work, fade_edge)

    has_alpha = False
    if work.mode == "RGBA":
        min_a, _ = work.getchannel("A").getextrema()
        has_alpha = bool(min_a < 255)

    work.save(out_abs, format="PNG", optimize=True)
    result = {
        "ok": True,
        "path": str(out_abs),
        "size": [work.width, work.height],
        "mode": work.mode,
        "has_alpha": has_alpha,
        "src_size": [src_w, src_h],
        "crop_px": list(crop_px),
    }
    if bg_mode == "blend":
        result["grown_px"] = dict(zip(_SIDES, (abs(a - b) for a, b in zip(crop_px, original_px))))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic zero-credit Pillow cropper for extracting visual assets from reference slides."
    )
    parser.add_argument("--src", required=True, type=Path, help="Input image path (e.g. assets/reference/s4.png)")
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
    parser.add_argument("--json", action="store_true", help="Print JSON result to stdout")
    args = parser.parse_args()

    try:
        res = crop_asset(
            src_path=args.src,
            bbox=args.bbox,
            out_path=args.out,
            coord_space=args.coord_space,
            ratio=args.ratio,
            mask=args.mask,
            remove_bg=args.remove_bg,
            fade_edge=args.fade_edge,
        )
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(
            f"crop_asset: ok=True size={res['size'][0]}x{res['size'][1]} "
            f"mode={res['mode']} has_alpha={res['has_alpha']} out={res['path']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
