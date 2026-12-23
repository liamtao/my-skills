#!/usr/bin/env python3
"""Universal DOM-to-PPTX Compiler (v2) for 1920x1080 multi-slide HTML decks.

Compiles ANY 1920x1080 HTML slide deck (`web/index.html`) into a 100% natively
editable 16:9 `.pptx` via Playwright DOM geometry + computed styles + python-pptx.

Key guarantees:
  - Layout-agnostic: zero hardcoded templates or fixed slide schemas.
  - True paint order: respects CSS z-index stacking contexts & DOM order.
  - Zero rasterized text: extracts exact rendered lines & inline runs via
    TreeWalker + Range.getClientRects() into native editable PowerPoint textboxes.
  - Accurate CJK & Latin font weight mapping (<a:latin> + <a:ea>).
  - Crisp single-side borders (hairlines, table rules, accent bars) as thin
    filled rectangles instead of 4-sided boxes.
  - Faithful gradients, cropped images, and inline <svg> via 2x DPR captures.
"""
from __future__ import annotations

import argparse
import base64
import functools
import hashlib
import http.server
import io
import json
import math
import os
import re
import shutil
import socketserver
import sys
import tempfile
import threading
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from lxml import etree
from PIL import Image, ImageChops, ImageDraw, ImageOps
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE, MSO_SHAPE_TYPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.oxml.ns import qn
from pptx.util import Pt

CANVAS_W_PX = 1920.0
CANVAS_H_PX = 1080.0
EMU_PER_PX = 6350.0                     # 914_400 EMU/in / 144 px/in
PT_PER_PX = 0.5                         # 72 pt/in / 144 px/in (constant across all canvas ratios)
SLIDE_W_EMU = round(CANVAS_W_PX * EMU_PER_PX)  # 12_192_000 (13.333333 in)
SLIDE_H_EMU = round(CANVAS_H_PX * EMU_PER_PX)  # 6_858_000 (7.5 in)

_RATIO_CANVAS_PX: dict[str, tuple[int, int]] = {
    "16:9": (1920, 1080),
    "3:4": (1080, 1440),
    "9:16": (1080, 1920),
    "1:1": (1440, 1440),
    "1920x1080": (1920, 1080),
    "1080x1440": (1080, 1440),
    "1080x1920": (1080, 1920),
    "1440x1440": (1440, 1440),
}


def resolve_canvas_px(
    ratio: str | None = None,
    width: int | None = None,
    height: int | None = None,
) -> tuple[int, int] | None:
    if width is not None and height is not None and int(width) > 0 and int(height) > 0:
        return int(width), int(height)
    if ratio:
        tok = str(ratio).strip().lower().replace("×", "x").replace("/", ":")
        if tok in _RATIO_CANVAS_PX:
            return _RATIO_CANVAS_PX[tok]
        m = re.fullmatch(r"(\d+)\s*x\s*(\d+)", tok)
        if m and int(m.group(1)) > 0 and int(m.group(2)) > 0:
            return int(m.group(1)), int(m.group(2))
        raise ValueError(f"Unsupported canvas ratio/size: {ratio!r} (expected '16:9', '3:4', '9:16', '1:1', or 'WxH')")
    return None


def _detect_html_canvas_size(
    html_path: Path,
    width: int | None = None,
    height: int | None = None,
    ratio: str | None = None,
) -> tuple[int, int]:
    explicit = resolve_canvas_px(ratio=ratio, width=width, height=height)
    if explicit is not None:
        return explicit
    try:
        txt = html_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        txt = ""
    if txt:
        m_data = re.search(r'\bdata-canvas\s*=\s*["\'](\d+)x(\d+)["\']', txt, re.I)
        if m_data:
            return int(m_data.group(1)), int(m_data.group(2))
        m_ratio = re.search(r'\bdata-ratio\s*=\s*["\']([^"\']+)["\']', txt, re.I)
        if m_ratio:
            try:
                by_ratio = resolve_canvas_px(ratio=m_ratio.group(1))
                if by_ratio is not None:
                    return by_ratio
            except ValueError:
                pass
        m_page = re.search(r"@page\s*\{\s*size\s*:\s*(\d+)px\s+(\d+)px", txt, re.I)
        if m_page:
            return int(m_page.group(1)), int(m_page.group(2))
        m_stage = re.search(
            r"\.(?:deck-stage|slide)\s*\{[^}]*?\bwidth\s*:\s*(\d+)px\s*;[^}]*?\bheight\s*:\s*(\d+)px",
            txt,
            re.I | re.S,
        )
        if m_stage:
            return int(m_stage.group(1)), int(m_stage.group(2))
    return int(round(CANVAS_W_PX)), int(round(CANVAS_H_PX))


def px_emu(value: float) -> int:
    return round(float(value) * EMU_PER_PX)


def px_pt(value: float) -> Pt:
    return Pt(max(1.0, float(value) * PT_PER_PX))


def _load_runtime_utils() -> Any | None:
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
    playwright_obj: Any,
    *,
    headless: bool = True,
    args: list[str] | None = None,
    executable_path: str | None = None,
    chromium_sandbox: bool | None = None,
    discover_system: bool = False,
) -> Any:
    ru = _load_runtime_utils()
    if ru is not None:
        return ru.launch_chromium(
            playwright_obj,
            headless=headless,
            args=args,
            executable_path=executable_path,
            chromium_sandbox=chromium_sandbox,
            discover_system=discover_system,
        )
    launch_kwargs: dict[str, Any] = {"headless": headless}
    if args is not None:
        launch_kwargs["args"] = list(args)
    if chromium_sandbox is not None:
        launch_kwargs["chromium_sandbox"] = chromium_sandbox
    if executable_path:
        launch_kwargs["executable_path"] = executable_path
    return playwright_obj.chromium.launch(**launch_kwargs)


def find_chrome_binary(explicit: str | None = None) -> str | None:
    ru = _load_runtime_utils()
    if ru is not None:
        return ru.find_chrome_binary(explicit)
    if explicit and Path(explicit).is_file():
        return explicit
    env_bin = os.environ.get("CHROME_BIN") or os.environ.get("CHROMIUM_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin
    for cmd in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        found = shutil.which(cmd)
        if found:
            return found
    for path in (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ):
        if Path(path).is_file():
            return path
    return None


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.split("?", 1)[0] == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        super().do_GET()

    def log_message(self, format: str, *args: Any) -> None:
        pass


class _ThreadingStaticServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64


def _start_static_server(root: Path) -> tuple[socketserver.TCPServer, int]:
    handler = functools.partial(_QuietHandler, directory=str(root))
    server = _ThreadingStaticServer(("127.0.0.1", 0), handler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def _infer_serve_root(html_path: Path) -> tuple[Path, str]:
    html_abs = html_path.resolve()
    parent = html_abs.parent
    grandparent = parent.parent
    if grandparent != parent and ((grandparent / "assets").is_dir() or parent.name == "web"):
        root = grandparent
    else:
        root = parent
    return root, html_abs.relative_to(root).as_posix()


# ---------------------------------------------------------------------------
# Color & python-pptx XML helpers
# ---------------------------------------------------------------------------

def parse_css_color(color_str: str | None) -> tuple[RGBColor, float] | None:
    """Parse CSS rgb()/rgba()/#hex into (RGBColor, alpha_0_to_1). Returns None if invalid/transparent."""
    if not color_str:
        return None
    s = color_str.strip()
    if not s or s.lower() == "transparent":
        return None
    if s.startswith("#"):
        hx = s.lstrip("#")
        if len(hx) == 3:
            hx = "".join(c * 2 for c in hx)
        if len(hx) == 6:
            return RGBColor(int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)), 1.0
        if len(hx) == 8:
            return RGBColor(int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)), int(hx[6:8], 16) / 255.0
        return None
    m = re.match(
        r"rgba?\(\s*([\d.]+)\s*[,\s]\s*([\d.]+)\s*[,\s]\s*([\d.]+)\s*(?:[,/]\s*([\d.]+%?)\s*)?\)",
        s,
        re.I,
    )
    if m:
        r = max(0, min(255, round(float(m.group(1)))))
        g = max(0, min(255, round(float(m.group(2)))))
        b = max(0, min(255, round(float(m.group(3)))))
        a_raw = m.group(4)
        if a_raw is None:
            a = 1.0
        elif a_raw.endswith("%"):
            a = max(0.0, min(1.0, float(a_raw[:-1]) / 100.0))
        else:
            a = max(0.0, min(1.0, float(a_raw)))
        return RGBColor(r, g, b), a
    return None


def _attach_alpha(element: Any, alpha: float) -> None:
    if alpha >= 0.999:
        return
    sf = element.find(qn("a:solidFill"))
    if sf is None:
        return
    srgb = sf.find(qn("a:srgbClr"))
    if srgb is None:
        return
    for old in srgb.findall(qn("a:alpha")):
        srgb.remove(old)
    a_el = etree.SubElement(srgb, qn("a:alpha"))
    a_el.set("val", str(round(max(0.0, min(1.0, alpha)) * 100_000)))


def _clear_shape_shadow(shape: Any) -> None:
    shape.shadow.inherit = False
    sp_pr = shape._element.spPr
    for eff in sp_pr.findall(qn("a:effectLst")):
        sp_pr.remove(eff)
    etree.SubElement(sp_pr, qn("a:effectLst"))


def _apply_outer_shadow(shape: Any, shadow_spec: dict[str, Any] | None) -> bool:
    """Attach a soft native OOXML <a:outerShdw> effect to a shape or picture."""
    if not isinstance(shadow_spec, dict) or shape is None:
        return False
    parsed = parse_css_color(str(shadow_spec.get("color") or ""))
    if not parsed:
        return False
    rgb, col_alpha = parsed
    raw_alpha = shadow_spec.get("alpha")
    if isinstance(raw_alpha, (int, float)) and not isinstance(raw_alpha, bool) and math.isfinite(float(raw_alpha)):
        eff_alpha = max(0.0, min(1.0, float(raw_alpha)))
    else:
        eff_alpha = col_alpha
    if eff_alpha <= 0.005:
        return False
    ox = float(shadow_spec.get("offsetX") or 0.0)
    oy = float(shadow_spec.get("offsetY") or 0.0)
    blur_px = max(0.0, float(shadow_spec.get("blur") or 0.0))
    dist_emu = max(0, int(round(math.hypot(ox, oy) * EMU_PER_PX)))
    blur_emu = max(0, int(round(blur_px * EMU_PER_PX)))
    if dist_emu == 0 and blur_emu == 0:
        return False
    deg = math.degrees(math.atan2(oy, ox)) % 360.0
    dir_ooxml = int(round(deg * 60_000.0)) % 21_600_000
    alpha_val = max(1000, min(100_000, int(round(eff_alpha * 100_000.0))))
    hex_rgb = f"{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"

    shape.shadow.inherit = False
    sp_pr = shape._element.spPr
    for eff in sp_pr.findall(qn("a:effectLst")):
        sp_pr.remove(eff)
    eff_lst = etree.SubElement(sp_pr, qn("a:effectLst"))
    outer = etree.SubElement(eff_lst, qn("a:outerShdw"))
    outer.set("blurRad", str(blur_emu))
    outer.set("dist", str(dist_emu))
    outer.set("dir", str(dir_ooxml))
    outer.set("algn", "ctr")
    outer.set("rotWithShape", "0")
    srgb = etree.SubElement(outer, qn("a:srgbClr"))
    srgb.set("val", hex_rgb)
    a_el = etree.SubElement(srgb, qn("a:alpha"))
    a_el.set("val", str(alpha_val))
    return True


PPTX_SAFE_FORMATS = {"PNG", "JPEG", "GIF", "BMP", "TIFF"}
OPAQUE_JPEG_THRESHOLD_BYTES = 200_000
OPAQUE_JPEG_QUALITY = 88
OPAQUE_JPEG_SAVINGS_RATIO = 0.72


def _pil_has_real_alpha(im: Image.Image) -> bool:
    """Return True only when an image carries meaningful transparency (alpha < 252)."""
    if (
        "A" in im.getbands()
        or im.mode in ("RGBA", "LA", "PA")
        or "transparency" in im.info
    ):
        alpha = im.convert("RGBA").getchannel("A")
        lo, _ = alpha.getextrema()
        return bool(lo < 252)
    return False


def _save_optimal_pptx_image(
    im: Image.Image,
    target_dir: Path,
    key: str,
    *,
    has_alpha: bool | None = None,
    existing_png_path: Path | None = None,
) -> Path:
    """Save an image in a PPTX-safe format, compressing large opaque raster images to JPEG q=88 when smaller."""
    target_dir.mkdir(parents=True, exist_ok=True)
    real_alpha = _pil_has_real_alpha(im) if has_alpha is None else bool(has_alpha)
    if real_alpha:
        if existing_png_path is not None:
            return existing_png_path
        safe_png = target_dir / f"safe-{key}.png"
        if not safe_png.is_file():
            im.convert("RGBA").save(safe_png, format="PNG", optimize=True)
        return safe_png

    safe_jpg = target_dir / f"safe-{key}.jpg"
    safe_png = target_dir / f"safe-{key}.png"
    if safe_jpg.is_file():
        return safe_jpg
    if existing_png_path is None and safe_png.is_file():
        return safe_png

    rgb = im.convert("RGB")
    if existing_png_path is not None:
        png_size = existing_png_path.stat().st_size
        if png_size <= OPAQUE_JPEG_THRESHOLD_BYTES:
            return existing_png_path
        jpg_buf = io.BytesIO()
        rgb.save(jpg_buf, format="JPEG", quality=OPAQUE_JPEG_QUALITY, optimize=True)
        jpg_bytes = jpg_buf.getvalue()
        if len(jpg_bytes) < int(png_size * OPAQUE_JPEG_SAVINGS_RATIO):
            safe_jpg.write_bytes(jpg_bytes)
            return safe_jpg
        return existing_png_path

    png_buf = io.BytesIO()
    rgb.save(png_buf, format="PNG", optimize=True)
    png_bytes = png_buf.getvalue()
    if len(png_bytes) > OPAQUE_JPEG_THRESHOLD_BYTES:
        jpg_buf = io.BytesIO()
        rgb.save(jpg_buf, format="JPEG", quality=OPAQUE_JPEG_QUALITY, optimize=True)
        jpg_bytes = jpg_buf.getvalue()
        if len(jpg_bytes) < int(len(png_bytes) * OPAQUE_JPEG_SAVINGS_RATIO):
            safe_jpg.write_bytes(jpg_bytes)
            return safe_jpg
    safe_png.write_bytes(png_bytes)
    return safe_png


def _ensure_pptx_safe_image(path: Path, tmp_dir: Path | None = None) -> Path:
    """Guarantee an image file is in a format python-pptx supports natively (never WEBP/AVIF/MPO)
    and compress large opaque raster images cleanly to high-quality JPEG (q=88) to keep .pptx lightweight.

    Inspects actual image bytes via Pillow (even if a WEBP file is disguised with a .png extension).
    Preserves RGBA alpha losslessly as PNG and leaves small/flat PNGs and existing JPEGs untouched.
    """
    src_abs = path.resolve()
    target_dir = tmp_dir if tmp_dir is not None else Path(tempfile.gettempdir())
    with Image.open(src_abs) as im:
        fmt = (im.format or "").upper()
        if fmt in ("JPEG", "GIF"):
            return src_abs
        st = src_abs.stat()
        key = hashlib.sha1(f"{src_abs}:{st.st_mtime_ns}:{st.st_size}".encode("utf-8")).hexdigest()[:16]
        if fmt == "PNG":
            if st.st_size <= OPAQUE_JPEG_THRESHOLD_BYTES:
                return src_abs
            return _save_optimal_pptx_image(im, target_dir, key, existing_png_path=src_abs)
        return _save_optimal_pptx_image(im, target_dir, key)


def _prepare_bg_cover_image(
    img_path: Path,
    tmp_dir: Path,
    canvas_w: float = CANVAS_W_PX,
    canvas_h: float = CANVAS_H_PX,
) -> Path:
    """Ensure slide background image is PPTX-safe and center-cropped to the slide aspect if aspect differs > 6%."""
    safe_path = _ensure_pptx_safe_image(img_path, tmp_dir)
    target_ratio = float(canvas_w) / float(canvas_h)
    with Image.open(safe_path) as im:
        w, h = im.size
        if w <= 0 or h <= 0:
            return safe_path
        ratio = w / float(h)
        if abs(ratio - target_ratio) / target_ratio <= 0.06:
            return safe_path
        if ratio > target_ratio:
            new_w = max(1, int(round(h * target_ratio)))
            x0 = (w - new_w) // 2
            cropped = im.crop((x0, 0, x0 + new_w, h))
        else:
            new_h = max(1, int(round(w / target_ratio)))
            y0 = (h - new_h) // 2
            cropped = im.crop((0, y0, w, y0 + new_h))
        key = hashlib.sha1(f"cover:{int(canvas_w)}x{int(canvas_h)}:{safe_path}:{w}x{h}".encode("utf-8")).hexdigest()[:16]
        return _save_optimal_pptx_image(cropped, tmp_dir, f"bg-{int(canvas_w)}x{int(canvas_h)}-{key}")


def set_slide_solid_bg(slide: Any, rgb: RGBColor) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = rgb


def set_slide_picture_bg(slide: Any, img_path: Path, tmp_dir: Path | None = None) -> None:
    """Set a locked native OOXML slide background (<p:bg><p:bgPr><a:blipFill>) with SHA-1 deduplication."""
    safe_path = _ensure_pptx_safe_image(img_path, tmp_dir)
    _, r_id = slide.part.get_or_add_image_part(str(safe_path))

    c_sld = slide._element.cSld
    for old_bg in c_sld.findall(qn("p:bg")):
        c_sld.remove(old_bg)

    bg_el = etree.Element(qn("p:bg"))
    bg_pr = etree.SubElement(bg_el, qn("p:bgPr"))
    blip_fill = etree.SubElement(bg_pr, qn("a:blipFill"))
    blip_fill.set("dpi", "0")
    blip_fill.set("rotWithShape", "1")
    blip = etree.SubElement(blip_fill, qn("a:blip"))
    blip.set(qn("r:embed"), r_id)
    stretch = etree.SubElement(blip_fill, qn("a:stretch"))
    etree.SubElement(stretch, qn("a:fillRect"))
    etree.SubElement(bg_pr, qn("a:effectLst"))

    # <p:bg> must precede <p:spTree> inside <p:cSld> per OOXML schema
    c_sld.insert(0, bg_el)


def add_native_shape(
    slide: Any,
    x: float,
    y: float,
    w: float,
    h: float,
    fill_rgba: tuple[RGBColor, float] | None = None,
    border_rgba: tuple[RGBColor, float] | None = None,
    border_width_px: float = 0.0,
    radius_px: float = 0.0,
    border_style: str = "solid",
    shape_kind: str | None = None,
) -> Any:
    min_side = max(1.0, min(w, h))
    aspect = (w / h) if h > 0 else 1.0
    is_diamond = str(shape_kind or "").strip().lower() == "diamond"
    is_oval = (not is_diamond) and (radius_px >= (min_side / 2.0) - 1.2) and (0.85 <= aspect <= 1.18)
    is_rounded = (not is_diamond) and (not is_oval) and (radius_px >= 1.5)

    if is_diamond:
        shape_type = MSO_SHAPE.DIAMOND
    elif is_oval:
        shape_type = MSO_SHAPE.OVAL
    elif is_rounded:
        shape_type = MSO_SHAPE.ROUNDED_RECTANGLE
    else:
        shape_type = MSO_SHAPE.RECTANGLE

    shape = slide.shapes.add_shape(
        shape_type,
        px_emu(x),
        px_emu(y),
        max(1, px_emu(w)),
        max(1, px_emu(h)),
    )
    if is_rounded:
        try:
            shape.adjustments[0] = min(0.5, max(0.0, float(radius_px) / min_side))
        except Exception:
            pass

    if fill_rgba and fill_rgba[1] > 0.01:
        shape.fill.solid()
        shape.fill.fore_color.rgb = fill_rgba[0]
        _attach_alpha(shape.fill._xPr, fill_rgba[1])
    else:
        shape.fill.background()

    if border_rgba and border_rgba[1] > 0.01 and border_width_px > 0.1:
        shape.line.color.rgb = border_rgba[0]
        shape.line.width = Pt(max(0.35, border_width_px * PT_PER_PX))
        if border_style == "dashed":
            shape.line.dash_style = MSO_LINE_DASH_STYLE.DASH
        elif border_style == "dotted":
            shape.line.dash_style = MSO_LINE_DASH_STYLE.ROUND_DOT
        ln = shape._element.spPr.find(qn("a:ln"))
        if ln is not None:
            _attach_alpha(ln, border_rgba[1])
    else:
        shape.line.fill.background()

    _clear_shape_shadow(shape)
    return shape


def _add_styled_line(
    slide: Any,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    color_rgb: RGBColor,
    alpha: float,
    width_px: float,
    style: str = "solid",
) -> Any:
    conn = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT,
        px_emu(x1),
        px_emu(y1),
        px_emu(x2),
        px_emu(y2),
    )
    conn.line.color.rgb = color_rgb
    conn.line.width = Pt(max(0.5, width_px * PT_PER_PX))
    if style == "dashed":
        conn.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    elif style == "dotted":
        conn.line.dash_style = MSO_LINE_DASH_STYLE.ROUND_DOT
    ln = conn._element.spPr.find(qn("a:ln"))
    if ln is not None:
        _attach_alpha(ln, alpha)
    _clear_shape_shadow(conn)
    return conn


_EXPLICIT_SANS_FONTS: dict[str, str] = {
    "arial": "Arial",
    "segoe ui": "Segoe UI",
    "calibri": "Calibri",
    "verdana": "Verdana",
    "tahoma": "Tahoma",
    "trebuchet ms": "Trebuchet MS",
    "helvetica": "Helvetica",
    "helvetica neue": "Helvetica Neue",
}

_EXPLICIT_SERIF_FONTS: dict[str, str] = {
    "times new roman": "Times New Roman",
    "georgia": "Georgia",
}

_EXPLICIT_MONO_FONTS: dict[str, str] = {
    "consolas": "Consolas",
    "courier new": "Courier New",
}

_EXPLICIT_CJK_FONTS: dict[str, str] = {
    "simsun": "SimSun",
    "simhei": "SimHei",
    "kaiti": "KaiTi",
    "fangsong": "FangSong",
    "microsoft yahei": "Microsoft YaHei",
    "pingfang sc": "PingFang SC",
    "hiragino sans gb": "Hiragino Sans GB",
    "noto sans sc": "Noto Sans SC",
    "noto serif sc": "Noto Serif SC",
    "source han sans": "Source Han Sans",
    "source han sans sc": "Source Han Sans",
    "source han sans cn": "Source Han Sans",
    "source han serif": "Source Han Serif",
    "source han serif sc": "Source Han Serif",
    "source han serif cn": "Source Han Serif",
    "stsong": "STSong",
    "stsongti-sc-black": "STSongti-SC-Black",
    "songti sc": "Songti SC",
    "stheiti": "STHeiti",
    "stkaiti": "STKaiti",
}


_EXPLICIT_CJK_PREFIXES: tuple[str, ...] = (
    "noto sans cjk",
    "noto serif cjk",
    "noto sans sc",
    "noto serif sc",
    "noto sans tc",
    "noto serif tc",
    "noto sans jp",
    "noto serif jp",
    "noto sans kr",
    "noto serif kr",
    "source han sans",
    "source han serif",
    "hiragino ",
    "pingfang ",
    "yu gothic",
    "yu mincho",
    "meiryo",
    "malgun gothic",
    "apple sd gothic",
    "microsoft yahei",
    "microsoft jhenghei",
    "nsimsun",
    "stfangsong",
    "wenquanyi",
    "lxgw",
    "alibaba puhuiti",
    "harmonyos sans",
)


def _find_explicit_cjk_font(tokens: list[str]) -> str | None:
    """Return the first explicit CJK font family name from a CSS font-family token list."""
    for raw_tok in tokens:
        low = raw_tok.lower()
        if low in _EXPLICIT_CJK_FONTS:
            return _EXPLICIT_CJK_FONTS[low]
        if any(low.startswith(pref) for pref in _EXPLICIT_CJK_PREFIXES):
            return raw_tok
        if any("\u3040" <= ch <= "\u9fff" or "\uac00" <= ch <= "\ud7af" for ch in raw_tok):
            return raw_tok
    return None


