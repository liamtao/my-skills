"""Contract 2 fragment validation, physical page numbers and shared chrome."""
from __future__ import annotations

import html
from html.parser import HTMLParser
import math
import re
import sys
from string import Formatter
from typing import Any

from reference_images import find_baked_reference_embeds


CANVAS_RESET = """    .slide :where(h1, h2, h3, h4, h5, h6, p, figure, ul, ol, blockquote) {
      margin: 0;
    }

    .slide img {
      display: block;
    }"""

PAGE_FORMAT = "{n:02} / {N:02}"
_ROLES = {"logo": "logo", "tag": "tag", "page": "page-num", "source": "source"}


def _page_text(fmt: str, n: int, total: int) -> str:
    # Permit decimal padding, but no object traversal, nested fields or huge widths.
    if not isinstance(fmt, str):
        raise ValueError("Page format must be a string")
    for _, field, spec, conversion in Formatter().parse(fmt):
        if field is not None and (
            field not in ("n", "N") or conversion or not re.fullmatch(r"0?[0-9]{0,2}d?", spec)
        ):
            raise ValueError("Page format supports {n} and {N} with optional decimal padding, e.g. {n:02}")
    return fmt.format(n=n, N=total)


# Read identifier escapes before comparing names. Punctuation inside escaped
# identifiers, comments, strings and URLs is not selector syntax.
_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})(?:\r\n|[ \t\n\r\f])?|([^\n\r\f]))")
_CSS_TOKEN = re.compile(
    r"""/\*.*?(?:\*/|$)|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|url\((?:\\.|[^)\\])*\)"""
    + rf"|(?P<name>(?:[-\w\u0080-\U0010ffff]|{_CSS_ESCAPE.pattern})+)|(?P<symbol>\S)",
    re.DOTALL | re.IGNORECASE,
)


def _unescape_css(match: re.Match) -> str:
    if not match[1]:
        return match[2]
    code = int(match[1], 16)
    return chr(code) if 0 < code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF else "\ufffd"


def _check_css(css: str) -> None:
    # Preserve the difference between a selector delimiter and a name that
    # merely decodes to that character. Attribute names may be namespace-qualified.
    tokens = []
    for token in _CSS_TOKEN.finditer(css):
        if token["name"]:
            tokens.append(("name", _CSS_ESCAPE.sub(_unescape_css, token["name"])))
        elif token["symbol"]:
            tokens.append((token["symbol"], ""))
    for i, (kind, value) in enumerate(tokens):
        if kind != "name" or not i:
            continue
        if tokens[i - 1][0] == "." and value.startswith("oil-"):
            raise ValueError("Contract 2 reserves oil- class selectors for shell elements")
        if value.lower() == "data-slide":
            j = i - 1
            if tokens[j][0] == "|":
                j -= 1
                if j >= 0 and tokens[j][0] in ("name", "*"):
                    j -= 1
            if j >= 0 and tokens[j][0] == "[":
                raise ValueError("Contract 2 reserves [data-slide] selectors for the shell; use local CSS selectors")


class _LocatedParser(HTMLParser):
    def __init__(self, markup: str):
        super().__init__(convert_charrefs=False)
        self.markup = markup
        self.lines = [0] + [m.end() for m in re.finditer("\n", markup)]

    def _offset(self) -> int:
        line, column = self.getpos()
        return self.lines[line - 1] + column

    @staticmethod
    def reserved_class(attrs) -> bool:
        classes = (value or "" for key, value in attrs if key == "class")
        return any(token.startswith("oil-") for value in classes for token in value.split())


class _SourceParser(_LocatedParser):
    """Locate actual style elements and a single outer section before unwrapping."""

    def __init__(self, markup: str):
        super().__init__(markup)
        self.reserved = False
        self.style_start = None
        self.styles = []
        self.sections = []
        self.depth = 0
        self.feed(markup)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.reserved |= self.reserved_class(attrs)
        start = self._offset()
        end = start + len(self.get_starttag_text())
        if tag == "style":
            self.style_start = start, end
        elif tag == "section":
            if self.depth == 0:
                self.section_start = start, end, {k: v or "" for k, v in reversed(attrs)}
            self.depth += 1

    def handle_endtag(self, tag):
        start = self._offset()
        end = self.markup.find(">", start) + 1
        if tag == "style" and self.style_start:
            opening, content = self.style_start
            self.styles.append((opening, end, self.markup[content:start].strip()))
            self.style_start = None
        elif tag == "section" and self.depth:
            self.depth -= 1
            if not self.depth:
                self.sections.append((*self.section_start, start, end))

    def without_styles(self, start: int, end: int) -> str:
        parts = []
        for left, right, _ in self.styles:
            if start <= left and right <= end:
                parts.append(self.markup[start:left])
                start = right
        parts.append(self.markup[start:end])
        return "".join(parts).strip()


