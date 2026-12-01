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
from pathlib import Path
from typing import Any

from lxml import etree
from PIL import Image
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


def find_chrome_binary() -> str | None:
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


def _start_static_server(root: Path) -> tuple[socketserver.TCPServer, int]:
    handler = functools.partial(_QuietHandler, directory=str(root))
    server = socketserver.TCPServer(("127.0.0.1", 0), handler)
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


PPTX_SAFE_FORMATS = {"PNG", "JPEG", "GIF", "BMP", "TIFF"}


def _ensure_pptx_safe_image(path: Path, tmp_dir: Path | None = None) -> Path:
    """Guarantee an image file is in a format python-pptx supports natively (never WEBP/AVIF/MPO).

    Inspects actual image bytes via Pillow (even if a WEBP file is disguised with a .png extension).
    Converts unsupported formats to a cached crisp PNG in tmp_dir while preserving RGBA alpha.
    """
    src_abs = path.resolve()
    with Image.open(src_abs) as im:
        fmt = (im.format or "").upper()
        if fmt in PPTX_SAFE_FORMATS:
            return src_abs
        has_alpha = (
            "A" in im.getbands()
            or im.mode in ("RGBA", "LA", "PA")
            or "transparency" in im.info
        )
        converted = im.convert("RGBA" if has_alpha else "RGB")
        target_dir = tmp_dir if tmp_dir is not None else Path(tempfile.gettempdir())
        target_dir.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha1(f"{src_abs}:{src_abs.stat().st_mtime_ns}:{src_abs.stat().st_size}".encode("utf-8")).hexdigest()[:16]
        safe_png = target_dir / f"safe-{key}.png"
        if not safe_png.is_file():
            converted.save(safe_png, format="PNG", optimize=True)
        return safe_png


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
        has_alpha = "A" in cropped.getbands() or "transparency" in cropped.info
        key = hashlib.sha1(f"cover:{int(canvas_w)}x{int(canvas_h)}:{safe_path}:{w}x{h}".encode("utf-8")).hexdigest()[:16]
        out_png = tmp_dir / f"bg-{int(canvas_w)}x{int(canvas_h)}-{key}.png"
        if not out_png.is_file():
            cropped.convert("RGBA" if has_alpha else "RGB").save(out_png, format="PNG", optimize=True)
        return out_png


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
) -> Any:
    min_side = max(1.0, min(w, h))
    aspect = (w / h) if h > 0 else 1.0
    is_oval = (radius_px >= (min_side / 2.0) - 1.2) and (0.85 <= aspect <= 1.18)
    is_rounded = (not is_oval) and (radius_px >= 1.5)

    if is_oval:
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


def map_fonts(font_family_css: str, font_weight: int) -> tuple[str, str, bool]:
    """Map CSS fontFamily + numeric fontWeight to cross-platform (latin_typeface, ea_typeface, bold)."""
    ff = (font_family_css or "").lower()
    bold = font_weight >= 600

    # Check monospace first
    if any(tok in ff for tok in ("menlo", "sf mono", "jetbrains mono", "fira code", "consolas", "ui-monospace", "monospace")):
        return "Menlo", "Microsoft YaHei", bold

    # Check serif (ignore generic 'sans-serif' when checking for 'serif')
    ff_no_sans = ff.replace("sans-serif", "")
    if any(tok in ff_no_sans for tok in ("songti", "stsong", "georgia", "serif", "times", "simsun", "mincho")):
        ea = "STSongti-SC-Black" if font_weight >= 800 else "Songti SC"
        return "Georgia", ea, bold

    # Sans-serif: use cross-platform heavy faces so macOS, Windows, and Linux LibreOffice
    # preserve real 900/Black Latin strokes and crisp CJK bold weight without falling back to thin SimSun.
    if font_weight >= 800:
        return "Arial Black", "Microsoft YaHei", True
    if font_weight >= 600:
        return "Helvetica Neue", "Microsoft YaHei", True
    return "Helvetica Neue", "Microsoft YaHei", False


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


