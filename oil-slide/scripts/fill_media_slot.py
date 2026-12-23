#!/usr/bin/env python3
"""Fill, inspect, clear, or interactively edit [data-media-slot] placeholders in Oil Slide decks.

Zero third-party dependencies (Python 3.10+ stdlib only). Optional native .pptx
recompilation delegates to sibling html_to_pptx.py via subprocess.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html as html_lib
import json
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import webbrowser
from contextlib import contextmanager
from dataclasses import dataclass
from html.parser import HTMLParser
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

SCRIPT_DIR = Path(__file__).resolve().parent
HTML_TO_PPTX_SCRIPT = SCRIPT_DIR / "html_to_pptx.py"

VOID_ELEMENTS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})

ALLOWED_FITS = frozenset({"contain", "cover"})
MAX_IMAGE_BYTES = 25 * 1024 * 1024  # 25 MiB

POSITION_TOKEN_RE = re.compile(
    r"^(?:left|center|right|top|bottom|-?\d+(?:\.\d+)?(?:%|px))$"
)
STYLE_PROP_RE = re.compile(r"([a-zA-Z0-9_-]+)\s*:\s*([^;]+)")
IMG_TAG_RE = re.compile(r"<img\b([^>]*)/?>", re.IGNORECASE | re.DOTALL)
ATTR_RE = re.compile(
    r"""([a-zA-Z_:][-a-zA-Z0-9_:.]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?"""
)
PLACEHOLDER_SPAN_RE = re.compile(
    r"""<([a-z0-9]+)\b[^>]*class\s*=\s*["'][^"']*(?:media-slot-placeholder|slot-hint)[^"']*["'][^>]*>(.*?)</\1>""",
    re.IGNORECASE | re.DOTALL,
)
TAG_STRIP_RE = re.compile(r"<[^>]+>")


class SlotError(ValueError):
    """Structured error for slot validation, IO, or security violations."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class SlotRecord:
    slide: int
    slot: int
    slot_id: str
    ratio: str
    label: str
    status: str  # "empty" | "filled"
    src: str | None
    fit: str
    position: str
    tag: str
    attrs: list[tuple[str, str | None]]
    open_start: int
    open_end: int
    close_start: int
    close_end: int

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "slide": self.slide,
            "slot": self.slot,
            "slot_id": self.slot_id,
            "ratio": self.ratio,
            "label": self.label,
            "status": self.status,
            "src": self.src,
            "fit": self.fit,
            "position": self.position,
        }


def resolve_deck_paths(deck_or_html: str | Path) -> tuple[Path, Path]:
    """Resolve (deck_dir, html_path) from either a deck directory or an HTML file."""
    target = Path(deck_or_html).expanduser().resolve()
    from _slide_transaction import recover, recover_web
    if target.is_dir():
        recover(target)
        candidates = [target / "web" / "index.html", target / "index.html"]
        for cand in candidates:
            if cand.is_file():
                return target, cand
        raise SlotError(f"Could not find web/index.html or index.html in {target}", 404)
    recover_web(target)
    if target.is_file():
        deck_dir = target.parent.parent if target.parent.name == "web" else target.parent
        return deck_dir, target
    raise SlotError(f"Path does not exist: {target}", 404)


def detect_raster_image(data: bytes) -> tuple[str, str]:
    """Strictly validate image magic bytes. Returns (canonical_ext, mime_type).

    Accepts PNG, JPEG, GIF, WebP, AVIF. Rejects SVG, HTML, text, and spoofed files.
    """
    if not data or len(data) < 12:
        raise SlotError("Image file is empty or too small to be a valid raster image.", 400)
    if len(data) > MAX_IMAGE_BYTES:
        raise SlotError(f"Image exceeds maximum size of {MAX_IMAGE_BYTES // (1024 * 1024)} MiB.", 413)

    head_stripped = data[:512].lstrip()
    if head_stripped.startswith((b"<svg", b"<?xml", b"<!DOCTYPE svg", b"<!doctype svg", b"<html", b"<!DOCTYPE html")):
        raise SlotError("SVG and HTML files are not allowed in media slots; use PNG/JPEG/GIF/WebP/AVIF.", 400)

    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif", "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if data[4:8] == b"ftyp":
        box_len = int.from_bytes(data[:4], "big")
        ftyp_end = min(len(data), max(16, min(box_len, 64)))
        brands = data[8:ftyp_end]
        if b"avif" in brands or b"avis" in brands:
            return ".avif", "image/avif"

    raise SlotError("Unsupported or invalid raster image format (allowed: PNG, JPEG, GIF, WebP, AVIF).", 400)


def sanitize_stem(filename: str) -> str:
    """Create a safe single-segment filename stem without path separators or traversal."""
    if "\x00" in filename:
        raise SlotError("Invalid null byte in filename.", 400)
    base = Path(filename.replace("\\", "/")).name
    stem = Path(base).stem
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", stem).strip("-_")
    if not cleaned:
        cleaned = "image"
    return cleaned[:40]


def normalize_fit(fit: str | None, default: str = "contain") -> str:
    if fit is None or not str(fit).strip():
        return default
    val = str(fit).strip().lower()
    if val not in ALLOWED_FITS:
        raise SlotError(f"Invalid --fit value '{fit}' (expected 'contain' or 'cover').", 400)
    return val


def normalize_position(position: str | None, default: str = "50% 50%") -> str:
    if position is None or not str(position).strip():
        return default
    raw = str(position).strip().lower()
    if any(ch in raw for ch in (";", "<", ">", '"', "'", "(", ")", "{", "}", "\\", "\n", "\r")):
        raise SlotError(f"Invalid characters in --position value: {position!r}", 400)
    tokens = raw.split()
    if not (1 <= len(tokens) <= 2):
        raise SlotError(f"Invalid --position value '{position}' (expected 1 or 2 CSS position tokens).", 400)
    for tok in tokens:
        if not POSITION_TOKEN_RE.match(tok):
            raise SlotError(f"Invalid CSS position token '{tok}' in '{position}'.", 400)
    if len(tokens) == 1:
        return f"{tokens[0]} 50%"
    return f"{tokens[0]} {tokens[1]}"


def _parse_style_map(style_text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for match in STYLE_PROP_RE.finditer(style_text or ""):
        out[match.group(1).strip().lower()] = match.group(2).strip()
    return out


def _parse_attrs_from_raw(raw_attrs: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in ATTR_RE.finditer(raw_attrs or ""):
        name = m.group(1).lower()
        val = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else (m.group(4) or ""))
        out[name] = html_lib.unescape(val)
    return out


def _extract_placeholder_label(inner_html: str, attrs_dict: dict[str, str]) -> str:
    existing = (attrs_dict.get("data-slot-label") or "").strip()
    if existing:
        return existing
    m = PLACEHOLDER_SPAN_RE.search(inner_html)
    if m:
        text = html_lib.unescape(TAG_STRIP_RE.sub("", m.group(2))).strip()
        if text:
            return re.sub(r"\s+", " ", text)
    # Fallback: strip tags from inner HTML (excluding img)
    plain = html_lib.unescape(TAG_STRIP_RE.sub(" ", inner_html)).strip()
    plain = re.sub(r"\s+", " ", plain)
    return plain or "点击或拖入产品截图"


def _compute_line_starts(text: str) -> list[int]:
    starts = [0]
    idx = 0
    while True:
        nl = text.find("\n", idx)
        if nl == -1:
            break
        starts.append(nl + 1)
        idx = nl + 1
    return starts


def _offset_from_pos(line_starts: list[int], pos: tuple[int, int]) -> int:
    lineno, col = pos
    if lineno < 1:
        return 0
    if lineno > len(line_starts):
        return line_starts[-1] + col
    return line_starts[lineno - 1] + col


CANVAS_RATIO_DEFAULTS: dict[str, tuple[int, int]] = {
    "16:9": (1920, 1080),
    "3:4": (1080, 1440),
    "9:16": (1080, 1920),
    "1:1": (1440, 1440),
}
CANVAS_DIM_RE = re.compile(r"^\s*(\d{2,5})\s*[xX×]\s*(\d{2,5})\s*$")


class _SlideSlotParser(HTMLParser):
    """Locate exact character spans of every slide and [data-media-slot] element."""

    def __init__(self, raw_html: str) -> None:
        super().__init__(convert_charrefs=False)
        self.raw_html = raw_html
        self.line_starts = _compute_line_starts(raw_html)
        self.stack: list[dict[str, Any]] = []
        self.slides: list[int] = []
        self.slide_counter = 0
        self.current_slide: int | None = None
        self.slot_counts_by_slide: dict[int, int] = {}
        self.slots: list[SlotRecord] = []
        self.canvas_width: int = 1920
        self.canvas_height: int = 1080
        self.ratio: str = "16:9"

    def _protected(self, attrs):
        if attrs.get("data-oil-owned") == "chrome":
            # Replacing an encompassing slot would delete its protected child.
            for frame in self.stack:
                frame["is_slot"] = False
            return True
        return any(frame["attrs_dict"].get("data-oil-owned") == "chrome" for frame in self.stack)

    def _is_slide_element(self, tag: str, attrs_dict: dict[str, str | None]) -> bool:
        if self.current_slide is not None:
            return False
        classes = (attrs_dict.get("class") or "").split()
        if "data-slide" in attrs_dict:
            return True
        if tag in ("section", "article", "div") and "slide" in classes:
            return True
        return False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attrs_dict = {k.lower(): v for k, v in attrs}
        if tag_l == "body":
            raw_ratio = (attrs_dict.get("data-ratio") or "").strip()
            raw_canvas = (attrs_dict.get("data-canvas") or "").strip()
            if raw_ratio in CANVAS_RATIO_DEFAULTS:
                self.ratio = raw_ratio
                self.canvas_width, self.canvas_height = CANVAS_RATIO_DEFAULTS[raw_ratio]
            m_dim = CANVAS_DIM_RE.match(raw_canvas)
            if m_dim:
                w, h = int(m_dim.group(1)), int(m_dim.group(2))
                if w > 0 and h > 0:
                    self.canvas_width, self.canvas_height = w, h
                    if not raw_ratio:
                        for r_key, (rw, rh) in CANVAS_RATIO_DEFAULTS.items():
                            if rw == w and rh == h:
                                self.ratio = r_key
                                break
        start_idx = _offset_from_pos(self.line_starts, self.getpos())
        raw_start = self.get_starttag_text() or ""
        end_idx = start_idx + len(raw_start)

        is_slide = self._is_slide_element(tag_l, attrs_dict)
        slide_num: int | None = None
        if is_slide:
            self.slide_counter += 1
            raw_ds = (attrs_dict.get("data-slide") or "").strip()
            slide_num = int(raw_ds) if raw_ds.isdigit() else self.slide_counter
            self.current_slide = slide_num
            self.slides.append(slide_num)

        is_slot = not self._protected(attrs_dict) and "data-media-slot" in attrs_dict
        slot_num: int | None = None
        if is_slot:
            effective_slide = self.current_slide if self.current_slide is not None else 1
            slot_num = self.slot_counts_by_slide.get(effective_slide, 0) + 1
            self.slot_counts_by_slide[effective_slide] = slot_num

        if tag_l in VOID_ELEMENTS:
            return

        self.stack.append({
            "tag": tag_l,
            "attrs": attrs,
            "attrs_dict": attrs_dict,
            "is_slide": is_slide,
            "slide_num": slide_num,
            "is_slot": is_slot,
            "slot_slide": self.current_slide if self.current_slide is not None else 1,
            "slot_num": slot_num,
            "open_start": start_idx,
            "open_end": end_idx,
        })

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attrs_dict = {k.lower(): v for k, v in attrs}
        if self._protected(attrs_dict) or "data-media-slot" not in attrs_dict:
            return
        start_idx = _offset_from_pos(self.line_starts, self.getpos())
        raw_start = self.get_starttag_text() or ""
        end_idx = start_idx + len(raw_start)
        effective_slide = self.current_slide if self.current_slide is not None else 1
        slot_num = self.slot_counts_by_slide.get(effective_slide, 0) + 1
        self.slot_counts_by_slide[effective_slide] = slot_num
        self._record_slot(
            tag=tag_l,
            attrs=attrs,
            attrs_dict=attrs_dict,
            slide=effective_slide,
            slot=slot_num,
            open_start=start_idx,
            open_end=end_idx,
            close_start=end_idx,
            close_end=end_idx,
        )

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in VOID_ELEMENTS:
            return
        match_idx = None
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["tag"] == tag_l:
                match_idx = i
                break
        if match_idx is None:
            return

        close_start = _offset_from_pos(self.line_starts, self.getpos())
        gt_idx = self.raw_html.find(">", close_start)
        close_end = (gt_idx + 1) if gt_idx != -1 else close_start

        while len(self.stack) > match_idx:
            frame = self.stack.pop()
            if frame["is_slot"]:
                self._record_slot(
                    tag=frame["tag"],
                    attrs=frame["attrs"],
                    attrs_dict=frame["attrs_dict"],
                    slide=frame["slot_slide"],
                    slot=frame["slot_num"],
                    open_start=frame["open_start"],
                    open_end=frame["open_end"],
                    close_start=close_start,
                    close_end=close_end,
                )
            if frame["is_slide"]:
                self.current_slide = None

    def _record_slot(
        self,
        *,
        tag: str,
        attrs: list[tuple[str, str | None]],
        attrs_dict: dict[str, str | None],
        slide: int,
        slot: int,
        open_start: int,
        open_end: int,
        close_start: int,
        close_end: int,
    ) -> None:
        inner_html = self.raw_html[open_end:close_start]
        unescaped_attrs = {k: (html_lib.unescape(v) if v is not None else "") for k, v in attrs_dict.items()}
        img_match = IMG_TAG_RE.search(inner_html)
        src: str | None = None
        fit = (unescaped_attrs.get("data-slot-fit") or "contain").strip().lower()
        if fit not in ALLOWED_FITS:
            fit = "contain"
        position = "50% 50%"

        if img_match:
            img_attrs = _parse_attrs_from_raw(img_match.group(1))
            src = img_attrs.get("src") or None
            img_style = _parse_style_map(img_attrs.get("style", ""))
            if img_style.get("object-fit", "").lower() in ALLOWED_FITS:
                fit = img_style["object-fit"].lower()
            if img_style.get("object-position"):
                try:
                    position = normalize_position(img_style["object-position"])
                except SlotError:
                    position = "50% 50%"

        is_filled = bool(src) or unescaped_attrs.get("data-slot-filled") == "1"
        label = _extract_placeholder_label(inner_html, unescaped_attrs)
        self.slots.append(
            SlotRecord(
                slide=slide,
                slot=slot,
                slot_id=unescaped_attrs.get("data-slot-id", ""),
                ratio=unescaped_attrs.get("data-media-slot", ""),
                label=label,
                status="filled" if is_filled else "empty",
                src=src,
                fit=fit,
                position=position,
                tag=tag,
                attrs=attrs,
                open_start=open_start,
                open_end=open_end,
                close_start=close_start,
                close_end=close_end,
            )
        )


def parse_deck_slots_with_meta(html_text: str) -> tuple[list[int], list[SlotRecord], dict[str, Any]]:
    parser = _SlideSlotParser(html_text)
    parser.feed(html_text)
    parser.close()
    slides = parser.slides or [1]
    meta = {
        "ratio": parser.ratio,
        "canvas_width": parser.canvas_width,
        "canvas_height": parser.canvas_height,
    }
    # Protected wrappers can be discovered only after seeing their children.
    slots = sorted(parser.slots, key=lambda s: s.open_start)
    counts = {}
    for slot in slots:
        counts[slot.slide] = slot.slot = counts.get(slot.slide, 0) + 1
    return slides, slots, meta


def parse_deck_slots(html_text: str) -> tuple[list[int], list[SlotRecord]]:
    slides, slots, _meta = parse_deck_slots_with_meta(html_text)
    return slides, slots


def _format_open_tag(tag: str, attrs: list[tuple[str, str | None]], updates: dict[str, str | None]) -> str:
    """Rebuild an opening HTML tag preserving existing attribute order and applying updates.

    A value of None in `updates` removes that attribute.
    """
    seen: set[str] = set()
    parts: list[str] = [f"<{tag}"]
    for k, v in attrs:
        kl = k.lower()
        if kl in updates:
            seen.add(kl)
            new_val = updates[kl]
            if new_val is None:
                continue
            parts.append(f'{k}="{html_lib.escape(new_val, quote=True)}"')
        else:
            if v is None:
                parts.append(k)
            else:
                # Preserve unescaped/escaped cleanly
                parts.append(f'{k}="{html_lib.escape(html_lib.unescape(v), quote=True)}"')
    for k, new_val in updates.items():
        if k.lower() not in seen and new_val is not None:
            parts.append(f'{k}="{html_lib.escape(new_val, quote=True)}"')
    return " ".join(parts) + ">"


@contextmanager
def _staged_text(path: Path, content: str) -> Iterator[Path]:
    fd, tmp_name = tempfile.mkstemp(prefix=".oil-slot-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        tmp_path.chmod(path.stat().st_mode & 0o777)
        yield tmp_path
    finally:
        tmp_path.unlink(missing_ok=True)


def _atomic_write_text(path: Path, content: str) -> None:
    with _staged_text(path, content) as tmp_path:
        os.replace(tmp_path, path)


def _find_target_slot(slots: list[SlotRecord], slide: int, slot: int) -> SlotRecord:
    for rec in slots:
        if rec.slide == slide and rec.slot == slot:
            return rec
    raise SlotError(f"Slot not found: slide={slide}, slot={slot}", 404)


def _write_slot_edit(
    html_path: Path, html_text: str, slides: list[int], target: SlotRecord, replacement: str
) -> None:
    """Patch just the selected slot, preserving the fragment's own styles and metadata."""
    new_html = html_text[:target.open_start] + replacement + html_text[target.close_end:]
    slides_dir = html_path.parent / "slides"
    if html_path.name != "index.html" or html_path.parent.name != "web" or not slides_dir.is_dir():
        _atomic_write_text(html_path, new_html)
        return

    from deck_shell import load_slide_sources

    if slides_dir.is_symlink() or any(p.is_symlink() for p in slides_dir.iterdir()):
        raise SlotError("Cannot edit symlinked slide sources.")
    sources = load_slide_sources(slides_dir)
    # Assembly sorts sparse page numbers and assigns fresh 1-based data-slide values.
    if len(sources) != len(slides) or target.slide not in slides:
        raise SlotError("Slide sources changed. Rebuild the deck before editing.", 409)
    path, _ = sources[slides.index(target.slide)]
    original = path.read_bytes().decode("utf-8")
    obj = json.loads(original) if path.suffix.lower() == ".json" else None
    fragment = obj.get("html", "") if obj is not None else original
    _, slots = parse_deck_slots(fragment)
    # Unwrapped fragments have no data-slide. Use the per-page ordinal in both forms.
    match = next((item for item in slots if item.slot == target.slot), None)
    indexed_slot = html_text[target.open_start:target.close_end]
    if match is None or fragment[match.open_start:match.close_end].replace("\r\n", "\n").replace("\r", "\n") != indexed_slot:
        raise SlotError(f"Slot does not match {path.name}. Rebuild the deck before editing.", 409)
    updated = fragment[:match.open_start] + replacement + fragment[match.close_end:]
    if obj is not None:
        obj["html"] = updated
        updated = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"

    # Prepare both the new index and a rollback before touching the source.
    # If the second rename fails, recovery needs no further file allocation.
    with _staged_text(html_path, new_html) as index_tmp, _staged_text(path, original) as rollback:
        _atomic_write_text(path, updated)
        try:
            os.replace(index_tmp, html_path)
        except BaseException:
            os.replace(rollback, path)
            raise


def save_media_bytes(deck_dir: Path, filename: str, data: bytes) -> Path:
    """Validate image magic bytes and save into <deck>/assets/media/slot-<8hex>-<stem><ext>."""
    ext, _mime = detect_raster_image(data)
    stem = sanitize_stem(filename)
    digest8 = hashlib.sha256(data).hexdigest()[:8]
    media_dir = (deck_dir / "assets" / "media").resolve()
    media_dir.mkdir(parents=True, exist_ok=True)
    dest_name = f"slot-{digest8}-{stem}{ext}"
    dest = (media_dir / dest_name).resolve()
    if not dest.is_relative_to(media_dir) or dest.parent != media_dir:
        raise SlotError("Invalid destination media path.", 400)
    if not dest.exists():
        fd, tmp_name = tempfile.mkstemp(prefix=".oil-media-", suffix=".tmp", dir=str(media_dir))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, dest)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    return dest


