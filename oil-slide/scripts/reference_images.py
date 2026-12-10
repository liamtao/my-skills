"""Reference filename rules shared by layout measurement and HTML verification."""
from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

_IMAGE_EXTENSION = r"\.(?:png|jpe?g|webp)"
_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
_CANONICAL_STEM = re.compile(r"s[0-9]+", re.IGNORECASE)
_NUMBERED_STEM = re.compile(
    r"(?:(?:s|slide)[_-]?)?([0-9]+)(?:[._-].+)?", re.IGNORECASE
)
_OVERVIEW_STEM = re.compile(
    r"(?:^|[._-])(?:overview[^._-]*|contact[._-]?sheet|grid|sheet|[0-9]+[x×][0-9]+)(?=$|[._-])",
    re.IGNORECASE,
)
_AUXILIARY_STEM = re.compile(
    r"(?:^|[._-])(?:brand|swatch|compare|preview|full|bg-plate|style-ref)(?=$|[._-])|[._-]ref$",
    re.IGNORECASE,
)
_REFERENCE_PATH = re.compile(
    rf"assets/reference/([^/\s\"'()<>,;?#]+{_IMAGE_EXTENSION})(?=$|[\s\"'()<>,;?#])",
    re.IGNORECASE,
)


def _is_slide_image(path: Path) -> bool:
    return (
        path.suffix.lower() in _IMAGE_EXTENSIONS
        and not _OVERVIEW_STEM.search(path.stem)
        and not _AUXILIARY_STEM.search(path.stem)
    )


def _slide_number(path: Path) -> int | None:
    match = _NUMBERED_STEM.fullmatch(path.stem)
    if match:
        return int(match[1])
    return None


def numbered_reference_images(
    paths: Iterable[Path], *, allow_unnumbered: bool = False
) -> dict[int, Path]:
    """Pair one image per page; a canonical sN file takes precedence over aliases."""
    by_number: dict[int, Path] = {}
    unnumbered: list[Path] = []
    for path in paths:
        if not path.is_file() or not _is_slide_image(path):
            continue
        number = _slide_number(path)
        if number is None:
            if allow_unnumbered:
                unnumbered.append(path)
        elif number > 0:
            previous = by_number.get(number)
            if previous is None or _CANONICAL_STEM.fullmatch(path.stem):
                by_number[number] = path

    available = (number for number in range(1, len(by_number) + len(unnumbered) + 1) if number not in by_number)
    for path in unnumbered:
        by_number[next(available)] = path
    return dict(sorted(by_number.items()))


def discover_reference_images(ref_dir: Path) -> dict[int, Path]:
    """Discover numbered per-slide files without filling missing page numbers."""
    return numbered_reference_images(sorted(ref_dir.iterdir())) if ref_dir.is_dir() else {}


def find_baked_reference_embeds(text: str) -> list[str]:
    """Find embedded full slide drafts and overview mosaics, allowing clean plates."""
    hits: set[str] = set()
    for match in _REFERENCE_PATH.finditer(text or ""):
        path = Path(match[1])
        if _OVERVIEW_STEM.search(path.stem) or (_is_slide_image(path) and (_slide_number(path) or 0) > 0):
            hits.add(match[0])
    return sorted(hits)