def add_native_textbox(slide: Any, tb: dict[str, Any], *, canvas_w: float = CANVAS_W_PX) -> Any:
    """Emit a native editable textbox from extracted exact visual lines & inline runs."""
    lines = tb.get("lines") or []
    if not lines:
        return None

    align_str = (tb.get("align") or "left").lower()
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

    # Safe width padding so Keynote/PowerPoint/LibreOffice font metric differences
    # (especially wider 'Arial Black' advance widths for >=800 runs) NEVER cause unintended wraps.
    pad_w = max(14.0, max_fs * 0.28)
    if has_heavy_run:
        pad_w = max(pad_w, raw_w * 0.12 + max_fs * 0.28)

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

    if has_heavy_run:
        max_canvas_w = max(1.0, float(canvas_w))
        if pp_align == PP_ALIGN.RIGHT:
            anchor_right = min(max_x, max_canvas_w)
            if box_x < 0.0:
                box_x = 0.0
                box_w = max(1.0, anchor_right)
            elif box_x + box_w > max_canvas_w:
                box_w = min(box_w, max_canvas_w)
                box_x = max(0.0, max_canvas_w - box_w)
        elif pp_align == PP_ALIGN.CENTER:
            if box_x < 0.0 or box_x + box_w > max_canvas_w:
                if 0.0 < center_x < max_canvas_w:
                    half_w = min(box_w * 0.5, center_x, max_canvas_w - center_x)
                    if half_w * 2.0 >= raw_w:
                        box_w = max(1.0, half_w * 2.0)
                        box_x = center_x - half_w
                    else:
                        box_w = min(box_w, max_canvas_w)
                        box_x = max(0.0, min(center_x - box_w * 0.5, max_canvas_w - box_w))
                else:
                    box_w = min(box_w, max_canvas_w)
                    box_x = max(0.0, min(box_x, max_canvas_w - box_w))
        else:
            if box_x < 0.0:
                box_x = 0.0
            if box_x + box_w > max_canvas_w:
                box_w = max(1.0, max_canvas_w - box_x)

    # Vertical geometry: use exact visual top & height
    min_y = min(line_tops)
    max_y = max(line_bottoms)
    box_h = max(max_y - min_y + max(6.0, max_fs * 0.15), max_fs * 1.15)

    # Calculate per-line vertical step for multi-line blocks
    line_steps: list[float] = []
    for idx in range(len(lines) - 1):
        step = float(lines[idx + 1]["y"]) - float(lines[idx]["y"])
        if step > 1.0:
            line_steps.append(step)

    # Calibrate Keynote first-line vertical baseline against Chromium Range.getClientRects():
    # - Single-line large display glyphs use Keynote default leading and sit slightly low -> lift ~4%.
    # - Multi-line blocks with tight fixed line_spacing (step < line0_h) lose top half-leading on line 0
    #   in Keynote and shift upward -> compensate downward proportionally to (line0_h - step0).
    y_nudge = 0.0
    if max_fs >= 64.0:
        y_nudge = -max_fs * 0.04
    if len(lines) > 1 and line_steps:
        line0_h = float(lines[0]["h"])
        step0 = line_steps[0]
        if line0_h > step0:
            y_nudge += min(max_fs * 0.22, (line0_h - step0) * 0.45)

    box = slide.shapes.add_textbox(
        px_emu(box_x),
        px_emu(min_y + y_nudge),
        max(1, px_emu(box_w)),
        max(1, px_emu(box_h)),
    )
    tf = box.text_frame
    tf.clear()
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.word_wrap = False
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.vertical_anchor = MSO_ANCHOR.TOP

    for l_idx, ln in enumerate(lines):
        p = tf.paragraphs[0] if l_idx == 0 else tf.add_paragraph()
        p.alignment = pp_align
        p.space_before = Pt(0)
        p.space_after = Pt(0)
        if len(lines) > 1 and line_steps:
            # Apply exact Chromium inter-line step; avoid huge top shift on line 0 by using
            # step as space_after / line_spacing carefully: Keynote applies fixed line_spacing
            # evenly across lines; using exact avg_step works well when line_step ~ 1.15..1.55 * fs.
            step_px = line_steps[min(l_idx, len(line_steps) - 1)]
            p.line_spacing = Pt(max(4.0, step_px * PT_PER_PX))

        for run_data in ln.get("runs") or []:
            txt = run_data.get("text", "")
            if not txt:
                continue
            run = p.add_run()
            run.text = txt
            fs_px = float(run_data.get("fontSize", 24.0))
            fw = int(run_data.get("fontWeight", 400))
            latin, ea, is_bold = map_fonts(run_data.get("fontFamily", ""), fw)
            run.font.name = latin
            _set_run_fonts(run, latin, ea)
            run.font.size = px_pt(fs_px)
            run.font.bold = is_bold
            run.font.italic = str(run_data.get("fontStyle", "normal")).lower() in ("italic", "oblique")

            parsed = parse_css_color(run_data.get("color"))
            eff_alpha = float(run_data.get("opacity", 1.0))
            if parsed:
                rgb, col_a = parsed
                run.font.color.rgb = rgb
                final_a = col_a * eff_alpha
                if final_a < 0.999:
                    _attach_alpha(run._r.get_or_add_rPr(), final_a)

            ls_px = float(run_data.get("letterSpacingPx", 0.0))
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