def _build_img_tag(rel_src: str, alt: str, fit: str, position: str) -> str:
    return (
        f'<img src="{html_lib.escape(rel_src, quote=True)}" '
        f'alt="{html_lib.escape(alt, quote=True)}" '
        f'style="width:100%;height:100%;object-fit:{fit};object-position:{position};display:block;" />'
    )


def list_slots(deck_or_html: str | Path) -> dict[str, Any]:
    deck_dir, html_path = resolve_deck_paths(deck_or_html)
    html_text = html_path.read_text(encoding="utf-8")
    slides, slots, meta = parse_deck_slots_with_meta(html_text)
    return {
        "deck_dir": str(deck_dir),
        "html_path": str(html_path),
        "ratio": meta["ratio"],
        "canvas_width": meta["canvas_width"],
        "canvas_height": meta["canvas_height"],
        "slide_count": len(slides),
        "slides": slides,
        "slots": [s.to_public_dict() for s in slots],
    }


def fill_slot_from_bytes(
    deck_dir: Path,
    html_path: Path,
    *,
    slide: int,
    slot: int,
    filename: str,
    image_bytes: bytes,
    fit: str | None = None,
    position: str | None = None,
) -> dict[str, Any]:
    html_text = html_path.read_text(encoding="utf-8")
    slides, slots = parse_deck_slots(html_text)
    target = _find_target_slot(slots, slide, slot)

    eff_fit = normalize_fit(fit, default=target.fit or "contain")
    eff_pos = normalize_position(position, default=target.position or "50% 50%")

    saved_path = save_media_bytes(deck_dir, filename, image_bytes)
    rel_src = Path(os.path.relpath(saved_path, html_path.parent)).as_posix()

    open_tag = _format_open_tag(
        target.tag,
        target.attrs,
        {
            "data-slot-filled": "1",
            "data-slot-fit": eff_fit,
            "data-slot-label": target.label,
        },
    )
    img_html = _build_img_tag(rel_src, target.label, eff_fit, eff_pos)
    replacement = f"{open_tag}\n  {img_html}\n</{target.tag}>"

    _write_slot_edit(html_path, html_text, slides, target, replacement)

    return {
        "slide": slide,
        "slot": slot,
        "slot_id": target.slot_id,
        "ratio": target.ratio,
        "label": target.label,
        "status": "filled",
        "src": rel_src,
        "saved_path": str(saved_path),
        "fit": eff_fit,
        "position": eff_pos,
    }


