#!/usr/bin/env python3
"""Fast local Pixel Eyedropper & 1920x1080 Coordinate Layout Skeleton extractor.

Runs locally via Pillow in < 0.5s (0 LLM/image credits) on 16:9 reference slides
(e.g. assets/reference/s1..sN.png) and emits a compact `verify/layout-skeleton.json`
mapped directly to exact 1920x1080 pixel coordinates:
  - exact background hex (edge-clustered, immune to right-edge photo bleed)
  - subtle gradient detection (base_hex, glow_hex, focus_xy_pct)
  - primary ink hex, accent hex, top palette colors, light/dark polarity
  - header logo & page-number bounding boxes + deck-wide header_lock
  - left vs right content bounding boxes + vertical split gutter + right visual bleed
  - horizontal content bands + estimated headline height (px at 1920x1080) + hero KPI height

CLI:
    python3 scripts/measure_slide_layout.py --ref-dir assets/reference --out verify/layout-skeleton.json --json
    python3 scripts/measure_slide_layout.py s1.png s2.png --out verify/layout-skeleton.json --json
"""
from __future__ import annotations

import argparse
import colorsys
import json
import math
import re
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageFilter, ImageStat

from reference_images import discover_reference_images, numbered_reference_images

CANVAS_W = 1920
CANVAS_H = 1080
# Exact 1:4 working resolution -> every 1px maps cleanly to 4px at canvas resolution
WORK_W = 480
WORK_H = 270
SCALE = 4

_CANVAS_BY_RATIO: dict[str, tuple[int, int, str]] = {
    "16:9": (1920, 1080, "16:9"),
    "3:4": (1080, 1440, "3:4"),
    "9:16": (1080, 1920, "9:16"),
    "1:1": (1440, 1440, "1:1"),
    "1920x1080": (1920, 1080, "16:9"),
    "1080x1440": (1080, 1440, "3:4"),
    "1080x1920": (1080, 1920, "9:16"),
    "1440x1440": (1440, 1440, "1:1"),
}


def resolve_measure_canvas(
    src_w: int,
    src_h: int,
    *,
    ratio: str | None = None,
    canvas_width: int | None = None,
    canvas_height: int | None = None,
) -> tuple[int, int, str]:
    """Resolve target (canvas_w, canvas_h, ratio_str) from explicit args or reference image aspect ratio."""
    if canvas_width is not None and canvas_height is not None and int(canvas_width) > 0 and int(canvas_height) > 0:
        cw, ch = int(canvas_width), int(canvas_height)
        preset = _CANVAS_BY_RATIO.get(f"{cw}x{ch}")
        return (cw, ch, preset[2] if preset else f"{cw}:{ch}")
    if ratio:
        tok = str(ratio).strip().lower().replace("×", "x").replace("/", ":")
        if tok in _CANVAS_BY_RATIO:
            return _CANVAS_BY_RATIO[tok]
        m = re.fullmatch(r"(\d+)\s*x\s*(\d+)", tok)
        if m and int(m.group(1)) > 0 and int(m.group(2)) > 0:
            cw, ch = int(m.group(1)), int(m.group(2))
            preset = _CANVAS_BY_RATIO.get(f"{cw}x{ch}")
            return (cw, ch, preset[2] if preset else f"{cw}:{ch}")
        raise ValueError(f"Unsupported ratio: {ratio!r} (expected '16:9', '3:4', '9:16', '1:1', or 'WxH')")
    if (CANVAS_W, CANVAS_H) != (1920, 1080):
        cw, ch = int(CANVAS_W), int(CANVAS_H)
        preset = _CANVAS_BY_RATIO.get(f"{cw}x{ch}")
        return (cw, ch, preset[2] if preset else f"{cw}:{ch}")
    if src_w > 0 and src_h > 0:
        aspect = float(src_w) / float(src_h)
        if aspect >= 1.18:
            return (1920, 1080, "16:9")
        if aspect >= 0.88:
            return (1440, 1440, "1:1")
        if aspect >= 0.65:
            return (1080, 1440, "3:4")
        return (1080, 1920, "9:16")
    return (1920, 1080, "16:9")


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def _rgb_dist(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _luminance(rgb: tuple[int, int, int]) -> float:
    return (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]) / 255.0


def _bbox_to_dict(bbox: tuple[int, int, int, int] | None, ox: int = 0, oy: int = 0) -> dict[str, int] | None:
    if not bbox:
        return None
    x0, y0, x1, y1 = bbox
    return {
        "x": (x0 + ox) * SCALE,
        "y": (y0 + oy) * SCALE,
        "w": max(0, (x1 - x0) * SCALE),
        "h": max(0, (y1 - y0) * SCALE),
    }


def _sample_patch(im: Image.Image, x0: int, y0: int, w: int, h: int) -> dict[str, Any]:
    cx0 = max(0, min(im.width - 1, int(x0)))
    cy0 = max(0, min(im.height - 1, int(y0)))
    cx1 = max(cx0 + 1, min(im.width, int(x0 + w)))
    cy1 = max(cy0 + 1, min(im.height, int(y0 + h)))
    crop = im.crop((cx0, cy0, cx1, cy1))
    stat = ImageStat.Stat(crop)
    med = tuple(int(round(v)) for v in stat.median[:3])
    max_std = float(max(stat.stddev[:3]))
    cx_pct = round(100.0 * (cx0 + (cx1 - cx0) / 2.0) / im.width, 1)
    cy_pct = round(100.0 * (cy0 + (cy1 - cy0) / 2.0) / im.height, 1)
    return {
        "rgb": med,
        "std": round(max_std, 2),
        "cx_pct": cx_pct,
        "cy_pct": cy_pct,
        "rect_work": (cx0, cy0, cx1, cy1),
    }


