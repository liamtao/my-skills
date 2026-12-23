#!/usr/bin/env python3
"""Rasterize brand SVG/PNG to tightly cropped RGBA PNG and generate a 1280x720 brand reference card."""
from __future__ import annotations

import argparse
import base64
import html
import io
import xml.etree.ElementTree as ET
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

CARD_W = 1280
CARD_H = 720


def _load_runtime_utils():
    cand_res = (Path(__file__).resolve().parent / "_runtime_utils.py").resolve()
    for mod_name in ("_oil_slide_runtime_utils", "_runtime_utils"):
        mod = sys.modules.get(mod_name)
        mod_file = getattr(mod, "__file__", None) if mod is not None else None
        if mod_file:
            try:
                if Path(mod_file).resolve() == cand_res:
                    return mod
            except OSError:
                pass
    if not os.path.isfile(cand_res):
        return None
    try:
        import importlib.util

        spec = importlib.util.spec_from_file_location("_oil_slide_runtime_utils", cand_res)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules["_oil_slide_runtime_utils"] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def _configure_utf8_stdio() -> None:
    ru = _load_runtime_utils()
    if ru is not None:
        ru.configure_utf8_stdio()
        return
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            try:
                if not stream.isatty() and hasattr(stream, "reconfigure"):
                    stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _launch_chromium(
    playwright_obj,
    *,
    headless: bool = True,
    args: list[str] | None = None,
    executable_path: str | None = None,
    discover_system: bool = False,
):
    ru = _load_runtime_utils()
    if ru is not None:
        return ru.launch_chromium(
            playwright_obj,
            headless=headless,
            args=args,
            executable_path=executable_path,
            discover_system=discover_system,
        )
    launch_kw: dict = {"headless": headless}
    if args is not None:
        launch_kw["args"] = list(args)
    if executable_path:
        launch_kw["executable_path"] = executable_path
    return playwright_obj.chromium.launch(**launch_kw)


def _is_exec_file(cand_p: Path) -> bool:
    try:
        return cand_p.is_file() and (os.name == "nt" or sys.platform == "win32" or os.access(cand_p, os.X_OK))
    except OSError:
        return False


def find_browser(explicit: str | None = None) -> str | None:
    """Locate Chrome/Chromium/Edge across macOS, Linux, and Windows without hardcoded user paths."""
    if explicit and explicit.strip():
        cand_p = Path(explicit.strip())
        if _is_exec_file(cand_p):
            return str(cand_p)
    for env_key in ("BROWSER_BIN", "CHROME_BIN", "CHROMIUM_BIN"):
        env_val = (os.environ.get(env_key) or "").strip()
        if env_val:
            cand_p = Path(env_val)
            if _is_exec_file(cand_p):
                return str(cand_p)
    ru = _load_runtime_utils()
    if ru is not None:
        return ru.find_browser(explicit)
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        found = shutil.which(name)
        if found and _is_exec_file(Path(found)):
            return found
    return None


def _recolor_svg(svg_text: str, color_hex: str | None) -> str:
    if not color_hex:
        return svg_text
    if "currentColor" in svg_text:
        return svg_text.replace("currentColor", color_hex)
    # Only inject root fill if root <svg> has no explicit fill attribute
    return re.sub(
        r"<svg\b(?![^>]*\bfill=)",
        f'<svg fill="{color_hex}"',
        svg_text,
        count=1,
    )


def _set_svg_square_size(svg_text: str, size_px: int) -> str:
    if re.search(r'<svg\b[^>]*\bwidth="[^"]+"', svg_text):
        svg_text = re.sub(r'(<svg\b[^>]*\bwidth=")[^"]+(")', rf"\g<1>{size_px}\2", svg_text, count=1)
    else:
        svg_text = re.sub(r"<svg\b", f'<svg width="{size_px}"', svg_text, count=1)
    if re.search(r'<svg\b[^>]*\bheight="[^"]+"', svg_text):
        svg_text = re.sub(r'(<svg\b[^>]*\bheight=")[^"]+(")', rf"\g<1>{size_px}\2", svg_text, count=1)
    else:
        svg_text = re.sub(r"<svg\b", f'<svg height="{size_px}"', svg_text, count=1)
    return svg_text