def fill_slot_from_file(
    deck_dir: Path,
    html_path: Path,
    *,
    slide: int,
    slot: int,
    image_path: str | Path,
    fit: str | None = None,
    position: str | None = None,
) -> dict[str, Any]:
    src_path = Path(image_path).expanduser().resolve()
    if not src_path.is_file():
        raise SlotError(f"Image file not found: {src_path}", 404)
    if src_path.stat().st_size > MAX_IMAGE_BYTES:
        raise SlotError(f"Image exceeds maximum size of {MAX_IMAGE_BYTES // (1024 * 1024)} MiB.", 413)
    data = src_path.read_bytes()
    return fill_slot_from_bytes(
        deck_dir,
        html_path,
        slide=slide,
        slot=slot,
        filename=src_path.name,
        image_bytes=data,
        fit=fit,
        position=position,
    )


def update_slot_style(
    html_path: Path,
    *,
    slide: int,
    slot: int,
    fit: str | None = None,
    position: str | None = None,
) -> dict[str, Any]:
    html_text = html_path.read_text(encoding="utf-8")
    slides, slots = parse_deck_slots(html_text)
    target = _find_target_slot(slots, slide, slot)
    if target.status != "filled" or not target.src:
        raise SlotError(f"Slot slide={slide}, slot={slot} is empty; fill an image first.", 400)

    eff_fit = normalize_fit(fit, default=target.fit or "contain")
    eff_pos = normalize_position(position, default=target.position or "50% 50%")

    open_tag = _format_open_tag(
        target.tag,
        target.attrs,
        {
            "data-slot-filled": "1",
            "data-slot-fit": eff_fit,
            "data-slot-label": target.label,
        },
    )
    img_html = _build_img_tag(target.src, target.label, eff_fit, eff_pos)
    replacement = f"{open_tag}\n  {img_html}\n</{target.tag}>"

    _write_slot_edit(html_path, html_text, slides, target, replacement)

    return {
        "slide": slide,
        "slot": slot,
        "slot_id": target.slot_id,
        "ratio": target.ratio,
        "label": target.label,
        "status": "filled",
        "src": target.src,
        "fit": eff_fit,
        "position": eff_pos,
    }


