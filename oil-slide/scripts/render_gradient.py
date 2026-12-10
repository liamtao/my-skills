#!/usr/bin/env python3
"""Generate banding-free same-hue radial atmospheric gradient plates (dark or light) via linear-light + TPDF dithering."""
from __future__ import annotations

import argparse
import json
import math
import random
import re
from pathlib import Path

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore
from PIL import Image


def _parse_hex_tuple(hex_color: str) -> tuple[float, float, float]:
    value = hex_color.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    if not re.match(r"^[0-9A-Fa-f]{6}$", value):
        raise ValueError(f"Expected 6-digit hex color, got {hex_color!r}")
    return (
        float(int(value[0:2], 16)),
        float(int(value[2:4], 16)),
        float(int(value[4:6], 16)),
    )


def _srgb_val_to_linear(v: float) -> float:
    x = v / 255.0
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def _linear_val_to_srgb(x: float) -> float:
    x = 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)
    s = 12.92 * x if x <= 0.0031308 else 1.055 * (x ** (1.0 / 2.4)) - 0.055
    return s * 255.0


def _hex_to_rgb(hex_color: str):
    rgb = _parse_hex_tuple(hex_color)
    return np.array(rgb, dtype=np.float64) if np is not None else rgb


def _srgb_to_linear(c):
    x = c / 255.0
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(x):
    x = np.clip(x, 0.0, 1.0)
    s = np.where(x <= 0.0031308, 12.92 * x, 1.055 * (x ** (1.0 / 2.4)) - 0.055)
    return s * 255.0


_RATIO_SIZES: dict[str, tuple[int, int]] = {
    "16:9": (1920, 1080),
    "3:4": (1080, 1440),
    "9:16": (1080, 1920),
    "1:1": (1440, 1440),
}


def parse_pair(raw: str, label: str) -> tuple[float, float]:
    tok = raw.strip().lower().replace("×", "x").replace("/", ":")
    if label == "size" and tok in _RATIO_SIZES:
        w, h = _RATIO_SIZES[tok]
        return float(w), float(h)
    parts = [p.strip() for p in raw.replace("×", "x").replace("x", ",").split(",")]
    if len(parts) != 2:
        raise ValueError(f"Invalid {label} pair: {raw!r}")
    return float(parts[0]), float(parts[1])


def _render_radial_gradient_pure_pillow(
    out_path: Path,
    *,
    base_hex: str,
    glow_hex: str,
    mid_hex: str | None,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    width: int,
    height: int,
    dither: float,
    seed: int,
) -> None:
    """Zero-numpy fallback: compute smooth radial gradient on proportional <=480px linear grid and upscale cleanly."""
    scale_down = min(1.0, 480.0 / max(1, width, height))
    sw = max(1, int(round(width * scale_down)))
    sh = max(1, int(round(height * scale_down)))
    c_out = tuple(_srgb_val_to_linear(v) for v in _parse_hex_tuple(base_hex))
    c_in = tuple(_srgb_val_to_linear(v) for v in _parse_hex_tuple(glow_hex))
    c_mid = (
        tuple(_srgb_val_to_linear(v) for v in _parse_hex_tuple(mid_hex))
        if mid_hex
        else tuple(0.65 * o + 0.35 * i for o, i in zip(c_out, c_in))
    )
    rng = random.Random(seed)
    buf = bytearray(sw * sh * 3)
    pos = 0
    for py in range(sh):
        dy = (((py + 0.5) / sh) - cy) / ry
        dy2 = dy * dy
        for px in range(sw):
            dx = (((px + 0.5) / sw) - cx) / rx
            dist = math.sqrt(dx * dx + dy2)
            t = 1.0 if dist >= 1.0 else dist
            falloff = 0.5 * (1.0 + math.cos(math.pi * t))
            w_in = 0.0 if falloff <= 0.35 else min(1.0, (falloff - 0.35) / 0.65)
            w_mid = min(1.0, falloff / 0.35)
            for ch in range(3):
                s1 = c_out[ch] * (1.0 - w_mid) + c_mid[ch] * w_mid
                lin = s1 * (1.0 - w_in) + c_in[ch] * w_in
                val = _linear_val_to_srgb(lin)
                if dither > 0:
                    val += (rng.random() + rng.random() - 1.0) * float(dither)
                buf[pos] = 0 if val < 0 else (255 if val > 255 else int(round(val)))
                pos += 1
    img = Image.frombytes("RGB", (sw, sh), bytes(buf))
    if (sw, sh) != (width, height):
        img = img.resize((width, height), Image.Resampling.BICUBIC)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG", optimize=True)