def rasterize_logo(
    logo_path: Path,
    out_path: Path,
    *,
    color_hex: str | None = None,
    size_px: int = 384,
    browser_path: str | None = None,
) -> dict:
    """Convert SVG or PNG logo to a tightly cropped transparent RGBA PNG."""
    suffix = logo_path.suffix.lower()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if suffix == ".svg":
        browser = find_browser(browser_path)
        svg_text = _recolor_svg(logo_path.read_text(encoding="utf-8"), color_hex)
        svg_text = _set_svg_square_size(svg_text, size_px)
        svg_b64 = base64.b64encode(svg_text.encode("utf-8")).decode("ascii")

        doc = f"""<!doctype html>
<html><head><meta charset="utf-8"></head>
<body style="margin:0;background:transparent">
<canvas id="c" width="{size_px}" height="{size_px}"></canvas>
<pre id="out"></pre>
<script>
const img = new Image();
img.onload = () => {{
  const c = document.getElementById("c");
  const ctx = c.getContext("2d");
  ctx.clearRect(0, 0, {size_px}, {size_px});
  const scale = Math.min({size_px} / (img.naturalWidth || {size_px}), {size_px} / (img.naturalHeight || {size_px}));
  const dw = (img.naturalWidth || {size_px}) * scale;
  const dh = (img.naturalHeight || {size_px}) * scale;
  ctx.drawImage(img, ({size_px} - dw) / 2, ({size_px} - dh) / 2, dw, dh);
  document.getElementById("out").textContent = c.toDataURL("image/png");
}};
img.src = "data:image/svg+xml;base64,{svg_b64}";
</script>
</body></html>"""

        with tempfile.TemporaryDirectory(prefix="brand-svg-") as tmpdir:
            tmp_root = Path(tmpdir)
            html_file = tmp_root / "rasterize.html"
            profile_dir = tmp_root / "chrome-profile"
            profile_dir.mkdir(parents=True, exist_ok=True)
            html_file.write_text(doc, encoding="utf-8")

            png_bytes: bytes | None = None
            errors: list[str] = []

            # Primary: headless Chrome with isolated user-data-dir (prevents macOS exit code 2 when Chrome is open)
            if browser:
                try:
                    proc = subprocess.run(
                        [
                            browser,
                            "--headless=new",
                            "--no-sandbox",
                            "--disable-gpu",
                            "--disable-crash-reporter",
                            f"--user-data-dir={profile_dir}",
                            "--virtual-time-budget=2500",
                            "--dump-dom",
                            html_file.as_uri(),
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=25,
                    )
                    match = re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", proc.stdout or "")
                    if proc.returncode == 0 and match:
                        png_bytes = base64.b64decode(match.group(1))
                    else:
                        errors.append(f"chrome rc={proc.returncode}: {(proc.stderr or '').strip()[:200]}")
                except (OSError, subprocess.SubprocessError) as exc:
                    errors.append(f"chrome launch failed: {exc}")
            else:
                errors.append("no Chrome/Chromium binary found")

            # Fallback 1: Playwright Chromium (reliable in sandboxed / active-Chrome macOS & Linux environments)
            if png_bytes is None:
                try:
                    from playwright.sync_api import sync_playwright

                    with sync_playwright() as p:
                        br = _launch_chromium(
                            p,
                            headless=True,
                            args=["--no-sandbox", "--disable-gpu"],
                            executable_path=browser,
                            discover_system=False,
                        )
                        pg = br.new_page(viewport={"width": size_px, "height": size_px})
                        pg.goto(html_file.as_uri(), wait_until="load", timeout=15000)
                        pg.wait_for_function("() => document.getElementById('out').textContent.startsWith('data:image/png')", timeout=8000)
                        data_uri = pg.evaluate("() => document.getElementById('out').textContent")
                        br.close()
                        m2 = re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", data_uri or "")
                        if m2:
                            png_bytes = base64.b64decode(m2.group(1))
                except Exception as exc:
                    errors.append(f"playwright fallback failed: {exc}")

            # Fallback 2: rsvg-convert (if available on macOS/Linux)
            if png_bytes is None:
                if shutil.which("rsvg-convert"):
                    svg_file = tmp_root / "logo.svg"
                    svg_file.write_text(svg_text, encoding="utf-8")
                    rsvg_out = tmp_root / "logo.png"
                    try:
                        r2 = subprocess.run(
                            ["rsvg-convert", "-w", str(size_px), "-h", str(size_px), "-o", str(rsvg_out), str(svg_file)],
                            capture_output=True,
                            text=True,
                            check=False,
                            timeout=20,
                        )
                        if r2.returncode == 0 and rsvg_out.is_file():
                            png_bytes = rsvg_out.read_bytes()
                        else:
                            errors.append(f"rsvg-convert rc={r2.returncode}: {(r2.stderr or '').strip()[:120]}")
                    except (OSError, subprocess.SubprocessError) as exc:
                        errors.append(f"rsvg-convert failed: {exc}")
                else:
                    errors.append("rsvg-convert not installed")

            if png_bytes is None:
                raise RuntimeError(f"Failed to rasterize SVG {logo_path}: {'; '.join(errors) or 'no rasterizer succeeded'}")

        with Image.open(io.BytesIO(png_bytes)) as im:
            rgba = im.convert("RGBA")
        bg_stripped = False
    else:
        with Image.open(logo_path) as im:
            rgba = im.convert("RGBA")
        rgba, bg_stripped = _strip_solid_box_bg(rgba)

    bbox = rgba.getbbox()
    if not bbox:
        raise ValueError("Logo has no visible pixels")
    cropped = rgba.crop(bbox)
    w, h = cropped.size
    if max(w, h) != size_px:
        scale = size_px / max(w, h)
        cropped = cropped.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.LANCZOS)
    cropped.save(out_path, format="PNG", optimize=True)
    final_size = list(cropped.size)
    alpha_extrema = list(cropped.getchannel("A").getextrema())

    tone = _analyze_logo_tone(cropped)
    light_bg_path = str(out_path)
    dark_bg_path = str(out_path)
    if tone in ("light_mono", "dark_mono") or bg_stripped:
        dark_variant = out_path.parent / "logo-dark.png"
        light_variant = out_path.parent / "logo-light.png"
        if tone == "light_mono":
            _recolor_mono_logo(cropped, (20, 22, 26)).save(dark_variant, format="PNG", optimize=True)
            cropped.save(light_variant, format="PNG", optimize=True)
            light_bg_path = str(dark_variant)
            dark_bg_path = str(light_variant)
        elif tone == "dark_mono":
            cropped.save(dark_variant, format="PNG", optimize=True)
            _recolor_mono_logo(cropped, (255, 255, 255)).save(light_variant, format="PNG", optimize=True)
            light_bg_path = str(dark_variant)
            dark_bg_path = str(light_variant)

    return {
        "path": str(out_path),
        "size": final_size,
        "mode": "RGBA",
        "alpha_extrema": alpha_extrema,
        "bg_stripped": bg_stripped,
        "logo_tone": tone,
        "recommended_for_light_bg": light_bg_path,
        "recommended_for_dark_bg": dark_bg_path,
    }


