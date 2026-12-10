#!/usr/bin/env python3
"""Export approved Stage-1 slide images as numbered canvas-resolution PNGs and a zip archive."""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image

CANVAS_SIZES: dict[str, tuple[int, int]] = {
    "16:9": (1920, 1080),
    "3:4": (1080, 1440),
    "9:16": (1080, 1920),
    "1:1": (1440, 1440),
}

SLIDE_FILENAME_RE = re.compile(r"^s(\d+)\.(?:png|jpe?g|webp)$", re.IGNORECASE)
NUMBERED_PNG_RE = re.compile(r"^\d{2,}\.png$", re.IGNORECASE)
RATIO_TOLERANCE = 0.01


def normalize_ratio(raw: str | None) -> str:
    s = (raw or "").strip().lower().replace("：", ":").replace("×", "x")
    if s in ("3:4", "3x4", "1080x1440", "portrait"):
        return "3:4"
    if s in ("9:16", "9x16", "1080x1920", "vertical"):
        return "9:16"
    if s in ("1:1", "1x1", "1440x1440", "square"):
        return "1:1"
    if s in ("16:9", "16x9", "1920x1080", "landscape"):
        return "16:9"
    raise ValueError(f"Unsupported canvas ratio: {raw!r} (expected 16:9, 3:4, 9:16, or 1:1)")