def clear_slot(html_path: Path, *, slide: int, slot: int) -> dict[str, Any]:
    html_text = html_path.read_text(encoding="utf-8")
    slides, slots = parse_deck_slots(html_text)
    target = _find_target_slot(slots, slide, slot)

    label = target.label or "点击或拖入产品截图"
    open_tag = _format_open_tag(
        target.tag,
        target.attrs,
        {
            "data-slot-filled": None,
            "data-slot-label": label,
        },
    )
    placeholder_html = f'<span class="media-slot-placeholder">{html_lib.escape(label)}</span>'
    replacement = f"{open_tag}\n  {placeholder_html}\n</{target.tag}>"

    _write_slot_edit(html_path, html_text, slides, target, replacement)

    return {
        "slide": slide,
        "slot": slot,
        "slot_id": target.slot_id,
        "ratio": target.ratio,
        "label": label,
        "status": "empty",
        "src": None,
        "fit": target.fit,
        "position": "50% 50%",
    }


def recompile_pptx(deck_dir: Path, html_path: Path, out_path: Path | None = None) -> Path:
    if not HTML_TO_PPTX_SCRIPT.is_file():
        raise SlotError(f"html_to_pptx.py not found at {HTML_TO_PPTX_SCRIPT}", 500)
    pptx_out = (out_path or (deck_dir / "dist" / "deck.pptx")).resolve()
    pptx_out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        str(HTML_TO_PPTX_SCRIPT),
        "--html",
        str(html_path),
        "--out",
        str(pptx_out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(deck_dir), check=False)
    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "Unknown error").strip()
        raise SlotError(f"PPTX compilation failed (exit {proc.returncode}): {err_msg[-600:]}", 500)
    if not pptx_out.is_file():
        raise SlotError("html_to_pptx.py succeeded but did not produce the .pptx file.", 500)
    return pptx_out


# ---------------------------------------------------------------------------
# Mode B: Local Interactive Canvas Server (127.0.0.1 + session token)
# ---------------------------------------------------------------------------