def map_fonts(
    font_family_css: str,
    font_weight: int,
    *,
    font_profile: str = "auto",
) -> tuple[str, str, bool]:
    """Map CSS fontFamily + numeric fontWeight to cross-platform (latin_typeface, ea_typeface, bold)."""
    ff = (font_family_css or "").lower()
    bold = font_weight >= 600

    prof = (font_profile or "auto").strip().lower()
    if prof == "auto":
        if sys.platform == "win32" or os.name == "nt":
            resolved_profile = "windows"
        elif sys.platform == "darwin":
            resolved_profile = "macos"
        else:
            resolved_profile = "cross-platform"
    elif prof in ("windows", "macos", "cross-platform"):
        resolved_profile = prof
    else:
        resolved_profile = "cross-platform"

    tokens = [t.strip().strip("'\"").strip() for t in (font_family_css or "").split(",") if t.strip()]
    tokens_lower = [t.lower() for t in tokens]
    first_tok = tokens_lower[0] if tokens_lower else ""

    explicit_ea = _find_explicit_cjk_font(tokens)

    # Preserve explicit standard cross-platform CSS fonts when listed first
    if first_tok in _EXPLICIT_MONO_FONTS:
        return _EXPLICIT_MONO_FONTS[first_tok], explicit_ea or "Microsoft YaHei", bold
    if first_tok in _EXPLICIT_SERIF_FONTS:
        default_serif_ea = (
            "SimSun"
            if resolved_profile in ("windows", "cross-platform")
            else ("STSongti-SC-Black" if font_weight >= 800 else "Songti SC")
        )
        return _EXPLICIT_SERIF_FONTS[first_tok], explicit_ea or default_serif_ea, bold
    if first_tok == "arial black":
        return "Arial Black", explicit_ea or "Microsoft YaHei", True
    if first_tok in _EXPLICIT_SANS_FONTS:
        return _EXPLICIT_SANS_FONTS[first_tok], explicit_ea or "Microsoft YaHei", bold

    # Check monospace
    if any(tok in ff for tok in ("menlo", "sf mono", "jetbrains mono", "fira code", "consolas", "courier new", "ui-monospace", "monospace")):
        ea_mono = explicit_ea or "Microsoft YaHei"
        if resolved_profile == "windows":
            return "Consolas", ea_mono, bold
        if resolved_profile == "cross-platform":
            return "Courier New", ea_mono, bold
        return "Menlo", ea_mono, bold

    # Check serif (ignore generic 'sans-serif' when checking for 'serif')
    ff_no_sans = ff.replace("sans-serif", "")
    if any(tok in ff_no_sans for tok in ("songti", "stsong", "georgia", "serif", "times", "simsun", "mincho")):
        if explicit_ea:
            return "Georgia", explicit_ea, bold
        if resolved_profile in ("windows", "cross-platform"):
            return "Georgia", "SimSun", bold
        ea = "STSongti-SC-Black" if font_weight >= 800 else "Songti SC"
        return "Georgia", ea, bold

    # Generic / webfont sans-serif: map >=800 heavy display weight to Arial Black across platforms
    ea_sans = explicit_ea or "Microsoft YaHei"
    if font_weight >= 800:
        return "Arial Black", ea_sans, True
    if resolved_profile == "windows":
        return "Segoe UI", ea_sans, bold
    if resolved_profile == "cross-platform":
        return "Arial", ea_sans, bold
    return "Helvetica Neue", ea_sans, bold


def _set_run_fonts(run: Any, latin_typeface: str, ea_typeface: str) -> None:
    r_pr = run._r.get_or_add_rPr()
    latin = r_pr.find(qn("a:latin"))
    if latin is None:
        latin = etree.SubElement(r_pr, qn("a:latin"))
    latin.set("typeface", latin_typeface)

    ea = r_pr.find(qn("a:ea"))
    if ea is None:
        ea = etree.SubElement(r_pr, qn("a:ea"))
    ea.set("typeface", ea_typeface)


def _set_run_letter_spacing_px(run: Any, ls_px: float) -> None:
    if abs(ls_px) < 0.05:
        return
    spc = round(ls_px * PT_PER_PX * 100.0)
    run._r.get_or_add_rPr().set("spc", str(spc))


# Midline punctuation that PowerPoint maps to <a:latin> by default (causing baseline drop
# in Latin fonts instead of vertical centering in CJK/East Asian fonts).
_EA_MIDLINE_PUNCT_RE = re.compile(r"([\u00b7\u2014\u2022\u2026]+)")


def _split_ea_midline_punct_segments(text: str) -> list[tuple[str, bool]]:
    """Split a run into (segment, use_ea_for_latin) tuples so only midline punctuation
    (`·`, `—`, `•`, `…`) switches <a:latin> to the East Asian typeface without polluting
    adjacent Latin letters or digits in the same run.
    """
    if not text:
        return []
    if not _EA_MIDLINE_PUNCT_RE.search(text):
        return [(text, False)]
    out: list[tuple[str, bool]] = []
    for part in _EA_MIDLINE_PUNCT_RE.split(text):
        if not part:
            continue
        out.append((part, bool(_EA_MIDLINE_PUNCT_RE.fullmatch(part))))
    return out


def _run_style_signature(run_data: dict[str, Any]) -> tuple[Any, ...]:
    return (
        str(run_data.get("fontFamily", "")),
        round(float(run_data.get("fontSize", 24.0)), 2),
        int(run_data.get("fontWeight", 400)),
        str(run_data.get("fontStyle", "normal")).lower(),
        bool(run_data.get("underline")),
        str(run_data.get("color", "")),
        round(float(run_data.get("opacity", 1.0)), 3),
        round(float(run_data.get("letterSpacingPx", 0.0)), 2),
    )


def _coalesce_runs(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    prev_sig: tuple[Any, ...] | None = None
    for r in runs:
        txt = str(r.get("text") or "")
        if not txt:
            continue
        sig = _run_style_signature(r)
        if merged and prev_sig == sig:
            merged[-1]["text"] = str(merged[-1]["text"]) + txt
        else:
            nr = dict(r)
            nr["text"] = txt
            merged.append(nr)
            prev_sig = sig
    return merged


def add_native_textbox(
    slide: Any,
    tb: dict[str, Any],
    *,
    canvas_w: float = CANVAS_W_PX,
    font_profile: str = "auto",
    wrap_mode: str = "reflow",
) -> Any:
    """Emit a native editable textbox from extracted visual lines & inline runs.

    In `wrap_mode="reflow"` (default), soft-wrapped visual lines carrying `joinFromPrev`
    ("space" or "direct") are merged back into logical reflowable paragraphs with
    `word_wrap = True`, while single-line / hard-broken boxes preserve `word_wrap = False`
    and legacy manifests without `joinFromPrev` behave identically to `exact`.
    """
    lines = tb.get("lines") or []
    if not lines:
        return None

    is_rtl = str(tb.get("direction") or "ltr").strip().lower() == "rtl"
    align_str = (tb.get("align") or "left").strip().lower()
    if align_str == "start":
        align_str = "right" if is_rtl else "left"
    elif align_str == "end":
        align_str = "left" if is_rtl else "right"
    if align_str == "center":
        pp_align = PP_ALIGN.CENTER
    elif align_str == "right":
        pp_align = PP_ALIGN.RIGHT
    else:
        pp_align = PP_ALIGN.LEFT

    max_fs = max(
        (float(r.get("fontSize", 24.0)) for ln in lines for r in (ln.get("runs") or [])),
        default=24.0,
    )
    has_heavy_run = any(
        int(r.get("fontWeight", 400)) >= 800
        for ln in lines
        for r in (ln.get("runs") or [])
    )

    line_lefts = [float(ln["x"]) for ln in lines]
    line_rights = [float(ln["x"]) + float(ln["w"]) for ln in lines]
    line_tops = [float(ln["y"]) for ln in lines]
    line_bottoms = [float(ln["y"]) + float(ln["h"]) for ln in lines]

    min_x = min(line_lefts)
    max_x = max(line_rights)
    raw_w = max(1.0, max_x - min_x)

    # Defensively parse optional blockWidth (ignore non-numeric / bool / huge-int / non-positive values)
    raw_bw = tb.get("blockWidth")
    block_w = 0.0
    if isinstance(raw_bw, (int, float)) and not isinstance(raw_bw, bool):
        try:
            bw_val = float(raw_bw)
        except (TypeError, ValueError, OverflowError):
            bw_val = 0.0
        if math.isfinite(bw_val) and bw_val > 0.0:
            block_w = bw_val

    # Defensively parse optional CSS rotationDeg (preserve 0° path unchanged when absent or <= 0.5°)
    raw_rot = tb.get("rotationDeg")
    rot_deg = 0.0
    if isinstance(raw_rot, (int, float)) and not isinstance(raw_rot, bool):
        try:
            rv = float(raw_rot)
        except (TypeError, ValueError, OverflowError):
            rv = 0.0
        if math.isfinite(rv):
            mod_rot = rv % 360.0
            if mod_rot > 0.5 and (360.0 - mod_rot) > 0.5:
                rot_deg = rv
    is_rotated = abs(rot_deg) > 0.5

    # Group visual lines into logical paragraphs when reflow mode is enabled and metadata exists
    use_reflow = (
        str(wrap_mode or "reflow").strip().lower() == "reflow"
        and any("joinFromPrev" in ln for ln in lines)
    )
    paragraphs_data: list[dict[str, Any]] = []
    if use_reflow:
        for l_idx, ln in enumerate(lines):
            if l_idx > 0:
                raw_join = ln.get("joinFromPrev")
                join_mode = raw_join.strip().lower() if isinstance(raw_join, str) else "hard"
                if join_mode not in ("hard", "space", "direct"):
                    join_mode = "hard"
            else:
                join_mode = "hard"
            line_runs = [dict(r) for r in (ln.get("runs") or []) if r.get("text")]
            if l_idx == 0 or join_mode == "hard" or not paragraphs_data:
                paragraphs_data.append({"runs": line_runs, "line_indices": [l_idx]})
            else:
                cur_para = paragraphs_data[-1]
                if join_mode == "space" and cur_para["runs"]:
                    last_txt = str(cur_para["runs"][-1].get("text") or "")
                    if not last_txt.endswith(" "):
                        cur_para["runs"][-1]["text"] = last_txt + " "
                cur_para["runs"].extend(line_runs)
                cur_para["line_indices"].append(l_idx)
        for p_obj in paragraphs_data:
            p_obj["runs"] = _coalesce_runs(p_obj["runs"])
        has_soft_wrapped_para = any(len(p_obj["line_indices"]) >= 2 for p_obj in paragraphs_data)
        # Mixed narrow soft-wrap + overflowing nowrap line: if any line overflows block_w,
        # widening the entire box to raw_w would unwrap narrow soft-wrapped lines -> fall back to exact mode.
        if has_soft_wrapped_para and block_w > 0.0 and raw_w > block_w + 2.0:
            paragraphs_data = [
                {
                    "runs": [dict(r) for r in (ln.get("runs") or []) if r.get("text")],
                    "line_indices": [l_idx],
                }
                for l_idx, ln in enumerate(lines)
            ]
            has_soft_wrapped_para = False
    else:
        for l_idx, ln in enumerate(lines):
            paragraphs_data.append(
                {
                    "runs": [dict(r) for r in (ln.get("runs") or []) if r.get("text")],
                    "line_indices": [l_idx],
                }
            )
        has_soft_wrapped_para = False

    # Safe width padding so Keynote/PowerPoint/LibreOffice font metric differences
    # (especially wider 'Arial Black' advance widths for >=800 runs) NEVER cause unintended wraps.
    pad_w = max(14.0, max_fs * 0.28)
    if has_heavy_run:
        pad_w = max(pad_w, raw_w * 0.12 + max_fs * 0.28)

    if has_soft_wrapped_para:
        if block_w > 0.0:
            # Keep box_w tight to block_w (plus minimal metric safety margin) so narrow wrap columns stay intact
            safety = max(4.0, max_fs * 0.12)
            reflow_w = max(raw_w + safety, block_w + safety)
            if has_heavy_run:
                reflow_w = max(reflow_w, block_w + max(6.0, max_fs * 0.16), raw_w + max(6.0, max_fs * 0.16))
        else:
            reflow_w = raw_w + max(8.0, max_fs * 0.22)
            if has_heavy_run:
                reflow_w = max(reflow_w, raw_w + pad_w)
        if pp_align == PP_ALIGN.CENTER:
            center_x = sum((l + r) * 0.5 for l, r in zip(line_lefts, line_rights)) / len(lines)
            box_w = reflow_w
            box_x = center_x - box_w * 0.5
        elif pp_align == PP_ALIGN.RIGHT:
            box_w = reflow_w
            box_x = max_x - box_w
        else:
            box_x = min_x
            box_w = reflow_w
    else:
        if pp_align == PP_ALIGN.CENTER:
            center_x = sum((l + r) * 0.5 for l, r in zip(line_lefts, line_rights)) / len(lines)
            box_w = raw_w + pad_w * 2.0
            box_x = center_x - box_w * 0.5
        elif pp_align == PP_ALIGN.RIGHT:
            box_w = raw_w + pad_w
            box_x = max_x - box_w
        else:
            box_x = min_x
            box_w = raw_w + pad_w

    if (has_heavy_run or has_soft_wrapped_para) and not is_rotated:
        max_canvas_w = max(1.0, float(canvas_w))
        # Only clamp padding expansion against [min(0, min_x), max(canvas_w, max_x)]
        # so intentionally off-slide text preserves its exact center-x / anchor.
        min_bound = min(0.0, min_x)
        max_bound = max(max_canvas_w, max_x)
        avail_w = max(1.0, max_bound - min_bound)
        if pp_align == PP_ALIGN.RIGHT:
            anchor_right = min(max_x, max_bound)
            if box_x < min_bound:
                box_x = min_bound
                box_w = max(1.0, anchor_right - min_bound)
            elif box_x + box_w > max_bound:
                box_w = min(box_w, avail_w)
                box_x = max(min_bound, max_bound - box_w)
        elif pp_align == PP_ALIGN.CENTER:
            # Preserve exact center_x whenever the visual lines are intentionally off-slide
            if min_x >= 0.0 and max_x <= max_canvas_w and (box_x < min_bound or box_x + box_w > max_bound):
                if min_bound < center_x < max_bound:
                    half_w = min(box_w * 0.5, center_x - min_bound, max_bound - center_x)
                    if half_w * 2.0 >= raw_w:
                        box_w = max(1.0, half_w * 2.0)
                        box_x = center_x - half_w
                    else:
                        box_w = min(box_w, avail_w)
                        box_x = max(min_bound, min(center_x - box_w * 0.5, max_bound - box_w))
                else:
                    box_w = min(box_w, avail_w)
                    box_x = max(min_bound, min(box_x, max_bound - box_w))
        else:
            if box_x < min_bound:
                box_x = min_bound
            if box_x + box_w > max_bound:
                box_w = max(1.0, max_bound - box_x)

    # Vertical geometry: use exact visual top & height
    min_y = min(line_tops)
    max_y = max(line_bottoms)
    box_h = max(max_y - min_y + max(6.0, max_fs * 0.15), max_fs * 1.15)

    # Compute per-paragraph internal line spacing strictly from consecutive soft-joined lines
    # within each paragraph (never polluted by hard-break gaps between paragraphs), and compute
    # explicit space_before across hard breaks when extra vertical gap exists.
    para_line_steps: list[float] = []
    for p_idx, p_obj in enumerate(paragraphs_data):
        l_indices = p_obj["line_indices"]
        internal_steps: list[float] = []
        for k in range(len(l_indices) - 1):
            st = float(lines[l_indices[k + 1]]["y"]) - float(lines[l_indices[k]]["y"])
            if st > 1.0:
                internal_steps.append(st)
        if internal_steps:
            para_line_steps.append(sum(internal_steps) / len(internal_steps))
        else:
            ln0 = lines[l_indices[0]]
            p_fs = max((float(r.get("fontSize", 24.0)) for r in p_obj["runs"]), default=max_fs)
            default_step = max(float(ln0["h"]), p_fs * 1.15)
            # Measure compact line-to-line step for legacy manifests (no joinFromPrev) AND for
            # unmerged soft-wrapped lines (exact mode or mixed-width nowrap fallback), while keeping
            # explicit hard breaks separate so extra vertical gaps become space_before on the next paragraph.
            used_measured_step = False
            if p_idx + 1 < len(paragraphs_data):
                next_l0 = paragraphs_data[p_idx + 1]["line_indices"][0]
                next_join = lines[next_l0].get("joinFromPrev")
                next_join_norm = next_join.strip().lower() if isinstance(next_join, str) else None
                if next_join is None or next_join_norm in ("space", "direct"):
                    delta = float(lines[next_l0]["y"]) - float(ln0["y"])
                    if 1.0 < delta <= default_step * 1.45:
                        default_step = delta
                        used_measured_step = True
            if not used_measured_step and p_idx > 0:
                cur_join = ln0.get("joinFromPrev")
                cur_join_norm = cur_join.strip().lower() if isinstance(cur_join, str) else None
                if cur_join is None or cur_join_norm in ("space", "direct"):
                    prev_l_last = paragraphs_data[p_idx - 1]["line_indices"][-1]
                    delta_prev = float(ln0["y"]) - float(lines[prev_l_last]["y"])
                    if 1.0 < delta_prev <= default_step * 1.45:
                        default_step = delta_prev
            para_line_steps.append(default_step)

    para_space_before_px: list[float] = [0.0] * len(paragraphs_data)
    for p_idx in range(1, len(paragraphs_data)):
        prev_last_l = paragraphs_data[p_idx - 1]["line_indices"][-1]
        next_first_l = paragraphs_data[p_idx]["line_indices"][0]
        prev_step = para_line_steps[p_idx - 1]
        expected_next_y = float(lines[prev_last_l]["y"]) + prev_step
        extra_gap = float(lines[next_first_l]["y"]) - expected_next_y
        if extra_gap > 2.0:
            para_space_before_px[p_idx] = extra_gap

    # Calibrate Keynote first-line vertical baseline against Chromium Range.getClientRects():
    # - Single-line large display glyphs use Keynote default leading and sit slightly low -> lift ~4%.
    # - Multi-line blocks with tight fixed line_spacing (step < line0_h) lose top half-leading on line 0
    #   in Keynote and shift upward -> compensate downward proportionally to (line0_h - step0).
    y_nudge = 0.0
    if max_fs >= 64.0:
        y_nudge = -max_fs * 0.04
    if len(lines) > 1 and para_line_steps:
        line0_h = float(lines[0]["h"])
        step0 = para_line_steps[0]
        if line0_h > step0:
            y_nudge += min(max_fs * 0.22, (line0_h - step0) * 0.45)

    if is_rotated:
        y_nudge = 0.0
        cx0 = (min_x + max_x) * 0.5
        cy0 = (min_y + max_y) * 0.5
        box_cx_unrot = box_x + box_w * 0.5
        box_cy_unrot = min_y + box_h * 0.5
        du = box_cx_unrot - cx0
        dv = box_cy_unrot - cy0
        theta = math.radians(rot_deg)
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)
        final_cx = cx0 + du * cos_t - dv * sin_t
        final_cy = cy0 + du * sin_t + dv * cos_t
        place_x = final_cx - box_w * 0.5
        place_y = final_cy - box_h * 0.5
    else:
        place_x = box_x
        place_y = min_y + y_nudge

    # Shared labels are single-line, nowrap objects. Keep the shell box,
    # including its right edge, rather than padding the glyph bounds.
    chrome = tb.get("chrome")
    if isinstance(chrome, dict) and len(lines) == 1 and not is_rotated:
        rect = chrome.get("rect")
        if isinstance(rect, dict):
            place_x, place_y, box_w, box_h = (float(rect[k]) for k in ("x", "y", "w", "h"))

    box = slide.shapes.add_textbox(
        px_emu(place_x),
        px_emu(place_y),
        max(1, px_emu(box_w)),
        max(1, px_emu(box_h)),
    )
    if is_rotated:
        box.rotation = rot_deg % 360.0
    tf = box.text_frame
    tf.clear()
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    is_slot_placeholder = bool(tb.get("isSlotPlaceholder"))
    tf.word_wrap = bool(has_soft_wrapped_para or is_slot_placeholder)
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.vertical_anchor = MSO_ANCHOR.TOP

    for p_idx, p_obj in enumerate(paragraphs_data):
        p = tf.paragraphs[0] if p_idx == 0 else tf.add_paragraph()
        p.alignment = pp_align
        if is_rtl:
            p._p.get_or_add_pPr().set("rtl", "1")
        sb_px = para_space_before_px[p_idx]
        p.space_before = Pt(round(sb_px * PT_PER_PX, 2)) if sb_px > 2.0 else Pt(0)
        p.space_after = Pt(0)
        if len(lines) > 1:
            step_px = para_line_steps[p_idx]
            p.line_spacing = Pt(max(4.0, step_px * PT_PER_PX))

        for run_data in p_obj["runs"]:
            txt = run_data.get("text", "")
            if not txt:
                continue
            fs_px = float(run_data.get("fontSize", 24.0))
            fw = int(run_data.get("fontWeight", 400))
            latin, ea, is_bold = map_fonts(run_data.get("fontFamily", ""), fw, font_profile=font_profile)
            is_italic = str(run_data.get("fontStyle", "normal")).lower() in ("italic", "oblique")
            is_underline = bool(run_data.get("underline"))
            parsed = parse_css_color(run_data.get("color"))
            eff_alpha = float(run_data.get("opacity", 1.0))
            ls_px = float(run_data.get("letterSpacingPx", 0.0))
            for seg_txt, use_ea_latin in _split_ea_midline_punct_segments(txt):
                run = p.add_run()
                run.text = seg_txt
                seg_latin = ea if (use_ea_latin and ea) else latin
                run.font.name = seg_latin
                _set_run_fonts(run, seg_latin, ea)
                run.font.size = px_pt(fs_px)
                run.font.bold = is_bold
                run.font.italic = is_italic
                if is_underline:
                    run.font.underline = True

                if parsed:
                    rgb, col_a = parsed
                    run.font.color.rgb = rgb
                    final_a = col_a * eff_alpha
                    if final_a < 0.999:
                        _attach_alpha(run._r.get_or_add_rPr(), final_a)

                _set_run_letter_spacing_px(run, ls_px)

    return box


# ---------------------------------------------------------------------------
# Browser DOM Extraction Script & Versioned Slide Manifest
# ---------------------------------------------------------------------------
#
# Slide Manifest Schema (manifest_version = 1):
# {
#   "manifest_version": 1,
#   "canvas": { "width": 1920, "height": 1080 },
#   "slides": [
#     {
#       "slideIdx": 1,
#       "backgroundColor": "rgb(255, 255, 255)",
#       "hasBackgroundImage": false,
#       "backgroundImageCss": "",
#       "motionPreset": "none",
#       "transition": "auto",
#       "transitionDur": null,
#       "hasVisibleText": true,
#       "items": [ ... ],           # paint-ordered DOM items from extract_slide_dom.js
#       "captureRequests": [        # descriptors for elements/backgrounds needing raster capture
#         { "captureId": "h2p-1-1", "kind": "svg", "slideIdx": 1, "rect": {...}, "hideChildren": false }
#       ]
#     }
#   ]
# }

MANIFEST_VERSION = 1
_VALID_MANIFEST_ITEM_KINDS = frozenset(
    {"box", "table", "transformed_visual", "gradient_box", "svg", "img", "text"}
)


def resolve_extract_slide_dom_js_path() -> Path:
    here = Path(__file__).resolve().parent
    candidates: list[Path] = [here / "extract_slide_dom.js"]
    for env_key in ("OIL_SLIDE_DIR", "OIL_ART_PPT_DIR"):
        env_val = (os.environ.get(env_key) or "").strip()
        if env_val:
            candidates.append(Path(env_val).resolve() / "scripts" / "extract_slide_dom.js")
    candidates.extend(
        [
            here.parent / "oil-slide" / "scripts" / "extract_slide_dom.js",
            here.parent.parent / "oil-slide" / "oil-slide" / "scripts" / "extract_slide_dom.js",
        ]
    )
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    raise FileNotFoundError(
        f"Cannot locate extract_slide_dom.js (searched: {[str(c) for c in candidates]})"
    )


_EXTRACT_SLIDE_DOM_JS_PATH_CACHE: Path | None = None
_EXTRACT_SLIDE_DOM_JS_CACHE: str | None = None


def _get_extract_slide_dom_js_path() -> Path:
    global _EXTRACT_SLIDE_DOM_JS_PATH_CACHE
    if _EXTRACT_SLIDE_DOM_JS_PATH_CACHE is None:
        _EXTRACT_SLIDE_DOM_JS_PATH_CACHE = resolve_extract_slide_dom_js_path()
    return _EXTRACT_SLIDE_DOM_JS_PATH_CACHE


def _get_extract_slide_dom_js() -> str:
    global _EXTRACT_SLIDE_DOM_JS_CACHE
    if _EXTRACT_SLIDE_DOM_JS_CACHE is None:
        _EXTRACT_SLIDE_DOM_JS_CACHE = _get_extract_slide_dom_js_path().read_text(encoding="utf-8")
    return _EXTRACT_SLIDE_DOM_JS_CACHE