def _strip_solid_box_bg(rgba: Image.Image) -> tuple[Image.Image, bool]:
    """Detect and flood-fill remove a solid opaque neutral dark or white outer rectangular box
    (e.g. scraped white-on-black or black-on-white raster logos) so logos never render as black stickers."""
    from collections import deque

    w, h = rgba.size
    if w < 16 or h < 16:
        return rgba, False
    px = rgba.load()

    border_pixels: list[tuple[int, int, int, int]] = []
    step_x = max(1, w // 40)
    step_y = max(1, h // 40)
    for x in range(0, w, step_x):
        border_pixels.append(px[x, 0])
        border_pixels.append(px[x, h - 1])
    for y in range(0, h, step_y):
        border_pixels.append(px[0, y])
        border_pixels.append(px[w - 1, y])

    opaque_border = [p for p in border_pixels if p[3] >= 235]
    if len(opaque_border) < len(border_pixels) * 0.85:
        return rgba, False

    rs = sorted(p[0] for p in opaque_border)
    gs = sorted(p[1] for p in opaque_border)
    bs = sorted(p[2] for p in opaque_border)
    mid = len(opaque_border) // 2
    bg_r, bg_g, bg_b = rs[mid], gs[mid], bs[mid]

    bg_lum = 0.2126 * bg_r + 0.7152 * bg_g + 0.0722 * bg_b
    bg_chroma = max(bg_r, bg_g, bg_b) - min(bg_r, bg_g, bg_b)
    if bg_chroma > 22 or not (bg_lum <= 38 or bg_lum >= 225):
        return rgba, False

    uniform_count = sum(
        1 for r, g, b, _ in opaque_border
        if abs(r - bg_r) <= 22 and abs(g - bg_g) <= 22 and abs(b - bg_b) <= 22
    )
    if uniform_count < len(opaque_border) * 0.85:
        return rgba, False

    fg_hits = 0
    for y in range(h // 6, (5 * h) // 6, max(1, h // 24)):
        for x in range(w // 6, (5 * w) // 6, max(1, w // 24)):
            r, g, b, a = px[x, y]
            if a >= 40 and (abs(r - bg_r) > 36 or abs(g - bg_g) > 36 or abs(b - bg_b) > 36):
                fg_hits += 1
    if fg_hits < 4:
        return rgba, False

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
        if a < 20 or (abs(r - bg_r) <= 28 and abs(g - bg_g) <= 28 and abs(b - bg_b) <= 28):
            bg_mask[y][x] = True
            opx[x, y] = (0, 0, 0, 0)
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if 0 <= nx < w and 0 <= ny < h and not visited[ny][nx]:
                    q.append((nx, ny))

    # If this is a high-contrast monochrome logo on a solid neutral box (e.g. white text on black,
    # or black text on white), derive clean luminance alpha across the entire image so BOTH
    # enclosed letter counters (A, O, P, R, B) AND anti-alias dark/light fringes vanish cleanly.
    rem_lums = []
    for y in range(0, h, max(1, h // 32)):
        for x in range(0, w, max(1, w // 32)):
            if not bg_mask[y][x]:
                r, g, b, a = opx[x, y]
                if a >= 80 and max(abs(r - bg_r), abs(g - bg_g), abs(b - bg_b)) > 56:
                    rem_lums.append(0.2126 * r + 0.7152 * g + 0.0722 * b)
    if rem_lums:
        fg_avg_lum = sum(rem_lums) / len(rem_lums)
        high_contrast_mono = (bg_lum <= 38 and fg_avg_lum >= 175) or (bg_lum >= 225 and fg_avg_lum <= 95)
        if high_contrast_mono:
            is_white_on_black = bg_lum <= 38
            fg_rgb = (255, 255, 255) if is_white_on_black else (20, 22, 26)
            span = max(80.0, abs(fg_avg_lum - bg_lum))
            src_px = rgba.load()
            for y in range(h):
                for x in range(w):
                    r, g, b, a = src_px[x, y]
                    if a < 10:
                        opx[x, y] = (0, 0, 0, 0)
                        continue
                    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
                    t = ((lum - bg_lum) / span) if is_white_on_black else ((bg_lum - lum) / span)
                    if t <= 0.08:
                        opx[x, y] = (0, 0, 0, 0)
                    else:
                        alpha_out = int(round(min(1.0, max(0.0, (t - 0.08) / 0.84)) * a))
                        opx[x, y] = (fg_rgb[0], fg_rgb[1], fg_rgb[2], alpha_out)
            return out, True

    for y in range(1, h - 1):
        for x in range(1, w - 1):
            if not bg_mask[y][x]:
                r, g, b, a = opx[x, y]
                if a > 0 and (bg_mask[y - 1][x] or bg_mask[y + 1][x] or bg_mask[y][x - 1] or bg_mask[y][x + 1]):
                    dist = max(abs(r - bg_r), abs(g - bg_g), abs(b - bg_b))
                    if dist < 56:
                        opx[x, y] = (r, g, b, int(max(0, min(a, a * (dist / 56.0)))))

    return out, True


def _analyze_logo_tone(rgba: Image.Image) -> str:
    w, h = rgba.size
    px = rgba.load()
    lums: list[float] = []
    chromas: list[int] = []
    step_x = max(1, w // 48)
    step_y = max(1, h // 48)
    for y in range(0, h, step_y):
        for x in range(0, w, step_x):
            r, g, b, a = px[x, y]
            if a >= 80:
                lums.append(0.2126 * r + 0.7152 * g + 0.0722 * b)
                chromas.append(max(r, g, b) - min(r, g, b))
    if not lums:
        return "color"
    n = len(lums)
    avg_chroma = sum(chromas) / n
    avg_lum = sum(lums) / n
    # Protect multi-tone icons and app badges (e.g., white rounded tile with dark line-art + small red dot)
    # from being falsely flattened into a solid monochrome silhouette.
    accent_ratio = sum(1 for c in chromas if c >= 55) / n
    dark_ratio = sum(1 for l in lums if l <= 105) / n
    light_ratio = sum(1 for l in lums if l >= 185) / n
    if avg_chroma > 35 or accent_ratio >= 0.015 or (dark_ratio >= 0.05 and light_ratio >= 0.05):
        return "color"
    if avg_lum >= 185:
        return "light_mono"
    if avg_lum <= 85:
        return "dark_mono"
    return "color"


def _recolor_mono_logo(rgba: Image.Image, rgb: tuple[int, int, int]) -> Image.Image:
    out = Image.new("RGBA", rgba.size, (rgb[0], rgb[1], rgb[2], 0))
    out.putalpha(rgba.getchannel("A"))
    return out


def _split_top_level_commas(raw: str) -> list[str]:
    """Split on ASCII/CJK commas outside parentheses so labels like '蓝(目测,待核)' stay intact."""
    chunks: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in raw or "":
        if ch in "（(":
            depth += 1
            buf.append(ch)
        elif ch in "）)":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch in ",，" and depth == 0:
            chunks.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        chunks.append("".join(buf))
    return chunks


def parse_colors_arg(raw: str) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for chunk in _split_top_level_commas(raw or ""):
        part = chunk.strip()
        if not part:
            continue
        m = re.search(r"#([0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})\b", part)
        if not m and ":" in part:
            hp = part.split(":", 1)[0].strip()
            m = re.match(r"^([0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})$", hp)
        if not m:
            raise ValueError(f"Invalid hex color in --colors: {part!r}")
        raw_hex = m.group(1)
        if len(raw_hex) == 3:
            raw_hex = "".join(ch * 2 for ch in raw_hex)
        hex_val = f"#{raw_hex.upper()}"
        remainder = (part[: m.start()] + part[m.end() :]).strip(" :|-\t")
        if (remainder.startswith("(") and remainder.endswith(")")) or (
            remainder.startswith("（") and remainder.endswith("）")
        ):
            inner = remainder[1:-1].strip()
            if inner and "(" not in inner and ")" not in inner and "（" not in inner and "）" not in inner:
                remainder = inner
        label = remainder if remainder else hex_val
        items.append((hex_val, label))
    if not items:
        raise ValueError("--colors must provide at least one '#HEX:Label' entry.")
    return items


def _hex_rgb(hex_str: str) -> tuple[int, int, int]:
    v = hex_str.lstrip("#")
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


def _is_light(hex_str: str) -> bool:
    r, g, b = _hex_rgb(hex_str)
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) > 165


def render_brand_card(
    *,
    logo_png: Path,
    name: str,
    colors: list[tuple[str, str]],
    out_card: Path,
    bg_hex: str = "#FFFFFF",
    ink_hex: str = "#060D1C",
    accent_hex: str | None = None,
    wordmark_font: str = "Inter, 'PingFang SC', 'Helvetica Neue', Arial, sans-serif",
    browser_path: str | None = None,
) -> dict:
    """Render a 1280x720 official brand reference card suitable for --ref Slide 1 generation."""
    out_card.parent.mkdir(parents=True, exist_ok=True)
    wordmark_color = accent_hex or colors[0][0]
    browser = find_browser(browser_path)

    if browser:
        logo_b64 = base64.b64encode(logo_png.read_bytes()).decode("ascii")
        light_bg = _is_light(bg_hex)
        muted_ink = "#5E6B80" if light_bg else "#9FB0CE"
        divider_css = "rgba(6,13,28,0.12)" if light_bg else "rgba(255,255,255,0.16)"
        swatch_border = "rgba(6,13,28,0.12)" if light_bg else "rgba(255,255,255,0.22)"

        swatches_html = []
        for hex_val, label in colors[:6]:
            swatches_html.append(
                f"""<div class="swatch-item">
                  <div class="swatch-box" style="background:{html.escape(hex_val)};border:1px solid {swatch_border};"></div>
                  <div class="swatch-meta">
                    <div class="swatch-label">{html.escape(label)}</div>
                    <div class="swatch-hex">{html.escape(hex_val)}</div>
                  </div>
                </div>"""
            )

        card_html = f"""<!doctype html>
<html><head><meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {CARD_W}px; height: {CARD_H}px; overflow: hidden;
    background: {html.escape(bg_hex)}; color: {html.escape(ink_hex)};
    font-family: {wordmark_font};
    -webkit-font-smoothing: antialiased;
  }}
  .canvas {{
    width: {CARD_W}px; height: {CARD_H}px; padding: 64px 88px 64px 88px;
    display: flex; flex-direction: column; justify-content: space-between;
  }}
  .eyebrow {{
    font-size: 20px; font-weight: 600; letter-spacing: 0.14em;
    color: {muted_ink}; text-transform: uppercase;
  }}
  .lockup {{
    display: flex; align-items: center; gap: 36px; margin-top: 12px;
  }}
  .lockup img {{
    height: 152px; width: auto; display: block;
  }}
  .wordmark {{
    font-size: 112px; font-weight: 700; letter-spacing: -0.025em;
    line-height: 1; color: {html.escape(wordmark_color)};
  }}
  .palette {{
    border-top: 1px solid {divider_css}; padding-top: 34px;
    display: flex; flex-wrap: wrap; gap: 36px 44px; align-items: center;
  }}
  .swatch-item {{ display: flex; align-items: center; gap: 14px; }}
  .swatch-box {{ width: 46px; height: 46px; border-radius: 10px; flex: none; }}
  .swatch-label {{ font-size: 19px; font-weight: 600; color: {html.escape(ink_hex)}; }}
  .swatch-hex {{ font-size: 16px; font-weight: 500; color: {muted_ink}; margin-top: 3px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
</style></head>
<body>
  <div class="canvas">
    <div class="eyebrow">BRAND IDENTITY &amp; OFFICIAL LOGO REFERENCE — {html.escape(name.upper())}</div>
    <div class="lockup">
      <img src="data:image/png;base64,{logo_b64}" alt="logo" />
      <div class="wordmark">{html.escape(name)}</div>
    </div>
    <div class="palette">
      {"".join(swatches_html)}
    </div>
  </div>
</body></html>"""

        with tempfile.TemporaryDirectory(prefix="brand-card-") as tmpdir:
            html_file = Path(tmpdir) / "card.html"
            profile_dir = Path(tmpdir) / "chrome-profile"
            html_file.write_text(card_html, encoding="utf-8")
            rendered = False
            try:
                proc = subprocess.run(
                    [
                        browser,
                        "--headless=new",
                        "--no-sandbox",
                        "--disable-gpu",
                        "--disable-crash-reporter",
                        f"--user-data-dir={profile_dir}",
                        "--hide-scrollbars",
                        "--force-device-scale-factor=1",
                        f"--window-size={CARD_W},{CARD_H}",
                        f"--screenshot={out_card}",
                        html_file.as_uri(),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=25,
                )
                if proc.returncode == 0 and out_card.is_file() and out_card.stat().st_size > 0:
                    rendered = True
            except (OSError, subprocess.SubprocessError):
                rendered = False
            if not rendered:
                from playwright.sync_api import sync_playwright

                with sync_playwright() as p:
                    br = _launch_chromium(
                        p,
                        headless=True,
                        args=["--no-sandbox", "--disable-gpu"],
                        executable_path=browser,
                        discover_system=False,
                    )
                    pg = br.new_page(viewport={"width": CARD_W, "height": CARD_H}, device_scale_factor=1)
                    pg.goto(html_file.as_uri(), wait_until="load", timeout=15000)
                    pg.screenshot(path=str(out_card), full_page=False)
                    br.close()
    else:
        # Pure-Pillow fallback when Chrome/Chromium is not available
        img = Image.new("RGB", (CARD_W, CARD_H), _hex_rgb(bg_hex))
        draw = ImageDraw.Draw(img)
        font_lg = ImageFont.load_default()
        draw.text((88, 64), f"BRAND IDENTITY REFERENCE - {name.upper()}", fill=_hex_rgb(ink_hex), font=font_lg)
        with Image.open(logo_png) as lg:
            lg_rgba = lg.convert("RGBA")
            scale = 152 / max(1, lg_rgba.height)
            lg_resized = lg_rgba.resize((max(1, round(lg_rgba.width * scale)), 152), Image.Resampling.LANCZOS)
            img.paste(lg_resized, (88, 260), lg_resized)
            draw.text((88 + lg_resized.width + 36, 320), name, fill=_hex_rgb(wordmark_color), font=font_lg)
        draw.line([(88, 560), (CARD_W - 88, 560)], fill=(210, 218, 228), width=1)
        x_cur = 88
        for hex_val, label in colors[:6]:
            draw.rounded_rectangle([x_cur, 596, x_cur + 46, 642], radius=8, fill=_hex_rgb(hex_val))
            draw.text((x_cur + 58, 602), f"{label} ({hex_val})", fill=_hex_rgb(ink_hex), font=font_lg)
            x_cur += 210
        img.save(out_card, format="PNG")

    with Image.open(out_card) as card_im:
        return {"path": str(out_card), "size": list(card_im.size)}


def _validate_logo(path: Path) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"Logo file not found: {path}")
    if path.suffix.lower() == ".svg":
        root = ET.parse(path).getroot()
        if root.tag.split("}")[-1] != "svg":
            raise ValueError("Expected an SVG root element")
        if not len(root):
            raise ValueError("SVG logo has no graphic elements")
    else:
        with Image.open(path) as image:
            if not image.convert("RGBA").getbbox():
                raise ValueError("Logo has no visible pixels")


def _logo_error(path: Path, exc: Exception, as_json: bool) -> None:
    candidates = []
    try:
        for other in sorted(path.parent.iterdir()):
            if other == path or other.is_symlink() or other.suffix.lower() not in {".svg", ".png", ".jpg", ".jpeg", ".webp"}:
                continue
            try:
                _validate_logo(other)
                if other.suffix.lower() == ".svg":
                    # A valid SVG document can still render entirely transparent.
                    with tempfile.TemporaryDirectory(prefix="logo-probe-") as temp:
                        rasterize_logo(other, Path(temp) / "preview.png", size_px=128)
            except (OSError, ValueError, RuntimeError, ET.ParseError, Image.DecompressionBombError):
                continue
            candidates.append(str(other))
            if len(candidates) == 12:
                break
    except OSError:
        pass
    message = f"Invalid --logo {path}: {exc}. Candidates: {', '.join(candidates) or 'none'}"
    if as_json:
        print(json.dumps(dict(ok=False, code="INVALID_LOGO", error=message, candidates=candidates), ensure_ascii=False))
    print(message, file=sys.stderr)
    raise SystemExit(1)


def main() -> None:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Rasterize SVG/PNG logo to tight RGBA PNG and generate a 1280x720 brand reference card."
    )
    parser.add_argument("--logo", required=True, type=Path, help="Input official brand logo (.svg or .png).")
    parser.add_argument("--name", required=True, type=str, help="Brand wordmark text for the reference card.")
    parser.add_argument(
        "--colors",
        required=True,
        type=str,
        help="Comma-separated '#HEX:Label' palette entries, e.g. '#4D6BFE:Cobalt,#060D1C:Midnight'.",
    )
    parser.add_argument("--out-card", required=True, type=Path, help="Output 1280x720 brand reference PNG.")
    parser.add_argument("--out-logo-png", type=Path, default=None, help="Optional output path for tight RGBA logo PNG.")
    parser.add_argument("--logo-color", type=str, default=None, help="Optional hex color for SVG currentColor.")
    parser.add_argument(
        "--wordmark-color",
        type=str,
        default=None,
        help="Optional hex color for card wordmark (defaults to --ink for PNG logos, or --logo-color/first color for SVG).",
    )
    parser.add_argument("--logo-size", type=int, default=384, help="Rasterization square budget in px (default: 384).")
    parser.add_argument("--bg", type=str, default="#FFFFFF", help="Card background hex color (default: #FFFFFF).")
    parser.add_argument("--ink", type=str, default="#060D1C", help="Card primary text hex color (default: #060D1C).")
    parser.add_argument(
        "--wordmark-font",
        type=str,
        default="Inter, 'PingFang SC', 'Helvetica Neue', Arial, sans-serif",
        help="CSS font-family stack for card wordmark.",
    )
    parser.add_argument("--browser", type=str, default=None, help="Optional Chrome/Chromium binary path.")
    parser.add_argument("--json", action="store_true", help="Emit concise JSON output.")
    args = parser.parse_args()

    logo_path = args.logo.resolve()
    try:
        _validate_logo(logo_path)
    except (OSError, ValueError, ET.ParseError, Image.DecompressionBombError) as exc:
        _logo_error(logo_path, exc, args.json)

    colors = parse_colors_arg(args.colors)
    is_svg = logo_path.suffix.lower() == ".svg"
    effective_logo_color = args.logo_color or colors[0][0]
    effective_wordmark_color = args.wordmark_color or (effective_logo_color if is_svg else args.ink)

    with tempfile.TemporaryDirectory(prefix="brand-ref-work-") as tmpdir:
        logo_png_target = args.out_logo_png.resolve() if args.out_logo_png else (Path(tmpdir) / "logo-tight.png")
        try:
            logo_meta = rasterize_logo(
                logo_path=logo_path,
                out_path=logo_png_target,
                color_hex=effective_logo_color if (args.logo_color or is_svg) else None,
                size_px=args.logo_size,
                browser_path=args.browser,
            )
        except (ValueError, OSError, RuntimeError) as exc:
            _logo_error(logo_path, exc, args.json)
        card_logo_png = Path(
            logo_meta["recommended_for_light_bg"] if _is_light(args.bg) else logo_meta["recommended_for_dark_bg"]
        )
        card_meta = render_brand_card(
            logo_png=card_logo_png if card_logo_png.is_file() else logo_png_target,
            name=args.name,
            colors=colors,
            out_card=args.out_card.resolve(),
            bg_hex=args.bg,
            ink_hex=args.ink,
            accent_hex=effective_wordmark_color,
            wordmark_font=args.wordmark_font,
            browser_path=args.browser,
        )

    payload = {
        "ok": True,
        "logo": logo_meta if args.out_logo_png else {"size": logo_meta["size"], "mode": logo_meta["mode"]},
        "card": card_meta,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(json.dumps(payload, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
