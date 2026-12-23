#!/usr/bin/env python3
"""Deterministic Deck Shell Assembler for oil-slide (16:9, 3:4, 9:16, 1:1).

Strips 150+ lines of repetitive HTML/CSS/JS boilerplate (@font-face CJK weight
binding, seamless no-letterbox .deck-stage scaling, fitStage(),
?slide=1..N capture mode, keyboard/click navigation, subtle controls) into a
single reusable assembler so agents only emit compact per-slide fragments:
    { "slide_number": 1, "bg": "#F4EFE3", "css": "...", "html": "..." }

Supports both Python import (`assemble_deck_html`, `compose_deck_file`) and CLI:
    python3 scripts/deck_shell.py --input fragments.json --out web/index.html --json
    python3 scripts/deck_shell.py --slides-dir fragments/ --theme theme.json --out web/index.html --json
"""
from __future__ import annotations

import argparse
import html as html_lib
from html.parser import HTMLParser
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
from _deck_contract import CANVAS_RESET, ThemeError, validate_theme, project_fragment, render_chrome, split_fragment_source
from reference_images import find_baked_reference_embeds

CANVAS_PRESETS: dict[str, tuple[int, int, str]] = {
    "16:9": (1920, 1080, "16:9"),
    "3:4": (1080, 1440, "3:4"),
    "9:16": (1080, 1920, "9:16"),
    "1:1": (1440, 1440, "1:1"),
    "1920x1080": (1920, 1080, "16:9"),
    "1080x1440": (1080, 1440, "3:4"),
    "1080x1920": (1080, 1920, "9:16"),
    "1440x1440": (1440, 1440, "1:1"),
}


def resolve_canvas_dimensions(
    ratio: str | None = None,
    width: int | None = None,
    height: int | None = None,
    theme: dict[str, Any] | None = None,
) -> tuple[int, int, str]:
    """Resolve (canvas_w, canvas_h, ratio_str) from explicit args or theme config (default 16:9 -> 1920x1080)."""
    theme_cfg = theme if isinstance(theme, dict) else {}
    validate_theme(theme_cfg)
    w = width if width is not None else theme_cfg.get("width")
    h = height if height is not None else theme_cfg.get("height")
    canvas_obj = theme_cfg.get("canvas")
    if isinstance(canvas_obj, dict):
        w = w if w is not None else canvas_obj.get("width")
        h = h if h is not None else canvas_obj.get("height")
        if ratio is None and canvas_obj.get("ratio"):
            ratio = str(canvas_obj["ratio"])
    if w is not None and h is not None:
        cw, ch = int(w), int(h)
        if cw > 0 and ch > 0:
            preset = CANVAS_PRESETS.get(f"{cw}x{ch}")
            return (cw, ch, preset[2] if preset else f"{cw}:{ch}")

    raw_ratio = (
        ratio
        or theme_cfg.get("ratio")
        or theme_cfg.get("aspect_ratio")
        or (canvas_obj if isinstance(canvas_obj, str) else None)
        or theme_cfg.get("size")
    )
    if raw_ratio:
        token = str(raw_ratio).strip().lower().replace("×", "x").replace("/", ":")
        if token in CANVAS_PRESETS:
            return CANVAS_PRESETS[token]
        m = re.fullmatch(r"(\d+)\s*x\s*(\d+)", token)
        if m:
            cw, ch = int(m.group(1)), int(m.group(2))
            if cw > 0 and ch > 0:
                preset = CANVAS_PRESETS.get(f"{cw}x{ch}")
                return (cw, ch, preset[2] if preset else f"{cw}:{ch}")
        raise ValueError(
            f"Unsupported canvas ratio/size: {raw_ratio!r} (expected '16:9', '3:4', '9:16', '1:1', or 'WxH')"
        )

    return (1920, 1080, "16:9")


HEX_RE = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
RGB_RE = re.compile(r"rgba?\(\s*(\d{1,3})\s*[,\s]\s*(\d{1,3})\s*[,\s]\s*(\d{1,3})", re.IGNORECASE)


def _extract_solid_hex(bg: str | None, fallback: str = "#FFFFFF") -> str:
    """Extract a clean 6-digit solid fallback hex color from any CSS background string."""
    for candidate in (bg, fallback):
        if not candidate:
            continue
        m = HEX_RE.search(candidate)
        if m:
            h = m.group(1)
            if len(h) == 3:
                h = "".join(c * 2 for c in h)
            return f"#{h.upper()}"
        mr = RGB_RE.search(candidate)
        if mr:
            r = max(0, min(255, int(mr.group(1))))
            g = max(0, min(255, int(mr.group(2))))
            b = max(0, min(255, int(mr.group(3))))
            return f"#{r:02X}{g:02X}{b:02X}"
    return "#FFFFFF"