def __getattr__(name: str) -> Any:
    if name == "EXTRACT_SLIDE_DOM_JS":
        return _get_extract_slide_dom_js()
    if name == "EXTRACT_SLIDE_DOM_JS_PATH":
        return _get_extract_slide_dom_js_path()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _is_within_root(candidate: Path, root: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _resolve_local_img_path(
    src: str,
    serve_root: Path,
    port: int,
    allowed_root: Path | None = None,
) -> Path | None:
    if not src or src.startswith("data:") or src.startswith("blob:") or "\0" in src:
        return None
    serve_abs = serve_root.resolve()
    boundary = allowed_root.resolve() if allowed_root is not None else serve_abs
    parsed = urllib.parse.urlparse(src)
    if parsed.scheme in ("http", "https"):
        # Static HTTP URLs resolve ONLY for the local render server's exact host and bound port.
        if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port != port:
            return None
        rel = urllib.parse.unquote(parsed.path).lstrip("/")
    elif not parsed.scheme:
        if src.startswith("//"):
            return None
        rel = urllib.parse.unquote(parsed.path).lstrip("/")
    else:
        return None

    if not rel or "\0" in rel:
        return None
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None

    cand = (serve_abs / Path(*parts)).resolve()
    if not _is_within_root(cand, serve_abs) or not _is_within_root(cand, boundary):
        return None
    if cand.is_file():
        return cand
    return None


def _emit_box_item(slide: Any, item: dict[str, Any]) -> None:
    r = item["rect"]
    x, y, w, h = float(r["x"]), float(r["y"]), float(r["w"]), float(r["h"])
    if w <= 0.2 or h <= 0.2:
        return

    eff_op = float(item.get("opacity", 1.0))
    radius_px = float(item.get("radiusPx", 0.0))
    shape_kind = str(item.get("shape") or "").strip().lower() or None

    fill_rgba = None
    bg_parsed = parse_css_color(item.get("backgroundColor"))
    if bg_parsed:
        bg_alpha = bg_parsed[1] * eff_op
        if bg_alpha > 0.01:
            fill_rgba = (bg_parsed[0], bg_alpha)

    borders = item.get("borders") or {}
    border_styles = item.get("borderStyles") or {}
    parsed_edges: dict[str, tuple[float, RGBColor, float, str]] = {}
    for side in ("top", "right", "bottom", "left"):
        bw, bcol = borders.get(side, [0, ""])
        bstyle = str(border_styles.get(side) or "solid").lower()
        bw_f = float(bw or 0.0)
        if bw_f > 0.1:
            bp = parse_css_color(bcol)
            if bp and bp[1] * eff_op > 0.01:
                parsed_edges[side] = (bw_f, bp[0], bp[1] * eff_op, bstyle)

    # Check if all 4 edges are uniform
    uniform_border = False
    if len(parsed_edges) == 4:
        vals = list(parsed_edges.values())
        w0, c0, a0, s0 = vals[0]
        if all(abs(vw - w0) < 0.2 and vc == c0 and abs(va - a0) < 0.02 and vs == s0 for vw, vc, va, vs in vals[1:]):
            uniform_border = True

    box_shadow = item.get("boxShadow") if isinstance(item.get("boxShadow"), dict) else None

    if uniform_border:
        w0, c0, a0, s0 = parsed_edges["top"]
        sh = add_native_shape(
            slide,
            x,
            y,
            w,
            h,
            fill_rgba=fill_rgba,
            border_rgba=(c0, a0),
            border_width_px=w0,
            radius_px=radius_px,
            border_style=s0,
            shape_kind=shape_kind,
        )
        if box_shadow:
            _apply_outer_shadow(sh, box_shadow)
        return

    # Otherwise emit fill shape first (if any), then crisp individual edge bars or dashed lines
    if fill_rgba:
        sh = add_native_shape(
            slide,
            x,
            y,
            w,
            h,
            fill_rgba=fill_rgba,
            border_rgba=None,
            border_width_px=0.0,
            radius_px=radius_px,
            shape_kind=shape_kind,
        )
        if box_shadow:
            _apply_outer_shadow(sh, box_shadow)

    for side, (bw_f, b_rgb, b_alpha, b_style) in parsed_edges.items():
        if b_style in ("dashed", "dotted"):
            if side == "top":
                _add_styled_line(slide, x, y + bw_f / 2.0, x + w, y + bw_f / 2.0, b_rgb, b_alpha, bw_f, b_style)
            elif side == "bottom":
                _add_styled_line(slide, x, y + h - bw_f / 2.0, x + w, y + h - bw_f / 2.0, b_rgb, b_alpha, bw_f, b_style)
            elif side == "left":
                _add_styled_line(slide, x + bw_f / 2.0, y, x + bw_f / 2.0, y + h, b_rgb, b_alpha, bw_f, b_style)
            elif side == "right":
                _add_styled_line(slide, x + w - bw_f / 2.0, y, x + w - bw_f / 2.0, y + h, b_rgb, b_alpha, bw_f, b_style)
            continue
        if side == "top":
            add_native_shape(slide, x, y, w, bw_f, fill_rgba=(b_rgb, b_alpha))
        elif side == "bottom":
            add_native_shape(slide, x, y + h - bw_f, w, bw_f, fill_rgba=(b_rgb, b_alpha))
        elif side == "left":
            add_native_shape(slide, x, y, bw_f, h, fill_rgba=(b_rgb, b_alpha))
        elif side == "right":
            add_native_shape(slide, x + w - bw_f, y, bw_f, h, fill_rgba=(b_rgb, b_alpha))


def _set_cell_border_xml(
    tc_pr: Any,
    tag_name: str,
    width_px: float,
    color_css: str,
    style: str,
    eff_op: float,
) -> None:
    for old in tc_pr.findall(qn(tag_name)):
        tc_pr.remove(old)
    ln = etree.SubElement(tc_pr, qn(tag_name))
    parsed = parse_css_color(color_css) if width_px > 0.1 else None
    if parsed and parsed[1] * eff_op > 0.01:
        rgb, alpha = parsed[0], parsed[1] * eff_op
        ln.set("w", str(max(6350, round(width_px * PT_PER_PX * 12700))))
        ln.set("cap", "flat")
        ln.set("cmpd", "sng")
        ln.set("algn", "ctr")
        sf = etree.SubElement(ln, qn("a:solidFill"))
        srgb = etree.SubElement(sf, qn("a:srgbClr"))
        srgb.set("val", f"{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}")
        if alpha < 0.995:
            a_el = etree.SubElement(srgb, qn("a:alpha"))
            a_el.set("val", str(max(1000, min(100000, round(alpha * 100000)))))
        prst = etree.SubElement(ln, qn("a:prstDash"))
        if style == "dashed":
            prst.set("val", "dash")
        elif style == "dotted":
            prst.set("val", "sysDot")
        else:
            prst.set("val", "solid")
    else:
        etree.SubElement(ln, qn("a:noFill"))


def _emit_table_item(slide: Any, item: dict[str, Any], *, font_profile: str = "auto") -> Any:
    """Emit a native PowerPoint table object (<a:tbl>) preserving cell geometry, typography, fill & hairlines."""
    r = item["rect"]
    x, y, w, h = float(r["x"]), float(r["y"]), float(r["w"]), float(r["h"])
    n_rows = int(item.get("nRows") or 0)
    n_cols = int(item.get("nCols") or 0)
    rows_data = item.get("rows") or []
    if n_rows < 2 or n_cols < 2 or not rows_data or w <= 2 or h <= 2:
        return None

    tbl_shape = slide.shapes.add_table(
        n_rows,
        n_cols,
        px_emu(x),
        px_emu(y),
        max(1, px_emu(w)),
        max(1, px_emu(h)),
    )
    tbl = tbl_shape.table

    # Disable default PowerPoint blue banding & theme table style so HTML fills/borders control appearance
    tbl_pr = tbl._tbl.find(qn("a:tblPr"))
    if tbl_pr is not None:
        for attr in ("bandRow", "bandCol", "firstRow", "lastRow", "firstCol", "lastCol"):
            tbl_pr.set(attr, "0")
        for sid in tbl_pr.findall(qn("a:tableStyleId")):
            tbl_pr.remove(sid)

    # Measure column widths from the first unmerged full-width row (fallback to even distribution)
    col_widths_px: list[float] = [w / n_cols] * n_cols
    for row_obj in rows_data:
        cells = row_obj.get("cells") or []
        if len(cells) == n_cols and all(int(c.get("colSpan", 1)) == 1 for c in cells):
            measured = [max(8.0, float((c.get("rect") or {}).get("w") or (w / n_cols))) for c in cells]
            tot = sum(measured) or w
            col_widths_px = [mw * (w / tot) for mw in measured]
            break

    for c_idx, cw in enumerate(col_widths_px):
        tbl.columns[c_idx].width = max(1, px_emu(cw))

    occupied: set[tuple[int, int]] = set()
    for r_idx, row_obj in enumerate(rows_data[:n_rows]):
        row_h = max(10.0, float(row_obj.get("heightPx") or (h / n_rows)))
        tbl.rows[r_idx].height = max(1, px_emu(row_h))
        c_cursor = 0
        for cell_data in row_obj.get("cells") or []:
            while (r_idx, c_cursor) in occupied and c_cursor < n_cols:
                c_cursor += 1
            if c_cursor >= n_cols:
                break
            c_span = max(1, min(int(cell_data.get("colSpan", 1)), n_cols - c_cursor))
            r_span = max(1, min(int(cell_data.get("rowSpan", 1)), n_rows - r_idx))
            for dr in range(r_span):
                for dc in range(c_span):
                    occupied.add((r_idx + dr, c_cursor + dc))

            cell = tbl.cell(r_idx, c_cursor)
            if c_span > 1 or r_span > 1:
                try:
                    cell.merge(tbl.cell(r_idx + r_span - 1, c_cursor + c_span - 1))
                except Exception:
                    pass

            eff_op = float(cell_data.get("opacity", 1.0))
            bg_alpha = float(cell_data.get("bgAlpha", 0.0))
            bg_parsed = parse_css_color(cell_data.get("backgroundColor"))
            if bg_parsed and bg_alpha > 0.01:
                cell.fill.solid()
                cell.fill.fore_color.rgb = bg_parsed[0]
                _attach_alpha(cell.fill._xPr, bg_alpha)
            else:
                cell.fill.background()

            # Margins & vertical alignment
            cell.margin_top = px_emu(max(0.0, float(cell_data.get("padTop", 4.0)) * 0.6))
            cell.margin_bottom = px_emu(max(0.0, float(cell_data.get("padBottom", 4.0)) * 0.6))
            cell.margin_left = px_emu(max(0.0, float(cell_data.get("padLeft", 6.0)) * 0.7))
            cell.margin_right = px_emu(max(0.0, float(cell_data.get("padRight", 6.0)) * 0.7))
            va = str(cell_data.get("verticalAlign") or "middle")
            if va == "top":
                cell.vertical_anchor = MSO_ANCHOR.TOP
            elif va == "bottom":
                cell.vertical_anchor = MSO_ANCHOR.BOTTOM
            else:
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE

            # Per-side cell borders (explicit noFill on borderless sides)
            tc_pr = cell._tc.get_or_add_tcPr()
            cb = cell_data.get("borders") or {}
            for side_key, xml_tag in (("left", "a:lnL"), ("right", "a:lnR"), ("top", "a:lnT"), ("bottom", "a:lnB")):
                side_val = cb.get(side_key) or [0, "", "none"]
                bw_f = float(side_val[0] or 0.0)
                bcol = str(side_val[1] or "")
                bsty = str(side_val[2] or "solid").lower()
                _set_cell_border_xml(tc_pr, xml_tag, bw_f, bcol, bsty, eff_op)

            # Cell text & run styling
            tf = cell.text_frame
            tf.word_wrap = True
            text_val = str(cell_data.get("text") or "")
            align_str = str(cell_data.get("textAlign") or "left")
            p_align = PP_ALIGN.RIGHT if align_str == "right" else (PP_ALIGN.CENTER if align_str == "center" else PP_ALIGN.LEFT)
            font_size = float(cell_data.get("fontSize") or 18.0)
            font_weight = int(cell_data.get("fontWeight") or (600 if cell_data.get("isHeader") else 400))
            latin_tf, ea_tf, is_bold = map_fonts(
                str(cell_data.get("fontFamily") or ""),
                font_weight,
                font_profile=font_profile,
            )
            color_parsed = parse_css_color(cell_data.get("color"))
            ls_px = float(cell_data.get("letterSpacingPx") or 0.0)

            is_cell_italic = str(cell_data.get("fontStyle") or "").lower() in ("italic", "oblique")
            is_cell_underline = bool(cell_data.get("underline"))
            lines = text_val.splitlines() or [""]
            for l_idx, line_txt in enumerate(lines):
                p = tf.paragraphs[0] if l_idx == 0 else tf.add_paragraph()
                p.alignment = p_align
                p.space_before = Pt(0)
                p.space_after = Pt(0)
                segments = _split_ea_midline_punct_segments(line_txt) or [("", False)]
                for seg_txt, use_ea_latin in segments:
                    run = p.add_run()
                    run.text = seg_txt
                    seg_latin = ea_tf if (use_ea_latin and ea_tf) else latin_tf
                    run.font.size = Pt(max(6.0, font_size * PT_PER_PX))
                    run.font.bold = is_bold
                    run.font.italic = is_cell_italic
                    if is_cell_underline:
                        run.font.underline = True
                    run.font.name = seg_latin
                    _set_run_fonts(run, seg_latin, ea_tf)
                    _set_run_letter_spacing_px(run, ls_px)
                    if color_parsed:
                        run.font.color.rgb = color_parsed[0]
                        alpha_val = color_parsed[1] * eff_op
                        if alpha_val < 0.995:
                            _attach_alpha(run._r.get_or_add_rPr(), alpha_val)
            c_cursor += c_span

    return tbl_shape


_RESOLVE_SLIDE_JS = (
    "((idx) => {"
    "const isVis = (el) => { if (!el) return false; try { return getComputedStyle(el).display !== 'none'; } catch (_e) { return true; } };"
    "const byData = Array.from(document.querySelectorAll('.slide[data-slide], section[data-slide]'));"
    "const all = byData.length ? byData : Array.from(document.querySelectorAll('section.slide, .slide'));"
    "const act = all.find((el) => (el.classList.contains('is-active') || el.classList.contains('active')) && isVis(el)) || null;"
    "const vis = all.filter(isVis);"
    "const n = Number(idx);"
    "const ord = (Number.isInteger(n) && n >= 1 && n <= all.length) ? all[n - 1] : null;"
    "const attr = document.querySelector(`.slide[data-slide=\"${idx}\"]`) || document.querySelector(`[data-slide=\"${idx}\"]`);"
    "return (act && vis.length <= 1 ? act : null) || (ord && isVis(ord) ? ord : null) || act || ord || attr || null;"
    "})"
)


def _capture_element_png(
    page: Any,
    slide_idx: int,
    capture_id: str,
    out_png: Path,
    hide_children: bool = False,
    *,
    clip_rect: dict[str, Any] | None = None,
    canvas_w: float = CANVAS_W_PX,
    canvas_h: float = CANVAS_H_PX,
) -> bool:
    sel = f'[data-h2p-id="{capture_id}"]'
    loc = page.locator(sel).first
    if loc.count() == 0:
        return False
    # Isolate ONLY the target element (hide active slide + all siblings so overlapping z-layers never bleed into capture)
    sl_rect = page.evaluate(
        """([idx, sel, hideChildren]) => {
            const sl = (__RESOLVE_SLIDE__)(idx) || document.body;
            const el = document.querySelector(sel);
            if (!el) return null;
            window.__h2pIso = {
                sl,
                slVisVal: sl.style.getPropertyValue('visibility'),
                slVisPrio: sl.style.getPropertyPriority('visibility'),
                bodyBg: document.body.style.background,
                htmlBg: document.documentElement.style.background,
                el,
                elVisVal: el.style.getPropertyValue('visibility'),
                elVisPrio: el.style.getPropertyPriority('visibility'),
                elColor: el.style.color,
                hiddenNodes: [],
            };
            const keepVisible = new Set([el]);
            if (!hideChildren) {
                for (const desc of Array.from(el.querySelectorAll('*'))) {
                    keepVisible.add(desc);
                }
            }
            const ancestors = new Set();
            for (let anc = el.parentElement; anc && anc !== sl; anc = anc.parentElement) {
                ancestors.add(anc);
            }
            const isoStyle = document.createElement('style');
            isoStyle.id = '__h2p-iso-style';
            isoStyle.textContent = '[data-h2p-iso-hide="1"],[data-h2p-iso-hide="1"]::before,[data-h2p-iso-hide="1"]::after{visibility:hidden!important;}';
            (document.head || document.documentElement).appendChild(isoStyle);
            window.__h2pIso.isoStyle = isoStyle;
            document.documentElement.style.background = 'transparent';
            document.body.style.background = 'transparent';
            sl.setAttribute('data-h2p-iso-hide', '1');
            sl.style.setProperty('visibility', 'hidden', 'important');
            for (const node of Array.from(sl.querySelectorAll('*'))) {
                if (keepVisible.has(node)) continue;
                const isAnc = ancestors.has(node);
                window.__h2pIso.hiddenNodes.push([
                    node,
                    node.style.getPropertyValue('visibility'),
                    node.style.getPropertyPriority('visibility'),
                    isAnc ? null : node.style.getPropertyValue('opacity'),
                    isAnc ? null : node.style.getPropertyPriority('opacity'),
                ]);
                node.setAttribute('data-h2p-iso-hide', '1');
                node.style.setProperty('visibility', 'hidden', 'important');
                if (!isAnc) {
                    node.style.setProperty('opacity', '0', 'important');
                }
            }
            el.style.setProperty('visibility', 'visible', 'important');
            if (hideChildren) {
                el.style.color = 'transparent';
            }
            const r = sl.getBoundingClientRect();
            return { x: r.left, y: r.top, w: r.width, h: r.height };
        }""".replace("__RESOLVE_SLIDE__", _RESOLVE_SLIDE_JS),
        [slide_idx, sel, hide_children],
    )
    try:
        if clip_rect is not None and isinstance(sl_rect, dict):
            cw_f = max(1.0, float(canvas_w))
            ch_f = max(1.0, float(canvas_h))
            cx = max(0.0, float(clip_rect["x"]))
            cy = max(0.0, float(clip_rect["y"]))
            cw = min(cw_f, float(clip_rect["x"]) + float(clip_rect["w"])) - cx
            ch = min(ch_f, float(clip_rect["y"]) + float(clip_rect["h"])) - cy
            if cw <= 0.5 or ch <= 0.5:
                return False
            vp_scale_x = (float(sl_rect["w"]) / cw_f) if float(sl_rect.get("w") or 0) > 0 else 1.0
            vp_scale_y = (float(sl_rect["h"]) / ch_f) if float(sl_rect.get("h") or 0) > 0 else 1.0
            vp_clip = {
                "x": max(0.0, float(sl_rect["x"]) + cx * vp_scale_x),
                "y": max(0.0, float(sl_rect["y"]) + cy * vp_scale_y),
                "width": max(1.0, cw * vp_scale_x),
                "height": max(1.0, ch * vp_scale_y),
            }
            page.screenshot(path=str(out_png), clip=vp_clip, omit_background=True, animations="disabled", timeout=15000)
        else:
            loc.screenshot(path=str(out_png), omit_background=True, animations="disabled", timeout=15000)
        ok = out_png.is_file() and out_png.stat().st_size > 0
    except Exception:
        ok = False
    finally:
        page.evaluate(
            """() => {
                const st = window.__h2pIso;
                if (!st) return;
                for (const [node, prevVisVal, prevVisPrio, prevOpVal, prevOpPrio] of st.hiddenNodes) {
                    node.removeAttribute('data-h2p-iso-hide');
                    if (prevVisVal) {
                        node.style.setProperty('visibility', prevVisVal, prevVisPrio || '');
                    } else {
                        node.style.removeProperty('visibility');
                    }
                    if (prevOpVal !== null) {
                        if (prevOpVal) {
                            node.style.setProperty('opacity', prevOpVal, prevOpPrio || '');
                        } else {
                            node.style.removeProperty('opacity');
                        }
                    }
                }
                st.sl.removeAttribute('data-h2p-iso-hide');
                if (st.isoStyle && st.isoStyle.parentNode) {
                    st.isoStyle.parentNode.removeChild(st.isoStyle);
                }
                st.el.style.color = st.elColor || '';
                if (st.elVisVal) {
                    st.el.style.setProperty('visibility', st.elVisVal, st.elVisPrio || '');
                } else {
                    st.el.style.removeProperty('visibility');
                }
                if (st.slVisVal) {
                    st.sl.style.setProperty('visibility', st.slVisVal, st.slVisPrio || '');
                } else {
                    st.sl.style.removeProperty('visibility');
                }
                document.body.style.background = st.bodyBg || '';
                document.documentElement.style.background = st.htmlBg || '';
                delete window.__h2pIso;
            }"""
        )
    return ok


def _image_has_transparency(img_path: Path) -> bool:
    try:
        with Image.open(img_path) as im:
            if im.mode in ("RGBA", "LA") or "transparency" in im.info:
                alpha = im.convert("RGBA").getchannel("A")
                lo, _ = alpha.getextrema()
                return lo < 252
            return False
    except Exception:
        return True


def _capture_slide_bg_with_bottom_img(page: Any, slide_idx: int, capture_id: str, out_png: Path) -> bool:
    """Capture 1920x1080 composite of the slide background plus one full-bleed bottom <img>, hiding all other content."""
    sel = f'[data-h2p-id="{capture_id}"]'
    page.evaluate(
        """([idx, sel]) => {
            const sl = (__RESOLVE_SLIDE__)(idx);
            const target = document.querySelector(sel);
            if (!sl || !target) return;
            const keep = new Set();
            let cur = target;
            while (cur && cur !== sl) {
                keep.add(cur);
                cur = cur.parentElement;
            }
            window.__h2pBgImgHidden = [];
            for (const el of Array.from(sl.querySelectorAll('*'))) {
                if (keep.has(el)) continue;
                window.__h2pBgImgHidden.push([el, el.style.visibility]);
                el.style.visibility = 'hidden';
            }
        }""".replace("__RESOLVE_SLIDE__", _RESOLVE_SLIDE_JS),
        [slide_idx, sel],
    )
    try:
        page.screenshot(path=str(out_png), full_page=False, animations="disabled", timeout=15000)
        ok = out_png.is_file() and out_png.stat().st_size > 0
    except Exception:
        ok = False
    finally:
        page.evaluate(
            """() => {
                for (const [el, prev] of (window.__h2pBgImgHidden || [])) {
                    el.style.visibility = prev;
                }
                delete window.__h2pBgImgHidden;
            }"""
        )
    return ok


def _extract_single_bg_url(bg_image_css: str | None) -> str | None:
    """Return URL string if CSS background-image is a single url(...) without gradients/multiple layers."""
    if not bg_image_css:
        return None
    m = re.match(r"""^\s*url\(\s*(['"]?)([^'")]+)\1\s*\)\s*$""", bg_image_css.strip(), re.IGNORECASE)
    return m.group(2).strip() if m else None


_NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_NS_P14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"
_NS_P159 = "http://schemas.microsoft.com/office/powerpoint/2015/09/main"
_NS_MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"

_MOTION_DEFAULTS: dict[str, dict[str, int]] = {
    "none": {"fade": 0, "push": 0, "morph": 0, "enter": 0, "stagger": 0},
    "refined": {"fade": 340, "push": 420, "morph": 840, "enter": 380, "stagger": 75},
    "cinematic": {"fade": 460, "push": 540, "morph": 1040, "enter": 480, "stagger": 95},
}


def _insert_slide_motion_node(slide: Any, node: Any, slot: str) -> None:
    """Insert <p:transition>/<mc:AlternateContent> or <p:timing> in strict ECMA-376 <p:sld> order."""
    sld = slide._element
    tag_c_sld = f"{{{_NS_P}}}cSld"
    tag_clr_map = f"{{{_NS_P}}}clrMapOvr"
    tag_trans = f"{{{_NS_P}}}transition"
    tag_timing = f"{{{_NS_P}}}timing"
    tag_ext = f"{{{_NS_P}}}extLst"
    tag_mc_ac = f"{{{_NS_MC}}}AlternateContent"

    if slot == "transition":
        for ch in list(sld):
            if ch.tag == tag_trans:
                sld.remove(ch)
            elif ch.tag == tag_mc_ac and ch.find(f".//{{{_NS_P}}}transition") is not None:
                sld.remove(ch)
        insert_idx = 0
        for idx, ch in enumerate(list(sld)):
            if ch.tag in (tag_c_sld, tag_clr_map):
                insert_idx = idx + 1
        sld.insert(insert_idx, node)
    elif slot == "timing":
        for ch in list(sld):
            if ch.tag == tag_timing:
                sld.remove(ch)
        ext_el = sld.find(tag_ext)
        if ext_el is not None:
            sld.insert(list(sld).index(ext_el), node)
        else:
            sld.append(node)


def _apply_slide_transition(slide: Any, transition_kind: str, dur_ms: int) -> str:
    """Inject native OOXML <p:transition> (or <mc:AlternateContent> p159:morph with fade fallback)."""
    kind = (transition_kind or "none").strip().lower()
    if kind == "none" or dur_ms <= 0:
        return "none"
    dur = max(150, min(2000, int(dur_ms)))
    spd = "fast" if dur <= 500 else ("med" if dur <= 1050 else "slow")

    if kind == "morph":
        xml = (
            f'<mc:AlternateContent xmlns:mc="{_NS_MC}" xmlns:p="{_NS_P}" '
            f'xmlns:p14="{_NS_P14}" xmlns:p159="{_NS_P159}">'
            f'<mc:Choice Requires="p159">'
            f'<p:transition spd="{spd}" p14:dur="{dur}">'
            f'<p159:morph option="byObject"/>'
            f"</p:transition>"
            f"</mc:Choice>"
            f"<mc:Fallback>"
            f'<p:transition spd="fast" p14:dur="360"><p:fade/></p:transition>'
            f"</mc:Fallback>"
            f"</mc:AlternateContent>"
        )
        _insert_slide_motion_node(slide, parse_xml(xml), "transition")
        return "morph"

    if kind == "push":
        xml = (
            f'<p:transition xmlns:p="{_NS_P}" xmlns:p14="{_NS_P14}" '
            f'spd="{spd}" p14:dur="{dur}"><p:push dir="r"/></p:transition>'
        )
        _insert_slide_motion_node(slide, parse_xml(xml), "transition")
        return "push"

    xml = (
        f'<p:transition xmlns:p="{_NS_P}" xmlns:p14="{_NS_P14}" '
        f'spd="{spd}" p14:dur="{dur}"><p:fade/></p:transition>'
    )
    _insert_slide_motion_node(slide, parse_xml(xml), "transition")
    return "fade"


def _build_entrance_effect_xml(
    spid: int,
    anim_kind: str,
    node_type: str,
    delay_ms: int,
    dur_ms: int,
    next_id: Any,
) -> str:
    """Build a valid OOXML <p:par> entrance node for a single shape spid."""
    kind = (anim_kind or "float-up").strip().lower()
    dur = max(120, min(1800, int(dur_ms)))
    delay = max(0, int(delay_ms))

    preset_map = {
        "fade": ("10", "0"),
        "float-up": ("42", "0"),
        "float-left": ("42", "0"),
        "wipe": ("22", "8"),
        "scale-in": ("23", "16"),
    }
    preset_id, preset_sub = preset_map.get(kind, ("42", "0"))

    id_outer = next_id()
    id_set = next_id()
    id_fx = next_id()

    set_xml = (
        f"<p:set>"
        f'<p:cBhvr><p:cTn id="{id_set}" dur="1" fill="hold">'
        f'<p:stCondLst><p:cond delay="0"/></p:stCondLst></p:cTn>'
        f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
        f"<p:attrNameLst><p:attrName>style.visibility</p:attrName></p:attrNameLst>"
        f"</p:cBhvr>"
        f'<p:to><p:strVal val="visible"/></p:to>'
        f"</p:set>"
    )

    if kind == "wipe":
        fx_xml = (
            f'<p:animEffect transition="in" filter="wipe(left)">'
            f'<p:cBhvr><p:cTn id="{id_fx}" dur="{dur}"/>'
            f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr>'
            f"</p:animEffect>"
        )
        extra_xml = ""
    else:
        fx_xml = (
            f'<p:animEffect transition="in" filter="fade">'
            f'<p:cBhvr><p:cTn id="{id_fx}" dur="{dur}"/>'
            f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr>'
            f"</p:animEffect>"
        )
        extra_xml = ""
        if kind == "float-up":
            id_move = next_id()
            extra_xml = (
                f'<p:anim calcmode="lin" valueType="num">'
                f'<p:cBhvr><p:cTn id="{id_move}" dur="{dur}" decel="80000" fill="hold"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                f"<p:attrNameLst><p:attrName>ppt_y</p:attrName></p:attrNameLst>"
                f"</p:cBhvr>"
                f"<p:tavLst>"
                f'<p:tav tm="0"><p:val><p:strVal val="#ppt_y+0.024"/></p:val></p:tav>'
                f'<p:tav tm="100000"><p:val><p:strVal val="#ppt_y"/></p:val></p:tav>'
                f"</p:tavLst>"
                f"</p:anim>"
            )
        elif kind == "float-left":
            id_move = next_id()
            extra_xml = (
                f'<p:anim calcmode="lin" valueType="num">'
                f'<p:cBhvr><p:cTn id="{id_move}" dur="{dur}" decel="80000" fill="hold"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                f"<p:attrNameLst><p:attrName>ppt_x</p:attrName></p:attrNameLst>"
                f"</p:cBhvr>"
                f"<p:tavLst>"
                f'<p:tav tm="0"><p:val><p:strVal val="#ppt_x+0.020"/></p:val></p:tav>'
                f'<p:tav tm="100000"><p:val><p:strVal val="#ppt_x"/></p:val></p:tav>'
                f"</p:tavLst>"
                f"</p:anim>"
            )
        elif kind == "scale-in":
            id_scale = next_id()
            extra_xml = (
                f"<p:animScale>"
                f'<p:cBhvr><p:cTn id="{id_scale}" dur="{dur}" decel="80000" fill="hold"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                f"</p:cBhvr>"
                f'<p:from x="95000" y="95000"/><p:to x="100000" y="100000"/>'
                f"</p:animScale>"
            )

    return (
        f"<p:par>"
        f'<p:cTn id="{id_outer}" presetID="{preset_id}" presetClass="entr" presetSubtype="{preset_sub}" '
        f'fill="hold" grpId="0" nodeType="{node_type}">'
        f'<p:stCondLst><p:cond delay="{delay}"/></p:stCondLst>'
        f"<p:childTnLst>{set_xml}{fx_xml}{extra_xml}</p:childTnLst>"
        f"</p:cTn>"
        f"</p:par>"
    )


def _apply_slide_timing(slide: Any, anim_entries: list[dict[str, Any]], preset_cfg: dict[str, int]) -> int:
    """Inject native OOXML <p:timing> for auto-staggered and optional click-step entrance builds."""
    if not anim_entries or preset_cfg.get("enter", 0) <= 0:
        return 0

    dedup: list[dict[str, Any]] = []
    seen_spids: set[int] = set()
    for ent in anim_entries:
        spid = int(ent["spid"])
        if spid in seen_spids:
            continue
        seen_spids.add(spid)
        dedup.append(ent)
    if not dedup:
        return 0

    auto_items = [e for e in dedup if e.get("trigger") != "click"]
    click_items = [e for e in dedup if e.get("trigger") == "click"]

    id_box = [2]  # id=1 tmRoot, id=2 mainSeq

    def _next_id() -> int:
        id_box[0] += 1
        return id_box[0]

    seq_groups_xml: list[str] = []
    default_dur = preset_cfg["enter"]
    stagger_ms = preset_cfg["stagger"]

    if auto_items:
        auto_sorted = sorted(auto_items, key=lambda e: (int(e.get("order") or 1), int(e.get("seq") or 0)))
        id_grp_outer = _next_id()
        id_grp_inner = _next_id()
        children_xml: list[str] = []
        for idx, ent in enumerate(auto_sorted):
            ord_num = max(1, int(ent.get("order") or 1))
            delay_val = ent.get("delay_ms")
            delay = int(delay_val) if delay_val is not None else (ord_num - 1) * stagger_ms
            dur_val = ent.get("dur_ms")
            dur = int(dur_val) if dur_val is not None else default_dur
            children_xml.append(
                _build_entrance_effect_xml(
                    spid=int(ent["spid"]),
                    anim_kind=str(ent.get("anim") or "float-up"),
                    node_type="withEffect",
                    delay_ms=delay,
                    dur_ms=dur,
                    next_id=_next_id,
                )
            )
        seq_groups_xml.append(
            f"<p:par>"
            f'<p:cTn id="{id_grp_outer}" fill="hold">'
            f'<p:stCondLst><p:cond delay="indefinite"/><p:cond evt="onBegin" delay="0"><p:tn val="2"/></p:cond></p:stCondLst>'
            f"<p:childTnLst><p:par>"
            f'<p:cTn id="{id_grp_inner}" fill="hold">'
            f'<p:stCondLst><p:cond delay="0"/></p:stCondLst>'
            f"<p:childTnLst>{''.join(children_xml)}</p:childTnLst>"
            f"</p:cTn></p:par></p:childTnLst>"
            f"</p:cTn></p:par>"
        )

    if click_items:
        by_order: dict[int, list[dict[str, Any]]] = {}
        for idx, ent in enumerate(click_items):
            ord_key = int(ent.get("order") or (idx + 1))
            by_order.setdefault(ord_key, []).append(ent)
        for ord_key in sorted(by_order.keys()):
            grp = by_order[ord_key]
            id_grp_outer = _next_id()
            id_grp_inner = _next_id()
            children_xml = []
            for idx, ent in enumerate(grp):
                nt = "clickEffect" if idx == 0 else "withEffect"
                delay_val = ent.get("delay_ms")
                delay = int(delay_val) if delay_val is not None else min(idx * 25, 180)
                dur_val = ent.get("dur_ms")
                dur = int(dur_val) if dur_val is not None else default_dur
                children_xml.append(
                    _build_entrance_effect_xml(
                        spid=int(ent["spid"]),
                        anim_kind=str(ent.get("anim") or "float-up"),
                        node_type=nt,
                        delay_ms=delay,
                        dur_ms=dur,
                        next_id=_next_id,
                    )
                )
            seq_groups_xml.append(
                f"<p:par>"
                f'<p:cTn id="{id_grp_outer}" fill="hold">'
                f'<p:stCondLst><p:cond delay="indefinite"/></p:stCondLst>'
                f"<p:childTnLst><p:par>"
                f'<p:cTn id="{id_grp_inner}" fill="hold">'
                f'<p:stCondLst><p:cond delay="0"/></p:stCondLst>'
                f"<p:childTnLst>{''.join(children_xml)}</p:childTnLst>"
                f"</p:cTn></p:par></p:childTnLst>"
                f"</p:cTn></p:par>"
            )

    # Per MS-OI29500, <p:bldP spid="..."/> may ONLY target text-bearing <p:sp> shapes (never <p:pic>)
    text_sp_ids: set[int] = set()
    sp_tree = slide._element.find(f".//{{{_NS_P}}}cSld/{{{_NS_P}}}spTree")
    if sp_tree is not None:
        for sp_el in sp_tree.findall(f".//{{{_NS_P}}}sp"):
            if sp_el.find(f"{{{_NS_P}}}txBody") is None:
                continue
            c_nv_pr = sp_el.find(f"{{{_NS_P}}}nvSpPr/{{{_NS_P}}}cNvPr")
            if c_nv_pr is not None and (c_nv_pr.get("id") or "").isdigit():
                text_sp_ids.add(int(c_nv_pr.get("id")))

    bld_spids = [int(e["spid"]) for e in dedup if int(e["spid"]) in text_sp_ids]
    bld_entries_xml = "".join(f'<p:bldP spid="{sid}" grpId="0"/>' for sid in bld_spids)
    bld_lst_xml = f"<p:bldLst>{bld_entries_xml}</p:bldLst>" if bld_entries_xml else ""
    timing_xml = (
        f'<p:timing xmlns:p="{_NS_P}">'
        f"<p:tnLst><p:par>"
        f'<p:cTn id="1" dur="indefinite" restart="never" nodeType="tmRoot">'
        f"<p:childTnLst>"
        f'<p:seq concurrent="1" nextAc="seek">'
        f'<p:cTn id="2" dur="indefinite" nodeType="mainSeq">'
        f"<p:childTnLst>{''.join(seq_groups_xml)}</p:childTnLst>"
        f"</p:cTn>"
        f'<p:prevCondLst><p:cond evt="onPrev" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:prevCondLst>'
        f'<p:nextCondLst><p:cond evt="onNext" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:nextCondLst>'
        f"</p:seq>"
        f"</p:childTnLst>"
        f"</p:cTn>"
        f"</p:par></p:tnLst>"
        f"{bld_lst_xml}"
        f"</p:timing>"
    )
    _insert_slide_motion_node(slide, parse_xml(timing_xml), "timing")
    return len(dedup)


def _apply_rounded_corners_rgba(
    im: Image.Image,
    radius_px_img: float,
    *,
    clip_box_img: tuple[float, float, float, float] | None = None,
) -> tuple[Image.Image, bool]:
    """Apply 2x supersampled anti-aliased rounded-rect alpha mask to a Pillow image.

    When `clip_box_img` is provided as `(x0, y0, x1, y1)` in the image's pixel coordinate
    space, the rounded rectangle is drawn at that container rect so `object-fit: contain`
    only rounds corners that actually touch the container's rounded boundary.
    Returns `(rgba_image, clipped_any_pixel)`.
    """
    rgba = im.convert("RGBA")
    w, h = rgba.size
    if w <= 0 or h <= 0:
        return rgba, False
    if clip_box_img is None:
        bx0, by0, bx1, by1 = 0.0, 0.0, float(w), float(h)
    else:
        bx0, by0, bx1, by1 = clip_box_img
    bw = max(1.0, bx1 - bx0)
    bh = max(1.0, by1 - by0)
    rad = min(max(0.0, float(radius_px_img)), bw * 0.5, bh * 0.5)
    if rad < 0.5:
        return rgba, False

    # 2x supersampled mask for crisp anti-aliased corners
    ss = 2
    mw, mh = w * ss, h * ss
    mask_hi = Image.new("L", (mw, mh), 0)
    draw = ImageDraw.Draw(mask_hi)
    draw.rounded_rectangle(
        [
            int(round(bx0 * ss)),
            int(round(by0 * ss)),
            int(round(bx1 * ss)) - 1,
            int(round(by1 * ss)) - 1,
        ],
        radius=rad * ss,
        fill=255,
    )
    mask = mask_hi.resize((w, h), Image.Resampling.LANCZOS)
    lo, _ = mask.getextrema()
    if lo >= 254:
        return rgba, False
    existing_a = rgba.getchannel("A")
    combined_a = ImageChops.multiply(existing_a, mask)
    out = rgba.copy()
    out.putalpha(combined_a)
    return out, True


def _prepare_fitted_picture(
    img_path: Path,
    box_x: float,
    box_y: float,
    box_w: float,
    box_h: float,
    *,
    object_fit: str = "fill",
    pos_x: float = 0.5,
    pos_y: float = 0.5,
    radius_px: float = 0.0,
    tmp_dir: Path | None = None,
) -> tuple[Path, float, float, float, float]:
    """Prepare a local raster image for native PPTX placement respecting CSS object-fit,
    object-position (normalized 0..1), and border-radius (including inherited slot radius).

    Returns `(resolved_image_path, place_x, place_y, place_w, place_h)` in canvas CSS px.
    """
    fit = str(object_fit or "fill").strip().lower()
    if fit not in ("cover", "contain", "fill", "none", "scale-down"):
        fit = "fill"
    px = max(0.0, min(1.0, float(pos_x)))
    py = max(0.0, min(1.0, float(pos_y)))
    rad = max(0.0, float(radius_px or 0.0))

    if fit == "fill" and rad < 0.5:
        return img_path, box_x, box_y, box_w, box_h
    if not img_path.is_file() or box_w <= 0.2 or box_h <= 0.2:
        return img_path, box_x, box_y, box_w, box_h

    work_dir = tmp_dir if tmp_dir is not None else Path(tempfile.gettempdir())
    work_dir.mkdir(parents=True, exist_ok=True)
    st = img_path.stat()
    key_raw = (
        f"{img_path.resolve()}|{st.st_size}|{st.st_mtime_ns}|{fit}|"
        f"{px:.4f}|{py:.4f}|{box_w:.2f}|{box_h:.2f}|{rad:.2f}"
    )
    key = hashlib.sha1(key_raw.encode("utf-8", errors="ignore")).hexdigest()[:14]

    try:
        with Image.open(img_path) as raw_im:
            raw_exif_orient = raw_im.getexif().get(274, 1) if hasattr(raw_im, "getexif") else 1
            exif_transposed = raw_exif_orient not in (None, 1)
            im = ImageOps.exif_transpose(raw_im)
            src_w, src_h = im.size
            if src_w <= 0 or src_h <= 0:
                return img_path, box_x, box_y, box_w, box_h

            box_ratio = box_w / max(1e-6, box_h)
            src_ratio = src_w / max(1e-6, src_h)

            if fit == "scale-down":
                fit = "none" if (src_w <= box_w and src_h <= box_h) else "contain"

            if fit == "cover":
                if src_ratio > box_ratio:
                    crop_h = src_h
                    crop_w = max(1, min(src_w, int(round(src_h * box_ratio))))
                    left = int(round((src_w - crop_w) * px))
                    top = 0
                else:
                    crop_w = src_w
                    crop_h = max(1, min(src_h, int(round(src_w / box_ratio))))
                    left = 0
                    top = int(round((src_h - crop_h) * py))
                left = max(0, min(src_w - crop_w, left))
                top = max(0, min(src_h - crop_h, top))
                cropped = im.crop((left, top, left + crop_w, top + crop_h))
                clipped_rad = False
                if rad >= 0.5:
                    rad_img = rad * (cropped.width / max(1.0, box_w))
                    cropped, clipped_rad = _apply_rounded_corners_rgba(cropped, rad_img)
                if clipped_rad:
                    out_p = work_dir / f"slot-cover-{key}.png"
                    cropped.save(out_p, "PNG", optimize=True)
                    return out_p, box_x, box_y, box_w, box_h
                out_p = _save_optimal_pptx_image(cropped, work_dir, f"slot-cover-{key}")
                return out_p, box_x, box_y, box_w, box_h

            if fit == "contain":
                if src_ratio > box_ratio:
                    fit_w = box_w
                    fit_h = box_w / src_ratio
                else:
                    fit_h = box_h
                    fit_w = box_h * src_ratio
                place_x = box_x + (box_w - fit_w) * px
                place_y = box_y + (box_h - fit_h) * py
                if rad >= 0.5:
                    scale_x = src_w / max(1.0, fit_w)
                    scale_y = src_h / max(1.0, fit_h)
                    scale = (scale_x + scale_y) * 0.5
                    clip_box = (
                        (box_x - place_x) * scale_x,
                        (box_y - place_y) * scale_y,
                        (box_x + box_w - place_x) * scale_x,
                        (box_y + box_h - place_y) * scale_y,
                    )
                    rounded, clipped_rad = _apply_rounded_corners_rgba(
                        im, rad * scale, clip_box_img=clip_box
                    )
                    if clipped_rad:
                        out_p = work_dir / f"slot-contain-{key}.png"
                        rounded.save(out_p, "PNG", optimize=True)
                        return out_p, place_x, place_y, fit_w, fit_h
                if exif_transposed:
                    out_p = _save_optimal_pptx_image(im, work_dir, f"slot-contain-exif-{key}")
                    return out_p, place_x, place_y, fit_w, fit_h
                return img_path, place_x, place_y, fit_w, fit_h

            if fit == "none":
                nat_w = float(src_w)
                nat_h = float(src_h)
                off_x = (box_w - nat_w) * px
                off_y = (box_h - nat_h) * py
                vis_x0 = max(0.0, off_x)
                vis_y0 = max(0.0, off_y)
                vis_x1 = min(box_w, off_x + nat_w)
                vis_y1 = min(box_h, off_y + nat_h)
                if vis_x1 <= vis_x0 or vis_y1 <= vis_y0:
                    return img_path, box_x, box_y, box_w, box_h
                c_l = max(0, int(round(vis_x0 - off_x)))
                c_t = max(0, int(round(vis_y0 - off_y)))
                c_r = min(src_w, max(c_l + 1, int(round(vis_x1 - off_x))))
                c_b = min(src_h, max(c_t + 1, int(round(vis_y1 - off_y))))
                place_x = box_x + vis_x0
                place_y = box_y + vis_y0
                place_w = vis_x1 - vis_x0
                place_h = vis_y1 - vis_y0
                cropped = im.crop((c_l, c_t, c_r, c_b))
                clipped_rad = False
                if rad >= 0.5:
                    clip_box = (
                        box_x - place_x,
                        box_y - place_y,
                        box_x + box_w - place_x,
                        box_y + box_h - place_y,
                    )
                    cropped, clipped_rad = _apply_rounded_corners_rgba(
                        cropped, rad, clip_box_img=clip_box
                    )
                if clipped_rad:
                    out_p = work_dir / f"slot-none-{key}.png"
                    cropped.save(out_p, "PNG", optimize=True)
                    return out_p, place_x, place_y, place_w, place_h
                if c_l == 0 and c_t == 0 and c_r == src_w and c_b == src_h:
                    if exif_transposed:
                        out_p = _save_optimal_pptx_image(im, work_dir, f"slot-none-exif-{key}")
                        return out_p, place_x, place_y, place_w, place_h
                    return img_path, place_x, place_y, place_w, place_h
                out_p = _save_optimal_pptx_image(cropped, work_dir, f"slot-none-{key}")
                return out_p, place_x, place_y, place_w, place_h

            # fit == "fill" with rad >= 0.5
            target_im = im
            if abs(src_ratio - box_ratio) / max(src_ratio, box_ratio) > 0.03:
                base_long = min(2400.0, max(float(src_w), float(src_h), float(box_w), float(box_h)))
                if box_ratio >= 1.0:
                    target_w = max(1, int(round(base_long)))
                    target_h = max(1, int(round(base_long / box_ratio)))
                else:
                    target_h = max(1, int(round(base_long)))
                    target_w = max(1, int(round(base_long * box_ratio)))
                target_im = im.resize((target_w, target_h), Image.Resampling.LANCZOS)
            rad_img = rad * (target_im.width / max(1.0, box_w))
            rounded, clipped_rad = _apply_rounded_corners_rgba(target_im, rad_img)
            if clipped_rad:
                out_p = work_dir / f"slot-fill-{key}.png"
                rounded.save(out_p, "PNG", optimize=True)
                return out_p, box_x, box_y, box_w, box_h
            return img_path, box_x, box_y, box_w, box_h
    except Exception:
        return img_path, box_x, box_y, box_w, box_h


def _add_picture_fit(
    slide: Any,
    img_path: Path,
    x: float,
    y: float,
    w: float,
    h: float,
    tmp_dir: Path | None = None,
) -> Any:
    if not img_path.is_file() or w <= 0.2 or h <= 0.2:
        return None
    safe_path = _ensure_pptx_safe_image(img_path, tmp_dir)
    return slide.shapes.add_picture(
        str(safe_path), px_emu(x), px_emu(y), width=max(1, px_emu(w)), height=max(1, px_emu(h))
    )


def _parse_item_borders(
    item: dict[str, Any],
) -> tuple[dict[str, tuple[float, RGBColor, float, str]], bool]:
    eff_op = float(item.get("opacity", 1.0))
    borders = item.get("borders") or {}
    border_styles = item.get("borderStyles") or {}
    parsed_edges: dict[str, tuple[float, RGBColor, float, str]] = {}
    for side in ("top", "right", "bottom", "left"):
        bw, bcol = borders.get(side, [0, ""])
        bstyle = str(border_styles.get(side) or "solid").lower()
        bw_f = float(bw or 0.0)
        if bw_f > 0.1:
            bp = parse_css_color(bcol)
            if bp and bp[1] * eff_op > 0.01:
                parsed_edges[side] = (bw_f, bp[0], bp[1] * eff_op, bstyle)
    uniform = False
    if len(parsed_edges) == 4:
        vals = list(parsed_edges.values())
        w0, c0, a0, s0 = vals[0]
        if all(
            abs(vw - w0) < 0.2 and vc == c0 and abs(va - a0) < 0.02 and vs == s0
            for vw, vc, va, vs in vals[1:]
        ):
            uniform = True
    return parsed_edges, uniform


def _emit_direct_picture_with_borders(
    slide: Any,
    img_path: Path,
    item: dict[str, Any],
    x: float,
    y: float,
    w: float,
    h: float,
    tmp_dir: Path | None = None,
) -> Any:
    """Embed a direct local picture and preserve object-fit, object-position, rounded
    corners, optional slot shadow, and any visible CSS borders natively in PPTX."""
    parsed_edges, uniform = _parse_item_borders(item)
    obj_fit = str(item.get("objectFit") or "fill").strip().lower()
    pos_x = float(item.get("posX", 0.5))
    pos_y = float(item.get("posY", 0.5))
    radius_px = float(item.get("radiusPx", 0.0))
    slot_shadow = item.get("slotShadow") if isinstance(item.get("slotShadow"), dict) else None
    apply_pic_shadow = bool(slot_shadow) and not bool(item.get("shadowOwnedByParentBox"))

    if uniform:
        bw, b_rgb, b_alpha, b_style = parsed_edges["top"]
        # Center stroke on the CSS border-box perimeter
        inset = min(bw * 0.5, min(w, h) * 0.25)
        fit_path, fx, fy, fw, fh = _prepare_fitted_picture(
            img_path,
            x + inset,
            y + inset,
            max(0.5, w - 2.0 * inset),
            max(0.5, h - 2.0 * inset),
            object_fit=obj_fit,
            pos_x=pos_x,
            pos_y=pos_y,
            radius_px=radius_px,
            tmp_dir=tmp_dir,
        )
        pic = _add_picture_fit(slide, fit_path, fx, fy, fw, fh, tmp_dir=tmp_dir)
        if pic is not None:
            pic.line.color.rgb = b_rgb
            pic.line.width = Pt(max(0.35, bw * PT_PER_PX))
            if b_style == "dashed":
                pic.line.dash_style = MSO_LINE_DASH_STYLE.DASH
            elif b_style == "dotted":
                pic.line.dash_style = MSO_LINE_DASH_STYLE.ROUND_DOT
            ln = pic._element.spPr.find(qn("a:ln"))
            if ln is not None:
                _attach_alpha(ln, b_alpha)
            if apply_pic_shadow:
                _apply_outer_shadow(pic, slot_shadow)
            else:
                _clear_shape_shadow(pic)
        return pic

    bt = parsed_edges["top"][0] if "top" in parsed_edges else 0.0
    br = parsed_edges["right"][0] if "right" in parsed_edges else 0.0
    bb = parsed_edges["bottom"][0] if "bottom" in parsed_edges else 0.0
    bl = parsed_edges["left"][0] if "left" in parsed_edges else 0.0
    fit_path, fx, fy, fw, fh = _prepare_fitted_picture(
        img_path,
        x + bl,
        y + bt,
        max(0.5, w - bl - br),
        max(0.5, h - bt - bb),
        object_fit=obj_fit,
        pos_x=pos_x,
        pos_y=pos_y,
        radius_px=radius_px,
        tmp_dir=tmp_dir,
    )
    pic = _add_picture_fit(slide, fit_path, fx, fy, fw, fh, tmp_dir=tmp_dir)
    if pic is not None and apply_pic_shadow:
        _apply_outer_shadow(pic, slot_shadow)
    if pic is not None and parsed_edges:
        for side, (bw_f, b_rgb, b_alpha, b_style) in parsed_edges.items():
            if b_style in ("dashed", "dotted"):
                if side == "top":
                    _add_styled_line(slide, x, y + bw_f / 2.0, x + w, y + bw_f / 2.0, b_rgb, b_alpha, bw_f, b_style)
                elif side == "bottom":
                    _add_styled_line(slide, x, y + h - bw_f / 2.0, x + w, y + h - bw_f / 2.0, b_rgb, b_alpha, bw_f, b_style)
                elif side == "left":
                    _add_styled_line(slide, x + bw_f / 2.0, y, x + bw_f / 2.0, y + h, b_rgb, b_alpha, bw_f, b_style)
                elif side == "right":
                    _add_styled_line(slide, x + w - bw_f / 2.0, y, x + w - bw_f / 2.0, y + h, b_rgb, b_alpha, bw_f, b_style)
                continue
            if side == "top":
                add_native_shape(slide, x, y, w, bw_f, fill_rgba=(b_rgb, b_alpha))
            elif side == "bottom":
                add_native_shape(slide, x, y + h - bw_f, w, bw_f, fill_rgba=(b_rgb, b_alpha))
            elif side == "left":
                add_native_shape(slide, x, y, bw_f, h, fill_rgba=(b_rgb, b_alpha))
            elif side == "right":
                add_native_shape(slide, x + w - bw_f, y, bw_f, h, fill_rgba=(b_rgb, b_alpha))
    return pic


def audit_pptx_timing_xml(pptx_path: Path) -> list[str]:
    """Audit slide OOXML <p:timing> trees for PowerPoint entrance-animation defects."""
    if not Path(pptx_path).is_file():
        return [f"Missing PPTX file: {pptx_path}"]
    prs = Presentation(str(pptx_path))
    issues: list[str] = []
    for idx, slide in enumerate(prs.slides, start=1):
        sld_el = slide._element

        # Collect slide shapes (spid -> local tag) and text-bearing <p:sp> IDs
        all_shape_tags: dict[int, str] = {}
        text_sp_ids: set[int] = set()
        sp_tree = sld_el.find(f".//{{{_NS_P}}}cSld/{{{_NS_P}}}spTree")
        if sp_tree is not None:
            for el in sp_tree.iter():
                tag = el.tag
                if not isinstance(tag, str) or not tag.startswith(f"{{{_NS_P}}}"):
                    continue
                local = tag.split("}", 1)[1]
                nv_tag = {
                    "sp": "nvSpPr",
                    "pic": "nvPicPr",
                    "graphicFrame": "nvGraphicFramePr",
                    "cxnSp": "nvCxnSpPr",
                    "grpSp": "nvGrpSpPr",
                }.get(local)
                if not nv_tag:
                    continue
                c_nv_pr = el.find(f"{{{_NS_P}}}{nv_tag}/{{{_NS_P}}}cNvPr")
                if c_nv_pr is None:
                    continue
                sid_raw = (c_nv_pr.get("id") or "").strip()
                if not sid_raw.isdigit():
                    continue
                sid = int(sid_raw)
                all_shape_tags[sid] = local
                if local == "sp" and el.find(f"{{{_NS_P}}}txBody") is not None:
                    text_sp_ids.add(sid)

        # 1. Every <p:set> targeting style.visibility must have <p:to><p:strVal val="visible|hidden"/>
        for set_el in sld_el.findall(f".//{{{_NS_P}}}set"):
            attrs = [
                (a.text or "").strip()
                for a in set_el.findall(f".//{{{_NS_P}}}attrName")
                if (a.text or "").strip()
            ]
            if "style.visibility" in attrs:
                str_vals = set_el.findall(f"{{{_NS_P}}}to/{{{_NS_P}}}strVal")
                if not str_vals:
                    issues.append(
                        f"Slide {idx}: <p:set> targeting style.visibility is missing <p:to><p:strVal>"
                    )
                else:
                    for sv in str_vals:
                        val = (sv.get("val") or "").strip()
                        if val not in ("visible", "hidden"):
                            issues.append(
                                f"Slide {idx}: invalid <p:set> style.visibility value {val!r} (must be 'visible' or 'hidden')"
                            )

        # 2. Validate cTn/@id references and direct <p:par> triggers under mainSeq
        for timing_el in sld_el.findall(f".//{{{_NS_P}}}timing"):
            valid_ctn_ids = {
                c.get("id")
                for c in timing_el.findall(f".//{{{_NS_P}}}cTn")
                if c.get("id")
            }
            for tn_el in timing_el.findall(f".//{{{_NS_P}}}tn"):
                ref_id = (tn_el.get("val") or "").strip()
                if not ref_id or ref_id not in valid_ctn_ids:
                    issues.append(
                        f"Slide {idx}: <p:timing> <p:tn val={ref_id!r}/> references nonexistent cTn id"
                    )

            for ctn in timing_el.findall(f".//{{{_NS_P}}}cTn[@nodeType='mainSeq']"):
                child_lst = ctn.find(f"{{{_NS_P}}}childTnLst")
                if child_lst is None:
                    continue
                for par in child_lst.findall(f"{{{_NS_P}}}par"):
                    par_ctn = par.find(f"{{{_NS_P}}}cTn")
                    if par_ctn is None:
                        continue
                    st_lst = par_ctn.find(f"{{{_NS_P}}}stCondLst")
                    conds = st_lst.findall(f"{{{_NS_P}}}cond") if st_lst is not None else []
                    if conds and all(
                        c.get("delay") == "0" and not c.get("evt") and len(c) == 0
                        for c in conds
                    ):
                        issues.append(
                            f'Slide {idx}: mainSeq child <p:par> has bare <p:cond delay="0"/> without delay="indefinite" or event trigger'
                        )
                    has_indef = any(c.get("delay") == "indefinite" for c in conds)
                    if has_indef:
                        desc_node_types = {
                            (c.get("nodeType") or "").strip()
                            for c in par.findall(f".//{{{_NS_P}}}cTn")
                        }
                        has_click = "clickEffect" in desc_node_types
                        has_non_click = bool(desc_node_types & {"withEffect", "afterEffect"})
                        if has_non_click and not has_click:
                            has_evt_tn = any(
                                bool((c.get("evt") or "").strip())
                                and any(
                                    (t.get("val") or "").strip() in valid_ctn_ids
                                    for t in c.findall(f"{{{_NS_P}}}tn")
                                )
                                for c in conds
                            )
                            if not has_evt_tn:
                                issues.append(
                                    f'Slide {idx}: mainSeq auto-entrance <p:par> has delay="indefinite" without a valid sibling event <p:cond evt="..."><p:tn val="..."/></p:cond>'
                                )

        # 3. Zero <p:anim> nodes using #ppt_x or #ppt_y with additive="sum" (which doubles coordinates)
        for anim_el in sld_el.findall(f".//{{{_NS_P}}}anim"):
            cbhvr = anim_el.find(f"{{{_NS_P}}}cBhvr")
            if cbhvr is None or (cbhvr.get("additive") or "").strip().lower() != "sum":
                continue
            str_vals = [(sv.get("val") or "") for sv in anim_el.findall(f".//{{{_NS_P}}}strVal")]
            if any("#ppt_x" in v or "#ppt_y" in v for v in str_vals):
                issues.append(
                    f'Slide {idx}: <p:anim> with #ppt_x/#ppt_y formula must not use additive="sum"'
                )

        # 4. Every <p:bldP spid="..."/> must target an existing text-bearing <p:sp> (never <p:pic>)
        for bld_el in sld_el.findall(f".//{{{_NS_P}}}bldLst/{{{_NS_P}}}bldP"):
            sid_raw = (bld_el.get("spid") or "").strip()
            if not sid_raw.isdigit():
                issues.append(f"Slide {idx}: <p:bldP> has invalid spid {sid_raw!r}")
                continue
            sid = int(sid_raw)
            if sid not in all_shape_tags:
                issues.append(f"Slide {idx}: <p:bldP spid=\"{sid}\"/> references nonexistent shape")
            elif sid not in text_sp_ids:
                issues.append(
                    f"Slide {idx}: <p:bldP spid=\"{sid}\"/> targets non-text-bearing <p:{all_shape_tags[sid]}> instead of text-bearing <p:sp>"
                )

    return issues


def _shape_aabb_emu(shape: Any) -> tuple[float, float, float, float] | None:
    left = getattr(shape, "left", None)
    top = getattr(shape, "top", None)
    width = getattr(shape, "width", None)
    height = getattr(shape, "height", None)
    if left is None or top is None or width is None or height is None:
        return None
    x, y, w, h = float(left), float(top), float(width), float(height)
    if w <= 0.0 or h <= 0.0:
        return None
    rot = float(getattr(shape, "rotation", 0.0) or 0.0) % 360.0
    if rot <= 0.5 or (360.0 - rot) <= 0.5:
        return (x, y, x + w, y + h)
    cx = x + w * 0.5
    cy = y + h * 0.5
    hw = w * 0.5
    hh = h * 0.5
    rad = math.radians(rot)
    c = abs(math.cos(rad))
    s = abs(math.sin(rad))
    ex = hw * c + hh * s
    ey = hw * s + hh * c
    return (cx - ex, cy - ey, cx + ex, cy + ey)


def _shape_solid_fill_alpha(shape: Any) -> float | None:
    """Return solid fill opacity in [0.0, 1.0] when shape has an explicit <a:solidFill>, else None."""
    sp_pr = shape._element.find(qn("p:spPr"))
    if sp_pr is None:
        return None
    solid_fill = sp_pr.find(qn("a:solidFill"))
    if solid_fill is None:
        return None
    for child in solid_fill:
        alpha_el = child.find(qn("a:alpha"))
        if alpha_el is not None:
            raw_val = (alpha_el.get("val") or "").strip()
            if raw_val.isdigit():
                return max(0.0, min(1.0, int(raw_val) / 100_000.0))
    return 1.0


def audit_compiled_pptx(
    pptx_path: Path,
    expected_slides: int | None = None,
    expected_w_emu: int | None = None,
    expected_h_emu: int | None = None,
) -> dict[str, Any]:
    if not pptx_path.is_file():
        return {"ok": False, "issues": [f"Missing PPTX file: {pptx_path}"], "alignment_warnings": []}
    prs = Presentation(str(pptx_path))
    issues: list[str] = []
    alignment_warnings: list[dict[str, Any]] = []

    if expected_w_emu is not None and expected_h_emu is not None:
        if prs.slide_width != expected_w_emu or prs.slide_height != expected_h_emu:
            issues.append(
                f"Unexpected EMU dimensions: {prs.slide_width}x{prs.slide_height} (expected {expected_w_emu}x{expected_h_emu})"
            )
    else:
        valid_emus = {
            (round(w * EMU_PER_PX), round(h * EMU_PER_PX))
            for w, h in ((1920, 1080), (1080, 1440), (1080, 1920), (1440, 1440), (int(CANVAS_W_PX), int(CANVAS_H_PX)))
        } | {(int(SLIDE_W_EMU), int(SLIDE_H_EMU))}
        if (int(prs.slide_width), int(prs.slide_height)) not in valid_emus:
            issues.append(
                f"Unexpected EMU dimensions: {prs.slide_width}x{prs.slide_height} (expected {SLIDE_W_EMU}x{SLIDE_H_EMU})"
            )
    if expected_slides is not None and len(prs.slides) != expected_slides:
        issues.append(f"Slide count mismatch: expected {expected_slides}, got {len(prs.slides)}")
    if not prs.slides:
        issues.append("PPTX has 0 slides")

    slides_info: list[dict[str, Any]] = []
    for idx, slide in enumerate(prs.slides, start=1):
        shapes_count = len(slide.shapes)
        text_boxes_count = 0
        pictures_count = 0
        auto_shapes_count = 0
        tables_count = 0
        table_text_cells = 0
        fonts: set[str] = set()
        samples: list[str] = []
        slide_text_boxes: list[dict[str, Any]] = []
        slide_opaque_shapes: list[dict[str, Any]] = []

        for z_idx, shape in enumerate(slide.shapes):
            if shape.has_table:
                tables_count += 1
                for row in shape.table.rows:
                    for cell in row.cells:
                        ctxt = cell.text_frame.text.strip()
                        if ctxt:
                            table_text_cells += 1
                            if len(samples) < 6:
                                samples.append(ctxt.replace("\n", " / ")[:60])
                        for para in cell.text_frame.paragraphs:
                            for run in para.runs:
                                if run.font and run.font.name:
                                    fonts.add(run.font.name)
            elif shape.has_text_frame:
                txt = shape.text_frame.text.strip()
                if txt:
                    text_boxes_count += 1
                    if len(samples) < 6:
                        samples.append(txt.replace("\n", " / ")[:60])
                    tx_body = shape._element.find(qn("p:txBody"))
                    body_pr = tx_body.find(qn("a:bodyPr")) if tx_body is not None else None
                    if body_pr is not None and (body_pr.get("wrap") or "").strip().lower() == "none":
                        has_ctr_para = any(
                            p_pr is not None and (p_pr.get("algn") or "").strip().lower() == "ctr"
                            for p_pr in (para._p.find(qn("a:pPr")) for para in shape.text_frame.paragraphs)
                        )
                        if has_ctr_para:
                            alignment_warnings.append(
                                {
                                    "slide": idx,
                                    "kind": "wrap_none_centered",
                                    "shape_id": int(shape.shape_id),
                                    "text": txt.replace("\n", " / ")[:80],
                                    "message": (
                                        f"Slide {idx}: centered textbox #{shape.shape_id} "
                                        f"({txt.replace(chr(10), ' / ')[:40]!r}) uses wrap='none' with algn='ctr'"
                                    ),
                                }
                            )
                    tb_aabb = _shape_aabb_emu(shape)
                    if tb_aabb is not None:
                        slide_text_boxes.append(
                            {
                                "z_idx": z_idx,
                                "shape_id": int(shape.shape_id),
                                "aabb": tb_aabb,
                                "text": txt.replace("\n", " / ")[:80],
                            }
                        )
                for para in shape.text_frame.paragraphs:
                    for run in para.runs:
                        if run.font and run.font.name:
                            fonts.add(run.font.name)
                        r_pr = run._r.find(qn("a:rPr"))
                        if r_pr is not None:
                            ea_el = r_pr.find(qn("a:ea"))
                            if ea_el is not None and ea_el.get("typeface"):
                                fonts.add(str(ea_el.get("typeface")))
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                pictures_count += 1
            elif shape.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE:
                auto_shapes_count += 1
                solid_alpha = _shape_solid_fill_alpha(shape)
                if solid_alpha is not None and solid_alpha >= 0.70:
                    occ_aabb = _shape_aabb_emu(shape)
                    if occ_aabb is not None:
                        occ_w_px = (occ_aabb[2] - occ_aabb[0]) / EMU_PER_PX
                        occ_h_px = (occ_aabb[3] - occ_aabb[1]) / EMU_PER_PX
                        if occ_w_px > 6.0 and occ_h_px > 6.0:
                            slide_opaque_shapes.append(
                                {
                                    "z_idx": z_idx,
                                    "shape_id": int(shape.shape_id),
                                    "aabb": occ_aabb,
                                    "alpha": solid_alpha,
                                }
                            )

        for tb_info in slide_text_boxes:
            tx1, ty1, tx2, ty2 = tb_info["aabb"]
            tb_area = max(1.0, (tx2 - tx1) * (ty2 - ty1))
            for occ_info in slide_opaque_shapes:
                if occ_info["z_idx"] <= tb_info["z_idx"] or occ_info["shape_id"] == tb_info["shape_id"]:
                    continue
                ox1, oy1, ox2, oy2 = occ_info["aabb"]
                iw = min(tx2, ox2) - max(tx1, ox1)
                ih = min(ty2, oy2) - max(ty1, oy1)
                if iw <= 0.0 or ih <= 0.0:
                    continue
                iw_px = iw / EMU_PER_PX
                ih_px = ih / EMU_PER_PX
                overlap_ratio = (iw * ih) / tb_area
                if iw_px >= 8.0 and ih_px >= 8.0 and overlap_ratio >= 0.25:
                    alignment_warnings.append(
                        {
                            "slide": idx,
                            "kind": "filled_occlusion",
                            "shape_id": tb_info["shape_id"],
                            "occluder_shape_id": occ_info["shape_id"],
                            "overlap_ratio": round(overlap_ratio, 3),
                            "text": tb_info["text"],
                            "message": (
                                f"Slide {idx}: opaque shape #{occ_info['shape_id']} occludes "
                                f"{overlap_ratio:.0%} of textbox #{tb_info['shape_id']} ({tb_info['text'][:40]!r})"
                            ),
                        }
                    )

        if (text_boxes_count + table_text_cells) < 1:
            issues.append(f"Slide {idx}: only {text_boxes_count} editable text boxes and {table_text_cells} table cells (expected >= 1)")

        sld_el = slide._element
        morph_el = sld_el.find(f".//{{{_NS_P159}}}morph")
        trans_el = sld_el.find(f".//{{{_NS_P}}}transition")
        if morph_el is not None:
            slide_trans_name = "morph"
        elif trans_el is not None:
            if trans_el.find(f"{{{_NS_P}}}push") is not None:
                slide_trans_name = "push"
            elif trans_el.find(f"{{{_NS_P}}}fade") is not None:
                slide_trans_name = "fade"
            else:
                slide_trans_name = "other"
        else:
            slide_trans_name = "none"
        morph_shapes_count = sum(1 for sh in slide.shapes if str(getattr(sh, "name", "") or "").startswith("!!"))
        animated_spids = {
            el.get("spid")
            for el in sld_el.findall(f".//{{{_NS_P}}}timing//{{{_NS_P}}}spTgt")
            if el.get("spid")
        }

        slides_info.append(
            {
                "slide": idx,
                "shapes_count": shapes_count,
                "text_boxes_count": text_boxes_count,
                "auto_shapes_count": auto_shapes_count,
                "pictures_count": pictures_count,
                "tables_count": tables_count,
                "transition": slide_trans_name,
                "has_morph": morph_el is not None,
                "morph_shapes_count": morph_shapes_count,
                "animated_shapes_count": len(animated_spids),
                "fonts": sorted(fonts),
                "sample_texts": samples,
            }
        )

    issues.extend(audit_pptx_timing_xml(pptx_path))

    return {
        "ok": len(issues) == 0,
        "pptx_path": str(pptx_path),
        "emu_dimensions": [int(prs.slide_width), int(prs.slide_height)],
        "dimensions_in": [round(prs.slide_width.inches, 4), round(prs.slide_height.inches, 4)],
        "slide_count": len(prs.slides),
        "issues": issues,
        "alignment_warnings": alignment_warnings,
        "slides": slides_info,
    }


def _is_finite_num(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    try:
        return math.isfinite(float(val))
    except (TypeError, ValueError, OverflowError):
        return False


def extract_slide_capture_requests(
    slide_data: dict[str, Any],
    canvas_w: float = CANVAS_W_PX,
    canvas_h: float = CANVAS_H_PX,
) -> list[dict[str, Any]]:
    explicit = slide_data.get("captureRequests")
    if isinstance(explicit, list):
        return [r for r in explicit if isinstance(r, dict) and r.get("captureId")]

    slide_idx = int(slide_data.get("slideIdx") or 1)
    requests_out: list[dict[str, Any]] = []
    if slide_data.get("hasBackgroundImage") and not _extract_single_bg_url(slide_data.get("backgroundImageCss")):
        requests_out.append(
            {
                "captureId": f"s{slide_idx}-bg",
                "kind": "slide_bg",
                "slideIdx": slide_idx,
                "hideChildren": True,
            }
        )

    fg_count = 0
    has_bg_pic = bool(slide_data.get("hasBackgroundImage"))
    for item in slide_data.get("items") or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        cid = item.get("captureId")
        if kind == "transformed_visual" and cid:
            req_entry: dict[str, Any] = {
                "captureId": str(cid),
                "kind": "transformed_visual",
                "slideIdx": slide_idx,
                "rect": item.get("rect"),
                "hideChildren": bool(item.get("hideChildren")),
            }
            if item.get("captureClip"):
                req_entry["captureClip"] = True
            requests_out.append(req_entry)
            fg_count += 1
        elif kind == "gradient_box" and cid:
            requests_out.append(
                {
                    "captureId": str(cid),
                    "kind": "gradient_box",
                    "slideIdx": slide_idx,
                    "rect": item.get("rect"),
                    "hideChildren": bool(item.get("hasChildren")),
                }
            )
            fg_count += 1
        elif kind == "svg" and cid:
            requests_out.append(
                {
                    "captureId": str(cid),
                    "kind": "svg",
                    "slideIdx": slide_idx,
                    "rect": item.get("rect"),
                    "hideChildren": False,
                }
            )
            fg_count += 1
        elif kind == "img":
            r = item.get("rect") or {}
            x = float(r.get("x", 0.0))
            y = float(r.get("y", 0.0))
            w = float(r.get("w", 0.0))
            h = float(r.get("h", 0.0))
            is_full_bleed_bottom = (
                fg_count == 0
                and x <= 2.0
                and y <= 2.0
                and w >= canvas_w - 4.0
                and h >= canvas_h - 4.0
            )
            if is_full_bleed_bottom:
                img_opacity = float(item.get("opacity", 1.0))
                if (item.get("needsCapture") or img_opacity < 0.99 or has_bg_pic) and cid:
                    req_entry = {
                        "captureId": str(cid),
                        "kind": "slide_bg_with_bottom_img" if has_bg_pic else "img",
                        "slideIdx": slide_idx,
                        "rect": r,
                        "hideChildren": False,
                    }
                    if item.get("isSvg"):
                        req_entry["isSvg"] = True
                    requests_out.append(req_entry)
                has_bg_pic = True
            else:
                if item.get("needsCapture") and cid:
                    req_entry = {
                        "captureId": str(cid),
                        "kind": "img",
                        "slideIdx": slide_idx,
                        "rect": r,
                        "hideChildren": False,
                    }
                    if item.get("isSvg"):
                        req_entry["isSvg"] = True
                    requests_out.append(req_entry)
                fg_count += 1
        else:
            fg_count += 1
    return requests_out


def validate_slide_manifest(
    manifest: Any,
    *,
    check_sanity: bool = False,
) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise ValueError("Slide manifest must be a JSON object")

    ver = manifest.get("manifest_version")
    if isinstance(ver, bool) or not isinstance(ver, int) or ver != MANIFEST_VERSION:
        raise ValueError(
            f"Unsupported or missing manifest_version: {ver!r} (expected {MANIFEST_VERSION})"
        )

    canvas = manifest.get("canvas")
    if not isinstance(canvas, dict):
        raise ValueError("Manifest 'canvas' must be an object with 'width' and 'height'")
    raw_w = canvas.get("width")
    raw_h = canvas.get("height")
    if not _is_finite_num(raw_w) or not _is_finite_num(raw_h):
        raise ValueError("Manifest canvas width and height must be finite numbers")
    canvas_w = int(round(float(raw_w)))
    canvas_h = int(round(float(raw_h)))
    if canvas_w < 64 or canvas_w > 10000 or canvas_h < 64 or canvas_h > 10000:
        raise ValueError(f"Manifest canvas dimensions out of valid range: {canvas_w}x{canvas_h}")

    slides = manifest.get("slides")
    if not isinstance(slides, list) or len(slides) == 0:
        raise ValueError("Manifest 'slides' must be a non-empty list")
    if len(slides) > 200:
        raise ValueError(f"Manifest 'slides' exceeds maximum slide count (200): {len(slides)}")

    for idx, slide in enumerate(slides, start=1):
        if not isinstance(slide, dict):
            raise ValueError(f"Slide #{idx} in manifest must be an object")
        items = slide.get("items")
        if not isinstance(items, list):
            raise ValueError(f"Slide #{idx} 'items' must be a list")
        cap_reqs = slide.get("captureRequests")
        if cap_reqs is not None and not isinstance(cap_reqs, list):
            raise ValueError(f"Slide #{idx} 'captureRequests' must be a list when present")

        text_item_count = 0
        for item_idx, item in enumerate(items):
            if not isinstance(item, dict):
                raise ValueError(f"Slide #{idx} item #{item_idx} must be an object")
            kind = item.get("kind")
            if not isinstance(kind, str) or kind not in _VALID_MANIFEST_ITEM_KINDS:
                raise ValueError(f"Slide #{idx} item #{item_idx} has invalid kind: {kind!r}")

            if "chrome" in item:
                chrome = item["chrome"]
                rect = chrome.get("rect") if isinstance(chrome, dict) else None
                if (not isinstance(rect, dict)
                        or not all(_is_finite_num(rect.get(k)) for k in ("x", "y", "w", "h"))
                        or rect["w"] <= 0 or rect["h"] <= 0):
                    raise ValueError(f"Slide #{idx} item #{item_idx} has invalid chrome geometry")

            if kind == "text":
                if "blockWidth" in item and item["blockWidth"] is not None:
                    bw = item["blockWidth"]
                    if not _is_finite_num(bw) or float(bw) <= 0:
                        raise ValueError(
                            f"Slide #{idx} text item #{item_idx} has invalid 'blockWidth': {bw!r} (expected finite number > 0)"
                        )
                if "direction" in item and item["direction"] is not None:
                    direction = item["direction"]
                    if not isinstance(direction, str) or direction not in ("ltr", "rtl"):
                        raise ValueError(
                            f"Slide #{idx} text item #{item_idx} has invalid 'direction': {direction!r} (expected 'ltr' or 'rtl')"
                        )
                item_rot_deg = 0.0
                if "rotationDeg" in item and item["rotationDeg"] is not None:
                    rot_deg = item["rotationDeg"]
                    if not _is_finite_num(rot_deg):
                        raise ValueError(
                            f"Slide #{idx} text item #{item_idx} has invalid 'rotationDeg': {rot_deg!r} (expected finite number)"
                        )
                    rot_val = float(rot_deg)
                    mod_rot = rot_val % 360.0
                    if mod_rot > 0.5 and (360.0 - mod_rot) > 0.5:
                        item_rot_deg = rot_val
                lines = item.get("lines")
                if not isinstance(lines, list) or len(lines) == 0:
                    raise ValueError(f"Slide #{idx} text item #{item_idx} must have non-empty 'lines'")
                parsed_line_rects: list[tuple[float, float, float, float]] = []
                for ln in lines:
                    if not isinstance(ln, dict):
                        raise ValueError(f"Slide #{idx} text line must be an object")
                    if "joinFromPrev" in ln and ln["joinFromPrev"] is not None:
                        jfp = ln["joinFromPrev"]
                        if not isinstance(jfp, str) or jfp not in ("hard", "space", "direct"):
                            raise ValueError(
                                f"Slide #{idx} text line has invalid 'joinFromPrev': {jfp!r} (expected 'hard', 'space', or 'direct')"
                            )
                    for coord in ("x", "y", "w", "h"):
                        if not _is_finite_num(ln.get(coord)):
                            raise ValueError(f"Slide #{idx} text line missing finite '{coord}'")
                    lx, ly, lw, lh = float(ln["x"]), float(ln["y"]), float(ln["w"]), float(ln["h"])
                    if lw <= 0 or lh <= 0:
                        raise ValueError(f"Slide #{idx} text line has non-positive size: {lw}x{lh}")
                    parsed_line_rects.append((lx, ly, lw, lh))
                    runs = ln.get("runs")
                    if not isinstance(runs, list) or len(runs) == 0:
                        raise ValueError(f"Slide #{idx} text line must have non-empty 'runs'")
                    if any(isinstance(r, dict) and str(r.get("text") or "").strip() for r in runs):
                        text_item_count += 1
                if check_sanity and parsed_line_rects:
                    if abs(item_rot_deg) > 0.5:
                        blk_cx = (
                            min(r[0] for r in parsed_line_rects)
                            + max(r[0] + r[2] for r in parsed_line_rects)
                        ) * 0.5
                        blk_cy = (
                            min(r[1] for r in parsed_line_rects)
                            + max(r[1] + r[3] for r in parsed_line_rects)
                        ) * 0.5
                        theta = math.radians(item_rot_deg)
                        cos_t = math.cos(theta)
                        sin_t = math.sin(theta)
                        sanity_rects: list[tuple[float, float, float, float]] = []
                        for lx, ly, lw, lh in parsed_line_rects:
                            corners = (
                                (lx - blk_cx, ly - blk_cy),
                                (lx + lw - blk_cx, ly - blk_cy),
                                (lx + lw - blk_cx, ly + lh - blk_cy),
                                (lx - blk_cx, ly + lh - blk_cy),
                            )
                            sxs = [blk_cx + dx * cos_t - dy * sin_t for dx, dy in corners]
                            sys_ = [blk_cy + dx * sin_t + dy * cos_t for dx, dy in corners]
                            min_sx, max_sx = min(sxs), max(sxs)
                            min_sy, max_sy = min(sys_), max(sys_)
                            sanity_rects.append((min_sx, min_sy, max_sx - min_sx, max_sy - min_sy))
                    else:
                        sanity_rects = parsed_line_rects
                    for sx, sy, sw, sh in sanity_rects:
                        if (
                            sx + sw <= 0
                            or sx >= canvas_w
                            or sy + sh <= 0
                            or sy >= canvas_h
                            or sx < -canvas_w * 0.5
                            or sy < -canvas_h * 0.5
                            or sx + sw > canvas_w * 1.5
                            or sy + sh > canvas_h * 1.5
                        ):
                            raise ValueError(
                                f"Sanity check failed on slide #{idx}: text line box ({sx},{sy},{sw},{sh}) outside canvas {canvas_w}x{canvas_h}"
                            )
            else:
                if kind == "table":
                    text_item_count += 1
                if kind == "img" and "isSvg" in item and item["isSvg"] is not None:
                    if not isinstance(item["isSvg"], bool):
                        raise ValueError(
                            f"Slide #{idx} img item #{item_idx} has invalid 'isSvg': {item['isSvg']!r} (expected boolean)"
                        )
                rect = item.get("rect")
                if not isinstance(rect, dict):
                    raise ValueError(f"Slide #{idx} {kind} item #{item_idx} must have a 'rect' object")
                for coord in ("x", "y", "w", "h"):
                    if not _is_finite_num(rect.get(coord)):
                        raise ValueError(f"Slide #{idx} {kind} item #{item_idx} rect missing finite '{coord}'")
                rx, ry, rw, rh = float(rect["x"]), float(rect["y"]), float(rect["w"]), float(rect["h"])
                if rw <= 0 or rh <= 0:
                    raise ValueError(f"Slide #{idx} {kind} item #{item_idx} has non-positive size: {rw}x{rh}")
                if check_sanity and (
                    rx + rw <= 0
                    or rx >= canvas_w
                    or ry + rh <= 0
                    or ry >= canvas_h
                    or rx < -canvas_w * 0.5
                    or ry < -canvas_h * 0.5
                    or rx + rw > canvas_w * 1.5
                    or ry + rh > canvas_h * 1.5
                ):
                    raise ValueError(
                        f"Sanity check failed on slide #{idx}: {kind} box ({rx},{ry},{rw},{rh}) outside canvas {canvas_w}x{canvas_h}"
                    )

        if check_sanity and slide.get("hasVisibleText") is True and text_item_count == 0:
            raise ValueError(
                f"Sanity check failed on slide #{idx}: slide has visible text in DOM but zero text items in manifest"
            )

    return manifest


def _normalize_asset_key_variants(raw_ref: str) -> list[str]:
    ref = str(raw_ref or "").strip()
    if not ref or ref.startswith("data:") or ref.startswith("blob:") or "\0" in ref:
        return []
    candidates: list[str] = [ref]
    parsed = urllib.parse.urlparse(ref)
    path_part = urllib.parse.unquote(parsed.path or "").replace("\\", "/").strip()
    if path_part:
        clean_path = path_part.lstrip("/")
        if clean_path and clean_path not in candidates:
            candidates.append(clean_path)
        m_api = re.match(r"^api/runs/[^/]+/assets/(.+)$", clean_path)
        if m_api:
            api_rel = m_api.group(1).lstrip("/")
            if api_rel and api_rel not in candidates:
                candidates.append(api_rel)

    expanded: list[str] = []
    for cand in candidates:
        if cand not in expanded:
            expanded.append(cand)
        no_up = re.sub(r"^(?:\.\./|\./)+", "", cand).lstrip("/")
        if no_up and no_up not in expanded:
            expanded.append(no_up)
        if no_up.startswith("web/"):
            without_web = no_up[4:]
            if without_web and without_web not in expanded:
                expanded.append(without_web)
        elif no_up.startswith("assets/"):
            with_web = f"web/{no_up}"
            if with_web not in expanded:
                expanded.append(with_web)
    return expanded


class _ManifestAssetResolver:
    """Resolves manifest asset references by URL, local path, data URI, or in-memory bytes."""

    def __init__(
        self,
        assets: Any,
        tmp_dir: Path,
        *,
        serve_root: Path | None = None,
        port: int | None = None,
        allowed_root: Path | None = None,
    ) -> None:
        self.tmp_dir = tmp_dir
        self.serve_root = serve_root.resolve() if serve_root is not None else None
        self.port = port
        self.allowed_root = allowed_root.resolve() if allowed_root is not None else None
        self.asset_dirs: list[Path] = []
        self.entries: dict[str, Any] = {}
        self._materialized: dict[str, Path] = {}

        if isinstance(assets, (str, Path)):
            p = Path(assets).resolve()
            if p.is_dir():
                self.asset_dirs.append(p)
        elif isinstance(assets, dict):
            for k, v in assets.items():
                self._register_entry(str(k), v)
        elif isinstance(assets, list):
            for item in assets:
                if not isinstance(item, dict):
                    continue
                key = str(
                    item.get("rel_path")
                    or item.get("captureId")
                    or item.get("name")
                    or item.get("src")
                    or ""
                ).strip()
                if key:
                    self._register_entry(key, item)

        for d in (self.serve_root, self.allowed_root):
            if d is not None and d not in self.asset_dirs and d.is_dir():
                self.asset_dirs.append(d)

    def _register_entry(self, key: str, value: Any) -> None:
        self.entries[key] = value
        for variant in _normalize_asset_key_variants(key):
            self.entries.setdefault(variant, value)
        if not key.lower().endswith(".png"):
            self.entries.setdefault(f"{key}.png", value)

    def _materialize_value(self, key_hint: str, val: Any) -> Path | None:
        if isinstance(val, Path):
            p = val.resolve()
            if self.allowed_root is not None and not _is_within_root(p, self.allowed_root) and not _is_within_root(p, self.tmp_dir.resolve()):
                return None
            return p if p.is_file() else None

        raw_bytes: bytes | None = None
        if isinstance(val, (bytes, bytearray, memoryview)):
            raw_bytes = bytes(val)
        elif isinstance(val, dict):
            if isinstance(val.get("bytes"), (bytes, bytearray, memoryview)):
                raw_bytes = bytes(val["bytes"])
            elif isinstance(val.get("path"), (str, Path)):
                return self._materialize_value(key_hint, Path(val["path"]))
            else:
                b64 = val.get("base64") or val.get("data_base64")
                if isinstance(b64, str) and b64.strip():
                    if b64.startswith("data:"):
                        return self._decode_data_uri(b64)
                    try:
                        raw_bytes = base64.b64decode(b64)
                    except Exception:
                        return None
        elif isinstance(val, str):
            s = val.strip()
            if not s:
                return None
            if s.startswith("data:"):
                return self._decode_data_uri(s)
            # Check if it's an existing path on disk within allowed roots
            if "\0" not in s and len(s) < 1024:
                cand_p = Path(s)
                if cand_p.is_absolute():
                    resolved = cand_p.resolve()
                    if (self.allowed_root is None or _is_within_root(resolved, self.allowed_root) or _is_within_root(resolved, self.tmp_dir.resolve())) and resolved.is_file():
                        return resolved
                else:
                    for root in self.asset_dirs:
                        boundary = self.allowed_root or root
                        resolved = (root / cand_p).resolve()
                        if _is_within_root(resolved, root) and _is_within_root(resolved, boundary) and resolved.is_file():
                            return resolved
            try:
                raw_bytes = base64.b64decode(s, validate=True)
            except Exception:
                return None

        if not raw_bytes:
            return None
        digest = hashlib.sha256(raw_bytes).hexdigest()[:16]
        ext = Path(key_hint.split("?")[0]).suffix.lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            ext = ".png"
        out_p = self.tmp_dir / f"asset-{digest}{ext}"
        if not out_p.is_file():
            out_p.write_bytes(raw_bytes)
        return out_p

    def _decode_data_uri(self, uri: str) -> Path | None:
        m = re.match(r"^data:([^;,]+)?(?:;charset=[^;,]+)?(;base64)?,(.*)$", uri, re.DOTALL | re.IGNORECASE)
        if not m:
            return None
        mime = (m.group(1) or "image/png").strip().lower()
        is_b64 = bool(m.group(2))
        payload = m.group(3) or ""
        try:
            raw = base64.b64decode(payload) if is_b64 else urllib.parse.unquote_to_bytes(payload)
        except Exception:
            return None
        if not raw:
            return None
        ext = ".png"
        if "jpeg" in mime or "jpg" in mime:
            ext = ".jpg"
        elif "webp" in mime:
            ext = ".webp"
        elif "gif" in mime:
            ext = ".gif"
        digest = hashlib.sha256(raw).hexdigest()[:16]
        out_p = self.tmp_dir / f"data-{digest}{ext}"
        if not out_p.is_file():
            out_p.write_bytes(raw)
        return out_p

    def resolve_capture(self, capture_id: str) -> Path | None:
        if not capture_id:
            return None
        for cand in (capture_id, f"{capture_id}.png"):
            if cand in self._materialized:
                return self._materialized[cand]
            if cand in self.entries:
                p = self._materialize_value(cand, self.entries[cand])
                if p is not None:
                    self._materialized[cand] = p
                    return p
            for root in self.asset_dirs:
                boundary = self.allowed_root or root
                p = (root / cand).resolve()
                if _is_within_root(p, root) and _is_within_root(p, boundary) and p.is_file():
                    self._materialized[cand] = p
                    return p
        return None

    def resolve(self, src: str | None) -> Path | None:
        if not src or not isinstance(src, str):
            return None
        s = src.strip()
        if not s or "\0" in s or s.startswith("blob:"):
            return None
        if s in self._materialized:
            return self._materialized[s]
        if s.startswith("data:"):
            p = self._decode_data_uri(s)
            if p is not None:
                self._materialized[s] = p
            return p

        variants = _normalize_asset_key_variants(s)
        for v in variants:
            if v in self.entries:
                p = self._materialize_value(v, self.entries[v])
                if p is not None:
                    self._materialized[s] = p
                    return p

        if self.serve_root is not None and self.port is not None:
            p = _resolve_local_img_path(s, self.serve_root, self.port, allowed_root=self.allowed_root)
            if p is not None:
                self._materialized[s] = p
                return p

        parsed = urllib.parse.urlparse(s)
        if parsed.scheme in ("http", "https"):
            if self.port is not None:
                return None
            if parsed.hostname not in ("127.0.0.1", "localhost"):
                return None
        elif parsed.scheme:
            return None
        elif s.startswith("//"):
            return None

        for root in self.asset_dirs:
            boundary = self.allowed_root or root
            for v in variants:
                if "://" in v or v.startswith("/"):
                    continue
                parts = [pt for pt in v.replace("\\", "/").split("/") if pt]
                if not parts or any(pt in (".", "..") for pt in parts):
                    continue
                cand_p = (root / Path(*parts)).resolve()
                if _is_within_root(cand_p, root) and _is_within_root(cand_p, boundary) and cand_p.is_file():
                    self._materialized[s] = cand_p
                    return cand_p
        return None


def get_unfulfilled_capture_requests(
    manifest: dict[str, Any],
    assets: Any = None,
    *,
    allowed_root: Path | None = None,
) -> list[dict[str, Any]]:
    validate_slide_manifest(manifest)
    canvas = manifest["canvas"]
    canvas_w = float(canvas["width"])
    canvas_h = float(canvas["height"])
    unfulfilled: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="h2p-cap-check-") as tmp_str:
        resolver = _ManifestAssetResolver(assets, Path(tmp_str), allowed_root=allowed_root)
        for slide_data in manifest.get("slides") or []:
            s_idx = int(slide_data.get("slideIdx") or 1)
            has_picture_bg = False
            if slide_data.get("hasBackgroundImage"):
                single_url = _extract_single_bg_url(slide_data.get("backgroundImageCss"))
                local_bg_p = resolver.resolve(single_url) if single_url else None
                if local_bg_p is not None:
                    has_picture_bg = True
                elif resolver.resolve_capture(f"s{s_idx}-bg") is not None:
                    has_picture_bg = True
                else:
                    unfulfilled.append(
                        {
                            "captureId": f"s{s_idx}-bg",
                            "kind": "slide_bg",
                            "slideIdx": s_idx,
                        }
                    )

            fg_emitted = 0
            for item in slide_data.get("items") or []:
                kind = item.get("kind")
                cid = str(item.get("captureId") or "").strip()
                if kind in ("transformed_visual", "gradient_box", "svg"):
                    if not cid or resolver.resolve_capture(cid) is None:
                        unfulfilled.append(
                            {
                                "captureId": cid or f"s{s_idx}-{kind}",
                                "kind": kind,
                                "slideIdx": s_idx,
                            }
                        )
                    fg_emitted += 1
                elif kind == "img":
                    r = item.get("rect") or {}
                    x, y, w, h = float(r.get("x", 0)), float(r.get("y", 0)), float(r.get("w", 0)), float(r.get("h", 0))
                    is_full_bleed_bottom = (
                        fg_emitted == 0
                        and x <= 2.0
                        and y <= 2.0
                        and w >= canvas_w - 4.0
                        and h >= canvas_h - 4.0
                    )
                    if is_full_bleed_bottom:
                        img_opacity = float(item.get("opacity", 1.0))
                        local_p = resolver.resolve(item.get("src", "")) if not item.get("needsCapture") else None
                        can_direct_bg = (
                            local_p is not None
                            and img_opacity >= 0.99
                            and (not has_picture_bg or not _image_has_transparency(local_p))
                        )
                        if can_direct_bg:
                            has_picture_bg = True
                            continue
                        if not cid or (
                            resolver.resolve_capture(f"{cid}-bg") is None
                            and resolver.resolve_capture(cid) is None
                        ):
                            unfulfilled.append(
                                {
                                    "captureId": cid or f"s{s_idx}-fullbleed-img",
                                    "kind": "slide_bg_with_bottom_img" if has_picture_bg else "img",
                                    "slideIdx": s_idx,
                                }
                            )
                        has_picture_bg = True
                        continue

                    if not item.get("needsCapture"):
                        local_p = resolver.resolve(item.get("src", ""))
                        if local_p is not None:
                            fg_emitted += 1
                            continue
                    if not cid or resolver.resolve_capture(cid) is None:
                        unfulfilled.append(
                            {
                                "captureId": cid or f"s{s_idx}-img",
                                "kind": "img",
                                "slideIdx": s_idx,
                            }
                        )
                    fg_emitted += 1
                elif kind == "table":
                    if int(item.get("nRows") or 0) >= 2 and int(item.get("nCols") or 0) >= 2:
                        fg_emitted += 1
                else:
                    fg_emitted += 1
    return unfulfilled


def _build_slide_from_extracted(
    prs: Any,
    blank_layout: Any,
    s_idx: int,
    extracted: dict[str, Any],
    *,
    canvas_w: int,
    canvas_h: int,
    tmp_dir: Path,
    resolver: _ManifestAssetResolver,
    prev_morph_ids: set[str],
    page: Any = None,
    svg_page: Any = None,
    font_profile: str = "auto",
    wrap_mode: str = "reflow",
    speaker_note: str | None = None,
) -> tuple[dict[str, Any], set[str]]:
    slide = prs.slides.add_slide(blank_layout)

    # 1. Slide background (solid fallback or locked native OOXML <p:bg><p:bgPr><a:blipFill>)
    bg_parsed = parse_css_color(extracted.get("backgroundColor"))
    if bg_parsed:
        set_slide_solid_bg(slide, bg_parsed[0])
    else:
        set_slide_solid_bg(slide, RGBColor(255, 255, 255))

    has_picture_bg = False
    if extracted.get("hasBackgroundImage"):
        single_url = _extract_single_bg_url(extracted.get("backgroundImageCss"))
        local_bg_p = resolver.resolve(single_url) if single_url else None
        if local_bg_p is not None:
            set_slide_picture_bg(
                slide,
                _prepare_bg_cover_image(local_bg_p, tmp_dir, canvas_w, canvas_h),
                tmp_dir,
            )
            has_picture_bg = True
        else:
            bg_png = resolver.resolve_capture(f"s{s_idx}-bg")
            if bg_png is None and page is not None:
                cand_bg = tmp_dir / f"s{s_idx}-bg.png"
                page.evaluate(
                    """(idx) => {
                        const sl = (__RESOLVE_SLIDE__)(idx);
                        if (!sl) return;
                        sl.__h2pBgHidden = [];
                        for (const ch of Array.from(sl.children)) {
                            sl.__h2pBgHidden.push([ch, ch.style.visibility]);
                            ch.style.visibility = 'hidden';
                        }
                    }""".replace("__RESOLVE_SLIDE__", _RESOLVE_SLIDE_JS),
                    s_idx,
                )
                try:
                    page.screenshot(path=str(cand_bg), full_page=False, animations="disabled", timeout=15000)
                finally:
                    page.evaluate(
                        """(idx) => {
                            const sl = (__RESOLVE_SLIDE__)(idx);
                            if (!sl) return;
                            for (const [ch, prev] of (sl.__h2pBgHidden || [])) {
                                ch.style.visibility = prev;
                            }
                            delete sl.__h2pBgHidden;
                        }""".replace("__RESOLVE_SLIDE__", _RESOLVE_SLIDE_JS),
                        s_idx,
                    )
                if cand_bg.is_file():
                    bg_png = cand_bg
            if bg_png is not None and bg_png.is_file():
                set_slide_picture_bg(slide, bg_png, tmp_dir)
                has_picture_bg = True

    # 2. Emit all paint-ordered items and track native OOXML motion metadata
    counts = {
        "box": 0,
        "table": 0,
        "gradient_box": 0,
        "transformed": 0,
        "img": 0,
        "svg": 0,
        "text": 0,
        "picture_bg": 1 if has_picture_bg else 0,
    }
    fg_emitted = 0
    motion_preset = str(extracted.get("motionPreset") or "none").strip().lower()
    if motion_preset not in _MOTION_DEFAULTS:
        motion_preset = "none"
    preset_cfg = _MOTION_DEFAULTS[motion_preset]

    curr_morph_ids: set[str] = set()
    used_morph_names: set[str] = set()
    morph_kind_counts: dict[tuple[str, str], int] = {}
    raw_anim_entries: list[dict[str, Any]] = []
    anim_seq = 0

    def _register_item_shapes(item_obj: dict[str, Any], created_shapes: list[Any]) -> None:
        nonlocal anim_seq
        if not created_shapes:
            return
        chrome = item_obj.get("chrome")
        if isinstance(chrome, dict) and chrome.get("oid") and len(created_shapes) == 1:
            created_shapes[0].name = str(chrome["oid"])
        m = item_obj.get("motion")
        if not isinstance(m, dict):
            return
        mid = str(m.get("morphId") or "").strip()
        item_kind = str(item_obj.get("kind") or "shape")
        if mid:
            curr_morph_ids.add(mid)
            for sh_idx, sh in enumerate(created_shapes):
                primary_name = f"!!{mid}"
                if sh_idx == 0 and primary_name not in used_morph_names and (
                    m.get("morphOwn")
                    or item_kind in ("box", "img", "svg", "gradient_box", "transformed_visual", "table")
                ):
                    chosen_name = primary_name
                elif sh_idx == 0 and primary_name not in used_morph_names:
                    chosen_name = primary_name
                else:
                    ck = (mid, item_kind)
                    morph_kind_counts[ck] = morph_kind_counts.get(ck, 0) + 1
                    chosen_name = f"!!{mid}__{item_kind}_{morph_kind_counts[ck]}"
                used_morph_names.add(chosen_name)
                try:
                    sh.name = chosen_name
                except Exception:
                    pass

        anim_kind = str(m.get("anim") or "").strip().lower()
        if anim_kind and anim_kind != "none" and not m.get("isHeader"):
            for sh in created_shapes:
                anim_seq += 1
                raw_anim_entries.append(
                    {
                        "spid": int(sh.shape_id),
                        "anim": anim_kind,
                        "order": int(m.get("animOrder") or 1),
                        "delay_ms": m.get("animDelay"),
                        "dur_ms": m.get("animDur"),
                        "trigger": str(m.get("animTrigger") or "auto"),
                        "morph_id": mid,
                        "seq": anim_seq,
                    }
                )

    for item in extracted.get("items") or []:
        kind = item.get("kind")
        before_n = len(slide.shapes)
        if kind == "box":
            _emit_box_item(slide, item)
            counts["box"] += 1
            fg_emitted += 1
        elif kind == "table":
            if _emit_table_item(slide, item, font_profile=font_profile) is not None:
                counts["table"] += 1
                fg_emitted += 1
        elif kind == "transformed_visual":
            r = item["rect"]
            cid = str(item.get("captureId") or "")
            out_png = resolver.resolve_capture(cid)
            if out_png is None and page is not None and cid:
                cand_png = tmp_dir / f"{cid}.png"
                if _capture_element_png(
                    page,
                    s_idx,
                    cid,
                    cand_png,
                    hide_children=bool(item.get("hideChildren")),
                    clip_rect=r if item.get("captureClip") else None,
                    canvas_w=canvas_w,
                    canvas_h=canvas_h,
                ):
                    out_png = cand_png
            if out_png is not None and out_png.is_file():
                cx = max(0.0, float(r["x"]))
                cy = max(0.0, float(r["y"]))
                cw = min(float(canvas_w), float(r["x"]) + float(r["w"])) - cx
                ch = min(float(canvas_h), float(r["y"]) + float(r["h"])) - cy
                if cw > 0.5 and ch > 0.5:
                    _add_picture_fit(slide, out_png, cx, cy, cw, ch, tmp_dir=tmp_dir)
                    counts["transformed"] += 1
                    fg_emitted += 1
        elif kind == "gradient_box":
            r = item["rect"]
            cid = str(item.get("captureId") or "")
            out_png = resolver.resolve_capture(cid)
            if out_png is None and page is not None and cid:
                cand_png = tmp_dir / f"{cid}.png"
                if _capture_element_png(page, s_idx, cid, cand_png, hide_children=bool(item.get("hasChildren"))):
                    out_png = cand_png
            if out_png is not None and out_png.is_file():
                cx = max(0.0, float(r["x"]))
                cy = max(0.0, float(r["y"]))
                cw = min(float(canvas_w), float(r["x"]) + float(r["w"])) - cx
                ch = min(float(canvas_h), float(r["y"]) + float(r["h"])) - cy
                _add_picture_fit(slide, out_png, cx, cy, cw, ch, tmp_dir=tmp_dir)
                counts["gradient_box"] += 1
                fg_emitted += 1
        elif kind == "svg":
            r = item["rect"]
            cid = str(item.get("captureId") or "")
            out_png = resolver.resolve_capture(cid)
            if out_png is None and page is not None and cid:
                cand_png = tmp_dir / f"{cid}.png"
                if _capture_element_png(page, s_idx, cid, cand_png, hide_children=False):
                    out_png = cand_png
            if out_png is not None and out_png.is_file():
                _add_picture_fit(
                    slide,
                    out_png,
                    float(r["x"]),
                    float(r["y"]),
                    float(r["w"]),
                    float(r["h"]),
                    tmp_dir=tmp_dir,
                )
                counts["svg"] += 1
                fg_emitted += 1
        elif kind == "img":
            r = item["rect"]
            x, y, w, h = float(r["x"]), float(r["y"]), float(r["w"]), float(r["h"])
            is_full_bleed_bottom = (
                fg_emitted == 0
                and x <= 2.0
                and y <= 2.0
                and w >= canvas_w - 4.0
                and h >= canvas_h - 4.0
            )
            if is_full_bleed_bottom:
                img_opacity = float(item.get("opacity", 1.0))
                local_p = resolver.resolve(item.get("src", "")) if not item.get("needsCapture") else None
                can_direct_bg = (
                    local_p is not None
                    and img_opacity >= 0.99
                    and (not has_picture_bg or not _image_has_transparency(local_p))
                )
                if can_direct_bg and local_p is not None:
                    set_slide_picture_bg(
                        slide,
                        _prepare_bg_cover_image(local_p, tmp_dir, canvas_w, canvas_h),
                        tmp_dir,
                    )
                    if not has_picture_bg:
                        counts["picture_bg"] += 1
                    has_picture_bg = True
                    continue
                cid = str(item.get("captureId") or "")
                if cid:
                    out_png = resolver.resolve_capture(f"{cid}-bg") or resolver.resolve_capture(cid)
                    if out_png is None and page is not None:
                        cand_png = tmp_dir / f"{cid}-bg.png"
                        cap_page = svg_page if (item.get("isSvg") and svg_page is not None) else page
                        captured = (
                            _capture_slide_bg_with_bottom_img(cap_page, s_idx, cid, cand_png)
                            if has_picture_bg
                            else _capture_element_png(cap_page, s_idx, cid, cand_png, hide_children=False)
                        )
                        if not captured and cap_page is not page:
                            captured = (
                                _capture_slide_bg_with_bottom_img(page, s_idx, cid, cand_png)
                                if has_picture_bg
                                else _capture_element_png(page, s_idx, cid, cand_png, hide_children=False)
                            )
                        if captured:
                            out_png = cand_png
                    if out_png is not None and out_png.is_file():
                        set_slide_picture_bg(slide, out_png, tmp_dir)
                        if not has_picture_bg:
                            counts["picture_bg"] += 1
                        has_picture_bg = True
                        continue

            if not item.get("needsCapture"):
                local_p = resolver.resolve(item.get("src", ""))
                if local_p is not None:
                    _emit_direct_picture_with_borders(slide, local_p, item, x, y, w, h, tmp_dir=tmp_dir)
                    counts["img"] += 1
                    fg_emitted += 1
                    _register_item_shapes(item, list(slide.shapes)[before_n:])
                    continue
            cid = str(item.get("captureId") or "")
            if cid:
                out_png = resolver.resolve_capture(cid)
                if out_png is None and page is not None:
                    cand_png = tmp_dir / f"{cid}.png"
                    cap_page = svg_page if (item.get("isSvg") and svg_page is not None) else page
                    captured = _capture_element_png(cap_page, s_idx, cid, cand_png, hide_children=False)
                    if not captured and cap_page is not page:
                        captured = _capture_element_png(page, s_idx, cid, cand_png, hide_children=False)
                    if captured:
                        out_png = cand_png
                if out_png is not None and out_png.is_file():
                    cx = max(0.0, x)
                    cy = max(0.0, y)
                    cw = min(float(canvas_w), x + w) - cx
                    ch = min(float(canvas_h), y + h) - cy
                    if cw > 1 and ch > 1:
                        _add_picture_fit(slide, out_png, cx, cy, cw, ch, tmp_dir=tmp_dir)
                        counts["img"] += 1
                        fg_emitted += 1
                elif not item.get("isSvg"):
                    local_p = resolver.resolve(item.get("src", ""))
                    if local_p is not None:
                        _emit_direct_picture_with_borders(slide, local_p, item, x, y, w, h, tmp_dir=tmp_dir)
                        counts["img"] += 1
                        fg_emitted += 1
        elif kind == "text":
            add_native_textbox(
                slide,
                item,
                canvas_w=float(canvas_w),
                font_profile=font_profile,
                wrap_mode=wrap_mode,
            )
            counts["text"] += 1
            fg_emitted += 1

        _register_item_shapes(item, list(slide.shapes)[before_n:])

    # 3. Apply native OOXML slide transition (including p159:morph) & entrance <p:timing>
    matched_morph_ids = curr_morph_ids & prev_morph_ids
    raw_trans = str(extracted.get("transition") or "auto").strip().lower()
    custom_dur = extracted.get("transitionDur")
    applied_transition = "none"
    if motion_preset != "none" and raw_trans != "none":
        if s_idx == 1:
            if raw_trans in ("fade", "push"):
                t_dur = int(custom_dur) if custom_dur is not None else preset_cfg[raw_trans]
                applied_transition = _apply_slide_transition(slide, raw_trans, t_dur)
        else:
            if raw_trans == "morph" or (raw_trans == "auto" and bool(matched_morph_ids)):
                if matched_morph_ids or raw_trans == "morph":
                    t_dur = int(custom_dur) if custom_dur is not None else preset_cfg["morph"]
                    applied_transition = _apply_slide_transition(slide, "morph", t_dur)
            elif raw_trans == "push":
                t_dur = int(custom_dur) if custom_dur is not None else preset_cfg["push"]
                applied_transition = _apply_slide_transition(slide, "push", t_dur)
            else:
                t_dur = int(custom_dur) if custom_dur is not None else preset_cfg["fade"]
                applied_transition = _apply_slide_transition(slide, "fade", t_dur)

    effective_anim_entries = [
        e
        for e in raw_anim_entries
        if not (applied_transition == "morph" and e.get("morph_id") and e["morph_id"] in matched_morph_ids)
    ]
    animated_count = (
        _apply_slide_timing(slide, effective_anim_entries, preset_cfg)
        if motion_preset != "none"
        else 0
    )

    has_notes = _apply_slide_speaker_note(slide, speaker_note)

    dropped_images = extracted.get("droppedImages") or []
    stats = {
        "slide": s_idx,
        "emitted": counts,
        "dropped_images": dropped_images,
        "transition": applied_transition,
        "morph_matched": sorted(matched_morph_ids),
        "animated_shapes": animated_count,
        "has_notes": has_notes,
    }
    return stats, curr_morph_ids


_EP_NS = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"
_GENERIC_TITLES = {"", "presentation", "document", "slide deck", "untitled", "index"}


def _is_valid_xml10_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        cp in (0x9, 0xA, 0xD)
        or (0x20 <= cp <= 0xD7FF)
        or (0xE000 <= cp <= 0xFFFD)
        or (0x10000 <= cp <= 0x10FFFF)
    )


