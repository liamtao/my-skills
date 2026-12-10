#!/usr/bin/env python3
"""Prepare reference images (<2 MiB JPEG) and stitch N-up contact sheets."""
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def _parse_hex(hex_color: str) -> tuple[int, int, int]:
    val = hex_color.strip().lstrip("#")
    if len(val) == 3:
        val = "".join(c * 2 for c in val)
    if not re.match(r"^[0-9A-Fa-f]{6}$", val):
        raise ValueError(f"Invalid hex color: {hex_color!r}")
    return int(val[0:2], 16), int(val[2:4], 16), int(val[4:6], 16)


def _to_rgb_white_bg(im: Image.Image) -> Image.Image:
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return im.convert("RGB")


def prepare_ref(
    src: Path,
    out: Path,
    *,
    max_bytes: int = 1_950_000,
    max_dim: int = 2048,
) -> dict:
    """Convert/compress an image to JPEG strictly below max_bytes for --ref inputs."""
    if not src.is_file():
        raise FileNotFoundError(f"Input image not found: {src}")
    out.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(src) as raw:
        im = _to_rgb_white_bg(raw)
        w, h = im.size
        if max(w, h) > max_dim:
            scale = max_dim / max(w, h)
            im = im.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.LANCZOS)

        cur = im
        chosen_q = None
        for _attempt in range(6):
            for q in (94, 92, 90, 88, 84, 80, 75, 70):
                cur.save(out, format="JPEG", quality=q, optimize=True, progressive=True)
                if out.stat().st_size <= max_bytes:
                    chosen_q = q
                    break
            if chosen_q is not None:
                break
            nw = max(320, round(cur.width * 0.85))
            nh = max(180, round(cur.height * 0.85))
            cur = cur.resize((nw, nh), Image.Resampling.LANCZOS)

        size_bytes = out.stat().st_size
        if size_bytes > max_bytes:
            raise RuntimeError(f"Unable to compress {src} under {max_bytes} bytes (got {size_bytes}).")

        return {
            "ok": True,
            "input": str(src),
            "out": str(out),
            "size": [cur.width, cur.height],
            "quality": chosen_q or 70,
            "bytes": size_bytes,
        }


def stitch_grid(
    inputs: list[Path],
    out: Path,
    *,
    cols: int = 2,
    pad: int = 36,
    bg_hex: str = "#E8EDF6",
    tile_width: int = 960,
    labels: list[str] | None = None,
) -> dict:
    """Stitch multiple images into an N-up contact sheet PNG."""
    if not inputs:
        raise ValueError("stitch requires at least one input image.")
    for p in inputs:
        if not p.is_file():
            raise FileNotFoundError(f"Input image not found: {p}")

    cols = max(1, cols)
    rows = math.ceil(len(inputs) / cols)
    bg_rgb = _parse_hex(bg_hex)

    resized_tiles: list[Image.Image] = []
    max_tile_h = 1
    for p in inputs:
        with Image.open(p) as raw:
            rgb = _to_rgb_white_bg(raw)
            scale = tile_width / max(1, rgb.width)
            th = max(1, round(rgb.height * scale))
            tile = rgb.resize((tile_width, th), Image.Resampling.LANCZOS)
            resized_tiles.append(tile)
            max_tile_h = max(max_tile_h, th)

    label_h = 34 if labels else 0
    cell_h = max_tile_h + label_h
    canvas_w = pad + cols * (tile_width + pad)
    canvas_h = pad + rows * (cell_h + pad)
    canvas = Image.new("RGB", (canvas_w, canvas_h), bg_rgb)
    draw = ImageDraw.Draw(canvas) if labels else None
    font = ImageFont.load_default() if labels else None
    ink_rgb = (18, 28, 48) if (0.2126 * bg_rgb[0] + 0.7152 * bg_rgb[1] + 0.0722 * bg_rgb[2]) > 140 else (238, 242, 255)

    for idx, tile in enumerate(resized_tiles):
        r = idx // cols
        c = idx % cols
        x = pad + c * (tile_width + pad)
        y = pad + r * (cell_h + pad)
        if labels and idx < len(labels) and draw is not None:
            draw.text((x + 4, y + 6), labels[idx], fill=ink_rgb, font=font)
        y_img = y + label_h + (max_tile_h - tile.height) // 2
        canvas.paste(tile, (x, y_img))

    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, format="PNG", optimize=True)
    return {
        "ok": True,
        "count": len(resized_tiles),
        "grid": [cols, rows],
        "out": str(out),
        "size": [canvas_w, canvas_h],
    }


