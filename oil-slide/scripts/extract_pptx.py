#!/usr/bin/env python3
"""Extract text, tables, speaker notes, and embedded images from an existing .pptx deck.

Enables redesigning/overhauling an existing PowerPoint presentation while preserving
all original copy, data tables, speaker notes, and usable embedded images.

Usage:
    python3 scripts/extract_pptx.py <input.pptx> [--out-dir assets/media/pptx-import] [--json]
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
from pathlib import Path
from typing import Any


_DIRECT_IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "gif", "svg"}
_RASTER_CONVERT_EXTS = {"bmp", "tif", "tiff", "dib", "ico", "ppm", "pgm", "pbm"}


def _iter_shapes_recursive(shapes: Any):
    """Yield shapes in reading order, descending into grouped shapes."""
    for shape in shapes:
        yield shape
        if getattr(shape, "shape_type", None) == 6:  # MSO_SHAPE_TYPE.GROUP
            sub_shapes = getattr(shape, "shapes", None)
            if sub_shapes is not None:
                yield from _iter_shapes_recursive(sub_shapes)


def _normalize_image_bytes(blob: bytes, raw_ext: str) -> tuple[bytes, str, list[int] | None, str | None]:
    """Return (out_bytes, ext, [w, h] | None, warning | None). Converts uncommon raster formats to PNG."""
    ext = (raw_ext or "").lower().lstrip(".")
    if ext == "jpeg":
        ext = "jpg"

    if ext == "svg":
        return blob, "svg", None, None

    size_px: list[int] | None = None
    try:
        from PIL import Image

        with Image.open(io.BytesIO(blob)) as im:
            size_px = [int(im.width), int(im.height)]
            if ext in _DIRECT_IMAGE_EXTS:
                return blob, ext, size_px, None
            if ext in _RASTER_CONVERT_EXTS or not ext:
                buf = io.BytesIO()
                out_im = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
                out_im.save(buf, format="PNG")
                return buf.getvalue(), "png", size_px, f"converted .{ext or 'bin'} to .png"
            # Try converting any other Pillow-readable raster format to PNG
            buf = io.BytesIO()
            out_im = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
            out_im.save(buf, format="PNG")
            return buf.getvalue(), "png", size_px, f"converted .{ext} to .png"
    except Exception as exc:
        if ext in _DIRECT_IMAGE_EXTS:
            return blob, ext, size_px, f"dimension probe skipped: {exc}"
        return blob, ext or "bin", None, f"unsupported vector/raster image format (.{ext or 'bin'}): {exc}"


def _extract_shape_image(shape: Any) -> tuple[bytes, str] | None:
    """Safely extract embedded image blob + extension from a picture or picture placeholder shape."""
    shape_type = getattr(shape, "shape_type", None)
    # 13 = MSO_SHAPE_TYPE.PICTURE, 14 = PLACEHOLDER (may contain picture)
    if shape_type not in (13, 14):
        return None
    try:
        image = shape.image
    except Exception:
        return None
    if image is None:
        return None
    try:
        blob = image.blob
        ext = str(getattr(image, "ext", "") or "").lower().lstrip(".")
    except Exception:
        return None
    if not blob:
        return None
    return blob, ext


def extract_pptx_package(
    pptx_path: Path,
    *,
    out_dir: Path | None = None,
    rel_prefix: str | None = None,
    write_manifest: bool = False,
) -> dict[str, Any]:
    """Extract per-slide titles, text, tables, speaker notes, and deduplicated embedded images.

    Parameters
    ----------
    pptx_path:
        Source `.pptx` file path.
    out_dir:
        Directory where extracted images (and optional manifest) are written.
        If None, images are skipped and only text/tables/notes are extracted.
    rel_prefix:
        Optional relative path prefix reported in JSON/text output (e.g. 'assets/media/pptx-deck').
        Defaults to `out_dir.as_posix()` when `out_dir` is provided.
    write_manifest:
        When True and `out_dir` is provided, writes `extracted-slides.json` into `out_dir`.
    """
    from pptx import Presentation

    src = Path(pptx_path).resolve()
    prs = Presentation(str(src))
    slide_w_emu = int(getattr(prs, "slide_width", 0) or 0)
    slide_h_emu = int(getattr(prs, "slide_height", 0) or 0)

    if out_dir is not None:
        out_dir = Path(out_dir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
    prefix = (rel_prefix or (out_dir.as_posix() if out_dir is not None else "")).rstrip("/")

    seen_hashes: dict[str, dict[str, Any]] = {}
    unique_images: list[dict[str, Any]] = []
    slides_data: list[dict[str, Any]] = []
    warnings: list[str] = []
    total_image_refs = 0
    notes_count = 0

    for slide_idx, slide in enumerate(prs.slides, start=1):
        title_shape = getattr(slide.shapes, "title", None)
        title_text = ""
        texts: list[str] = []
        tables: list[list[list[str]]] = []
        images: list[dict[str, Any]] = []
        img_seq = 0

        for shape in _iter_shapes_recursive(slide.shapes):
            if getattr(shape, "has_text_frame", False) and shape.text_frame is not None:
                paras = [(p.text or "").strip() for p in shape.text_frame.paragraphs]
                paras = [t for t in paras if t]
                if paras:
                    if title_shape is not None and shape == title_shape and not title_text:
                        title_text = " ".join(paras)
                    else:
                        texts.extend(paras)

            if getattr(shape, "has_table", False) and shape.table is not None:
                rows_out: list[list[str]] = []
                for row in shape.table.rows:
                    cells = [(cell.text or "").strip().replace("\n", " ") for cell in row.cells]
                    if any(cells):
                        rows_out.append(cells)
                if rows_out:
                    tables.append(rows_out)

            if out_dir is not None:
                img_payload = _extract_shape_image(shape)
                if img_payload is not None:
                    blob, raw_ext = img_payload
                    digest = hashlib.sha256(blob).hexdigest()
                    bbox_pct: list[float] | None = None
                    try:
                        if slide_w_emu > 0 and slide_h_emu > 0:
                            bbox_pct = [
                                round(float(shape.left) / slide_w_emu * 100.0, 1),
                                round(float(shape.top) / slide_h_emu * 100.0, 1),
                                round(float(shape.width) / slide_w_emu * 100.0, 1),
                                round(float(shape.height) / slide_h_emu * 100.0, 1),
                            ]
                    except Exception:
                        bbox_pct = None

                    if digest in seen_hashes:
                        cached = seen_hashes[digest]
                        entry: dict[str, Any] = {
                            "path": cached["path"],
                            "ext": cached["ext"],
                            "bytes": cached["bytes"],
                            "sha256": digest[:12],
                            "reused": True,
                        }
                        if cached.get("size_px"):
                            entry["size_px"] = list(cached["size_px"])
                        if bbox_pct is not None:
                            entry["bbox_pct"] = bbox_pct
                        images.append(entry)
                        total_image_refs += 1
                    else:
                        img_seq += 1
                        out_bytes, out_ext, size_px, warn = _normalize_image_bytes(blob, raw_ext)
                        if warn:
                            warnings.append(f"Slide {slide_idx} image {img_seq}: {warn}")
                        filename = f"slide{slide_idx:02d}_img{img_seq:02d}.{out_ext}"
                        target_path = out_dir / filename
                        target_path.write_bytes(out_bytes)
                        rel_path = f"{prefix}/{filename}" if prefix else filename
                        record: dict[str, Any] = {
                            "path": rel_path,
                            "ext": out_ext,
                            "bytes": len(out_bytes),
                            "sha256": digest[:12],
                            "reused": False,
                        }
                        if size_px:
                            record["size_px"] = size_px
                        if bbox_pct is not None:
                            record["bbox_pct"] = bbox_pct
                        seen_hashes[digest] = record
                        unique_images.append(
                            {
                                "path": rel_path,
                                "first_slide": slide_idx,
                                "ext": out_ext,
                                "bytes": len(out_bytes),
                                **({"size_px": size_px} if size_px else {}),
                            }
                        )
                        images.append(record)
                        total_image_refs += 1

        notes_text = ""
        try:
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                notes_text = (slide.notes_slide.notes_text_frame.text or "").strip()
        except Exception:
            notes_text = ""
        if notes_text:
            notes_count += 1

        slides_data.append(
            {
                "slide_number": slide_idx,
                "title": title_text,
                "texts": texts,
                "tables": tables,
                "images": images,
                "notes": notes_text,
            }
        )

    result: dict[str, Any] = {
        "ok": True,
        "source": src.name,
        "slide_count": len(slides_data),
        "image_ref_count": total_image_refs,
        "unique_image_count": len(unique_images),
        "notes_count": notes_count,
        "assets_dir": prefix if out_dir is not None else None,
        "extracted_images": unique_images,
        "slides": slides_data,
        "warnings": warnings,
    }

    if write_manifest and out_dir is not None:
        manifest_path = out_dir / "extracted-slides.json"
        manifest_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        result["manifest"] = f"{prefix}/extracted-slides.json" if prefix else str(manifest_path)

    return result


def format_pptx_markdown(package: dict[str, Any]) -> str:
    """Format an extracted PPTX package as a clean, agent-readable per-slide text summary."""
    blocks: list[str] = []
    for slide in package.get("slides") or []:
        idx = slide.get("slide_number", 0)
        lines: list[str] = [f"--- Slide {idx} ---"]
        title = (slide.get("title") or "").strip()
        if title:
            lines.append(f"[Title] {title}")
        for txt in slide.get("texts") or []:
            if txt:
                lines.append(txt)
        for tbl in slide.get("tables") or []:
            for row in tbl:
                lines.append(" | ".join(row))
        for img in slide.get("images") or []:
            dim = ""
            size_px = img.get("size_px")
            if isinstance(size_px, list) and len(size_px) == 2:
                dim = f" ({size_px[0]}x{size_px[1]})"
            reused = ", reused" if img.get("reused") else ""
            lines.append(f"[Image] {img['path']}{dim}{reused}")
        notes = (slide.get("notes") or "").strip()
        if notes:
            lines.append(f"[Notes] {notes}")
        if len(lines) > 1:
            blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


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
        description="Extract slide text, tables, speaker notes, and embedded images from a .pptx file."
    )
    parser.add_argument("input_pptx", type=Path, help="Path to source .pptx file")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Output directory for extracted images and extracted-slides.json (default: assets/media/pptx-<stem>)",
    )
    parser.add_argument(
        "--rel-prefix",
        type=str,
        default=None,
        help="Optional relative path prefix recorded in manifest/text (e.g. assets/media/pptx-deck)",
    )
    parser.add_argument("--markdown", type=Path, default=None, help="Optional path to write readable markdown summary")
    parser.add_argument("--json", action="store_true", help="Print structured JSON summary to stdout")
    args = parser.parse_args()

    if not args.input_pptx.is_file():
        print(f"Error: .pptx file not found: {args.input_pptx}", file=sys.stderr)
        return 2

    out_dir = args.out_dir or (Path("assets/media") / f"pptx-{args.input_pptx.stem}")
    rel_prefix = args.rel_prefix or out_dir.as_posix()

    res = extract_pptx_package(
        args.input_pptx,
        out_dir=out_dir,
        rel_prefix=rel_prefix,
        write_manifest=True,
    )
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(format_pptx_markdown(res), encoding="utf-8")
        res["markdown_path"] = args.markdown.as_posix()

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"extract_pptx: slides={res['slide_count']} unique_images={res['unique_image_count']} "
            f"notes={res['notes_count']} out={res['assets_dir']}"
        )
        for s in res["slides"]:
            print(
                f"  Slide {s['slide_number']:02d}: {s['title'] or '(no title)'} "
                f"({len(s['images'])} img, {'notes' if s['notes'] else 'no notes'})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
