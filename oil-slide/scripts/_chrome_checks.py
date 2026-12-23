"""Objective chrome checks using the verifier's active slide and clipped text lines."""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from _deck_contract import _page_text


# Evaluated inside the existing capture, before taking a screenshot. Never infer a
# physical page from data-slide (legacy decks can use non-sequential identifiers).
PROBE = r"""
const chromeSelector = '[data-oil-owned="chrome"],[data-role="logo"]';
const graphics = Array.from(rootNode.querySelectorAll(chromeSelector)).filter(el =>
    visible(el) && (el.matches('img,svg,canvas,[data-role="logo"]') ||
    el.querySelector('img,svg,canvas') || getComputedStyle(el).backgroundImage !== 'none' ||
    (!el.textContent.trim() && (parseCssRgba(getComputedStyle(el).backgroundColor)?.[3] || 0) > 0)));
const offsets = [], occlusions = [], images = [], legacy = [];
const rasters = [];
function measureRaster(img) {
    const src = img.currentSrc || img.getAttribute('src') || '';
    const nw = img.naturalWidth, nh = img.naturalHeight;
    if (!nw || !nh || /^data:image\/svg\+xml/i.test(src) || /\.svgz?(?:[?#]|$)/i.test(src)) return;
    const cs = getComputedStyle(img);
    const px = key => parseFloat(cs[key]) || 0;
    let w = px('width'), h = px('height');
    if (cs.boxSizing === 'border-box') {
        w -= px('paddingLeft') + px('paddingRight') + px('borderLeftWidth') + px('borderRightWidth');
        h -= px('paddingTop') + px('paddingBottom') + px('borderTopWidth') + px('borderBottomWidth');
    }
    if (w <= 0 || h <= 0) return;
    // Measure the painted bitmap, not letterboxing or the cropped viewport.
    if (cs.objectFit !== 'fill') {
        let ratio = Math.min(w/nw, h/nh);
        if (cs.objectFit === 'cover') ratio = Math.max(w/nw, h/nh);
        if (cs.objectFit === 'none') ratio = 1;
        if (cs.objectFit === 'scale-down') ratio = Math.min(1, ratio);
        w = ratio*nw;
        h = ratio*nh;
    }
    // Keep content transforms, exclude the player's fit-to-window transform.
    // A rotation changes the bounding rectangle without enlarging the pixels.
    let matrix = new DOMMatrix();
    for (let node = img; node && node !== rootNode; node = node.parentElement) {
        const style = getComputedStyle(node);
        if (style.transform !== 'none') matrix = new DOMMatrix(style.transform).multiply(matrix);
        if (style.scale !== 'none') {
            const [x, y = x] = style.scale.split(/\s+/).map(Number);
            matrix = new DOMMatrix().scale(x, y).multiply(matrix);
        }
        matrix = matrix.scale(parseFloat(style.zoom) || 1);
    }
    w *= Math.hypot(matrix.a, matrix.b);
    h *= Math.hypot(matrix.c, matrix.d);
    const scale = Math.max(w/nw, h/nh);
    if (scale <= 1.05 + 1e-7) return;
    const file = src.split(/[?#]/)[0].split('/').pop();
    const logo = !!img.closest('[data-role="logo"],[data-oil-owned="chrome"],.logo,.brand-logo,.slide-logo') ||
        /(?:^|[-_. ])logo(?:$|[-_. ])/i.test(file) || /\blogo\b/i.test(img.alt);
    rasters.push({oid:img.dataset.oid || null, logo, scale, natural:[nw, nh], rendered:[w, h],
        src:src.startsWith('data:') ? src.split(',')[0] : (img.getAttribute('src') || src).slice(0,512)});
}
const knownSelector = '.page-num,.slide-counter,.page-number';
const bound = [];
const boundSelector = '[data-role="page-num"]';
for (const el of rootNode.querySelectorAll('*')) {
    if (!(el instanceof HTMLElement) || !visible(el)) continue;
    if (el instanceof HTMLImageElement) measureRaster(el);
    const rect = slideRect(el.getBoundingClientRect());
    const cy = (rect.y + rect.h/2) / rootNode.offsetHeight;
    const cx = (rect.x + rect.w/2) / rootNode.offsetWidth;
    // Reused large bleed illustrations can sit against either corner on purpose.
    // The height cap applies only to the unlabelled legacy logo heuristic.
    if (el.matches('img:not([data-role])') && !el.closest(chromeSelector) &&
        rect.h <= rootNode.offsetHeight*.25 && (cy <= .25 || cy >= .85))
        images.push({src:el.getAttribute('src'), rect});
    // Read one complete visible counter, even when its numerator and denominator
    // have their own typography. Never treat a child as a second counter.
    const binding = el.matches(boundSelector);
    const known = el.matches(knownSelector);
    const corner = (cy <= .16 || cy >= .84) && (cx <= .25 || cx >= .75 || cy >= .9);
    if (binding && !el.parentElement.closest(boundSelector)) {
        bound.push({text:el.innerText.trim(), rect, oid:el.dataset.oid || null, format:el.dataset.format});
    } else if (!el.closest('[data-role]') && !el.parentElement.closest(knownSelector) &&
               (known || (!el.children.length && corner && rect.h <= rootNode.offsetHeight*.075))) {
        const text = el.innerText.trim();
        if (known ? /^\d+(?:\s*\/\s*\d+)?$/.test(text) : /^\d+\s*\/\s*\d+$/.test(text))
            legacy.push({text, rect, oid:el.dataset.oid || null});
    }
    const parent = el.offsetParent;
    if (parent && parent !== rootNode && rootNode.contains(parent) && getComputedStyle(el).position === 'absolute') {
        const p = slideRect(parent.getBoundingClientRect());
        if ((parent.matches('.slide-header') || !p.w || !p.h) && (Math.abs(p.x) > .1 || Math.abs(p.y) > .1))
            offsets.push({oid:el.dataset.oid || null, parent:parent.dataset.oid || parent.className || parent.localName, rect:p});
    }
}
const counters = bound.length ? bound : legacy;
const pageNumRect = counters.length ? {text:counters[0].text, ...counters[0].rect} : null;

function checkCoverage(el, line) {
    if (!graphics.length || el.closest(chromeSelector + ',[data-media-slot]')) return;
    for (const graphic of graphics) {
        const g = graphic.getBoundingClientRect();
        const x = Math.max(g.left,line.left), y = Math.max(g.top,line.top);
        const w = Math.min(g.right,line.right)-x, h = Math.min(g.bottom,line.bottom)-y;
        const area = (line.right-line.left)*(line.bottom-line.top);
        if (w <= 0 || h <= 0 || w*h < .25*Math.min(g.width*g.height,area)) continue;
        const stack = document.elementsFromPoint(x+w/2,y+h/2);
        const front = stack.findIndex(node => graphic.contains(node));
        if (front < 0 || stack.indexOf(el) <= front) continue;
        occlusions.push({oid:el.dataset.oid || null, by:graphic.dataset.oid || graphic.dataset.role || graphic.localName,
            logo:graphic.dataset.role === 'logo', graphic:slideRect(g),
            line:slideRect(new DOMRect(line.left,line.top,line.right-line.left,line.bottom-line.top))});
        break;
    }
}
"""