def split_fragment_source(markup: str) -> tuple[str, list[str], dict[str, str], bool]:
    parser = _SourceParser(markup)
    css = [text for _, _, text in parser.styles if text]
    length = len(markup)
    if len(parser.sections) == 1:
        start, inner, attrs, closing, end = parser.sections[0]
        is_slide = "slide" in attrs.get("class", "").split() or "data-slide" in attrs or "data-bg" in attrs
        if is_slide and not parser.without_styles(0, start) and not parser.without_styles(end, length):
            return parser.without_styles(inner, closing), css, attrs, parser.reserved
    return parser.without_styles(0, length), css, {}, parser.reserved


class _Fragment(_LocatedParser):
    """Splice only bound page contents. Preserve all other source bytes."""

    def __init__(self, markup: str, n: int, total: int):
        super().__init__(markup)
        self.n, self.total = n, total
        self.edits: list[tuple[int, int, str]] = []
        self.binding: tuple[str, int, str] | None = None
        self.depth = 0
        self.in_style = False

    def handle_starttag(self, tag, attrs):
        attr = dict(reversed(attrs))
        if self.reserved_class(attrs):
            raise ValueError("Contract 2 reserves oil- class names for shell elements")
        if tag == "style":
            self.in_style = True
        if attr.get("data-role") == "page-num":
            if self.binding:
                raise ValueError("Nested page-num bindings are ambiguous")
            text = _page_text(attr.get("data-format", PAGE_FORMAT), self.n, self.total)
            self.binding = tag, self._offset() + len(self.get_starttag_text()), html.escape(text)
            self.depth = 1
        elif self.binding and tag == self.binding[0]:
            self.depth += 1

    def handle_startendtag(self, tag, attrs):
        if dict(attrs).get("data-role") == "page-num":
            raise ValueError("Contract 2 page-num requires an explicit closing tag")
        super().handle_startendtag(tag, attrs)

    def handle_data(self, data):
        if self.in_style:
            _check_css(data)

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False
        if self.binding and tag == self.binding[0]:
            self.depth -= 1
            if not self.depth:
                _, start, text = self.binding
                self.edits.append((start, self._offset(), text))
                self.binding = None


def project_fragment(markup: str, css: str, n: int, total: int) -> str:
    _check_css(css)
    parser = _Fragment(markup, n, total)
    parser.feed(markup)
    parser.close()
    if parser.binding:
        raise ValueError("Contract 2 page-num requires an explicit closing tag")
    for start, end, text in reversed(parser.edits):
        markup = markup[:start] + text + markup[end:]
    return markup


def _number(value: Any, field: str, *, positive: bool = False) -> float:
    error = f"Invalid theme.chrome.{field} number"
    if type(value) not in (float, int):
        raise ValueError(error)
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(error) from exc
    if not math.isfinite(number) or (positive and number <= 0) or 0 < abs(number) < sys.float_info.min:
        raise ValueError(error)
    return number


def _logo_geometry(cfg: dict, x: float, y: float) -> str:
    h = _number(cfg.get("h"), "logo.h", positive=True)
    bounds, source = cfg.get("alpha_bounds"), cfg.get("source_px")
    width = "auto"
    if bounds is not None or source is not None:
        if not (isinstance(bounds, list) and len(bounds) == 4 and isinstance(source, list) and len(source) == 2):
            raise ValueError("theme.chrome.logo needs both alpha_bounds [x,y,w,h] and source_px [w,h]")
        ax, ay, aw, ah, sw, sh = (_number(v, "logo bounds") for v in [*bounds, *source])
        if min(ax, ay) < 0 or min(aw, ah) <= 0 or ax + aw > sw or ay + ah > sh:
            raise ValueError("theme.chrome.logo.alpha_bounds must fit within source_px")
        scale = _number(h / ah, "logo.scale", positive=True)
        x, y = x - ax * scale, y - ay * scale
        h = _number(sh * scale, "logo.height", positive=True)
        width = f"{_number(sw * scale, 'logo.width', positive=True):.12g}px"
    x, y = _number(x, "logo.left"), _number(y, "logo.top")
    return f"left:{x:.12g}px;top:{y:.12g}px;width:{width};height:{h:.12g}px;"


