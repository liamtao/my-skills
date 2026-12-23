#!/usr/bin/env python3
"""Delete or permute physical pages of one deck layer. Publish the index last."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import sys
from uuid import uuid4

import deck_shell
from _slide_transaction import candidate, interruptible, locked, publish, safe
from _deck_contract import _LocatedParser, _page_text, PAGE_FORMAT, project_fragment


class InvalidScope(ValueError):
    pass


def _scope(action, slides, order, existing):
    raw, other = (slides, order) if action == "delete" else (order, slides)
    if not raw or other is not None:
        raise InvalidScope("Use only --slides for delete or --order for reorder, with at least one page")
    tokens = [tok.strip() for item in raw for tok in str(item).split(",")]
    if not all(re.fullmatch(r"[0-9]+", t) and len(t) <= 10 for t in tokens):
        raise InvalidScope("Expected comma- or space-separated positive page numbers")
    numbers = [int(t) for t in tokens]
    selected = set(numbers)
    if len(selected) != len(numbers) or not selected <= set(existing) or min(selected) < 1:
        raise InvalidScope(f"Pages must be distinct and in {existing}")
    if action == "reorder" and sorted(numbers) != existing:
        raise InvalidScope(f"Expected a complete permutation of {existing}")
    keep = numbers if action == "reorder" else [n for n in existing if n not in selected]
    if not keep:
        raise InvalidScope("Keep at least one page")
    return keep


# Respect strings/comments and leave numbers in CSS values alone.
_SELECTOR = re.compile(
    r"""/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|"""
    r"""\[\s*data-slide\s*=\s*["']?(-1|\d+)["']?\s*\]""", re.I | re.S)
_COUNTER = re.compile(r"\s*(\d+)(?:\s*/\s*(\d+))?\s*")
_LINK = re.compile(r"(?:#(?:slide[-_]?|s)?|(?:\./)?(?:index\.html)?\?slide=)(\d+)(?=$|[&#])", re.I)
_ATTR = re.compile(r"""([^\s=/>]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())


def _remap_css(css, mapping, receipt):
    def replace(m):
        if not m[1]:
            return m[0]
        target = mapping.get(int(m[1]))
        if target is None:
            receipt["orphaned_rules"] += 1
        return m[0][:m.start(1)-m.start()] + str(target or -1) + m[0][m.end(1)-m.start():]
    return _SELECTOR.sub(replace, css)


class _Bindings(_LocatedParser):
    """Locate edits in markup without reserializing SVG, literal text, or HTML entities."""

    def __init__(self, markup):
        super().__init__(markup)
        self.stack, self.counters, self.links = [], [], []
        self.legacy, self.unknown = {}, []
        self.ids = set()
        self.feed(markup)
        self.close()

    def handle_starttag(self, tag, attrs):
        attr = dict(reversed(attrs))
        if attr.get("id"):
            self.ids.add(attr["id"])
        for match in _ATTR.finditer(self.get_starttag_text()):
            name = match[1].lower()
            value = match[match.lastindex]
            start = self._offset() + match.start(match.lastindex)
            if name == "href" and tag in ("a", "area"):
                link = _LINK.match(value)
                if link:
                    self.links.append((start + link.start(1), link[1], value))
            elif name in ("data-slide-target", "data-target-slide", "data-goto-slide") and value.isdecimal():
                self.links.append((start, value, ""))
        if tag not in _VOID:
            self.stack.append((tag, attr))
            if attr.get("data-role") == "page-num":
                self.counters.append(attr)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.stack.pop()

    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.stack and self.stack[-1][0] in ("script", "style"):
            return
        for _, attr in self.stack:
            classes = set((attr.get("class") or "").split())
            if attr.get("data-role") == "page-num" or classes & {"page-num", "page-number", "slide-counter"}:
                self.legacy.setdefault(id(attr), (attr, []))[1].append((self._offset(), data))
                return
        if (match := _COUNTER.fullmatch(data)) and match[2]:
            attr = self.stack[-1][1] if self.stack else {}
            self.unknown.append((attr, match))

    def remap(self, mapping, pos, count, ids, v2, numbers):
        changes = []

        def change(start, old, new):
            changes.append((start, start+len(old), str(new).zfill(len(old) if old.startswith("0") else 1)))

        for start, old, href in self.links:
            if href.startswith("#") and href[1:] in ids:
                continue
            if int(old) not in mapping:
                raise ValueError(f"Link to removed or unknown page {old} on new page {pos}")
            change(start, old, mapping[int(old)])
        for attr, match in self.unknown:
            if int(match[2]) == count:
                numbers["unbound"].append(dict(slide=pos, oid=attr.get("data-oid"), text=match[0].strip()))
        for attr, pieces in self.legacy.values():
            if v2 and attr.get("data-role") == "page-num":
                continue
            # Preserve inline formatting such as <b>02</b> / <i>08</i>.
            # Never rewrite isolated numbers inside a more complex label.
            value = "".join(data for _, data in pieces)
            m = _COUNTER.fullmatch(value)
            locations = {}
            if m:
                cursor = 0
                for start, data in pieces:
                    for group in (1, 2):
                        if m[group] and cursor <= m.start(group) and m.end(group) <= cursor + len(data):
                            locations[group] = start + m.start(group) - cursor
                    cursor += len(data)
            if not m or 1 not in locations or (m[2] and 2 not in locations):
                numbers["unbound"].append(dict(slide=pos, oid=attr.get("data-oid"), text=value.strip()))
                continue
            change(locations[1], m[1], pos)
            if m[2]:
                change(locations[2], m[2], len(mapping))
            numbers["projected"] += 1
        text = self.markup
        for start, end, value in sorted(changes, reverse=True):
            text = text[:start]+value+text[end:]
        if v2:
            for attr in self.counters:
                _check_format(attr.get("data-format", PAGE_FORMAT), pos, len(mapping))
            text = project_fragment(text, "", pos, len(mapping))
            numbers["projected"] += len(self.counters)
        return text


def _check_format(fmt, pos, total):
    if _page_text(fmt, pos, total) == _page_text(fmt, pos+1, total):
        raise ValueError("Page format must bind {n}")


# Preserve heading titles, preamble, empty sections and fenced Markdown verbatim.
_HEADING = re.compile(
    r"^ {0,3}#{1,6}\s+(?:(?:slide|page)\s*#?\s*|[ps]\s*|第\s*(?=\d+\s*[页頁张張]))(\d+)"
    r"(?:\s*[页頁张張])?(?=$|[\s:：\-–—|.、）】\]\(（/])", re.I)


def _notes(raw, mapping, count):
    preamble, sections, fence = [], {}, ""
    current = preamble
    for line in raw.splitlines(keepends=True):
        if marker := re.match(r"^ {0,3}(`{3,}|~{3,})", line):
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence):
                fence = ""
        elif not fence and (m := _HEADING.match(line)):
            old = int(m[1])
            if old not in range(1, count+1):
                raise ValueError(f"Notes refer to unknown page {old}")
            current = sections.setdefault(old, [])
            if old in mapping:
                number = str(mapping[old]).zfill(len(m[1]) if m[1].startswith("0") else 1)
                line = line[:m.start(1)] + number + line[m.end(1):]
        current.append(line)
    if raw.strip() and not sections:
        raise ValueError("Unbound speaker notes: use ## Slide N headings")
    parts = ["".join(preamble)]
    for old in mapping:
        if old in sections:
            if parts[-1] and not parts[-1].endswith(("\n", "\r")):
                parts.append("\n")
            parts.append("".join(sections[old]))
    return "".join(parts)


def _slides(root, folder, order, sources, stage):
    theme_path = safe(root, "web/theme.json")
    notes = safe(root, "notes/speaker-notes.md")
    index = safe(root, "web/index.html")
    theme = json.loads(theme_path.read_text(encoding="utf-8")) if theme_path.is_file() else {}
    v2 = theme.get("contract") == 2
    mapping = {old: pos for pos, old in enumerate(order, 1)}
    parsed = {n: _Bindings(sources[n-1][1]["html"]) for n in order}
    anchors = set().union(*(p.ids for p in parsed.values()))
    numbers = {"projected": 0, "unbound": []}
    receipt = dict(page_numbers=numbers, orphaned_rules=0, slide_files=[])
    changes = {path: None for path, _ in sources}
    src = stage / "slides"
    src.mkdir()
    for old, pos in mapping.items():
        obj = dict(sources[old-1][1], slide_number=pos)
        if obj.pop("_reserved_class", False) and v2:
            raise ValueError("Reserved oil- class on slide source")
        obj["html"] = parsed[old].remap(mapping, pos, len(sources), anchors, v2, numbers)
        if obj.get("css"):
            obj["css"] = _remap_css(obj["css"], mapping, receipt)
        enabled = obj.get("chrome", True)
        page = theme.get("chrome", {}).get("page") if v2 else None
        if page and (enabled is True or isinstance(enabled, list) and "page" in enabled):
            _check_format(page.get("format", PAGE_FORMAT), pos, len(order))
            numbers["projected"] += 1
        elif (not v2 and theme.get("header") and theme["header"].get("show_page_num", True)
              and obj.get("include_header", True) and "<header" not in obj["html"].lower()):
            numbers["projected"] += 1
        target = src / f"s{pos:02}.html"
        # Keep custom fragment metadata alongside the shell's standard keys.
        metadata = {key: value for key, value in obj.items() if key not in ("html", "css")}
        serialized = deck_shell.serialize_slide_fragment_html({"html": obj["html"], "css": obj.get("css")})
        target.write_text(f"<!-- slide: {json.dumps(metadata, ensure_ascii=False)} -->\n" + serialized,
                          encoding="utf-8")
        changes[folder / target.name] = target
        receipt["slide_files"].append(f"web/slides/{target.name}")
    if theme.get("global_css"):
        css = _remap_css(theme["global_css"], mapping, receipt)
        if css != theme["global_css"]:
            theme["global_css"] = css
            changes[theme_path] = stage / "theme.json"
            changes[theme_path].write_text(json.dumps(theme, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    if notes.is_file():
        changes[notes] = stage / notes.name
        changes[notes].write_bytes(_notes(notes.read_bytes().decode("utf-8"), mapping, len(sources)).encode())
    changes[index] = stage / "index.html"
    summary = deck_shell.assemble_from_slides_dir(
        src, changes[index], theme_path=changes.get(theme_path, theme_path) if theme_path.exists() else None)
    if not summary.get("ok") or summary["slide_count"] != len(order):
        raise ValueError("Incomplete candidate deck")
    publish(stage, changes)
    return dict(receipt, canvas=summary["canvas"], effective_tokens=summary["effective_tokens"],
                warnings=summary["warnings"], notes_updated=notes in changes)


def _drafts(root, folder, order, sources, stage):
    from prepare_plate import stitch_grid
    changes = {p: None for p in sources.values()}
    archive = safe(root, "assets/reference/_archive") / uuid4().hex
    archived, paths = [], []
    for n, path in sources.items():
        if n not in order:
            dest = archive / path.name
            changes[dest] = stage / f"deleted-{n}.png"
            shutil.copy2(path, changes[dest])
            archived.append(dest.relative_to(root).as_posix())
    for i, old in enumerate(order, 1):
        dest = folder / f"s{i}.png"
        changes[dest] = stage / dest.name
        shutil.copyfile(sources[old], changes[dest])
        paths.append(changes[dest])
    sheets = {folder / "deck-2x2.png": 2}
    for path in folder.iterdir():
        if match := re.fullmatch(r"deck-(\d+)[x×]\d+\.png", path.name, re.I):
            sheets[path] = min(max(int(match[1]), 1), len(order)+1)
    for sheet, cols in sheets.items():
        changes[sheet] = stage / sheet.name
        stitch_grid(paths, changes[sheet], cols=cols)
    publish(stage, changes)
    return dict(archived=archived, overview_refreshed=True,
                slides=[f"assets/reference/{p.name}" for p in paths])


def manage(deck, layer, action, slides=None, order=None):
    root = Path(deck).resolve(strict=True)
    with locked(root):
        folder = safe(root, "web/slides" if layer == "slides" else "assets/reference")
        if not folder.is_dir():
            raise InvalidScope(f"No {layer} pages in {folder}")
        files = list(folder.iterdir())
        if any(p.is_symlink() for p in files):
            raise ValueError("Refusing symlinked slide sources")
        if layer == "slides":
            sources = deck_shell.load_slide_sources(folder)
            candidates = [p for p in files if p.is_file() and not p.name.startswith(".")
                          and p.name.lower() != "index.html" and p.suffix.lower() in (".html", ".htm", ".json")]
            if len(sources) != len(candidates):
                raise InvalidScope("Resolve duplicate slide aliases before changing order")
            existing = list(range(1, len(sources)+1))
            change = _slides
        else:
            sources = {}
            for path in files:
                if m := re.fullmatch(r"s(\d+)\.png", path.name, re.I):
                    n = int(m[1])
                    if n <= 0 or n in sources or not path.is_file():
                        raise InvalidScope(f"Invalid draft page: {path.name}")
                    sources[n] = path
            existing = sorted(sources)
            change = _drafts
        keep = _scope(action, slides, order, existing)
        with candidate(root) as stage:
            result = change(root, folder, keep, sources, stage)
        return dict(ok=True, layer=layer, action=action, order=keep, remaining_count=len(keep),
                    deleted=sorted(set(existing)-set(keep)), **result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deck", type=Path, required=True)
    parser.add_argument("--layer", choices=["slides", "draft"], required=True)
    parser.add_argument("--action", choices=["delete", "reorder"], required=True)
    parser.add_argument("--slides", nargs="*", action="append", help="1-based pages to delete")
    parser.add_argument("--order", nargs="*", action="append", help="Complete 1-based permutation")
    parser.add_argument("--json", action="store_true")
    argv = [f" {value}" if re.match(r"^-\d+,", value) else value for value in sys.argv[1:]]
    args = parser.parse_args(argv)
    try:
        if any(group and len(group) != 1 for group in (args.slides, args.order)):
            raise InvalidScope("Specify a single --slides or --order list")
        with interruptible():
            result = manage(args.deck, args.layer, args.action, args.slides and args.slides[0],
                            args.order and args.order[0])
    except Exception as exc:
        result = dict(ok=False, code="INVALID_SCOPE" if isinstance(exc, InvalidScope) else "CHANGE_FAILED",
                      error=str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2),
          file=sys.stdout if args.json or result["ok"] else sys.stderr)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