def _sample_clean_surface_tile(rgb: Image.Image) -> Image.Image:
    """Extract a clean, text-free background surface texture tile from outer margins of an anchor slide."""
    w, h = rgb.size
    candidates: list[tuple[float, Image.Image]] = []
    boxes = [
        (int(w * 0.30), int(h * 0.015), int(w * 0.70), int(h * 0.065)),  # top center margin
        (int(w * 0.30), int(h * 0.935), int(w * 0.70), int(h * 0.985)),  # bottom center margin
        (int(w * 0.015), int(h * 0.30), int(w * 0.065), int(h * 0.70)),  # left center margin
        (int(w * 0.935), int(h * 0.30), int(w * 0.985), int(h * 0.70)),  # right center margin
    ]
    for box in boxes:
        x0, y0, x1, y1 = box
        if x1 - x0 < 16 or y1 - y0 < 16:
            continue
        patch = rgb.crop(box)
        small = patch.resize((32, 32), Image.Resampling.BILINEAR)
        px = list(small.get_flattened_data()) if hasattr(small, "get_flattened_data") else list(small.getdata())
        n = max(1, len(px))
        mr = sum(p[0] for p in px) / n
        mg = sum(p[1] for p in px) / n
        mb = sum(p[2] for p in px) / n
        var = sum((p[0] - mr) ** 2 + (p[1] - mg) ** 2 + (p[2] - mb) ** 2 for p in px) / n
        candidates.append((var, patch))
    if not candidates:
        return rgb.crop((0, 0, min(w, 64), min(h, 64)))
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def _reconstruct_surface_canvas(rgb: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Rebuild a composition-free surface canvas preserving subtle 4-corner light falloff and fine grain.

    Pure flat slides stay flat; slides with gentle directional lighting or vignette keep their tonal depth
    instead of being flattened to a single uniform margin strip.
    """
    sw, sh = rgb.size
    out_w, out_h = size
    clean_tile = _sample_clean_surface_tile(rgb)
    # Compute reference median color from the cleanest outer strip
    tile_small = clean_tile.resize((32, 32), Image.Resampling.BILINEAR)
    tpx = list(tile_small.get_flattened_data()) if hasattr(tile_small, "get_flattened_data") else list(tile_small.getdata())
    ref_r = sorted(p[0] for p in tpx)[len(tpx) // 2]
    ref_g = sorted(p[1] for p in tpx)[len(tpx) // 2]
    ref_b = sorted(p[2] for p in tpx)[len(tpx) // 2]

    # Sample the 4 extreme outer corners (free of body content); fallback to ref if a corner holds dense ink/UI
    corner_boxes = [
        (int(sw * 0.01), int(sh * 0.01), int(sw * 0.07), int(sh * 0.07)),  # TL
        (int(sw * 0.93), int(sh * 0.01), int(sw * 0.99), int(sh * 0.07)),  # TR
        (int(sw * 0.01), int(sh * 0.93), int(sw * 0.07), int(sh * 0.99)),  # BL
        (int(sw * 0.93), int(sh * 0.93), int(sw * 0.99), int(sh * 0.99)),  # BR
    ]
    corners: list[tuple[int, int, int]] = []
    for box in corner_boxes:
        x0, y0, x1, y1 = box
        if x1 - x0 < 8 or y1 - y0 < 8:
            corners.append((ref_r, ref_g, ref_b))
            continue
        p = rgb.crop(box).resize((16, 16), Image.Resampling.BILINEAR)
        px = list(p.get_flattened_data()) if hasattr(p, "get_flattened_data") else list(p.getdata())
        mr = sorted(c[0] for c in px)[len(px) // 2]
        mg = sorted(c[1] for c in px)[len(px) // 2]
        mb = sorted(c[2] for c in px)[len(px) // 2]
        var = sum((c[0] - mr) ** 2 + (c[1] - mg) ** 2 + (c[2] - mb) ** 2 for c in px) / max(1, len(px))
        # Accept smooth directional tonal shifts (var <= 220), reject hard graphic/photo corners
        if var <= 220:
            corners.append((mr, mg, mb))
        else:
            corners.append((ref_r, ref_g, ref_b))

    grid2 = Image.new("RGB", (2, 2))
    grid2.putdata(corners)
    grad_canvas = grid2.resize((out_w, out_h), Image.Resampling.BILINEAR)

    # Blend 35% of the clean tile's subtle micro-texture back onto the smooth tonal wash
    tile_stretched = clean_tile.resize((out_w, out_h), Image.Resampling.BICUBIC)
    return Image.blend(grad_canvas, tile_stretched, 0.30)


def _extract_dominant_hex_colors(rgb: Image.Image, count: int = 4) -> list[str]:
    """Quantize an image into distinct dominant hex swatches."""
    small = rgb.resize((160, 90), Image.Resampling.BILINEAR)
    pal_im = small.quantize(colors=max(count * 3, 12), method=Image.Quantize.MEDIANCUT)
    palette = pal_im.getpalette() or []
    hist = sorted(pal_im.getcolors() or [], reverse=True)
    picked: list[tuple[int, int, int]] = []
    for _cnt, idx in hist:
        base = idx * 3
        if base + 2 >= len(palette):
            continue
        c = (palette[base], palette[base + 1], palette[base + 2])
        if all(sum((c[i] - p[i]) ** 2 for i in range(3)) > 1600 for p in picked):
            picked.append(c)
            if len(picked) >= count:
                break
    return [f"#{r:02X}{g:02X}{b:02X}" for r, g, b in picked]


def _normalize_color_tokens(raw: list[str] | str | None) -> list[str]:
    """Accept a list of hex colors, a JSON array string, or comma/whitespace-separated hex strings."""
    if not raw:
        return []
    candidates: list[str] = []
    if isinstance(raw, list):
        candidates = [str(item).strip() for item in raw if str(item).strip()]
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        if text.startswith("[") and text.endswith("]"):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    candidates = [str(item).strip() for item in parsed if str(item).strip()]
            except Exception:
                pass
        if not candidates:
            # Strip surrounding brackets/quotes and split by comma/semicolon/whitespace
            cleaned = text.strip("[](){}")
            for part in cleaned.replace(";", ",").split(","):
                tok = part.strip().strip("\"'` ")
                if tok:
                    candidates.append(tok)

    out: list[str] = []
    for c in candidates:
        c_clean = c.strip().strip("\"'` ")
        if not c_clean:
            continue
        _parse_hex(c_clean)
        out.append(c_clean.upper() if c_clean.startswith("#") else f"#{c_clean.upper()}")
    return out


def build_style_swatch(
    src: Path,
    out: Path,
    *,
    colors: list[str] | str | None = None,
    logo: Path | None = None,
    size: tuple[int, int] = (1280, 720),
) -> dict:
    """Create a composition-free Style Swatch (surface texture + palette chips + optional logo) from an anchor slide.

    Unlike passing a full composed slide as --ref (which causes layout lock), this swatch transfers ONLY
    canvas material, color temperature, and palette harmony with ZERO slide grid or layout boxes.
    """
    if not src.is_file():
        raise FileNotFoundError(f"Anchor image not found: {src}")
    w, h = size
    with Image.open(src) as raw:
        rgb = _to_rgb_white_bg(raw)
        canvas = _reconstruct_surface_canvas(rgb, (w, h))
        palette_hex = _normalize_color_tokens(colors)
        if not palette_hex:
            palette_hex = _extract_dominant_hex_colors(rgb, count=4)

    draw = ImageDraw.Draw(canvas)

    # Place clean circular palette chips along the lower center (abstract material tokens, not a slide UI grid)
    n_chips = min(6, len(palette_hex))
    if n_chips > 0:
        chip_r = 46
        gap = 38
        total_w = n_chips * (chip_r * 2) + (n_chips - 1) * gap
        start_x = (w - total_w) // 2 + chip_r
        cy = int(h * 0.65)
        for idx, hex_c in enumerate(palette_hex[:n_chips]):
            cx = start_x + idx * (chip_r * 2 + gap)
            c_rgb = _parse_hex(hex_c)
            lum = 0.2126 * c_rgb[0] + 0.7152 * c_rgb[1] + 0.722 * c_rgb[2] if False else (0.2126 * c_rgb[0] + 0.7152 * c_rgb[1] + 0.0722 * c_rgb[2])
            ring_rgb = (180, 176, 168) if lum > 200 else (235, 232, 226)
            draw.ellipse((cx - chip_r, cy - chip_r, cx + chip_r, cy + chip_r), fill=c_rgb, outline=ring_rgb, width=2)

    # Optional crisp transparent logo mark centered above chips — large enough to stay legible inside multi-ref boards
    logo_used = False
    if logo and logo.is_file():
        try:
            with Image.open(logo) as raw_logo:
                lg = raw_logo.convert("RGBA")
                aspect = lg.width / max(1, lg.height)
                max_lw, max_lh = (320, 130) if aspect > 1.6 else (180, 180)
                scale = min(max_lw / max(1, lg.width), max_lh / max(1, lg.height), 1.0)
                lg = lg.resize((max(1, round(lg.width * scale)), max(1, round(lg.height * scale))), Image.Resampling.LANCZOS)
                lx = (w - lg.width) // 2
                ly = int(h * 0.30) - lg.height // 2
                canvas.paste(lg, (lx, ly), mask=lg.getchannel("A"))
                logo_used = True
        except Exception:
            logo_used = False

    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, format="PNG", optimize=True)
    return {
        "ok": True,
        "input": str(src),
        "out": str(out),
        "size": [w, h],
        "palette": palette_hex[:6],
        "logo_embedded": logo_used,
        "composition_free": True,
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
    parser = argparse.ArgumentParser(description="Prepare reference JPEGs (<2 MiB), composition-free style swatches, and contact sheets.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ref = sub.add_parser("prepare-ref", help="Downscale/compress an image under max-bytes JPEG for --ref.")
    p_ref.add_argument("input", type=Path, help="Source image (.png/.jpg/.webp).")
    p_ref.add_argument("--out", required=True, type=Path, help="Output JPEG path.")
    p_ref.add_argument("--max-bytes", type=int, default=1_950_000, help="Max output bytes (default: 1950000).")
    p_ref.add_argument("--max-dim", type=int, default=2048, help="Max long edge px before JPEG pass (default: 2048).")
    p_ref.add_argument("--json", action="store_true", help="Emit compact single-line JSON.")

    p_st = sub.add_parser("stitch", help="Stitch images into an N-up overview contact sheet PNG.")
    p_st.add_argument("inputs", nargs="+", type=Path, help="Input image paths in display order.")
    p_st.add_argument("--out", required=True, type=Path, help="Output stitched PNG path.")
    p_st.add_argument("--cols", type=int, default=2, help="Number of columns (default: 2).")
    p_st.add_argument("--pad", type=int, default=36, help="Padding between tiles in px (default: 36).")
    p_st.add_argument("--bg", type=str, default="#E8EDF6", help="Canvas background hex (default: #E8EDF6).")
    p_st.add_argument("--tile-width", type=int, default=960, help="Scaled tile width in px (default: 960).")
    p_st.add_argument("--labels", type=str, default=None, help="Optional comma-separated tile labels.")
    p_st.add_argument("--json", action="store_true", help="Emit compact single-line JSON.")

    p_sw = sub.add_parser("style-swatch", help="Build a composition-free Style Swatch (surface + palette) from an approved anchor slide.")
    p_sw.add_argument("input", type=Path, help="Approved anchor slide image (e.g. s1.png).")
    p_sw.add_argument("--out", required=True, type=Path, help="Output style-swatch PNG path.")
    p_sw.add_argument("--colors", type=str, default=None, help="Optional comma-separated #HEX palette tokens.")
    p_sw.add_argument("--logo", type=Path, default=None, help="Optional transparent brand logo PNG.")
    p_sw.add_argument("--json", action="store_true", help="Emit compact single-line JSON.")

    args = parser.parse_args()
    if args.command == "prepare-ref":
        res = prepare_ref(args.input.resolve(), args.out.resolve(), max_bytes=args.max_bytes, max_dim=args.max_dim)
    elif args.command == "style-swatch":
        col_list = _normalize_color_tokens(args.colors) if args.colors else None
        logo_p = args.logo.resolve() if args.logo else None
        res = build_style_swatch(args.input.resolve(), args.out.resolve(), colors=col_list, logo=logo_p)
    else:
        lbls = [s.strip() for s in args.labels.split(",")] if args.labels else None
        res = stitch_grid(
            [p.resolve() for p in args.inputs],
            args.out.resolve(),
            cols=args.cols,
            pad=args.pad,
            bg_hex=args.bg,
            tile_width=args.tile_width,
            labels=lbls,
        )

    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