def _infer_ratio_from_size(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return "16:9"
    actual = width / float(height)
    best_ratio = "16:9"
    best_err = float("inf")
    for key, (cw, ch) in CANVAS_SIZES.items():
        expected = cw / float(ch)
        err = abs(actual - expected) / expected
        if err < best_err:
            best_err = err
            best_ratio = key
    return best_ratio


def _detect_deck_ratio(deck_dir: Path | None, first_image: Path | None) -> str:
    if deck_dir is not None:
        meta_path = deck_dir / "meta.json"
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(meta, dict):
                    raw = meta.get("aspect_ratio") or meta.get("ratio")
                    if isinstance(raw, str) and raw.strip():
                        return normalize_ratio(raw)
            except Exception:
                pass
        html_path = deck_dir / "web" / "index.html"
        if html_path.is_file():
            try:
                head = html_path.read_text(encoding="utf-8", errors="ignore")[:16384]
                m = re.search(r'\bdata-ratio=["\']([^"\']+)["\']', head, re.IGNORECASE)
                if m:
                    return normalize_ratio(m.group(1))
            except Exception:
                pass
    if first_image is not None and first_image.is_file():
        try:
            with Image.open(first_image) as im:
                return _infer_ratio_from_size(*im.size)
        except Exception:
            pass
    return "16:9"


def _collect_slide_images(
    deck_dir: Path | None,
    ref_dir: Path | None,
    inputs: list[Path] | None,
) -> list[Path]:
    if inputs:
        for p in inputs:
            if not p.is_file():
                raise FileNotFoundError(f"Slide image not found: {p}")
        return list(inputs)

    search_dirs: list[Path] = []
    if ref_dir is not None:
        search_dirs.append(ref_dir)
    if deck_dir is not None:
        search_dirs.append(deck_dir / "assets" / "reference")
        search_dirs.append(deck_dir)

    for cand_dir in search_dirs:
        if not cand_dir.is_dir():
            continue
        matched: list[tuple[int, str, Path]] = []
        for entry in cand_dir.iterdir():
            if not entry.is_file():
                continue
            m = SLIDE_FILENAME_RE.match(entry.name)
            if m:
                matched.append((int(m.group(1)), entry.name, entry))
        if matched:
            matched.sort(key=lambda t: (t[0], t[1]))
            return [t[2] for t in matched]

    target_desc = str(ref_dir or deck_dir or ".")
    raise FileNotFoundError(f"No Stage-1 slide images (s1.png .. sN.png) found under {target_desc}")


def export_deck_images(
    deck_dir: Path | str | None = None,
    *,
    ref_dir: Path | str | None = None,
    inputs: list[Path | str] | None = None,
    ratio: str | None = None,
    out_dir: Path | str | None = None,
    out_zip: Path | str | None = None,
    tolerance: float = RATIO_TOLERANCE,
) -> dict[str, Any]:
    """Export approved Stage-1 slides to dist/images/01.png..NN.png and dist/images.zip at canvas size."""
    resolved_deck = Path(deck_dir).resolve() if deck_dir is not None else None
    resolved_ref = Path(ref_dir).resolve() if ref_dir is not None else None
    resolved_inputs = [Path(p).resolve() for p in inputs] if inputs else None

    if resolved_deck is None and resolved_ref is not None:
        if resolved_ref.name == "reference" and resolved_ref.parent.name == "assets":
            resolved_deck = resolved_ref.parent.parent
        else:
            resolved_deck = resolved_ref.parent
    if resolved_deck is None:
        resolved_deck = Path.cwd().resolve()

    slides = _collect_slide_images(resolved_deck, resolved_ref, resolved_inputs)
    norm_ratio = normalize_ratio(ratio) if (ratio and ratio.strip()) else _detect_deck_ratio(resolved_deck, slides[0])
    canvas_w, canvas_h = CANVAS_SIZES[norm_ratio]
    expected_aspect = canvas_w / float(canvas_h)

    target_dir = Path(out_dir).resolve() if out_dir is not None else (resolved_deck / "dist" / "images")
    target_zip = Path(out_zip).resolve() if out_zip is not None else (resolved_deck / "dist" / "images.zip")

    # Validate all images first before writing outputs
    inspected: list[tuple[Path, int, int]] = []
    for src in slides:
        with Image.open(src) as im:
            w, h = im.size
        if w <= 0 or h <= 0:
            raise ValueError(f"Invalid image dimensions for {src}: {w}x{h}")
        actual_aspect = w / float(h)
        rel_err = abs(actual_aspect - expected_aspect) / expected_aspect
        if rel_err > tolerance:
            raise ValueError(
                f"{src.name} aspect ratio {w}x{h} ({actual_aspect:.4f}) does not match deck ratio "
                f"{norm_ratio} ({canvas_w}x{canvas_h}, {expected_aspect:.4f}; diff {rel_err * 100:.2f}% > {tolerance * 100:.1f}%)"
            )
        inspected.append((src, w, h))

    target_dir.mkdir(parents=True, exist_ok=True)
    target_zip.parent.mkdir(parents=True, exist_ok=True)

    # Remove stale numbered PNGs from prior exports
    for existing in target_dir.iterdir():
        if existing.is_file() and NUMBERED_PNG_RE.match(existing.name):
            existing.unlink()

    warnings: list[str] = []
    exported: list[dict[str, Any]] = []
    written_paths: list[tuple[str, Path]] = []

    for idx, (src, w, h) in enumerate(inspected, start=1):
        out_name = f"{idx:02d}.png"
        out_path = target_dir / out_name
        upscaled = False
        resized = False
        with Image.open(src) as raw:
            im = raw.convert("RGBA") if raw.mode in ("RGBA", "LA") else raw.convert("RGB")
            if w < canvas_w or h < canvas_h:
                upscaled = True
                resized = True
                warn_msg = (
                    f"{src.name}: source size {w}x{h} is below {norm_ratio} canvas size "
                    f"{canvas_w}x{canvas_h}; upscaling with Lanczos."
                )
                warnings.append(warn_msg)
                print(f"[export_images] warning: {warn_msg}", file=sys.stderr)
                im = im.resize((canvas_w, canvas_h), Image.Resampling.LANCZOS)
            elif (w, h) != (canvas_w, canvas_h):
                resized = True
                im = im.resize((canvas_w, canvas_h), Image.Resampling.LANCZOS)
            im.save(out_path, format="PNG", optimize=True)

        written_paths.append((out_name, out_path))
        exported.append(
            {
                "slide": idx,
                "name": out_name,
                "source": str(src),
                "path": str(out_path),
                "source_size": [w, h],
                "size": [canvas_w, canvas_h],
                "upscaled": upscaled,
                "resized": resized,
            }
        )

    with zipfile.ZipFile(target_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, file_path in written_paths:
            zf.write(file_path, arcname=arcname)

    return {
        "ok": True,
        "ratio": norm_ratio,
        "canvas": {"width": canvas_w, "height": canvas_h},
        "count": len(exported),
        "out_dir": str(target_dir),
        "zip": str(target_zip),
        "images": exported,
        "warnings": warnings,
    }


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            try:
                if not stream.isatty() and hasattr(stream, "reconfigure"):
                    stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Export Stage-1 slide images to dist/images/01..NN.png at canvas size and dist/images.zip."
    )
    parser.add_argument("deck_pos", nargs="?", default=None, help="Deck folder path (optional positional)")
    parser.add_argument("--deck", "--deck-dir", dest="deck_dir", default=None, help="Deck folder path")
    parser.add_argument("--ref-dir", default=None, help="Override reference images directory")
    parser.add_argument("--inputs", nargs="+", default=None, help="Explicit slide image paths in order")
    parser.add_argument("--ratio", default=None, help="Canvas ratio: 16:9, 3:4, 9:16, or 1:1")
    parser.add_argument("--out-dir", default=None, help="Output directory for numbered PNGs (default: <deck>/dist/images)")
    parser.add_argument("--out-zip", default=None, help="Output zip path (default: <deck>/dist/images.zip)")
    parser.add_argument("--json", action="store_true", help="Print JSON summary")
    args = parser.parse_args(argv)

    deck_arg = args.deck_dir or args.deck_pos
    try:
        res = export_deck_images(
            deck_dir=deck_arg,
            ref_dir=args.ref_dir,
            inputs=args.inputs,
            ratio=args.ratio,
            out_dir=args.out_dir,
            out_zip=args.out_zip,
        )
    except Exception as exc:
        err_payload = {"ok": False, "error": str(exc)}
        if args.json:
            print(json.dumps(err_payload, ensure_ascii=False))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(res, ensure_ascii=False, indent=None if args.json else 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