def _patch_texture_energy(
    src_rgb: Image.Image,
    rect_work: tuple[int, int, int, int],
    work_size: tuple[int, int] | None = None,
) -> float:
    """High-pass residual std abs(patch - GaussianBlur(r=2)) on native-resolution background patch."""
    x0, y0, x1, y1 = rect_work
    ww, wh = work_size if work_size is not None else (WORK_W, WORK_H)
    sx = src_rgb.width / float(max(1, ww))
    sy = src_rgb.height / float(max(1, wh))
    rx0 = max(0, int(round(x0 * sx)))
    ry0 = max(0, int(round(y0 * sy)))
    rx1 = min(src_rgb.width, max(rx0 + 4, int(round(x1 * sx))))
    ry1 = min(src_rgb.height, max(ry0 + 4, int(round(y1 * sy))))

    # Pad by 4px before GaussianBlur(r=2) so smooth linear ramps don't pick up edge clamping artifacts
    pad = 4
    px0 = max(0, rx0 - pad)
    py0 = max(0, ry0 - pad)
    px1 = min(src_rgb.width, rx1 + pad)
    py1 = min(src_rgb.height, ry1 + pad)
    padded = src_rgb.crop((px0, py0, px1, py1))
    blurred = padded.filter(ImageFilter.GaussianBlur(radius=2))
    diff = ImageChops.difference(padded, blurred)
    inner = diff.crop((rx0 - px0, ry0 - py0, rx1 - px0, ry1 - py0))
    if inner.width < 2 or inner.height < 2:
        return 0.0
    stat = ImageStat.Stat(inner)
    # High-pass residual std (use max across RGB channels so colored grain isn't diluted)
    return float(max(stat.stddev[:3]))


def _compute_bg_hue_spread(patches: list[dict[str, Any]]) -> float:
    """Chroma-weighted pairwise circular hue spread detecting multi-hue aurora/nebula lighting."""
    hsv_list: list[tuple[float, float, int]] = []
    for p in patches:
        r, g, b = p["rgb"]
        chroma = max(r, g, b) - min(r, g, b)
        h, s, _ = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        if s >= 0.035 and chroma >= 9:
            hsv_list.append((h, s, chroma))

    max_spread = 0.0
    for i in range(len(hsv_list)):
        hi, si, _ = hsv_list[i]
        for j in range(i + 1, len(hsv_list)):
            hj, sj, _ = hsv_list[j]
            dh = min(abs(hi - hj), 1.0 - abs(hi - hj))
            weight = min(1.0, math.sqrt(si * sj) * 2.5)
            spread = dh * weight
            if spread > max_spread:
                max_spread = spread
    return round(max_spread, 4)