def _escape_double_quoted_attr(val: str) -> str:
    return (
        val.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _escape_css_url(url: str) -> str:
    return url.strip().replace("\\", "\\\\").replace("'", "%27").replace('"', "%22")


def _infer_polarity(bg: str | None, fallback: str = "light") -> str:
    """Infer 'light' or 'dark' polarity from the first hex color in a CSS background."""
    if not bg:
        return fallback
    m = HEX_RE.search(bg)
    if not m:
        return fallback
    h = m.group(1)
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
    return "light" if lum >= 0.5 else "dark"


def _build_font_faces(font_style: str) -> tuple[str, str, str, str, str]:
    """Emit full 400–900 @font-face rules using curated free-commercial CJK + Latin fonts.

    Supported `font_style` presets:
      - 'sans'      : MiSans / Alibaba PuHuiTi 3.0 (400–900) + Plus Jakarta Sans + JetBrains Mono
      - 'tech'      : MiSans / Alibaba PuHuiTi 3.0 (400–900) + Space Grotesk + JetBrains Mono
      - 'serif'     : Source Han Serif CN / Noto Serif SC (400–900) + Fraunces + IBM Plex Mono
      - 'editorial' : Zhuque Fangsong + Instrument Serif + IBM Plex Mono
      - 'poster'    : Alimama ShuHeiTi + MiSans / Alibaba PuHuiTi 3.0 + Syne / Space Grotesk
      - 'kinetic'   : Smiley Sans (得意黑, OFL) + Space Grotesk + MiSans
      - 'wenkai'    : LXGW WenKai (霞鹜文楷, OFL) + Plus Jakarta Sans + IBM Plex Mono

    CRITICAL: In macOS fallback chains, local('HiraginoSansGB-W6') MUST precede
    local('PingFangSC-Semibold') so hosts without custom fonts still render heavy strokes.
    """
    style = (font_style or "sans").strip().lower()

    # Core commercial-free CJK @font-face ladders (400..900 real weights, zero-network local first, macOS/Windows/Linux fallback)
    heavy_cjk_800 = (
        "local('AlibabaPuHuiTi_3_95_ExtraBold'), local('Alibaba PuHuiTi 3.0 95 ExtraBold'), "
        "local('AlibabaPuHuiTi_3_105_Heavy'), local('Alibaba PuHuiTi 3.0 105 Heavy'), "
        "local('AlibabaPuHuiTi_3_115_Black'), local('Alibaba PuHuiTi 3.0 115 Black'), "
        "local('AlimamaShuHeiTi'), local('Alimama ShuHeiTi Bold'), "
        "local('Source Han Sans SC Heavy'), local('SourceHanSansSC-Heavy'), local('Source Han Sans CN Heavy'), "
        "local('Noto Sans CJK SC Black'), local('NotoSansCJKsc-Black'), "
        "local('Lantinghei SC Heavy'), local('FZLanTingHeiS-H-GB'), "
        "local('AlibabaPuHuiTi_3_85_Bold'), local('Alibaba PuHuiTi 3.0 85 Bold'), "
        "local('HiraginoSansGB-W6'), local('PingFangSC-Semibold'), "
        "local('Noto Sans CJK SC Bold'), local('NotoSansCJKsc-Bold'), local('Microsoft YaHei Bold')"
    )
    heavy_cjk_900 = (
        "local('AlibabaPuHuiTi_3_115_Black'), local('Alibaba PuHuiTi 3.0 115 Black'), "
        "local('AlibabaPuHuiTi_3_105_Heavy'), local('Alibaba PuHuiTi 3.0 105 Heavy'), "
        "local('AlimamaShuHeiTi'), local('Alimama ShuHeiTi Bold'), "
        "local('Source Han Sans SC Heavy'), local('SourceHanSansSC-Heavy'), local('Source Han Sans CN Heavy'), "
        "local('Noto Sans CJK SC Black'), local('NotoSansCJKsc-Black'), "
        "local('Lantinghei SC Heavy'), local('FZLanTingHeiS-H-GB'), "
        "local('AlibabaPuHuiTi_3_95_ExtraBold'), local('Alibaba PuHuiTi 3.0 95 ExtraBold'), "
        "local('AlibabaPuHuiTi_3_85_Bold'), local('Alibaba PuHuiTi 3.0 85 Bold'), "
        "local('HiraginoSansGB-W6'), local('PingFangSC-Semibold'), "
        "local('Noto Sans CJK SC Bold'), local('NotoSansCJKsc-Bold'), local('Microsoft YaHei Bold')"
    )
    bold_cjk_700 = (
        "local('AlibabaPuHuiTi_3_85_Bold'), local('Alibaba PuHuiTi 3.0 85 Bold'), "
        "local('Source Han Sans SC Bold'), local('SourceHanSansSC-Bold'), "
        "local('Noto Sans CJK SC Bold'), local('NotoSansCJKsc-Bold'), "
        "local('HiraginoSansGB-W6'), local('PingFangSC-Semibold'), local('Microsoft YaHei Bold')"
    )
    shared_faces = f"""    /* Alibaba PuHuiTi 3.0 — full 300..900 weight ladder (Free Commercial) */
    @font-face {{
      font-family: 'AlibabaPuHuiTi3';
      src: local('AlibabaPuHuiTi_3_45_Light'), local('Alibaba PuHuiTi 3.0 45 Light'), local('PingFangSC-Light'), local('HiraginoSansGB-W3'), local('Noto Sans CJK SC Light'), local('NotoSansCJKsc-Light'), local('Source Han Sans SC Light'), local('Microsoft YaHei Light'), local('Microsoft YaHei');
      font-weight: 300;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'AlibabaPuHuiTi3';
      src: local('AlibabaPuHuiTi_3_55_Regular'), local('Alibaba PuHuiTi 3.0 55 Regular'), local('PingFangSC-Regular'), local('HiraginoSansGB-W3'), local('Noto Sans CJK SC'), local('NotoSansCJKsc-Regular'), local('Source Han Sans SC'), local('Microsoft YaHei'), local('WenQuanYi Micro Hei');
      font-weight: 400;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'AlibabaPuHuiTi3';
      src: local('AlibabaPuHuiTi_3_65_Medium'), local('Alibaba PuHuiTi 3.0 65 Medium'), local('PingFangSC-Medium'), local('HiraginoSansGB-W3'), local('Noto Sans CJK SC Medium'), local('NotoSansCJKsc-Medium'), local('Source Han Sans SC Medium'), local('Microsoft YaHei');
      font-weight: 500;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'AlibabaPuHuiTi3';
      src: local('AlibabaPuHuiTi_3_75_SemiBold'), local('Alibaba PuHuiTi 3.0 75 SemiBold'), local('HiraginoSansGB-W6'), local('PingFangSC-Semibold'), local('Noto Sans CJK SC Bold'), local('NotoSansCJKsc-Bold'), local('Source Han Sans SC Bold'), local('Microsoft YaHei Bold');
      font-weight: 600;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'AlibabaPuHuiTi3';
      src: {bold_cjk_700};
      font-weight: 700;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'AlibabaPuHuiTi3';
      src: {heavy_cjk_800};
      font-weight: 800;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'AlibabaPuHuiTi3';
      src: {heavy_cjk_900};
      font-weight: 900;
      font-style: normal;
    }}

    /* Alimama ShuHeiTi — heavy poster display sans (Free Commercial) */
    @font-face {{
      font-family: 'AlimamaShuHei';
      src: local('AlimamaShuHeiTi'), local('Alimama ShuHeiTi Bold'), local('AlibabaPuHuiTi_3_115_Black'), local('Alibaba PuHuiTi 3.0 115 Black'), local('AlibabaPuHuiTi_3_105_Heavy'), local('Alibaba PuHuiTi 3.0 105 Heavy'), local('Source Han Sans SC Heavy'), local('SourceHanSansSC-Heavy'), local('Source Han Sans CN Heavy'), local('Noto Sans CJK SC Black'), local('NotoSansCJKsc-Black'), local('Lantinghei SC Heavy'), local('FZLanTingHeiS-H-GB'), local('AlibabaPuHuiTi_3_95_ExtraBold'), local('Alibaba PuHuiTi 3.0 95 ExtraBold'), local('AlibabaPuHuiTi_3_85_Bold'), local('Alibaba PuHuiTi 3.0 85 Bold'), local('HiraginoSansGB-W6'), local('PingFangSC-Semibold'), local('Microsoft YaHei Bold');
      font-weight: 600 900;
      font-style: normal;
    }}

    /* Smiley Sans (得意黑) — narrow kinetic oblique display (OFL 1.1) */
    @font-face {{
      font-family: 'SmileySans';
      src: local('Smiley Sans Oblique'), local('SmileySans-Oblique'), local('Smiley Sans'), local('AlimamaShuHeiTi'), local('HiraginoSansGB-W6'), local('Noto Sans CJK SC Bold');
      font-weight: 400 900;
      font-style: normal;
    }}

    /* LXGW WenKai (霞鹜文楷) — refined humanist literary Kai (OFL 1.1) */
    @font-face {{
      font-family: 'LXGWWenKai';
      src: local('LXGW WenKai'), local('LXGW WenKai Lite'), local('LXGWWenKai-Regular'), local('LXGWWenKai-Medium'), local('Kaiti SC'), local('STKaiti'), local('Noto Serif CJK SC');
      font-weight: 400 700;
      font-style: normal;
    }}

    /* Zhuque Fangsong — literary editorial Fangsong (OFL 1.1) */
    @font-face {{
      font-family: 'ZhuqueFangsong';
      src: local('ZhuqueFangsong-Regular'), local('Zhuque Fangsong (technical preview)'), local('STSongti-SC-Regular'), local('Noto Serif CJK SC'), local('NotoSerifCJKsc-Regular'), local('Source Han Serif SC'), local('FangSong'), local('SimSun');
      font-weight: 400 900;
      font-style: normal;
    }}

    /* Legacy compatibility aliases mapped to full 400..900 Alibaba PuHuiTi 3.0 & Serif */
    @font-face {{
      font-family: 'BrandDisplay';
      src: local('AlibabaPuHuiTi_3_75_SemiBold'), local('Alibaba PuHuiTi 3.0 75 SemiBold'), local('HiraginoSansGB-W6'), local('PingFangSC-Semibold'), local('Noto Sans CJK SC Bold'), local('NotoSansCJKsc-Bold'), local('Microsoft YaHei Bold');
      font-weight: 600;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'BrandDisplay';
      src: {bold_cjk_700};
      font-weight: 700;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'BrandDisplay';
      src: {heavy_cjk_800};
      font-weight: 800;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'BrandDisplay';
      src: {heavy_cjk_900};
      font-weight: 900;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'BrandSerif';
      src: local('STSongti-SC-Bold'), local('Songti SC Bold'), local('STSongti-SC-Black'), local('Noto Serif CJK SC Bold'), local('NotoSerifCJKsc-Bold'), local('Source Han Serif SC Bold'), local('SimSun');
      font-weight: 600 900;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'BrandNumeric';
      src: local('SFProDisplay-Bold'), local('SFProDisplay-Semibold'), local('SF Pro Display Bold'), local('HelveticaNeue-Bold'), local('AlibabaPuHuiTi_3_85_Bold'), local('Alibaba PuHuiTi 3.0 85 Bold'), local('Segoe UI Bold'), local('Noto Sans Bold');
      font-weight: 600 700;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'BrandNumeric';
      src: local('SFProDisplay-Black'), local('SFProDisplay-Heavy'), local('SF Pro Display Black'), local('SF Pro Display Heavy'), local('Arial Black'), local('HelveticaNeue-CondensedBlack'), local('AlibabaPuHuiTi_3_105_Heavy'), local('Alibaba PuHuiTi 3.0 105 Heavy'), local('AlibabaPuHuiTi_3_115_Black'), local('Alibaba PuHuiTi 3.0 115 Black'), local('Noto Sans Black'), local('Segoe UI Black');
      font-weight: 800 900;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'BrandSans';
      src: local('AlibabaPuHuiTi_3_55_Regular'), local('Alibaba PuHuiTi 3.0 55 Regular'), local('PingFangSC-Regular'), local('HiraginoSansGB-W3'), local('Noto Sans CJK SC'), local('NotoSansCJKsc-Regular'), local('Microsoft YaHei');
      font-weight: 400;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'BrandSans';
      src: local('AlibabaPuHuiTi_3_65_Medium'), local('Alibaba PuHuiTi 3.0 65 Medium'), local('PingFangSC-Medium'), local('HiraginoSansGB-W3'), local('Noto Sans CJK SC Medium'), local('NotoSansCJKsc-Medium'), local('Microsoft YaHei');
      font-weight: 500;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'BrandSans';
      src: local('AlibabaPuHuiTi_3_75_SemiBold'), local('Alibaba PuHuiTi 3.0 75 SemiBold'), local('HiraginoSansGB-W6'), local('PingFangSC-Semibold'), local('Noto Sans CJK SC Bold'), local('NotoSansCJKsc-Bold'), local('Microsoft YaHei Bold');
      font-weight: 600;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'BrandSans';
      src: {bold_cjk_700};
      font-weight: 700;
      font-style: normal;
    }}
    @font-face {{
      font-family: 'BrandSans';
      src: {heavy_cjk_900};
      font-weight: 800 900;
      font-style: normal;
    }}"""

    if style == "tech":
        display_stack = "'Space Grotesk', 'MiSans', 'AlibabaPuHuiTi3', 'BrandDisplay', 'Hiragino Sans GB', 'PingFang SC', 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif"
        body_stack = "'Plus Jakarta Sans', 'MiSans', 'AlibabaPuHuiTi3', 'BrandSans', 'PingFang SC', 'Hiragino Sans GB', 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif"
        num_stack = "'Space Grotesk', 'MiSans', 'AlibabaPuHuiTi3', 'BrandNumeric', 'Microsoft YaHei', sans-serif"
        mono_stack = "'JetBrains Mono', 'IBM Plex Mono', 'SFMono-Regular', Menlo, Consolas, monospace"
    elif style == "serif":
        display_stack = "'Fraunces', 'Source Han Serif CN VF', 'Noto Serif SC', 'Noto Serif CJK SC', 'BrandSerif', 'STSongti-SC-Bold', 'Songti SC', 'SimSun', Georgia, serif"
        body_stack = "'Plus Jakarta Sans', 'MiSans', 'AlibabaPuHuiTi3', 'BrandSans', 'PingFang SC', 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif"
        num_stack = "'Fraunces', 'Source Han Serif CN VF', 'Noto Serif SC', 'Noto Serif CJK SC', 'BrandNumeric', Georgia, serif"
        mono_stack = "'IBM Plex Mono', 'JetBrains Mono', 'SFMono-Regular', Menlo, Consolas, monospace"
    elif style == "editorial":
        display_stack = "'Instrument Serif', 'Zhuque Fangsong (technical preview)', 'ZhuqueFangsong', 'Source Han Serif CN VF', 'Noto Serif SC', 'Noto Serif CJK SC', 'BrandSerif', 'STSongti-SC-Regular', 'FangSong', Georgia, serif"
        body_stack = "'Plus Jakarta Sans', 'MiSans', 'AlibabaPuHuiTi3', 'BrandSans', 'PingFang SC', 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif"
        num_stack = "'Instrument Serif', 'Fraunces', 'Source Han Serif CN VF', 'Noto Serif SC', 'Noto Serif CJK SC', Georgia, serif"
        mono_stack = "'IBM Plex Mono', 'JetBrains Mono', 'SFMono-Regular', Menlo, Consolas, monospace"
    elif style == "poster":
        display_stack = "'Syne', 'Space Grotesk', 'Alimama ShuHeiTi', 'AlimamaShuHei', 'MiSans', 'AlibabaPuHuiTi3', 'BrandDisplay', 'Hiragino Sans GB', 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif"
        body_stack = "'Plus Jakarta Sans', 'MiSans', 'AlibabaPuHuiTi3', 'BrandSans', 'PingFang SC', 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif"
        num_stack = "'Space Grotesk', 'Alimama ShuHeiTi', 'AlimamaShuHei', 'MiSans', 'AlibabaPuHuiTi3', 'Microsoft YaHei', sans-serif"
        mono_stack = "'JetBrains Mono', 'IBM Plex Mono', 'SFMono-Regular', Menlo, Consolas, monospace"
    elif style == "kinetic":
        display_stack = "'Space Grotesk', 'Smiley Sans', 'SmileySans', 'Alimama ShuHeiTi', 'AlimamaShuHei', 'MiSans', 'Hiragino Sans GB', 'Noto Sans CJK SC', sans-serif"
        body_stack = "'Plus Jakarta Sans', 'MiSans', 'AlibabaPuHuiTi3', 'BrandSans', 'PingFang SC', 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif"
        num_stack = "'Space Grotesk', 'Smiley Sans', 'SmileySans', 'MiSans', sans-serif"
        mono_stack = "'JetBrains Mono', 'IBM Plex Mono', 'SFMono-Regular', Menlo, Consolas, monospace"
    elif style == "wenkai":
        display_stack = "'Fraunces', 'LXGW WenKai Lite', 'LXGWWenKai', 'LXGW WenKai', 'Source Han Serif CN VF', 'Noto Serif SC', Georgia, serif"
        body_stack = "'Plus Jakarta Sans', 'LXGW WenKai Lite', 'LXGWWenKai', 'MiSans', 'PingFang SC', 'Noto Sans CJK SC', sans-serif"
        num_stack = "'Plus Jakarta Sans', 'LXGW WenKai Lite', 'LXGWWenKai', sans-serif"
        mono_stack = "'IBM Plex Mono', 'JetBrains Mono', 'SFMono-Regular', Menlo, Consolas, monospace"
    else:  # 'sans' (default modern display + body)
        display_stack = "'Plus Jakarta Sans', 'MiSans', 'AlibabaPuHuiTi3', 'BrandDisplay', 'Hiragino Sans GB', 'PingFang SC', 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif"
        body_stack = "'Plus Jakarta Sans', 'MiSans', 'AlibabaPuHuiTi3', 'BrandSans', 'PingFang SC', 'Hiragino Sans GB', 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif"
        num_stack = "'Plus Jakarta Sans', 'MiSans', 'AlibabaPuHuiTi3', 'BrandNumeric', 'Microsoft YaHei', sans-serif"
        mono_stack = "'JetBrains Mono', 'IBM Plex Mono', 'SFMono-Regular', Menlo, Consolas, monospace"

    return shared_faces, display_stack, body_stack, num_stack, mono_stack


def _build_header_html(header_cfg: dict[str, Any], slide_num: int, total_slides: int) -> str:
    """Render a pixel-locked <header class="slide-header"> when theme.header is configured."""
    logo_svg = (header_cfg.get("logo_svg") or "").strip()
    logo_src = (header_cfg.get("logo_src") or "").strip()
    brand_name = (header_cfg.get("brand_name") or "").strip()
    logo_h = int(header_cfg.get("logo_height") or 42)
    show_page_num = bool(header_cfg.get("show_page_num", True))

    left_parts: list[str] = []
    if logo_svg:
        left_parts.append(f'<span class="brand-logo-svg" style="height:{logo_h}px;">{logo_svg}</span>')
    elif logo_src:
        alt_txt = html_lib.escape(brand_name or "Logo", quote=True)
        src_txt = html_lib.escape(logo_src, quote=True)
        left_parts.append(f'<img class="brand-logo" src="{src_txt}" alt="{alt_txt}" style="height:{logo_h}px;" />')
    if brand_name:
        left_parts.append(f'<span class="brand-name">{html_lib.escape(brand_name)}</span>')

    left_html = f'<div class="brand-lockup">{"".join(left_parts)}</div>'
    if show_page_num:
        counter = f"{slide_num:02d} / {total_slides:02d}"
        right_html = f'<span class="page-num">{counter}</span>'
    else:
        right_html = ""

    return f'        <header class="slide-header">{left_html}{right_html}</header>'


def lint_deck_html(html_text: str, *, include_player: bool = True) -> list[str]:
    """Static guardrails matching verify_deck & tool runtime checks."""
    warnings: list[str] = []
    baked = find_baked_reference_embeds(html_text)
    if baked:
        warnings.append(
            f"Forbidden text-baked reference draft(s) embedded in HTML: {', '.join(baked)}. "
            "Restore slides into editable HTML text with clean assets/plates/ or assets/crops/ instead."
        )
    if "calc(100vw" in html_text or "calc(100vh" in html_text:
        warnings.append("Detected calc(100vw/100vh) in CSS; use JS fitStage() scaling instead.")
    if 'rel="icon"' not in html_text and "rel='icon'" not in html_text:
        warnings.append('Missing <link rel="icon" href="data:,">.')
    if "deck-stage" not in html_text:
        warnings.append("Missing .deck-stage container.")
    if include_player and "URLSearchParams" not in html_text:
        warnings.append("Missing ?slide=1..N URLSearchParams handler.")
    if "fetch(" in html_text:
        warnings.append("Avoid fetch() in web/index.html so file:// works without CORS errors.")
    for block in re.findall(r"@font-face\s*\{[^}]+\}", html_text, re.I | re.S):
        if re.search(r"font-weight\s*:\s*(?:700|800|900)", block):
            idx_pf = block.find("PingFangSC-Semibold")
            idx_hi = block.find("HiraginoSansGB-W6")
            if idx_pf != -1 and idx_hi != -1 and idx_pf < idx_hi:
                warnings.append(
                    "local('PingFangSC-Semibold') appears before local('HiraginoSansGB-W6') in heavy @font-face."
                )
                break
    return warnings


def _split_css_top_level(text: str, sep: str = ",") -> list[str]:
    """Split CSS text by `sep` outside strings, comments, and (...) / [...] groups."""
    parts: list[str] = []
    buf: list[str] = []
    n = len(text)
    i = 0
    paren = 0
    bracket = 0
    quote: str | None = None
    while i < n:
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                buf.append(text[i])
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end == -1:
                buf.append(text[i:])
                break
            buf.append(text[i : end + 2])
            i = end + 2
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "(":
            paren += 1
        elif ch == ")" and paren > 0:
            paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]" and bracket > 0:
            bracket -= 1
        elif ch == sep and paren == 0 and bracket == 0:
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf or parts:
        parts.append("".join(buf))
    return parts


