#!/usr/bin/env python3
"""Visual and structural verification for generated HTML decks and native PPTX files.

Captures headless Chrome/Chromium screenshots of `?slide=1..N`, runs a
programmatic python-pptx structural audit, renders PPTX slides via LibreOffice
(or macOS Keynote PDF export + pdftoppm), and stitches side-by-side comparison sheets.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import html
import http.server
import json
import math
import os
import re
import shutil
import socketserver
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageStat

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import _chrome_checks
import crop_asset as ca
import measure_slide_layout as msl
from reference_images import discover_reference_images, find_baked_reference_embeds


def _load_sibling_module(module_stem: str) -> Any | None:
    cand_res = (Path(__file__).resolve().parent / f"{module_stem}.py").resolve()
    private_name = f"_oil_slide_{module_stem.lstrip('_')}"
    for mod_name in (private_name, module_stem):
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

        spec = importlib.util.spec_from_file_location(private_name, cand_res)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[private_name] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def _load_runtime_utils() -> Any | None:
    return _load_sibling_module("_runtime_utils")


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
    discover_system: bool = False,
) -> Any:
    ru = _load_runtime_utils()
    if ru is not None:
        return ru.launch_chromium(
            playwright_obj,
            headless=headless,
            args=args,
            executable_path=executable_path,
            discover_system=discover_system,
        )
    launch_kwargs: dict[str, Any] = {"headless": headless}
    if args is not None:
        launch_kwargs["args"] = list(args)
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

    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "C:/Program Files/Google/Chrome/Application/chrome.exe",
        "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    ]
    for path in candidates:
        if Path(path).is_file():
            return path
    return None


def find_soffice() -> str | None:
    for candidate in (
        shutil.which("soffice"),
        shutil.which("libreoffice"),
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        "/usr/bin/soffice",
        "/usr/bin/libreoffice",
        "C:/Program Files/LibreOffice/program/soffice.exe",
    ):
        if candidate and Path(candidate).is_file():
            return str(candidate)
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


def _infer_serve_root(html_path: Path, spec_path: Path | None) -> tuple[Path, str]:
    html_abs = html_path.resolve()
    candidates = [html_abs.parent]
    if html_abs.parent.parent != html_abs.parent:
        candidates.append(html_abs.parent.parent)
    if spec_path:
        spec_abs = spec_path.resolve()
        try:
            common = Path(os.path.commonpath([str(html_abs.parent), str(spec_abs.parent)]))
            candidates.append(common)
        except ValueError:
            pass
    # Prefer the ancestor containing both html and assets/ or spec/
    root = html_abs.parent
    for cand in candidates:
        if (cand / "assets").is_dir() or (cand / "spec").is_dir():
            root = cand
            break
    rel_url = html_abs.relative_to(root).as_posix()
    return root, rel_url


def _detect_verify_canvas_size(
    *,
    spec_path: Path | None = None,
    html_path: Path | None = None,
    ref_paths: list[Path | None] | None = None,
    pptx_path: Path | None = None,
    ratio: str | None = None,
    width: int | None = None,
    height: int | None = None,
) -> tuple[int, int]:
    if width is not None and height is not None and int(width) > 0 and int(height) > 0:
        return int(width), int(height)
    if ratio:
        cw, ch, _ = msl.resolve_measure_canvas(1920, 1080, ratio=ratio)
        return cw, ch
    if spec_path and spec_path.is_file():
        try:
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
            if isinstance(spec, dict):
                c = spec.get("canvas")
                if isinstance(c, dict) and c.get("width") and c.get("height"):
                    return int(c["width"]), int(c["height"])
                r_tok = spec.get("ratio") or spec.get("aspect_ratio") or (c.get("ratio") if isinstance(c, dict) else None)
                if r_tok:
                    cw, ch, _ = msl.resolve_measure_canvas(1920, 1080, ratio=str(r_tok))
                    return cw, ch
        except Exception:
            pass
    if html_path and html_path.is_file():
        try:
            txt = html_path.read_text(encoding="utf-8", errors="ignore")
            m_data = re.search(r'\bdata-canvas\s*=\s*["\'](\d+)x(\d+)["\']', txt, re.I)
            if m_data:
                return int(m_data.group(1)), int(m_data.group(2))
            m_ratio = re.search(r'\bdata-ratio\s*=\s*["\']([^"\']+)["\']', txt, re.I)
            if m_ratio:
                cw, ch, _ = msl.resolve_measure_canvas(1920, 1080, ratio=m_ratio.group(1))
                return cw, ch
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
        except Exception:
            pass
    if ref_paths:
        for rp in ref_paths:
            if rp and rp.is_file():
                try:
                    with Image.open(rp) as im:
                        cw, ch, _ = msl.resolve_measure_canvas(im.width, im.height)
                        return cw, ch
                except Exception:
                    pass
    if pptx_path and pptx_path.is_file():
        try:
            from pptx import Presentation

            prs = Presentation(str(pptx_path))
            cw, ch, _ = msl.resolve_measure_canvas(int(prs.slide_width), int(prs.slide_height))
            return cw, ch
        except Exception:
            pass
    return 1920, 1080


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


def _attach_local_font_route_guard(context: Any) -> None:
    """Abort slow/blocked external webfont requests during headless capture; local CJK/Latin fonts are bundled."""
    def _route_handler(route: Any) -> None:
        req = route.request
        req_url = str(getattr(req, "url", "") or "").lower()
        is_local = req_url.startswith(
            ("http://127.0.0.1", "http://localhost", "data:", "blob:", "file:")
        )
        res_type = str(getattr(req, "resource_type", "") or "").lower()
        if not is_local and (
            res_type == "font"
            or any(host in req_url for host in _BLOCKED_EXTERNAL_FONT_HOSTS)
        ):
            route.abort("blockedbyclient")
            return
        route.continue_()

    try:
        context.route("**/*", _route_handler)
    except Exception:
        pass


def _safe_page_screenshot(page: Any, out_path: Path, *, timeout_ms: int = 15000) -> None:
    """Capture viewport screenshot with animations disabled and CDP fallback if Playwright font-wait times out."""
    try:
        try:
            page.screenshot(path=str(out_path), full_page=False, animations="disabled", timeout=timeout_ms)
        except TypeError:
            page.screenshot(path=str(out_path), full_page=False)
        return
    except Exception as exc:
        if "timeout" not in str(exc).lower() and "timeout" not in type(exc).__name__.lower():
            raise
    # Fallback: CDP Page.captureScreenshot grabs the rendered frame directly without blocking on hung webfont promises.
    import base64

    cdp = page.context.new_cdp_session(page)
    try:
        cdp_params: dict[str, Any] = {"format": "png", "fromSurface": True}
        vp = getattr(page, "viewport_size", None)
        if isinstance(vp, dict) and vp.get("width") and vp.get("height"):
            cdp_params["clip"] = {
                "x": 0,
                "y": 0,
                "width": int(vp["width"]),
                "height": int(vp["height"]),
                "scale": 1,
            }
        res = cdp.send("Page.captureScreenshot", cdp_params)
        data_b64 = res.get("data") if isinstance(res, dict) else None
        if not data_b64:
            raise RuntimeError("CDP Page.captureScreenshot returned empty data")
        out_path.write_bytes(base64.b64decode(data_b64))
    finally:
        try:
            cdp.detach()
        except Exception:
            pass


def _srgb_channel_to_linear(channel: float) -> float:
    v = max(0.0, min(1.0, float(channel) / 255.0))
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _wcag_contrast_ratio(
    rgb1: tuple[float, float, float],
    rgb2: tuple[float, float, float],
) -> float:
    l1 = (
        0.2126 * _srgb_channel_to_linear(rgb1[0])
        + 0.7152 * _srgb_channel_to_linear(rgb1[1])
        + 0.0722 * _srgb_channel_to_linear(rgb1[2])
    )
    l2 = (
        0.2126 * _srgb_channel_to_linear(rgb2[0])
        + 0.7152 * _srgb_channel_to_linear(rgb2[1])
        + 0.0722 * _srgb_channel_to_linear(rgb2[2])
    )
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def _rgb_strip_stats(
    samples: list[tuple[int, int, int]],
) -> tuple[tuple[float, float, float], float] | None:
    if not samples:
        return None
    rs = [p[0] for p in samples]
    gs = [p[1] for p in samples]
    bs = [p[2] for p in samples]
    med = (float(statistics.median(rs)), float(statistics.median(gs)), float(statistics.median(bs)))
    if len(samples) < 2:
        return med, 0.0
    max_std = max(statistics.pstdev(rs), statistics.pstdev(gs), statistics.pstdev(bs))
    return med, float(max_std)


def evaluate_rendered_text_contrast(
    shot_path: Path,
    text_boxes: list[dict[str, Any]],
    *,
    canvas_w: int = 1920,
    canvas_h: int = 1080,
    contract: int = 1,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Check rendered-pixel WCAG 2.1 contrast for visible text boxes against their local outer band.

    Legacy blocks below 2.2 and warns below 3.0 for type at least 20px.
    Contract 2 blocks below 3.0 and warns below 4.5 for type under 28px.
    """
    v2 = contract == 2
    blocking_hits: list[dict[str, Any]] = []
    warning_hits: list[dict[str, Any]] = []
    if not text_boxes or not shot_path or not Path(shot_path).is_file():
        return blocking_hits, warning_hits

    try:
        with Image.open(shot_path) as raw_im:
            rgb_im = raw_im.convert("RGB")
            img_w, img_h = rgb_im.size
            px = rgb_im.load()
    except Exception:
        return blocking_hits, warning_hits

    if img_w < 8 or img_h < 8:
        return blocking_hits, warning_hits

    sx = img_w / float(max(1, canvas_w))
    sy = img_h / float(max(1, canvas_h))

    for tb in text_boxes:
        if not isinstance(tb, dict):
            continue
        if tb.get("isSlotPlaceholder") or (v2 and tb.get("contrastSkip")):
            continue
        text = str(tb.get("text") or "").strip()
        if not text:
            continue
        color_rgb = tb.get("colorRgb")
        if not isinstance(color_rgb, (list, tuple)) or len(color_rgb) < 3:
            continue
        try:
            tr, tg, tb_c = float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2])
            x = float(tb.get("x", 0.0))
            y = float(tb.get("y", 0.0))
            w = float(tb.get("w", 0.0))
            h = float(tb.get("h", 0.0))
            font_size = float(tb.get("fontSize", 0.0))
            alpha = max(0.0, min(1.0, float(tb.get("alpha", 1.0))))
        except (TypeError, ValueError):
            continue

        if font_size <= 0 or (not v2 and font_size < 12) or w < 4.0 or h < 4.0:
            continue
        if x + w <= 0.0 or y + h <= 0.0 or x >= canvas_w or y >= canvas_h:
            continue

        cx0 = max(0.0, x)
        cy0 = max(0.0, y)
        cx1 = min(float(canvas_w), x + w)
        cy1 = min(float(canvas_h), y + h)
        eff_w = cx1 - cx0
        eff_h = cy1 - cy0
        if eff_w < 4.0 or eff_h < 4.0:
            continue

        ty0 = max(0, min(img_h - 1, int(round(cy0 * sy))))
        ty1 = max(ty0 + 1, min(img_h, int(round(cy1 * sy))))

        if eff_w < 160.0:
            n_segs = 1
        elif eff_w < 360.0:
            n_segs = 2
        else:
            n_segs = 3

        worst_contrast: float | None = None
        worst_bg: tuple[float, float, float] | None = None
        worst_seg_idx = 0

        for seg_idx in range(n_segs):
            seg_x0 = max(0, min(img_w - 1, int(round((cx0 + eff_w * seg_idx / n_segs) * sx))))
            seg_x1 = max(seg_x0 + 1, min(img_w, int(round((cx0 + eff_w * (seg_idx + 1) / n_segs) * sx))))
            col_step = max(1, (seg_x1 - seg_x0) // 40)

            top_rows = range(max(0, ty0 - 6), max(0, ty0 - 1))
            bot_rows = range(min(img_h, ty1 + 2), min(img_h, ty1 + 7))

            top_samples = [px[xx, yy] for yy in top_rows for xx in range(seg_x0, seg_x1, col_step)]
            bot_samples = [px[xx, yy] for yy in bot_rows for xx in range(seg_x0, seg_x1, col_step)]

            if not top_samples and not bot_samples:
                row_step = max(1, (ty1 - ty0) // 20)
                left_cols = range(max(0, seg_x0 - 5), max(0, seg_x0 - 1))
                right_cols = range(min(img_w, seg_x1 + 2), min(img_w, seg_x1 + 6))
                top_samples = [px[xx, yy] for yy in range(ty0, ty1, row_step) for xx in left_cols]
                bot_samples = [px[xx, yy] for yy in range(ty0, ty1, row_step) for xx in right_cols]

            combined = top_samples + bot_samples
            if not combined:
                continue

            comb_stat = _rgb_strip_stats(combined)
            top_stat = _rgb_strip_stats(top_samples)
            bot_stat = _rgb_strip_stats(bot_samples)

            bg_med: tuple[float, float, float] | None = None
            if comb_stat is not None and comb_stat[1] < 36.0:
                bg_med = comb_stat[0]
            elif top_stat is not None and bot_stat is not None:
                top_ok = top_stat[1] < 36.0
                bot_ok = bot_stat[1] < 36.0
                if top_ok and not bot_ok:
                    bg_med = top_stat[0]
                elif bot_ok and not top_ok:
                    bg_med = bot_stat[0]
                elif top_ok and bot_ok:
                    # Text straddles a sharp horizontal seam (e.g. tight card header): use higher-contrast side.
                    t_eff = (
                        tr * alpha + top_stat[0][0] * (1.0 - alpha),
                        tg * alpha + top_stat[0][1] * (1.0 - alpha),
                        tb_c * alpha + top_stat[0][2] * (1.0 - alpha),
                    )
                    b_eff = (
                        tr * alpha + bot_stat[0][0] * (1.0 - alpha),
                        tg * alpha + bot_stat[0][1] * (1.0 - alpha),
                        tb_c * alpha + bot_stat[0][2] * (1.0 - alpha),
                    )
                    bg_med = (
                        top_stat[0]
                        if _wcag_contrast_ratio(t_eff, top_stat[0]) >= _wcag_contrast_ratio(b_eff, bot_stat[0])
                        else bot_stat[0]
                    )
            elif top_stat is not None and top_stat[1] < 36.0:
                bg_med = top_stat[0]
            elif bot_stat is not None and bot_stat[1] < 36.0:
                bg_med = bot_stat[0]

            if bg_med is None:
                continue

            eff_text = (
                tr * alpha + bg_med[0] * (1.0 - alpha),
                tg * alpha + bg_med[1] * (1.0 - alpha),
                tb_c * alpha + bg_med[2] * (1.0 - alpha),
            )
            contrast = _wcag_contrast_ratio(eff_text, bg_med)

            # Guard against tight high-contrast pills/badges where the 2..6px outer band steps
            # outside the badge onto the slide canvas: if >=25% of pixels inside the text box
            # already provide >=3.0:1 contrast against the text color, it sits on a local badge.
            if contrast < 3.0:
                ix_step = max(1, (seg_x1 - seg_x0) // 20)
                iy_step = max(1, (ty1 - ty0) // 12)
                inner_total = 0
                inner_high = 0
                for yy in range(ty0, ty1, iy_step):
                    for xx in range(seg_x0, seg_x1, ix_step):
                        inner_total += 1
                        bg_px = px[xx, yy]
                        if alpha < 0.999:
                            fg_eff = (
                                tr * alpha + bg_px[0] * (1.0 - alpha),
                                tg * alpha + bg_px[1] * (1.0 - alpha),
                                tb_c * alpha + bg_px[2] * (1.0 - alpha),
                            )
                        else:
                            fg_eff = (tr, tg, tb_c)
                        if _wcag_contrast_ratio(fg_eff, bg_px) >= 3.0:
                            inner_high += 1
                if inner_total > 0 and (inner_high / float(inner_total)) >= 0.25:
                    continue

            if worst_contrast is None or contrast < worst_contrast:
                worst_contrast = contrast
                worst_bg = bg_med
                worst_seg_idx = seg_idx

        if worst_contrast is None or worst_bg is None:
            continue

        hit = {
            "id": str(tb.get("id") or ""),
            "text": text[:60],
            "x": round(x, 1),
            "y": round(y, 1),
            "w": round(w, 1),
            "h": round(h, 1),
            "font_size": round(font_size, 1),
            "text_rgb": [int(round(tr)), int(round(tg)), int(round(tb_c))],
            "bg_rgb": [int(round(c)) for c in worst_bg],
            "contrast": round(worst_contrast, 2),
            "segment": worst_seg_idx,
            "segments": n_segs,
        }
        if worst_contrast < (3.0 if v2 else 2.2):
            blocking_hits.append({"code": "low-contrast-text", **hit})
        elif (v2 and worst_contrast < 4.5 and font_size < 28.0) or (
            not v2 and worst_contrast < 3.0 and font_size >= 20.0
        ):
            warning_hits.append({"code": "borderline-contrast-text", **hit})

    return blocking_hits, warning_hits


def evaluate_text_card_containment(
    text_boxes: list[dict[str, Any]],
    visual_cards: list[dict[str, Any]],
    *,
    canvas_w: int = 1920,
) -> list[dict[str, Any]]:
    """Detect visible text boxes overflowing their enclosing nested or flat-sibling visual card."""
    hits: list[dict[str, Any]] = []
    if not text_boxes or not visual_cards:
        return hits

    card_by_id: dict[str, dict[str, Any]] = {}
    parsed_cards: list[dict[str, Any]] = []
    for c in visual_cards:
        if not isinstance(c, dict):
            continue
        try:
            cid = str(c.get("id") or "")
            cx = float(c["x"])
            cy = float(c["y"])
            cw = float(c["w"])
            ch = float(c["h"])
            c_order = int(c.get("domOrder", 0))
        except (KeyError, TypeError, ValueError):
            continue
        if cw <= 0.0 or ch <= 0.0:
            continue
        entry = {"id": cid, "x": cx, "y": cy, "w": cw, "h": ch, "area": cw * ch, "domOrder": c_order}
        parsed_cards.append(entry)
        if cid:
            card_by_id[cid] = entry

    if not parsed_cards:
        return hits

    for tb in text_boxes:
        if not isinstance(tb, dict):
            continue
        if tb.get("isSlotPlaceholder"):
            continue
        text = str(tb.get("text") or "").strip()
        if len(text) < 2:
            continue
        try:
            tx = float(tb["x"])
            ty = float(tb["y"])
            tw = float(tb["w"])
            th = float(tb["h"])
            font_size = float(tb.get("fontSize", 0.0))
            tb_order = int(tb.get("domOrder", 0))
        except (KeyError, TypeError, ValueError):
            continue
        if font_size < 14.0 or tw <= 0.0 or th <= 0.0:
            continue

        ancestor_ids = {str(cid) for cid in (tb.get("ancestorCardIds") or []) if cid is not None}
        candidates: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        for cid in ancestor_ids:
            card = card_by_id.get(cid)
            if card is not None:
                candidates.append(card)
                seen_ids.add(cid)

        anchor_x = tx + min(12.0, tw * 0.2)
        anchor_y = ty + th * 0.5
        for card in parsed_cards:
            if card["id"] and card["id"] in seen_ids:
                continue
            if card["domOrder"] >= tb_order:
                continue
            cx, cy, cw, ch = card["x"], card["y"], card["w"], card["h"]
            if not (cx <= anchor_x <= cx + cw and cy <= anchor_y <= cy + ch):
                continue
            v_overlap = max(0.0, min(ty + th, cy + ch) - max(ty, cy))
            if v_overlap >= 0.60 * th:
                candidates.append(card)

        if not candidates:
            continue

        # Filter out tiny left accent bars/pills and intentional full-canvas centered multi-column titles.
        eligible: list[dict[str, Any]] = []
        tb_mid_x = tx + tw * 0.5
        for card in candidates:
            cw = card["w"]
            is_ancestor = bool(card["id"] and card["id"] in ancestor_ids)
            if cw < 200.0 and tw > cw * 1.35:
                continue
            if (
                not is_ancestor
                and tw > cw * 1.5
                and font_size >= 36.0
                and abs(tb_mid_x - canvas_w * 0.5) <= canvas_w * 0.12
            ):
                continue
            eligible.append(card)

        if not eligible:
            continue

        tightest = min(eligible, key=lambda c: c["area"])
        overflow_right = (tx + tw) - (tightest["x"] + tightest["w"])
        overflow_bottom = (ty + th) - (tightest["y"] + tightest["h"])
        if overflow_right > 18.0 or overflow_bottom > 18.0:
            is_nowrap = bool(tb.get("isNowrap"))
            hits.append(
                {
                    "code": "text-overflows-card",
                    "id": str(tb.get("id") or ""),
                    "card_id": tightest["id"],
                    "text": text[:60],
                    "overflow_right_px": round(max(0.0, overflow_right), 1),
                    "overflow_bottom_px": round(max(0.0, overflow_bottom), 1),
                    "is_nowrap": is_nowrap,
                    "hint": (
                        "Remove `white-space: nowrap`, wrap inside the card container, or widen the card."
                        if is_nowrap
                        else "Wrap or shorten the text inside the card container, or widen the card."
                    ),
                }
            )

    return hits


def capture_html_slides(
    html_path: Path,
    slide_count: int,
    out_dir: Path,
    width: int = 1920,
    height: int = 1080,
    spec_path: Path | None = None,
    target_slides: list[int] | None = None,
    prior_frames: list[dict] | None = None,
) -> dict[str, Any]:
    if width == 1920 and height == 1080:
        width, height = _detect_verify_canvas_size(spec_path=spec_path, html_path=html_path)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "playwright is required for HTML capture. Install with: pip install playwright"
        ) from exc

    if not html_path.is_file():
        raise FileNotFoundError(f"HTML file not found: {html_path}")

    if target_slides:
        capture_indices = sorted({int(i) for i in target_slides if 1 <= int(i) <= slide_count})
        if not capture_indices:
            capture_indices = list(range(1, slide_count + 1))
    else:
        capture_indices = list(range(1, slide_count + 1))

    out_dir.mkdir(parents=True, exist_ok=True)
    serve_root, rel_url = _infer_serve_root(html_path, spec_path)
    chrome_bin = find_chrome_binary()

    server, port = _start_static_server(serve_root)
    results: list[dict[str, Any]] = []
    try:
        with sync_playwright() as p:
            browser = _launch_chromium(
                p,
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-gpu-sandbox",
                    "--disable-dev-shm-usage",
                    "--headless=new",
                    "--hide-scrollbars",
                ],
                executable_path=chrome_bin,
                discover_system=False,
            )
            context = browser.new_context(
                viewport={"width": width, "height": height},
                device_scale_factor=1,
                reduced_motion="reduce",
            )
            context.set_default_timeout(20000)
            _attach_local_font_route_guard(context)
            page = context.new_page()
            loaded_once = False
            can_fast_switch = False

            for idx in capture_indices:
                console_errors: list[str] = []
                page_errors: list[str] = []
                failed_requests: list[str] = []

                def on_console(msg: Any) -> None:
                    if msg.type == "error":
                        txt = msg.text
                        # Ignore default favicon 404 from python http.server
                        if "favicon.ico" not in txt:
                            console_errors.append(txt)

                def on_pageerror(err: Any) -> None:
                    page_errors.append(str(err))

                def on_req_failed(req: Any) -> None:
                    if "favicon.ico" not in req.url:
                        failed_requests.append(f"{req.url} ({req.failure})")

                page.on("console", on_console)
                page.on("pageerror", on_pageerror)
                page.on("requestfailed", on_req_failed)

                switched = False
                if loaded_once and can_fast_switch:
                    try:
                        switched = bool(
                            page.evaluate(
                                """(targetIdx) => {
                                    if (window.__OIL_DECK__ && typeof window.__OIL_DECK__.goTo === 'function') {
                                        window.__OIL_DECK__.goTo(targetIdx - 1, { instant: true });
                                        return true;
                                    }
                                    return false;
                                }""",
                                idx,
                            )
                        )
                    except Exception:
                        switched = False

                if not switched:
                    url = f"http://127.0.0.1:{port}/{rel_url}?slide={idx}"
                    page.goto(url, wait_until="domcontentloaded", timeout=20000)
                    loaded_once = True
                    try:
                        can_fast_switch = bool(
                            page.evaluate("() => !!(window.__OIL_DECK__ && typeof window.__OIL_DECK__.goTo === 'function')")
                        )
                    except Exception:
                        can_fast_switch = False

                page.evaluate(
                    """async (targetIdx) => {
                        __ACTIVATE_CANVAS__
                        if (document.fonts && document.fonts.ready) {
                            await Promise.race([document.fonts.ready, new Promise(r => setTimeout(r, 2500))]);
                        }
                        const activeSlide = (__RESOLVE_SLIDE__)(targetIdx);
                        const slideImgs = activeSlide ? Array.from(activeSlide.querySelectorAll('img')) : [];
                        const docImgs = Array.from(document.images || []);
                        const imgs = Array.from(new Set([...slideImgs, ...docImgs]));
                        await Promise.all(imgs.map(async (img) => {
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
                                    await new Promise(res => {
                                        const done = () => res();
                                        img.addEventListener('load', done, { once: true });
                                        img.addEventListener('error', done, { once: true });
                                        setTimeout(done, 5000);
                                    });
                                }
                                if (img.complete && img.naturalWidth > 0 && typeof img.decode === 'function') {
                                    await Promise.race([img.decode().catch(() => {}), new Promise(r => setTimeout(r, 2500))]);
                                }
                            } catch (_) {}
                        }));
                        await Promise.race([
                            new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))),
                            new Promise(r => setTimeout(r, 500)),
                        ]);
                    }""".replace("__RESOLVE_SLIDE__", _RESOLVE_SLIDE_JS).replace(
                        "__ACTIVATE_CANVAS__", getattr(_load_runtime_utils(), "ACTIVATE_CANVAS_JS", "")
                    ),
                    idx,
                )

                metrics = page.evaluate(
                    """([idx, total]) => {
                        const docEl = document.documentElement;
                        const v2 = document.body.dataset.contract === '2';
                        const imgs = Array.from(document.images || []).map(img => ({
                            src: img.getAttribute('src'),
                            complete: img.complete,
                            naturalWidth: img.naturalWidth,
                            naturalHeight: img.naturalHeight
                        }));
                        const svgs = Array.from(document.querySelectorAll('svg')).length;
                        const activeSlide = (__RESOLVE_SLIDE__)(idx);
                        const maxBorderRadius = (s) => Math.max(
                            parseFloat(s.borderTopLeftRadius || '0') || 0,
                            parseFloat(s.borderTopRightRadius || '0') || 0,
                            parseFloat(s.borderBottomRightRadius || '0') || 0,
                            parseFloat(s.borderBottomLeftRadius || '0') || 0,
                        );
                        const maxBorderWidth = (s) => Math.max(
                            parseFloat(s.borderTopWidth || '0') || 0,
                            parseFloat(s.borderRightWidth || '0') || 0,
                            parseFloat(s.borderBottomWidth || '0') || 0,
                            parseFloat(s.borderLeftWidth || '0') || 0,
                        );
                        const hasVisibleBg = (s) => {
                            const bg = (s.backgroundColor || '').trim().toLowerCase();
                            if (bg && bg !== 'transparent' && bg !== 'rgba(0, 0, 0, 0)' && !/^rgba\\(\\s*\\d+\\s*,\\s*\\d+\\s*,\\s*\\d+\\s*,\\s*0(?:\\.0+)?\\s*\\)$/.test(bg)) {
                                return true;
                            }
                            return Boolean(s.backgroundImage && s.backgroundImage !== 'none');
                        };
                        const visibleImages = Array.from((activeSlide || document).querySelectorAll('img'))
                            .filter(img => {
                                const cs = getComputedStyle(img);
                                if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') <= 0.01) return false;
                                const r = img.getBoundingClientRect();
                                return img.complete && img.naturalWidth >= 80 && img.naturalHeight >= 80 && r.width >= 40 && r.height >= 40;
                            })
                            .map(img => {
                                const r = img.getBoundingClientRect();
                                const cs = getComputedStyle(img);
                                let framed = maxBorderRadius(cs) >= 4 || maxBorderWidth(cs) >= 1 || (cs.clipPath && cs.clipPath !== 'none');
                                const clippedEdges = { top: false, bottom: false, left: false, right: false };
                                let flipX = false;
                                let flipY = false;
                                const applyFlip = (s) => {
                                    if (s.transform && s.transform !== 'none' && typeof DOMMatrixReadOnly !== 'undefined') {
                                        try {
                                            const m = new DOMMatrixReadOnly(s.transform);
                                            if (m.a < -0.01) flipX = !flipX;
                                            if (m.d < -0.01) flipY = !flipY;
                                        } catch (_) {}
                                    }
                                };
                                applyFlip(cs);
                                let p = img.parentElement;
                                while (p && p !== activeSlide && p !== document.body) {
                                    const pcs = getComputedStyle(p);
                                    applyFlip(pcs);
                                    if (!framed) {
                                        if (pcs.clipPath && pcs.clipPath !== 'none') {
                                            framed = true;
                                        } else {
                                            const pr = p.getBoundingClientRect();
                                            const clipsX = pcs.overflowX === 'hidden' || pcs.overflowX === 'clip';
                                            const clipsY = pcs.overflowY === 'hidden' || pcs.overflowY === 'clip';
                                            if ((clipsX || clipsY) && (pr.width < window.innerWidth - 16 || pr.height < window.innerHeight - 16)) {
                                                if (maxBorderRadius(pcs) >= 4 || maxBorderWidth(pcs) >= 1 || hasVisibleBg(pcs)) {
                                                    framed = true;
                                                } else {
                                                    if (clipsY && r.top <= pr.top + 6) clippedEdges.top = true;
                                                    if (clipsY && r.bottom >= pr.bottom - 6) clippedEdges.bottom = true;
                                                    if (clipsX && r.left <= pr.left + 6) clippedEdges.left = true;
                                                    if (clipsX && r.right >= pr.right - 6) clippedEdges.right = true;
                                                }
                                            }
                                        }
                                    }
                                    p = p.parentElement;
                                }
                                let paintedX = r.x;
                                let paintedY = r.y;
                                let paintedW = r.width;
                                let paintedH = r.height;
                                if ((cs.objectFit === 'contain' || cs.objectFit === 'scale-down') && img.naturalWidth > 0 && img.naturalHeight > 0 && r.width > 0 && r.height > 0) {
                                    const natRatio = img.naturalWidth / img.naturalHeight;
                                    const boxRatio = r.width / r.height;
                                    let fitW = r.width;
                                    let fitH = r.height;
                                    if (cs.objectFit === 'scale-down' && img.naturalWidth <= r.width && img.naturalHeight <= r.height) {
                                        fitW = img.naturalWidth;
                                        fitH = img.naturalHeight;
                                    } else if (natRatio > boxRatio) {
                                        fitW = r.width;
                                        fitH = r.width / natRatio;
                                    } else {
                                        fitH = r.height;
                                        fitW = r.height * natRatio;
                                    }
                                    const posParts = (cs.objectPosition || '50% 50%').trim().split(/\\s+/);
                                    const parsePos = (tok, free) => {
                                        if (!tok || tok === 'center') return free * 0.5;
                                        if (tok === 'left' || tok === 'top') return 0;
                                        if (tok === 'right' || tok === 'bottom') return free;
                                        if (tok.endsWith('%')) return free * (parseFloat(tok) / 100);
                                        const px = parseFloat(tok);
                                        return Number.isFinite(px) ? px : free * 0.5;
                                    };
                                    paintedX = r.x + parsePos(posParts[0], r.width - fitW);
                                    paintedY = r.y + parsePos(posParts[1] || '50%', r.height - fitH);
                                    paintedW = fitW;
                                    paintedH = fitH;
                                }
                                return {
                                    src: img.getAttribute('src') || '',
                                    x: Math.round(paintedX),
                                    y: Math.round(paintedY),
                                    w: Math.round(paintedW),
                                    h: Math.round(paintedH),
                                    framed,
                                    clippedEdges,
                                    flipX,
                                    flipY,
                                };
                            });

                        const rootNode = activeSlide || document.body;
                        const allImgSrcs = Array.from(rootNode.querySelectorAll('img')).map(
                            img => img.getAttribute('src') || ''
                        );
                        let allVisibleImgCount = 0;
                        let fullBleedImgCount = 0;
                        const isHiddenImgTree = (el) => {
                            let cur = el;
                            while (cur && cur !== rootNode.parentElement) {
                                const ccs = getComputedStyle(cur);
                                if (ccs.display === 'none' || ccs.visibility === 'hidden' || parseFloat(ccs.opacity || '1') <= 0.01) {
                                    return true;
                                }
                                if (cur === rootNode) break;
                                cur = cur.parentElement;
                            }
                            return false;
                        };
                        const getImgTreeEffOpacity = (el) => {
                            let op = 1.0;
                            let cur = el;
                            while (cur && cur !== rootNode.parentElement) {
                                op *= parseFloat(getComputedStyle(cur).opacity || '1');
                                if (cur === rootNode) break;
                                cur = cur.parentElement;
                            }
                            return op;
                        };
                        const parseImgCssAlpha = (col) => {
                            if (!col) return 0;
                            const s = String(col).trim().toLowerCase();
                            if (!s || s === 'transparent') return 0;
                            const m = s.match(/rgba?\\(\\s*[\\d.]+\\s*[,\\s]\\s*[\\d.]+\\s*[,\\s]\\s*[\\d.]+\\s*(?:[,/]\\s*([\\d.]+%?)\\s*)?\\)/i);
                            if (!m) return 1;
                            if (m[1] === undefined) return 1;
                            if (m[1].endsWith('%')) return parseFloat(m[1]) / 100.0;
                            return parseFloat(m[1]);
                        };
                        const isClipOverflowVal = (v) => v === 'hidden' || v === 'clip' || v === 'scroll' || v === 'auto';
                        const hasCssRotOrSkew = (ecs) => {
                            if ((ecs.rotate && ecs.rotate !== 'none') || (ecs.scale && ecs.scale !== 'none')) return true;
                            const tf = ecs.transform;
                            if (!tf || tf === 'none') return false;
                            const m2 = tf.match(/^matrix\\(([^)]+)\\)$/);
                            const m3 = !m2 ? tf.match(/^matrix3d\\(([^)]+)\\)$/) : null;
                            let a = 1, b = 0, c = 0, d = 1;
                            if (m2) {
                                const p = m2[1].split(',').map(Number);
                                if (p.length === 6 && p.every(Number.isFinite)) [a, b, c, d] = p;
                            } else if (m3) {
                                const p = m3[1].split(',').map(Number);
                                if (p.length === 16 && p.every(Number.isFinite)) { a = p[0]; b = p[1]; c = p[4]; d = p[5]; }
                            }
                            const rotDeg = Math.atan2(b, a) * (180.0 / Math.PI);
                            const dot = Math.abs(a * c + b * d);
                            const l1 = Math.hypot(a, b), l2 = Math.hypot(c, d);
                            const normDot = (l1 > 1e-6 && l2 > 1e-6) ? (dot / (l1 * l2)) : dot;
                            return (Math.abs(rotDeg) > 0.5) || (dot > 0.02) || (normDot > 0.02);
                        };
                        const establishesFixedImgCB = (acs) => (
                            (acs.transform && acs.transform !== 'none') ||
                            (acs.rotate && acs.rotate !== 'none') ||
                            (acs.scale && acs.scale !== 'none') ||
                            (acs.translate && acs.translate !== 'none') ||
                            (acs.filter && acs.filter !== 'none') ||
                            (acs.backdropFilter && acs.backdropFilter !== 'none') ||
                            (acs.webkitBackdropFilter && acs.webkitBackdropFilter !== 'none') ||
                            (acs.perspective && acs.perspective !== 'none')
                        );
                        const establishesAbsImgCB = (acs) => acs.position !== 'static' || establishesFixedImgCB(acs);
                        const isImgClippedOutByAncestor = (imgEl, ir) => {
                            let curPos = getComputedStyle(imgEl).position;
                            let cur = imgEl.parentElement;
                            while (cur && cur !== rootNode) {
                                const acs = getComputedStyle(cur);
                                let skipsAnc = false;
                                if (curPos === 'fixed') {
                                    if (!establishesFixedImgCB(acs)) skipsAnc = true;
                                } else if (curPos === 'absolute') {
                                    if (!establishesAbsImgCB(acs)) skipsAnc = true;
                                }
                                if (!skipsAnc) {
                                    const cX = isClipOverflowVal(acs.overflowX) || isClipOverflowVal(acs.overflow);
                                    const cY = isClipOverflowVal(acs.overflowY) || isClipOverflowVal(acs.overflow);
                                    if (cX || cY) {
                                        const ar = cur.getBoundingClientRect();
                                        const isRot = hasCssRotOrSkew(acs);
                                        const bL = !isRot && acs.borderLeftStyle !== 'none' ? (parseFloat(acs.borderLeftWidth) || 0) : 0;
                                        const bR = !isRot && acs.borderRightStyle !== 'none' ? (parseFloat(acs.borderRightWidth) || 0) : 0;
                                        const bT = !isRot && acs.borderTopStyle !== 'none' ? (parseFloat(acs.borderTopWidth) || 0) : 0;
                                        const bB = !isRot && acs.borderBottomStyle !== 'none' ? (parseFloat(acs.borderBottomWidth) || 0) : 0;
                                        if (cX && (ir.right <= ar.left + bL + 0.5 || ir.left >= ar.right - bR - 0.5)) return true;
                                        if (cY && (ir.bottom <= ar.top + bT + 0.5 || ir.top >= ar.bottom - bB - 0.5)) return true;
                                    }
                                    curPos = acs.position;
                                }
                                cur = cur.parentElement;
                            }
                            return false;
                        };
                        const hasAtomicTransformedVisual = (el) => {
                            if ((el.textContent || '').trim().length > 0) return false;
                            const effOp = getImgTreeEffOpacity(el);
                            if (effOp >= 0.999) return false;
                            const er = el.getBoundingClientRect();
                            if (er.width <= 0.25 || er.height <= 0.25 || er.right <= 0.5 || er.left >= window.innerWidth - 0.5 || er.bottom <= 0.5 || er.top >= window.innerHeight - 0.5) return false;
                            const ecs = getComputedStyle(el);
                            if (!hasCssRotOrSkew(ecs)) return false;
                            const hasBgImg = Boolean(ecs.backgroundImage && ecs.backgroundImage !== 'none');
                            const hasBgCol = parseImgCssAlpha(ecs.backgroundColor) * effOp > 0.01;
                            const hasBdr = (
                                (ecs.borderTopStyle !== 'none' && (parseFloat(ecs.borderTopWidth) || 0) > 0.1 && parseImgCssAlpha(ecs.borderTopColor) * effOp > 0.01) ||
                                (ecs.borderRightStyle !== 'none' && (parseFloat(ecs.borderRightWidth) || 0) > 0.1 && parseImgCssAlpha(ecs.borderRightColor) * effOp > 0.01) ||
                                (ecs.borderBottomStyle !== 'none' && (parseFloat(ecs.borderBottomWidth) || 0) > 0.1 && parseImgCssAlpha(ecs.borderBottomColor) * effOp > 0.01) ||
                                (ecs.borderLeftStyle !== 'none' && (parseFloat(ecs.borderLeftWidth) || 0) > 0.1 && parseImgCssAlpha(ecs.borderLeftColor) * effOp > 0.01)
                            );
                            return hasBgImg || hasBgCol || hasBdr;
                        };
                        const findAtomicTransformedRoot = (imgEl) => {
                            let found = null;
                            let cur = imgEl.parentElement;
                            while (cur && cur !== rootNode) {
                                if (hasAtomicTransformedVisual(cur)) found = cur;
                                cur = cur.parentElement;
                            }
                            return found;
                        };
                        const countedAtomicRoots = new Set();
                        for (const img of Array.from(rootNode.querySelectorAll('img'))) {
                            if (img.hasAttribute('data-export-ignore')) continue;
                            if (isHiddenImgTree(img)) continue;
                            if (!img.complete || img.naturalWidth <= 0) continue;
                            const ir = img.getBoundingClientRect();
                            if (ir.width <= 1 || ir.height <= 1) continue;
                            if (ir.right <= 0.5 || ir.left >= window.innerWidth - 0.5 || ir.bottom <= 0.5 || ir.top >= window.innerHeight - 0.5) continue;
                            if (isImgClippedOutByAncestor(img, ir)) continue;
                            const atomicRoot = findAtomicTransformedRoot(img);
                            if (atomicRoot) {
                                if (!countedAtomicRoots.has(atomicRoot)) {
                                    countedAtomicRoots.add(atomicRoot);
                                    allVisibleImgCount++;
                                }
                                continue;
                            }
                            allVisibleImgCount++;
                            if (ir.left <= 2 && ir.top <= 2 && ir.width >= window.innerWidth - 4 && ir.height >= window.innerHeight - 4) {
                                fullBleedImgCount++;
                            }
                        }
                        const domTextLen = (() => {
                            const clone = rootNode.cloneNode(true);
                            clone.querySelectorAll('script, style, #nav, .deck-nav, .slide-nav, .nav-controls, .controls, .nav-pill, .page-num, .slide-num, .slide-index').forEach(el => el.remove());
                            return (clone.textContent || '').replace(/\\s+/g, '').length;
                        })();

                        const parseCssRgba = (str) => {
                            const raw = (str || '').trim().toLowerCase();
                            if (!raw || raw === 'transparent') return [0, 0, 0, 0];
                            const m = raw.match(/rgba?\\(\\s*([\\d.]+)[,\\s]+([\\d.]+)[,\\s]+([\\d.]+)(?:\\s*[,/]\\s*([\\d.]+%?))?\\s*\\)/);
                            if (!m) return null;
                            let a = 1.0;
                            if (m[4] !== undefined) {
                                a = m[4].endsWith('%') ? (parseFloat(m[4]) / 100.0) : parseFloat(m[4]);
                            }
                            return [
                                Math.max(0, Math.min(255, Math.round(parseFloat(m[1])))),
                                Math.max(0, Math.min(255, Math.round(parseFloat(m[2])))),
                                Math.max(0, Math.min(255, Math.round(parseFloat(m[3])))),
                                Number.isFinite(a) ? Math.max(0, Math.min(1, a)) : 1.0,
                            ];
                        };
                        const isIgnoredNode = (el) => {
                            if (!el || el.nodeType !== 1) return true;
                            if (el.closest('script, style, noscript, svg, [aria-hidden="true"], #nav, .deck-nav, .slide-nav, .nav-controls, .deck-controls, .controls, .nav-pill')) return true;
                            return false;
                        };
                        const getEffectiveVisibility = (el) => {
                            let op = 1.0;
                            let cur = el;
                            while (cur && cur.nodeType === 1) {
                                const s = getComputedStyle(cur);
                                if (s.display === 'none' || s.visibility === 'hidden') return 0.0;
                                const o = parseFloat(s.opacity || '1');
                                if (Number.isFinite(o)) op *= o;
                                if (cur === rootNode) break;
                                cur = cur.parentElement;
                            }
                            return op;
                        };
                        const getClipBounds = (startEl) => {
                            let left = 0;
                            let top = 0;
                            let right = window.innerWidth;
                            let bottom = window.innerHeight;
                            let cur = startEl;
                            while (cur && cur.nodeType === 1) {
                                const s = getComputedStyle(cur);
                                const ox = (s.overflowX || '').toLowerCase();
                                const oy = (s.overflowY || '').toLowerCase();
                                const clipsX = ox === 'hidden' || ox === 'clip' || ox === 'scroll' || ox === 'auto';
                                const clipsY = oy === 'hidden' || oy === 'clip' || oy === 'scroll' || oy === 'auto';
                                if (clipsX || clipsY) {
                                    const cr = cur.getBoundingClientRect();
                                    if (clipsX) {
                                        left = Math.max(left, cr.left);
                                        right = Math.min(right, cr.right);
                                    }
                                    if (clipsY) {
                                        top = Math.max(top, cr.top);
                                        bottom = Math.min(bottom, cr.bottom);
                                    }
                                }
                                if (s.clip && /^rect\\(\\s*0(?:px)?[,\\s]+0(?:px)?[,\\s]+0(?:px)?[,\\s]+0(?:px)?\\s*\\)$/i.test(s.clip.trim())) {
                                    return { left: 0, top: 0, right: 0, bottom: 0 };
                                }
                                if (cur === rootNode) break;
                                cur = cur.parentElement;
                            }
                            return { left, top, right, bottom };
                        };
                        const origin = rootNode.getBoundingClientRect();
                        const sx = origin.width ? rootNode.offsetWidth / origin.width : 1;
                        const sy = origin.height ? rootNode.offsetHeight / origin.height : 1;
                        const slideRect = r => ({
                            x: (r.left - origin.left) * sx, y: (r.top - origin.top) * sy,
                            w: r.width * sx, h: r.height * sy,
                        });
                        const visible = el => {
                            if (typeof el.checkVisibility === 'function' &&
                                !el.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})) return false;
                            for (let node = el.parentElement; node && node !== rootNode.parentElement; node = node.parentElement) {
                                if (getComputedStyle(node).contentVisibility === 'hidden') return false;
                            }
                            const r = el.getBoundingClientRect();
                            if (r.width <= 0 || r.height <= 0 || getEffectiveVisibility(el) <= 0) return false;
                            const clip = getClipBounds(el);
                            return Math.min(r.right, clip.right) > Math.max(r.left, clip.left)
                                && Math.min(r.bottom, clip.bottom) > Math.max(r.top, clip.top);
                        };
                        const roleElements = Array.from(rootNode.querySelectorAll('[data-oil-owned="chrome"], [data-role]'), el => {
                            const cs = getComputedStyle(el);
                            const parent = el.offsetParent;
                            return {
                                role: el.dataset.role || null, oid: el.dataset.oid || null,
                                owned: el.dataset.oilOwned || null, visible: visible(el),
                                text: (el.innerText || el.textContent || '').trim(),
                                src: el.getAttribute('src'), format: el.dataset.format || null,
                                rect: slideRect(el.getBoundingClientRect()), textAlign: cs.textAlign,
                                rightAligned: cs.textAlign === 'right' ||
                                    (String(el.computedStyleMap?.().get('left')) === 'auto' &&
                                     String(el.computedStyleMap?.().get('right')) !== 'auto'),
                                position: cs.position, left: cs.left, top: cs.top, right: cs.right,
                                offsetParent: parent ? {
                                    isSlide: parent === rootNode, tag: parent.localName,
                                    oid: parent.dataset.oid || null, className: parent.getAttribute('class'),
                                    rect: slideRect(parent.getBoundingClientRect()),
                                } : null,
                            };
                        });
                        let headerRect = null;
                        for (const selector of ['header', '.slide-header', '.deck-header', '.topbar', '.brand-lockup', '.header']) {
                            for (const el of rootNode.querySelectorAll(selector)) {
                                let r = el.getBoundingClientRect();
                                if (!r.height || !r.width) {
                                    const boxes = Array.from(el.querySelectorAll('*')).filter(visible)
                                        .map(child => child.getBoundingClientRect());
                                    if (!boxes.length) continue;
                                    const x = Math.min(...boxes.map(b => b.left));
                                    const y = Math.min(...boxes.map(b => b.top));
                                    r = new DOMRect(x, y, Math.max(...boxes.map(b => b.right)) - x,
                                        Math.max(...boxes.map(b => b.bottom)) - y);
                                } else if (!visible(el)) continue;
                                headerRect = { selector, ...slideRect(r) };
                                break;
                            }
                            if (headerRect) break;
                        }
                        __CHROME_PROBE__
                        const slideAreaPx = Math.max(1, window.innerWidth * window.innerHeight);
                        const domOrderMap = new Map();
                        const cardIdByEl = new Map();
                        const visualCards = [];
                        const allEls = Array.from(rootNode.querySelectorAll('*'));
                        allEls.forEach((el, ordIdx) => {
                            domOrderMap.set(el, ordIdx + 1);
                            if (el === activeSlide || el === document.body || el === document.documentElement) return;
                            if (isIgnoredNode(el)) return;
                            const tag = (el.tagName || '').toUpperCase();
                            if (tag === 'IMG' || tag === 'BR' || tag === 'HR' || tag === 'SOURCE' || tag === 'PICTURE') return;
                            const cs = getComputedStyle(el);
                            if (cs.display === 'inline' || cs.display === 'none' || cs.visibility === 'hidden') return;
                            const effOp = getEffectiveVisibility(el);
                            if (effOp < 0.30) return;
                            const r = el.getBoundingClientRect();
                            if (r.width < 140 || r.height < 56) return;
                            const area = r.width * r.height;
                            if (area < 0.025 * slideAreaPx || area > 0.82 * slideAreaPx) return;
                            const bgRgba = parseCssRgba(cs.backgroundColor);
                            const hasOpaqueBg = Boolean(
                                (bgRgba && bgRgba[3] * effOp >= 0.70)
                                || (cs.backgroundImage && cs.backgroundImage !== 'none' && effOp >= 0.70)
                            );
                            const borderSides = ['Top', 'Right', 'Bottom', 'Left'];
                            let visibleBorderSides = 0;
                            for (const side of borderSides) {
                                const bw = parseFloat(cs[`border${side}Width`] || '0') || 0;
                                const bs = (cs[`border${side}Style`] || 'none').toLowerCase();
                                if (bw >= 1.5 && bs !== 'none' && bs !== 'hidden') {
                                    const bc = parseCssRgba(cs[`border${side}Color`]);
                                    if (bc && bc[3] * effOp >= 0.25) {
                                        visibleBorderSides += 1;
                                    }
                                }
                            }
                            const hasVisibleBorder = visibleBorderSides >= 2;
                            if (!hasOpaqueBg && !hasVisibleBorder) return;
                            const cid = `card-${visualCards.length}`;
                            cardIdByEl.set(el, cid);
                            visualCards.push({
                                id: cid,
                                x: Math.round(r.x * 10) / 10,
                                y: Math.round(r.y * 10) / 10,
                                w: Math.round(r.width * 10) / 10,
                                h: Math.round(r.height * 10) / 10,
                                domOrder: ordIdx + 1,
                            });
                        });

                        // Inspect the painted layers underneath each line. A solid card
                        // isolates its text even when the slide itself is photographic.
                        // Hit-testing normally omits pointer-events:none photo layers.
                        const probeStyle = document.createElement('style');
                        probeStyle.textContent = 'body * { pointer-events: auto !important; }';
                        if (v2 || graphics.length) document.head.appendChild(probeStyle);
                        const contrastSkip = (el, line) => {
                            const y = (line.top + line.bottom) / 2;
                            for (const f of [0.05, 0.5, 0.95]) {
                                const x = line.left + f * (line.right - line.left);
                                const stack = document.elementsFromPoint(x, y);
                                const start = stack.indexOf(el);
                                if (start < 0) return 'unknown_backdrop';
                                for (const layer of stack.slice(start)) {
                                    const cs = getComputedStyle(layer);
                                    if (cs.backgroundImage !== 'none' || layer.matches('img, video, canvas, svg, svg *')) {
                                        return 'image_or_gradient';
                                    }
                                    if (cs.mixBlendMode !== 'normal' || cs.backdropFilter !== 'none') return 'mixed_backdrop';
                                    const bg = parseCssRgba(cs.backgroundColor);
                                    if (bg && bg[3] === 1 && getEffectiveVisibility(layer) === 1) break;
                                }
                            }
                            return null;
                        };
                        const visibleTextBoxes = [];
                        const walker = document.createTreeWalker(rootNode, NodeFilter.SHOW_TEXT);
                        let tNode = walker.nextNode();
                        while (tNode) {
                            const txt = (tNode.nodeValue || '').replace(/\\s+/g, ' ').trim();
                            if (txt.length >= 1) {
                                const el = tNode.parentElement;
                                if (el && !isIgnoredNode(el)) {
                                    const cs = getComputedStyle(el);
                                    const effOp = getEffectiveVisibility(el);
                                    const fs = parseFloat(cs.fontSize || '0') || 0;
                                    const col = parseCssRgba(cs.color);
                                    const bgClip = (cs.webkitBackgroundClip || cs.backgroundClip || '').toLowerCase();
                                    const textFill = parseCssRgba(cs.webkitTextFillColor);
                                    const isClipText = bgClip === 'text' || (textFill && textFill[3] < 0.15);
                                    const effAlpha = col ? Math.max(0, Math.min(1, col[3] * effOp)) : 0;
                                    if (!isClipText && (v2 ? effAlpha > 0 && fs > 0 : effAlpha >= 0.30 && fs >= 12)) {
                                        const clipBounds = getClipBounds(el);
                                        const range = document.createRange();
                                        range.selectNodeContents(tNode);
                                        const rawRects = Array.from(range.getClientRects())
                                            .map(r => ({
                                                left: Math.max(r.left, clipBounds.left),
                                                top: Math.max(r.top, clipBounds.top),
                                                right: Math.min(r.right, clipBounds.right),
                                                bottom: Math.min(r.bottom, clipBounds.bottom),
                                            }))
                                            .filter(r => (r.right - r.left) >= 2 && (r.bottom - r.top) >= 4);
                                        const lineRects = [];
                                        for (const r of rawRects) {
                                            const prev = lineRects.length ? lineRects[lineRects.length - 1] : null;
                                            if (prev && Math.abs(r.top - prev.top) <= Math.max(4, fs * 0.45)) {
                                                const nx0 = Math.min(prev.left, r.left);
                                                const ny0 = Math.min(prev.top, r.top);
                                                const nx1 = Math.max(prev.right, r.right);
                                                const ny1 = Math.max(prev.bottom, r.bottom);
                                                prev.left = nx0;
                                                prev.top = ny0;
                                                prev.right = nx1;
                                                prev.bottom = ny1;
                                            } else {
                                                lineRects.push({ left: r.left, top: r.top, right: r.right, bottom: r.bottom });
                                            }
                                        }
                                        const ancestorCardIds = [];
                                        let p = el;
                                        while (p && p !== activeSlide && p !== document.body) {
                                            const cid = cardIdByEl.get(p);
                                            if (cid) ancestorCardIds.push(cid);
                                            p = p.parentElement;
                                        }
                                        const fwRaw = cs.fontWeight || '400';
                                        const fw = fwRaw === 'bold' ? 700 : (parseInt(fwRaw, 10) || 400);
                                        const ws = (cs.whiteSpace || '').toLowerCase();
                                        const isNowrap = ws.includes('nowrap') || ws === 'pre';
                                        const ord = domOrderMap.get(el) || 0;
                                        const slotAnc = el.closest ? el.closest('[data-media-slot]') : null;
                                        const isSlotPlaceholder = Boolean(
                                            slotAnc && (
                                                (el.closest && el.closest('.media-slot-placeholder')) ||
                                                (el.closest && el.closest('[class*="slot-hint"]')) ||
                                                (!slotAnc.querySelector('img') && (cs.textAlign === 'center' || getComputedStyle(slotAnc).justifyContent === 'center'))
                                            )
                                        );
                                        for (const lr of lineRects) {
                                            checkCoverage(el, lr);
                                            const lw = lr.right - lr.left;
                                            const lh = lr.bottom - lr.top;
                                            if (lw < 4 || lh < 4) continue;
                                            visibleTextBoxes.push({
                                                id: `tb-${visibleTextBoxes.length}`,
                                                text: txt.slice(0, 80),
                                                x: Math.round(lr.left * 10) / 10,
                                                y: Math.round(lr.top * 10) / 10,
                                                w: Math.round(lw * 10) / 10,
                                                h: Math.round(lh * 10) / 10,
                                                contrastSkip: v2 ? contrastSkip(el, lr) : null,
                                                colorRgb: [col[0], col[1], col[2]],
                                                alpha: Math.round(effAlpha * 1000) / 1000,
                                                fontSize: Math.round(fs * 10) / 10,
                                                fontWeight: fw,
                                                isNowrap,
                                                isSlotPlaceholder,
                                                ancestorCardIds,
                                                domOrder: ord,
                                            });
                                        }
                                    }
                                }
                            }
                            tNode = walker.nextNode();
                        }

                        probeStyle.remove();
                        const expensiveSvgFilters = [];
                        const seenSvgFilters = new Set();
                        const canonicalSvgPrim = {
                            feturbulence: 'feTurbulence',
                            fedisplacementmap: 'feDisplacementMap',
                            feconvolvematrix: 'feConvolveMatrix',
                        };
                        const recordExpensiveFilter = (source, primKey, selector) => {
                            const prim = canonicalSvgPrim[primKey] || primKey;
                            const key = `${source}|${prim}|${selector}`;
                            if (seenSvgFilters.has(key) || expensiveSvgFilters.length >= 12) return;
                            seenSvgFilters.add(key);
                            expensiveSvgFilters.push({ source, primitive: prim, selector });
                        };
                        const describeNode = (el, pseudo) => {
                            if (!el || el.nodeType !== 1) return pseudo ? `slide${pseudo}` : 'slide';
                            const tag = (el.localName || el.tagName || 'el').toLowerCase();
                            const idPart = el.id ? `#${el.id}` : '';
                            const clsRaw = typeof el.className === 'string'
                                ? el.className
                                : (el.className && typeof el.className.baseVal === 'string' ? el.className.baseVal : '');
                            const clsFirst = clsRaw.trim().split(/\\s+/).filter(Boolean).slice(0, 2).map(c => `.${c}`).join('');
                            return `${tag}${idPart}${clsFirst}${pseudo || ''}`;
                        };
                        const decodeSvgDataUris = (rawStr) => {
                            if (!rawStr || rawStr === 'none') return '';
                            const lower = rawStr.toLowerCase();
                            if (!lower.includes('data:image/svg+xml')) return '';
                            const chunks = [];
                            let pos = 0;
                            while (pos < rawStr.length) {
                                const start = lower.indexOf('data:image/svg+xml', pos);
                                if (start < 0) break;
                                const quote = start > 0 && (rawStr[start - 1] === '"' || rawStr[start - 1] === "'") ? rawStr[start - 1] : '';
                                let end = rawStr.length;
                                if (quote) {
                                    let idxQ = start;
                                    while (idxQ < rawStr.length) {
                                        const nxt = rawStr.indexOf(quote, idxQ);
                                        if (nxt < 0) break;
                                        if (rawStr[nxt - 1] !== '\\\\') {
                                            end = nxt;
                                            break;
                                        }
                                        idxQ = nxt + 1;
                                    }
                                } else if (start > 0 && rawStr.slice(Math.max(0, start - 6), start).toLowerCase().includes('url(')) {
                                    let depth = 1;
                                    let idxP = start;
                                    while (idxP < rawStr.length) {
                                        const ch = rawStr[idxP];
                                        if (ch === '(') depth += 1;
                                        else if (ch === ')') {
                                            depth -= 1;
                                            if (depth === 0) {
                                                end = idxP;
                                                break;
                                            }
                                        }
                                        idxP += 1;
                                    }
                                }
                                const uri = rawStr.slice(start, end);
                                pos = Math.max(end, start + 18);
                                const comma = uri.indexOf(',');
                                if (comma < 0) continue;
                                const meta = uri.slice(0, comma).toLowerCase();
                                const body = uri.slice(comma + 1);
                                if (meta.includes(';base64')) {
                                    const b64Raw = body.split('#')[0];
                                    try {
                                        chunks.push(atob(b64Raw.replace(/\\s+/g, '')));
                                    } catch (_) {
                                        try { chunks.push(atob(decodeURIComponent(b64Raw).replace(/\\s+/g, ''))); } catch (_) {}
                                    }
                                } else {
                                    try {
                                        chunks.push(decodeURIComponent(body));
                                    } catch (_) {
                                        chunks.push(body.replace(/%([0-9a-fA-F]{2})/g, (_, h) => String.fromCharCode(parseInt(h, 16))));
                                    }
                                }
                            }
                            return chunks.join('\\n');
                        };
                        const checkCssSvgFilterValue = (rawVal, source, selector) => {
                            if (!rawVal || rawVal === 'none') return;
                            const decoded = decodeSvgDataUris(rawVal);
                            if (decoded) {
                                const matches = decoded.match(/(?:feturbulence|fedisplacementmap|feconvolvematrix)/gi);
                                if (matches) {
                                    for (const m of matches) {
                                        recordExpensiveFilter(source, m.toLowerCase(), selector);
                                    }
                                }
                            }
                            if (source === 'css-filter' && rawVal.includes('#')) {
                                const refRe = /url\\(\\s*["']?[^)"']*#([^)"'\\s]+)["']?\\s*\\)/gi;
                                let rm;
                                while ((rm = refRe.exec(rawVal)) !== null) {
                                    const target = document.getElementById(rm[1]);
                                    if (target && !rootNode.contains(target)) {
                                        for (const desc of [target, ...Array.from(target.querySelectorAll('*'))]) {
                                            const dln = (desc.localName || desc.tagName || '').toLowerCase();
                                            if (canonicalSvgPrim[dln]) {
                                                recordExpensiveFilter('referenced-svg-filter', dln, selector);
                                            }
                                        }
                                    }
                                }
                            }
                        };
                        const ancestorNodes = [];
                        let anc = rootNode ? rootNode.parentElement : null;
                        while (anc && anc.nodeType === 1) {
                            ancestorNodes.push(anc);
                            anc = anc.parentElement;
                        }
                        const svgScanNodes = [...ancestorNodes, rootNode, ...allEls];
                        for (const el of svgScanNodes) {
                            if (!el || el.nodeType !== 1) continue;
                            const ln = (el.localName || el.tagName || '').toLowerCase();
                            const sel = describeNode(el, '');
                            if (canonicalSvgPrim[ln]) {
                                recordExpensiveFilter('inline-svg', ln, sel);
                            }
                            if (ln === 'img') {
                                const imgSrc = el.getAttribute('src') || '';
                                if (imgSrc.toLowerCase().includes('data:image/svg+xml')) {
                                    checkCssSvgFilterValue(imgSrc, 'img-data-svg', sel);
                                }
                            }
                            const attrFilter = el.getAttribute('filter') || '';
                            if (attrFilter && attrFilter.includes('#')) {
                                checkCssSvgFilterValue(attrFilter, 'css-filter', sel);
                            }
                            const cs = getComputedStyle(el);
                            checkCssSvgFilterValue(cs.backgroundImage, 'css-background-image', sel);
                            checkCssSvgFilterValue(cs.filter, 'css-filter', sel);
                            for (const pseudo of ['::before', '::after']) {
                                const pcs = getComputedStyle(el, pseudo);
                                if (pcs && pcs.content && pcs.content !== 'none') {
                                    const psel = describeNode(el, pseudo);
                                    checkCssSvgFilterValue(pcs.backgroundImage, 'css-background-image', psel);
                                    checkCssSvgFilterValue(pcs.filter, 'css-filter', psel);
                                }
                            }
                        }

                        const mediaSlots = rootNode ? Array.from(rootNode.querySelectorAll('[data-media-slot]')) : [];
                        const mediaSlotCount = mediaSlots.length;
                        const emptyMediaSlotCount = mediaSlots.filter(s => !s.querySelector('img')).length;

                        return {
                            innerWidth: window.innerWidth,
                            innerHeight: window.innerHeight,
                            scrollWidth: docEl.scrollWidth,
                            scrollHeight: docEl.scrollHeight,
                            overflowX: docEl.scrollWidth > window.innerWidth,
                            overflowY: docEl.scrollHeight > window.innerHeight,
                            brokenImages: imgs.filter(i => !i.complete || i.naturalWidth === 0),
                            imageCount: imgs.length,
                            allVisibleImgCount,
                            fullBleedImgCount,
                            visibleImages,
                            visibleTextBoxes,
                            visualCards,
                            expensiveSvgFilters,
                            allImgSrcs,
                            domTextLen,
                            mediaSlotCount,
                            emptyMediaSlotCount,
                            svgCount: svgs,
                            contract: v2 ? 2 : 1,
                            roleElements,
                            headerRect,
                            pageNumRect,
                            chromeFrame: {slide:idx, offsets, occlusions, images, counters, rasters,
                                roles:roleElements.filter(r => r.visible && (r.owned === 'chrome' ||
                                    ['logo','tag','page-num','source'].includes(r.role)))},
                        };
                    }""".replace("__RESOLVE_SLIDE__", _RESOLVE_SLIDE_JS).replace("__CHROME_PROBE__", _chrome_checks.PROBE),
                    [idx, slide_count],
                )

                shot_path = out_dir / f"html-s{idx}.png"
                _safe_page_screenshot(page, shot_path, timeout_ms=15000)

                page.remove_listener("console", on_console)
                page.remove_listener("pageerror", on_pageerror)
                page.remove_listener("requestfailed", on_req_failed)

                results.append(
                    {
                        "slide": idx,
                        "screenshot": str(shot_path),
                        "metrics": metrics,
                        "console_errors": console_errors,
                        "page_errors": page_errors,
                        "failed_requests": failed_requests,
                    }
                )

            # Mandatory non-native interactive viewport scaling check (without ?slide=N)
            if width > height:
                vp_w, vp_h = 1120, 680
            elif width < height:
                vp_w, vp_h = 680, 900
            else:
                vp_w, vp_h = 820, 680
            vp_context = browser.new_context(
                viewport={"width": vp_w, "height": vp_h},
                device_scale_factor=1,
                reduced_motion="reduce",
            )
            vp_context.set_default_timeout(15000)
            _attach_local_font_route_guard(vp_context)
            vp_page = vp_context.new_page()
            vp_console_errors: list[str] = []
            vp_page_errors: list[str] = []
            vp_page.on(
                "console",
                lambda msg: vp_console_errors.append(msg.text)
                if (msg.type == "error" and "favicon.ico" not in msg.text)
                else None,
            )
            vp_page.on("pageerror", lambda err: vp_page_errors.append(str(err)))
            vp_url = f"http://127.0.0.1:{port}/{rel_url}"
            vp_page.goto(vp_url, wait_until="domcontentloaded", timeout=20000)
            vp_page.evaluate(
                """async () => {
                    if (document.fonts && document.fonts.ready) {
                        await Promise.race([document.fonts.ready, new Promise(r => setTimeout(r, 2500))]);
                    }
                    await Promise.race([
                        new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))),
                        new Promise(r => setTimeout(r, 500)),
                    ]);
                }"""
            )
            vp_page.wait_for_timeout(200)
            interactive_check = vp_page.evaluate(
                """() => {
                    const selectors = ['.deck-stage', '[data-stage]', '#deck-stage', '.stage', 'main'];
                    let stageEl = null;
                    let matchedSelector = null;
                    for (const sel of selectors) {
                        const el = document.querySelector(sel);
                        if (el) {
                            const rect = el.getBoundingClientRect();
                            if (rect.width > 0 && rect.height > 0) {
                                stageEl = el;
                                matchedSelector = sel;
                                break;
                            }
                        }
                    }
                    const slideEl = Array.from(
                        document.querySelectorAll('.slide.is-active, .slide.active, [data-slide="1"], section')
                    ).find(el => {
                        const r = el.getBoundingClientRect();
                        return r.width > 0 && r.height > 0;
                    }) || null;
                    const targetEl = stageEl || slideEl;
                    const rect = targetEl ? targetEl.getBoundingClientRect() : null;
                    const slideRect = slideEl ? slideEl.getBoundingClientRect() : null;
                    const docEl = document.documentElement;
                    return {
                        viewport: { width: window.innerWidth, height: window.innerHeight },
                        matchedSelector,
                        stageOffset: targetEl ? {
                            width: targetEl.offsetWidth,
                            height: targetEl.offsetHeight,
                        } : null,
                        slideOffset: slideEl ? {
                            width: slideEl.offsetWidth,
                            height: slideEl.offsetHeight,
                        } : null,
                        stageRect: rect ? {
                            left: Math.round(rect.left * 10) / 10,
                            top: Math.round(rect.top * 10) / 10,
                            right: Math.round(rect.right * 10) / 10,
                            bottom: Math.round(rect.bottom * 10) / 10,
                            width: Math.round(rect.width * 10) / 10,
                            height: Math.round(rect.height * 10) / 10,
                        } : null,
                        slideRect: slideRect ? {
                            left: Math.round(slideRect.left * 10) / 10,
                            top: Math.round(slideRect.top * 10) / 10,
                            right: Math.round(slideRect.right * 10) / 10,
                            bottom: Math.round(slideRect.bottom * 10) / 10,
                            width: Math.round(slideRect.width * 10) / 10,
                            height: Math.round(slideRect.height * 10) / 10,
                        } : null,
                        scrollWidth: docEl.scrollWidth,
                        scrollHeight: docEl.scrollHeight,
                    };
                }"""
            )
            vp_shot = out_dir / f"interactive-{vp_w}x{vp_h}.png"
            _safe_page_screenshot(vp_page, vp_shot, timeout_ms=15000)
            interactive_check["screenshot"] = str(vp_shot)
            interactive_check["console_errors"] = vp_console_errors
            interactive_check["page_errors"] = vp_page_errors
            vp_context.close()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()

    def _detect_transparent_edge_clip(img_path: Path, alpha_threshold: int = 160) -> dict[str, tuple[int, float]]:
        try:
            with Image.open(img_path) as raw_im:
                if raw_im.mode not in ("RGBA", "LA", "PA") and "transparency" not in raw_im.info:
                    return {}
                rgba = raw_im.convert("RGBA")
                w, h = rgba.size
                if w < 16 or h < 16:
                    return {}
                alpha = rgba.getchannel("A")
                lo, _ = alpha.getextrema()
                if lo >= 248:
                    return {}
                px = alpha.load()
                edges = {
                    "top": [max(int(px[x, 0]), int(px[x, min(1, h - 1)])) for x in range(w)],
                    "bottom": [max(int(px[x, h - 1]), int(px[x, max(0, h - 2)])) for x in range(w)],
                    "left": [max(int(px[0, y]), int(px[min(1, w - 1), y])) for y in range(h)],
                    "right": [max(int(px[w - 1, y]), int(px[max(0, w - 2), y])) for y in range(h)],
                }
        except Exception:
            return {}
        stats: dict[str, tuple[int, float]] = {}
        for side_name, vals in edges.items():
            max_run = 0
            cur = 0
            for a in vals:
                if a >= alpha_threshold:
                    cur += 1
                    if cur > max_run:
                        max_run = cur
                else:
                    cur = 0
            stats[side_name] = (max_run, max_run / float(max(1, len(vals))))
        return stats

    crop_cutout_re = re.compile(r"(?:^|/)assets/(?:crops|cutouts)/", re.IGNORECASE)
    residual_text_cache: dict[Path, dict[str, Any]] = {}
    slide_area = float(max(1, width * height))
    issues: list[str] = []
    warnings: list[str] = []
    for item in results:
        m = item["metrics"]
        if m["overflowX"] or m["overflowY"]:
            issues.append(f"Slide {item['slide']}: viewport overflow ({m['scrollWidth']}x{m['scrollHeight']})")
        if m["brokenImages"]:
            issues.append(f"Slide {item['slide']}: {len(m['brokenImages'])} broken images")
        if item["page_errors"]:
            issues.append(f"Slide {item['slide']}: page errors {item['page_errors']}")

        expensive_filters = m.get("expensiveSvgFilters") or []
        if expensive_filters:
            summary = ", ".join(
                f"{f.get('primitive', 'svg-filter')} ({f.get('source', 'dom')} on {f.get('selector', 'slide')})"
                for f in expensive_filters[:4]
            )
            issues.append(
                f"Slide {item['slide']}: expensive-svg-filter — detected expensive SVG filter(s): {summary}; "
                "remove feTurbulence/feDisplacementMap/feConvolveMatrix and use lightweight CSS gradients or assets/plates/."
            )

        baked_hits = sorted({
            src
            for src in m.get("allImgSrcs") or []
            if find_baked_reference_embeds(str(src or ""))
        })
        if baked_hits:
            issues.append(
                f"Slide {item['slide']}: baked-reference-embed — embedded text-baked Stage-1 reference draft(s) "
                f"{baked_hits!r}; extract clean illustrations into assets/crops/ or text-free backdrops into "
                f"assets/plates/ and render all text natively in HTML."
            )

        vis_imgs = m.get("visibleImages") or []
        dom_text_len = int(m.get("domTextLen") or 0)
        has_full_bleed_img = any(
            (int(im_info.get("w") or 0) * int(im_info.get("h") or 0)) >= 0.70 * slide_area
            for im_info in vis_imgs
        )
        if has_full_bleed_img and dom_text_len < 2 and int(m.get("mediaSlotCount") or 0) == 0:
            issues.append(
                f"Slide {item['slide']}: image-only-slide — full-bleed <img> covers >=70% of canvas with "
                f"near-zero editable HTML text (domTextLen={dom_text_len}); rebuild text and labels as native HTML."
            )
        checked_residual_paths: set[Path] = set()
        for im_info in vis_imgs:
            src_raw = str(im_info.get("src") or "").split("?", 1)[0].split("#", 1)[0]
            if not src_raw or src_raw.startswith(("http://", "https://", "data:")):
                continue
            cand_abs = (html_path.parent / src_raw).resolve()
            if not cand_abs.is_file():
                continue
            src_norm = src_raw.replace("\\", "/")
            if (
                cand_abs not in checked_residual_paths
                and (crop_cutout_re.search(src_norm) or crop_cutout_re.search(cand_abs.as_posix()))
            ):
                checked_residual_paths.add(cand_abs)
                res_txt = residual_text_cache.get(cand_abs)
                if res_txt is None:
                    try:
                        with Image.open(cand_abs) as crop_im:
                            res_txt = ca.detect_residual_crop_text(crop_im)
                    except Exception:
                        res_txt = {"has_residual_text": False, "edges": [], "bands": []}
                    residual_text_cache[cand_abs] = res_txt
                if res_txt.get("has_residual_text"):
                    edges_lbl = "/".join(res_txt.get("edges") or [])
                    band_desc = ", ".join(
                        f"{b['edge']}({b['glyph_count']} glyphs, h={b['band_height']}px, gap={b['gap_px']}px)"
                        for b in (res_txt.get("bands") or [])
                    )
                    issues.append(
                        f"Slide {item['slide']}: residual-crop-text — transparent <img> {cand_abs.name!r} "
                        f"contains a detached glyph-like text band near the {edges_lbl.upper()} edge ({band_desc}); "
                        "tighten the crop bbox away from slide text or re-extract a clean cutout."
                    )
            ix, iy, iw, ih = int(im_info["x"]), int(im_info["y"]), int(im_info["w"]), int(im_info["h"])
            if ix <= 4 and iy <= 4 and iw >= width - 8 and ih >= height - 8:
                continue
            edge_stats = _detect_transparent_edge_clip(cand_abs)
            if not edge_stats:
                continue
            # Standard rounded-rect window/card screenshots have all 4 straight edges >= 80% opaque with transparent corners — NOT chopped cutouts
            if all(edge_stats.get(side, (0, 0.0))[1] >= 0.80 for side in ("top", "bottom", "left", "right")):
                continue

            def _abuts_sibling(side_name: str) -> bool:
                for other in vis_imgs:
                    if other is im_info:
                        continue
                    ox, oy, ow, oh = int(other["x"]), int(other["y"]), int(other["w"]), int(other["h"])
                    if side_name == "top" and abs((oy + oh) - iy) <= 4 and min(ix + iw, ox + ow) - max(ix, ox) >= 24:
                        return True
                    if side_name == "bottom" and abs(oy - (iy + ih)) <= 4 and min(ix + iw, ox + ow) - max(ix, ox) >= 24:
                        return True
                    if side_name == "left" and abs((ox + ow) - ix) <= 4 and min(iy + ih, oy + oh) - max(iy, oy) >= 24:
                        return True
                    if side_name == "right" and abs(ox - (ix + iw)) <= 4 and min(iy + ih, oy + oh) - max(iy, oy) >= 24:
                        return True
                return False

            is_framed = bool(im_info.get("framed"))
            clipped_edges = im_info.get("clippedEdges") if isinstance(im_info.get("clippedEdges"), dict) else {}
            flip_x = bool(im_info.get("flipX"))
            flip_y = bool(im_info.get("flipY"))
            for side_name, is_floating, gap_px in (
                ("top", iy > 4, iy),
                ("bottom", iy + ih < height - 4, height - (iy + ih)),
                ("left", ix > 4, ix),
                ("right", ix + iw < width - 4, width - (ix + iw)),
            ):
                if not is_floating or _abuts_sibling(side_name) or clipped_edges.get(side_name):
                    continue
                src_side = side_name
                if flip_x and side_name in ("left", "right"):
                    src_side = "right" if side_name == "left" else "left"
                elif flip_y and side_name in ("top", "bottom"):
                    src_side = "bottom" if side_name == "top" else "top"
                run_px, run_ratio = edge_stats.get(src_side, (0, 0.0))
                pct = int(round(run_ratio * 100))
                if not is_framed and run_ratio >= 0.25 and run_px >= 64 and max(iw, ih) >= 160:
                    issues.append(
                        f"Slide {item['slide']}: floating-bleed-cutout — transparent <img> {cand_abs.name!r} has a "
                        f"hard clipped {side_name.upper()} edge ({pct}% opaque flush) floating {gap_px}px from the "
                        f"slide {side_name} edge; anchor it flush with `{side_name}: 0;` or re-extract unclipped."
                    )
                elif run_ratio >= 0.10 and run_px >= 24:
                    warnings.append(
                        f"Slide {item['slide']}: floating transparent <img> {cand_abs.name!r} touches its "
                        f"{side_name.upper()} edge ({pct}% opaque flush) — check visually if subject is clipped."
                    )

        vis_text_boxes = m.get("visibleTextBoxes") or []
        vis_cards = m.get("visualCards") or []
        contrast_blocks, contrast_warns = evaluate_rendered_text_contrast(
            Path(item["screenshot"]),
            vis_text_boxes,
            canvas_w=width,
            canvas_h=height,
            contract=m.get("contract", 1),
        )
        item["contrast_skipped"] = [
            {"id": box["id"], "reason": box["contrastSkip"]}
            for box in vis_text_boxes if box.get("contrastSkip") and not box.get("isSlotPlaceholder")
        ]
        item["contrast_issues"] = contrast_blocks
        item["contrast_warnings"] = contrast_warns
        for hit in contrast_blocks:
            issues.append(
                f"Slide {item['slide']}: low-contrast-text — {hit['text']!r} has {hit['contrast']:.2f}:1 "
                f"rendered contrast (text RGB {hit['text_rgb']} on bg RGB {hit['bg_rgb']} at ({hit['x']},{hit['y']})); "
                "fix text color or backdrop contrast."
            )
        for warn in contrast_warns:
            warnings.append(
                f"Slide {item['slide']}: borderline-contrast-text — {warn['text']!r} has {warn['contrast']:.2f}:1 "
                f"rendered contrast (text RGB {warn['text_rgb']} on bg RGB {warn['bg_rgb']})."
            )

        card_overflows = evaluate_text_card_containment(
            vis_text_boxes,
            vis_cards,
            canvas_w=width,
        )
        item["card_overflow_issues"] = card_overflows
        for ov in card_overflows:
            issues.append(
                f"Slide {item['slide']}: text-overflows-card — {ov['text']!r} overflows card {ov['card_id']} "
                f"(right=+{ov['overflow_right_px']}px, bottom=+{ov['overflow_bottom_px']}px); {ov['hint']}"
            )

    # Evaluate interactive viewport scaling & aspect-ratio check
    expected_aspect = float(width) / float(max(1, height))
    stage_rect = interactive_check.get("stageRect")
    slide_rect = interactive_check.get("slideRect")
    stage_off = interactive_check.get("stageOffset")
    slide_off = interactive_check.get("slideOffset")
    if not stage_rect:
        issues.append(
            f"stage-overflow: no visible stage element (.deck-stage / [data-stage] / main) found at {vp_w}x{vp_h}"
        )
    else:
        for label, r, off in (("stage", stage_rect, stage_off), ("slide", slide_rect, slide_off)):
            if not r:
                continue
            if r["left"] < -2 or r["top"] < -2 or r["right"] > vp_w + 2 or r["bottom"] > vp_h + 2:
                issues.append(
                    f"stage-overflow: interactive {vp_w}x{vp_h} {label} extends outside viewport "
                    f"(left={r['left']}, top={r['top']}, right={r['right']}, bottom={r['bottom']})"
                )
            elif r["width"] > vp_w + 2 or r["height"] > vp_h + 2:
                issues.append(
                    f"stage-overflow: interactive {vp_w}x{vp_h} {label} failed to scale down "
                    f"({r['width']}x{r['height']})"
                )
            if r["height"] > 0:
                ratio_err = abs((r["width"] / r["height"]) - expected_aspect)
                if ratio_err > 0.03:
                    issues.append(
                        f"stage-overflow: interactive {vp_w}x{vp_h} {label} aspect ratio distorted "
                        f"({r['width']}x{r['height']}, ratio={r['width'] / r['height']:.3f} != {expected_aspect:.3f})"
                    )
            if off and (off["width"] != width or off["height"] != height):
                # Allow outer <main> wrapper when inner slide itself is width x height
                if not (label == "stage" and interactive_check.get("matchedSelector") == "main" and slide_off == {"width": width, "height": height}):
                    issues.append(
                        f"stage-overflow: interactive {vp_w}x{vp_h} {label} logical size shrunk "
                        f"(offset={off['width']}x{off['height']} != {width}x{height})"
                    )
    if interactive_check.get("page_errors"):
        issues.append(f"interactive {vp_w}x{vp_h} page errors: {interactive_check['page_errors']}")

    frames = {row["slide"]: row for row in prior_frames or []}
    for entry in results:
        frames[entry["slide"]] = entry["metrics"].pop("chromeFrame")
    ordered_frames = [frames[n] for n in sorted(frames)]
    chrome_issues = _chrome_checks.audit(html_path, out_dir.parent, ordered_frames, slide_count)
    issues.extend(f"{item['code']} {json.dumps(item, ensure_ascii=False)}" for item in chrome_issues)
    return {
        "ok": len(issues) == 0,
        "chrome_issues": chrome_issues,
        "chrome_frames": ordered_frames,
        "width": width,
        "height": height,
        "issues": issues,
        "warnings": warnings,
        "slides": results,
        "interactive_viewport_check": interactive_check,
    }


def render_pptx_to_pngs(pptx_path: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("pptx-s*.png"):
        old.unlink()

    pdftoppm = shutil.which("pdftoppm")
    soffice = find_soffice()
    if soffice:
        with tempfile.TemporaryDirectory(prefix="pptx-pdf-") as tmp:
            tmp_dir = Path(tmp)
            proc = subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", str(tmp_dir), str(pptx_path)],
                capture_output=True,
                text=True,
                timeout=90,
            )
            pdfs = list(tmp_dir.glob("*.pdf"))
            if proc.returncode == 0 and pdfs and pdftoppm:
                prefix = tmp_dir / "slide"
                p2 = subprocess.run(
                    [pdftoppm, "-png", "-r", "144", str(pdfs[0]), str(prefix)],
                    capture_output=True,
                    text=True,
                    timeout=90,
                )
                pages = sorted(tmp_dir.glob("slide-*.png"))
                if p2.returncode == 0 and pages:
                    saved = []
                    for i, src in enumerate(pages, start=1):
                        dst = out_dir / f"pptx-s{i}.png"
                        shutil.copy2(src, dst)
                        saved.append(str(dst))
                    return {"renderer": "libreoffice+pdftoppm", "ok": True, "images": saved}
            return {
                "renderer": "libreoffice",
                "ok": False,
                "error": f"rc={proc.returncode} stderr={proc.stderr.strip()}",
                "images": [],
            }

    # macOS Keynote PDF export + pdftoppm fallback (avoids qlmanage PDF-in-<img> broken shapes)
    keynote_app = Path("/Applications/Keynote.app")
    if sys.platform == "darwin" and keynote_app.exists() and pdftoppm:
        import fcntl
        import time as _time

        lock_path = Path(tempfile.gettempdir()) / "oil-ppt-keynote-export.lock"
        with open(lock_path, "w") as lock_fp:
            fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX)
            try:
                # Ensure Keynote is running in the background before AppleScript touches it (avoids -600)
                subprocess.run(
                    ["open", "-g", "-a", "Keynote"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                with tempfile.TemporaryDirectory(prefix="pptx-keynote-") as tmp:
                    tmp_dir = Path(tmp)
                    pdf_out = tmp_dir / "deck.pdf"
                    abs_pptx = str(pptx_path.resolve())
                    script = f'''
tell application "Keynote"
    launch
    set theDoc to open POSIX file "{abs_pptx}"
    export theDoc to POSIX file "{pdf_out}" as PDF with properties {{PDF image quality:Best}}
    close theDoc saving no
end tell
'''
                    proc = None
                    for attempt in range(2):
                        try:
                            proc = subprocess.run(
                                ["osascript", "-e", script],
                                capture_output=True,
                                text=True,
                                timeout=60,
                            )
                        except subprocess.TimeoutExpired:
                            return {
                                "renderer": "keynote+pdftoppm",
                                "ok": False,
                                "error": "Keynote AppleScript export timed out (60s)",
                                "images": [],
                            }
                        if proc.returncode == 0 and pdf_out.is_file():
                            break
                        if attempt == 0 and ("-600" in (proc.stderr or "") or "not running" in (proc.stderr or "").lower()):
                            subprocess.run(["open", "-g", "-a", "Keynote"], capture_output=True, timeout=15)
                            _time.sleep(2.0)
                            continue
                        break

                    if proc and proc.returncode == 0 and pdf_out.is_file():
                        prefix = tmp_dir / "slide"
                        p2 = subprocess.run(
                            [pdftoppm, "-png", "-r", "144", str(pdf_out), str(prefix)],
                            capture_output=True,
                            text=True,
                            timeout=60,
                        )
                        pages = sorted(tmp_dir.glob("slide-*.png"))
                        if p2.returncode == 0 and pages:
                            saved = []
                            for i, src in enumerate(pages, start=1):
                                dst = out_dir / f"pptx-s{i}.png"
                                shutil.copy2(src, dst)
                                saved.append(str(dst))
                            return {"renderer": "keynote+pdftoppm", "ok": True, "images": saved}
                    return {
                        "renderer": "keynote+pdftoppm",
                        "ok": False,
                        "error": f"rc={proc.returncode if proc else -1} stderr={(proc.stderr if proc else '').strip()}",
                        "images": [],
                    }
            finally:
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)

    return {
        "renderer": "none",
        "ok": False,
        "error": "Neither LibreOffice (soffice) nor macOS Keynote+pdftoppm is available",
        "images": [],
    }


def _rgb_hex(fill: Any) -> str | None:
    try:
        if fill.type is None:
            return None
        fc = fill.fore_color
        if fc and fc.rgb is not None:
            return f"#{str(fc.rgb).upper()}"
    except Exception:
        return None
    return None


PPTX_SIZE_WARNING_BYTES = 15 * 1024 * 1024

_CROSS_PLATFORM_SAFE_FONTS = {
    "arial",
    "arial black",
    "calibri",
    "cambria",
    "consolas",
    "courier new",
    "dejavu sans",
    "dejavu serif",
    "georgia",
    "helvetica",
    "helvetica neue",
    "hiragino sans gb",
    "liberation sans",
    "liberation serif",
    "menlo",
    "microsoft yahei",
    "noto sans",
    "noto serif",
    "pingfang sc",
    "segoe ui",
    "simhei",
    "simsun",
    "songti sc",
    "source han sans",
    "source han serif",
    "stsongti-sc-black",
    "tahoma",
    "times new roman",
    "trebuchet ms",
    "verdana",
}


def audit_pptx(
    pptx_path: Path,
    spec_path: Path | None = None,
    expected_width: int | None = None,
    expected_height: int | None = None,
    media_slot_slides: set[int] | None = None,
) -> dict[str, Any]:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pptx.oxml.ns import qn

    if not pptx_path.is_file():
        return {"ok": False, "error": f"Missing PPTX file: {pptx_path}", "issues": [f"Missing {pptx_path}"], "warnings": []}

    spec: dict[str, Any] = {}
    if spec_path and spec_path.is_file():
        spec = json.loads(spec_path.read_text(encoding="utf-8"))

    pptx_bytes = pptx_path.stat().st_size
    pptx_size_mb = round(pptx_bytes / (1024.0 * 1024.0), 2)

    prs = Presentation(str(pptx_path))
    width_in = prs.slide_width.inches
    height_in = prs.slide_height.inches
    actual_ratio = width_in / max(1e-6, height_in)
    if expected_width is not None and expected_height is not None and expected_height > 0:
        target_ratios = [(float(expected_width) / float(expected_height), f"{expected_width}:{expected_height}")]
    elif isinstance(spec.get("canvas"), dict) and spec["canvas"].get("width") and spec["canvas"].get("height"):
        cw = float(spec["canvas"]["width"])
        ch = float(spec["canvas"]["height"])
        target_ratios = [(cw / ch, f"{int(cw)}:{int(ch)}")]
    else:
        target_ratios = [
            (16.0 / 9.0, "16:9"),
            (3.0 / 4.0, "3:4"),
            (9.0 / 16.0, "9:16"),
            (1.0, "1:1"),
        ]
    ratio_ok = any(abs(actual_ratio - tr) < 0.02 for tr, _ in target_ratios)

    issues: list[str] = []
    warnings: list[str] = []
    if pptx_bytes > PPTX_SIZE_WARNING_BYTES:
        warnings.append(
            f"pptx-file-size — PPTX is {pptx_size_mb:.2f} MB (> 15 MB); "
            "compress large opaque images to JPEG or inspect embedded PNG assets."
        )
    if not ratio_ok:
        expected_lbl = target_ratios[0][1] if len(target_ratios) == 1 else "16:9 / 3:4 / 9:16 / 1:1"
        issues.append(f"Slide ratio {width_in:.3f}x{height_in:.3f} in is not {expected_lbl}")

    spec_slides = spec.get("slides", []) if isinstance(spec, dict) else []
    if spec_slides and len(prs.slides) != len(spec_slides):
        issues.append(f"Expected {len(spec_slides)} slides from spec, got {len(prs.slides)}")
    elif not prs.slides:
        issues.append("PPTX contains 0 slides")

    slides_report: list[dict[str, Any]] = []
    arial_black_slides: list[int] = []
    nonstandard_fonts: set[str] = set()
    for s_idx, slide in enumerate(prs.slides, start=1):
        slide_spec = spec_slides[s_idx - 1] if s_idx <= len(spec_slides) else {}
        tier = str(slide_spec.get("tier", "")).upper()
        slide_type = str(slide_spec.get("type", "")).lower()

        text_shapes = 0
        non_empty_texts: list[str] = []
        fonts: set[str] = set()
        pictures: list[dict[str, Any]] = []
        auto_shapes = 0
        fill_counts: dict[str, int] = {}
        tile_candidates: list[tuple[float, float, str]] = []

        bg_el = slide._element.cSld.find(qn("p:bg"))
        has_picture_bg = bool(bg_el is not None and bg_el.find(".//" + qn("a:blip")) is not None)

        def _collect_tf_fonts(tf: Any) -> None:
            for para in tf.paragraphs:
                if para.font and para.font.name:
                    fonts.add(para.font.name)
                for run in para.runs:
                    if run.font and run.font.name:
                        fonts.add(run.font.name)
                    r_pr = run._r.find(qn("a:rPr"))
                    if r_pr is not None:
                        latin_el = r_pr.find(qn("a:latin"))
                        if latin_el is not None and latin_el.get("typeface"):
                            fonts.add(str(latin_el.get("typeface")))

        for shape in slide.shapes:
            if shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        ctxt = cell.text_frame.text.strip()
                        if ctxt:
                            text_shapes += 1
                            non_empty_texts.append(ctxt[:60])
                        _collect_tf_fonts(cell.text_frame)
            elif shape.has_text_frame:
                txt = shape.text_frame.text.strip()
                if txt:
                    text_shapes += 1
                    non_empty_texts.append(txt[:60])
                _collect_tf_fonts(shape.text_frame)

            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                blob = shape.image.blob
                pictures.append(
                    {
                        "name": shape.name,
                        "size_px": list(shape.image.size),
                        "sha256_prefix": hashlib.sha256(blob).hexdigest()[:12],
                        "left_in": round(shape.left.inches, 3),
                        "top_in": round(shape.top.inches, 3),
                        "width_in": round(shape.width.inches, 3),
                        "height_in": round(shape.height.inches, 3),
                    }
                )

            if shape.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE:
                auto_shapes += 1
                hex_c = _rgb_hex(shape.fill)
                if hex_c:
                    fill_counts[hex_c] = fill_counts.get(hex_c, 0) + 1
                    # Filter out tiny indicator dots (< 0.25 in) and full-width rules when checking grid tiles
                    w_in = shape.width.inches
                    h_in = shape.height.inches
                    if 0.25 <= w_in <= 2.5 and 0.25 <= h_in <= 2.5:
                        tile_candidates.append((round(shape.top.inches, 3), round(shape.left.inches, 3), hex_c))

        for fname in fonts:
            fl = fname.strip().lower()
            if fl == "arial black":
                if s_idx not in arial_black_slides:
                    arial_black_slides.append(s_idx)
            elif fl and fl not in _CROSS_PLATFORM_SAFE_FONTS and not fl.startswith("+"):
                nonstandard_fonts.add(fname)

        if text_shapes == 0 and s_idx not in (media_slot_slides or set()):
            issues.append(f"Slide {s_idx}: no editable non-empty text frames")

        # T1 cover plate check
        if tier == "T1" or slide_type == "cover_t1" or (
            isinstance(slide_spec.get("background"), dict) and slide_spec["background"].get("plate")
        ):
            if not has_picture_bg and not any(
                p["width_in"] >= width_in * 0.75 and p["height_in"] >= height_in * 0.73 for p in pictures
            ):
                issues.append(f"Slide {s_idx} (T1): missing full-bleed background plate image")

        # T3 proportion grid check when spec defines a grid
        grid_spec = slide_spec.get("grid") if isinstance(slide_spec, dict) else None
        if isinstance(grid_spec, dict):
            expected_total = int(grid_spec.get("totalTiles") or (grid_spec.get("cols", 0) * grid_spec.get("rows", 0)))
            lit_color = str(grid_spec.get("litColor", "#4D6BFE")).upper()
            expected_lit = grid_spec.get("litTiles", [])
            if expected_total > 0:
                if len(tile_candidates) < expected_total:
                    issues.append(f"Slide {s_idx}: expected {expected_total} native grid tiles, found {len(tile_candidates)}")
                lit_tiles = [(t, l) for (t, l, c) in tile_candidates if c == lit_color]
                if expected_lit and len(lit_tiles) != len(expected_lit):
                    issues.append(
                        f"Slide {s_idx}: expected {len(expected_lit)} {lit_color} grid tiles, found {len(lit_tiles)}"
                    )
                elif expected_lit and len(tile_candidates) == expected_total:
                    ys = sorted({t for (t, _, _) in tile_candidates})
                    xs = sorted({l for (_, l, _) in tile_candidates})
                    actual_rc = sorted([ys.index(t), xs.index(l)] for (t, l) in lit_tiles)
                    if actual_rc != sorted(expected_lit):
                        issues.append(f"Slide {s_idx}: lit tile coords {actual_rc} != spec {sorted(expected_lit)}")

        if slide_type == "bar_chart_t3":
            bars = slide_spec.get("bars") or []
            if auto_shapes < len(bars):
                issues.append(f"Slide {s_idx} (bar_chart_t3): expected >= {len(bars)} bar shapes, got {auto_shapes}")
            if text_shapes < len(bars) + 1:
                issues.append(f"Slide {s_idx} (bar_chart_t3): expected >= {len(bars) + 1} text frames")
        elif slide_type == "proportion_bar_t3":
            segs = slide_spec.get("segments") or []
            if auto_shapes < len(segs):
                issues.append(f"Slide {s_idx} (proportion_bar_t3): expected >= {len(segs)} segment shapes, got {auto_shapes}")
        elif slide_type == "spec_table_t3":
            rows = slide_spec.get("rows") or []
            cols = slide_spec.get("columns") or []
            if auto_shapes < len(rows):
                issues.append(f"Slide {s_idx} (spec_table_t3): expected >= {len(rows)} hairline/symbol shapes, got {auto_shapes}")
            if text_shapes < len(cols) + len(rows):
                issues.append(f"Slide {s_idx} (spec_table_t3): expected >= {len(cols) + len(rows)} text frames")
        elif slide_type == "step_columns_t3":
            cols = slide_spec.get("columns") or slide_spec.get("steps") or []
            if auto_shapes < len(cols) * 2:
                issues.append(f"Slide {s_idx} (step_columns_t3): expected >= {len(cols) * 2} shapes, got {auto_shapes}")

        # T3 / T4 must not cheat with a full-slide raster screenshot (except gradient backdrop on proportion_bar_t3)
        bg_spec = slide_spec.get("background") if isinstance(slide_spec.get("background"), dict) else {}
        has_grad_backdrop = slide_type == "proportion_bar_t3" and (
            bool(slide_spec.get("gradient")) or bg_spec.get("type") == "monochrome-gradient"
        )
        if tier in ("T3", "T4") and not has_grad_backdrop:
            if any(p["width_in"] > width_in * 0.75 and p["height_in"] > height_in * 0.66 for p in pictures):
                issues.append(f"Slide {s_idx} ({tier}): contains full-slide raster image instead of native shapes")

        slides_report.append(
            {
                "slide": s_idx,
                "tier": tier or None,
                "layout": slide_type or None,
                "total_shapes": len(slide.shapes),
                "editable_text_frames": text_shapes,
                "auto_shapes": auto_shapes,
                "fill_counts": fill_counts,
                "has_picture_bg": has_picture_bg,
                "pictures_count": len(pictures),
                "pictures": pictures,
                "fonts": sorted(fonts),
                "sample_texts": non_empty_texts[:6],
            }
        )

    if arial_black_slides:
        sl_lbl = ", ".join(f"s{n}" for n in arial_black_slides)
        warnings.append(
            f"pptx-heavy-font-widening — Slide(s) {sl_lbl} use 'Arial Black' (mapped from font-weight >= 800), "
            "which renders wider than web sans fonts in Keynote/PowerPoint; verify headline wraps or use weight 700."
        )
    if nonstandard_fonts:
        f_lbl = ", ".join(sorted(nonstandard_fonts)[:6])
        warnings.append(
            f"pptx-nonstandard-font — Font(s) [{f_lbl}] may fall back on systems without local installation; "
            "verify Keynote/PowerPoint line wraps."
        )

    try:
        _h2p = _load_sibling_module("html_to_pptx")
        if _h2p is None or not hasattr(_h2p, "audit_pptx_timing_xml"):
            issues.append(
                "pptx-timing-audit-unavailable — sibling html_to_pptx.audit_pptx_timing_xml could not be loaded."
            )
        else:
            issues.extend(_h2p.audit_pptx_timing_xml(pptx_path))
    except Exception as exc:
        issues.append(f"pptx-timing-audit-error — failed to audit OOXML <p:timing>: {exc}")

    return {
        "ok": len(issues) == 0,
        "pptx_path": str(pptx_path),
        "pptx_bytes": pptx_bytes,
        "pptx_size_mb": pptx_size_mb,
        "dimensions_in": [round(width_in, 4), round(height_in, 4)],
        "slide_count": len(prs.slides),
        "issues": issues,
        "warnings": warnings,
        "slides": slides_report,
    }


def check_html_pptx_image_parity(
    html_rep: dict[str, Any] | None,
    pptx_audit: dict[str, Any] | None,
) -> list[str]:
    """Fail if any PPTX slide drops a visible HTML <img> element during export."""
    if not isinstance(html_rep, dict) or not isinstance(pptx_audit, dict):
        return []
    pptx_by_slide = {
        int(s["slide"]): s
        for s in (pptx_audit.get("slides") or [])
        if isinstance(s, dict) and isinstance(s.get("slide"), int)
    }
    parity_issues: list[str] = []
    for h_slide in (html_rep.get("slides") or []):
        if not isinstance(h_slide, dict) or not isinstance(h_slide.get("slide"), int):
            continue
        s_idx = int(h_slide["slide"])
        p_slide = pptx_by_slide.get(s_idx)
        if p_slide is None:
            continue
        metrics = h_slide.get("metrics") or {}
        if "allVisibleImgCount" in metrics:
            html_img_count = int(metrics.get("allVisibleImgCount") or 0)
            full_bleed_count = int(metrics.get("fullBleedImgCount") or 0)
        else:
            vis_imgs = metrics.get("visibleImages") or []
            html_img_count = len(vis_imgs)
            cw = int(html_rep.get("width") or 1920)
            ch = int(html_rep.get("height") or 1080)
            full_bleed_count = sum(
                1
                for im in vis_imgs
                if int(im.get("x") or 0) <= 2
                and int(im.get("y") or 0) <= 2
                and int(im.get("w") or 0) >= cw - 4
                and int(im.get("h") or 0) >= ch - 4
            )
        has_pic_bg = bool(p_slide.get("has_picture_bg"))
        pptx_pic_count = int(
            p_slide["pictures_count"]
            if "pictures_count" in p_slide
            else len(p_slide.get("pictures") or [])
        )
        promoted_bg_imgs = min(1, full_bleed_count) if has_pic_bg else 0
        expected_min_pics = max(0, html_img_count - promoted_bg_imgs)
        if pptx_pic_count < expected_min_pics:
            parity_issues.append(
                f"Slide {s_idx}: pptx-missing-image — HTML renders {html_img_count} visible <img> element(s) "
                f"(expected >= {expected_min_pics} native PPTX <p:pic> shape(s)), "
                f"but PPTX slide contains only {pptx_pic_count}."
            )
    return parity_issues


def _load_font(size: int) -> Any:
    from PIL import ImageFont

    candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def mean_pixel_diff_pct(img_a: Path, img_b: Path) -> float | None:
    from PIL import Image, ImageChops

    if not img_a.is_file() or not img_b.is_file():
        return None
    a = Image.open(img_a).convert("RGB")
    b = Image.open(img_b).convert("RGB")
    if a.size != b.size:
        b = b.resize(a.size, Image.Resampling.LANCZOS)
    diff = ImageChops.difference(a, b)
    hist = diff.histogram()
    total_vals = a.size[0] * a.size[1] * 3
    changed = sum(hist[i] for c in range(3) for i in range(c * 256 + 13, (c + 1) * 256))
    return round(100.0 * changed / total_vals, 2)


def stitch_side_by_side(
    pairs: list[tuple[Path | None, str, Path | None, str]],
    out_path: Path,
    title: str,
    cell_width: int = 960,
    canvas_width: int | None = None,
    canvas_height: int | None = None,
    diff_pcts: list[float | None] | None = None,
) -> Path:
    from PIL import Image, ImageDraw

    cw = int(canvas_width) if canvas_width and canvas_width > 0 else 0
    ch = int(canvas_height) if canvas_height and canvas_height > 0 else 0
    if cw <= 0 or ch <= 0:
        for lp, _, rp, _ in pairs:
            for cand in (rp, lp):
                if cand and cand.is_file():
                    try:
                        with Image.open(cand) as im:
                            cw, ch, _ = msl.resolve_measure_canvas(im.width, im.height)
                            break
                    except Exception:
                        pass
            if cw > 0 and ch > 0:
                break
    if cw <= 0 or ch <= 0:
        cw, ch = 1920, 1080
    cell_height = round(cell_width * ch / cw)
    pad = 24
    gap = 20
    header_h = 56
    label_h = 34

    canvas_w = pad * 2 + cell_width * 2 + gap
    row_h = label_h + cell_height + pad
    canvas_h = header_h + pad + len(pairs) * row_h

    canvas = Image.new("RGB", (canvas_w, canvas_h), (11, 18, 32))
    draw = ImageDraw.Draw(canvas)
    title_font = _load_font(22)
    label_font = _load_font(16)

    draw.rectangle([0, 0, canvas_w, header_h], fill=(15, 23, 42))
    draw.text((pad, 15), title, fill=(241, 245, 249), font=title_font)

    for row_idx, (left_path, left_label, right_path, right_label) in enumerate(pairs):
        y0 = header_h + pad + row_idx * row_h
        if diff_pcts is not None and row_idx < len(diff_pcts):
            diff_pct = diff_pcts[row_idx]
        else:
            diff_pct = (
                mean_pixel_diff_pct(left_path, right_path)
                if (left_path and right_path)
                else None
            )
        diff_note = f"  [diff >12: {diff_pct}%]" if diff_pct is not None else ""

        for col_idx, (img_path, label) in enumerate([(left_path, left_label), (right_path, right_label + diff_note)]):
            x0 = pad + col_idx * (cell_width + gap)
            draw.rectangle([x0, y0, x0 + cell_width, y0 + label_h], fill=(20, 30, 51))
            draw.text((x0 + 12, y0 + 7), label, fill=(203, 213, 225), font=label_font)

            box_y = y0 + label_h
            if img_path and img_path.is_file():
                im = Image.open(img_path).convert("RGB")
                if im.size != (cell_width, cell_height):
                    im = im.resize((cell_width, cell_height), Image.Resampling.LANCZOS)
                canvas.paste(im, (x0, box_y))
            else:
                draw.rectangle([x0, box_y, x0 + cell_width, box_y + cell_height], fill=(30, 41, 59))
                draw.text((x0 + 24, box_y + 24), f"MISSING: {img_path}", fill=(248, 113, 113), font=label_font)

            draw.rectangle([x0, y0, x0 + cell_width, box_y + cell_height], outline=(51, 65, 85), width=1)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, compress_level=1)
    return out_path


def find_reference_images(ref_dir: Path, slide_count: int) -> list[Path | None]:
    by_num = discover_reference_images(ref_dir)
    return [by_num.get(number) for number in range(1, slide_count + 1)]


BG_DELTA_E_THRESHOLD = 12.0
BG_TEXTURE_REF_MIN = 1.85
BG_TEXTURE_HTML_FLAT_MAX = 0.90
BG_TEXTURE_RATIO_MIN = 0.48
HEADLINE_HEIGHT_RATIO_MIN = 0.80
# Allow light/regular Chinese headline weights (300–500) without false positives
# while still blocking severe ink/contrast collapse (< 0.55) or height collapse (< 0.80).
HEADLINE_INK_WEIGHT_RATIO_MIN = 0.55
EXTRA_TEXT_RATIO_MAX = 1.30

_HEADLINE_WINDOWS: list[tuple[str, int, int, int, int, float, int | None, int | None]] = [
    ("left_narrow", 14, 156, 33, 156, 1.08, 440, None),
    ("left", 14, 240, 33, 175, 1.12, 440, None),
    ("left_wide", 14, 336, 33, 175, 1.04, 440, None),
    ("right_narrow", 280, 466, 33, 175, 1.08, None, 1080),
    ("right", 240, 466, 33, 175, 1.05, None, 920),
    ("full", 14, 466, 33, 156, 0.96, None, None),
    ("bot_left", 14, 260, 115, 248, 0.94, 440, None),
]


def _rgb_to_lab(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    def _lin(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = _lin(rgb[0]), _lin(rgb[1]), _lin(rgb[2])
    x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047
    y = (r * 0.2126729 + g * 0.7151522 + b * 0.0721750) / 1.00000
    z = (r * 0.0193339 + g * 0.1191920 + b * 0.9503041) / 1.08883

    def _f(t: float) -> float:
        return t ** (1.0 / 3.0) if t > 0.008856 else (7.787 * t + 16.0 / 116.0)

    fx, fy, fz = _f(x), _f(y), _f(z)
    return (116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz))


def delta_e_cie76(rgb1: tuple[int, int, int], rgb2: tuple[int, int, int]) -> float:
    l1, a1, b1 = _rgb_to_lab(rgb1)
    l2, a2, b2 = _rgb_to_lab(rgb2)
    return math.sqrt((l1 - l2) ** 2 + (a1 - a2) ** 2 + (b1 - b2) ** 2)


def _compare_slide_backgrounds(
    r_w: Image.Image,
    r_rgb: Image.Image,
    h_w: Image.Image,
    h_rgb: Image.Image,
) -> dict[str, Any]:
    r_bg = msl._extract_background_and_gradient(r_w, raw_rgb=r_rgb)
    h_bg = msl._extract_background_and_gradient(h_w, raw_rgb=h_rgb)
    if r_bg["polarity"] != h_bg["polarity"]:
        ww, wh = r_w.width, r_w.height
        pw = max(6, round(20 * ww / 480))
        ph = max(6, round(14 * wh / 270))
        joint: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for y_base in (4, 36, 72, 112, 148):
            y = round(y_base * wh / 270)
            for x_base in (4, 64, 140, 220, 300, 380, 456):
                x = round(x_base * ww / 480)
                rp = msl._sample_patch(r_w, x, y, pw, ph)
                hp = msl._sample_patch(h_w, x, y, pw, ph)
                if rp["std"] <= 14.0 and hp["std"] <= 14.0:
                    joint.append((rp, hp))
        if len(joint) >= 3:
            r_med = (
                int(round(statistics.median(p[0]["rgb"][0] for p in joint))),
                int(round(statistics.median(p[0]["rgb"][1] for p in joint))),
                int(round(statistics.median(p[0]["rgb"][2] for p in joint))),
            )
            h_med = (
                int(round(statistics.median(p[1]["rgb"][0] for p in joint))),
                int(round(statistics.median(p[1]["rgb"][1] for p in joint))),
                int(round(statistics.median(p[1]["rgb"][2] for p in joint))),
            )
            if (msl._luminance(r_med) >= 0.5) == (msl._luminance(h_med) >= 0.5):
                r_tex = round(
                    float(
                        statistics.median(
                            msl._patch_texture_energy(r_rgb, p[0]["rect_work"], work_size=(ww, wh)) for p in joint
                        )
                    ),
                    2,
                )
                h_tex = round(
                    float(
                        statistics.median(
                            msl._patch_texture_energy(h_rgb, p[1]["rect_work"], work_size=(ww, wh)) for p in joint
                        )
                    ),
                    2,
                )
                return {
                    "ref_bg_rgb": r_med,
                    "html_bg_rgb": h_med,
                    "ref_bg_hex": msl._rgb_to_hex(r_med),
                    "html_bg_hex": msl._rgb_to_hex(h_med),
                    "delta_e": round(delta_e_cie76(r_med, h_med), 2),
                    "ref_texture": r_tex,
                    "html_texture": h_tex,
                }
    return {
        "ref_bg_rgb": r_bg["bg_rgb"],
        "html_bg_rgb": h_bg["bg_rgb"],
        "ref_bg_hex": r_bg["bg_hex"],
        "html_bg_hex": h_bg["bg_hex"],
        "delta_e": round(delta_e_cie76(r_bg["bg_rgb"], h_bg["bg_rgb"]), 2),
        "ref_texture": r_bg["bg_texture_energy"],
        "html_texture": h_bg["bg_texture_energy"],
    }


def _get_zone_bg_and_masks(
    im: Image.Image,
    wx0: int,
    wy0: int,
    wx1: int,
    wy1: int,
) -> tuple[tuple[int, int, int], str, Image.Image, Image.Image]:
    patches = []
    step_x = max(8, (wx1 - wx0) // 6)
    step_y = max(8, (wy1 - wy0) // 5)
    for y in range(max(2, wy0 - 10), min(im.height - 14, wy1 + 4), step_y):
        for x in range(wx0, max(wx0 + 1, wx1 - 16), step_x):
            patches.append(msl._sample_patch(im, x, y, 16, 12))
    smooth = [p for p in patches if p["std"] <= 16.0] or sorted(patches, key=lambda p: p["std"])[:5]
    best_cluster: list[dict[str, Any]] = []
    for seed in smooth:
        cl = [p for p in smooth if msl._rgb_dist(seed["rgb"], p["rgb"]) <= 28.0]
        if len(cl) > len(best_cluster):
            best_cluster = cl
    bg_rgb = (
        int(round(statistics.median(p["rgb"][0] for p in best_cluster))),
        int(round(statistics.median(p["rgb"][1] for p in best_cluster))),
        int(round(statistics.median(p["rgb"][2] for p in best_cluster))),
    )
    pol = "light" if msl._luminance(bg_rgb) >= 0.5 else "dark"
    gray = im.convert("L")
    bg_l = int(round(msl._luminance(bg_rgb) * 255.0))
    if pol == "light":
        ink_cut = max(20, bg_l - 62)
        lum_mask = gray.point(lambda v: 255 if v < ink_cut else 0)
    else:
        ink_cut = min(235, bg_l + 62)
        lum_mask = gray.point(lambda v: 255 if v > ink_cut else 0)
    bg_im = Image.new("RGB", im.size, bg_rgb)
    diff = ImageChops.difference(im, bg_im)
    r_d, g_d, b_d = diff.split()
    max_d = ImageChops.lighter(ImageChops.lighter(r_d, g_d), b_d)
    bg_near_mask = max_d.point(lambda v: 255 if v <= 42 else 0)
    if pol == "dark":
        chroma_mask = max_d.point(lambda v: 255 if v > 108 else 0)
        ink_mask = ImageChops.lighter(lum_mask, chroma_mask)
    else:
        ink_mask = lum_mask
    return bg_rgb, pol, ink_mask, bg_near_mask


def _split_merged_bands(rc: list[int], raw_bands: list[tuple[int, int]]) -> list[tuple[int, int]]:
    queue = list(raw_bands)
    for _ in range(3):
        next_bands: list[tuple[int, int]] = []
        changed = False
        for s, e in queue:
            span = e - s
            if 26 <= span <= 130:
                mid0 = s + max(6, int(span * 0.25))
                mid1 = e - max(6, int(span * 0.25))
                if mid1 > mid0:
                    min_idx = min(range(mid0, mid1), key=lambda k: rc[k])
                    peak = max(rc[s:e])
                    left_peak = max(rc[s:min_idx]) if min_idx > s else 0
                    right_peak = max(rc[min_idx + 1 : e]) if min_idx + 1 < e else 0
                    valley_cap = 0.38 if span > 42 else 0.26
                    if (
                        peak > 0
                        and rc[min_idx] <= peak * valley_cap
                        and left_peak >= peak * 0.45
                        and right_peak >= peak * 0.45
                        and (min_idx - s) >= 6
                        and (e - (min_idx + 1)) >= 6
                    ):
                        next_bands.append((s, min_idx))
                        next_bands.append((min_idx + 1, e))
                        changed = True
                        continue
            next_bands.append((s, e))
        queue = next_bands
        if not changed:
            break
    return queue


def _measure_window_headline(
    im: Image.Image,
    wx0: int,
    wx1: int,
    wy0: int = 33,
    wy1: int = 175,
    max_start_x_px: int | None = None,
    min_start_x_px: int | None = None,
) -> dict[str, Any] | None:
    bg_rgb, pol, ink_mask, bg_near_mask = _get_zone_bg_and_masks(im, wx0, wy0, wx1, wy1)
    w = max(1, wx1 - wx0)
    scan_y0 = 4 if wy0 <= 40 else wy0
    rc, _ = msl._row_and_col_counts(ink_mask, wx0, scan_y0, wx1, wy1)
    min_row_px = max(4, int(w * 0.035))
    raw_bands = msl._extract_bands(rc, min_val=min_row_px, min_gap=1, min_span=3)
    bands = _split_merged_bands(rc, raw_bands)

    has_big_illus = any((e - s) * msl.SCALE > 212 for s, e in bands if (scan_y0 + e) > wy0)

    t_lines = []
    for s, e in bands:
        abs_y0 = scan_y0 + s
        abs_y1 = scan_y0 + e
        if abs_y1 <= wy0 + 2 or abs_y0 < 22:
            continue
        h_px = (e - s) * msl.SCALE
        if 24 <= h_px <= 212:
            crop = ink_mask.crop((wx0, abs_y0, wx1, abs_y1))
            bb = crop.getbbox()
            if not bb:
                continue
            x_start_px = (wx0 + bb[0]) * msl.SCALE
            if max_start_x_px is not None and x_start_px > max_start_x_px:
                continue
            if min_start_x_px is not None and x_start_px < min_start_x_px:
                continue
            bw = (bb[2] - bb[0]) * msl.SCALE
            if bw < 88:
                continue
            line_ink = crop.crop(bb)
            den = ImageStat.Stat(line_ink).mean[0] / 255.0
            line_bg = bg_near_mask.crop((wx0 + bb[0], abs_y0, wx0 + bb[2], abs_y1))
            bg_frac = ImageStat.Stat(line_bg).mean[0] / 255.0
            bimodal = min(1.0, den + bg_frac)
            if 0.10 <= den <= 1.00 and bimodal >= 0.65:
                t_lines.append((abs_y0, abs_y1, h_px, bw, den, bimodal, bb))
    if not t_lines:
        return None
    max_h = max(ln[2] for ln in t_lines)
    tall = [ln for ln in t_lines if ln[2] >= max(36, int(max_h * 0.72))]
    if not tall:
        return None
    cluster = [tall[0]]
    for ln in tall[1:]:
        if (ln[0] - cluster[-1][1]) * msl.SCALE <= 72:
            cluster.append(ln)
        else:
            break
    med_h = int(round(statistics.median(ln[2] for ln in cluster)))
    tallest_h = max(ln[2] for ln in cluster)
    line_den = statistics.mean(ln[4] for ln in cluster)
    bimodal_avg = statistics.mean(ln[5] for ln in cluster)
    max_bw = max(ln[3] for ln in cluster)
    cy0 = cluster[0][0]
    cy1 = cluster[-1][1]
    cx0 = wx0 + min(ln[6][0] for ln in cluster)
    cx1 = wx0 + max(ln[6][2] for ln in cluster)
    box_den = ImageStat.Stat(ink_mask.crop((cx0, cy0, cx1, cy1))).mean[0] / 255.0
    return {
        "med_h": med_h,
        "max_h": tallest_h,
        "line_count": len(cluster),
        "box_h": (cy1 - cy0) * msl.SCALE,
        "line_den": line_den,
        "box_den": box_den,
        "bimodal": bimodal_avg,
        "max_bw": max_bw,
        "has_big_illus": has_big_illus,
        "bg_rgb": bg_rgb,
        "pol": pol,
        "y0": cy0 * msl.SCALE,
        "y1": cy1 * msl.SCALE,
        "x0": cx0 * msl.SCALE,
        "x1": cx1 * msl.SCALE,
    }


def _pick_best_headline_pair(
    r_w: Image.Image,
    h_w: Image.Image,
) -> tuple[float, str, dict[str, Any], dict[str, Any]] | None:
    ww, wh = r_w.width, r_w.height
    sx = ww / 480.0
    sy = wh / 270.0
    best: tuple[float, str, dict[str, Any], dict[str, Any]] | None = None
    for wname, x0, x1, y0, y1, w_prio, max_sx, min_sx in _HEADLINE_WINDOWS:
        wx0 = max(2, round(x0 * sx))
        wx1 = min(ww - 2, max(wx0 + 8, round(x1 * sx)))
        wy0 = max(4, round(y0 * sy))
        wy1 = min(wh - 4, max(wy0 + 8, round(y1 * sy)))
        scaled_max_sx = round(max_sx * sx) if max_sx is not None else None
        scaled_min_sx = round(min_sx * sx) if min_sx is not None else None
        rh = _measure_window_headline(r_w, wx0, wx1, wy0, wy1, scaled_max_sx, scaled_min_sx)
        hh = _measure_window_headline(h_w, wx0, wx1, wy0, wy1, scaled_max_sx, scaled_min_sx)
        if not rh or not hh:
            continue
        if abs(rh["y0"] - hh["y0"]) > 170 or abs(rh["x0"] - hh["x0"]) > 140:
            continue
        illus_pen = 0.65 if (hh["has_big_illus"] or rh["has_big_illus"]) else 1.0
        width_factor = 1.0 if min(rh["max_bw"], hh["max_bw"]) >= round(200 * sx) else 0.72
        min_lden = min(rh["line_den"], hh["line_den"])
        den_factor = (min_lden ** 0.65) * (0.68 if min_lden < 0.23 else 1.0)
        pos_prox = 1.0 - (abs(rh["y0"] - hh["y0"]) / 600.0)
        score = (
            (min(rh["med_h"], hh["med_h"]) * 0.6 + rh["med_h"] * 0.4)
            * (hh["bimodal"] ** 1.3)
            * (rh["bimodal"] ** 0.9)
            * den_factor
            * illus_pen
            * width_factor
            * pos_prox
            * w_prio
        )
        if best is None or score > best[0]:
            best = (score, wname, rh, hh)
    return best


def _native_headline_ink_density(
    raw_rgb: Image.Image,
    bg_rgb: tuple[int, int, int],
    pol: str,
    bbox_1920: tuple[int, int, int, int],
    canvas_w: float = 1920.0,
    canvas_h: float = 1080.0,
) -> float:
    x0, y0, x1, y1 = bbox_1920
    sx = raw_rgb.width / float(canvas_w)
    sy = raw_rgb.height / float(canvas_h)
    crop = raw_rgb.crop(
        (
            max(0, int(x0 * sx)),
            max(0, int(y0 * sy)),
            min(raw_rgb.width, int(x1 * sx)),
            min(raw_rgb.height, int(y1 * sy)),
        )
    )
    if crop.width < 4 or crop.height < 4:
        return 0.0
    gray = crop.convert("L")
    bg_l = int(round(msl._luminance(bg_rgb) * 255.0))
    if pol == "light":
        ink_cut = max(20, bg_l - 68)
        lum_mask = gray.point(lambda v: 255 if v < ink_cut else 0)
        return ImageStat.Stat(lum_mask).mean[0] / 255.0
    ink_cut = min(235, bg_l + 68)
    lum_mask = gray.point(lambda v: 255 if v > ink_cut else 0)
    bg_im = Image.new("RGB", crop.size, bg_rgb)
    diff = ImageChops.difference(crop, bg_im)
    r_d, g_d, b_d = diff.split()
    max_d = ImageChops.lighter(ImageChops.lighter(r_d, g_d), b_d)
    chroma_mask = max_d.point(lambda v: 255 if v > 115 else 0)
    mask = ImageChops.lighter(lum_mask, chroma_mask)
    return ImageStat.Stat(mask).mean[0] / 255.0


def find_prompt_file(deck_dir: Path | None, idx: int) -> Path | None:
    if deck_dir is None:
        return None
    for sub in ("prompts", "assets/prompts"):
        pdir = deck_dir / sub
        if not pdir.is_dir():
            continue
        for cand in (f"s{idx}.txt", f"s0{idx}.txt", f"slide{idx}.txt", f"slide-{idx}.txt"):
            if (pdir / cand).is_file():
                return pdir / cand
        if idx == 1:
            covers = sorted(pdir.glob("cover*.txt"))
            if covers:
                return covers[-1]
    return None


def extract_prompt_text_lines(prompt_path: Path) -> list[str]:
    txt = prompt_path.read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"【(?:逐字)?文字[^】]*】(.*?)(?:【|$)", txt, re.S)
    block = m.group(1) if m else txt
    lines: list[str] = []
    for raw in block.splitlines():
        s = raw.strip()
        if not s:
            continue
        if "逐字渲染" in s or "不要多余文字" in s or "每条只出现一次" in s:
            continue
        s = re.sub(r"^[-*•]?\s*(?:\[[^\]]*\]\s*)+", "", s)
        s = re.sub(r"^[-*•]\s*", "", s)
        s = re.sub(r"（[^）]*(?:图标|底板|标识)[^）]*）", "", s)
        s = re.sub(r"^[^\s+]+小图标\s*\+\s*", "", s)
        s = s.strip()
        if s:
            lines.append(s)
    return lines


def extract_html_slide_text_segments(html_path: Path | None, slide_idx: int) -> list[str]:
    if not html_path or not html_path.is_file():
        return []
    txt = html_path.read_text(encoding="utf-8", errors="ignore")
    secs = re.findall(r"<section\b[^>]*\bdata-slide=[\"']\d+[\"'][^>]*>(.*?)</section>", txt, re.S | re.I) or re.findall(
        r"<section\b[^>]*\bclass=[\"'][^\"']*\bslide\b[^\"']*[\"'][^>]*>(.*?)</section>", txt, re.S | re.I
    )
    if 1 <= slide_idx <= len(secs):
        sec = secs[slide_idx - 1]
    else:
        m = re.search(rf"<section[^>]*\bdata-slide=[\"\x27]{slide_idx}[\"\x27][^>]*>(.*?)</section>", txt, re.S | re.I)
        if not m:
            return []
        sec = m.group(1)
    sec = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", sec, flags=re.S | re.I)
    if "data-media-slot" in sec:
        sec = re.sub(
            r"<([a-z0-9]+)\b[^>]*\bclass=[\"'][^\"']*\bmedia-slot-placeholder\b[^\"']*[\"'][^>]*>.*?</\1>",
            "",
            sec,
            flags=re.S | re.I,
        )
    parts = re.split(
        r"</?(?:div|p|h[1-6]|li|tr|td|th|header|footer|section|article|blockquote|br)\b[^>]*>",
        sec,
        flags=re.I,
    )
    segs: list[str] = []
    for part in parts:
        clean = html.unescape(re.sub(r"<[^>]+>", " ", part))
        clean = re.sub(r"\s+", " ", clean).strip()
        if re.sub(r"\s+", "", clean):
            segs.append(clean)
    return segs


def _norm_visible_text(s: str) -> str:
    s = re.sub(r"\s+", "", s)
    return s.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")


def evaluate_slide_fidelity(
    slide_idx: int,
    ref_path: Path | None,
    html_shot_path: Path | None,
    html_path: Path | None = None,
    prompt_path: Path | None = None,
    html_text_segments: list[str] | None = None,
) -> dict[str, Any]:
    """Compare one slide's Stage-1 reference draft vs Stage-2 HTML render and prompt text list."""
    issues: list[str] = []
    metrics: dict[str, Any] = {"slide": slide_idx}

    if ref_path and ref_path.is_file() and html_shot_path and html_shot_path.is_file():
        with Image.open(ref_path) as r_raw, Image.open(html_shot_path) as h_raw:
            r_rgb = r_raw.convert("RGB")
            h_rgb = h_raw.convert("RGB")
            canvas_w, canvas_h, _ = msl.resolve_measure_canvas(h_rgb.width, h_rgb.height)
            ww = max(16, canvas_w // msl.SCALE)
            wh = max(16, canvas_h // msl.SCALE)
            r_w = r_rgb.resize((ww, wh), Image.Resampling.BILINEAR)
            h_w = h_rgb.resize((ww, wh), Image.Resampling.BILINEAR)

        # 1. Background mismatch check
        bg_cmp = _compare_slide_backgrounds(r_w, r_rgb, h_w, h_rgb)
        de = bg_cmp["delta_e"]
        r_tex = bg_cmp["ref_texture"]
        h_tex = bg_cmp["html_texture"]
        tex_ratio = round(h_tex / max(1e-6, r_tex), 3) if r_tex > 0 else 1.0
        metrics["background"] = {
            "ref_bg_hex": bg_cmp["ref_bg_hex"],
            "html_bg_hex": bg_cmp["html_bg_hex"],
            "delta_e": de,
            "ref_texture": r_tex,
            "html_texture": h_tex,
            "texture_ratio": tex_ratio,
        }
        if de > BG_DELTA_E_THRESHOLD:
            issues.append(
                f"Slide {slide_idx}: background-mismatch — 背景应为与设计稿一致的底色与纸纹"
                f"（设计稿 {bg_cmp['ref_bg_hex']} vs HTML {bg_cmp['html_bg_hex']}，ΔE={de:.1f}），"
                f"用 bg-plate 或该页净板作 bg_image"
            )
        elif r_tex >= BG_TEXTURE_REF_MIN and (
            h_tex < BG_TEXTURE_HTML_FLAT_MAX or tex_ratio < BG_TEXTURE_RATIO_MIN
        ):
            issues.append(
                f"Slide {slide_idx}: background-mismatch — 背景应为与设计稿一致的纸纹肌理"
                f"（设计稿 texture={r_tex:.2f} vs HTML {h_tex:.2f}），用 bg-plate 或该页净板作 bg_image"
            )

        # 2. Headline scale & ink weight check
        best = _pick_best_headline_pair(r_w, h_w)
        if best:
            _, wname, rh, hh = best
            hr = hh["med_h"] / max(1, rh["med_h"])
            mhr = hh["max_h"] / max(1, rh["max_h"])
            h_ratio = round(min(hr, mhr), 3)
            r_lines = int(rh.get("line_count") or 1)
            h_lines = int(hh.get("line_count") or 1)
            r_box_h = max(1, int(rh.get("box_h") or rh["max_h"]))
            h_box_h = max(1, int(hh.get("box_h") or hh["max_h"]))
            box_h_ratio = round(h_box_h / float(r_box_h), 3)
            # When the reference raster merges a multi-line headline into fewer detected bands than
            # cleanly separated HTML lines of the same total block height, evaluate against total block height
            # rather than falsely comparing 1 HTML line against 2 merged reference lines.
            if h_lines > r_lines and box_h_ratio >= HEADLINE_HEIGHT_RATIO_MIN and h_ratio < HEADLINE_HEIGHT_RATIO_MIN:
                h_ratio = round(min(1.0, box_h_ratio), 3)
            r_box = (rh["x0"], rh["y0"], rh["x1"], rh["y1"])
            h_box = (hh["x0"], hh["y0"], hh["x1"], hh["y1"])
            r_nd = _native_headline_ink_density(r_rgb, rh["bg_rgb"], rh["pol"], r_box, canvas_w=canvas_w, canvas_h=canvas_h)
            h_nd = _native_headline_ink_density(h_rgb, hh["bg_rgb"], hh["pol"], h_box, canvas_w=canvas_w, canvas_h=canvas_h)
            den_ratio = round(h_nd / max(1e-6, r_nd), 3) if r_nd > 0 else 1.0
            est_px = int(min(180, max(32, round(rh["max_h"] * 1.12))))
            metrics["headline"] = {
                "window": wname,
                "ref_height_px": rh["max_h"],
                "html_height_px": hh["max_h"],
                "ref_med_height_px": rh["med_h"],
                "html_med_height_px": hh["med_h"],
                "ref_line_count": r_lines,
                "html_line_count": h_lines,
                "box_height_ratio": box_h_ratio,
                "height_ratio": h_ratio,
                "ref_ink_density": round(r_nd, 4),
                "html_ink_density": round(h_nd, 4),
                "ink_weight_ratio": den_ratio,
                "headline_est_font_px": est_px,
            }
            if h_ratio < HEADLINE_HEIGHT_RATIO_MIN:
                pct = int(round(h_ratio * 100))
                issues.append(
                    f"Slide {slide_idx}: headline-scale — 标题高度只有设计稿的 {pct}%"
                    f"（{hh['max_h']}px vs 设计稿 {rh['max_h']}px），"
                    f"按设计稿量出的 headline_px（约 {est_px}px）设置"
                )
            elif den_ratio < HEADLINE_INK_WEIGHT_RATIO_MIN:
                dpct = int(round(den_ratio * 100))
                issues.append(
                    f"Slide {slide_idx}: headline-scale — 标题墨量只有设计稿的 {dpct}%"
                    f"（标题高度 {int(round(h_ratio * 100))}%），"
                    f"按设计稿量出的 headline_px（约 {est_px}px）与匹配原稿的字重设置"
                )

    # 3. Extra text check against prompts/sN.txt
    if prompt_path and prompt_path.is_file():
        p_lines = extract_prompt_text_lines(prompt_path)
        h_segs = (
            html_text_segments
            if html_text_segments is not None
            else extract_html_slide_text_segments(html_path, slide_idx)
        )
        p_norm = _norm_visible_text("".join(p_lines))
        h_norm = _norm_visible_text("".join(h_segs))
        p_chars = len(p_norm)
        h_chars = len(h_norm)
        text_ratio = round(h_chars / float(p_chars), 3) if p_chars > 0 else 1.0
        metrics["text"] = {
            "prompt_file": prompt_path.name,
            "prompt_chars": p_chars,
            "html_chars": h_chars,
            "char_ratio": text_ratio,
        }
        if p_chars > 0 and h_chars > p_chars * EXTRA_TEXT_RATIO_MAX and (h_chars - p_chars) >= 6:
            extra_segs = [seg for seg in h_segs if _norm_visible_text(seg) not in p_norm]
            extra_preview = (
                " / ".join(extra_segs)[:72]
                if extra_segs
                else h_norm[p_chars : p_chars + 48]
            )
            pct_more = int(round((text_ratio - 1.0) * 100))
            issues.append(
                f"Slide {slide_idx}: extra-text — 多出设计稿没有的文字：{extra_preview}"
                f"（超出 {pct_more}%，HTML {h_chars} 字 vs 设计稿 {p_chars} 字）"
            )

    return {
        "slide": slide_idx,
        "ok": len(issues) == 0,
        "fidelity_issues": issues,
        "metrics": metrics,
    }


def evaluate_deck_fidelity(
    slide_count: int,
    ref_paths: list[Path | None],
    html_shot_paths: list[Path] | dict[int, Path],
    html_path: Path | None = None,
    deck_dir: Path | None = None,
    target_slides: list[int] | None = None,
) -> dict[str, Any]:
    if deck_dir is None and html_path is not None:
        serve_root, _ = _infer_serve_root(html_path, None)
        deck_dir = serve_root
    if isinstance(html_shot_paths, dict):
        shot_by_num = {int(k): v for k, v in html_shot_paths.items()}
    else:
        shot_by_num = {i + 1: p for i, p in enumerate(html_shot_paths)}
    indices = (
        sorted({int(i) for i in target_slides if 1 <= int(i) <= slide_count})
        if target_slides
        else list(range(1, slide_count + 1))
    )
    all_issues: list[str] = []
    slide_reports: list[dict[str, Any]] = []
    for idx in indices:
        rp = ref_paths[idx - 1] if idx - 1 < len(ref_paths) else None
        hp = shot_by_num.get(idx)
        pf = find_prompt_file(deck_dir, idx)
        s_rep = evaluate_slide_fidelity(
            slide_idx=idx,
            ref_path=rp,
            html_shot_path=hp,
            html_path=html_path,
            prompt_path=pf,
        )
        slide_reports.append(s_rep)
        all_issues.extend(s_rep["fidelity_issues"])
    return {
        "ok": len(all_issues) == 0,
        "fidelity_issues": all_issues,
        "slides": slide_reports,
    }


def _infer_slide_count(spec_path: Path | None, html_path: Path | None, pptx_path: Path | None) -> int:
    if spec_path and spec_path.is_file():
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        n = len(spec.get("slides", []))
        if n > 0:
            return n
    if html_path and html_path.is_file():
        html_txt = html_path.read_text(encoding="utf-8", errors="ignore")
        by_sec_data = re.findall(r'<section\b[^>]*\bdata-slide\s*=\s*["\'](\d+)["\']', html_txt, flags=re.IGNORECASE)
        if by_sec_data:
            return len(by_sec_data)
        by_sec = re.findall(r'<section\b[^>]*class=["\'][^"\']*\bslide\b', html_txt, flags=re.IGNORECASE)
        if by_sec:
            return len(by_sec)
        by_data = set(re.findall(r'data-slide\s*=\s*["\'](\d+)["\']', html_txt))
        if by_data:
            return len(by_data)
    if pptx_path and pptx_path.is_file():
        try:
            from pptx import Presentation
            n = len(Presentation(str(pptx_path)).slides)
            if n > 0:
                return n
        except Exception:
            pass
    return 4


def _verification_facts(report: dict[str, Any], *, no_render: bool) -> dict[str, Any]:
    """Separate hard failures, advice and coverage without changing the strict CLI result."""
    html = report.get("html")
    audit = report.get("pptx_audit")
    render = report.get("pptx_render")
    # html.ok also includes fidelity failures. issues contains only structural
    # problems, including those carried over from untouched pages.
    html_ok = not html["issues"] if html is not None else None
    audit_ok = audit["ok"] if audit is not None else None
    checks = [value for value in (html_ok, audit_ok) if value is not None]
    structural_ok = bool(checks) and all(checks)
    soft_issues = list(report["fidelity_issues"])
    for result in (html, audit):
        if result:
            soft_issues.extend(result.get("warnings", []))

    skipped = []
    degraded = []
    if html is not None:
        for entry in html["slides"]:
            if entry.get("contrast_skipped"):
                skipped.append({"check": "text_contrast", "slide": entry["slide"], "items": entry["contrast_skipped"]})
        missing = [s["slide"] for s in html["slides"] if "background" not in s.get("fidelity", {})]
        if missing:
            skipped.append({"check": "reference_comparison", "reason": "missing_reference", "slides": missing})
    if report["skip_pptx"]:
        skipped.append({"check": "pptx_audit", "reason": "--skip-pptx"})
        skipped.append({"check": "pptx_render", "reason": "--skip-pptx"})
    elif audit is not None and render is None:
        skipped.append({"check": "pptx_render", "reason": "--no-render" if no_render else "missing_pptx"})

    render_gate = True
    if render is not None:
        if not render["ok"]:
            # No renderer is a documented fallback. A renderer that actually
            # failed to convert a file cannot establish a deliverable result.
            render_gate = render.get("renderer") == "none"
            degraded.append({"check": "pptx_render", "reason": "unavailable" if render_gate else "failed"})
        elif len(render["images"]) != report["slide_count"]:
            render_gate = False
            degraded.append({"check": "pptx_render", "reason": "page_count_mismatch"})

    return {
        "html_ok": html_ok,
        "pptx_audit_ok": audit_ok,
        "structural_ok": structural_ok,
        "delivery_ok": structural_ok and render_gate,
        "soft_issues": soft_issues,
        "skipped_checks": skipped,
        "degraded_checks": degraded,
    }


def _not_run(error, as_json):
    if as_json:
        print(json.dumps({"ok": False, "verdict": "not_run", "structural_ok": False,
                          "verification_ok": False, "delivery_ok": False, "error": str(error)}))
    print(f"Verification not run: {error}", file=sys.stderr)
    return 2


def main() -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Verify HTML & PPTX visual/structural fidelity (works HTML-first or with deck-spec.json)."
    )
    parser.add_argument("--spec", type=Path, default=None, help="Optional path to deck-spec.json (auto-detects slide count when omitted)")
    parser.add_argument("--html", type=Path, default=None, help="Path to HTML entry (e.g. web/index.html)")
    parser.add_argument("--pptx", type=Path, default=None, help="Path to generated .pptx file")
    parser.add_argument("--ref-dir", type=Path, default=None, help="Optional reference images directory")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for shots & reports")
    parser.add_argument("--ratio", "--aspect-ratio", dest="ratio", type=str, default=None, help="Optional canvas aspect ratio (16:9, 3:4, 9:16, 1:1); auto-detected when omitted")
    parser.add_argument("--width", type=int, default=None, help="HTML capture width (default: auto-detected or 1920)")
    parser.add_argument("--height", type=int, default=None, help="HTML capture height (default: auto-detected or 1080)")
    parser.add_argument("--skip-pptx", action="store_true", help="Skip PPTX audit & LibreOffice/Keynote rendering for fast HTML verification (~3s)")
    parser.add_argument("--slides", type=str, default=None, help="Optional comma-separated 1-based slide numbers for fast incremental HTML verification (e.g. --slides 4 or --slides 2,4)")
    parser.add_argument("--no-render", action="store_true", help="Skip PPTX-to-PNG visual rendering (audit only)")
    parser.add_argument("--json", action="store_true", help="Print full JSON report to stdout")
    args = parser.parse_args()
    if args.html:
        from _slide_transaction import recover_web
        recover_web(args.html)

    if args.spec is not None and not args.spec.is_file():
        return _not_run(f"Error: spec file not found: {args.spec}", args.json)
    if not args.html and (not args.pptx or args.skip_pptx):
        return _not_run("Error: specify at least one of --html or --pptx", args.json)

    slide_count = _infer_slide_count(args.spec, args.html, args.pptx if not args.skip_pptx else None)
    target_slides: list[int] | None = None
    if args.slides:
        raw_tokens = [tok.strip() for tok in re.split(r"[,\s]+", args.slides) if tok.strip()]
        parsed_nums: list[int] = []
        for tok in raw_tokens:
            try:
                val = int(tok)
            except ValueError:
                return _not_run(f"Error: invalid slide number in --slides: {tok!r}", args.json)
            if 1 <= val <= slide_count:
                parsed_nums.append(val)
        target_slides = sorted(set(parsed_nums))
        if not target_slides:
            return _not_run(f"Error: --slides {args.slides!r} matched no slides in range 1..{slide_count}", args.json)
    out_dir = args.out_dir
    shots_dir = out_dir / "shots"
    out_dir.mkdir(parents=True, exist_ok=True)

    ref_dir = args.ref_dir
    if ref_dir is None and args.html is not None:
        inferred_root, _ = _infer_serve_root(args.html, args.spec)
        cand_ref_dir = inferred_root / "assets" / "reference"
        if cand_ref_dir.is_dir():
            ref_dir = cand_ref_dir
    ref_paths = find_reference_images(ref_dir, slide_count) if ref_dir else []
    cap_w, cap_h = _detect_verify_canvas_size(
        spec_path=args.spec,
        html_path=args.html,
        ref_paths=ref_paths,
        pptx_path=args.pptx if not args.skip_pptx else None,
        ratio=args.ratio,
        width=args.width,
        height=args.height,
    )

    report: dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "spec": str(args.spec) if args.spec else None,
        "canvas": {"width": cap_w, "height": cap_h},
        "slide_count": slide_count,
        "skip_pptx": bool(args.skip_pptx),
    }
    all_ok = True
    html_paths: list[Path] = []
    pptx_paths: list[Path] = []
    fidelity_issues: list[str] = []

    prior_report: dict[str, Any] = {}
    prior_report_path = out_dir / "audit-report.json"
    if target_slides and prior_report_path.is_file():
        try:
            loaded_prior = json.loads(prior_report_path.read_text(encoding="utf-8"))
            if isinstance(loaded_prior, dict) and int(loaded_prior.get("slide_count") or 0) == slide_count:
                prior_covered: set[int] = set()
                if isinstance(loaded_prior.get("covered_slides"), list):
                    prior_covered = {int(n) for n in loaded_prior["covered_slides"] if isinstance(n, int)}
                else:
                    prev_html_obj = loaded_prior.get("html") if isinstance(loaded_prior.get("html"), dict) else {}
                    prior_covered = {
                        int(s["slide"])
                        for s in (prev_html_obj.get("slides") or [])
                        if isinstance(s, dict) and isinstance(s.get("slide"), int)
                    }
                untouched = set(range(1, slide_count + 1)) - set(target_slides)
                if untouched.issubset(prior_covered):
                    prior_report = loaded_prior
        except Exception:
            prior_report = {}

    # Never write a partial false-green audit-report.json when slide_count changed or untouched slides lack prior coverage
    previous_html = prior_report.get("html")
    prior_frames = previous_html.get("chrome_frames") if isinstance(previous_html, dict) else None
    if target_slides and (not isinstance(prior_frames, list) or len(prior_frames) != slide_count
                          or prior_report.get("canvas") != report["canvas"]
                          or any(not isinstance(frame, dict) or frame.get("slide") != i or
                                 any(not isinstance(frame.get(k), list) for k in
                                     ("roles", "images", "offsets", "occlusions", "counters", "rasters"))
                                 for i, frame in enumerate(prior_frames, 1))):
        target_slides = None
        prior_frames = []

    if args.html:
        html_rep = capture_html_slides(
            args.html,
            slide_count=slide_count,
            out_dir=shots_dir,
            width=cap_w,
            height=cap_h,
            spec_path=args.spec,
            target_slides=target_slides,
            prior_frames=prior_frames,
        )
        html_paths = [Path(s["screenshot"]) for s in html_rep["slides"]]
        html_shot_by_num = {int(s["slide"]): Path(s["screenshot"]) for s in html_rep["slides"]}
        verified_indices = target_slides if target_slides else list(range(1, slide_count + 1))

        inferred_root, _ = _infer_serve_root(args.html, args.spec)
        if ref_paths or (inferred_root / "prompts").is_dir() or (inferred_root / "assets" / "prompts").is_dir():
            fid_rep = evaluate_deck_fidelity(
                slide_count=slide_count,
                ref_paths=ref_paths,
                html_shot_paths=html_shot_by_num,
                html_path=args.html,
                deck_dir=inferred_root,
                target_slides=target_slides,
            )
            fidelity_issues = fid_rep["fidelity_issues"]
            html_rep["fidelity_issues"] = fidelity_issues
            html_rep["fidelity_ok"] = fid_rep["ok"]
            fid_by_slide = {int(s_fid["slide"]): s_fid for s_fid in fid_rep["slides"]}
            for s_entry in html_rep["slides"]:
                s_fid = fid_by_slide.get(int(s_entry["slide"]))
                if s_fid is not None:
                    s_entry["fidelity_issues"] = s_fid["fidelity_issues"]
                    s_entry["fidelity"] = s_fid["metrics"]
            if fidelity_issues:
                html_rep["ok"] = False
        else:
            html_rep["fidelity_issues"] = []
            html_rep["fidelity_ok"] = True

        # Preserve prior blocking issues on untouched slides during incremental `--slides` verification
        if target_slides and prior_report:
            target_set = set(target_slides)
            prev_html = prior_report.get("html") if isinstance(prior_report.get("html"), dict) else {}
            carried_issues: list[str] = []
            for iss in (prev_html.get("issues") or []):
                if not isinstance(iss, str) or not iss.strip():
                    continue
                m_iss = re.match(r"^Slide\s+(\d+)\b", iss.strip())
                if m_iss and int(m_iss.group(1)) not in target_set:
                    carried_issues.append(iss)
            if carried_issues:
                html_rep["issues"] = carried_issues + list(html_rep.get("issues") or [])
                html_rep["ok"] = False
            carried_fid: list[str] = []
            for ferr in (prior_report.get("fidelity_issues") or []):
                if not isinstance(ferr, str) or not ferr.strip():
                    continue
                m_f = re.match(r"^Slide\s+(\d+)\b", ferr.strip())
                if m_f and int(m_f.group(1)) not in target_set:
                    carried_fid.append(ferr)
            if carried_fid:
                fidelity_issues = carried_fid + list(fidelity_issues)
                html_rep["fidelity_issues"] = fidelity_issues
                html_rep["fidelity_ok"] = False
                html_rep["ok"] = False

        if target_slides:
            report["verified_slides"] = verified_indices
        report["covered_slides"] = list(range(1, slide_count + 1))
        report["html"] = html_rep
        if not html_rep["ok"]:
            all_ok = False

        if ref_paths:
            pairs_ref_html = [
                (
                    ref_paths[s_idx - 1] if s_idx - 1 < len(ref_paths) else None,
                    f"S{s_idx} · Reference ({ref_paths[s_idx - 1].name if (s_idx - 1 < len(ref_paths) and ref_paths[s_idx - 1]) else 'missing'})",
                    html_shot_by_num.get(s_idx),
                    f"S{s_idx} · Restored HTML ({cap_w}x{cap_h})",
                )
                for s_idx in verified_indices
            ]
            sheet_ref_html = stitch_side_by_side(
                pairs_ref_html,
                out_dir / "compare-ref-vs-html.png",
                f"Visual Parity: Reference vs Restored HTML ({cap_w}x{cap_h})",
                canvas_width=cap_w,
                canvas_height=cap_h,
            )
            report["compare_ref_vs_html"] = str(sheet_ref_html)

    if args.pptx and not args.skip_pptx:
        slot_slides: set[int] = set()
        if "html" in report and isinstance(report["html"], dict):
            for s_entry in report["html"].get("slides") or []:
                if isinstance(s_entry, dict) and int((s_entry.get("metrics") or {}).get("mediaSlotCount") or 0) > 0:
                    slot_slides.add(int(s_entry["slide"]))
        audit = audit_pptx(
            args.pptx,
            args.spec,
            expected_width=cap_w,
            expected_height=cap_h,
            media_slot_slides=slot_slides or None,
        )
        if "html" in report:
            parity_issues = check_html_pptx_image_parity(report.get("html"), audit)
            if parity_issues:
                audit.setdefault("issues", []).extend(parity_issues)
                audit["ok"] = False
        report["pptx_audit"] = audit
        if not audit.get("ok"):
            all_ok = False
        if args.pptx.is_file() and not args.no_render:
            render_res = render_pptx_to_pngs(args.pptx, shots_dir)
            report["pptx_render"] = render_res
            if render_res.get("ok") and len(render_res.get("images", [])) == slide_count:
                pptx_paths = [Path(p) for p in render_res["images"]]
                if html_paths:
                    pairs_html_pptx = [
                        (
                            html_shot_by_num.get(s_idx),
                            f"S{s_idx} · Restored HTML",
                            pptx_paths[s_idx - 1],
                            f"S{s_idx} · Rendered PPTX ({render_res['renderer']})",
                        )
                        for s_idx in verified_indices
                        if s_idx - 1 < len(pptx_paths)
                    ]
                    sheet_html_pptx = stitch_side_by_side(
                        pairs_html_pptx,
                        out_dir / "compare-html-vs-pptx.png",
                        "Visual Parity: Restored HTML vs Rendered PPTX",
                        canvas_width=cap_w,
                        canvas_height=cap_h,
                    )
                    report["compare_html_vs_pptx"] = str(sheet_html_pptx)
                elif ref_paths:
                    pairs_ref_pptx = [
                        (
                            ref_paths[i],
                            f"S{i + 1} · Reference ({ref_paths[i].name if ref_paths[i] else 'missing'})",
                            pptx_paths[i],
                            f"S{i + 1} · Rendered PPTX ({render_res['renderer']})",
                        )
                        for i in range(slide_count)
                    ]
                    sheet_ref_pptx = stitch_side_by_side(
                        pairs_ref_pptx,
                        out_dir / "compare-ref-vs-pptx.png",
                        "Visual Parity: Reference vs Rendered PPTX",
                        canvas_width=cap_w,
                        canvas_height=cap_h,
                    )
                    report["compare_ref_vs_pptx"] = str(sheet_ref_pptx)

    report["fidelity_issues"] = fidelity_issues
    report["fidelity_ok"] = len(fidelity_issues) == 0
    report["verification_ok"] = all_ok
    report["ok"] = all_ok
    report.update(_verification_facts(report, no_render=args.no_render))
    report["verdict"] = ("pass" if report["structural_ok"] else "fail") if (
        "html" in report or "pptx_audit" in report) else "not_run"
    report_path = out_dir / "audit-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"verify_deck: ok={all_ok} verification_ok={all_ok} verdict={report['verdict']} slides={slide_count} report={report_path}")
        if not all_ok:
            for src_key in ("html", "pptx_audit"):
                for err in report.get(src_key, {}).get("issues", []):
                    print(f"  ISSUE: {err}", file=sys.stderr)
            for ferr in fidelity_issues:
                print(f"  FIDELITY_ISSUE: {ferr}", file=sys.stderr)
        for src_key in ("html", "pptx_audit"):
            for warn in report.get(src_key, {}).get("warnings", []):
                print(f"  WARNING: {warn}", file=sys.stderr)
    return 0 if all_ok else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        raise SystemExit(_not_run(exc, "--json" in sys.argv))