def _text_geometry(cfg: dict, key: str, x: float, y: float, canvas_w: int) -> str:
    anchor = cfg.get("anchor", "left")
    if anchor not in ("left", "right"):
        raise ValueError(f"theme.chrome.{key}.anchor must be left or right")
    inset = canvas_w - x if anchor == "right" else x
    color = str(cfg.get("color", "ink"))
    if color in ("ink", "ink_muted", "accent", "bg"):
        color = f"var(--{color.replace('_', '-')})"
    font = str(cfg.get("font", "mono" if key == "page" else "sans"))
    if font in ("display", "sans", "mono", "num"):
        font = f"var(--font-{font})"
    if re.search(r"[;{}]", color + font):
        raise ValueError(f"Invalid theme.chrome.{key} font or color")
    size = _number(cfg.get("size", 22), f"{key}.size", positive=True)
    weight = _number(cfg.get("weight", 400), f"{key}.weight", positive=True)
    return (
        f"{anchor}:{inset:.12g}px;top:{y:.12g}px;text-align:{anchor};"
        f"font-family:{font};font-size:{size:g}px;font-weight:{weight:g};color:{color};"
        "line-height:1.2;white-space:nowrap;font-variant-numeric:tabular-nums;"
    )


def render_chrome(chrome: dict, slide: dict, n: int, total: int, canvas_w: int) -> str:
    enabled = slide.get("chrome", True)
    if enabled is False:
        return ""
    if enabled is not True and (
        not isinstance(enabled, list) or any(not isinstance(k, str) or k not in _ROLES for k in enabled)
    ):
        raise ValueError("Slide chrome must be true, false or a list of logo, tag, page, source")
    if not isinstance(chrome, dict):
        raise ValueError("theme.chrome must be an object")
    nodes = []
    for key, role in _ROLES.items():
        cfg = chrome.get(key)
        if not cfg or (enabled is not True and key not in enabled):
            continue
        if not isinstance(cfg, dict):
            raise ValueError(f"theme.chrome.{key} must be an object")
        fmt = cfg.get("format", PAGE_FORMAT)
        if key == "logo":
            text = str(cfg.get("src") or "").strip()
            if find_baked_reference_embeds(text):
                raise ValueError("Cannot use a text-baked reference draft as a chrome logo")
        elif key == "page":
            text = _page_text(fmt, n, total)
        else:
            text = str(slide.get(key) or "").strip()
        if not text:
            continue
        x, y = (_number(cfg.get(axis), f"{key}.{axis}") for axis in ("x", "y"))
        # Reset broad fragment rules (e.g. div width or img transform) before
        # setting geometry. CSS custom properties still inherit through all.
        css = "all:initial;position:absolute;z-index:20;"
        css += _logo_geometry(cfg, x, y) if key == "logo" else _text_geometry(cfg, key, x, y, canvas_w)
        attrs = (
            f'class="oil-chrome" data-oil-owned="chrome" data-role="{role}" '
            f'data-oid="chrome-{role}-s{n}" style="{html.escape(css)}"'
        )
        if key == "page":
            attrs += f' data-format="{html.escape(fmt)}"'
        if key == "logo":
            nodes.append(f'<img {attrs} src="{html.escape(text)}" alt="">')
        else:
            nodes.append(f'<div {attrs}>{html.escape(text)}</div>')
    return "".join(f"\n        {node}" for node in nodes)


_THEME_KEYS = {
    "contract", "title", "lang", "canvas", "ratio", "aspect_ratio", "width", "height", "size",
    "font_style", "motion", "bg", "bg_image", "polarity", "ink", "ink_muted", "accent",
    "surface", "border", "global_css", "tokens", "chrome", "header", "type_scale", "weights",
}
_LABEL_KEYS = {"x", "y", "anchor", "font", "size", "weight", "color"}
_CHROME_KEYS = {
    "logo": {"src", "x", "y", "h", "alpha_bounds", "source_px"},
    "tag": _LABEL_KEYS,
    "page": _LABEL_KEYS | {"format"},
    "source": _LABEL_KEYS,
}


class ThemeError(ValueError):
    def __init__(self, path, allowed, reason="Unknown key"):
        self.path = path
        self.allowed_keys = sorted(allowed)
        super().__init__(f"{reason} at {path}. Allowed keys: {', '.join(self.allowed_keys)}")


def validate_theme(theme: dict) -> None:
    """Keep legacy reading permissive. Check even disabled/unused v2 roles."""
    if theme.get("contract") != 2:
        return

    def check(value, path, allowed):
        if not isinstance(value, dict):
            raise ThemeError(path, allowed, "Expected an object")
        for key in value:
            if key not in allowed:
                raise ThemeError(f"{path}.{key}", allowed)

    check(theme, "theme", _THEME_KEYS)
    if isinstance(theme.get("canvas"), dict):
        check(theme["canvas"], "theme.canvas", {"width", "height", "ratio"})
    chrome = theme.get("chrome", {})
    check(chrome, "theme.chrome", _CHROME_KEYS)
    for role, config in chrome.items():
        check(config, f"theme.chrome.{role}", _CHROME_KEYS[role])
    if not isinstance(theme.get("tokens", {}), dict):
        raise ValueError("theme.tokens must be an object of CSS custom properties")