def _strip_xml_control_chars(text: str) -> str:
    return "".join(ch for ch in text if _is_valid_xml10_char(ch))


DEFAULT_SPEAKER_NOTES_RELPATH = Path("notes") / "speaker-notes.md"
MAX_SPEAKER_NOTES_BYTES = 1024 * 1024

_ATX_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_THEMATIC_BREAK_RE = re.compile(r"^\s{0,3}(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:_\s*){3,})$")
_SLIDE_HEADING_PATTERNS = (
    re.compile(r"^(?:slide|page)\s*#?\s*0*([1-9]\d*)(?:$|[\s:：\-–—|.、）】\]\(（/])", re.I),
    re.compile(r"^[ps]\s*0*([1-9]\d*)(?:$|[\s:：\-–—|.、）】\]\(（/])", re.I),
    re.compile(r"^第\s*0*([1-9]\d*)\s*[页頁张張](?:$|[\s:：\-–—|.、）】\]\(（/])"),
)


def _clean_speaker_note_text(raw: Any) -> str:
    if raw is None:
        return ""
    text = str(raw).replace("\r\n", "\n").replace("\r", "\n")
    text = _strip_xml_control_chars(text)
    lines = text.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and (not lines[-1].strip() or _THEMATIC_BREAK_RE.match(lines[-1])):
        lines.pop()
    return "\n".join(line.rstrip() for line in lines).strip()