EXTRACT_SLIDE_DOM_JS_PATH = resolve_extract_slide_dom_js_path()
EXTRACT_SLIDE_DOM_JS = EXTRACT_SLIDE_DOM_JS_PATH.read_text(encoding="utf-8")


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

    if uniform_border:
        w0, c0, a0, s0 = parsed_edges["top"]
        add_native_shape(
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
        )
        return

    # Otherwise emit fill shape first (if any), then crisp individual edge bars or dashed lines
    if fill_rgba:
        add_native_shape(
            slide,
            x,
            y,
            w,
            h,
            fill_rgba=fill_rgba,
            border_rgba=None,
            border_width_px=0.0,
            radius_px=radius_px,
        )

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


def _emit_table_item(slide: Any, item: dict[str, Any]) -> Any:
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
            latin_tf, ea_tf, is_bold = map_fonts(str(cell_data.get("fontFamily") or ""), font_weight)
            color_parsed = parse_css_color(cell_data.get("color"))
            ls_px = float(cell_data.get("letterSpacingPx") or 0.0)

            lines = text_val.splitlines() or [""]
            for l_idx, line_txt in enumerate(lines):
                p = tf.paragraphs[0] if l_idx == 0 else tf.add_paragraph()
                p.alignment = p_align
                p.space_before = Pt(0)
                p.space_after = Pt(0)
                run = p.add_run()
                run.text = line_txt
                run.font.size = Pt(max(6.0, font_size * PT_PER_PX))
                run.font.bold = is_bold
                run.font.italic = str(cell_data.get("fontStyle") or "") in ("italic", "oblique")
                run.font.name = latin_tf
                _set_run_fonts(run, latin_tf, ea_tf)
                _set_run_letter_spacing_px(run, ls_px)
                if color_parsed:
                    run.font.color.rgb = color_parsed[0]
                    alpha_val = color_parsed[1] * eff_op
                    if alpha_val < 0.995:
                        r_pr = run._r.get_or_add_rPr()
                        sf = r_pr.find(qn("a:solidFill"))
                        if sf is not None:
                            _attach_alpha(sf, alpha_val)
            c_cursor += c_span

    return tbl_shape