def render_radial_gradient(
    out_path: Path,
    *,
    base_hex: str,
    glow_hex: str,
    mid_hex: str | None = None,
    focus: tuple[float, float] = (0.72, 0.40),
    radii: tuple[float, float] = (0.68, 0.72),
    size: tuple[int, int] = (1920, 1080),
    dither: float = 0.85,
    seed: int = 20261121,
) -> dict:
    """Render a smooth radial gradient PNG in linear-light space with TPDF dithering."""
    width, height = int(size[0]), int(size[1])
    cx, cy = float(focus[0]), float(focus[1])
    rx, ry = max(0.05, float(radii[0])), max(0.05, float(radii[1]))

    if np is None:
        _render_radial_gradient_pure_pillow(
            out_path,
            base_hex=base_hex,
            glow_hex=glow_hex,
            mid_hex=mid_hex,
            cx=cx,
            cy=cy,
            rx=rx,
            ry=ry,
            width=width,
            height=height,
            dither=dither,
            seed=seed,
        )
    else:
        xs = (np.arange(width, dtype=np.float64) + 0.5) / width
        ys = (np.arange(height, dtype=np.float64) + 0.5) / height
        grid_x, grid_y = np.meshgrid(xs, ys)

        dist = np.sqrt(((grid_x - cx) / rx) ** 2 + ((grid_y - cy) / ry) ** 2)
        t = np.clip(dist, 0.0, 1.0)
        falloff = 0.5 * (1.0 + np.cos(np.pi * t))

        c_outer = _srgb_to_linear(_hex_to_rgb(base_hex))
        c_inner = _srgb_to_linear(_hex_to_rgb(glow_hex))
        c_mid = _srgb_to_linear(_hex_to_rgb(mid_hex)) if mid_hex else (0.65 * c_outer + 0.35 * c_inner)

        w_inner = np.clip((falloff - 0.35) / 0.65, 0.0, 1.0)[..., None]
        w_mid = np.clip(falloff / 0.35, 0.0, 1.0)[..., None]

        stage1 = c_outer[None, None, :] * (1.0 - w_mid) + c_mid[None, None, :] * w_mid
        linear_img = stage1 * (1.0 - w_inner) + c_inner[None, None, :] * w_inner
        srgb_float = _linear_to_srgb(linear_img)

        if dither > 0:
            rng = np.random.default_rng(seed=seed)
            noise = (rng.random((height, width, 3)) + rng.random((height, width, 3)) - 1.0) * float(dither)
            srgb_float = srgb_float + noise

        quantized = np.clip(np.rint(srgb_float), 0, 255).astype(np.uint8)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(quantized, mode="RGB").save(out_path, format="PNG", optimize=True)

    return {
        "ok": True,
        "out": str(out_path),
        "size": [width, height],
        "base": base_hex.upper(),
        "mid": (mid_hex.upper() if mid_hex else "auto"),
        "glow": glow_hex.upper(),
        "focus": [cx, cy],
        "radii": [rx, ry],
        "dither": dither,
    }


def _configure_utf8_stdio() -> None:
    import sys

    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            try:
                if not stream.isatty() and hasattr(stream, "reconfigure"):
                    stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main() -> None:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Render banding-free radial atmospheric gradient PNG for T2 slides (dark or light)."
    )
    parser.add_argument("--base", required=True, type=str, help="Outer edge hex color, e.g. '#050B18' or '#ECEFE5'.")
    parser.add_argument("--glow", required=True, type=str, help="Focal glow hex color, e.g. '#102A66' or '#FAF8F1'.")
    parser.add_argument("--mid", type=str, default=None, help="Optional midpoint hex color.")
    parser.add_argument("--focus", type=str, default="0.72,0.40", help="Normalized focal center 'cx,cy' (default: 0.72,0.40).")
    parser.add_argument("--radii", type=str, default="0.68,0.72", help="Normalized ellipse radii 'rx,ry' (default: 0.68,0.72).")
    parser.add_argument("--size", type=str, default="1920x1080", help="Output resolution 'WxH' or ratio '16:9'|'3:4'|'9:16'|'1:1' (default: 1920x1080).")
    parser.add_argument("--ratio", "--aspect-ratio", dest="ratio", type=str, default=None, help="Optional canvas aspect ratio ('16:9', '3:4', '9:16', '1:1').")
    parser.add_argument("--dither", type=float, default=0.85, help="TPDF dither amplitude in LSB (default: 0.85).")
    parser.add_argument("--seed", type=int, default=20261121, help="Deterministic RNG seed for dithering.")
    parser.add_argument("--out", required=True, type=Path, help="Output PNG path.")
    parser.add_argument("--json", action="store_true", help="Emit compact single-line JSON.")
    args = parser.parse_args()

    w, h = parse_pair(args.ratio if args.ratio else args.size, "size")
    cx, cy = parse_pair(args.focus, "focus")
    rx, ry = parse_pair(args.radii, "radii")

    res = render_radial_gradient(
        args.out.resolve(),
        base_hex=args.base,
        glow_hex=args.glow,
        mid_hex=args.mid,
        focus=(cx, cy),
        radii=(rx, ry),
        size=(int(w), int(h)),
        dither=args.dither,
        seed=args.seed,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