def _parse_slide_number_token(raw: Any) -> int | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int):
        return raw if raw >= 1 else None
    s = str(raw).strip()
    if not s:
        return None
    if re.fullmatch(r"0*[1-9]\d*", s):
        return int(s)
    m_pref = re.fullmatch(r"(?:slide|page|p|s)[\s_#-]*0*([1-9]\d*)", s, re.I)
    if m_pref:
        return int(m_pref.group(1))
    for pat in _SLIDE_HEADING_PATTERNS:
        m = pat.match(s)
        if m:
            return int(m.group(1))
    return None


def parse_speaker_notes_markdown(text: str) -> dict[int, str]:
    """Parse per-slide speaker notes from Markdown headings (`## Slide 1`, `## 第 1 页`, `## P1`, etc.)."""
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    sections: dict[int, list[str]] = {}
    current_slide: int | None = None
    buf: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    def _flush() -> None:
        nonlocal buf
        if current_slide is not None:
            cleaned = _clean_speaker_note_text("\n".join(buf))
            if cleaned:
                sections.setdefault(current_slide, []).append(cleaned)
        buf = []

    for line in normalized.split("\n"):
        m_fence = _FENCE_RE.match(line)
        if m_fence:
            marker = m_fence.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0
            if current_slide is not None:
                buf.append(line)
            continue

        if not in_fence:
            m_head = _ATX_HEADING_RE.match(line)
            if m_head:
                heading_body = m_head.group(1).strip()
                slide_num: int | None = None
                for pat in _SLIDE_HEADING_PATTERNS:
                    m_sl = pat.match(heading_body)
                    if m_sl:
                        slide_num = int(m_sl.group(1))
                        break
                if slide_num is not None:
                    _flush()
                    current_slide = slide_num
                    continue

        if current_slide is not None:
            buf.append(line)

    _flush()
    return {idx: "\n\n".join(parts) for idx, parts in sorted(sections.items()) if parts}