def _extract_background_and_gradient(im: Image.Image, raw_rgb: Image.Image | None = None) -> dict[str, Any]:
    """Detect clean canvas background hex, tonal gradient, texture energy, hue spread, and backdrop advice."""
    ww, wh = im.width, im.height

    def _wx(v: int) -> int:
        return round(v * ww / 480)

    def _wy(v: int) -> int:
        return round(v * wh / 270)

    def _ww(v: int) -> int:
        return max(4, round(v * ww / 480))

    def _wh(v: int) -> int:
        return max(4, round(v * wh / 270))

    # Perimeter patches avoiding logo (top-left inner) and page number (top-right inner), proportional to (ww, wh)
    edge_w = max(4, min(8, _ww(10)))
    right_x = max(0, ww - edge_w - max(1, _wx(2)))
    margin_specs = [
        ("left_top", _wx(2), _wy(42), edge_w, _wh(26)),
        ("left_mid", _wx(2), _wy(122), edge_w, _wh(26)),
        ("left_bot", _wx(2), _wy(204), edge_w, _wh(26)),
        ("top_left_corner", _wx(2), _wy(2), _ww(16), _wh(10)),
        ("top_mid", _wx(220), _wy(2), _ww(40), _wh(10)),
        ("bot_left", _wx(24), _wy(254), _ww(36), _wh(12)),
        ("bot_mid", _wx(220), _wy(254), _ww(40), _wh(12)),
        ("bot_right", _wx(420), _wy(254), _ww(36), _wh(12)),
        ("right_top", right_x, _wy(42), edge_w, _wh(26)),
        ("right_mid", right_x, _wy(122), edge_w, _wh(26)),
        ("right_bot", right_x, _wy(204), edge_w, _wh(26)),
    ]
    edge_patches = []
    for name, x0, y0, w, h in margin_specs:
        p = _sample_patch(im, x0, y0, w, h)
        p["name"] = name
        p["is_left_or_margin"] = name.startswith(("left_", "top_", "bot_left", "bot_mid"))
        edge_patches.append(p)

    # Prefer smooth patches (excludes textured photo bleed along edges)
    smooth_edges = [p for p in edge_patches if p["std"] <= 18.0]
    if len(smooth_edges) < 3:
        smooth_edges = sorted(edge_patches, key=lambda p: p["std"])[:5]

    # Cluster smooth edge patches within Euclidean RGB <= 30
    best_cluster: list[dict[str, Any]] = []
    best_score = -1.0
    for seed in smooth_edges:
        cluster = [p for p in smooth_edges if _rgb_dist(seed["rgb"], p["rgb"]) <= 30.0]
        # Slight tie-break preference for left/top/bottom margins (cover right bleed safety)
        score = len(cluster) + 0.15 * sum(1 for p in cluster if p["is_left_or_margin"])
        if score > best_score:
            best_score = score
            best_cluster = cluster

    bg_rgb = (
        int(round(statistics.median(p["rgb"][0] for p in best_cluster))),
        int(round(statistics.median(p["rgb"][1] for p in best_cluster))),
        int(round(statistics.median(p["rgb"][2] for p in best_cluster))),
    )
    bg_std = float(statistics.median(p["std"] for p in best_cluster)) if best_cluster else 6.0
    polarity = "light" if _luminance(bg_rgb) >= 0.5 else "dark"

    # Perimeter-only gradient delta (immune to interior shaded chart boxes/cards)
    edge_grad_candidates = [p for p in smooth_edges if _rgb_dist(p["rgb"], bg_rgb) <= 58.0]
    edge_delta = 0.0
    for i in range(len(edge_grad_candidates)):
        for j in range(i + 1, len(edge_grad_candidates)):
            d = _rgb_dist(edge_grad_candidates[i]["rgb"], edge_grad_candidates[j]["rgb"])
            if d > edge_delta:
                edge_delta = d

    # High-pass background texture energy on the cleanest background patches
    # (sorting by patch std excludes perimeter strips that accidentally graze tight-margin text/hairlines)
    tex_src = raw_rgb if raw_rgb is not None else im
    tex_patches = best_cluster if best_cluster else smooth_edges
    clean_tex_patches = sorted(tex_patches, key=lambda p: p["std"])[: max(2, (len(tex_patches) + 1) // 2)]
    tex_energies = [_patch_texture_energy(tex_src, p["rect_work"], work_size=(ww, wh)) for p in clean_tex_patches]
    bg_texture_energy = round(float(statistics.median(tex_energies)) if tex_energies else 0.0, 2)

    # Also sample interior 3x3 smooth patches to detect radial/linear background gradients
    # Skip interior tint sampling on flat uniform-edge light canvases so shaded chart boxes/cards
    # on pure white slides are never mistaken for a full-bleed atmospheric gradient.
    interior_patches: list[dict[str, Any]] = []
    skip_light_interior_boxes = polarity == "light" and edge_delta < 10.0 and bg_texture_energy < 1.2
    if not skip_light_interior_boxes:
        for gy in (_wy(48), _wy(128), _wy(208)):
            for gx in (_wx(84), _wx(224), _wx(364)):
                p = _sample_patch(im, gx, gy, _ww(28), _wh(22))
                if p["std"] <= max(14.0, bg_std + 6.0) and _rgb_dist(p["rgb"], bg_rgb) <= 58.0:
                    interior_patches.append(p)

    grad_candidates = edge_grad_candidates + interior_patches
    max_delta = 0.0
    base_patch = best_cluster[0] if best_cluster else smooth_edges[0]
    glow_patch = base_patch
    for i in range(len(grad_candidates)):
        for j in range(i + 1, len(grad_candidates)):
            d = _rgb_dist(grad_candidates[i]["rgb"], grad_candidates[j]["rgb"])
            if d > max_delta:
                max_delta = d
                a, b = grad_candidates[i], grad_candidates[j]
                if _luminance(a["rgb"]) <= _luminance(b["rgb"]):
                    base_patch, glow_patch = a, b
                else:
                    base_patch, glow_patch = b, a

    # Multi-hue lighting spread across smooth background patches (including broader smooth edges for aurora)
    hue_candidates = list(smooth_edges) + list(interior_patches)
    bg_hue_spread = _compute_bg_hue_spread(hue_candidates)

    has_gradient = max_delta >= 12.0
    bg_gradient: dict[str, Any] | None = None
    if has_gradient:
        bg_gradient = {
            "base_hex": _rgb_to_hex(base_patch["rgb"]),
            "glow_hex": _rgb_to_hex(glow_patch["rgb"]),
            "delta_rgb": round(max_delta, 1),
            "focus_xy_pct": [glow_patch["cx_pct"], glow_patch["cy_pct"]],
        }

    if max_delta >= 24.0 or bg_texture_energy >= 1.8 or bg_hue_spread >= 0.08:
        backdrop_recommendation = "clean_backdrop_plate"
    elif has_gradient:
        backdrop_recommendation = "css_micro_gradient"
    else:
        backdrop_recommendation = "flat_solid"

    return {
        "bg_rgb": bg_rgb,
        "bg_hex": _rgb_to_hex(bg_rgb),
        "bg_std": round(bg_std, 2),
        "polarity": polarity,
        "has_gradient": has_gradient,
        "bg_gradient": bg_gradient,
        "gradient_delta": round(max_delta, 1),
        "bg_texture_energy": bg_texture_energy,
        "bg_hue_spread": bg_hue_spread,
        "backdrop_recommendation": backdrop_recommendation,
    }


def _extract_ink_and_accent(
    raw_im: Image.Image,
    bg_rgb: tuple[int, int, int],
    polarity: str,
    work_size: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Sample native pixels (no bilinear blur) to extract primary ink, accent hex, and top palette."""
    ww, wh = work_size if work_size is not None else (WORK_W, WORK_H)
    # Subsample with NEAREST so thin dark text strokes & accent bars keep crisp true RGB values
    small = raw_im.resize((max(60, ww // 2), max(60, wh // 2)), Image.Resampling.NEAREST)
    buf = small.tobytes()
    bg_lum = _luminance(bg_rgb)
    bg_h, bg_s, _ = colorsys.rgb_to_hsv(bg_rgb[0] / 255.0, bg_rgb[1] / 255.0, bg_rgb[2] / 255.0)

    # Quantize to 12-step bins for crisp dominant clusters
    bin_counts: Counter[tuple[int, int, int]] = Counter()
    bin_sums: dict[tuple[int, int, int], list[int]] = {}
    ink_bins: Counter[tuple[int, int, int]] = Counter()
    accent_bins: Counter[tuple[int, int, int]] = Counter()

    total_px = len(buf) // 3
    for idx in range(0, len(buf), 3):
        r, g, b = buf[idx], buf[idx + 1], buf[idx + 2]
        dist_bg = _rgb_dist((r, g, b), bg_rgb)
        if dist_bg < 28.0:
            continue
        key = ((r // 12) * 12, (g // 12) * 12, (b // 12) * 12)
        bin_counts[key] += 1
        acc = bin_sums.get(key)
        if acc is None:
            bin_sums[key] = [r, g, b, 1]
        else:
            acc[0] += r
            acc[1] += g
            acc[2] += b
            acc[3] += 1

        lum = _luminance((r, g, b))
        hue, sat, val = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        contrast = (bg_lum - lum) if polarity == "light" else (lum - bg_lum)

        # High-contrast ink (strong luminance contrast from background)
        if contrast >= 0.45 and sat <= 0.65:
            ink_bins[key] += 1

        # Distinct brand accent: non-neutral chroma, visibly distinct from both paper tint & shadow
        hue_diff = min(abs(hue - bg_h), 1.0 - abs(hue - bg_h))
        if sat >= 0.28 and val >= 0.22 and dist_bg >= 48.0 and (hue_diff >= 0.05 or sat >= bg_s + 0.22):
            accent_bins[key] += 1

    def _mean_rgb(k: tuple[int, int, int]) -> tuple[int, int, int]:
        s = bin_sums[k]
        c = max(1, s[3])
        return (round(s[0] / c), round(s[1] / c), round(s[2] / c))

    # Primary ink: pick darkest (light mode) or brightest (dark mode) among top high-contrast ink clusters
    if ink_bins:
        top_inks = [_mean_rgb(k) for k, _ in ink_bins.most_common(5)]
        if polarity == "light":
            ink_rgb = min(top_inks, key=_luminance)
        else:
            ink_rgb = max(top_inks, key=_luminance)
    else:
        ink_rgb = (24, 30, 26) if polarity == "light" else (244, 247, 251)

    # Primary accent: strongest saturated cluster separated from bg and primary ink
    accent_rgb: tuple[int, int, int] | None = None
    best_accent_score = -1.0
    for k, cnt in accent_bins.most_common(16):
        cand = _mean_rgb(k)
        hue, sat, val = colorsys.rgb_to_hsv(cand[0] / 255.0, cand[1] / 255.0, cand[2] / 255.0)
        ink_sep = 1.0 if _rgb_dist(cand, ink_rgb) >= 34.0 else 0.4
        hue_bonus = 1.35 if min(abs(hue - bg_h), 1.0 - abs(hue - bg_h)) >= 0.08 else 0.75
        score = math.sqrt(cnt) * (0.3 + sat * 1.6) * (0.4 + 0.6 * val) * ink_sep * hue_bonus
        if score > best_accent_score:
            best_accent_score = score
            accent_rgb = cand

    if accent_rgb is None:
        accent_rgb = ink_rgb

    # Top distinct non-background palette swatches (up to 4)
    palette_top: list[dict[str, Any]] = []
    chosen_rgbs: list[tuple[int, int, int]] = [bg_rgb]
    for k, cnt in bin_counts.most_common(48):
        cand = _mean_rgb(k)
        if all(_rgb_dist(cand, prev) >= 36.0 for prev in chosen_rgbs):
            chosen_rgbs.append(cand)
            palette_top.append({"hex": _rgb_to_hex(cand), "pct": round(100.0 * cnt / total_px, 1)})
            if len(palette_top) >= 4:
                break

    return {
        "ink_hex": _rgb_to_hex(ink_rgb),
        "accent_hex": _rgb_to_hex(accent_rgb),
        "palette_top": palette_top,
    }


def _build_masks(
    im: Image.Image,
    bg_rgb: tuple[int, int, int],
    polarity: str,
    bg_std: float,
    gradient_delta: float,
) -> tuple[Image.Image, Image.Image]:
    """Return (fg_mask, ink_mask) as 1-channel 0/255 images at WORK_W x WORK_H."""
    bg_im = Image.new("RGB", im.size, bg_rgb)
    diff = ImageChops.difference(im, bg_im)
    r_d, g_d, b_d = diff.split()
    max_d = ImageChops.lighter(ImageChops.lighter(r_d, g_d), b_d)

    # Adaptive foreground threshold clears paper grain & gentle gradients
    fg_thresh = int(min(44, max(24, round(18 + bg_std * 1.4), round(gradient_delta + 8))))
    fg_mask = max_d.point(lambda v: 255 if v > fg_thresh else 0)

    # High-contrast ink mask for crisp text-line & headline-height measurement
    gray = im.convert("L")
    bg_l = int(round(_luminance(bg_rgb) * 255.0))
    if polarity == "light":
        ink_cut = max(20, bg_l - 62)
        ink_mask = gray.point(lambda v: 255 if v < ink_cut else 0)
    else:
        ink_cut = min(235, bg_l + 62)
        ink_mask = gray.point(lambda v: 255 if v > ink_cut else 0)

    return fg_mask, ink_mask


def _row_and_col_counts(mask: Image.Image, x0: int, y0: int, x1: int, y1: int) -> tuple[list[int], list[int]]:
    crop = mask.crop((x0, y0, x1, y1))
    w, h = crop.size
    data = crop.tobytes()
    row_counts = [0] * h
    col_counts = [0] * w
    for y in range(h):
        row_slice = data[y * w : (y + 1) * w]
        cnt = 0
        for x, val in enumerate(row_slice):
            if val:
                cnt += 1
                col_counts[x] += 1
        row_counts[y] = cnt
    return row_counts, col_counts


def _extract_bands(counts: list[int], min_val: int, min_gap: int, min_span: int) -> list[tuple[int, int]]:
    """Find contiguous [start, end) intervals where count >= min_val, merging tiny gaps < min_gap."""
    raw: list[tuple[int, int]] = []
    in_seg = False
    start = 0
    for i, c in enumerate(counts):
        if c >= min_val and not in_seg:
            in_seg = True
            start = i
        elif c < min_val and in_seg:
            in_seg = False
            raw.append((start, i))
    if in_seg:
        raw.append((start, len(counts)))

    merged: list[tuple[int, int]] = []
    for s, e in raw:
        if merged and s - merged[-1][1] < min_gap:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return [(s, e) for s, e in merged if (e - s) >= min_span]


def _measure_headline_and_kpi(
    ink_mask: Image.Image,
    split_x_work: int,
    has_two_col_split: bool,
    has_right_bleed: bool,
) -> dict[str, Any]:
    """Measure primary headline line height (px at canvas resolution) and optional hero KPI height."""
    ww, wh = ink_mask.size
    canvas_w = ww * SCALE

    def _wx(v: int) -> int:
        return round(v * ww / 480)

    def _wy(v: int) -> int:
        return round(v * wh / 270)

    # Check whether upper zone is split cleanly at split_x_work
    search_x0 = _wx(16)
    pad_r_16 = _wx(16)
    pad_r_24 = _wx(24)
    if has_right_bleed:
        search_x1 = min(ww - pad_r_16, split_x_work)
    elif has_two_col_split:
        # Check if ink crosses the split gutter in the upper headline band
        gutter_crop = ink_mask.crop(
            (max(search_x0, split_x_work - 4), _wy(35), min(ww - pad_r_16, split_x_work + 4), _wy(105))
        )
        gutter_ink = ImageStat.Stat(gutter_crop).mean[0] / 255.0
        search_x1 = (ww - pad_r_24) if gutter_ink >= 0.04 else min(ww - pad_r_16, split_x_work)
    else:
        search_x1 = ww - pad_r_24

    # Upper-to-mid zone for headline: y in [35, 160] (scaled proportionally to wh)
    y0, y1 = _wy(35), _wy(160)
    upper_max_px = round(580 * wh / 270)

    def _find_headline_in_window(
        wx0: int, wx1: int, win_y0: int = y0, win_y1: int = y1
    ) -> tuple[list[tuple[int, int, int]], int, int, int]:
        w = max(1, wx1 - wx0)
        rc, _ = _row_and_col_counts(ink_mask, wx0, win_y0, wx1, win_y1)
        min_row_px = max(3, int(w * 0.018))
        raw_bands = _extract_bands(rc, min_val=min_row_px, min_gap=2, min_span=3)
        # Keep genuine text-line heights (up to 168px for bold display CJK covers)
        t_lines = [(s, e, (e - s) * SCALE) for s, e in raw_bands if 12 <= (e - s) * SCALE <= 168]
        if not t_lines:
            return [], wx0, wx1, win_y0
        upper = [ln for ln in t_lines if (win_y0 + ln[0]) * SCALE <= upper_max_px] or t_lines
        max_h = max(ln[2] for ln in upper)
        tall = [ln for ln in upper if ln[2] >= max(36, int(max_h * 0.72))]
        if not tall:
            return [], wx0, wx1, win_y0
        cluster = [tall[0]]
        for ln in tall[1:]:
            prev_end = cluster[-1][1]
            if (ln[0] - prev_end) * SCALE <= 72:
                cluster.append(ln)
            else:
                break
        return cluster, wx0, wx1, win_y0

    # Check top-header left-to-center band for consulting/editorial Action Titles.
    top_x0_w, top_x1_w = _wx(12), int(ww * 0.76)
    top_lines, top_x0, top_x1, top_y0 = _find_headline_in_window(top_x0_w, top_x1_w, win_y0=_wy(6), win_y1=_wy(32))
    top_action_title: tuple[list[tuple[int, int, int]], int, int, int, int] | None = None
    if top_lines:
        tl0 = top_lines[0]
        tl_h = tl0[2]
        _, col_cnts = _row_and_col_counts(ink_mask, top_x0, top_y0 + tl0[0], top_x1, top_y0 + tl0[1])
        # Contiguous text span (allowing normal inter-word gaps up to 24px = 6 work px)
        horiz_spans = _extract_bands(col_cnts, min_val=1, min_gap=6, min_span=8)
        longest_span_px = max(((e - s) * SCALE for s, e in horiz_spans), default=0)
        # A genuine top Action Title spans >= 32% canvas width contiguously and is 32..84px tall
        if longest_span_px >= int(canvas_w * 0.32) and 32 <= tl_h <= 84:
            top_action_title = ([tl0], top_x0, top_x1, top_y0, tl_h)

    if top_action_title is not None:
        headline_lines, best_x0, best_x1, best_y0, best_line_h = top_action_title
    else:
        headline_lines, best_x0, best_x1, best_y0 = _find_headline_in_window(search_x0, search_x1)
        best_line_h = int(round(statistics.median(ln[2] for ln in headline_lines))) if headline_lines else 0

        # If a side illustration vertically overlaps the headline (e.g., cover mascot on left/right),
        # full-width row counts merge them into a >168px band leaving only a tiny kicker badge (<56px).
        # Probe sub-windows excluding left/right illustration zones to recover the real display headline.
        if best_line_h < 60:
            sub_windows = [
                (int(ww * 0.30), ww - pad_r_24),
                (search_x0, int(ww * 0.70)),
                (int(ww * 0.22), int(ww * 0.84)),
            ]
            for wx0, wx1 in sub_windows:
                cand_lines, cx0, cx1, cy0 = _find_headline_in_window(wx0, wx1)
                if not cand_lines:
                    continue
                cand_h = int(round(statistics.median(ln[2] for ln in cand_lines)))
                # Verify the candidate cluster spans a meaningful text width (>= 14% canvas width)
                c_y0 = cy0 + cand_lines[0][0]
                c_y1 = cy0 + cand_lines[-1][1]
                c_bb = ink_mask.crop((cx0, c_y0, cx1, c_y1)).getbbox()
                c_w_px = ((c_bb[2] - c_bb[0]) * SCALE) if c_bb else 0
                if cand_h > best_line_h and c_w_px >= int(canvas_w * 0.14):
                    headline_lines, best_x0, best_x1, best_y0, best_line_h = cand_lines, cx0, cx1, cy0, cand_h

    headline_bbox: dict[str, int] | None = None
    headline_line_h: int | None = None
    headline_est_font: int | None = None
    if headline_lines:
        hl_y0 = best_y0 + headline_lines[0][0]
        hl_y1 = best_y0 + headline_lines[-1][1]
        hl_crop = ink_mask.crop((best_x0, hl_y0, best_x1, hl_y1))
        hl_bb = hl_crop.getbbox()
        headline_bbox = _bbox_to_dict(hl_bb, ox=best_x0, oy=hl_y0)
        headline_line_h = best_line_h
        # Ink cap-height to CSS font-size factor (~1.12 for CJK heavy glyphs)
        headline_est_font = int(min(152, max(32, round(headline_line_h * 1.12))))

    # Check mid/lower zone for oversized hero KPI numerals
    kpi_y0, kpi_y1 = _wy(85), _wy(230)
    kpi_rows, _ = _row_and_col_counts(ink_mask, search_x0, kpi_y0, ww - search_x0, kpi_y1)
    kpi_bands = _extract_bands(kpi_rows, min_val=6, min_gap=2, min_span=20)  # >= 80px tall single line
    hero_kpi_est_px: int | None = None
    tall_kpis = [(e - s) * SCALE for s, e in kpi_bands if 84 <= (e - s) * SCALE <= 220]
    if tall_kpis:
        top_kpi_h = max(tall_kpis)
        if not headline_line_h or top_kpi_h >= int(headline_line_h * 1.2):
            hero_kpi_est_px = int(round(top_kpi_h * 1.15))

    return {
        "headline_bbox": headline_bbox,
        "headline_lines": len(headline_lines),
        "headline_line_height_px": headline_line_h,
        "headline_est_font_px": headline_est_font,
        "hero_kpi_est_px": hero_kpi_est_px,
    }


def measure_single_slide(
    img_path: Path,
    slide_num: int = 1,
    *,
    ratio: str | None = None,
    canvas_width: int | None = None,
    canvas_height: int | None = None,
    contract: int | None = None,
) -> dict[str, Any]:
    """Measure palette, polarity, and canvas-coordinate bounding boxes for one reference slide image."""
    with Image.open(img_path) as raw:
        src_w, src_h = raw.size
        raw_rgb = raw.convert("RGB")
        canvas_w, canvas_h, ratio_str = resolve_measure_canvas(
            src_w, src_h, ratio=ratio, canvas_width=canvas_width, canvas_height=canvas_height
        )
        ww = max(16, canvas_w // SCALE)
        wh = max(16, canvas_h // SCALE)
        im = raw_rgb.resize((ww, wh), Image.Resampling.BILINEAR)

    def _wx(v: int) -> int:
        return round(v * ww / 480)

    def _wy(v: int) -> int:
        return round(v * wh / 270)

    bg_info = _extract_background_and_gradient(im, raw_rgb=raw_rgb)
    bg_rgb = bg_info["bg_rgb"]
    polarity = bg_info["polarity"]
    color_info = _extract_ink_and_accent(raw_rgb, bg_rgb, polarity, work_size=(ww, wh))
    fg_mask, ink_mask = _build_masks(im, bg_rgb, polarity, bg_info["bg_std"], bg_info["gradient_delta"])

    # 1. Header zone using high-contrast ink_mask so edge-bleeding photos don't pollute lockup
    logo_x0, logo_y0, logo_x1, logo_y1 = _wx(12), _wy(8), _wx(185), _wy(33)
    logo_bb = ink_mask.crop((logo_x0, logo_y0, logo_x1, logo_y1)).getbbox()
    if not logo_bb:
        logo_bb = fg_mask.crop((logo_x0, logo_y0, logo_x1, logo_y1)).getbbox()
    header_logo_bbox = _bbox_to_dict(logo_bb, ox=logo_x0, oy=logo_y0)

    # V2 reserves the upper-right corner for a tag. For unversioned reference
    # images, prefer the footer and fall back to the legacy top edge.
    def page_counter(y0: int, y1: int):
        box = (_wx(415), _wy(y0), _wx(472), _wy(y1))
        for mask in (ink_mask, fg_mask):
            bb = mask.crop(box).getbbox()
            # Reject a photo or solid panel spanning the entire strip.
            if bb and bb[3] - bb[1] < box[3] - box[1]:
                return _bbox_to_dict(bb, ox=box[0], oy=box[1])
        return None

    page_num_bbox = page_counter(240, 265) if contract != 1 else None
    if not page_num_bbox and contract != 2:
        page_num_bbox = page_counter(10, 32)

    # 2. Content zone
    content_y0, content_y1 = _wy(35), _wy(259)
    content_x0, content_x1 = _wx(10), _wx(470)
    content_bb = fg_mask.crop((content_x0, content_y0, content_x1, content_y1)).getbbox()
    content_bbox = _bbox_to_dict(content_bb, ox=content_x0, oy=content_y0)

    # Detect right-edge visual bleed (e.g. cover photo or right-bleeding UI)
    right_strip = fg_mask.crop((_wx(460), _wy(20), max(_wx(460) + 1, _wx(478)), _wy(250)))
    right_bleed_ratio = ImageStat.Stat(right_strip).mean[0] / 255.0
    has_right_visual_bleed = right_bleed_ratio >= 0.22

    # Find cleanest vertical gutter in central 35%-65% band
    row_counts, col_counts = _row_and_col_counts(fg_mask, content_x0, content_y0, content_x1, content_y1)
    gutter_start = max(0, _wx(168) - content_x0)
    gutter_end = min(len(col_counts), _wx(312) - content_x0)
    window = max(2, _wx(6))
    best_gx = _wx(240) - content_x0
    best_gval = 1e9
    for gx in range(gutter_start, max(gutter_start + 1, gutter_end - window)):
        val = sum(col_counts[gx : gx + window]) / window
        if val < best_gval:
            best_gval = val
            best_gx = gx + window // 2
    split_x_work = content_x0 + best_gx
    split_x = split_x_work * SCALE
    # Detect whether there is a clean 2-column split (gutter density < 14% of content height)
    has_two_col_split = best_gval < (content_y1 - content_y0) * 0.14

    left_bb = fg_mask.crop((content_x0, content_y0, split_x_work, content_y1)).getbbox()
    right_bb = fg_mask.crop((split_x_work, content_y0, content_x1, content_y1)).getbbox()
    left_bbox = _bbox_to_dict(left_bb, ox=content_x0, oy=content_y0)
    right_bbox = _bbox_to_dict(right_bb, ox=split_x_work, oy=content_y0)

    left_cov = round(100.0 * ImageStat.Stat(fg_mask.crop((content_x0, content_y0, split_x_work, content_y1))).mean[0] / 255.0, 1)
    right_cov = round(100.0 * ImageStat.Stat(fg_mask.crop((split_x_work, content_y0, content_x1, content_y1))).mean[0] / 255.0, 1)
    content_cov = round(100.0 * ImageStat.Stat(fg_mask.crop((content_x0, content_y0, content_x1, content_y1))).mean[0] / 255.0, 1)

    # Horizontal content bands (separated by >= 20px vertical whitespace)
    h_bands_raw = _extract_bands(row_counts, min_val=max(4, _wx(8)), min_gap=5, min_span=4)
    horizontal_bands: list[dict[str, int]] = []
    for by0, by1 in h_bands_raw[:6]:
        b_crop = fg_mask.crop((content_x0, content_y0 + by0, content_x1, content_y0 + by1))
        bb = b_crop.getbbox()
        bd = _bbox_to_dict(bb, ox=content_x0, oy=content_y0 + by0)
        if bd:
            horizontal_bands.append(bd)

    # Headline & Hero KPI height estimation
    typo = _measure_headline_and_kpi(
        ink_mask,
        split_x_work=split_x_work,
        has_two_col_split=has_two_col_split,
        has_right_bleed=has_right_visual_bleed,
    )

    return {
        "slide": slide_num,
        "file": img_path.name,
        "source_size": [src_w, src_h],
        "canvas": {"width": canvas_w, "height": canvas_h, "ratio": ratio_str},
        "scale_to_canvas": round(canvas_w / max(1, src_w), 4),
        "scale_to_1920": round(canvas_w / max(1, src_w), 4),
        "polarity": polarity,
        "bg_hex": bg_info["bg_hex"],
        "has_gradient": bg_info["has_gradient"],
        "bg_gradient": bg_info["bg_gradient"],
        "gradient_delta": bg_info["gradient_delta"],
        "bg_texture_energy": bg_info["bg_texture_energy"],
        "bg_hue_spread": bg_info["bg_hue_spread"],
        "backdrop_recommendation": bg_info["backdrop_recommendation"],
        "ink_hex": color_info["ink_hex"],
        "accent_hex": color_info["accent_hex"],
        "palette_top": color_info["palette_top"],
        "header": {
            "logo_bbox": header_logo_bbox,
            "page_num_bbox": page_num_bbox,
        },
        "layout": {
            "content_bbox": content_bbox,
            "split_x": split_x,
            "has_two_col_split": has_two_col_split,
            "has_right_visual_bleed": has_right_visual_bleed,
            "left_bbox": left_bbox,
            "right_bbox": right_bbox,
            "left_coverage_pct": left_cov,
            "right_coverage_pct": right_cov,
            "content_coverage_pct": content_cov,
            "horizontal_bands": horizontal_bands,
        },
        "typography": typo,
    }


def measure_slides(
    ref_dir: Path | None = None,
    image_paths: list[Path] | None = None,
    out_path: Path | None = None,
    *,
    ratio: str | None = None,
    canvas_width: int | None = None,
    canvas_height: int | None = None,
    contract: int | None = None,
) -> dict[str, Any]:
    """Measure all reference slides and optionally persist verify/layout-skeleton.json."""
    t0 = time.perf_counter()
    if image_paths:
        refs = numbered_reference_images(map(Path, image_paths), allow_unnumbered=True)
    elif ref_dir:
        refs = discover_reference_images(Path(ref_dir))
    else:
        refs = {}

    if not refs:
        return {"ok": False, "error": "No reference slide images found to measure."}

    slide_results = [
        measure_single_slide(
            p, slide_num=number, ratio=ratio, canvas_width=canvas_width, canvas_height=canvas_height,
            contract=contract,
        )
        for number, p in refs.items()
    ]
    first_canvas = slide_results[0].get("canvas") or {"width": CANVAS_W, "height": CANVAS_H, "ratio": "16:9"}
    rep_canvas_w = int(first_canvas.get("width") or CANVAS_W)
    rep_canvas_h = int(first_canvas.get("height") or CANVAS_H)
    rep_ratio = str(first_canvas.get("ratio") or "16:9")

    # Deck-level summaries
    pols = Counter(s["polarity"] for s in slide_results)
    deck_polarity = pols.most_common(1)[0][0] if len(pols) == 1 else (
        pols.most_common(1)[0][0] if pols.most_common(1)[0][1] >= len(slide_results) * 0.75 else "mixed"
    )
    dominant_bg = Counter(s["bg_hex"] for s in slide_results).most_common(1)[0][0]
    dominant_ink = Counter(s["ink_hex"] for s in slide_results).most_common(1)[0][0]
    dominant_accent = Counter(s["accent_hex"] for s in slide_results).most_common(1)[0][0]

    rec_counts = Counter(s["backdrop_recommendation"] for s in slide_results)
    rec_priority = {"clean_backdrop_plate": 3, "css_micro_gradient": 2, "flat_solid": 1}
    deck_backdrop_rec = max(
        rec_counts.keys(),
        key=lambda k: (rec_counts[k], rec_priority.get(k, 0)),
    )
    clean_backdrop_slides = [
        s["slide"] for s in slide_results if s["backdrop_recommendation"] == "clean_backdrop_plate"
    ]

    # Use one anchor across the deck. A v2 page without a counter may still
    # have a tag, which must not be included in the page-number median.
    if contract is None and any(
        s["header"]["page_num_bbox"] and s["header"]["page_num_bbox"]["y"] > s["canvas"]["height"] / 2
        for s in slide_results
    ):
        for slide in slide_results:
            counter = slide["header"]["page_num_bbox"]
            if counter and counter["y"] < slide["canvas"]["height"] / 2:
                slide["header"]["page_num_bbox"] = None

    # Consensus header_lock across slides
    logo_xs = [s["header"]["logo_bbox"]["x"] for s in slide_results if s["header"]["logo_bbox"]]
    logo_ys = [s["header"]["logo_bbox"]["y"] for s in slide_results if s["header"]["logo_bbox"]]
    logo_hs = [s["header"]["logo_bbox"]["h"] for s in slide_results if s["header"]["logo_bbox"]]
    pnum_rs = [
        s["header"]["page_num_bbox"]["x"] + s["header"]["page_num_bbox"]["w"]
        for s in slide_results
        if s["header"]["page_num_bbox"]
    ]
    pnum_ys = [s["header"]["page_num_bbox"]["y"] for s in slide_results if s["header"]["page_num_bbox"]]
    default_side_inset = int(round(112 * rep_canvas_w / 1920))

    default_page_y = round(1008 * rep_canvas_h / 1080) if contract == 2 else 56
    default_page_inset = round(88 * rep_canvas_w / 1920) if contract == 2 else default_side_inset

    # Brand anchors and the page counter can have different sample populations.
    header_lock = {
        "source": "measured" if logo_xs else "fallback",
        "sample_count": len(logo_xs),
        "page_num_source": "measured" if pnum_rs else "fallback",
        "page_num_sample_count": len(pnum_rs),
        "top_px": int(round(statistics.median(logo_ys))) if logo_ys else 56,
        "left_px": int(round(statistics.median(logo_xs))) if logo_xs else default_side_inset,
        "right_inset_px": int(round(rep_canvas_w - statistics.median(pnum_rs))) if pnum_rs else default_page_inset,
        "logo_height_px": int(round(statistics.median(logo_hs))) if logo_hs else 28,
        "page_num_y_px": int(round(statistics.median(pnum_ys))) if pnum_ys else default_page_y,
    }

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    report: dict[str, Any] = {
        "ok": True,
        "canvas": {"width": rep_canvas_w, "height": rep_canvas_h, "ratio": rep_ratio},
        "slide_count": len(slide_results),
        "elapsed_ms": elapsed_ms,
        "deck_summary": {
            "polarity": deck_polarity,
            "dominant_bg_hex": dominant_bg,
            "dominant_ink_hex": dominant_ink,
            "dominant_accent_hex": dominant_accent,
            "backdrop_recommendation": deck_backdrop_rec,
            "clean_backdrop_slides": clean_backdrop_slides,
            "header_lock": header_lock,
        },
        "slides": slide_results,
    }

    if out_path is not None:
        out_abs = Path(out_path).resolve()
        out_abs.parent.mkdir(parents=True, exist_ok=True)
        out_abs.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report["out"] = str(out_abs)

    return report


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
        description="Fast local pixel eyedropper & layout skeleton extractor for reference slides (16:9, 3:4, 9:16, 1:1)."
    )
    parser.add_argument("images", nargs="*", type=Path, help="Optional explicit slide image paths (s1.png s2.png ...)")
    parser.add_argument("--ref-dir", type=Path, default=None, help="Directory of reference slide images (e.g. assets/reference)")
    parser.add_argument("--ratio", "--aspect-ratio", dest="ratio", type=str, default=None, help="Optional canvas aspect ratio (16:9, 3:4, 9:16, 1:1); auto-detected from images when omitted")
    parser.add_argument("--contract", type=int, choices=(1, 2),
                        help="Page counter at top right (1) or bottom right (2). Default: detect from images.")
    parser.add_argument("--width", type=int, default=None, help="Optional canvas width override (px)")
    parser.add_argument("--height", type=int, default=None, help="Optional canvas height override (px)")
    parser.add_argument("--out", type=Path, default=None, help="Output JSON path (e.g. verify/layout-skeleton.json)")
    parser.add_argument("--json", action="store_true", help="Print JSON report to stdout")
    args = parser.parse_args()

    if not args.images and not args.ref_dir:
        print("Error: provide --ref-dir or one or more image paths.", file=sys.stderr)
        return 2

    report = measure_slides(
        ref_dir=args.ref_dir,
        image_paths=args.images if args.images else None,
        out_path=args.out,
        ratio=args.ratio,
        canvas_width=args.width,
        canvas_height=args.height,
        contract=args.contract,
    )
    if not report.get("ok"):
        print(f"Error: {report.get('error')}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        ds = report["deck_summary"]
        print(
            f"measure_slide_layout: ok=True slides={report['slide_count']} "
            f"polarity={ds['polarity']} bg={ds['dominant_bg_hex']} "
            f"ink={ds['dominant_ink_hex']} accent={ds['dominant_accent_hex']} "
            f"elapsed={report['elapsed_ms']}ms"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
