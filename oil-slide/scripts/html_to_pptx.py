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
    """Map CSS fontFamily + numeric fontWeight to (latin_typeface, ea_typeface, bold)."""
    ff = (font_family_css or "").lower()
    bold = font_weight >= 600

    # Check monospace first
    if any(tok in ff for tok in ("menlo", "sf mono", "jetbrains mono", "fira code", "consolas", "ui-monospace", "monospace")):
        return "Menlo", "PingFang SC", bold

    # Check serif (ignore generic 'sans-serif' when checking for 'serif')
    ff_no_sans = ff.replace("sans-serif", "")
    if any(tok in ff_no_sans for tok in ("songti", "stsong", "georgia", "serif", "times", "simsun", "mincho")):
        ea = "STSongti-SC-Black" if font_weight >= 800 else "Songti SC"
        return "Georgia", ea, bold

    # Default: modern sans (Helvetica Neue harmonizes with PingFang / Hiragino without bloated Avenir Heavy strokes)
    ea = "Hiragino Sans GB" if font_weight >= 600 else "PingFang SC"
    latin = "Helvetica Neue"
    return latin, ea, bold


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


def add_native_textbox(slide: Any, tb: dict[str, Any]) -> Any:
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
    # Safe width padding so Keynote/PowerPoint font metric differences NEVER cause unintended wraps
    pad_w = max(14.0, max_fs * 0.28)

    line_lefts = [float(ln["x"]) for ln in lines]
    line_rights = [float(ln["x"]) + float(ln["w"]) for ln in lines]
    line_tops = [float(ln["y"]) for ln in lines]
    line_bottoms = [float(ln["y"]) + float(ln["h"]) for ln in lines]

    min_x = min(line_lefts)
    max_x = max(line_rights)
    raw_w = max(1.0, max_x - min_x)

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
# Browser DOM Extraction Script
# ---------------------------------------------------------------------------