def parse_speaker_notes_json(data: Any) -> dict[int, str]:
    """Parse per-slide speaker notes from structured JSON mapping or slide list."""
    notes: dict[int, str] = {}
    if isinstance(data, dict):
        if isinstance(data.get("notes"), (dict, list)) and len(data) <= 4:
            return parse_speaker_notes_json(data["notes"])
        if isinstance(data.get("slides"), list):
            return parse_speaker_notes_json(data["slides"])
        for raw_k, raw_v in data.items():
            idx = _parse_slide_number_token(raw_k)
            if idx is None:
                continue
            if isinstance(raw_v, dict):
                raw_v = raw_v.get("notes", raw_v.get("text", ""))
            cleaned = _clean_speaker_note_text(raw_v)
            if cleaned:
                notes[idx] = cleaned
        return dict(sorted(notes.items()))

    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            idx = _parse_slide_number_token(
                item.get("slide")
                if item.get("slide") is not None
                else item.get("slide_number", item.get("slideIdx", item.get("page")))
            )
            if idx is None:
                continue
            raw_v = item.get("notes") if item.get("notes") is not None else item.get("text", "")
            cleaned = _clean_speaker_note_text(raw_v)
            if cleaned:
                notes[idx] = cleaned
        return dict(sorted(notes.items()))

    return {}