_ALREADY_SCOPED_RE = re.compile(
    r"^(?:section)?\.slide\s*\[\s*data-slide\s*=|^:root\b|^html\b|^body\b",
    re.IGNORECASE,
)
_LEADING_SLIDE_SELF_RE = re.compile(
    r"^(?:section)?\.slide(?=$|[\s:.\[>+~])",
    re.IGNORECASE,
)
_NESTABLE_AT_RULE_RE = re.compile(r"^@(?:media|supports|container|layer)\b", re.IGNORECASE)


def _scope_selector_list(selector_text: str, scope: str) -> str:
    scoped: list[str] = []
    for raw_sel in _split_css_top_level(selector_text, ","):
        sel = raw_sel.strip()
        if not sel:
            continue
        if _ALREADY_SCOPED_RE.match(sel):
            scoped.append(sel)
        elif _LEADING_SLIDE_SELF_RE.match(sel):
            scoped.append(_LEADING_SLIDE_SELF_RE.sub(scope, sel, count=1))
        else:
            scoped.append(f"{scope} {sel}")
    return ", ".join(scoped) if scoped else selector_text.strip()


def scope_slide_css(css_text: str, slide_pos: int) -> str:
    """Scope per-slide CSS rules under `.slide[data-slide="<slide_pos>"]` to prevent cross-slide collisions.

    Preserves `@keyframes` / `@font-face` / already-scoped selectors, rewrites `.slide` self-rules
    to `.slide[data-slide="<slide_pos>"]`, and recursively scopes `@media` / `@supports` blocks.
    """
    src = (css_text or "").strip()
    if not src:
        return ""
    scope = f'.slide[data-slide="{int(slide_pos)}"]'

    def _transform(text: str) -> str:
        out: list[str] = []
        n = len(text)
        i = 0
        while i < n:
            # Preserve whitespace
            ws_start = i
            while i < n and text[i].isspace():
                i += 1
            if i > ws_start:
                out.append(text[ws_start:i])
            if i >= n:
                break
            # Preserve comments
            if text[i] == "/" and i + 1 < n and text[i + 1] == "*":
                end = text.find("*/", i + 2)
                if end == -1:
                    out.append(text[i:])
                    break
                out.append(text[i : end + 2])
                i = end + 2
                continue
            # Read prelude until '{' or ';' (respecting strings/comments)
            prelude_start = i
            quote: str | None = None
            brace_pos = -1
            semi_pos = -1
            while i < n:
                ch = text[i]
                if quote:
                    if ch == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if ch == quote:
                        quote = None
                    i += 1
                    continue
                if ch == "/" and i + 1 < n and text[i + 1] == "*":
                    end = text.find("*/", i + 2)
                    i = n if end == -1 else end + 2
                    continue
                if ch in ("'", '"'):
                    quote = ch
                    i += 1
                    continue
                if ch == "{":
                    brace_pos = i
                    i += 1
                    break
                if ch == ";":
                    semi_pos = i
                    i += 1
                    break
                i += 1
            if semi_pos != -1:
                out.append(text[prelude_start : semi_pos + 1])
                continue
            if brace_pos == -1:
                out.append(text[prelude_start:])
                break
            prelude = text[prelude_start:brace_pos].strip()
            # Find matching closing '}'
            depth = 1
            body_start = brace_pos + 1
            quote = None
            while i < n and depth > 0:
                ch = text[i]
                if quote:
                    if ch == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if ch == quote:
                        quote = None
                    i += 1
                    continue
                if ch == "/" and i + 1 < n and text[i + 1] == "*":
                    end = text.find("*/", i + 2)
                    i = n if end == -1 else end + 2
                    continue
                if ch in ("'", '"'):
                    quote = ch
                    i += 1
                    continue
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        break
                i += 1
            body_end = i
            if i < n and text[i] == "}":
                i += 1
            body = text[body_start:body_end]
            if prelude.startswith("@"):
                if _NESTABLE_AT_RULE_RE.match(prelude):
                    out.append(f"{prelude} {{{_transform(body)}}}")
                else:
                    out.append(f"{prelude} {{{body}}}")
            else:
                scoped_sel = _scope_selector_list(prelude, scope)
                out.append(f"{scoped_sel} {{{body}}}")
        return "".join(out)

    return _transform(src)


_SLIDE_META_COMMENT_RE = re.compile(r"^\s*<!--\s*slide\s*:\s*(\{.*?\})\s*-->", re.IGNORECASE | re.DOTALL)


def parse_slide_fragment_html(text: str, default_slide_number: int = 1) -> dict[str, Any]:
    """Parse a single-slide `.html` fragment file into a standard slide dict.

    Supports optional leading `<!-- slide: {"bg": "#...", "bg_image": "..."} -->` JSON metadata,
    one or more `<style>...</style>` blocks (extracted into `css`), and either raw inner HTML
    or a single `<section data-slide="..." data-bg="...">...</section>` wrapper.
    """
    meta: dict[str, Any] = {}
    working = text or ""

    m_meta = _SLIDE_META_COMMENT_RE.match(working)
    if m_meta:
        try:
            parsed = json.loads(m_meta.group(1))
            if isinstance(parsed, dict):
                meta.update(parsed)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid <!-- slide: {{...}} --> JSON metadata: {exc}") from exc
        working = working[m_meta.end() :]

    working, css_parts, attrs, reserved = split_fragment_source(working)
    # The contract is not known until assembly. Preserve evidence even when
    # a reserved class was on a removed section or style element.
    if reserved:
        meta["_reserved_class"] = True
    if "slide_number" not in meta and attrs.get("data-slide", "").isdigit():
        meta["slide_number"] = int(attrs["data-slide"])
    for key in ("bg", "bg_image", "polarity", "tier", "transition", "transition_dur"):
        name = "data-" + key.replace("_", "-")
        if key not in meta and name in attrs and (attrs[name] or key == "bg_image"):
            meta[key] = attrs[name]

    slide_num = int(meta.get("slide_number") or default_slide_number)
    result: dict[str, Any] = {**meta, "slide_number": slide_num}
    if css_parts:
        existing_css = str(result.get("css") or "").strip()
        joined_css = "\n\n".join(css_parts)
        result["css"] = f"{existing_css}\n\n{joined_css}".strip() if existing_css else joined_css
    result["html"] = working
    return result


def serialize_slide_fragment_html(slide: dict[str, Any]) -> str:
    """Serialize a slide fragment dict into a clean single-slide `.html` source file."""
    meta_keys = (
        "slide_number",
        "bg",
        "bg_image",
        "polarity",
        "tier",
        "include_header",
        "tag",
        "source",
        "chrome",
        "off_scale",
        "transition",
        "transition_dur",
    )
    meta = {k: slide[k] for k in meta_keys if k in slide and slide[k] is not None}
    parts: list[str] = []
    if meta:
        parts.append(f"<!-- slide: {json.dumps(meta, ensure_ascii=False)} -->")
    css = str(slide.get("css") or "").strip()
    if css:
        parts.append(f"<style>\n{css}\n</style>")
    html = str(slide.get("html") or "").strip()
    if html:
        parts.append(html)
    return "\n".join(parts) + "\n"


_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