def _capture_element_png(page: Any, slide_idx: int, capture_id: str, out_png: Path, hide_children: bool = False) -> bool:
    sel = f'[data-h2p-id="{capture_id}"]'
    loc = page.locator(sel).first
    if loc.count() == 0:
        return False
    # Isolate ONLY the target element (hide active slide + all siblings so overlapping z-layers never bleed into capture)
    page.evaluate(
        """([idx, sel, hideChildren]) => {
            const sl = document.querySelector(`.slide[data-slide="${idx}"]`) ||
                       document.querySelector(`[data-slide="${idx}"]`) ||
                       document.querySelector('.slide.is-active, .slide.active') ||
                       document.body;
            const el = document.querySelector(sel);
            if (!el) return;
            window.__h2pIso = {
                sl,
                slVis: sl.style.visibility,
                bodyBg: document.body.style.background,
                htmlBg: document.documentElement.style.background,
                el,
                elVis: el.style.visibility,
                elColor: el.style.color,
                hiddenChildren: [],
            };
            document.documentElement.style.background = 'transparent';
            document.body.style.background = 'transparent';
            sl.style.visibility = 'hidden';
            el.style.visibility = 'visible';
            if (hideChildren) {
                for (const ch of Array.from(el.children)) {
                    window.__h2pIso.hiddenChildren.push([ch, ch.style.visibility]);
                    ch.style.visibility = 'hidden';
                }
                el.style.color = 'transparent';
            }
        }""",
        [slide_idx, sel, hide_children],
    )
    try:
        loc.screenshot(path=str(out_png), omit_background=True, animations="disabled", timeout=15000)
        ok = out_png.is_file() and out_png.stat().st_size > 0
    except Exception:
        ok = False
    finally:
        page.evaluate(
            """() => {
                const st = window.__h2pIso;
                if (!st) return;
                for (const [ch, prev] of st.hiddenChildren) {
                    ch.style.visibility = prev;
                }
                st.el.style.color = st.elColor || '';
                st.el.style.visibility = st.elVis || '';
                st.sl.style.visibility = st.slVis || '';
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
            const sl = document.querySelector(`.slide[data-slide="${idx}"]`) ||
                       document.querySelector(`[data-slide="${idx}"]`) ||
                       document.querySelector('.slide.is-active, .slide.active');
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
        }""",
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
        f'<p:to><p:strVal val="vis"/></p:to>'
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
                f'<p:cBhvr additive="base"><p:cTn id="{id_move}" dur="{dur}" decel="80000" fill="hold"/>'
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
                f'<p:cBhvr additive="base"><p:cTn id="{id_move}" dur="{dur}" decel="80000" fill="hold"/>'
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
            f'<p:stCondLst><p:cond delay="0"/></p:stCondLst>'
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
                delay = int(delay_val) if delay_val is not None else (idx * max(40, stagger_ms // 2))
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

    bld_xml = "".join(f'<p:bldP spid="{int(e["spid"])}" grpId="0"/>' for e in dedup)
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
        f"<p:bldLst>{bld_xml}</p:bldLst>"
        f"</p:timing>"
    )
    _insert_slide_motion_node(slide, parse_xml(timing_xml), "timing")
    return len(dedup)


def _add_picture_fit(
    slide: Any,
    img_path: Path,
    x: float,
    y: float,
    w: float,
    h: float,
    tmp_dir: Path | None = None,
) -> None:
    if not img_path.is_file() or w <= 0.2 or h <= 0.2:
        return
    safe_path = _ensure_pptx_safe_image(img_path, tmp_dir)
    slide.shapes.add_picture(str(safe_path), px_emu(x), px_emu(y), width=max(1, px_emu(w)), height=max(1, px_emu(h)))


def audit_compiled_pptx(
    pptx_path: Path,
    expected_slides: int | None = None,
    expected_w_emu: int | None = None,
    expected_h_emu: int | None = None,
) -> dict[str, Any]:
    if not pptx_path.is_file():
        return {"ok": False, "issues": [f"Missing PPTX file: {pptx_path}"]}
    prs = Presentation(str(pptx_path))
    issues: list[str] = []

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

        for shape in slide.shapes:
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

        if (text_boxes_count + table_text_cells) < 2:
            issues.append(f"Slide {idx}: only {text_boxes_count} editable text boxes and {table_text_cells} table cells (expected >= 2)")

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
        bld_nodes = sld_el.findall(f".//{{{_NS_P}}}bldLst/{{{_NS_P}}}bldP")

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
                "animated_shapes_count": len(bld_nodes),
                "fonts": sorted(fonts),
                "sample_texts": samples,
            }
        )

    return {
        "ok": len(issues) == 0,
        "pptx_path": str(pptx_path),
        "emu_dimensions": [int(prs.slide_width), int(prs.slide_height)],
        "dimensions_in": [round(prs.slide_width.inches, 4), round(prs.slide_height.inches, 4)],
        "slide_count": len(prs.slides),
        "issues": issues,
        "slides": slides_info,
    }