def _normalize_speaker_notes_map(raw_notes: dict[Any, Any] | None) -> dict[int, str]:
    if not isinstance(raw_notes, dict):
        return {}
    out: dict[int, str] = {}
    for k, v in raw_notes.items():
        idx = _parse_slide_number_token(k)
        if idx is None:
            continue
        cleaned = _clean_speaker_note_text(v)
        if cleaned:
            out[idx] = cleaned
    return dict(sorted(out.items()))


def load_speaker_notes(notes_path: Path | str, *, max_bytes: int = MAX_SPEAKER_NOTES_BYTES) -> dict[int, str]:
    """Load per-slide speaker notes from a Markdown (`.md`/`.txt`) or JSON (`.json`) file."""
    p = Path(notes_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Speaker notes file not found: {p}")
    raw_bytes = p.read_bytes()
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"Speaker notes file exceeds {max_bytes} bytes: {p}")
    text = raw_bytes.decode("utf-8", errors="replace")
    if p.suffix.lower() == ".json":
        return parse_speaker_notes_json(json.loads(text))
    return parse_speaker_notes_markdown(text)


def _discover_default_speaker_notes(root_dir: Path, *, boundary_root: Path | None = None) -> Path | None:
    """Safely locate `<root_dir>/notes/speaker-notes.md` without following symlinks outside `boundary_root`."""
    try:
        root_abs = root_dir.resolve()
        bound_abs = boundary_root.resolve() if boundary_root is not None else root_abs
    except OSError:
        return None
    notes_dir = root_abs / DEFAULT_SPEAKER_NOTES_RELPATH.parent
    notes_file = root_abs / DEFAULT_SPEAKER_NOTES_RELPATH
    try:
        if notes_dir.is_symlink() or notes_file.is_symlink():
            return None
        if not notes_file.is_file():
            return None
        resolved = notes_file.resolve()
        if not _is_within_root(resolved, bound_abs):
            return None
        return resolved
    except OSError:
        return None


def _resolve_effective_speaker_notes(
    *,
    notes_path: Path | str | None = None,
    speaker_notes: dict[Any, Any] | None = None,
    auto_discover_root: Path | None = None,
    boundary_root: Path | None = None,
    auto_discover_notes: bool = True,
) -> tuple[dict[int, str], str | None]:
    if speaker_notes is not None:
        return _normalize_speaker_notes_map(speaker_notes), "inline"
    if notes_path is not None:
        p = Path(notes_path)
        resolved = p.resolve()
        if boundary_root is not None and not _is_within_root(resolved, boundary_root.resolve()):
            raise ValueError(f"Speaker notes file escapes allowed_root: {resolved}")
        return load_speaker_notes(resolved), str(resolved)
    if auto_discover_notes and auto_discover_root is not None:
        discovered = _discover_default_speaker_notes(auto_discover_root, boundary_root=boundary_root)
        if discovered is not None:
            try:
                return load_speaker_notes(discovered), str(discovered)
            except Exception:
                return {}, None
    return {}, None


_NOTES_MASTER_RELTYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster"


def _apply_slide_speaker_note(slide: Any, note_text: str | None) -> bool:
    """Write non-empty speaker note text to `slide.notes_slide.notes_text_frame.text`; skip when empty."""
    cleaned = _clean_speaker_note_text(note_text)
    if not cleaned:
        return False
    notes_slide = slide.notes_slide
    tf = notes_slide.notes_text_frame
    if tf is not None:
        tf.text = cleaned
        return True
    return False


def _ensure_notes_master_id_lst(prs: Any) -> str | None:
    """Ensure ppt/presentation.xml declares <p:notesMasterIdLst> in valid CT_Presentation order.

    python-pptx creates notesMaster1.xml and its relationship in presentation.xml.rels when
    writing speaker notes, but omits <p:notesMasterIdLst> from presentation.xml, causing
    Apple Keynote to ignore or drop speaker notes. When a notesMaster relationship exists,
    insert <p:notesMasterIdLst><p:notesMasterId r:id="..."/></p:notesMasterIdLst> after
    <p:sldMasterIdLst> and before <p:sldIdLst>.
    """
    notes_master_rid: str | None = None
    rels = getattr(getattr(prs, "part", None), "rels", None)
    if rels is None:
        return None
    for rel in rels.values():
        reltype = str(getattr(rel, "reltype", "") or "")
        target_ref = str(getattr(rel, "target_ref", "") or "")
        if reltype == _NOTES_MASTER_RELTYPE or (
            reltype.endswith("/notesMaster") and "notesMaster" in target_ref
        ):
            notes_master_rid = str(rel.rId)
            break
    if not notes_master_rid:
        return None

    pres_el = prs._element
    lst_tag = qn("p:notesMasterIdLst")
    item_tag = qn("p:notesMasterId")
    rid_attr = qn("r:id")

    notes_lst = pres_el.find(lst_tag)
    if notes_lst is None:
        notes_lst = etree.Element(lst_tag)
        item = etree.SubElement(notes_lst, item_tag)
        item.set(rid_attr, notes_master_rid)
    else:
        existing_items = notes_lst.findall(item_tag)
        if not any(el.get(rid_attr) == notes_master_rid for el in existing_items):
            if existing_items:
                existing_items[0].set(rid_attr, notes_master_rid)
            else:
                item = etree.SubElement(notes_lst, item_tag)
                item.set(rid_attr, notes_master_rid)
        pres_el.remove(notes_lst)

    sld_master_lst = pres_el.find(qn("p:sldMasterIdLst"))
    sld_id_lst = pres_el.find(qn("p:sldIdLst"))
    if sld_master_lst is not None:
        idx = list(pres_el).index(sld_master_lst) + 1
        pres_el.insert(idx, notes_lst)
    elif sld_id_lst is not None:
        idx = list(pres_el).index(sld_id_lst)
        pres_el.insert(idx, notes_lst)
    else:
        pres_el.insert(0, notes_lst)
    return notes_master_rid


def _resolve_deck_title(prs: Any, explicit_title: str | None = None, fallback_stem: str = "") -> str:
    """Resolve a clean presentation title from HTML <title>, slide 1 largest text, or filename stem."""
    cleaned = re.sub(r"\s+", " ", _strip_xml_control_chars(str(explicit_title or ""))).strip()
    if cleaned and cleaned.lower() not in _GENERIC_TITLES:
        return cleaned[:120]
    if len(prs.slides) > 0:
        best_pt = -1.0
        best_text = ""
        for shape in prs.slides[0].shapes:
            if not shape.has_text_frame:
                continue
            txt = re.sub(r"\s+", " ", _strip_xml_control_chars(shape.text_frame.text or "")).strip()
            if not txt:
                continue
            max_pt = 0.0
            for para in shape.text_frame.paragraphs:
                if para.font and para.font.size:
                    max_pt = max(max_pt, float(para.font.size.pt))
                for run in para.runs:
                    if run.font and run.font.size:
                        max_pt = max(max_pt, float(run.font.size.pt))
            if max_pt > best_pt:
                best_pt = max_pt
                best_text = txt
        if best_text:
            return best_text[:120]
    stem = re.sub(r"[-_]+", " ", _strip_xml_control_chars(str(fallback_stem or ""))).strip()
    return (stem or "Presentation")[:120]


def _sanitize_pptx_doc_props(
    prs: Any,
    *,
    title: str | None = None,
    canvas_w: int = int(CANVAS_W_PX),
    canvas_h: int = int(CANVAS_H_PX),
    fallback_stem: str = "",
) -> None:
    """Replace stock python-pptx docProps/core.xml and docProps/app.xml defaults with clean, accurate metadata."""
    resolved_title = _resolve_deck_title(prs, explicit_title=title, fallback_stem=fallback_stem)
    now_utc = datetime.now(timezone.utc)

    cp = prs.core_properties
    cp.title = resolved_title
    cp.author = "Oil Slide"
    cp.last_modified_by = "Oil Slide"
    cp.comments = ""
    cp.created = now_utc
    cp.modified = now_utc
    cp.revision = 1

    total_slides = len(prs.slides)
    total_paragraphs = 0
    total_words = 0
    for slide in prs.slides:
        for shape in slide.shapes:
            tfs: list[Any] = []
            if shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        tfs.append(cell.text_frame)
            elif shape.has_text_frame:
                tfs.append(shape.text_frame)
            for tf in tfs:
                for para in tf.paragraphs:
                    txt = (para.text or "").strip()
                    if txt:
                        total_paragraphs += 1
                        total_words += len(re.findall(r"[A-Za-z0-9_]+|[\u3400-\u9fff]", txt))

    ratio = float(canvas_w) / max(1.0, float(canvas_h))
    pres_fmt = "On-screen Show (16:9)" if abs(ratio - (16.0 / 9.0)) < 0.02 else "Custom"

    for part in prs.part.package.iter_parts():
        if str(getattr(part, "partname", "")).lower() != "/docprops/app.xml":
            continue
        try:
            root = etree.fromstring(part.blob)
            updates = {
                "Application": "Oil Slide",
                "PresentationFormat": pres_fmt,
                "Slides": str(total_slides),
                "Paragraphs": str(total_paragraphs),
                "Words": str(total_words),
                "TotalTime": "0",
            }
            for tag, val in updates.items():
                el = root.find(f"{{{_EP_NS}}}{tag}")
                if el is None:
                    el = etree.SubElement(root, f"{{{_EP_NS}}}{tag}")
                el.text = val
            for stale_tag in ("HeadingPairs", "TitlesOfParts"):
                stale_el = root.find(f"{{{_EP_NS}}}{stale_tag}")
                if stale_el is not None:
                    root.remove(stale_el)
            part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
        except Exception:
            pass
        break