class _VisibleTextExtractor(HTMLParser):
    _SKIP_TAGS = frozenset({"script", "style", "noscript", "template"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in self._SKIP_TAGS:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self.chunks.append(data)


def _extract_visible_html_text(raw_html: str) -> str:
    parser = _VisibleTextExtractor()
    parser.feed(raw_html)
    parser.close()
    return " ".join(parser.chunks)


def resolve_deck_lang(
    slides: list[dict[str, Any]],
    *,
    title: str | None = None,
    theme: dict[str, Any] | None = None,
    lang: str | None = None,
) -> str:
    """Resolve HTML document lang attribute: explicit value, theme.lang, or auto-detect ('zh-CN' if CJK text else 'en')."""
    raw_explicit = (lang or "").strip()
    if raw_explicit and raw_explicit.lower() != "auto":
        return raw_explicit
    theme_lang = str((theme or {}).get("lang") or "").strip()
    if theme_lang and theme_lang.lower() != "auto":
        return theme_lang

    samples: list[str] = []
    if title:
        samples.append(html_lib.unescape(str(title)))
    if isinstance(theme, dict) and theme.get("title"):
        samples.append(html_lib.unescape(str(theme["title"])))
    for sl in slides or []:
        if not isinstance(sl, dict):
            continue
        raw_html = str(sl.get("html") or "")
        if raw_html:
            samples.append(_extract_visible_html_text(raw_html))
    if _CJK_CHAR_RE.search("\n".join(samples)):
        return "zh-CN"
    return "en"


def _legacy_header_css(header_cfg: dict[str, Any] | None) -> str:
    hdr_top = int(header_cfg.get("top", 56)) if header_cfg else 56
    hdr_left = int(header_cfg.get("left", 112)) if header_cfg else 112
    hdr_right = int(header_cfg.get("right", 112)) if header_cfg else 112
    hdr_color = str(header_cfg.get("color") or "var(--ink)") if header_cfg else "var(--ink)"
    hdr_page_color = str(header_cfg.get("page_num_color") or "var(--ink-muted)") if header_cfg else "var(--ink-muted)"

    return f"""    .slide-header {{
      position: absolute;
      top: {hdr_top}px;
      left: {hdr_left}px;
      right: {hdr_right}px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      z-index: 20;
      color: {hdr_color};
    }}

    .brand-lockup {{
      display: flex;
      align-items: center;
      gap: 12px;
    }}

    .brand-logo {{
      display: block;
      height: 42px;
      width: auto;
      object-fit: contain;
    }}

    .brand-logo-svg {{
      display: inline-flex;
      align-items: center;
    }}

    .brand-logo-svg svg {{
      height: 100%;
      width: auto;
      display: block;
    }}

    .brand-name {{
      font-family: var(--font-sans);
      font-size: 25px;
      font-weight: 700;
      letter-spacing: 0.03em;
      line-height: 1;
    }}

    .page-num {{
      font-family: var(--font-sans);
      font-size: 22px;
      font-weight: 600;
      letter-spacing: 0.06em;
      font-variant-numeric: tabular-nums;
      color: {hdr_page_color};
    }}"""


def assemble_deck_html(
    slides: list[dict[str, Any]],
    theme: dict[str, Any] | None = None,
    title: str | None = None,
    *,
    ratio: str | None = None,
    width: int | None = None,
    height: int | None = None,
    lang: str | None = None,
    include_player: bool = True,
    _effective_tokens: dict[str, str] | None = None,
) -> str:
    """Assemble a complete self-contained HTML presentation from per-slide fragments.

    Parameters
    ----------
    slides:
        Ordered list of slide fragment dicts:
          - slide_number (int, optional; defaults to 1..N)
          - bg (str, optional; CSS color or gradient, e.g. '#F4EFE3' or 'radial-gradient(...)')
          - bg_image (str | None, optional; relative/URL backdrop image path; '' explicitly disables theme.bg_image)
          - css (str, optional; per-slide CSS rules)
          - html (str; inner HTML markup for the slide)
          - tier (str, optional; e.g. 'T1'/'T2'/'T3'/'T4')
          - polarity (str, optional; 'light' or 'dark', auto-inferred from bg)
          - include_header (bool, optional; default True if theme.header is configured)
          - transition (str, optional; 'auto' | 'none' | 'fade' | 'push' | 'morph')
          - transition_dur (int, optional; transition duration in ms, 150..2000)
    theme:
        Optional theme dict:
          - title (str)
          - font_style ('sans' | 'serif', default 'sans')
          - motion ('none' | 'refined' | 'cinematic', default 'none' — static unless the user asks for motion)
          - polarity ('light' | 'dark', auto-inferred if omitted)
          - bg, ink, ink_muted, accent, surface, border (CSS color strings)
          - bg_image (str, optional; deck-wide default backdrop image path)
          - tokens (dict of extra CSS custom properties)
          - global_css (str; shared CSS injected after shell defaults)
          - header (dict; legacy shared header)
          - contract (2 opts into a zero-origin canvas and shared chrome)
          - chrome (logo, tag, page and source projected from slide metadata)
    include_player:
        False for a script-free canvas controlled by the embedding host.
    title:
        Optional HTML <title> override.
    """
    if not slides:
        raise ValueError("slides must be a non-empty list of slide fragment objects.")

    # Hard guard: reject embedding text-baked Stage-1 reference drafts directly into editable HTML
    baked_hits: list[str] = []
    theme_bg_img = (theme or {}).get("bg_image")
    if isinstance(theme_bg_img, str):
        baked_hits.extend(find_baked_reference_embeds(theme_bg_img))
    for sl in slides:
        if isinstance(sl, dict):
            for field_name in ("bg_image", "css", "html"):
                val = sl.get(field_name)
                if isinstance(val, str):
                    baked_hits.extend(find_baked_reference_embeds(val))
    if baked_hits:
        uniq = ", ".join(sorted(set(baked_hits)))
        raise ValueError(
            f"Refusing to embed text-baked reference draft(s) ({uniq}) into web/index.html. "
            "Stage-1 reference images contain baked raster text and are NOT editable HTML slides. "
            "Extract clean illustrations with crop_asset.py into assets/crops/, generate text-free backdrops "
            "into assets/plates/, or render native editable HTML/CSS/SVG text and shapes."
        )

    theme_cfg: dict[str, Any] = dict(theme or {})
    canvas_w, canvas_h, ratio_str = resolve_canvas_dimensions(
        ratio=ratio, width=width, height=height, theme=theme_cfg
    )
    deck_title = (title or theme_cfg.get("title") or "Presentation").strip()
    font_style = str(theme_cfg.get("font_style") or "sans").strip().lower()
    motion_preset = str(theme_cfg.get("motion") or "none").strip().lower()
    if motion_preset not in ("none", "refined", "cinematic"):
        motion_preset = "none"

    # Sort slides by slide_number if explicitly provided, otherwise keep input order
    normalized_slides: list[dict[str, Any]] = []
    for idx, raw in enumerate(slides, start=1):
        if not isinstance(raw, dict):
            raise ValueError(f"slides[{idx - 1}] must be an object/dict.")
        s_num = int(raw.get("slide_number") or idx)
        normalized_slides.append({**raw, "slide_number": s_num})
    normalized_slides.sort(key=lambda s: s["slide_number"])

    # Re-index sequentially 1..N if needed while preserving explicit ordering
    total_slides = len(normalized_slides)
    default_bg = str(theme_cfg.get("bg") or normalized_slides[0].get("bg") or "#FFFFFF").strip()
    default_bg_hex = _extract_solid_hex(default_bg, "#FFFFFF")
    default_bg_image = str(theme_cfg.get("bg_image") or "").strip()
    default_polarity = str(theme_cfg.get("polarity") or _infer_polarity(default_bg_hex)).strip().lower()
    if default_polarity not in ("light", "dark"):
        default_polarity = _infer_polarity(default_bg_hex)

    default_ink = str(theme_cfg.get("ink") or ("#1A1F1C" if default_polarity == "light" else "#F4F7FB")).strip()
    contract_v2 = theme_cfg.get("contract") == 2
    muted_light = "#485450" if contract_v2 else "#5B635E"
    default_ink_muted = str(
        theme_cfg.get("ink_muted") or (muted_light if default_polarity == "light" else "#9FB0C9")
    ).strip()
    default_accent = str(theme_cfg.get("accent") or "#4D6BFE").strip()
    default_surface = str(
        theme_cfg.get("surface") or ("rgba(255, 255, 255, 0.78)" if default_polarity == "light" else "rgba(255, 255, 255, 0.06)")
    ).strip()
    default_border = str(
        theme_cfg.get("border") or ("rgba(26, 31, 28, 0.14)" if default_polarity == "light" else "rgba(255, 255, 255, 0.14)")
    ).strip()

    font_face_css, display_stack, body_stack, num_stack, mono_stack = _build_font_faces(font_style)

    # Use the very same declarations for the assembled CSS and the JSON receipt.
    root_tokens = {
        "--font-display": display_stack,
        "--font-serif": "'Fraunces', 'Noto Serif SC', 'BrandSerif', 'STSongti-SC-Bold', 'Songti SC', Georgia, serif",
        "--font-editorial": "'Instrument Serif', 'ZhuqueFangsong', 'Noto Serif SC', Georgia, serif",
        "--font-poster": "'Space Grotesk', 'Syne', 'AlimamaShuHei', 'AlibabaPuHuiTi3', sans-serif",
        "--font-num": num_stack,
        "--font-sans": body_stack,
        "--font-mono": mono_stack,
        "--bg": default_bg,
        "--ink": default_ink,
        "--ink-muted": default_ink_muted,
        "--accent": default_accent,
        "--surface": default_surface,
        "--border": default_border,
    }
    token_lines = [f"      {key}: {value};" for key, value in root_tokens.items()]
    raw_tokens = theme_cfg.get("tokens")
    if isinstance(raw_tokens, dict):
        for k, v in raw_tokens.items():
            key = str(k).strip()
            if not key:
                continue
            if not key.startswith("--"):
                key = f"--{key}"
            token_lines.append(f"      {key}: {v};")
            root_tokens[key] = str(v).strip()
    root_block = "\n".join(token_lines)
    if _effective_tokens is not None:
        _effective_tokens.update(root_tokens)

    header_cfg = theme_cfg.get("header") if not contract_v2 and isinstance(theme_cfg.get("header"), dict) else None
    # Scope shell geometry to its own DOM. Content can use ordinary class names
    # such as deck-controls without inheriting fixed positions from the player.
    body_child = "body > " if contract_v2 else ""
    child = "> " if contract_v2 else ""
    tap_child = "body > .deck-tapzones > " if contract_v2 else ""
    main_child = "body > main > " if contract_v2 else ""
    stage_child = ":where(#deck-stage) > " if contract_v2 else ""
    canvas_defaults = CANVAS_RESET if contract_v2 else _legacy_header_css(header_cfg)
    contract_attr = ' data-contract="2"' if contract_v2 else ''
    player_attr = '' if include_player else ' data-player="none"'
    stage_fit = "" if include_player else (
        f" scale(min(100vw / {canvas_w}px, 100vh / {canvas_h}px))"
    )

    global_css = (theme_cfg.get("global_css") or "").strip()

    per_slide_css_blocks: list[str] = []
    slide_sections: list[str] = []

    for pos, slide in enumerate(normalized_slides, start=1):
        slide_bg = str(slide.get("bg") or default_bg).strip()
        slide_bg_hex = _extract_solid_hex(slide_bg, default_bg_hex)
        if "bg_image" in slide and slide["bg_image"] is not None:
            slide_bg_image = str(slide["bg_image"]).strip()
        else:
            slide_bg_image = default_bg_image

        slide_polarity = str(slide.get("polarity") or _infer_polarity(slide_bg_hex, default_polarity)).strip().lower()
        slide_tier = str(slide.get("tier") or "").strip()
        slide_transition = str(slide.get("transition") or "auto").strip().lower()
        if slide_transition not in ("auto", "none", "fade", "push", "morph"):
            slide_transition = "auto"
        raw_dur = slide.get("transition_dur")
        slide_transition_dur: int | None = None
        if raw_dur is not None and str(raw_dur).strip() != "":
            try:
                slide_transition_dur = max(150, min(2000, int(float(raw_dur))))
            except (TypeError, ValueError):
                slide_transition_dur = None
        slide_css = (slide.get("css") or "").strip()
        slide_html = (slide.get("html") or "").strip()

        if contract_v2:
            if slide.get("_reserved_class"):
                raise ValueError("Contract 2 reserves oil- class names for shell elements")
            slide_html = project_fragment(slide_html, slide_css, pos, total_slides)
            slide_html += render_chrome(theme_cfg.get("chrome", {}), slide, pos, total_slides, canvas_w)

        if slide_css:
            scoped_css = scope_slide_css(slide_css, pos)
            per_slide_css_blocks.append(f"    /* --- Slide {pos} --- */\n{scoped_css}")

        header_snippet = ""
        include_header = slide.get("include_header", True)
        if header_cfg and include_header and "<header" not in slide_html.lower():
            header_snippet = _build_header_html(header_cfg, pos, total_slides) + "\n"

        active_cls = " is-active" if pos == 1 else ""
        tier_attr = f' data-tier="{html_lib.escape(slide_tier, quote=True)}"' if slide_tier else ""
        trans_attr = (
            f' data-transition="{html_lib.escape(slide_transition, quote=True)}"'
            if slide_transition != "auto"
            else ""
        )
        trans_dur_attr = f' data-transition-dur="{slide_transition_dur}"' if slide_transition_dur is not None else ""
        # Keep data-bg strictly as the solid fallback hex color so outer viewport letterbox never stretches artwork
        data_bg_attr = html_lib.escape(slide_bg_hex, quote=True)
        pol_attr = html_lib.escape(slide_polarity, quote=True)

        if slide_bg_image:
            escaped_url = _escape_css_url(slide_bg_image)
            bg_style = f"{slide_bg_hex} url('{escaped_url}') center / cover no-repeat"
        else:
            bg_style = slide_bg
        bg_style_attr = _escape_double_quoted_attr(bg_style)

        section = (
            f'      <section class="slide{active_cls}" data-slide="{pos}" '
            f'data-bg="{data_bg_attr}" data-polarity="{pol_attr}"{tier_attr}{trans_attr}{trans_dur_attr} '
            f'style="background: {bg_style_attr};">\n'
            f"{header_snippet}"
            f"{slide_html}\n"
            f"      </section>"
        )
        slide_sections.append(section)

    global_css_section = f"\n    /* === Theme Global CSS === */\n{global_css}\n" if global_css else ""
    slides_css_section = ("\n    /* === Per-Slide CSS === */\n" + "\n\n".join(per_slide_css_blocks) + "\n") if per_slide_css_blocks else ""
    sections_html = "\n".join(slide_sections)
    escaped_title = html_lib.escape(deck_title)
    escaped_bg = html_lib.escape(default_bg_hex, quote=True)
    resolved_lang = resolve_deck_lang(slides, title=deck_title, theme=theme_cfg, lang=lang)
    escaped_lang = html_lib.escape(resolved_lang, quote=True)

    document = f"""<!DOCTYPE html>
<html lang="{escaped_lang}">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{escaped_title}</title>
  <link rel="icon" href="data:," />
  <style>
{font_face_css}

    :root {{
{root_block}
    }}

    *, *::before, *::after {{
      box-sizing: border-box;
    }}

    html, body {{
      width: 100vw;
      height: 100vh;
      margin: 0;
      padding: 0;
      overflow: hidden;
      background: {default_bg_hex};
      color: var(--ink);
      font-family: var(--font-sans);
      -webkit-font-smoothing: antialiased;
      -moz-osx-font-smoothing: grayscale;
      box-shadow: none;
    }}

    {body_child}.deck-viewport {{
      position: relative;
      width: 100vw;
      height: 100vh;
      overflow: hidden;
    }}

    {main_child}.deck-stage {{
      position: absolute;
      left: 50%;
      top: 50%;
      width: {canvas_w}px;
      height: {canvas_h}px;
      transform: translate(-50%, -50%){stage_fit};
      transform-origin: center center;
      overflow: hidden;
      box-shadow: none;
    }}

    {stage_child}.slide {{
      position: absolute;
      inset: 0;
      width: {canvas_w}px;
      height: {canvas_h}px;
      display: none;
      overflow: hidden;
    }}

    {stage_child}.slide.is-active {{
      display: block;
      z-index: 2;
    }}

    {stage_child}.slide.is-leaving {{
      display: block;
      z-index: 1;
      pointer-events: none;
    }}

    {stage_child}.slide.is-entering {{
      display: block;
      z-index: 3;
    }}

    {stage_child}.deck-morph-underlay {{
      position: absolute;
      inset: 0;
      width: {canvas_w}px;
      height: {canvas_h}px;
      z-index: 0;
      pointer-events: none;
    }}

    .is-step-hidden {{
      opacity: 0 !important;
      pointer-events: none !important;
    }}

    body.capture-mode .is-step-hidden {{
      opacity: 1 !important;
      pointer-events: auto !important;
    }}

    body.capture-mode {stage_child}.slide.is-leaving,
    body.capture-mode {stage_child}.deck-morph-underlay {{
      display: none !important;
    }}

    body.capture-mode *,
    body.capture-mode *::before,
    body.capture-mode *::after {{
      animation: none !important;
      transition: none !important;
    }}

{canvas_defaults}

    {body_child}.deck-controls {{
      position: fixed;
      left: 50%;
      transform: translateX(-50%);
      bottom: 20px;
      z-index: 100;
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 6px 10px;
      border-radius: 999px;
      background: rgba(20, 24, 28, 0.56);
      color: #F4F7FB;
      backdrop-filter: blur(8px);
      -webkit-backdrop-filter: blur(8px);
      font-family: var(--font-sans);
      font-size: 13px;
      font-variant-numeric: tabular-nums;
      opacity: 0.72;
      transition: opacity 240ms ease;
      user-select: none;
    }}

    body[data-polarity="light"] {child}.deck-controls {{
      background: rgba(255, 255, 255, 0.76);
      color: #1F2421;
      border: 1px solid rgba(26, 31, 28, 0.12);
    }}

    {body_child}.deck-controls.is-idle {{
      opacity: 0.16;
    }}

    {body_child}.deck-controls:hover {{
      opacity: 1;
    }}

    {body_child}.deck-controls button {{
      border: none;
      background: transparent;
      color: inherit;
      cursor: pointer;
      width: 26px;
      height: 26px;
      border-radius: 50%;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      font-size: 14px;
      padding: 0;
    }}

    {body_child}.deck-controls button:hover {{
      background: rgba(127, 127, 127, 0.18);
    }}

    {body_child}.deck-controls .ctrl-counter {{
      min-width: 54px;
      text-align: center;
      letter-spacing: 0.06em;
    }}

    body.capture-mode {child}.deck-controls,
    body.studio-embed {child}.deck-controls {{
      display: none !important;
    }}

    {body_child}.deck-tapzones {{
      position: fixed;
      inset: 0;
      z-index: 90;
      display: flex;
      pointer-events: none;
    }}

    {tap_child}.deck-tapzone {{
      height: 100%;
      pointer-events: auto;
      touch-action: manipulation;
      -webkit-tap-highlight-color: transparent;
    }}

    {tap_child}.deck-tapzone--prev,
    {tap_child}.deck-tapzone--next {{
      flex: 0 0 28%;
    }}

    {tap_child}.deck-tapzone--mid {{
      flex: 1 1 auto;
      pointer-events: none;
    }}

    @media (hover: hover) and (pointer: fine) {{
      {body_child}.deck-tapzones {{
        display: none !important;
      }}
    }}

    body.capture-mode {child}.deck-tapzones,
    body.studio-embed {child}.deck-tapzones {{
      display: none !important;
    }}

    @page {{
      size: {canvas_w}px {canvas_h}px;
      margin: 0;
    }}

    @media print {{
      *, *::before, *::after {{
        -webkit-print-color-adjust: exact !important;
        print-color-adjust: exact !important;
        animation: none !important;
        transition: none !important;
      }}

      html, body {{
        width: {canvas_w}px !important;
        height: auto !important;
        margin: 0 !important;
        padding: 0 !important;
        overflow: visible !important;
        background: #FFFFFF !important;
      }}

      {body_child}.deck-viewport {{
        position: static !important;
        width: {canvas_w}px !important;
        height: auto !important;
        overflow: visible !important;
      }}

      {main_child}.deck-stage {{
        position: static !important;
        left: auto !important;
        top: auto !important;
        width: {canvas_w}px !important;
        height: auto !important;
        transform: none !important;
        overflow: visible !important;
      }}

      {stage_child}.slide {{
        position: relative !important;
        inset: auto !important;
        display: block !important;
        width: {canvas_w}px !important;
        height: {canvas_h}px !important;
        opacity: 1 !important;
        visibility: visible !important;
        pointer-events: auto !important;
        overflow: hidden !important;
        break-after: page;
        page-break-after: always;
        break-inside: avoid;
        page-break-inside: avoid;
      }}

      {stage_child}.slide:last-child {{
        break-after: auto;
        page-break-after: auto;
      }}

      .is-step-hidden {{
        opacity: 1 !important;
        pointer-events: auto !important;
      }}

      {body_child}.deck-controls,
      {body_child}.deck-tapzones,
      {stage_child}.deck-morph-underlay {{
        display: none !important;
      }}
    }}
{global_css_section}{slides_css_section}  </style>
</head>
<body data-polarity="{default_polarity}" data-bg="{escaped_bg}" data-motion="{motion_preset}" data-ratio="{ratio_str}" data-canvas="{canvas_w}x{canvas_h}"{contract_attr}{player_attr}>
  <main class="deck-viewport">
    <div class="deck-stage" id="deck-stage">
{sections_html}
    </div>
  </main>
"""
    if not include_player and re.search(r"<script\b", document, re.I):
        raise ValueError("A script-free canvas cannot contain fragment scripts")
    if include_player:
        document += _offline_player(total_slides, canvas_w, canvas_h, contract_v2)
    return document + "</body>\n</html>\n"


def _offline_player(total_slides: int, canvas_w: int, canvas_h: int, contract_v2: bool) -> str:
    direct = ":scope > " if contract_v2 else ""
    return f"""
  <div class="deck-tapzones" id="deck-tapzones" aria-hidden="true">
    <div class="deck-tapzone deck-tapzone--prev" id="deck-tap-prev"></div>
    <div class="deck-tapzone deck-tapzone--mid"></div>
    <div class="deck-tapzone deck-tapzone--next" id="deck-tap-next"></div>
  </div>

  <nav class="deck-controls" id="deck-controls" aria-label="Slide navigation">
    <button type="button" id="deck-prev" aria-label="Previous slide">&#8592;</button>
    <span class="ctrl-counter" id="deck-counter">01 / {total_slides:02d}</span>
    <button type="button" id="deck-next" aria-label="Next slide">&#8594;</button>
  </nav>

  <script>
    (function () {{
      const stage = document.getElementById('deck-stage');
      const controls = document.getElementById('deck-controls');
      const counterEl = document.getElementById('deck-counter');
      const prevBtn = document.getElementById('deck-prev');
      const nextBtn = document.getElementById('deck-next');
      const tapPrev = document.getElementById('deck-tap-prev');
      const tapNext = document.getElementById('deck-tap-next');
      const slides = Array.from(stage.querySelectorAll('{direct}.slide'));
      const total = slides.length;
      let currentIndex = 0;
      let lastNotifiedSlideIndex = -1;
      let idleTimer = null;

      const EASE_OUT_EXPO = 'cubic-bezier(0.22, 1, 0.36, 1)';
      const EASE_CINEMATIC = 'cubic-bezier(0.16, 1, 0.3, 1)';
      const EASE_MORPH = 'cubic-bezier(0.4, 0, 0.2, 1)';
      const MOTION_PRESETS = {{
        none: {{ fade: 0, push: 0, morph: 0, enter: 0, stagger: 0, slideScale: 1,
          auto: 0, autoShift: 0, autoScale: 1, autoEase: EASE_OUT_EXPO }},
        refined: {{ fade: 340, push: 420, morph: 840, enter: 380, stagger: 75, slideScale: 0.996,
          auto: 380, autoShift: 20, autoScale: 1, autoEase: EASE_OUT_EXPO }},
        cinematic: {{ fade: 460, push: 540, morph: 1040, enter: 480, stagger: 95, slideScale: 0.988,
          auto: 520, autoShift: 44, autoScale: 0.985, autoEase: EASE_CINEMATIC }},
      }};

      let activeAnimations = [];
      let cleanupCallbacks = [];
      let settleTimer = null;
      let clickGroups = [];
      let clickStepIndex = 0;

      function getMotionPreset() {{
        const raw = (document.body.getAttribute('data-motion') || 'none').trim().toLowerCase();
        return Object.prototype.hasOwnProperty.call(MOTION_PRESETS, raw) ? raw : 'none';
      }}

      function isMotionDisabled() {{
        if (document.body.classList.contains('capture-mode')) return true;
        if (getMotionPreset() === 'none') return true;
        try {{
          if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {{
            return true;
          }}
        }} catch (_e) {{}}
        return false;
      }}

      function trackAnim(anim) {{
        if (anim) activeAnimations.push(anim);
        return anim;
      }}

      function addCleanup(fn) {{
        if (typeof fn === 'function') cleanupCallbacks.push(fn);
      }}

      function settleAll() {{
        if (settleTimer) {{
          clearTimeout(settleTimer);
          settleTimer = null;
        }}
        const anims = activeAnimations.splice(0);
        for (let i = 0; i < anims.length; i++) {{
          try {{ anims[i].cancel(); }} catch (_e) {{}}
        }}
        const fns = cleanupCallbacks.splice(0);
        for (let i = fns.length - 1; i >= 0; i--) {{
          try {{ fns[i](); }} catch (_e) {{}}
        }}
        slides.forEach((el) => {{
          el.classList.remove('is-leaving', 'is-entering');
        }});
        stage.querySelectorAll('{direct}.deck-morph-underlay').forEach((n) => n.remove());
      }}

      function fitStage() {{
        const s = Math.min(window.innerWidth / {canvas_w}, window.innerHeight / {canvas_h});
        stage.style.transform = `translate(-50%, -50%) scale(${{s}})`;
      }}

      function formatCounter(idx) {{
        const cur = String(idx + 1).padStart(2, '0');
        const tot = String(total).padStart(2, '0');
        return `${{cur}} / ${{tot}}`;
      }}

      function getStageCoords(el) {{
        const sr = stage.getBoundingClientRect();
        const r = el.getBoundingClientRect();
        const sx = sr.width > 0 ? {canvas_w} / sr.width : 1;
        const sy = sr.height > 0 ? {canvas_h} / sr.height : 1;
        const x = (r.left - sr.left) * sx;
        const y = (r.top - sr.top) * sy;
        const w = r.width * sx;
        const h = r.height * sy;
        return {{ x, y, w, h, cx: x + w * 0.5, cy: y + h * 0.5 }};
      }}

      function collectMorphMap(slideEl) {{
        const map = new Map();
        if (!slideEl) return map;
        const nodes = slideEl.querySelectorAll('[data-morph-id]');
        for (let i = 0; i < nodes.length; i++) {{
          const node = nodes[i];
          const id = (node.getAttribute('data-morph-id') || '').trim();
          if (!id || map.has(id) || isSharedChrome(node)) continue;
          const cs = getComputedStyle(node);
          if (cs.display === 'none' || cs.visibility === 'hidden') continue;
          map.set(id, node);
        }}
        return map;
      }}

      function isPureTextElement(el) {{
        const tag = (el.tagName || '').toUpperCase();
        if (!['H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'P', 'SPAN', 'LABEL', 'LI'].includes(tag)) return false;
        const cs = getComputedStyle(el);
        const bg = cs.backgroundColor || '';
        const hasBg = bg && bg !== 'transparent' && !/^rgba\\([^)]*,\\s*0(?:\\.0+)?\\s*\\)$/i.test(bg);
        const hasBgImg = cs.backgroundImage && cs.backgroundImage !== 'none';
        const hasBorder = (parseFloat(cs.borderTopWidth) || 0) > 0.5 || (parseFloat(cs.borderBottomWidth) || 0) > 0.5;
        return !hasBg && !hasBgImg && !hasBorder;
      }}

      function buildEntranceKeyframes(el, kind) {{
        const cs = getComputedStyle(el);
        const baseTf = cs.transform && cs.transform !== 'none' ? cs.transform : '';
        const targetOp = parseFloat(cs.opacity || '1');
        const endTf = baseTf || 'translate3d(0, 0, 0)';
        const joinTf = (prefix) => (baseTf ? `${{prefix}} ${{baseTf}}` : prefix);
        if (kind === 'fade') {{
          return [{{ opacity: 0 }}, {{ opacity: targetOp }}];
        }}
        if (kind === 'float-left') {{
          return [
            {{ opacity: 0, transform: joinTf('translate3d(26px, 0, 0)') }},
            {{ opacity: targetOp, transform: endTf }},
          ];
        }}
        if (kind === 'scale-in') {{
          return [
            {{ opacity: 0, transform: joinTf('scale(0.95)') }},
            {{ opacity: targetOp, transform: endTf }},
          ];
        }}
        if (kind === 'wipe') {{
          return [
            {{ clipPath: 'inset(0 100% 0 0)', opacity: Math.min(targetOp, 0.2) }},
            {{ clipPath: 'inset(0 0 0 0)', opacity: targetOp }},
          ];
        }}
        // Default: subtle refined float-up
        return [
          {{ opacity: 0, transform: joinTf('translate3d(0, 18px, 0)') }},
          {{ opacity: targetOp, transform: endTf }},
        ];
      }}

      function isFullBleedBackdrop(el) {{
        if (!el || el.nodeType !== 1) return false;
        const cls = typeof el.className === 'string' ? el.className : '';
        if (/(^|\\s)(s\\d+-bg|slide-bg|bg-layer|plate|backdrop)(\\s|$)/i.test(cls)) return true;
        const c = getStageCoords(el);
        return c.w >= 1840 && c.h >= 1000 && el.tagName.toUpperCase() === 'IMG';
      }}

      function collectAutoEntranceTargets(slideEl, morphMatchedSet) {{
        let container = slideEl;
        const direct = Array.from(slideEl.children).filter((ch) => {{
          const tag = ch.tagName.toUpperCase();
          if (isSharedChrome(ch) || tag === 'HEADER' || ch.classList.contains('slide-header')) return false;
          if (tag === 'SCRIPT' || tag === 'STYLE') return false;
          if (isFullBleedBackdrop(ch)) return false;
          return true;
        }});
        // Unwrap single full-canvas wrapper (e.g. <div class="pg">)
        if (direct.length === 1 && direct[0].children.length >= 2) {{
          const c = getStageCoords(direct[0]);
          if (c.w >= 1400 && c.h >= 700 && !direct[0].hasAttribute('data-morph-id')) {{
            container = direct[0];
          }}
        }}
        const candidates = Array.from(container.children).filter((ch) => {{
          const tag = ch.tagName.toUpperCase();
          if (isSharedChrome(ch) || tag === 'HEADER' || ch.classList.contains('slide-header')) return false;
          if (tag === 'SCRIPT' || tag === 'STYLE') return false;
          if (ch.getAttribute('data-anim') === 'none' || isClickStep(ch)) return false;
          if (isFullBleedBackdrop(ch)) return false;
          if (morphMatchedSet.has(ch)) return false;
          for (const m of morphMatchedSet) {{
            if (ch.contains(m) || m.contains(ch)) return false;
          }}
          const cs = getComputedStyle(ch);
          if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') <= 0.01) return false;
          const r = getStageCoords(ch);
          return r.w > 4 && r.h > 4;
        }});
        if (!candidates.length) return [];
        const sorted = candidates
          .map((el) => ({{ el, y: getStageCoords(el).y }}))
          .sort((a, b) => a.y - b.y)
          .slice(0, 6);
        // Group into at most 3 calm reading tiers
        const minY = sorted[0].y;
        const maxY = sorted[sorted.length - 1].y;
        const span = Math.max(1, maxY - minY);
        return sorted.map((item) => {{
          const tier = span < 120 ? 1 : Math.min(3, Math.floor(((item.y - minY) / span) * 2.4) + 1);
          return {{ el: item.el, kind: 'float-up', order: tier, delay: null, dur: null }};
        }});
      }}

      function isSharedChrome(el) {{
        const selector = '[data-oil-owned=chrome]';
        return !!(el.closest(selector) || el.querySelector(selector));
      }}

      function isClickStep(el) {{
        const trigger = el.getAttribute('data-anim-trigger') ?? el.getAttribute('data-trigger') ?? 'auto';
        return trigger.trim().toLowerCase() === 'click';
      }}

      function setupClickSteps(slideEl, revealAll) {{
        clickGroups = [];
        clickStepIndex = 0;
        slides.forEach((s) => {{
          s.querySelectorAll('.is-step-hidden').forEach((n) => n.classList.remove('is-step-hidden'));
        }});
        if (!slideEl || revealAll || isMotionDisabled()) return;
        const rawClickEls = Array.from(slideEl.querySelectorAll('[data-anim-trigger], [data-trigger]')).filter(
          (el) => !isSharedChrome(el) && isClickStep(el) && (el.getAttribute('data-anim') || 'float-up').trim().toLowerCase() !== 'none'
        );
        if (!rawClickEls.length) return;
        const byOrder = new Map();
        rawClickEls.forEach((el, idx) => {{
          const ord = parseInt(el.getAttribute('data-anim-order') || '', 10);
          const key = Number.isFinite(ord) ? ord : idx + 1;
          if (!byOrder.has(key)) byOrder.set(key, []);
          byOrder.get(key).push(el);
          el.classList.add('is-step-hidden');
        }});
        const keys = Array.from(byOrder.keys()).sort((a, b) => a - b);
        clickGroups = keys.map((k) => byOrder.get(k));
      }}

      function revealClickGroup(group) {{
        const cfg = MOTION_PRESETS[getMotionPreset()];
        group.forEach((el, idx) => {{
          el.classList.remove('is-step-hidden');
          if (typeof el.animate !== 'function' || isMotionDisabled()) return;
          const kind = (el.getAttribute('data-anim') || 'float-up').trim().toLowerCase();
          const durAttr = parseInt(el.getAttribute('data-anim-dur') || '', 10);
          const dur = Number.isFinite(durAttr) ? Math.max(120, Math.min(1400, durAttr)) : cfg.enter;
          const delay = idx * Math.round(cfg.stagger * 0.7);
          const anim = trackAnim(
            el.animate(buildEntranceKeyframes(el, kind), {{
              duration: dur,
              delay,
              easing: EASE_OUT_EXPO,
              fill: 'both',
            }})
          );
          if (anim) {{
            anim.onfinish = () => {{
              try {{ anim.cancel(); }} catch (_e) {{}}
            }};
          }}
        }});
      }}

      function runSlideEntrances(slideEl, morphMatchedSet, baseDelayMs) {{
        if (!slideEl || isMotionDisabled() || typeof slideEl.animate !== 'function') return 0;
        const cfg = MOTION_PRESETS[getMotionPreset()];
        const explicitAll = Array.from(slideEl.querySelectorAll('[data-anim]')).filter(el => !isSharedChrome(el));
        let items = [];
        if (explicitAll.length > 0) {{
          explicitAll.forEach((el, idx) => {{
            const kind = (el.getAttribute('data-anim') || '').trim().toLowerCase();
            if (!kind || kind === 'none') return;
            if (isClickStep(el)) return;
            if (morphMatchedSet.has(el)) return;
            for (const m of morphMatchedSet) {{
              if (el.contains(m)) return;
            }}
            const ord = parseInt(el.getAttribute('data-anim-order') || '', 10);
            const delayAttr = parseInt(el.getAttribute('data-anim-delay') || '', 10);
            const durAttr = parseInt(el.getAttribute('data-anim-dur') || '', 10);
            items.push({{
              el,
              kind,
              order: Number.isFinite(ord) ? Math.max(1, ord) : Math.min(3, idx + 1),
              delay: Number.isFinite(delayAttr) ? Math.max(0, delayAttr) : null,
              dur: Number.isFinite(durAttr) ? Math.max(120, Math.min(1400, durAttr)) : null,
            }});
          }});
        }} else {{
          items = collectAutoEntranceTargets(slideEl, morphMatchedSet);
        }}
        if (!items.length) return 0;

        let maxEnd = 0;
        items.forEach((item) => {{
          const delay = item.delay !== null ? baseDelayMs + item.delay : baseDelayMs + (item.order - 1) * cfg.stagger;
          const dur = item.dur !== null ? item.dur : cfg.enter;
          maxEnd = Math.max(maxEnd, delay + dur);
          const anim = trackAnim(
            item.el.animate(buildEntranceKeyframes(item.el, item.kind), {{
              duration: dur,
              delay,
              easing: EASE_OUT_EXPO,
              fill: 'both',
            }})
          );
          if (anim) {{
            anim.onfinish = () => {{
              try {{ anim.cancel(); }} catch (_e) {{}}
            }};
          }}
        }});
        return maxEnd;
      }}

      function resolveTransition(fromSlide, toSlide) {{
        const preset = getMotionPreset();
        const cfg = MOTION_PRESETS[preset];
        if (!fromSlide || !toSlide || fromSlide === toSlide || isMotionDisabled()) {{
          return {{ type: 'none', dur: 0, pairs: [] }};
        }}
        const fromMap = collectMorphMap(fromSlide);
        const toMap = collectMorphMap(toSlide);
        const pairs = [];
        toMap.forEach((toEl, id) => {{
          if (fromMap.has(id)) {{
            pairs.push({{ id, fromEl: fromMap.get(id), toEl }});
          }}
        }});
        const rawType = (toSlide.getAttribute('data-transition') || 'auto').trim().toLowerCase();
        const rawDur = parseInt(toSlide.getAttribute('data-transition-dur') || '', 10);
        const customDur = Number.isFinite(rawDur) ? Math.max(150, Math.min(2000, rawDur)) : null;

        if (rawType === 'none') return {{ type: 'none', dur: 0, pairs: [] }};
        if (rawType === 'morph' || (rawType === 'auto' && pairs.length > 0)) {{
          if (pairs.length > 0) {{
            return {{ type: 'morph', dur: customDur || cfg.morph, pairs }};
          }}
          return {{ type: 'fade', dur: customDur || cfg.fade, pairs: [] }};
        }}
        if (rawType === 'auto') {{
          return {{ type: 'auto', dur: customDur || cfg.auto, pairs: [] }};
        }}
        if (rawType === 'push') {{
          return {{ type: 'push', dur: customDur || cfg.push, pairs: [] }};
        }}
        return {{ type: 'fade', dur: customDur || cfg.fade, pairs: [] }};
      }}

      function applySlideChrome(active, clamped) {{
        const bg = active.getAttribute('data-bg') || getComputedStyle(active).background || '';
        const pol = active.getAttribute('data-polarity') || 'light';
        if (bg) {{
          document.documentElement.style.background = bg;
          document.body.style.background = bg;
        }}
        document.body.setAttribute('data-polarity', pol);
        if (counterEl) counterEl.textContent = formatCounter(clamped);
        if (window.parent && window.parent !== window && clamped !== lastNotifiedSlideIndex) {{
          lastNotifiedSlideIndex = clamped;
          try {{
            window.parent.postMessage({{ type: 'oil-deck:slide', index: clamped, slide: clamped + 1, total }}, '*');
          }} catch (_e) {{}}
        }}
      }}

      function goTo(index, opts) {{
        if (total === 0) return;
        const options = opts || {{}};
        const clamped = Math.max(0, Math.min(total - 1, index));
        const prevIndex = currentIndex;
        const fromSlide = slides[prevIndex];
        const toSlide = slides[clamped];
        const instant = Boolean(options.instant) || isMotionDisabled() || typeof toSlide.animate !== 'function';
        const direction = typeof options.direction === 'number'
          ? (options.direction >= 0 ? 1 : -1)
          : (clamped >= prevIndex ? 1 : -1);

        settleAll();
        currentIndex = clamped;

        if (instant || !fromSlide || fromSlide === toSlide) {{
          slides.forEach((el, i) => {{
            el.classList.toggle('is-active', i === clamped);
            el.classList.remove('is-leaving', 'is-entering');
          }});
          applySlideChrome(toSlide, clamped);
          const revealSteps = typeof options.revealAll === 'boolean' ? options.revealAll : instant;
          setupClickSteps(toSlide, revealSteps);
          return;
        }}

        // Keep both slides rendered briefly so geometry can be measured for FLIP Morph
        slides.forEach((el, i) => {{
          el.classList.toggle('is-active', i === clamped);
          el.classList.toggle('is-leaving', i === prevIndex);
          el.classList.toggle('is-entering', i === clamped);
        }});
        applySlideChrome(toSlide, clamped);
        setupClickSteps(toSlide, Boolean(options.revealAll));

        const plan = resolveTransition(fromSlide, toSlide);
        const cfg = MOTION_PRESETS[getMotionPreset()];
        const morphMatchedSet = new Set(plan.pairs.map((p) => p.toEl));
        let totalMs = plan.dur;

        if (plan.type === 'morph' && plan.pairs.length > 0) {{
          // 3-layer zero-clone Keynote Magic Move:
          // z0: toSlide background underlay | z1: fromSlide fading out (fromEls hidden) | z2: toSlide transparent bg with real toEls FLIP-gliding
          const underlay = document.createElement('div');
          underlay.className = 'deck-morph-underlay';
          underlay.style.background = toSlide.style.background || getComputedStyle(toSlide).background;
          stage.insertBefore(underlay, stage.firstChild);

          const prevToBg = toSlide.style.background;
          toSlide.style.background = 'transparent';
          addCleanup(() => {{
            toSlide.style.background = prevToBg;
            underlay.remove();
          }});

          plan.pairs.forEach((pair) => {{
            const rFrom = getStageCoords(pair.fromEl);
            const rTo = getStageCoords(pair.toEl);
            if (rFrom.w < 1 || rFrom.h < 1 || rTo.w < 1 || rTo.h < 1) return;

            const csFrom = getComputedStyle(pair.fromEl);
            const csTo = getComputedStyle(pair.toEl);
            const dx = rFrom.cx - rTo.cx;
            const dy = rFrom.cy - rTo.cy;
            let sx = Math.max(0.12, Math.min(8, rFrom.w / rTo.w));
            let sy = Math.max(0.12, Math.min(8, rFrom.h / rTo.h));
            if (isPureTextElement(pair.toEl)) {{
              const u = Math.max(0.25, Math.min(4, rFrom.h / rTo.h));
              sx = u;
              sy = u;
            }}
            const baseTf = csTo.transform && csTo.transform !== 'none' ? csTo.transform : '';
            const fromOp = parseFloat(csFrom.opacity || '1');
            const toOp = parseFloat(csTo.opacity || '1');

            const prevFromVis = pair.fromEl.style.visibility;
            pair.fromEl.style.visibility = 'hidden';
            const prevOrigin = pair.toEl.style.transformOrigin;
            pair.toEl.style.transformOrigin = 'center center';
            addCleanup(() => {{
              pair.fromEl.style.visibility = prevFromVis;
              pair.toEl.style.transformOrigin = prevOrigin;
            }});

            const startFrame = {{
              transform: `translate3d(${{dx.toFixed(2)}}px, ${{dy.toFixed(2)}}px, 0) scale(${{sx.toFixed(4)}}, ${{sy.toFixed(4)}})${{baseTf ? ' ' + baseTf : ''}}`,
              opacity: fromOp,
            }};
            const endFrame = {{
              transform: baseTf || 'translate3d(0, 0, 0) scale(1, 1)',
              opacity: toOp,
            }};
            if (!isPureTextElement(pair.toEl) && csFrom.borderRadius !== csTo.borderRadius) {{
              startFrame.borderRadius = csFrom.borderRadius;
              endFrame.borderRadius = csTo.borderRadius;
            }}
            trackAnim(
              pair.toEl.animate([startFrame, endFrame], {{
                duration: plan.dur,
                easing: EASE_MORPH,
                fill: 'both',
              }})
            );
          }});

          // Cross-fade outgoing slide background & non-morph items
          trackAnim(
            fromSlide.animate([{{ opacity: 1 }}, {{ opacity: 0 }}], {{
              duration: Math.round(plan.dur * 0.48),
              easing: 'ease-out',
              fill: 'both',
            }})
          );

          // Fade in non-morph incoming children slightly after morph starts gliding
          const nonMorphDelay = Math.round(plan.dur * 0.30);
          const nonMorphDur = Math.round(plan.dur * 0.54);
          Array.from(toSlide.children).forEach((ch) => {{
            if (isSharedChrome(ch) || ch.classList.contains('slide-header') || ch.tagName.toUpperCase() === 'HEADER') return;
            if (ch.classList.contains('is-step-hidden')) return;
            if (morphMatchedSet.has(ch)) return;
            for (const m of morphMatchedSet) {{
              if (ch.contains(m)) return;
            }}
            trackAnim(
              ch.animate([{{ opacity: 0 }}, {{ opacity: 1 }}], {{
                duration: nonMorphDur,
                delay: nonMorphDelay,
                easing: EASE_OUT_EXPO,
                fill: 'both',
              }})
            );
          }});

          const entEnd = runSlideEntrances(toSlide, morphMatchedSet, Math.round(plan.dur * 0.38));
          totalMs = Math.max(plan.dur, entEnd);
        }} else if (plan.type === 'push') {{
          const shift = getMotionPreset() === 'cinematic' ? 96 : 64;
          trackAnim(
            fromSlide.animate(
              [
                {{ opacity: 1, transform: 'translate3d(0, 0, 0)' }},
                {{ opacity: 0, transform: `translate3d(${{-direction * shift}}px, 0, 0)` }},
              ],
              {{ duration: plan.dur, easing: EASE_OUT_EXPO, fill: 'both' }}
            )
          );
          trackAnim(
            toSlide.animate(
              [
                {{ opacity: 0, transform: `translate3d(${{direction * shift}}px, 0, 0)` }},
                {{ opacity: 1, transform: 'translate3d(0, 0, 0)' }},
              ],
              {{ duration: plan.dur, easing: EASE_OUT_EXPO, fill: 'both' }}
            )
          );
          const entEnd = runSlideEntrances(toSlide, morphMatchedSet, Math.round(plan.dur * 0.25));
          totalMs = Math.max(plan.dur, entEnd);
        }} else if (plan.type === 'auto' || plan.type === 'fade') {{
          const auto = plan.type === 'auto';
          const scale = auto ? cfg.autoScale : cfg.slideScale;
          const start = auto ? `translate3d(${{direction * cfg.autoShift}}px, 0, 0)` : '';
          const end = auto ? 'translate3d(0, 0, 0)' : '';
          trackAnim(
            fromSlide.animate([{{ opacity: 1 }}, {{ opacity: 0 }}], {{
              duration: Math.round(plan.dur * (auto ? 0.82 : 0.85)),
              easing: 'ease-out',
              fill: 'both',
            }})
          );
          trackAnim(
            toSlide.animate(
              [
                {{ opacity: 0, transform: scale < 1 ? `${{start}} scale(${{scale}})`.trim() : start }},
                {{ opacity: 1, transform: scale < 1 ? `${{end}} scale(1)`.trim() : end }},
              ],
              {{ duration: plan.dur, easing: auto ? cfg.autoEase : EASE_OUT_EXPO, fill: 'both' }}
            )
          );
          const entEnd = runSlideEntrances(toSlide, morphMatchedSet, Math.round(plan.dur * 0.22));
          totalMs = Math.max(plan.dur, entEnd);
        }} else {{
          fromSlide.classList.remove('is-leaving');
          toSlide.classList.remove('is-entering');
          const entEnd = runSlideEntrances(toSlide, morphMatchedSet, 0);
          totalMs = entEnd;
        }}

        settleTimer = setTimeout(() => {{
          settleAll();
        }}, Math.max(60, totalMs + 32));
      }}

      function hasNextStep() {{
        return clickStepIndex < clickGroups.length;
      }}

      function stepForward() {{
        if (!hasNextStep()) return false;
        const group = clickGroups[clickStepIndex++];
        revealClickGroup(group);
        return true;
      }}

      function stepBackward() {{
        if (clickStepIndex <= 0) return false;
        clickStepIndex -= 1;
        const group = clickGroups[clickStepIndex];
        group.forEach((el) => el.classList.add('is-step-hidden'));
        return true;
      }}

      function next() {{
        if (stepForward()) return;
        if (currentIndex < total - 1) goTo(currentIndex + 1, {{ direction: 1 }});
      }}

      function prev() {{
        if (stepBackward()) return;
        if (currentIndex > 0) goTo(currentIndex - 1, {{ direction: -1, revealAll: true }});
      }}

      function replay() {{
        const active = slides[currentIndex];
        if (!active || isMotionDisabled()) return;
        settleAll();
        setupClickSteps(active, false);
        const entEnd = runSlideEntrances(active, new Set(), 0);
        if (entEnd > 0) {{
          settleTimer = setTimeout(() => settleAll(), entEnd + 32);
        }}
      }}

      function setMotionPreset(preset) {{
        const norm = String(preset || 'none').trim().toLowerCase();
        const nextPreset = Object.prototype.hasOwnProperty.call(MOTION_PRESETS, norm) ? norm : 'none';
        document.body.setAttribute('data-motion', nextPreset);
        if (nextPreset === 'none') {{
          settleAll();
          setupClickSteps(slides[currentIndex], true);
        }}
        return nextPreset;
      }}

      function pokeControls() {{
        if (!controls) return;
        controls.classList.remove('is-idle');
        if (idleTimer) clearTimeout(idleTimer);
        idleTimer = setTimeout(() => controls.classList.add('is-idle'), 2400);
      }}

      const params = new URLSearchParams(window.location.search);
      const slideParam = params.get('slide');
      if (slideParam !== null) {{
        document.body.classList.add('capture-mode');
        const parsed = parseInt(slideParam, 10);
        if (!Number.isNaN(parsed) && parsed >= 1 && parsed <= total) {{
          currentIndex = parsed - 1;
        }}
      }}

      fitStage();
      goTo(currentIndex, {{ instant: true }});
      if (!isMotionDisabled() && slides[currentIndex]) {{
        setupClickSteps(slides[currentIndex], false);
        const initEnd = runSlideEntrances(slides[currentIndex], new Set(), 60);
        if (initEnd > 0) {{
          settleTimer = setTimeout(() => settleAll(), initEnd + 32);
        }}
      }}
      pokeControls();

      window.addEventListener('resize', fitStage);
      window.addEventListener('mousemove', pokeControls, {{ passive: true }});
      window.addEventListener('beforeprint', () => {{
        settleAll();
        setupClickSteps(null, true);
      }});

      let lastSwipeAt = 0;
      let touchStartX = 0;
      let touchStartY = 0;
      let touchTracking = false;

      if (prevBtn) prevBtn.addEventListener('click', (e) => {{ e.stopPropagation(); prev(); }});
      if (nextBtn) nextBtn.addEventListener('click', (e) => {{ e.stopPropagation(); next(); }});
      if (tapPrev) tapPrev.addEventListener('click', (e) => {{
        e.stopPropagation();
        if (Date.now() - lastSwipeAt < 350) return;
        if (document.body.classList.contains('capture-mode') || document.body.classList.contains('studio-embed')) return;
        prev();
      }});
      if (tapNext) tapNext.addEventListener('click', (e) => {{
        e.stopPropagation();
        if (Date.now() - lastSwipeAt < 350) return;
        if (document.body.classList.contains('capture-mode') || document.body.classList.contains('studio-embed')) return;
        next();
      }});

      document.addEventListener('touchstart', (e) => {{
        if (document.body.classList.contains('capture-mode') || document.body.classList.contains('studio-embed')) return;
        if (e.target && e.target.closest && e.target.closest('button, a, input, textarea, [contenteditable="true"], .deck-controls')) return;
        if (!e.touches || e.touches.length !== 1) {{
          touchTracking = false;
          return;
        }}
        touchStartX = e.touches[0].clientX;
        touchStartY = e.touches[0].clientY;
        touchTracking = true;
      }}, {{ passive: true }});
      document.addEventListener('touchend', (e) => {{
        if (!touchTracking) return;
        touchTracking = false;
        if (document.body.classList.contains('capture-mode') || document.body.classList.contains('studio-embed')) return;
        if (!e.changedTouches || e.changedTouches.length !== 1) return;
        const dx = e.changedTouches[0].clientX - touchStartX;
        const dy = e.changedTouches[0].clientY - touchStartY;
        if (Math.abs(dx) >= 48 && Math.abs(dx) > Math.abs(dy) * 1.2) {{
          lastSwipeAt = Date.now();
          if (dx < 0) next();
          else prev();
        }}
      }}, {{ passive: true }});

      document.addEventListener('keydown', (e) => {{
        if (document.body.classList.contains('capture-mode') || document.body.classList.contains('studio-embed')) return;
        const tag = (e.target && e.target.tagName || '').toLowerCase();
        if (tag === 'input' || tag === 'textarea' || (e.target && e.target.isContentEditable)) return;
        if (e.key === 'ArrowRight' || e.key === 'ArrowDown' || e.key === 'PageDown' || e.key === ' ') {{
          e.preventDefault();
          next();
        }} else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp' || e.key === 'PageUp') {{
          e.preventDefault();
          prev();
        }} else if (e.key === 'Home') {{
          e.preventDefault();
          goTo(0, {{ direction: -1 }});
        }} else if (e.key === 'End') {{
          e.preventDefault();
          goTo(total - 1, {{ direction: 1 }});
        }} else if (/^[1-9]$/.test(e.key)) {{
          const n = parseInt(e.key, 10) - 1;
          if (n < total) goTo(n);
        }}
      }});

      document.addEventListener('click', (e) => {{
        if (Date.now() - lastSwipeAt < 350) return;
        if (document.body.classList.contains('capture-mode') || document.body.classList.contains('studio-embed')) return;
        if (e.target && e.target.closest && e.target.closest('button, a, input, textarea, [contenteditable="true"], .deck-controls, .deck-tapzones')) return;
        const ratio = e.clientX / Math.max(1, window.innerWidth);
        if (ratio < 0.25) prev();
        else next();
      }});

      window.addEventListener('message', (e) => {{
        if (window.parent && window.parent !== window && e.source !== window.parent) return;
        const msg = e && e.data;
        if (!msg || typeof msg !== 'object') return;
        if (msg.type === 'oil-deck:go') {{
          let targetIdx = null;
          if (typeof msg.index === 'number' && Number.isFinite(msg.index)) {{
            targetIdx = Math.trunc(msg.index);
          }} else if (typeof msg.slide === 'number' && Number.isFinite(msg.slide)) {{
            targetIdx = Math.trunc(msg.slide) - 1;
          }}
          if (targetIdx !== null && total > 0) {{
            const clampedTarget = Math.max(0, Math.min(total - 1, targetIdx));
            if (clampedTarget === currentIndex) return;
            if (clampedTarget === targetIdx) {{
              lastNotifiedSlideIndex = clampedTarget;
            }}
            goTo(clampedTarget, {{ instant: Boolean(msg.instant) }});
          }}
        }} else if (msg.type === 'oil-deck:next') {{
          next();
        }} else if (msg.type === 'oil-deck:prev') {{
          prev();
        }}
      }});

      window.deckApi = {{
        version: 2,
        goTo: (n, opts) => goTo((n || 1) - 1, opts),
        next,
        prev,
        stepForward,
        stepBackward,
        hasNextStep,
        replay,
        settle: settleAll,
        getMotionPreset,
        setMotionPreset,
        current: () => currentIndex + 1,
        count: () => total,
      }};
    }})();
  </script>
"""


def _publish_deck(path: Path, markup: str, slide_count: int) -> int:
    """Validate the generated shell and publish only a complete, flushed candidate."""
    if not (
        markup.startswith("<!DOCTYPE html>")
        and '<div class="deck-stage" id="deck-stage">' in markup
        and markup.count('<section class="slide') >= slide_count > 0
        and markup.count("</section>") >= slide_count
        and markup.rstrip().endswith("</body>\n</html>")
    ):
        raise ValueError("Incomplete HTML deck, refusing to replace the current file.")
    data = markup.encode("utf-8")
    out = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".deck-", suffix=".tmp", delete=False)
    candidate = Path(out.name)
    try:
        with out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        if candidate.stat().st_size != len(data):
            raise OSError("Incomplete deck write")
        if path.exists():
            candidate.chmod(path.stat().st_mode & 0o777)
        os.replace(candidate, path)
    except BaseException:
        candidate.unlink(missing_ok=True)
        raise
    return len(data)


def compose_deck_file(
    slides: list[dict[str, Any]],
    out_path: Path,
    theme: dict[str, Any] | None = None,
    title: str | None = None,
    *,
    ratio: str | None = None,
    width: int | None = None,
    height: int | None = None,
    lang: str | None = None,
    include_player: bool = True,
) -> dict[str, Any]:
    """Assemble and write web/index.html, returning a structured summary with lint warnings."""
    canvas_w, canvas_h, ratio_str = resolve_canvas_dimensions(
        ratio=ratio, width=width, height=height, theme=theme
    )
    resolved_lang = resolve_deck_lang(slides, title=title, theme=theme, lang=lang)
    effective_tokens: dict[str, str] = {}
    html_text = assemble_deck_html(
        _effective_tokens=effective_tokens,
        slides=slides, theme=theme, title=title, ratio=ratio, width=width, height=height, lang=resolved_lang,
        include_player=include_player,
    )
    out_abs = out_path.resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)
    summary = {
        "ok": True,
        "out": str(out_abs),
        "slide_count": len(slides),
        "lang": resolved_lang,
        "canvas": {"width": canvas_w, "height": canvas_h, "ratio": ratio_str},
        "effective_tokens": effective_tokens,
        "lines": len(html_text.splitlines()),
        "warnings": lint_deck_html(html_text, include_player=include_player),
    }
    summary["bytes"] = _publish_deck(out_abs, html_text, len(slides))
    return summary