def _is_finite_num(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    return math.isfinite(float(val))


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
            requests_out.append(
                {
                    "captureId": str(cid),
                    "kind": "transformed_visual",
                    "slideIdx": slide_idx,
                    "rect": item.get("rect"),
                    "hideChildren": bool(item.get("hideChildren")),
                }
            )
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
                    requests_out.append(
                        {
                            "captureId": str(cid),
                            "kind": "slide_bg_with_bottom_img" if has_bg_pic else "img",
                            "slideIdx": slide_idx,
                            "rect": r,
                            "hideChildren": False,
                        }
                    )
                has_bg_pic = True
            else:
                if item.get("needsCapture") and cid:
                    requests_out.append(
                        {
                            "captureId": str(cid),
                            "kind": "img",
                            "slideIdx": slide_idx,
                            "rect": r,
                            "hideChildren": False,
                        }
                    )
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

            if kind == "text":
                lines = item.get("lines")
                if not isinstance(lines, list) or len(lines) == 0:
                    raise ValueError(f"Slide #{idx} text item #{item_idx} must have non-empty 'lines'")
                for ln in lines:
                    if not isinstance(ln, dict):
                        raise ValueError(f"Slide #{idx} text line must be an object")
                    for coord in ("x", "y", "w", "h"):
                        if not _is_finite_num(ln.get(coord)):
                            raise ValueError(f"Slide #{idx} text line missing finite '{coord}'")
                    lx, ly, lw, lh = float(ln["x"]), float(ln["y"]), float(ln["w"]), float(ln["h"])
                    if lw <= 0 or lh <= 0:
                        raise ValueError(f"Slide #{idx} text line has non-positive size: {lw}x{lh}")
                    if check_sanity and (
                        lx + lw <= 0
                        or lx >= canvas_w
                        or ly + lh <= 0
                        or ly >= canvas_h
                        or lx < -canvas_w * 0.5
                        or ly < -canvas_h * 0.5
                        or lx + lw > canvas_w * 1.5
                        or ly + lh > canvas_h * 1.5
                    ):
                        raise ValueError(
                            f"Sanity check failed on slide #{idx}: text line box ({lx},{ly},{lw},{lh}) outside canvas {canvas_w}x{canvas_h}"
                        )
                    runs = ln.get("runs")
                    if not isinstance(runs, list) or len(runs) == 0:
                        raise ValueError(f"Slide #{idx} text line must have non-empty 'runs'")
                    if any(isinstance(r, dict) and str(r.get("text") or "").strip() for r in runs):
                        text_item_count += 1
            else:
                if kind == "table":
                    text_item_count += 1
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
                        const sl = document.querySelector(`.slide[data-slide="${idx}"]`) ||
                                   document.querySelector(`[data-slide="${idx}"]`) ||
                                   document.querySelector('.slide.is-active, .slide.active');
                        if (!sl) return;
                        sl.__h2pBgHidden = [];
                        for (const ch of Array.from(sl.children)) {
                            sl.__h2pBgHidden.push([ch, ch.style.visibility]);
                            ch.style.visibility = 'hidden';
                        }
                    }""",
                    s_idx,
                )
                try:
                    page.screenshot(path=str(cand_bg), full_page=False, animations="disabled", timeout=15000)
                finally:
                    page.evaluate(
                        """(idx) => {
                            const sl = document.querySelector(`.slide[data-slide="${idx}"]`) ||
                                       document.querySelector(`[data-slide="${idx}"]`) ||
                                       document.querySelector('.slide.is-active, .slide.active');
                            if (!sl) return;
                            for (const [ch, prev] of (sl.__h2pBgHidden || [])) {
                                ch.style.visibility = prev;
                            }
                            delete sl.__h2pBgHidden;
                        }""",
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
    motion_preset = str(extracted.get("motionPreset") or "refined").strip().lower()
    if motion_preset not in _MOTION_DEFAULTS:
        motion_preset = "refined"
    preset_cfg = _MOTION_DEFAULTS[motion_preset]

    curr_morph_ids: set[str] = set()
    used_morph_names: set[str] = set()
    morph_kind_counts: dict[tuple[str, str], int] = {}
    raw_anim_entries: list[dict[str, Any]] = []
    anim_seq = 0

    def _register_item_motion(item_obj: dict[str, Any], created_shapes: list[Any]) -> None:
        nonlocal anim_seq
        if not created_shapes:
            return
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
            if _emit_table_item(slide, item) is not None:
                counts["table"] += 1
                fg_emitted += 1
        elif kind == "transformed_visual":
            r = item["rect"]
            cid = str(item.get("captureId") or "")
            out_png = resolver.resolve_capture(cid)
            if out_png is None and page is not None and cid:
                cand_png = tmp_dir / f"{cid}.png"
                if _capture_element_png(page, s_idx, cid, cand_png, hide_children=bool(item.get("hideChildren"))):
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
                    _add_picture_fit(slide, local_p, x, y, w, h, tmp_dir=tmp_dir)
                    counts["img"] += 1
                    fg_emitted += 1
                    _register_item_motion(item, list(slide.shapes)[before_n:])
                    continue
            cid = str(item.get("captureId") or "")
            if cid:
                out_png = resolver.resolve_capture(cid)
                if out_png is None and page is not None:
                    cand_png = tmp_dir / f"{cid}.png"
                    if _capture_element_png(page, s_idx, cid, cand_png, hide_children=False):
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
        elif kind == "text":
            add_native_textbox(slide, item, canvas_w=float(canvas_w))
            counts["text"] += 1
            fg_emitted += 1

        created_now = list(slide.shapes)[before_n:]
        _register_item_motion(item, created_now)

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

    stats = {
        "slide": s_idx,
        "emitted": counts,
        "transition": applied_transition,
        "morph_matched": sorted(matched_morph_ids),
        "animated_shapes": animated_count,
    }
    return stats, curr_morph_ids


def build_pptx_from_manifest(
    manifest: dict[str, Any],
    assets: Any,
    out_path: Path | str,
    *,
    do_audit: bool = True,
    allowed_root: Path | None = None,
    serve_root: Path | None = None,
    port: int | None = None,
) -> dict[str, Any]:
    """Build a native editable PPTX directly from a versioned slide manifest with zero Playwright/Chromium."""
    validate_slide_manifest(manifest)

    out_abs = Path(out_path).resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)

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
            )
            per_slide_stats.append(stats)

    prs.save(str(out_abs))
    result: dict[str, Any] = {
        "ok": True,
        "out": str(out_abs),
        "bytes": out_abs.stat().st_size,
        "canvas": {"width": canvas_w, "height": canvas_h},
        "slide_count": len(per_slide_stats),
        "compiled_slides": per_slide_stats,
    }
    if do_audit:
        audit = audit_compiled_pptx(
            out_abs,
            expected_slides=len(per_slide_stats),
            expected_w_emu=slide_w_emu,
            expected_h_emu=slide_h_emu,
        )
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
    chrome_bin = find_chrome_binary()

    canvas_w, canvas_h = _detect_html_canvas_size(html_abs, width=width, height=height, ratio=ratio)
    server, port = _start_static_server(serve_root)
    slides_out: list[dict[str, Any]] = []

    try:
        with sync_playwright() as p:
            disable_sandbox = (os.environ.get("OIL_CHROMIUM_NO_SANDBOX") or "").strip().lower() == "true"
            chrome_args = ["--disable-gpu-sandbox", "--disable-dev-shm-usage", "--headless=new", "--hide-scrollbars"]
            launch_kwargs: dict[str, Any] = {
                "headless": True,
                "chromium_sandbox": not disable_sandbox,
                "args": chrome_args,
            }
            if chrome_bin:
                launch_kwargs["executable_path"] = chrome_bin
            browser = p.chromium.launch(**launch_kwargs)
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
                page.evaluate(
                    """async () => {
                        if (document.fonts && document.fonts.ready) {
                            await Promise.race([document.fonts.ready, new Promise(r => setTimeout(r, 2500))]);
                        }
                        const imgs = Array.from(document.images || []);
                        await Promise.all(imgs.map(img => {
                            if (img.complete) return Promise.resolve();
                            return new Promise(res => {
                                const done = () => res();
                                img.addEventListener('load', done, { once: true });
                                img.addEventListener('error', done, { once: true });
                                setTimeout(done, 4000);
                            });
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
                    }"""
                )
                page.wait_for_timeout(150)
                extracted = page.evaluate(EXTRACT_SLIDE_DOM_JS, [s_idx, canvas_w, canvas_h])
                slides_out.append(extracted)

            context.close()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()

    return {
        "manifest_version": MANIFEST_VERSION,
        "canvas": {"width": canvas_w, "height": canvas_h},
        "slides": slides_out,
    }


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
    chrome_bin = find_chrome_binary()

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
                launch_kwargs: dict[str, Any] = {
                    "headless": True,
                    "chromium_sandbox": not disable_sandbox,
                    "args": chrome_args,
                }
                if chrome_bin:
                    launch_kwargs["executable_path"] = chrome_bin
                browser = p.chromium.launch(**launch_kwargs)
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

                for s_idx in range(1, slide_count + 1):
                    if s_idx > 1:
                        page.goto(f"{base_url}?slide={s_idx}", wait_until="domcontentloaded", timeout=20000)
                    page.evaluate(
                        """async () => {
                            if (document.fonts && document.fonts.ready) {
                                await Promise.race([document.fonts.ready, new Promise(r => setTimeout(r, 2500))]);
                            }
                            const imgs = Array.from(document.images || []);
                            await Promise.all(imgs.map(img => {
                                if (img.complete) return Promise.resolve();
                                return new Promise(res => {
                                    const done = () => res();
                                    img.addEventListener('load', done, { once: true });
                                    img.addEventListener('error', done, { once: true });
                                    setTimeout(done, 4000);
                                });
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
                        }"""
                    )
                    page.wait_for_timeout(150)

                    extracted = page.evaluate(EXTRACT_SLIDE_DOM_JS, [s_idx, canvas_w, canvas_h])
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
                    )
                    per_slide_stats.append(stats)

                context.close()
                browser.close()
    finally:
        server.shutdown()
        server.server_close()

    prs.save(str(out_abs))
    result: dict[str, Any] = {
        "ok": True,
        "html": str(html_abs),
        "out": str(out_abs),
        "bytes": out_abs.stat().st_size,
        "canvas": {"width": canvas_w, "height": canvas_h},
        "slide_count": len(per_slide_stats),
        "compiled_slides": per_slide_stats,
    }
    if do_audit:
        audit = audit_compiled_pptx(
            out_abs,
            expected_slides=len(per_slide_stats),
            expected_w_emu=slide_w_emu,
            expected_h_emu=slide_h_emu,
        )
        result["audit"] = audit
        result["ok"] = bool(audit.get("ok"))
    return result


def main() -> int:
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
    parser.add_argument("--audit", action="store_true", help="Re-open saved PPTX and audit shapes/text boxes")
    parser.add_argument("--json", action="store_true", help="Print JSON summary to stdout")
    args = parser.parse_args()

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
        )
    else:
        res = compile_html_to_pptx(
            args.html,
            args.out,
            do_audit=args.audit or True,
            ratio=args.ratio,
            width=args.width,
            height=args.height,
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