EDITOR_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<link rel="icon" href="data:," />
<title>Oil Slide · 本地填图画布</title>
<style>
  *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
  :root {
    --bg: #F7F8FA;
    --surface: #FFFFFF;
    --border: #E5E8EE;
    --border-strong: #CBD3DF;
    --ink: #171B24;
    --muted: #667085;
    --accent: #3A83EF;
    --accent-hover: #2E73DB;
    --secondary-ink: #475467;
    --radius: 8px;
  }
  html, body {
    width: 100%;
    height: 100%;
    overflow: hidden;
    background: var(--bg);
    color: var(--ink);
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
    font-size: 13px;
    -webkit-font-smoothing: antialiased;
  }
  .app {
    display: flex;
    flex-direction: column;
    width: 100%;
    height: 100%;
  }
  .topbar {
    height: 52px;
    flex-shrink: 0;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 0 20px;
    display: grid;
    grid-template-columns: 1fr auto 1fr;
    align-items: center;
    gap: 16px;
  }
  .brand-group {
    display: flex;
    align-items: center;
    gap: 12px;
    min-width: 0;
  }
  .brand {
    font-size: 14px;
    font-weight: 600;
    letter-spacing: -0.01em;
    color: var(--ink);
    white-space: nowrap;
  }
  .divider {
    width: 1px;
    height: 14px;
    background: var(--border);
  }
  .save-status {
    color: var(--muted);
    font-size: 12px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .save-status.is-error { color: var(--ink); font-weight: 500; }
  .slide-nav {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .nav-btn {
    height: 30px;
    min-width: 30px;
    padding: 0 10px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--ink);
    border-radius: 6px;
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    transition: border-color 0.14s ease, background-color 0.14s ease, color 0.14s ease;
  }
  .nav-btn:hover:not(:disabled) {
    border-color: var(--border-strong);
    background: #F9FAFC;
  }
  .nav-btn:disabled { opacity: 0.4; cursor: default; }
  .nav-btn.is-active {
    border-color: var(--accent);
    color: var(--accent);
    background: rgba(58, 131, 239, 0.06);
  }
  .slot-dot {
    width: 5px;
    height: 5px;
    border-radius: 50%;
    background: #CBD3DF;
  }
  .slot-dot.is-filled { background: var(--accent); }
  .actions {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 10px;
  }
  .hint-key {
    color: var(--muted);
    font-size: 12px;
    white-space: nowrap;
  }
  .btn-primary {
    height: 32px;
    padding: 0 14px;
    border: none;
    border-radius: 6px;
    background: var(--accent);
    color: #FFFFFF;
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    transition: background-color 0.14s ease;
    white-space: nowrap;
  }
  .btn-primary:hover:not(:disabled) { background: var(--accent-hover); }
  .btn-primary:disabled { opacity: 0.6; cursor: wait; }
  .workspace {
    position: relative;
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 28px 32px 36px;
    overflow: hidden;
  }
  .stage-frame {
    position: relative;
    width: min(100%, calc((100vh - 120px) * 16 / 9));
    aspect-ratio: 16 / 9;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    box-shadow: 0 16px 40px rgba(23, 27, 36, 0.08);
    overflow: hidden;
  }
  .stage-frame iframe {
    width: 100%;
    height: 100%;
    border: none;
    display: block;
    background: transparent;
  }
  .floating-bar {
    position: fixed;
    z-index: 40;
    display: none;
    align-items: center;
    gap: 6px;
    padding: 5px 6px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    box-shadow: 0 10px 28px rgba(23, 27, 36, 0.14);
  }
  .floating-bar.is-visible { display: flex; }
  .seg-group {
    height: 32px;
    display: inline-flex;
    align-items: center;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 2px;
  }
  .seg-btn {
    height: 26px;
    padding: 0 10px;
    border: none;
    border-radius: 4px;
    background: transparent;
    color: var(--muted);
    font-size: 12px;
    font-weight: 500;
    line-height: 1;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
  }
  .seg-btn.is-active {
    background: var(--surface);
    color: var(--ink);
    box-shadow: 0 1px 2px rgba(23, 27, 36, 0.08);
  }
  .bar-btn {
    height: 32px;
    padding: 0 11px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--surface);
    color: var(--ink);
    font-size: 12px;
    font-weight: 500;
    line-height: 1;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
  }
  .bar-btn:hover { background: #F9FAFC; border-color: var(--border-strong); }
  .bar-btn.is-secondary { color: var(--secondary-ink); }
  .bar-btn.is-secondary:hover { color: var(--ink); background: #F2F4F7; border-color: var(--border-strong); }
  .bar-btn.is-primary {
    border-color: var(--accent);
    background: var(--accent);
    color: #FFFFFF;
  }
  .bar-btn.is-primary:hover { background: var(--accent-hover); }
  .bar-hint {
    font-size: 11px;
    color: var(--muted);
    padding: 0 4px;
    white-space: nowrap;
  }
  .drop-overlay {
    position: fixed;
    inset: 52px 0 0 0;
    z-index: 30;
    display: none;
    align-items: center;
    justify-content: center;
    background: rgba(58, 131, 239, 0.06);
    border: 2px dashed var(--accent);
    pointer-events: none;
    font-size: 15px;
    font-weight: 500;
    color: var(--accent);
  }
  .drop-overlay.is-visible { display: flex; }
  .toast {
    position: fixed;
    left: 50%;
    bottom: 18px;
    transform: translateX(-50%);
    z-index: 50;
    background: #171B24;
    color: #FFFFFF;
    font-size: 12px;
    padding: 8px 14px;
    border-radius: 6px;
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.16s ease;
    max-width: 80vw;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .toast.is-visible { opacity: 1; }
</style>
</head>
<body>
<div class="app">
  <header class="topbar">
    <div class="brand-group">
      <span class="brand">Oil Slide</span>
      <span class="divider"></span>
      <span class="save-status" id="saveStatus">准备就绪 · 点击、拖入或 ⌘V 粘贴截图</span>
    </div>
    <nav class="slide-nav" id="slideNav" aria-label="幻灯片页码"></nav>
    <div class="actions">
      <span class="hint-key">点击槽位 / 拖入 / ⌘V 粘贴</span>
      <button type="button" class="btn-primary" id="exportBtn">导出 PPTX</button>
    </div>
  </header>

  <main class="workspace" id="workspace">
    <div class="stage-frame" id="stageFrame">
      <iframe id="deckFrame" title="Oil Slide 画布"></iframe>
    </div>
  </main>
</div>

<div class="floating-bar" id="floatingBar" role="toolbar" aria-label="槽位操作">
  <div class="seg-group" id="fitGroup">
    <button type="button" class="seg-btn" data-fit="contain">完整</button>
    <button type="button" class="seg-btn" data-fit="cover">铺满</button>
  </div>
  <button type="button" class="bar-btn is-primary" id="barUploadBtn">选择图片</button>
  <button type="button" class="bar-btn" id="barReplaceBtn">替换</button>
  <button type="button" class="bar-btn is-secondary" id="barClearBtn">清空</button>
  <span class="bar-hint" id="dragHint">拖拽图片可微调位置</span>
</div>

<div class="drop-overlay" id="dropOverlay">松开即可放入当前槽位</div>
<div class="toast" id="toast" role="status" aria-live="polite"></div>
<input type="file" id="fileInput" accept="image/png,image/jpeg,image/gif,image/webp,image/avif" hidden />

<script>
(function () {
  const BOOT = __BOOT_JSON__;
  const TOKEN = BOOT.token;
  let deckState = BOOT.state;
  let currentSlide = (deckState.slides && deckState.slides[0]) || 1;
  let selectedSlot = null; // { slide, slot }
  let pendingUploadTarget = null;
  let toastTimer = null;
  let dragState = null;

  const stageFrame = document.getElementById('stageFrame');
  const deckFrame = document.getElementById('deckFrame');
  const slideNav = document.getElementById('slideNav');
  const saveStatus = document.getElementById('saveStatus');
  const exportBtn = document.getElementById('exportBtn');
  const fileInput = document.getElementById('fileInput');
  const floatingBar = document.getElementById('floatingBar');
  const fitGroup = document.getElementById('fitGroup');
  const barUploadBtn = document.getElementById('barUploadBtn');
  const barReplaceBtn = document.getElementById('barReplaceBtn');
  const barClearBtn = document.getElementById('barClearBtn');
  const dragHint = document.getElementById('dragHint');
  const dropOverlay = document.getElementById('dropOverlay');
  const toastEl = document.getElementById('toast');

  function showToast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.add('is-visible');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove('is-visible'), 2600);
  }

  function setStatus(msg, isError) {
    saveStatus.textContent = msg;
    saveStatus.classList.toggle('is-error', Boolean(isError));
  }

  function getSlotMeta(slide, slot) {
    return (deckState.slots || []).find(s => s.slide === slide && s.slot === slot) || null;
  }

  function getSlideSlots(slide) {
    return (deckState.slots || []).filter(s => s.slide === slide);
  }

  function updateSummaryStatus(prefix) {
    const total = (deckState.slots || []).length;
    const filled = (deckState.slots || []).filter(s => s.status === 'filled').length;
    const text = prefix ? `${prefix} · 已填 ${filled}/${total}` : `已填 ${filled}/${total} 个槽位`;
    setStatus(text, false);
  }

  async function apiPost(path, payload) {
    const res = await fetch(path, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Oil-Token': TOKEN,
      },
      body: JSON.stringify(payload || {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `请求失败 (${res.status})`);
    }
    return data;
  }

  function renderNav() {
    const slides = deckState.slides || [1];
    slideNav.innerHTML = '';

    const prevBtn = document.createElement('button');
    prevBtn.type = 'button';
    prevBtn.className = 'nav-btn';
    prevBtn.textContent = '‹';
    prevBtn.title = '上一页';
    prevBtn.disabled = slides.indexOf(currentSlide) <= 0;
    prevBtn.addEventListener('click', () => {
      const idx = slides.indexOf(currentSlide);
      if (idx > 0) switchSlide(slides[idx - 1]);
    });
    slideNav.appendChild(prevBtn);

    slides.forEach((sNum) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'nav-btn' + (sNum === currentSlide ? ' is-active' : '');
      btn.dataset.slideBtn = String(sNum);
      btn.textContent = String(sNum);
      const slideSlots = getSlideSlots(sNum);
      if (slideSlots.length > 0) {
        const dot = document.createElement('span');
        const allFilled = slideSlots.every(s => s.status === 'filled');
        dot.className = 'slot-dot' + (allFilled ? ' is-filled' : '');
        btn.appendChild(dot);
      }
      btn.addEventListener('click', () => switchSlide(sNum));
      slideNav.appendChild(btn);
    });

    const nextBtn = document.createElement('button');
    nextBtn.type = 'button';
    nextBtn.className = 'nav-btn';
    nextBtn.textContent = '›';
    nextBtn.title = '下一页';
    nextBtn.disabled = slides.indexOf(currentSlide) >= slides.length - 1;
    nextBtn.addEventListener('click', () => {
      const idx = slides.indexOf(currentSlide);
      if (idx >= 0 && idx < slides.length - 1) switchSlide(slides[idx + 1]);
    });
    slideNav.appendChild(nextBtn);
  }

  function getIframeSlideSlots(doc, slideNum) {
    if (!doc) return [];
    const slides = Array.from(doc.querySelectorAll('[data-slide], section.slide, article.slide, div.slide'));
    let slideEl = slides.find((el, i) => {
      const ds = el.getAttribute('data-slide');
      return ds ? Number(ds) === slideNum : (i + 1 === slideNum);
    });
    if (!slideEl) slideEl = doc;
    return Array.from(slideEl.querySelectorAll('[data-media-slot]')).filter(isEditableSlot);
  }

  function isEditableSlot(el) {
    const shared = '[data-oil-owned="chrome"]';
    return !el.closest(shared) && !el.querySelector(shared);
  }

  function getSlotElement(slide, slot) {
    const doc = deckFrame.contentDocument;
    if (!doc) return null;
    const list = getIframeSlideSlots(doc, slide);
    return list[slot - 1] || null;
  }

  function hideFloatingBar() {
    floatingBar.classList.remove('is-visible');
  }

  function updateSelectionVisuals() {
    const doc = deckFrame.contentDocument;
    if (!doc) return;
    doc.querySelectorAll('[data-media-slot]').forEach(el => {
      if (!isEditableSlot(el)) return;
      el.classList.remove('oil-filler-selected', 'oil-filler-cover-drag');
    });
    if (!selectedSlot || selectedSlot.slide !== currentSlide) {
      hideFloatingBar();
      return;
    }
    const el = getSlotElement(selectedSlot.slide, selectedSlot.slot);
    const meta = getSlotMeta(selectedSlot.slide, selectedSlot.slot);
    if (!el || !meta) {
      hideFloatingBar();
      return;
    }
    el.classList.add('oil-filler-selected');
    if (meta.status === 'filled' && meta.fit === 'cover') {
      el.classList.add('oil-filler-cover-drag');
    }
    positionFloatingBar(el, meta);
  }

  function positionFloatingBar(slotEl, meta) {
    const frameRect = deckFrame.getBoundingClientRect();
    const slotRect = slotEl.getBoundingClientRect();
    const isFilled = meta.status === 'filled';

    fitGroup.style.display = isFilled ? 'inline-flex' : 'none';
    barUploadBtn.style.display = isFilled ? 'none' : 'inline-flex';
    barReplaceBtn.style.display = isFilled ? 'inline-flex' : 'none';
    barClearBtn.style.display = isFilled ? 'inline-flex' : 'none';
    dragHint.style.display = (isFilled && meta.fit === 'cover') ? 'inline' : 'none';

    fitGroup.querySelectorAll('.seg-btn').forEach(btn => {
      btn.classList.toggle('is-active', btn.dataset.fit === meta.fit);
    });

    floatingBar.classList.add('is-visible');
    const barRect = floatingBar.getBoundingClientRect();
    const centerX = frameRect.left + slotRect.left + slotRect.width / 2;
    let left = centerX - barRect.width / 2;
    left = Math.max(12, Math.min(window.innerWidth - barRect.width - 12, left));
    let top = frameRect.top + slotRect.top - barRect.height - 10;
    if (top < 60) {
      top = Math.min(window.innerHeight - barRect.height - 12, frameRect.top + slotRect.bottom + 10);
    }
    floatingBar.style.left = `${Math.round(left)}px`;
    floatingBar.style.top = `${Math.round(top)}px`;
  }

  function applySlotToIframeDom(meta) {
    const el = getSlotElement(meta.slide, meta.slot);
    if (!el) return;
    el.setAttribute('data-slot-label', meta.label || '');
    el.setAttribute('data-slot-fit', meta.fit || 'contain');
    if (meta.status === 'filled' && meta.src) {
      el.setAttribute('data-slot-filled', '1');
      el.innerHTML = '';
      const img = el.ownerDocument.createElement('img');
      const sep = meta.src.includes('?') ? '&' : '?';
      img.src = meta.src + sep + 'v=' + Date.now();
      img.alt = meta.label || '';
      img.draggable = false;
      img.style.cssText = `width:100%;height:100%;object-fit:${meta.fit};object-position:${meta.position};display:block;`;
      el.appendChild(img);
    } else {
      el.removeAttribute('data-slot-filled');
      el.innerHTML = '';
      const span = el.ownerDocument.createElement('span');
      span.className = 'media-slot-placeholder';
      span.textContent = meta.label || '点击或拖入产品截图';
      el.appendChild(span);
    }
  }

  function updateLocalSlotMeta(updated) {
    const idx = (deckState.slots || []).findIndex(s => s.slide === updated.slide && s.slot === updated.slot);
    if (idx >= 0) {
      deckState.slots[idx] = Object.assign({}, deckState.slots[idx], updated);
    }
    applySlotToIframeDom(updated);
    renderNav();
    updateSelectionVisuals();
  }

  function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const res = String(reader.result || '');
        const comma = res.indexOf(',');
        resolve(comma >= 0 ? res.slice(comma + 1) : res);
      };
      reader.onerror = () => reject(new Error('读取图片文件失败'));
      reader.readAsDataURL(file);
    });
  }

  async function uploadFileToSlot(slide, slot, file) {
    if (!file) return;
    setStatus('正在保存图片…', false);
    try {
      const b64 = await fileToBase64(file);
      const current = getSlotMeta(slide, slot);
      const resp = await apiPost('/api/fill', {
        slide,
        slot,
        filename: file.name || 'paste.png',
        data_base64: b64,
        fit: current ? current.fit : 'contain',
        position: current ? current.position : '50% 50%',
      });
      selectedSlot = { slide, slot };
      updateLocalSlotMeta(resp.slot);
      updateSummaryStatus('已自动保存');
      showToast(`已填入第 ${slide} 页槽位 #${slot}`);
    } catch (err) {
      setStatus(err.message, true);
      showToast(err.message);
    }
  }

  async function saveSlotStyle(slide, slot, fit, position) {
    setStatus('正在保存排版…', false);
    try {
      const resp = await apiPost('/api/style', { slide, slot, fit, position });
      updateLocalSlotMeta(resp.slot);
      updateSummaryStatus('已自动保存');
    } catch (err) {
      setStatus(err.message, true);
      showToast(err.message);
    }
  }

  async function clearSelectedSlot(slide, slot) {
    setStatus('正在清空槽位…', false);
    try {
      const resp = await apiPost('/api/clear', { slide, slot });
      updateLocalSlotMeta(resp.slot);
      updateSummaryStatus('已清空并保存');
      showToast(`已恢复第 ${slide} 页槽位 #${slot} 为空槽`);
    } catch (err) {
      setStatus(err.message, true);
      showToast(err.message);
    }
  }

  function resolveDefaultTargetSlot() {
    if (selectedSlot && selectedSlot.slide === currentSlide) {
      return selectedSlot;
    }
    const slideSlots = getSlideSlots(currentSlide);
    const emptySlots = slideSlots.filter(s => s.status !== 'filled');
    if (emptySlots.length === 1) {
      return { slide: emptySlots[0].slide, slot: emptySlots[0].slot };
    }
    if (slideSlots.length === 1) {
      return { slide: slideSlots[0].slide, slot: slideSlots[0].slot };
    }
    return null;
  }

  function handlePasteEvent(e) {
    const cd = e.clipboardData;
    if (!cd || !cd.items) return;
    let imgFile = null;
    for (const item of cd.items) {
      if (item.kind === 'file' && item.type && item.type.startsWith('image/')) {
        imgFile = item.getAsFile();
        break;
      }
    }
    if (!imgFile) return;
    const target = resolveDefaultTargetSlot();
    if (!target) {
      showToast('请先点击选中一个槽位，再粘贴截图');
      return;
    }
    e.preventDefault();
    uploadFileToSlot(target.slide, target.slot, imgFile);
  }

  function openFilePickerFor(slide, slot) {
    pendingUploadTarget = { slide, slot };
    fileInput.value = '';
    fileInput.click();
  }

  function parsePercentPos(posStr) {
    const parts = String(posStr || '50% 50%').trim().split(/\\s+/);
    const px = parseFloat(parts[0]);
    const py = parseFloat(parts[1]);
    return {
      x: Number.isFinite(px) ? Math.max(0, Math.min(100, px)) : 50,
      y: Number.isFinite(py) ? Math.max(0, Math.min(100, py)) : 50,
    };
  }

  function wireIframe() {
    const doc = deckFrame.contentDocument;
    if (!doc || !doc.head) return;

    // Runtime-only visual affordance CSS (never persisted to web/index.html)
    if (!doc.querySelector('style[data-oil-filler-runtime="1"]')) {
      const style = doc.createElement('style');
      style.setAttribute('data-oil-filler-runtime', '1');
      style.textContent = `
        [data-media-slot] {
          cursor: pointer !important;
          transition: outline-color 0.14s ease, box-shadow 0.14s ease;
          outline: 2px solid transparent;
          outline-offset: 2px;
        }
        [data-media-slot]:hover {
          outline: 2px solid #3A83EF !important;
        }
        [data-media-slot].oil-filler-selected {
          outline: 2.5px solid #3A83EF !important;
        }
        [data-media-slot].oil-filler-dragover {
          outline: 3px dashed #3A83EF !important;
          background-color: rgba(58, 131, 239, 0.06) !important;
        }
        [data-media-slot].oil-filler-cover-drag {
          cursor: grab !important;
        }
        [data-media-slot].oil-filler-cover-drag:active {
          cursor: grabbing !important;
        }
        .media-slot-placeholder {
          user-select: none;
          pointer-events: none;
        }
      `;
      doc.head.appendChild(style);
    }

    // Prevent browser file navigation inside iframe
    doc.addEventListener('dragover', (e) => {
      e.preventDefault();
    });
    doc.addEventListener('drop', (e) => {
      e.preventDefault();
      dropOverlay.classList.remove('is-visible');
      const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (!file) return;
      const slotEl = e.target && e.target.closest ? e.target.closest('[data-media-slot]') : null;
      if (slotEl) {
        if (!isEditableSlot(slotEl)) return;
        const sNum = Number(slotEl.dataset.oilFillerSlide);
        const kNum = Number(slotEl.dataset.oilFillerSlot);
        if (sNum && kNum) {
          uploadFileToSlot(sNum, kNum, file);
          return;
        }
      }
      const fallback = resolveDefaultTargetSlot();
      if (fallback) uploadFileToSlot(fallback.slide, fallback.slot, file);
    });
    doc.addEventListener('paste', handlePasteEvent);
    doc.addEventListener('click', (e) => {
      const slotEl = e.target && e.target.closest ? e.target.closest('[data-media-slot]') : null;
      if (!slotEl) {
        selectedSlot = null;
        updateSelectionVisuals();
      }
    });

    // Bind every slide's slots
    (deckState.slides || [1]).forEach((sNum) => {
      const slotEls = getIframeSlideSlots(doc, sNum);
      slotEls.forEach((el, idx) => {
        const kNum = idx + 1;
        el.dataset.oilFillerSlide = String(sNum);
        el.dataset.oilFillerSlot = String(kNum);

        el.addEventListener('dragenter', (e) => {
          e.preventDefault();
          el.classList.add('oil-filler-dragover');
        });
        el.addEventListener('dragleave', () => {
          el.classList.remove('oil-filler-dragover');
        });
        el.addEventListener('drop', (e) => {
          e.preventDefault();
          e.stopPropagation();
          el.classList.remove('oil-filler-dragover');
          dropOverlay.classList.remove('is-visible');
          const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
          if (file) uploadFileToSlot(sNum, kNum, file);
        });

        let movedDuringDrag = false;
        el.addEventListener('pointerdown', (e) => {
          const meta = getSlotMeta(sNum, kNum);
          if (!meta || meta.status !== 'filled' || meta.fit !== 'cover') return;
          if (e.button !== 0) return;
          const img = el.querySelector('img');
          if (!img) return;
          movedDuringDrag = false;
          const startPos = parsePercentPos(meta.position);
          const rect = el.getBoundingClientRect();
          dragState = {
            slide: sNum,
            slot: kNum,
            el,
            img,
            startX: e.clientX,
            startY: e.clientY,
            origX: startPos.x,
            origY: startPos.y,
            width: Math.max(1, rect.width),
            height: Math.max(1, rect.height),
            lastPosStr: meta.position,
          };
          el.setPointerCapture && el.setPointerCapture(e.pointerId);
        });

        el.addEventListener('pointermove', (e) => {
          if (!dragState || dragState.el !== el) return;
          const dx = e.clientX - dragState.startX;
          const dy = e.clientY - dragState.startY;
          if (Math.abs(dx) > 3 || Math.abs(dy) > 3) movedDuringDrag = true;
          if (!movedDuringDrag) return;
          const nx = Math.max(0, Math.min(100, Math.round(dragState.origX - (dx / dragState.width) * 100)));
          const ny = Math.max(0, Math.min(100, Math.round(dragState.origY - (dy / dragState.height) * 100)));
          dragState.lastPosStr = `${nx}% ${ny}%`;
          dragState.img.style.objectPosition = dragState.lastPosStr;
        });

        el.addEventListener('pointerup', () => {
          if (!dragState || dragState.el !== el) return;
          const finished = dragState;
          dragState = null;
          if (movedDuringDrag) {
            saveSlotStyle(finished.slide, finished.slot, 'cover', finished.lastPosStr);
          }
        });

        el.addEventListener('click', (e) => {
          e.stopPropagation();
          if (movedDuringDrag) {
            movedDuringDrag = false;
            return;
          }
          selectedSlot = { slide: sNum, slot: kNum };
          updateSelectionVisuals();
          const meta = getSlotMeta(sNum, kNum);
          if (meta && meta.status !== 'filled') {
            openFilePickerFor(sNum, kNum);
          }
        });
      });
    });

    updateSelectionVisuals();
  }

  function switchSlide(slideNum) {
    currentSlide = slideNum;
    selectedSlot = null;
    hideFloatingBar();
    renderNav();
    deckFrame.src = `${BOOT.deckHtmlUrl}?slide=${slideNum}`;
  }

  function applyStageAspect() {
    const cw = Number(deckState.canvas_width) || 1920;
    const ch = Number(deckState.canvas_height) || 1080;
    stageFrame.style.aspectRatio = `${cw} / ${ch}`;
    stageFrame.style.width = `min(100%, calc((100vh - 120px) * ${cw} / ${ch}))`;
  }

  // Parent-level events
  fileInput.addEventListener('change', () => {
    const file = fileInput.files && fileInput.files[0];
    if (file && pendingUploadTarget) {
      uploadFileToSlot(pendingUploadTarget.slide, pendingUploadTarget.slot, file);
    }
    pendingUploadTarget = null;
  });

  fitGroup.addEventListener('click', (e) => {
    const btn = e.target.closest('.seg-btn');
    if (!btn || !selectedSlot) return;
    const meta = getSlotMeta(selectedSlot.slide, selectedSlot.slot);
    if (!meta || meta.status !== 'filled') return;
    saveSlotStyle(selectedSlot.slide, selectedSlot.slot, btn.dataset.fit, meta.position);
  });

  barUploadBtn.addEventListener('click', () => {
    if (selectedSlot) openFilePickerFor(selectedSlot.slide, selectedSlot.slot);
  });
  barReplaceBtn.addEventListener('click', () => {
    if (selectedSlot) openFilePickerFor(selectedSlot.slide, selectedSlot.slot);
  });
  barClearBtn.addEventListener('click', () => {
    if (selectedSlot) clearSelectedSlot(selectedSlot.slide, selectedSlot.slot);
  });

  window.addEventListener('paste', handlePasteEvent);
  window.addEventListener('resize', updateSelectionVisuals);
  window.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropOverlay.classList.add('is-visible');
  });
  window.addEventListener('dragleave', (e) => {
    if (e.relatedTarget === null) dropOverlay.classList.remove('is-visible');
  });
  window.addEventListener('drop', (e) => {
    e.preventDefault();
    dropOverlay.classList.remove('is-visible');
    const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (!file) return;
    const target = resolveDefaultTargetSlot();
    if (target) {
      uploadFileToSlot(target.slide, target.slot, file);
    } else {
      showToast('请将图片直接拖放到目标槽位上');
    }
  });

  exportBtn.addEventListener('click', async () => {
    exportBtn.disabled = true;
    exportBtn.textContent = '正在导出…';
    setStatus('正在编译原生 PPTX…', false);
    try {
      const resp = await apiPost('/api/recompile', {});
      updateSummaryStatus('PPTX 已导出');
      showToast(`已生成：${resp.pptx_path}`);
      const dlUrl = `/api/download-pptx?token=${encodeURIComponent(TOKEN)}&t=${Date.now()}`;
      const a = document.createElement('a');
      a.href = dlUrl;
      a.download = resp.filename || 'deck.pptx';
      document.body.appendChild(a);
      a.click();
      a.remove();
    } catch (err) {
      setStatus(err.message, true);
      showToast(err.message);
    } finally {
      exportBtn.disabled = false;
      exportBtn.textContent = '导出 PPTX';
    }
  });

  deckFrame.addEventListener('load', wireIframe);
  applyStageAspect();
  renderNav();
  updateSummaryStatus('');
  deckFrame.src = `${BOOT.deckHtmlUrl}?slide=${currentSlide}`;
})();
</script>
</body>
</html>
"""


class SlotServerContext:
    def __init__(self, deck_dir: Path, html_path: Path, token: str | None = None) -> None:
        self.deck_dir = deck_dir.resolve()
        self.html_path = html_path.resolve()
        self.token = token or secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        self.last_pptx_path: Path | None = None
        self.html_rel_url = "/deck/" + Path(os.path.relpath(self.html_path, self.deck_dir)).as_posix()


def _parse_positive_int(body: dict[str, Any], key: str) -> int:
    raw = body.get(key)
    if isinstance(raw, bool) or raw is None:
        raise SlotError(f"Invalid '{key}': expected a positive integer.", 400)
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, str) and raw.strip().isdigit():
        val = int(raw.strip())
    else:
        raise SlotError(f"Invalid '{key}': expected a positive integer.", 400)
    if val <= 0:
        raise SlotError(f"Invalid '{key}': must be >= 1.", 400)
    return val


def _make_handler(ctx: SlotServerContext) -> type[BaseHTTPRequestHandler]:
    class SlotRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _check_header_token(self) -> bool:
            hdr = self.headers.get("X-Oil-Token", "")
            return bool(hdr) and secrets.compare_digest(hdr, ctx.token)

        def _check_cookie_or_query_token(self, query: dict[str, list[str]]) -> bool:
            q_tok = (query.get("token") or [""])[0]
            if q_tok and secrets.compare_digest(q_tok, ctx.token):
                return True
            raw_cookie = self.headers.get("Cookie", "")
            if raw_cookie:
                cookie = SimpleCookie()
                try:
                    cookie.load(raw_cookie)
                except Exception:
                    return False
                morsel = cookie.get("oil_slot_token")
                if morsel and secrets.compare_digest(morsel.value, ctx.token):
                    return True
            return False

        def _read_json_body(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_len)
            except ValueError:
                raise SlotError("Invalid Content-Length header.", 400)
            if length < 0 or length > int(MAX_IMAGE_BYTES * 1.45):
                raise SlotError("Request payload too large.", 413)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except Exception:
                raise SlotError("Invalid JSON request body.", 400)
            if not isinstance(parsed, dict):
                raise SlotError("JSON body must be an object.", 400)
            return parsed

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            if path == "/":
                if not self._check_cookie_or_query_token(query):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid or missing session token."})
                    return
                with ctx.lock:
                    state = list_slots(ctx.html_path)
                boot = {
                    "token": ctx.token,
                    "deckHtmlUrl": ctx.html_rel_url,
                    "state": state,
                }
                page = EDITOR_HTML_TEMPLATE.replace(
                    "__BOOT_JSON__",
                    json.dumps(boot, ensure_ascii=False).replace("</", "<\\/"),
                )
                self._send_bytes(
                    HTTPStatus.OK,
                    page.encode("utf-8"),
                    "text/html; charset=utf-8",
                    extra_headers={
                        "Set-Cookie": f"oil_slot_token={ctx.token}; Path=/; HttpOnly; SameSite=Strict",
                    },
                )
                return

            if path == "/api/state":
                if not (self._check_header_token() or self._check_cookie_or_query_token(query)):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid or missing session token."})
                    return
                with ctx.lock:
                    state = list_slots(ctx.html_path)
                self._send_json(HTTPStatus.OK, state)
                return

            if path == "/api/download-pptx":
                if not (self._check_header_token() or self._check_cookie_or_query_token(query)):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid or missing session token."})
                    return
                pptx_path = ctx.last_pptx_path or (ctx.deck_dir / "dist" / "deck.pptx")
                try:
                    resolved = pptx_path.resolve()
                except OSError:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "PPTX not found."})
                    return
                if not resolved.is_relative_to(ctx.deck_dir) or not resolved.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "PPTX not found."})
                    return
                data = resolved.read_bytes()
                self._send_bytes(
                    HTTPStatus.OK,
                    data,
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                    extra_headers={
                        "Content-Disposition": f'attachment; filename="{resolved.name}"',
                    },
                )
                return

            if path.startswith("/deck/"):
                if not (self._check_header_token() or self._check_cookie_or_query_token(query)):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid or missing session token."})
                    return
                rel_raw = urllib.parse.unquote(path[len("/deck/"):])
                if "\x00" in rel_raw or "\\" in rel_raw or rel_raw.startswith("/"):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Path traversal blocked."})
                    return
                parts = [p for p in rel_raw.split("/") if p]
                if any(p == ".." for p in parts):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Path traversal blocked."})
                    return
                candidate = (ctx.deck_dir / rel_raw).resolve()
                if not candidate.is_relative_to(ctx.deck_dir):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Path traversal blocked."})
                    return
                if not candidate.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "File not found."})
                    return
                mime, _enc = mimetypes.guess_type(str(candidate))
                if not mime:
                    mime = "application/octet-stream"
                if mime.startswith("text/") or mime == "application/javascript":
                    mime = f"{mime}; charset=utf-8"
                self._send_bytes(HTTPStatus.OK, candidate.read_bytes(), mime)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path

            if not self._check_header_token():
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid or missing X-Oil-Token header."})
                return

            try:
                body = self._read_json_body()
                if path == "/api/fill":
                    slide = _parse_positive_int(body, "slide")
                    slot = _parse_positive_int(body, "slot")
                    filename = str(body.get("filename") or "image.png")
                    b64 = str(body.get("data_base64") or "")
                    if not b64:
                        raise SlotError("Missing data_base64 image payload.", 400)
                    try:
                        img_bytes = base64.b64decode(b64, validate=True)
                    except Exception:
                        raise SlotError("Invalid base64 image payload.", 400)
                    with ctx.lock:
                        result = fill_slot_from_bytes(
                            ctx.deck_dir,
                            ctx.html_path,
                            slide=slide,
                            slot=slot,
                            filename=filename,
                            image_bytes=img_bytes,
                            fit=body.get("fit"),
                            position=body.get("position"),
                        )
                    self._send_json(HTTPStatus.OK, {"ok": True, "slot": result})
                    return

                if path == "/api/style":
                    slide = _parse_positive_int(body, "slide")
                    slot = _parse_positive_int(body, "slot")
                    with ctx.lock:
                        result = update_slot_style(
                            ctx.html_path,
                            slide=slide,
                            slot=slot,
                            fit=body.get("fit"),
                            position=body.get("position"),
                        )
                    self._send_json(HTTPStatus.OK, {"ok": True, "slot": result})
                    return

                if path == "/api/clear":
                    slide = _parse_positive_int(body, "slide")
                    slot = _parse_positive_int(body, "slot")
                    with ctx.lock:
                        result = clear_slot(ctx.html_path, slide=slide, slot=slot)
                    self._send_json(HTTPStatus.OK, {"ok": True, "slot": result})
                    return

                if path == "/api/recompile":
                    with ctx.lock:
                        pptx_path = recompile_pptx(ctx.deck_dir, ctx.html_path)
                        ctx.last_pptx_path = pptx_path
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "pptx_path": str(pptx_path), "filename": pptx_path.name},
                    )
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint."})
            except SlotError as exc:
                self._send_json(exc.status, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    return SlotRequestHandler


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_slot_server(
    deck_or_html: str | Path,
    *,
    port: int = 0,
    token: str | None = None,
) -> tuple[ThreadingHTTPServer, SlotServerContext, str]:
    deck_dir, html_path = resolve_deck_paths(deck_or_html)
    ctx = SlotServerContext(deck_dir, html_path, token=token)
    handler = _make_handler(ctx)
    server = _ReusableThreadingHTTPServer(("127.0.0.1", port), handler)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/?token={ctx.token}"
    return server, ctx, url


def _print_slot_table(info: dict[str, Any]) -> None:
    slots = info["slots"]
    if not slots:
        print(f"No [data-media-slot] placeholders found in {info['html_path']}")
        return
    print(f"Deck: {info['html_path']} ({info['slide_count']} slides, {len(slots)} slots)")
    for s in slots:
        state = f"filled ({s['src']}, fit={s['fit']}, pos={s['position']})" if s["status"] == "filled" else "empty"
        ratio = s["ratio"] or "-"
        print(f"  Slide {s['slide']} / Slot {s['slot']} [{ratio}] \"{s['label']}\" -> {state}")


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Inspect, fill, clear, or interactively edit [data-media-slot] placeholders in an Oil Slide deck."
    )
    p.add_argument("deck_or_html", help="Path to deck directory or web/index.html")
    p.add_argument("--list", action="store_true", help="List all [data-media-slot] placeholders and their status")
    p.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    p.add_argument("--slide", type=int, help="1-based slide index")
    p.add_argument("--slot", type=int, help="1-based slot index within the slide")
    p.add_argument("--image", help="Path to raster image file (PNG/JPEG/GIF/WebP/AVIF)")
    p.add_argument("--fit", choices=["contain", "cover"], help="Object fit mode (contain or cover)")
    p.add_argument("--position", help='CSS object-position (e.g. "50%% 50%%", "20%% 80%%")')
    p.add_argument("--clear", action="store_true", help="Clear slot back to clean empty placeholder")
    p.add_argument("--recompile", action="store_true", help="Recompile native .pptx via html_to_pptx.py after editing")
    p.add_argument("--out", help="Optional .pptx output path when using --recompile")
    p.add_argument("--serve", action="store_true", help="Start local interactive browser canvas on 127.0.0.1")
    p.add_argument("--port", type=int, default=0, help="Port for --serve (default: 0, auto-pick free port)")
    p.add_argument("--no-open", action="store_true", help="Do not auto-open the browser in --serve mode")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        if args.serve:
            server, _ctx, url = create_slot_server(args.deck_or_html, port=args.port)
            print(f"Oil Slide local slot editor running at:\n  {url}", flush=True)
            print("Press Ctrl+C to stop.", flush=True)
            if not args.no_open:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.server_close()
            return 0

        deck_dir, html_path = resolve_deck_paths(args.deck_or_html)

        if args.list:
            info = list_slots(html_path)
            if args.json:
                print(json.dumps(info, ensure_ascii=False, indent=2))
            else:
                _print_slot_table(info)
            return 0

        if args.clear:
            if not args.slide or not args.slot:
                raise SlotError("--clear requires both --slide <N> and --slot <M>.", 400)
            result = clear_slot(html_path, slide=args.slide, slot=args.slot)
            out_payload: dict[str, Any] = {"ok": True, "action": "clear", "slot": result}
            if args.recompile:
                pptx_path = recompile_pptx(deck_dir, html_path, Path(args.out) if args.out else None)
                out_payload["pptx_path"] = str(pptx_path)
            if args.json:
                print(json.dumps(out_payload, ensure_ascii=False, indent=2))
            else:
                print(f"Cleared slide {args.slide} slot {args.slot} (restored placeholder: {result['label']})")
                if "pptx_path" in out_payload:
                    print(f"Recompiled PPTX: {out_payload['pptx_path']}")
            return 0

        if args.image:
            if not args.slide or not args.slot:
                raise SlotError("--image requires both --slide <N> and --slot <M>.", 400)
            result = fill_slot_from_file(
                deck_dir,
                html_path,
                slide=args.slide,
                slot=args.slot,
                image_path=args.image,
                fit=args.fit,
                position=args.position,
            )
            out_payload = {"ok": True, "action": "fill", "slot": result}
            if args.recompile:
                pptx_path = recompile_pptx(deck_dir, html_path, Path(args.out) if args.out else None)
                out_payload["pptx_path"] = str(pptx_path)
            if args.json:
                print(json.dumps(out_payload, ensure_ascii=False, indent=2))
            else:
                print(
                    f"Filled slide {args.slide} slot {args.slot} -> {result['src']} "
                    f"(fit={result['fit']}, position={result['position']})"
                )
                if "pptx_path" in out_payload:
                    print(f"Recompiled PPTX: {out_payload['pptx_path']}")
            return 0

        if args.fit or args.position:
            if not args.slide or not args.slot:
                raise SlotError("Updating fit/position requires --slide <N> and --slot <M>.", 400)
            result = update_slot_style(
                html_path,
                slide=args.slide,
                slot=args.slot,
                fit=args.fit,
                position=args.position,
            )
            out_payload = {"ok": True, "action": "style", "slot": result}
            if args.recompile:
                pptx_path = recompile_pptx(deck_dir, html_path, Path(args.out) if args.out else None)
                out_payload["pptx_path"] = str(pptx_path)
            if args.json:
                print(json.dumps(out_payload, ensure_ascii=False, indent=2))
            else:
                print(f"Updated slide {args.slide} slot {args.slot} (fit={result['fit']}, position={result['position']})")
                if "pptx_path" in out_payload:
                    print(f"Recompiled PPTX: {out_payload['pptx_path']}")
            return 0

        parser.print_help()
        return 1
    except SlotError as exc:
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