def load_slide_sources(slides_dir: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Resolve aliases once and keep source paths in the same order as rendered slides."""
    candidates = [
        p
        for p in sorted(slides_dir.iterdir(), key=lambda x: x.name.lower())
        if p.is_file()
        and not p.name.startswith(".")
        and p.name.lower() != "index.html"
        and p.suffix.lower() in (".html", ".htm", ".json")
    ]
    by_number: dict[int, tuple[float, int, Path, dict[str, Any]]] = {}
    for idx, f in enumerate(candidates, start=1):
        m = re.search(r"(\d+)", f.stem)
        default_num = int(m.group(1)) if m else idx
        if f.suffix.lower() == ".json":
            obj = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(obj, dict):
                raise ValueError(f"{f} must contain a JSON object for one slide fragment.")
            if "slide_number" not in obj:
                obj["slide_number"] = default_num
            else:
                obj["slide_number"] = int(obj["slide_number"])
        else:
            obj = parse_slide_fragment_html(f.read_text(encoding="utf-8"), default_slide_number=default_num)
        s_num = int(obj["slide_number"])
        mtime = f.stat().st_mtime
        # If both s1.json and s1.html exist, keep the newest file (preferring .html on equal mtime)
        pref = 1 if f.suffix.lower() in (".html", ".htm") else 0
        prev = by_number.get(s_num)
        if prev is None or (mtime, pref) >= (prev[0], prev[1]):
            by_number[s_num] = (mtime, pref, f, obj)
    return [by_number[k][2:] for k in sorted(by_number)]


def _load_slides_from_dir(slides_dir: Path) -> list[dict[str, Any]]:
    from _slide_transaction import recover_web
    recover_web(slides_dir)
    return [slide for _, slide in load_slide_sources(slides_dir)]


def assemble_from_slides_dir(
    slides_dir: Path,
    out_path: Path,
    *,
    theme_path: Path | None = None,
    title: str | None = None,
    ratio: str | None = None,
    width: int | None = None,
    height: int | None = None,
    lang: str | None = None,
    include_player: bool = True,
) -> dict[str, Any]:
    """Load per-slide `.html`/`.json` files from `slides_dir` + optional `theme.json` and assemble `out_path`."""
    slides_dir_abs = Path(slides_dir).resolve()
    if not slides_dir_abs.is_dir():
        raise FileNotFoundError(f"Slides directory not found: {slides_dir}")
    slides = _load_slides_from_dir(slides_dir_abs)
    if not slides:
        raise ValueError(f"No slide fragments found in {slides_dir}")
    theme: dict[str, Any] = {}
    if theme_path is not None:
        tp = Path(theme_path)
        if tp.is_file():
            loaded = json.loads(tp.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                theme = loaded
    return compose_deck_file(
        slides=slides,
        out_path=out_path,
        theme=theme,
        title=title,
        ratio=ratio,
        width=width,
        height=height,
        lang=lang,
        include_player=include_player,
    )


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
        description="Assemble a seamless HTML presentation (16:9, 3:4, 9:16, 1:1) from compact per-slide fragments."
    )
    parser.add_argument("--input", type=str, default=None, help="JSON file with {title?, ratio?, lang?, theme?, slides:[...]} (or '-' for stdin)")
    parser.add_argument("--slides-dir", type=Path, default=None, help="Directory of per-slide JSON fragments (s1.json..sN.json)")
    parser.add_argument("--theme", type=Path, default=None, help="Optional theme JSON file when using --slides-dir")
    parser.add_argument("--title", type=str, default=None, help="Optional HTML <title> override")
    parser.add_argument(
        "--lang",
        type=str,
        default="auto",
        help="HTML document lang attribute (default: auto -> 'zh-CN' if CJK text detected else 'en', or explicit e.g. 'en', 'zh-CN')",
    )
    parser.add_argument("--ratio", "--aspect-ratio", dest="ratio", type=str, default=None, help="Canvas aspect ratio: 16:9 (default), 3:4, 9:16, 1:1, or WxH")
    parser.add_argument("--width", type=int, default=None, help="Explicit canvas width override (px)")
    parser.add_argument("--height", type=int, default=None, help="Explicit canvas height override (px)")
    parser.add_argument("--no-player", action="store_true", help="Emit a script-free canvas without offline navigation")
    parser.add_argument("--out", type=Path, required=True, help="Output HTML path (e.g. web/index.html)")
    parser.add_argument("--json", action="store_true", help="Print JSON summary to stdout")
    args = parser.parse_args()

    theme: dict[str, Any] = {}
    slides: list[dict[str, Any]] = []
    title: str | None = args.title
    payload_ratio: str | None = None
    payload_w: int | None = None
    payload_h: int | None = None
    payload_lang: str | None = None

    if args.input:
        raw_text = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
        payload = json.loads(raw_text)
        if isinstance(payload, list):
            slides = payload
        elif isinstance(payload, dict):
            slides = list(payload.get("slides") or [])
            theme = dict(payload.get("theme") or {})
            if not title and payload.get("title"):
                title = str(payload["title"])
            if payload.get("lang"):
                payload_lang = str(payload["lang"])
            if payload.get("ratio") or payload.get("aspect_ratio"):
                payload_ratio = str(payload.get("ratio") or payload.get("aspect_ratio"))
            canvas_field = payload.get("canvas")
            if isinstance(canvas_field, dict):
                if canvas_field.get("width") and canvas_field.get("height"):
                    payload_w = int(canvas_field["width"])
                    payload_h = int(canvas_field["height"])
                if not payload_ratio and canvas_field.get("ratio"):
                    payload_ratio = str(canvas_field["ratio"])
            elif isinstance(canvas_field, str) and not payload_ratio:
                payload_ratio = canvas_field
        else:
            print("Error: --input JSON must be an object or array of slides.", file=sys.stderr)
            return 2
    elif args.slides_dir:
        if not args.slides_dir.is_dir():
            print(f"Error: slides directory not found: {args.slides_dir}", file=sys.stderr)
            return 2
        slides = _load_slides_from_dir(args.slides_dir)
        if args.theme and args.theme.is_file():
            theme = json.loads(args.theme.read_text(encoding="utf-8"))
    else:
        print("Error: provide either --input or --slides-dir.", file=sys.stderr)
        return 2

    if not slides:
        print("Error: no slide fragments found.", file=sys.stderr)
        return 2

    effective_lang = args.lang if (args.lang and args.lang.strip().lower() != "auto") else payload_lang
    res = compose_deck_file(
        slides=slides,
        out_path=args.out,
        theme=theme,
        title=title,
        ratio=args.ratio or payload_ratio,
        width=args.width if args.width is not None else payload_w,
        height=args.height if args.height is not None else payload_h,
        lang=effective_lang,
        include_player=not args.no_player,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"deck_shell: ok={res['ok']} slides={res['slide_count']} out={res['out']} ({res['lines']} lines)")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError) as exc:
        error = {"ok": False, "code": "ASSEMBLY_FAILED", "error": str(exc)}
        if isinstance(exc, ThemeError):
            error.update(code="INVALID_THEME", path=exc.path, allowed_keys=exc.allowed_keys)
        if "--json" in sys.argv:
            print(json.dumps(error, ensure_ascii=False))
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