def build_pptx_from_manifest(
    manifest: dict[str, Any],
    assets: Any,
    out_path: Path | str,
    *,
    do_audit: bool = True,
    allowed_root: Path | None = None,
    serve_root: Path | None = None,
    port: int | None = None,
    font_profile: str = "auto",
    wrap_mode: str = "reflow",
    notes_path: Path | str | None = None,
    speaker_notes: dict[Any, Any] | None = None,
    auto_discover_notes: bool = True,
) -> dict[str, Any]:
    """Build a native editable PPTX directly from a versioned slide manifest with zero Playwright/Chromium."""
    validate_slide_manifest(manifest)

    out_abs = Path(out_path).resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)

    auto_root: Path | None = None
    if isinstance(assets, (str, Path)):
        cand_dir = Path(assets)
        if cand_dir.is_dir():
            auto_root = cand_dir
    elif serve_root is not None and Path(serve_root).is_dir():
        auto_root = Path(serve_root)

    notes_map: dict[int, str] = {}
    notes_source: str | None = None
    if notes_path is None and speaker_notes is None and auto_discover_notes and auto_root is not None:
        disc_map, disc_src = _resolve_effective_speaker_notes(
            auto_discover_root=auto_root,
            boundary_root=allowed_root,
            auto_discover_notes=True,
        )
        notes_map.update(disc_map)
        notes_source = disc_src
    if manifest.get("speaker_notes") is not None:
        manifest_notes = parse_speaker_notes_json(manifest.get("speaker_notes"))
        if manifest_notes:
            notes_map.update(manifest_notes)
            notes_source = notes_source or "manifest"
    if notes_path is not None or speaker_notes is not None:
        explicit_map, explicit_src = _resolve_effective_speaker_notes(
            notes_path=notes_path,
            speaker_notes=speaker_notes,
            boundary_root=allowed_root,
            auto_discover_notes=False,
        )
        notes_map = explicit_map
        notes_source = explicit_src

    canvas = manifest["canvas"]
    canvas_w = int(round(float(canvas["width"])))
    canvas_h = int(round(float(canvas["height"])))
    slide_w_emu = round(canvas_w * EMU_PER_PX)
    slide_h_emu = round(canvas_h * EMU_PER_PX)

    prs = Presentation()
    prs.slide_width = slide_w_emu
    prs.slide_height = slide_h_emu
    sld_sz = getattr(prs._element, "sldSz", None)
    if sld_sz is not None:
        sld_sz.set("type", "screen16x9" if (canvas_w == 1920 and canvas_h == 1080) else "custom")
    blank_layout = prs.slide_layouts[6]

    per_slide_stats: list[dict[str, Any]] = []
    prev_morph_ids: set[str] = set()

    with tempfile.TemporaryDirectory(prefix="manifest2pptx-") as tmp_str:
        tmp_dir = Path(tmp_str)
        resolver = _ManifestAssetResolver(
            assets,
            tmp_dir,
            serve_root=serve_root,
            port=port,
            allowed_root=allowed_root,
        )
        for idx, slide_data in enumerate(manifest["slides"], start=1):
            s_idx = int(slide_data.get("slideIdx") or idx)
            slide_note = notes_map.get(s_idx)
            if not slide_note and notes_path is None and speaker_notes is None:
                inline_note = _clean_speaker_note_text(slide_data.get("notes"))
                if inline_note:
                    slide_note = inline_note
            stats, prev_morph_ids = _build_slide_from_extracted(
                prs,
                blank_layout,
                s_idx,
                slide_data,
                canvas_w=canvas_w,
                canvas_h=canvas_h,
                tmp_dir=tmp_dir,
                resolver=resolver,
                prev_morph_ids=prev_morph_ids,
                page=None,
                font_profile=font_profile,
                wrap_mode=wrap_mode,
                speaker_note=slide_note,
            )
            per_slide_stats.append(stats)

    _sanitize_pptx_doc_props(
        prs,
        title=str(manifest.get("title") or "").strip() or None,
        canvas_w=canvas_w,
        canvas_h=canvas_h,
        fallback_stem=out_abs.stem,
    )
    _ensure_notes_master_id_lst(prs)
    prs.save(str(out_abs))
    notes_slides = [int(st["slide"]) for st in per_slide_stats if st.get("has_notes")]
    result: dict[str, Any] = {
        "ok": True,
        "out": str(out_abs),
        "bytes": out_abs.stat().st_size,
        "canvas": {"width": canvas_w, "height": canvas_h},
        "slide_count": len(per_slide_stats),
        "compiled_slides": per_slide_stats,
        "notes_count": len(notes_slides),
        "notes_slides": notes_slides,
    }
    if notes_source:
        result["notes_source"] = notes_source
    if do_audit:
        audit = audit_compiled_pptx(
            out_abs,
            expected_slides=len(per_slide_stats),
            expected_w_emu=slide_w_emu,
            expected_h_emu=slide_h_emu,
        )
        for st in per_slide_stats:
            dropped = st.get("dropped_images") or []
            if dropped:
                srcs = [str(d.get("src") or "<empty>") for d in dropped[:4]]
                audit["issues"].append(
                    f"Slide {st['slide']}: dropped {len(dropped)} unloaded <img> element(s) during PPTX export ({srcs!r})"
                )
        if audit["issues"]:
            audit["ok"] = False
        result["audit"] = audit
        result["ok"] = bool(audit.get("ok"))
    return result


_BLOCKED_EXTERNAL_FONT_HOSTS = (
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "use.typekit.net",
    "p.typekit.net",
    "fonts.bunny.net",
    "fast.fonts.net",
    "fonts.loli.net",
    "fonts.font.im",
    "fonts.cat.net",
)


def _attach_external_font_guard(context: Any) -> None:
    """Abort slow/blocked external webfont requests during local Chromium capture."""
    def _block_ext_fonts(route: Any) -> None:
        req = route.request
        req_url = str(getattr(req, "url", "") or "").lower()
        is_local = req_url.startswith(
            ("http://127.0.0.1", "http://localhost", "data:", "blob:", "file:")
        )
        res_type = str(getattr(req, "resource_type", "") or "").lower()
        if not is_local and (
            res_type == "font"
            or any(h in req_url for h in _BLOCKED_EXTERNAL_FONT_HOSTS)
        ):
            route.abort("blockedbyclient")
            return
        route.continue_()

    try:
        context.route("**/*", _block_ext_fonts)
    except Exception:
        pass


_WAIT_FOR_SLIDE_READY_JS = """async (targetIdx) => {
    __ACTIVATE_CANVAS__
    if (document.fonts && document.fonts.ready) {
        await Promise.race([document.fonts.ready, new Promise(r => setTimeout(r, 2500))]);
    }
    const activeSlide = (__RESOLVE_SLIDE__)(targetIdx);
    const slideImgs = activeSlide ? Array.from(activeSlide.querySelectorAll('img')) : [];
    const docImgs = Array.from(document.images || []);
    const allImgs = Array.from(new Set([...slideImgs, ...docImgs]));
    await Promise.all(allImgs.map(async (img) => {
        try {
            if (img.loading === 'lazy' || img.getAttribute('loading') === 'lazy') {
                img.loading = 'eager';
                img.setAttribute('loading', 'eager');
            }
            img.decoding = 'sync';
            const rawSrc = img.getAttribute('src') || '';
            if (img.complete && img.naturalWidth === 0 && rawSrc) {
                img.src = img.currentSrc || rawSrc;
            }
            if (!img.complete || img.naturalWidth === 0) {
                await new Promise((res) => {
                    const done = () => res();
                    img.addEventListener('load', done, { once: true });
                    img.addEventListener('error', done, { once: true });
                    setTimeout(done, 6000);
                });
            }
            if (img.complete && img.naturalWidth > 0 && typeof img.decode === 'function') {
                await Promise.race([img.decode().catch(() => {}), new Promise(r => setTimeout(r, 3000))]);
            }
        } catch (_) {}
    }));
    await Promise.race([
        new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))),
        new Promise(r => setTimeout(r, 500)),
    ]);
    if (typeof document.getAnimations === 'function') {
        for (const anim of document.getAnimations()) {
            try { anim.finish(); } catch (_) {}
        }
    }
}""".replace("__RESOLVE_SLIDE__", _RESOLVE_SLIDE_JS).replace(
    "__ACTIVATE_CANVAS__", getattr(_load_runtime_utils(), "ACTIVATE_CANVAS_JS", "")
)


def extract_manifest_from_html(
    html_path: Path,
    *,
    allowed_root: Path | None = None,
    block_external_network: bool = False,
    ratio: str | None = None,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, Any]:
    """Extract a versioned slide manifest from an HTML deck using headless Chromium."""
    from playwright.sync_api import sync_playwright

    html_abs = html_path.resolve()
    if not html_abs.is_file():
        raise FileNotFoundError(f"HTML file not found: {html_abs}")

    serve_root, rel_url = _infer_serve_root(html_abs)
    boundary_root = allowed_root.resolve() if allowed_root is not None else serve_root.resolve()
    if not _is_within_root(html_abs, boundary_root):
        raise ValueError(f"HTML file escapes allowed_root: {html_abs}")
    if not _is_within_root(serve_root, boundary_root):
        serve_root = boundary_root
        rel_url = html_abs.relative_to(serve_root).as_posix()

    canvas_w, canvas_h = _detect_html_canvas_size(html_abs, width=width, height=height, ratio=ratio)
    server, port = _start_static_server(serve_root)
    slides_out: list[dict[str, Any]] = []

    try:
        with sync_playwright() as p:
            disable_sandbox = (os.environ.get("OIL_CHROMIUM_NO_SANDBOX") or "").strip().lower() == "true"
            chrome_args = ["--disable-gpu-sandbox", "--disable-dev-shm-usage", "--headless=new", "--hide-scrollbars"]
            browser = _launch_chromium(
                p,
                headless=True,
                chromium_sandbox=not disable_sandbox,
                args=chrome_args,
                executable_path=None,
                discover_system=True,
            )
            context_kwargs: dict[str, Any] = {
                "viewport": {"width": canvas_w, "height": canvas_h},
                "device_scale_factor": 2,
                "reduced_motion": "reduce",
            }
            if block_external_network:
                context_kwargs["service_workers"] = "block"
            context = browser.new_context(**context_kwargs)
            if block_external_network:
                local_origin = f"http://127.0.0.1:{port}/"

                def _restrict_route(route: Any) -> None:
                    req_url = str(route.request.url or "")
                    if (
                        req_url.startswith(local_origin)
                        or req_url.startswith("data:")
                        or req_url.startswith("blob:")
                    ):
                        route.continue_()
                    else:
                        route.abort()

                context.route("**/*", _restrict_route)
                if hasattr(context, "route_web_socket"):
                    context.route_web_socket("**/*", lambda ws: ws.close())
            else:
                _attach_external_font_guard(context)
            page = context.new_page()

            base_url = f"http://127.0.0.1:{port}/{rel_url}"
            page.goto(f"{base_url}?slide=1", wait_until="domcontentloaded", timeout=20000)
            doc_title = (page.title() or "").strip()
            slide_count = int(
                page.evaluate(
                    """() => {
                        const byData = document.querySelectorAll('.slide[data-slide], section[data-slide]');
                        if (byData.length > 0) return byData.length;
                        const byClass = document.querySelectorAll('section.slide, .slide');
                        return byClass.length || 1;
                    }"""
                )
            )

            for s_idx in range(1, slide_count + 1):
                if s_idx > 1:
                    page.goto(f"{base_url}?slide={s_idx}", wait_until="domcontentloaded", timeout=20000)
                page.evaluate(_WAIT_FOR_SLIDE_READY_JS, s_idx)
                page.wait_for_timeout(150)
                extracted = page.evaluate(_get_extract_slide_dom_js(), [s_idx, canvas_w, canvas_h])
                slides_out.append(extracted)

            context.close()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()

    manifest_out: dict[str, Any] = {
        "manifest_version": MANIFEST_VERSION,
        "canvas": {"width": canvas_w, "height": canvas_h},
        "slides": slides_out,
    }
    if doc_title:
        manifest_out["title"] = doc_title
    return manifest_out


def compile_html_to_pptx(
    html_path: Path,
    out_path: Path,
    *,
    do_audit: bool = True,
    allowed_root: Path | None = None,
    block_external_network: bool = False,
    ratio: str | None = None,
    width: int | None = None,
    height: int | None = None,
    font_profile: str = "auto",
    wrap_mode: str = "reflow",
    notes_path: Path | str | None = None,
    speaker_notes: dict[Any, Any] | None = None,
    auto_discover_notes: bool = True,
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    html_abs = html_path.resolve()
    if not html_abs.is_file():
        raise FileNotFoundError(f"HTML file not found: {html_abs}")

    out_abs = out_path.resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)
    serve_root, rel_url = _infer_serve_root(html_abs)
    boundary_root = allowed_root.resolve() if allowed_root is not None else serve_root.resolve()
    if not _is_within_root(html_abs, boundary_root):
        raise ValueError(f"HTML file escapes allowed_root: {html_abs}")
    if not _is_within_root(serve_root, boundary_root):
        serve_root = boundary_root
        rel_url = html_abs.relative_to(serve_root).as_posix()

    notes_map, notes_source = _resolve_effective_speaker_notes(
        notes_path=notes_path,
        speaker_notes=speaker_notes,
        auto_discover_root=serve_root,
        boundary_root=boundary_root if allowed_root is not None else None,
        auto_discover_notes=auto_discover_notes,
    )

    canvas_w, canvas_h = _detect_html_canvas_size(html_abs, width=width, height=height, ratio=ratio)
    slide_w_emu = round(canvas_w * EMU_PER_PX)
    slide_h_emu = round(canvas_h * EMU_PER_PX)

    prs = Presentation()
    prs.slide_width = slide_w_emu
    prs.slide_height = slide_h_emu
    sld_sz = getattr(prs._element, "sldSz", None)
    if sld_sz is not None:
        sld_sz.set("type", "screen16x9" if (canvas_w == 1920 and canvas_h == 1080) else "custom")
    blank_layout = prs.slide_layouts[6]

    server, port = _start_static_server(serve_root)
    per_slide_stats: list[dict[str, Any]] = []

    try:
        with tempfile.TemporaryDirectory(prefix="html2pptx-") as tmp_str:
            tmp_dir = Path(tmp_str)
            resolver = _ManifestAssetResolver(
                None,
                tmp_dir,
                serve_root=serve_root,
                port=port,
                allowed_root=boundary_root,
            )
            with sync_playwright() as p:
                disable_sandbox = (os.environ.get("OIL_CHROMIUM_NO_SANDBOX") or "").strip().lower() == "true"
                chrome_args = ["--disable-gpu-sandbox", "--disable-dev-shm-usage", "--headless=new", "--hide-scrollbars"]
                browser = _launch_chromium(
                    p,
                    headless=True,
                    chromium_sandbox=not disable_sandbox,
                    args=chrome_args,
                    executable_path=None,
                    discover_system=True,
                )
                context_kwargs: dict[str, Any] = {
                    "viewport": {"width": canvas_w, "height": canvas_h},
                    "device_scale_factor": 2,
                    "reduced_motion": "reduce",
                }
                if block_external_network:
                    context_kwargs["service_workers"] = "block"
                context = browser.new_context(**context_kwargs)
                if block_external_network:
                    local_origin = f"http://127.0.0.1:{port}/"

                    def _restrict_route(route: Any) -> None:
                        req_url = str(route.request.url or "")
                        if (
                            req_url.startswith(local_origin)
                            or req_url.startswith("data:")
                            or req_url.startswith("blob:")
                        ):
                            route.continue_()
                        else:
                            route.abort()

                    context.route("**/*", _restrict_route)
                    if hasattr(context, "route_web_socket"):
                        context.route_web_socket("**/*", lambda ws: ws.close())
                else:
                    _attach_external_font_guard(context)
                page = context.new_page()

                base_url = f"http://127.0.0.1:{port}/{rel_url}"
                page.goto(f"{base_url}?slide=1", wait_until="domcontentloaded", timeout=20000)
                doc_title = (page.title() or "").strip()
                slide_count = int(
                    page.evaluate(
                        """() => {
                            const byData = document.querySelectorAll('.slide[data-slide], section[data-slide]');
                            if (byData.length > 0) return byData.length;
                            const byClass = document.querySelectorAll('section.slide, .slide');
                            return byClass.length || 1;
                        }"""
                    )
                )

                prev_morph_ids: set[str] = set()
                hires_context: Any = None
                hires_page: Any = None

                try:
                    for s_idx in range(1, slide_count + 1):
                        if s_idx > 1:
                            page.goto(f"{base_url}?slide={s_idx}", wait_until="domcontentloaded", timeout=20000)
                        page.evaluate(_WAIT_FOR_SLIDE_READY_JS, s_idx)
                        page.wait_for_timeout(150)

                        extracted = page.evaluate(_get_extract_slide_dom_js(), [s_idx, canvas_w, canvas_h])
                        slide_has_svg_img = any(
                            isinstance(it, dict)
                            and it.get("kind") == "img"
                            and bool(it.get("isSvg"))
                            and bool(it.get("captureId"))
                            for it in (extracted.get("items") or [])
                        )
                        active_svg_page: Any = None
                        if slide_has_svg_img:
                            if hires_context is None:
                                hires_context_kwargs = dict(context_kwargs)
                                hires_context_kwargs["device_scale_factor"] = 3
                                hires_context = browser.new_context(**hires_context_kwargs)
                                if block_external_network:
                                    hires_context.route("**/*", _restrict_route)
                                    if hasattr(hires_context, "route_web_socket"):
                                        hires_context.route_web_socket("**/*", lambda ws: ws.close())
                                else:
                                    _attach_external_font_guard(hires_context)
                                hires_page = hires_context.new_page()
                            hires_page.goto(f"{base_url}?slide={s_idx}", wait_until="domcontentloaded", timeout=20000)
                            hires_page.evaluate(_WAIT_FOR_SLIDE_READY_JS, s_idx)
                            hires_page.wait_for_timeout(150)
                            hires_page.evaluate(_get_extract_slide_dom_js(), [s_idx, canvas_w, canvas_h])
                            active_svg_page = hires_page
                        stats, prev_morph_ids = _build_slide_from_extracted(
                            prs,
                            blank_layout,
                            s_idx,
                            extracted,
                            canvas_w=canvas_w,
                            canvas_h=canvas_h,
                            tmp_dir=tmp_dir,
                            resolver=resolver,
                            prev_morph_ids=prev_morph_ids,
                            page=page,
                            svg_page=active_svg_page,
                            font_profile=font_profile,
                            wrap_mode=wrap_mode,
                            speaker_note=notes_map.get(s_idx),
                        )
                        per_slide_stats.append(stats)
                finally:
                    if hires_context is not None:
                        try:
                            hires_context.close()
                        except Exception:
                            pass
                    try:
                        context.close()
                    except Exception:
                        pass
                    try:
                        browser.close()
                    except Exception:
                        pass
    finally:
        server.shutdown()
        server.server_close()

    _sanitize_pptx_doc_props(
        prs,
        title=doc_title or None,
        canvas_w=canvas_w,
        canvas_h=canvas_h,
        fallback_stem=out_abs.stem,
    )
    _ensure_notes_master_id_lst(prs)
    prs.save(str(out_abs))
    notes_slides = [int(st["slide"]) for st in per_slide_stats if st.get("has_notes")]
    result: dict[str, Any] = {
        "ok": True,
        "html": str(html_abs),
        "out": str(out_abs),
        "bytes": out_abs.stat().st_size,
        "canvas": {"width": canvas_w, "height": canvas_h},
        "slide_count": len(per_slide_stats),
        "compiled_slides": per_slide_stats,
        "notes_count": len(notes_slides),
        "notes_slides": notes_slides,
    }
    if notes_source:
        result["notes_source"] = notes_source
    if do_audit:
        audit = audit_compiled_pptx(
            out_abs,
            expected_slides=len(per_slide_stats),
            expected_w_emu=slide_w_emu,
            expected_h_emu=slide_h_emu,
        )
        for st in per_slide_stats:
            dropped = st.get("dropped_images") or []
            if dropped:
                srcs = [str(d.get("src") or "<empty>") for d in dropped[:4]]
                audit["issues"].append(
                    f"Slide {st['slide']}: dropped {len(dropped)} unloaded <img> element(s) during PPTX export ({srcs!r})"
                )
        if audit["issues"]:
            audit["ok"] = False
        result["audit"] = audit
        result["ok"] = bool(audit.get("ok"))
    return result


def main() -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Compile any HTML slide deck (16:9, 3:4, 9:16, 1:1) or pre-extracted slide manifest to natively editable PPTX."
    )
    parser.add_argument("--html", type=Path, default=None, help="Path to multi-slide web/index.html")
    parser.add_argument(
        "--from-manifest",
        dest="from_manifest",
        type=Path,
        default=None,
        help="Path to pre-extracted slide manifest JSON (builds PPTX without launching a browser)",
    )
    parser.add_argument(
        "--assets-dir",
        dest="assets_dir",
        type=Path,
        default=None,
        help="Optional root directory for resolving relative asset paths when using --from-manifest",
    )
    parser.add_argument("--out", type=Path, required=True, help="Output .pptx file path")
    parser.add_argument(
        "--ratio",
        "--aspect-ratio",
        dest="ratio",
        type=str,
        default=None,
        help="Optional canvas aspect ratio override (16:9, 3:4, 9:16, 1:1)",
    )
    parser.add_argument("--width", type=int, default=None, help="Optional canvas width override (px)")
    parser.add_argument("--height", type=int, default=None, help="Optional canvas height override (px)")
    parser.add_argument(
        "--font-profile",
        dest="font_profile",
        choices=("auto", "windows", "macos", "cross-platform"),
        default="auto",
        help="Target font mapping profile (default: auto)",
    )
    parser.add_argument(
        "--wrap-mode",
        dest="wrap_mode",
        choices=("reflow", "exact"),
        default="reflow",
        help="Text wrapping mode: reflow merges soft-wrapped lines into editable paragraphs; exact keeps 1 paragraph per visual line (default: reflow)",
    )
    parser.add_argument(
        "--notes",
        dest="notes",
        type=Path,
        default=None,
        help="Optional path to speaker notes Markdown (.md) or JSON (.json); auto-discovers notes/speaker-notes.md when omitted",
    )
    parser.add_argument(
        "--no-auto-notes",
        dest="no_auto_notes",
        action="store_true",
        help="Disable automatic discovery of notes/speaker-notes.md",
    )
    parser.add_argument("--audit", action="store_true", help="Re-open saved PPTX and audit shapes/text boxes")
    parser.add_argument("--json", action="store_true", help="Print JSON summary to stdout")
    args = parser.parse_args()
    if args.html:
        from _slide_transaction import recover_web
        recover_web(args.html)

    if args.from_manifest is None and args.html is None:
        parser.error("one of the arguments --html or --from-manifest is required")

    if args.from_manifest is not None:
        manifest_path = args.from_manifest.resolve()
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Manifest file not found: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if args.assets_dir is not None:
            assets_root = args.assets_dir.resolve()
        elif args.html is not None and args.html.resolve().is_file():
            assets_root, _ = _infer_serve_root(args.html.resolve())
        elif isinstance(manifest.get("assets_dir"), str) and manifest["assets_dir"].strip():
            assets_root = Path(manifest["assets_dir"]).resolve()
        else:
            parent = manifest_path.parent
            if parent.name in ("web", "dist", "verify") and parent.parent != parent:
                assets_root = parent.parent
            else:
                assets_root = parent
        res = build_pptx_from_manifest(
            manifest,
            assets_root,
            args.out,
            do_audit=args.audit or True,
            font_profile=args.font_profile,
            wrap_mode=args.wrap_mode,
            notes_path=args.notes,
            auto_discover_notes=not args.no_auto_notes,
        )
    else:
        res = compile_html_to_pptx(
            args.html,
            args.out,
            do_audit=args.audit or True,
            ratio=args.ratio,
            width=args.width,
            height=args.height,
            font_profile=args.font_profile,
            wrap_mode=args.wrap_mode,
            notes_path=args.notes,
            auto_discover_notes=not args.no_auto_notes,
        )

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"html_to_pptx: ok={res['ok']} slides={res['slide_count']} out={res['out']} ({res['bytes']} bytes)")
        if not res["ok"]:
            for iss in (res.get("audit") or {}).get("issues", []):
                print(f"  ISSUE: {iss}", file=sys.stderr)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