def _load(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _digest(root, folder, src):
    try:
        url = urlsplit(src or "")
        if url.scheme or url.netloc or not url.path:
            return None
        path = (folder / unquote(url.path)).resolve()
        if path.is_relative_to(root) and path.is_file() and path.stat().st_size <= 32 * 1024**2:
            return sha256(path.read_bytes()).hexdigest()
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _ink(rect, cfg):
    try:
        x, y, w, h = cfg["alpha_bounds"]
        sw, sh = cfg["source_px"]
        return dict(x=rect["x"] + x * rect["w"] / sw, y=rect["y"] + y * rect["h"] / sh,
                    w=w * rect["w"] / sw, h=h * rect["h"] / sh)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return rect


def _matches(row, n, total):
    text = row["text"]
    fmt = row.get("format")
    if fmt is not None:
        try:
            # innerText collapses whitespace in the shell's nowrap counters, including decimal padding.
            def rendered(value):
                return re.sub(r"[ \t\r\n\f]+", " ", value.strip())
            return rendered(_page_text(fmt, n, total)) == rendered(text) != rendered(_page_text(fmt, n+1, total))
        except ValueError:
            return False
    match = re.fullmatch(r"(\d+)(?:\s*/\s*(\d+))?", text)
    return bool(match and int(match[1]) == n and (not match[2] or int(match[2]) == total))


def audit(html_path, out_dir, frames, total):
    folder = html_path.resolve().parent
    root = folder.parent if folder.name == "web" else folder
    skeleton = _load(out_dir / "layout-skeleton.json") or _load(root / "verify/layout-skeleton.json")
    summary = skeleton.get("deck_summary", skeleton)
    lock = summary.get("header_lock") if isinstance(summary, dict) else None
    if not isinstance(lock, dict):
        lock = {}
    theme = _load(folder / "theme.json")
    chrome = theme.get("chrome", {}) if theme.get("contract") == 2 else {}
    if not isinstance(chrome, dict):
        chrome = {}
    errors, groups, hashes = [], defaultdict(list), {}
    for frame in frames:
        n = frame["slide"]
        for offset in frame["offsets"]:
            errors.append(dict(code="NESTED_OFFSET", slide=n, **offset))
        for issue in frame["occlusions"]:
            if issue["logo"]:
                ink = _ink(issue["graphic"], chrome.get("logo", {}))
                line = issue["line"]
                if any(min(ink[a]+ink[b], line[a]+line[b]) <= max(ink[a], line[a])
                       for a, b in (("x", "w"), ("y", "h"))):
                    continue
            errors.append(dict(code="CHROME_TEXT_OCCLUSION", slide=n, **issue))
        for row in frame["counters"]:
            if not _matches(row, n, total):
                errors.append(dict(code="PAGE_NUMBER_MISMATCH", slide=n, actual=row["text"],
                                   expected=[n, total], oid=row["oid"]))
        role_counts = defaultdict(int)
        for row in frame["roles"]:
            role = row["role"] or "chrome"
            cfg = chrome.get("page" if role == "page-num" else role, {})
            if not isinstance(cfg, dict):
                cfg = {}
            box = row["rect"]
            if role == "logo":
                box = _ink(box, cfg)
                if lock.get("source") == "measured":
                    delta = {a: round(box[a] - lock[k], 3) for a, k in
                             (("x", "left_px"), ("y", "top_px"), ("h", "logo_height_px"))
                             if isinstance(lock.get(k), (int, float))}
                    if any(abs(v) > 24 for v in delta.values()):
                        errors.append(dict(code="REF_ANCHOR_DRIFT", slide=n, delta=delta))
            if cfg.get("anchor") == "right" or (not cfg.get("anchor") and row["rightAligned"]):
                box = dict(box, x=box["x"] + box["w"])
            role_counts[role] += 1
            groups["role", role, role_counts[role]].append((n, box))
        for item in frame["images"]:
            src = item["src"]
            if src not in hashes:
                hashes[src] = _digest(root, folder, src)
            if hashes[src]:
                groups["image", hashes[src], 0].append((n, item["rect"]))

    legacy_logos = {key for (kind, key, _), entries in groups.items()
                    if kind == "image" and len(entries) >= 3 and len({n for n, _ in entries}) == len(entries)}
    for frame in frames:
        for image in frame.get("rasters", []):
            logo = image["logo"] or hashes.get(image["src"]) in legacy_logos
            limit = 1.05 if logo else 1.25
            if image["scale"] > limit + 1e-7:
                errors.append(dict(code="IMAGE_UPSCALED", slide=frame["slide"], oid=image["oid"],
                                   src=image["src"], role="logo" if logo else "content", limit=limit,
                                   scale=round(image["scale"], 5), natural=image["natural"],
                                   rendered=[round(v, 3) for v in image["rendered"]]))

    for (kind, key, _), entries in groups.items():
        slides = sorted({n for n, _ in entries})
        if len(slides) < (3 if kind == "image" else 2):
            continue
        if kind == "image" and len(slides) != len(entries):
            continue  # Repeated decoration within a page has no unique anchor.
        spread = {}
        for axis in ("x", "y", "h"):
            values = [box[axis] for _, box in entries]
            spread[axis] = max(values) - min(values)
        if max(spread.values()) > 2:
            errors.append(dict(code="CHROME_DRIFT", slides=slides, spread=spread, **{kind: key}))
    return errors