EXTRACT_SLIDE_DOM_JS = r"""(arg) => {
  const slideIdx = Array.isArray(arg) ? arg[0] : arg;
  const stage =
    document.querySelector('.deck-stage') ||
    document.querySelector('[data-stage]') ||
    document.querySelector('#deck-stage') ||
    document.querySelector('.stage') ||
    document.body;

  const slide =
    document.querySelector(`.slide[data-slide="${slideIdx}"]`) ||
    document.querySelector(`[data-slide="${slideIdx}"]`) ||
    document.querySelector('.slide.is-active, .slide.active') ||
    stage;

  const stageRect = slide.getBoundingClientRect();
  const canvasW = (Array.isArray(arg) && arg[1] > 0) ? Number(arg[1]) : (slide.offsetWidth || stage.offsetWidth || 1920.0);
  const canvasH = (Array.isArray(arg) && arg[2] > 0) ? Number(arg[2]) : (slide.offsetHeight || stage.offsetHeight || 1080.0);
  const scaleX = stageRect.width > 0 ? (canvasW / stageRect.width) : 1.0;
  const scaleY = stageRect.height > 0 ? (canvasH / stageRect.height) : 1.0;

  const toStageRect = (r) => ({
    x: (r.left - stageRect.left) * scaleX,
    y: (r.top - stageRect.top) * scaleY,
    w: r.width * scaleX,
    h: r.height * scaleY,
  });

  const isVisibleRect = (r) => {
    if (r.w <= 0.25 || r.h <= 0.25) return false;
    // Allow elements bleeding off-edge as long as they intersect [0..canvasW, 0..canvasH]
    if (r.x + r.w <= 0.5 || r.x >= canvasW - 0.5 || r.y + r.h <= 0.5 || r.y >= canvasH - 0.5) return false;
    return true;
  };

  const parseAlpha = (col) => {
    if (!col || col === 'transparent') return 0;
    const m = col.match(/rgba?\(\s*[\d.]+\s*[,\s]\s*[\d.]+\s*[,\s]\s*[\d.]+\s*(?:[,/]\s*([\d.]+%?)\s*)?\)/i);
    if (!m) return 1;
    if (m[1] === undefined) return 1;
    if (m[1].endsWith('%')) return parseFloat(m[1]) / 100.0;
    return parseFloat(m[1]);
  };

  const parseRadiusPx = (cs, w, h) => {
    const vals = [
      cs.borderTopLeftRadius,
      cs.borderTopRightRadius,
      cs.borderBottomRightRadius,
      cs.borderBottomLeftRadius,
    ].map(v => {
      if (!v) return 0;
      const token = v.split(/\s+/)[0];
      if (token.endsWith('%')) {
        return (parseFloat(token) / 100.0) * Math.min(w, h);
      }
      return parseFloat(token) || 0;
    });
    return Math.max(...vals);
  };

  const isControlOrIgnored = (el) => {
    if (!el || el.nodeType !== 1) return true;
    const tag = el.tagName.toUpperCase();
    if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT' || tag === 'LINK' || tag === 'META') return true;
    if (el.classList && (el.classList.contains('deck-controls') || el.classList.contains('controls'))) return true;
    if (el.hasAttribute('data-export-ignore')) return true;
    return false;
  };

  // Compute CSS stacking path for true paint ordering
  const getStackingPath = (el) => {
    const chain = [];
    let cur = el;
    while (cur && cur !== slide && cur !== document.documentElement) {
      const cs = getComputedStyle(cur);
      const pos = cs.position;
      const zi = cs.zIndex;
      if (pos !== 'static' && zi !== 'auto') {
        const z = parseInt(zi, 10);
        if (!Number.isNaN(z)) chain.push(z);
      }
      cur = cur.parentElement;
    }
    chain.reverse();
    return chain.length ? chain : [0];
  };

  const getEffectiveOpacity = (el) => {
    let op = 1.0;
    let cur = el;
    while (cur && cur !== slide.parentElement) {
      const cs = getComputedStyle(cur);
      op *= parseFloat(cs.opacity || '1');
      if (cur === slide) break;
      cur = cur.parentElement;
    }
    return op;
  };

  const isHiddenTree = (el) => {
    let cur = el;
    while (cur && cur !== slide.parentElement) {
      const cs = getComputedStyle(cur);
      if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') <= 0.01) {
        return true;
      }
      if (cur === slide) break;
      cur = cur.parentElement;
    }
    return false;
  };

  const slideCs = getComputedStyle(slide);
  const bodyCs = getComputedStyle(document.body);
  const slideBgColor = parseAlpha(slideCs.backgroundColor) > 0.01
    ? slideCs.backgroundColor
    : (parseAlpha(bodyCs.backgroundColor) > 0.01 ? bodyCs.backgroundColor : 'rgb(255, 255, 255)');
  const slideBgImageCss = (slideCs.backgroundImage && slideCs.backgroundImage !== 'none') ? slideCs.backgroundImage : '';
  const slideHasBgImage = Boolean(slideBgImageCss);

  const motionPreset = ((document.body.getAttribute('data-motion') || 'none').trim().toLowerCase());
  const slideTransition = ((slide.getAttribute('data-transition') || 'auto').trim().toLowerCase());
  const rawSlideTransDur = parseInt(slide.getAttribute('data-transition-dur') || '', 10);
  const slideTransitionDur = Number.isFinite(rawSlideTransDur) ? Math.max(150, Math.min(2000, rawSlideTransDur)) : null;

  const getMotionMeta = (el) => {
    if (!el || el.nodeType !== 1) return null;
    let morphId = '';
    let morphOwn = false;
    let anim = '';
    let animOrder = null;
    let animDelay = null;
    let animDur = null;
    let animTrigger = 'auto';
    let isHeader = false;
    let cur = el;
    while (cur && cur !== slide) {
      const tag = (cur.tagName || '').toUpperCase();
      if (tag === 'HEADER' || (cur.classList && cur.classList.contains('slide-header'))) {
        isHeader = true;
      }
      if (!morphId && cur.hasAttribute && cur.hasAttribute('data-morph-id')) {
        const mid = (cur.getAttribute('data-morph-id') || '').trim();
        if (mid) {
          morphId = mid;
          morphOwn = (cur === el);
        }
      }
      if (!anim && cur.hasAttribute && cur.hasAttribute('data-anim')) {
        const a = (cur.getAttribute('data-anim') || '').trim().toLowerCase();
        if (a) {
          anim = a;
          const ord = parseInt(cur.getAttribute('data-anim-order') || '', 10);
          if (Number.isFinite(ord)) animOrder = Math.max(1, ord);
          const dly = parseInt(cur.getAttribute('data-anim-delay') || '', 10);
          if (Number.isFinite(dly)) animDelay = Math.max(0, dly);
          const dur = parseInt(cur.getAttribute('data-anim-dur') || '', 10);
          if (Number.isFinite(dur)) animDur = Math.max(120, Math.min(1800, dur));
          const trig = (cur.getAttribute('data-anim-trigger') || 'auto').trim().toLowerCase();
          if (trig === 'click') animTrigger = 'click';
        }
      }
      cur = cur.parentElement;
    }
    if (!morphId && !anim && !isHeader) return null;
    return { morphId, morphOwn, anim, animOrder, animDelay, animDur, animTrigger, isHeader };
  };

  const parseTransformInfo = (cs) => {
    const t = cs.transform;
    if (!t || t === 'none') {
      return { rotationDeg: 0, hasSkew: false, hasTransform: false };
    }
    let a = 1, b = 0, c = 0, d = 1;
    const m2 = t.match(/^matrix\(([^)]+)\)$/);
    if (m2) {
      const p = m2[1].split(',').map(Number);
      if (p.length === 6 && p.every(Number.isFinite)) {
        [a, b, c, d] = p;
      }
    } else {
      const m3 = t.match(/^matrix3d\(([^)]+)\)$/);
      if (m3) {
        const p = m3[1].split(',').map(Number);
        if (p.length === 16 && p.every(Number.isFinite)) {
          a = p[0]; b = p[1]; c = p[4]; d = p[5];
        }
      }
    }
    const rotationDeg = Math.atan2(b, a) * (180.0 / Math.PI);
    const dot = Math.abs(a * c + b * d);
    const len1 = Math.hypot(a, b);
    const len2 = Math.hypot(c, d);
    const normDot = (len1 > 1e-6 && len2 > 1e-6) ? (dot / (len1 * len2)) : dot;
    const hasSkew = (dot > 0.02) || (normDot > 0.02);
    const hasTransform = (Math.abs(rotationDeg) > 0.5) || hasSkew;
    return { rotationDeg, hasSkew, hasTransform };
  };

  // Assign deterministic capture IDs for elements that need Playwright screenshot capture
  let captureCounter = 0;
  const tagForCapture = (el) => {
    const id = `h2p-${slideIdx}-${++captureCounter}`;
    el.setAttribute('data-h2p-id', id);
    return id;
  };

  const items = [];
  let domOrder = 0;

  const isClippedByAncestor = (el, r) => {
    let cur = el.parentElement;
    while (cur && cur !== slide) {
      const cs = getComputedStyle(cur);
      if (cs.overflow === 'hidden' || cs.overflowX === 'hidden' || cs.overflowY === 'hidden' || cs.overflow === 'clip') {
        const pr = toStageRect(cur.getBoundingClientRect());
        if (r.x < pr.x - 1 || r.y < pr.y - 1 || r.x + r.w > pr.x + pr.w + 1 || r.y + r.h > pr.y + pr.h + 1) {
          return true;
        }
        if (parseRadiusPx(cs, pr.w, pr.h) >= 2.0) {
          // Rounded parent with overflow:hidden may clip image corners
          if (Math.abs(r.x - pr.x) < 4 || Math.abs(r.y - pr.y) < 4 || Math.abs((r.x + r.w) - (pr.x + pr.w)) < 4 || Math.abs((r.y + r.h) - (pr.y + pr.h)) < 4) {
            return true;
          }
        }
      }
      cur = cur.parentElement;
    }
    return false;
  };

  // Walk elements for shapes, images, svgs, gradients, pseudo-elements
  const walkElements = (root) => {
    const children = Array.from(root.children || []);
    for (const el of children) {
      if (isControlOrIgnored(el)) continue;
      const cs = getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden') continue;
      const effOpacity = getEffectiveOpacity(el);
      if (effOpacity <= 0.01) continue;

      const tag = el.tagName.toUpperCase();
      const rawRect = el.getBoundingClientRect();
      const r = toStageRect(rawRect);
      const stackPath = getStackingPath(el);
      const motion = getMotionMeta(el);

      if (tag === 'SVG') {
        if (isVisibleRect(r)) {
          const cid = tagForCapture(el);
          items.push({
            kind: 'svg',
            captureId: cid,
            rect: r,
            stackPath,
            domOrder: ++domOrder,
            motion,
          });
        }
        // Do not descend into SVG internals
        continue;
      }

      if (tag === 'TABLE' && isVisibleRect(r)) {
        const hasNestedMedia = Boolean(el.querySelector('table, svg, img, canvas'));
        const rowEls = Array.from(el.rows || []).filter((tr) => {
          const trcs = getComputedStyle(tr);
          const trr = toStageRect(tr.getBoundingClientRect());
          return trcs.display !== 'none' && trcs.visibility !== 'hidden' && trr.h > 1;
        });
        if (!hasNestedMedia && rowEls.length >= 2) {
          const gridRows = [];
          let maxCols = 0;
          for (const tr of rowEls) {
            const trr = toStageRect(tr.getBoundingClientRect());
            const trcs = getComputedStyle(tr);
            const trBgAlpha = parseAlpha(trcs.backgroundColor) * effOpacity;
            const cells = [];
            let colSum = 0;
            for (const td of Array.from(tr.cells || [])) {
              const tdcs = getComputedStyle(td);
              if (tdcs.display === 'none' || tdcs.visibility === 'hidden') continue;
              const tdr = toStageRect(td.getBoundingClientRect());
              const cSpan = Math.max(1, parseInt(td.getAttribute('colspan') || '1', 10) || 1);
              const rSpan = Math.max(1, parseInt(td.getAttribute('rowspan') || '1', 10) || 1);
              colSum += cSpan;
              const tdEffOp = getEffectiveOpacity(td);
              const tdBgAlpha = parseAlpha(tdcs.backgroundColor) * tdEffOp;
              const useBgColor = tdBgAlpha > 0.01 ? tdcs.backgroundColor : (trBgAlpha > 0.01 ? trcs.backgroundColor : '');
              const useBgAlpha = tdBgAlpha > 0.01 ? tdBgAlpha : trBgAlpha;
              let fw = parseInt(tdcs.fontWeight, 10);
              if (Number.isNaN(fw)) fw = tdcs.fontWeight === 'bold' ? 700 : 400;
              let align = (tdcs.textAlign || 'left').toLowerCase();
              if (align === 'start') align = 'left';
              if (align === 'end') align = 'right';
              cells.push({
                text: (td.innerText || '').trim(),
                isHeader: td.tagName.toUpperCase() === 'TH',
                colSpan: cSpan,
                rowSpan: rSpan,
                rect: tdr,
                backgroundColor: useBgColor,
                bgAlpha: useBgAlpha,
                color: tdcs.color,
                opacity: tdEffOp,
                fontFamily: tdcs.fontFamily,
                fontSize: parseFloat(tdcs.fontSize) || 18,
                fontWeight: fw,
                fontStyle: tdcs.fontStyle,
                letterSpacingPx: tdcs.letterSpacing === 'normal' ? 0.0 : (parseFloat(tdcs.letterSpacing) || 0.0),
                textAlign: align,
                verticalAlign: (tdcs.verticalAlign || 'middle').toLowerCase(),
                padTop: parseFloat(tdcs.paddingTop) || 0,
                padRight: parseFloat(tdcs.paddingRight) || 0,
                padBottom: parseFloat(tdcs.paddingBottom) || 0,
                padLeft: parseFloat(tdcs.paddingLeft) || 0,
                borders: {
                  top: [tdcs.borderTopStyle !== 'none' ? (parseFloat(tdcs.borderTopWidth) || 0) : 0, tdcs.borderTopColor, tdcs.borderTopStyle],
                  right: [tdcs.borderRightStyle !== 'none' ? (parseFloat(tdcs.borderRightWidth) || 0) : 0, tdcs.borderRightColor, tdcs.borderRightStyle],
                  bottom: [tdcs.borderBottomStyle !== 'none' ? (parseFloat(tdcs.borderBottomWidth) || 0) : 0, tdcs.borderBottomColor, tdcs.borderBottomStyle],
                  left: [tdcs.borderLeftStyle !== 'none' ? (parseFloat(tdcs.borderLeftWidth) || 0) : 0, tdcs.borderLeftColor, tdcs.borderLeftStyle],
                },
              });
            }
            if (cells.length > 0) {
              maxCols = Math.max(maxCols, colSum);
              gridRows.push({ heightPx: trr.h, cells });
            }
          }
          if (gridRows.length >= 2 && maxCols >= 2) {
            el.setAttribute('data-h2p-native-table', '1');
            items.push({
              kind: 'table',
              rect: r,
              nRows: gridRows.length,
              nCols: maxCols,
              rows: gridRows,
              stackPath,
              domOrder: ++domOrder,
              motion,
            });
            continue;
          }
        }
      }

      if (tag === 'IMG') {
        if (isVisibleRect(r) && el.complete && el.naturalWidth > 0) {
          const tf = parseTransformInfo(cs);
          const radiusPx = parseRadiusPx(cs, r.w, r.h);
          const natRatio = el.naturalWidth / Math.max(1, el.naturalHeight);
          const boxRatio = r.w / Math.max(1, r.h);
          const ratioMismatch = Math.abs(natRatio - boxRatio) / Math.max(natRatio, boxRatio) > 0.025;
          const hasFilter = cs.filter && cs.filter !== 'none';
          const hasClip = (cs.clipPath && cs.clipPath !== 'none') || isClippedByAncestor(el, r);
          const needsCapture = (
            tf.hasTransform ||
            radiusPx >= 1.5 ||
            ratioMismatch ||
            hasFilter ||
            hasClip ||
            effOpacity < 0.99 ||
            cs.objectFit === 'cover' && ratioMismatch ||
            (r.x < -1 || r.y < -1 || r.x + r.w > canvasW + 1 || r.y + r.h > canvasH + 1)
          );
          const isFullBleedImg = (
            r.x <= 2 && r.y <= 2 && r.w >= canvasW - 4 && r.h >= canvasH - 4
          );
          const cid = (needsCapture || isFullBleedImg) ? tagForCapture(el) : null;
          items.push({
            kind: 'img',
            captureId: cid,
            src: el.currentSrc || el.getAttribute('src') || '',
            naturalWidth: el.naturalWidth,
            naturalHeight: el.naturalHeight,
            opacity: effOpacity,
            rect: r,
            needsCapture,
            stackPath,
            domOrder: ++domOrder,
            motion,
          });
        }
        continue;
      }

      // Check visual box: background-image, background-color, borders, and CSS transforms
      if (isVisibleRect(r)) {
        const tf = parseTransformInfo(cs);
        const bgAlpha = parseAlpha(cs.backgroundColor) * effOpacity;
        const hasBgImage = Boolean(cs.backgroundImage && cs.backgroundImage !== 'none');
        const bt = cs.borderTopStyle !== 'none' ? (parseFloat(cs.borderTopWidth) || 0) : 0;
        const br = cs.borderRightStyle !== 'none' ? (parseFloat(cs.borderRightWidth) || 0) : 0;
        const bb = cs.borderBottomStyle !== 'none' ? (parseFloat(cs.borderBottomWidth) || 0) : 0;
        const bl = cs.borderLeftStyle !== 'none' ? (parseFloat(cs.borderLeftWidth) || 0) : 0;
        const btc = cs.borderTopColor;
        const brc = cs.borderRightColor;
        const bbc = cs.borderBottomColor;
        const blc = cs.borderLeftColor;
        const hasAnyBorder = (
          (bt > 0.1 && parseAlpha(btc) * effOpacity > 0.01) ||
          (br > 0.1 && parseAlpha(brc) * effOpacity > 0.01) ||
          (bb > 0.1 && parseAlpha(bbc) * effOpacity > 0.01) ||
          (bl > 0.1 && parseAlpha(blc) * effOpacity > 0.01)
        );
        const radiusPx = parseRadiusPx(cs, r.w, r.h);
        const hasInnerText = (el.textContent || '').trim().length > 0;

        // Dense pure-decorative non-text visual clusters (e.g. waveforms, equalizers, dot grids, sparkline strips):
        // collapse >= 6 visual-only leaf children into 1 crisp 2x transparent PNG instead of 40+ tiny shapes/PNGs.
        if (!hasInnerText && el.children.length >= 6 && r.w < canvasW * (1600 / 1920) && r.h < canvasH * (900 / 1080) && !el.querySelector('img')) {
          const leaves = Array.from(el.querySelectorAll('*')).filter((d) => d.children.length === 0);
          let styledLeaves = 0;
          for (const lf of leaves) {
            const lcs = getComputedStyle(lf);
            if (lcs.display === 'none' || lcs.visibility === 'hidden') continue;
            const lBg = parseAlpha(lcs.backgroundColor) > 0.01 || (lcs.backgroundImage && lcs.backgroundImage !== 'none');
            const lBorder = (
              (lcs.borderTopStyle !== 'none' && (parseFloat(lcs.borderTopWidth) || 0) > 0.1) ||
              (lcs.borderLeftStyle !== 'none' && (parseFloat(lcs.borderLeftWidth) || 0) > 0.1)
            );
            if (lBg || lBorder || lf.tagName.toUpperCase() === 'SVG') styledLeaves++;
          }
          if (styledLeaves >= 6) {
            const cid = tagForCapture(el);
            items.push({
              kind: 'transformed_visual',
              captureId: cid,
              rect: r,
              rotationDeg: tf.rotationDeg,
              hasSkew: tf.hasSkew,
              hideChildren: false,
              stackPath,
              domOrder: ++domOrder,
              motion,
            });
            continue;
          }
        }

        // Pure-CSS leaf icons drawn with ::before/::after borders, gradients, transforms, or glyph content
        // (e.g. CSS mic/camera/arrow/crosshair icons): capture whole leaf as 1 crisp 2x transparent PNG.
        if (!hasInnerText && el.children.length === 0 && r.w <= 160 && r.h <= 160) {
          let hasRichPseudo = false;
          for (const pseudo of ['::before', '::after']) {
            const pcs = getComputedStyle(el, pseudo);
            const content = pcs.content;
            if (!content || content === 'none' || content === 'normal') continue;
            const pOp = effOpacity * parseFloat(pcs.opacity || '1');
            if (pOp <= 0.01) continue;
            const pHasTextGlyph = content !== '""' && content !== "''" && content.replace(/^["']|["']$/g, '').trim().length > 0;
            const pHasBgImg = Boolean(pcs.backgroundImage && pcs.backgroundImage !== 'none');
            const pHasBorder = (
              (pcs.borderTopStyle !== 'none' && (parseFloat(pcs.borderTopWidth) || 0) > 0.1 && parseAlpha(pcs.borderTopColor) * pOp > 0.01) ||
              (pcs.borderRightStyle !== 'none' && (parseFloat(pcs.borderRightWidth) || 0) > 0.1 && parseAlpha(pcs.borderRightColor) * pOp > 0.01) ||
              (pcs.borderBottomStyle !== 'none' && (parseFloat(pcs.borderBottomWidth) || 0) > 0.1 && parseAlpha(pcs.borderBottomColor) * pOp > 0.01) ||
              (pcs.borderLeftStyle !== 'none' && (parseFloat(pcs.borderLeftWidth) || 0) > 0.1 && parseAlpha(pcs.borderLeftColor) * pOp > 0.01)
            );
            const pHasTransform = Boolean(pcs.transform && pcs.transform !== 'none');
            if (pHasTextGlyph || pHasBgImg || pHasBorder || pHasTransform) {
              hasRichPseudo = true;
              break;
            }
          }
          if (hasRichPseudo) {
            const cid = tagForCapture(el);
            items.push({
              kind: 'transformed_visual',
              captureId: cid,
              rect: r,
              rotationDeg: tf.rotationDeg,
              hasSkew: tf.hasSkew,
              hideChildren: false,
              stackPath,
              domOrder: ++domOrder,
              motion,
            });
            continue;
          }
        }

        if (tf.hasTransform && (hasBgImage || bgAlpha > 0.01 || hasAnyBorder)) {
          const cid = tagForCapture(el);
          items.push({
            kind: 'transformed_visual',
            captureId: cid,
            rect: r,
            rotationDeg: tf.rotationDeg,
            hasSkew: tf.hasSkew,
            hideChildren: hasInnerText,
            stackPath,
            domOrder: ++domOrder,
            motion,
          });
          // Visual-only decorative transformed element (no inner text) is captured completely as 2x transparent PNG
          if (!hasInnerText) {
            continue;
          }
        } else if (hasBgImage) {
          const isThinLine = Math.min(r.w, r.h) <= 4.5;
          if (isThinLine) {
            // Extract first color in gradient for crisp native thin rule
            const cm = cs.backgroundImage.match(/rgba?\([^)]+\)|#[0-9a-fA-F]{3,8}/);
            items.push({
              kind: 'box',
              rect: r,
              backgroundColor: cm ? cm[0] : cs.backgroundColor,
              bgAlpha: cm ? parseAlpha(cm[0]) * effOpacity : bgAlpha,
              opacity: effOpacity,
              radiusPx,
              borders: { top: [0, ''], right: [0, ''], bottom: [0, ''], left: [0, ''] },
              stackPath,
              domOrder: ++domOrder,
              motion,
            });
          } else {
            const cid = tagForCapture(el);
            items.push({
              kind: 'gradient_box',
              captureId: cid,
              rect: r,
              hasChildren: el.childNodes.length > 0,
              stackPath,
              domOrder: ++domOrder,
              motion,
            });
          }
        } else if (bgAlpha > 0.01 || hasAnyBorder) {
          items.push({
            kind: 'box',
            rect: r,
            backgroundColor: cs.backgroundColor,
            bgAlpha,
            opacity: effOpacity,
            radiusPx,
            borders: {
              top: [bt, btc],
              right: [br, brc],
              bottom: [bb, bbc],
              left: [bl, blc],
            },
            borderStyles: {
              top: cs.borderTopStyle || 'solid',
              right: cs.borderRightStyle || 'solid',
              bottom: cs.borderBottomStyle || 'solid',
              left: cs.borderLeftStyle || 'solid',
            },
            stackPath,
            domOrder: ++domOrder,
            motion,
          });
        }

        // Check ::before and ::after decorative bars/dots
        for (const pseudo of ['::before', '::after']) {
          const pcs = getComputedStyle(el, pseudo);
          const content = pcs.content;
          if (!content || content === 'none' || content === 'normal') continue;
          const pBgAlpha = parseAlpha(pcs.backgroundColor) * effOpacity * parseFloat(pcs.opacity || '1');
          const pw = parseFloat(pcs.width) || 0;
          const ph = parseFloat(pcs.height) || 0;
          if (pBgAlpha > 0.01 && pw > 0.2 && ph > 0.2) {
            // Compute pseudo box position relative to el
            let px = r.x;
            let py = r.y;
            const leftVal = pcs.left;
            const topVal = pcs.top;
            if (leftVal && leftVal !== 'auto') px = r.x + (parseFloat(leftVal) || 0) * scaleX;
            if (topVal && topVal !== 'auto') py = r.y + (parseFloat(topVal) || 0) * scaleY;
            // Handle common translateX(-50%) / translateY(-50%) centering
            if (pcs.transform && pcs.transform !== 'none') {
              const m = pcs.transform.match(/matrix\(([^)]+)\)/);
              if (m) {
                const parts = m[1].split(',').map(Number);
                if (parts.length === 6) {
                  px += (parts[4] || 0) * scaleX;
                  py += (parts[5] || 0) * scaleY;
                }
              }
            }
            const pr = { x: px, y: py, w: pw * scaleX, h: ph * scaleY };
            if (isVisibleRect(pr)) {
              items.push({
                kind: 'box',
                rect: pr,
                backgroundColor: pcs.backgroundColor,
                bgAlpha: pBgAlpha,
                opacity: effOpacity * parseFloat(pcs.opacity || '1'),
                radiusPx: parseRadiusPx(pcs, pr.w, pr.h),
                borders: { top: [0, ''], right: [0, ''], bottom: [0, ''], left: [0, ''] },
                stackPath,
                domOrder: ++domOrder,
              });
            }
          }
        }
      }

      walkElements(el);
    }
  };

  walkElements(slide);

  // Extract native editable text via TreeWalker(SHOW_TEXT) + Range.getClientRects()
  const isBlockDisplay = (disp) => (
    disp === 'block' || disp === 'flex' || disp === 'inline-flex' ||
    disp === 'grid' || disp === 'inline-grid' || disp === 'table-cell' ||
    disp === 'list-item' || disp === 'flow-root'
  );

  const getBlockContainer = (el) => {
    let cur = el;
    while (cur && cur !== slide) {
      const cs = getComputedStyle(cur);
      if (isBlockDisplay(cs.display)) return cur;
      cur = cur.parentElement;
    }
    return el;
  };

  const applyTextTransform = (txt, transform) => {
    if (transform === 'uppercase') return txt.toUpperCase();
    if (transform === 'lowercase') return txt.toLowerCase();
    return txt;
  };

  const blockGroups = new Map();
  let blockSeq = 0;

  const walker = document.createTreeWalker(slide, NodeFilter.SHOW_TEXT);
  let textNode;
  while ((textNode = walker.nextNode())) {
    const parentEl = textNode.parentElement;
    if (!parentEl || isControlOrIgnored(parentEl)) continue;
    if (parentEl.closest('svg')) continue;
    if (parentEl.closest('table[data-h2p-native-table="1"]')) continue;
    if (isHiddenTree(parentEl)) continue;

    const pcs = getComputedStyle(parentEl);
    const rawVal = textNode.nodeValue || '';
    const isPre = pcs.whiteSpace === 'pre' || pcs.whiteSpace === 'pre-wrap' || pcs.whiteSpace === 'pre-line';
    if (!isPre && !rawVal.trim()) continue;
    if (isPre && rawVal.length === 0) continue;

    const blockEl = getBlockContainer(parentEl);
    if (!blockGroups.has(blockEl)) {
      const bcs = getComputedStyle(blockEl);
      let align = (bcs.textAlign || 'left').toLowerCase();
      if (align === 'start') align = 'left';
      if (align === 'end') align = 'right';
      // Check flex centering when textAlign is start/left inside centered flex pill/button
      if ((bcs.display === 'flex' || bcs.display === 'inline-flex') && bcs.justifyContent === 'center' && blockEl.children.length === 0) {
        align = 'center';
      }
      blockGroups.set(blockEl, {
        blockEl,
        align,
        stackPath: getStackingPath(blockEl),
        domOrder: 100000 + (++blockSeq),
        motion: getMotionMeta(blockEl),
        charItems: [],
      });
    }
    const group = blockGroups.get(blockEl);

    const fontSize = parseFloat(pcs.fontSize) || 24.0;
    let fontWeight = parseInt(pcs.fontWeight, 10);
    if (Number.isNaN(fontWeight)) {
      fontWeight = pcs.fontWeight === 'bold' ? 700 : 400;
    }
    const lsPx = pcs.letterSpacing === 'normal' ? 0.0 : (parseFloat(pcs.letterSpacing) || 0.0);
    const styleKey = JSON.stringify([
      pcs.fontFamily,
      Math.round(fontSize * 10) / 10,
      fontWeight,
      pcs.fontStyle,
      pcs.color,
      Math.round(getEffectiveOpacity(parentEl) * 100) / 100,
      Math.round(lsPx * 10) / 10,
    ]);
    const styleObj = {
      fontFamily: pcs.fontFamily,
      fontSize,
      fontWeight,
      fontStyle: pcs.fontStyle,
      color: pcs.color,
      opacity: getEffectiveOpacity(parentEl),
      letterSpacingPx: lsPx,
      styleKey,
    };

    // Measure every character's rendered client rect so we split exact visual lines!
    const range = document.createRange();
    const len = rawVal.length;
    for (let i = 0; i < len; i++) {
      const ch = rawVal[i];
      if (!isPre && (ch === '\n' || ch === '\r' || ch === '\t')) {
        // Collapsible whitespace in HTML becomes single space if it occupies width
        range.setStart(textNode, i);
        range.setEnd(textNode, i + 1);
        const rects = range.getClientRects();
        if (rects.length > 0 && rects[0].width > 0.2) {
          const cr = toStageRect(rects[0]);
          if (isVisibleRect(cr)) {
            group.charItems.push({ ch: ' ', rect: cr, style: styleObj });
          }
        }
        continue;
      }
      if (isPre && (ch === '\n' || ch === '\r')) continue;

      range.setStart(textNode, i);
      range.setEnd(textNode, i + 1);
      const rects = range.getClientRects();
      if (!rects || rects.length === 0) continue;
      const cr = toStageRect(rects[0]);
      if (cr.w <= 0.05 && ch === ' ') continue;
      if (cr.h <= 0.2) continue;
      const outCh = applyTextTransform(ch, pcs.textTransform);
      group.charItems.push({ ch: outCh, rect: cr, style: styleObj });
    }
  }

  // Group characters in each block into visual lines (by vertical center proximity) & inline runs
  for (const [, group] of blockGroups.entries()) {
    const chars = group.charItems;
    if (!chars.length) continue;

    // Sort only minimally: preserve visual line grouping by Y
    const visualLines = [];
    for (const ci of chars) {
      const cy = ci.rect.y + ci.rect.h * 0.5;
      let targetLine = null;
      for (const ln of visualLines) {
        const tol = Math.max(ln.maxFs * 0.48, ci.style.fontSize * 0.48, 8.0);
        if (Math.abs(cy - ln.centerY) <= tol) {
          targetLine = ln;
          break;
        }
      }
      if (!targetLine) {
        targetLine = {
          centerY: cy,
          maxFs: ci.style.fontSize,
          chars: [],
        };
        visualLines.push(targetLine);
      }
      targetLine.chars.push(ci);
      targetLine.maxFs = Math.max(targetLine.maxFs, ci.style.fontSize);
      // Update running centerY slightly
      targetLine.centerY = (targetLine.centerY * (targetLine.chars.length - 1) + cy) / targetLine.chars.length;
    }

    visualLines.sort((a, b) => a.centerY - b.centerY);

    const outLines = [];
    for (const ln of visualLines) {
      // Trim leading/trailing spaces unless pre-formatted
      let arr = ln.chars;
      while (arr.length && arr[0].ch === ' ') arr.shift();
      while (arr.length && arr[arr.length - 1].ch === ' ') arr.pop();
      if (!arr.length) continue;

      // Merge contiguous characters sharing styleKey into runs
      const runs = [];
      let curRun = null;
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const ci of arr) {
        minX = Math.min(minX, ci.rect.x);
        minY = Math.min(minY, ci.rect.y);
        maxX = Math.max(maxX, ci.rect.x + ci.rect.w);
        maxY = Math.max(maxY, ci.rect.y + ci.rect.h);
        if (curRun && curRun._key === ci.style.styleKey) {
          curRun.text += ci.ch;
        } else {
          curRun = {
            _key: ci.style.styleKey,
            text: ci.ch,
            fontFamily: ci.style.fontFamily,
            fontSize: ci.style.fontSize,
            fontWeight: ci.style.fontWeight,
            fontStyle: ci.style.fontStyle,
            color: ci.style.color,
            opacity: ci.style.opacity,
            letterSpacingPx: ci.style.letterSpacingPx,
          };
          runs.push(curRun);
        }
      }
      for (const r of runs) delete r._key;
      const lineRect = { x: minX, y: minY, w: Math.max(1, maxX - minX), h: Math.max(1, maxY - minY) };
      if (!isVisibleRect(lineRect)) continue;
      outLines.push({
        x: lineRect.x,
        y: lineRect.y,
        w: lineRect.w,
        h: lineRect.h,
        runs,
      });
    }

    if (outLines.length) {
      // If a block container has multiple lines spread horizontally on the SAME row (e.g. inline-flex with two spans separated by gap),
      // check if any runs have huge horizontal gaps; actually flex children are blockified in CSS so each flex child is already its own blockEl!
      items.push({
        kind: 'text',
        align: group.align,
        lines: outLines,
        stackPath: group.stackPath,
        domOrder: group.domOrder,
        motion: group.motion,
      });
    }
  }

  // Sort all items in exact CSS stacking-context paint order
  const cmpStack = (a, b) => {
    const pa = a.stackPath || [0];
    const pb = b.stackPath || [0];
    const n = Math.max(pa.length, pb.length);
    for (let i = 0; i < n; i++) {
      const va = i < pa.length ? pa[i] : 0;
      const vb = i < pb.length ? pb[i] : 0;
      if (va !== vb) return va - vb;
    }
    return a.domOrder - b.domOrder;
  };
  items.sort(cmpStack);

  return {
    slideIdx,
    backgroundColor: slideBgColor,
    hasBackgroundImage: slideHasBgImage,
    backgroundImageCss: slideBgImageCss,
    motionPreset,
    transition: slideTransition,
    transitionDur: slideTransitionDur,
    items,
  };
}"""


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
        loc.screenshot(path=str(out_png), omit_background=True)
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
        page.screenshot(path=str(out_png), full_page=False)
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
            with sync_playwright() as p:
                disable_sandbox = (os.environ.get("OIL_CHROMIUM_NO_SANDBOX") or "").strip().lower() == "true"
                chrome_args = ["--disable-gpu-sandbox", "--headless=new", "--hide-scrollbars"]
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
                page = context.new_page()

                # Detect total slide count
                base_url = f"http://127.0.0.1:{port}/{rel_url}"
                page.goto(f"{base_url}?slide=1", wait_until="networkidle", timeout=30000)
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
                    page.goto(f"{base_url}?slide={s_idx}", wait_until="networkidle", timeout=30000)
                    page.evaluate(
                        """async () => {
                            if (document.fonts && document.fonts.ready) {
                                await document.fonts.ready;
                            }
                            const imgs = Array.from(document.images || []);
                            await Promise.all(imgs.map(img => {
                                if (img.complete) return Promise.resolve();
                                return new Promise(res => {
                                    img.addEventListener('load', res, { once: true });
                                    img.addEventListener('error', res, { once: true });
                                });
                            }));
                            await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
                        }"""
                    )
                    page.wait_for_timeout(250)

                    extracted = page.evaluate(EXTRACT_SLIDE_DOM_JS, [s_idx, canvas_w, canvas_h])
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
                        local_bg_p = (
                            _resolve_local_img_path(single_url, serve_root, port, allowed_root=boundary_root)
                            if single_url
                            else None
                        )
                        if local_bg_p is not None:
                            set_slide_picture_bg(slide, _prepare_bg_cover_image(local_bg_p, tmp_dir, canvas_w, canvas_h), tmp_dir)
                            has_picture_bg = True
                        else:
                            # Hide direct children of active slide and capture clean 1920x1080 composite gradient/image bg
                            bg_png = tmp_dir / f"s{s_idx}-bg.png"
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
                                page.screenshot(path=str(bg_png), full_page=False)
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
                            if bg_png.is_file():
                                set_slide_picture_bg(slide, bg_png, tmp_dir)
                                has_picture_bg = True

                    # 2. Emit all paint-ordered items and track native OOXML motion metadata
                    counts = {"box": 0, "table": 0, "gradient_box": 0, "transformed": 0, "img": 0, "svg": 0, "text": 0, "picture_bg": 1 if has_picture_bg else 0}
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
                                    m.get("morphOwn") or item_kind in ("box", "img", "svg", "gradient_box", "transformed_visual", "table")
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
                            cid = item["captureId"]
                            out_png = tmp_dir / f"{cid}.png"
                            if _capture_element_png(page, s_idx, cid, out_png, hide_children=bool(item.get("hideChildren"))):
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
                            cid = item["captureId"]
                            out_png = tmp_dir / f"{cid}.png"
                            if _capture_element_png(page, s_idx, cid, out_png, hide_children=bool(item.get("hasChildren"))):
                                # Clamp placement if Playwright clipped to viewport
                                cx = max(0.0, float(r["x"]))
                                cy = max(0.0, float(r["y"]))
                                cw = min(float(canvas_w), float(r["x"]) + float(r["w"])) - cx
                                ch = min(float(canvas_h), float(r["y"]) + float(r["h"])) - cy
                                _add_picture_fit(slide, out_png, cx, cy, cw, ch, tmp_dir=tmp_dir)
                                counts["gradient_box"] += 1
                                fg_emitted += 1
                        elif kind == "svg":
                            r = item["rect"]
                            cid = item["captureId"]
                            out_png = tmp_dir / f"{cid}.png"
                            if _capture_element_png(page, s_idx, cid, out_png, hide_children=False):
                                _add_picture_fit(slide, out_png, float(r["x"]), float(r["y"]), float(r["w"]), float(r["h"]), tmp_dir=tmp_dir)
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
                                local_p = (
                                    _resolve_local_img_path(
                                        item.get("src", ""), serve_root, port, allowed_root=boundary_root
                                    )
                                    if not item.get("needsCapture")
                                    else None
                                )
                                can_direct_bg = (
                                    local_p is not None
                                    and img_opacity >= 0.99
                                    and (not has_picture_bg or not _image_has_transparency(local_p))
                                )
                                if can_direct_bg and local_p is not None:
                                    set_slide_picture_bg(slide, _prepare_bg_cover_image(local_p, tmp_dir, canvas_w, canvas_h), tmp_dir)
                                    if not has_picture_bg:
                                        counts["picture_bg"] += 1
                                    has_picture_bg = True
                                    continue
                                cid = item.get("captureId")
                                if cid:
                                    out_png = tmp_dir / f"{cid}-bg.png"
                                    captured = (
                                        _capture_slide_bg_with_bottom_img(page, s_idx, cid, out_png)
                                        if has_picture_bg
                                        else _capture_element_png(page, s_idx, cid, out_png, hide_children=False)
                                    )
                                    if captured:
                                        set_slide_picture_bg(slide, out_png, tmp_dir)
                                        if not has_picture_bg:
                                            counts["picture_bg"] += 1
                                        has_picture_bg = True
                                        continue

                            if not item.get("needsCapture"):
                                local_p = _resolve_local_img_path(
                                    item.get("src", ""), serve_root, port, allowed_root=boundary_root
                                )
                                if local_p is not None:
                                    _add_picture_fit(slide, local_p, x, y, w, h, tmp_dir=tmp_dir)
                                    counts["img"] += 1
                                    fg_emitted += 1
                                    _register_item_motion(item, list(slide.shapes)[before_n:])
                                    continue
                            # Fallback or clipped/radius/cover/transformed image -> crisp 2x Playwright capture
                            cid = item.get("captureId")
                            if cid:
                                out_png = tmp_dir / f"{cid}.png"
                                if _capture_element_png(page, s_idx, cid, out_png, hide_children=False):
                                    cx = max(0.0, x)
                                    cy = max(0.0, y)
                                    cw = min(float(canvas_w), x + w) - cx
                                    ch = min(float(canvas_h), y + h) - cy
                                    if cw > 1 and ch > 1:
                                        _add_picture_fit(slide, out_png, cx, cy, cw, ch, tmp_dir=tmp_dir)
                                        counts["img"] += 1
                                        fg_emitted += 1
                        elif kind == "text":
                            add_native_textbox(slide, item)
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

                    # Never double-animate shapes that are actively morphing from the previous slide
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
                    prev_morph_ids = curr_morph_ids

                    per_slide_stats.append(
                        {
                            "slide": s_idx,
                            "emitted": counts,
                            "transition": applied_transition,
                            "morph_matched": sorted(matched_morph_ids),
                            "animated_shapes": animated_count,
                        }
                    )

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
    parser = argparse.ArgumentParser(description="Compile any HTML slide deck (16:9, 3:4, 9:16, 1:1) to natively editable PPTX.")
    parser.add_argument("--html", type=Path, required=True, help="Path to multi-slide web/index.html")
    parser.add_argument("--out", type=Path, required=True, help="Output .pptx file path")
    parser.add_argument("--ratio", "--aspect-ratio", dest="ratio", type=str, default=None, help="Optional canvas aspect ratio override (16:9, 3:4, 9:16, 1:1)")
    parser.add_argument("--width", type=int, default=None, help="Optional canvas width override (px)")
    parser.add_argument("--height", type=int, default=None, help="Optional canvas height override (px)")
    parser.add_argument("--audit", action="store_true", help="Re-open saved PPTX and audit shapes/text boxes")
    parser.add_argument("--json", action="store_true", help="Print JSON summary to stdout")
    args = parser.parse_args()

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
