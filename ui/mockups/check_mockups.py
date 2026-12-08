"""Check the static mockups against the design system (docs/spec/ui-design.md §11, task 3.1).

Run from ``ui/mockups``: ``uv run --project ../../engine python check_mockups.py .``
(``make mockups``).

Rules:
1. Colours live only in ``tokens.css``; every other file uses ``var(--...)`` (SVG through classes or
   ``style``, because presentation attributes such as ``fill="..."`` do not take ``var()``).
2. Every ``var(--x)`` used is declared somewhere (comments do not count).
3. Text and controls meet WCAG 2.1 contrast (§1.4.3 text 4.5:1, §1.4.11 non-text 3:1) on every
   surface; so does every CSS block that sets both ``background`` and ``color`` from tokens.
4. The sequential scale gets lighter at every step (CIE L*), so dB and STI read the same in grey.
   The diverging scale has its extreme in the middle and two arms of even lightness.
5. A ``.status`` (pass, warning, fail) always shows an icon and a visible word, never colour
   alone. Only ``.status`` elements are checked: other pass/fail colouring must use them.
6. Nothing is loaded from the network: the app runs offline on site.
"""

from __future__ import annotations

import itertools
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Final

TOKENS_FILE: Final = "tokens.css"
CHECKED_SUFFIXES: Final = frozenset({".css", ".html", ".svg"})

# Surfaces that text and controls sit on (ui-design.md §2.1).
SURFACES: Final = ("--bg-0", "--bg-1", "--bg-2", "--bg-select", "--plan-floor")
# WCAG 2.1 §1.4.3: text 4.5:1 (hints are text too). §1.4.11: user-interface components and
# graphics 3:1, used for control borders and zone colours on the plan.
TEXT_MIN_RATIO: Final = 4.5
NON_TEXT_MIN_RATIO: Final = 3.0
FOREGROUND_MINIMUMS: Final = {
    "--text-1": TEXT_MIN_RATIO,
    "--text-2": TEXT_MIN_RATIO,
    "--text-3": TEXT_MIN_RATIO,
    "--accent-text": TEXT_MIN_RATIO,
    "--ok": TEXT_MIN_RATIO,
    "--warn": TEXT_MIN_RATIO,
    "--fail": TEXT_MIN_RATIO,
    "--border-strong": NON_TEXT_MIN_RATIO,
}
# Text on a filled control whose background is set in a separate rule (hover states) or on a
# status chip: (surface, foreground). Blocks that set both are found in the stylesheets (rule 3).
FILLED_PAIRS: Final = (
    ("--estop-bg", "--estop-text"),
    ("--estop-bg-hover", "--estop-text"),
    ("--accent", "--accent-on"),
    ("--ok-bg", "--ok"),
    ("--warn-bg", "--warn"),
    ("--fail-bg", "--fail"),
)
ZONE_PREFIX: Final = "--zone-"
SEQUENTIAL_PREFIX: Final = "--seq-"
DIVERGING_PREFIX: Final = "--div-"
MIN_SCALE_STEPS: Final = 3
# Largest L* difference allowed between the two arms of the diverging scale at the same distance
# from the middle: about one just-noticeable difference (CIELAB ΔE ≈ 2.3, Sharma 2003), rounded up.
DIVERGING_ARM_TOLERANCE_L: Final = 3.0

_RGB_MAX: Final = 255.0
_OPAQUE: Final = 1.0
_PERCENT: Final = 100.0
_HEX_SHORT: Final = (3, 4)
_HEX_LONG: Final = (6, 8)
_RGBA_CHANNELS: Final = 4
# sRGB transfer function (IEC 61966-2-1) and Rec. 709 luminance weights, as WCAG 2.1 uses.
_SRGB_LINEAR_LIMIT: Final = 0.04045
_SRGB_LINEAR_SLOPE: Final = 12.92
_SRGB_OFFSET: Final = 0.055
_SRGB_SCALE: Final = 1.055
_SRGB_GAMMA: Final = 2.4
_LUMINANCE_WEIGHTS: Final = (0.2126, 0.7152, 0.0722)
_WCAG_FLARE: Final = 0.05
# CIE 1976 L* (CIE 15:2004 §8.2.1): f(t) = t^(1/3) above (6/29)^3, linear below.
_LAB_DELTA: Final = 6 / 29
_LAB_SCALE: Final = 116.0
_LAB_OFFSET: Final = 16.0

# CSS Color 4 named colours: the keywords that would put a colour outside the tokens.
_NAMED_COLOURS: Final = frozenset(
    """aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue
    blueviolet brown burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson
    cyan darkblue darkcyan darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta
    darkolivegreen darkorange darkorchid darkred darksalmon darkseagreen darkslateblue darkslategray
    darkslategrey darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue firebrick
    floralwhite forestgreen fuchsia gainsboro ghostwhite gold goldenrod gray green greenyellow grey
    honeydew hotpink indianred indigo ivory khaki lavender lavenderblush lawngreen lemonchiffon
    lightblue lightcoral lightcyan lightgoldenrodyellow lightgray lightgreen lightgrey lightpink
    lightsalmon lightseagreen lightskyblue lightslategray lightslategrey lightsteelblue lightyellow
    lime limegreen linen magenta maroon mediumaquamarine mediumblue mediumorchid mediumpurple
    mediumseagreen mediumslateblue mediumspringgreen mediumturquoise mediumvioletred midnightblue
    mintcream mistyrose moccasin navajowhite navy oldlace olive olivedrab orange orangered orchid
    palegoldenrod palegreen paleturquoise palevioletred papayawhip peachpuff peru pink plum
    powderblue purple rebeccapurple red rosybrown royalblue saddlebrown salmon sandybrown seagreen
    seashell sienna silver skyblue slateblue slategray slategrey snow springgreen steelblue tan teal
    thistle tomato turquoise violet wheat white whitesmoke yellow yellowgreen""".split()  # noqa: SIM905 (a 148-word list literal would be harder to read)
)
_COLOUR_KEYWORDS: Final = frozenset(
    {"none", "currentcolor", "transparent", "inherit", "initial", "unset"}
)

_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_QUOTED = re.compile(r"\"[^\"]*\"|'[^']*'")
_BLOCK = re.compile(r"\{([^{}]*)\}")
_DECLARATION = re.compile(r"(--[\w-]+)\s*:\s*([^;]+);")
_DECLARED_NAME = re.compile(r"(--[\w-]+)\s*:")
_VAR_USE = re.compile(r"var\(\s*(--[\w-]+)")
_VAR_ONLY = re.compile(r"var\(\s*(--[\w-]+)\s*\)")
_HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_COLOUR_FUNCTION = re.compile(
    r"\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|color-mix)\(", re.IGNORECASE
)
_WORD = re.compile(r"[a-zA-Z]+")
_RGB = re.compile(r"rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)\s*(?:[,/]\s*([\d.]+)(%?))?\s*\)")
_REMOTE = r"(?:https?:)?//"
_REMOTE_CSS = re.compile(
    rf"(?:url\(\s*['\"]?{_REMOTE}|@import\s+(?:url\(\s*)?['\"]?{_REMOTE})", re.IGNORECASE
)
_REMOTE_URL = re.compile(rf"^\s*{_REMOTE}", re.IGNORECASE)
_STYLE_BLOCK = re.compile(r"<style[^>]*>(.*?)</style>", re.DOTALL | re.IGNORECASE)
_BACKGROUND_VAR = re.compile(r"(?:^|;)\s*background(?:-color)?\s*:\s*var\(\s*(--[\w-]+)\s*\)")
_COLOR_VAR = re.compile(r"(?:^|;)\s*color\s*:\s*var\(\s*(--[\w-]+)\s*\)")
# SVG presentation attributes that take a colour; they do not resolve var(), so only keywords
# are allowed there and colours go through classes or `style`.
_COLOUR_ATTRS: Final = frozenset({"fill", "stroke", "stop-color", "flood-color", "color"})
_URL_ATTRS: Final = frozenset({"src", "href", "xlink:href", "poster", "data", "action"})
_VOID_TAGS: Final = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
)
_STATUS_CLASS = re.compile(r"\bstatus--(?:pass|warn|fail)\b")
_ICON_CLASS = "status__icon"
_HIDDEN_CLASS = "sr-only"

RGB = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class Problem:
    """One rule broken in one file."""

    path: Path
    message: str

    def __str__(self) -> str:
        """``path: message``, as compilers print."""
        return f"{self.path}: {self.message}"


# --- colours ---------------------------------------------------------------------------------


def parse_colour(value: str) -> tuple[RGB, float] | None:
    """Hex (3, 4, 6 or 8 digits) or ``rgb()`` in comma or space syntax: ``(rgb, alpha)``."""
    text = value.strip()
    if text.startswith("#"):
        digits = text[1:]
        if len(digits) in _HEX_SHORT:
            digits = "".join(c * 2 for c in digits)
        elif len(digits) not in _HEX_LONG:
            return None
        try:
            channels = [int(digits[i : i + 2], 16) for i in range(0, len(digits), 2)]
        except ValueError:
            return None
        alpha = channels[3] / _RGB_MAX if len(channels) == _RGBA_CHANNELS else _OPAQUE
        return (channels[0], channels[1], channels[2]), alpha
    match = _RGB.fullmatch(text)
    if match is None:
        return None
    rgb = (round(float(match[1])), round(float(match[2])), round(float(match[3])))
    alpha = _OPAQUE if match[4] is None else float(match[4])
    if match[5]:
        alpha /= _PERCENT
    return rgb, alpha


def _linear(channel: int) -> float:
    c = channel / _RGB_MAX
    if c <= _SRGB_LINEAR_LIMIT:
        return c / _SRGB_LINEAR_SLOPE
    return float(((c + _SRGB_OFFSET) / _SRGB_SCALE) ** _SRGB_GAMMA)


def relative_luminance(rgb: RGB) -> float:
    """WCAG 2.1 relative luminance (sRGB, Rec. 709 weights): 0 for black, 1 for white."""
    return sum(w * _linear(c) for w, c in zip(_LUMINANCE_WEIGHTS, rgb, strict=True))


def contrast_ratio(a: RGB, b: RGB) -> float:
    """WCAG 2.1 contrast ratio ``(L1 + 0.05) / (L2 + 0.05)``, from 1 to 21."""
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + _WCAG_FLARE) / (lo + _WCAG_FLARE)


def lightness(rgb: RGB) -> float:
    """CIE 1976 L* of an sRGB colour (D65 white), from 0 to 100."""
    y = relative_luminance(rgb)
    f = float(y ** (1 / 3)) if y > _LAB_DELTA**3 else y / (3 * _LAB_DELTA**2) + 4 / 29
    return _LAB_SCALE * f - _LAB_OFFSET


# --- tokens ----------------------------------------------------------------------------------


def _strip_comments(text: str) -> str:
    return _HTML_COMMENT.sub("", _CSS_COMMENT.sub("", text))


def parse_tokens(css: str) -> dict[str, str]:
    """Custom properties declared in a stylesheet: name → value (comments removed)."""
    return {m[1]: m[2].strip() for m in _DECLARATION.finditer(_strip_comments(css))}


def _resolve(tokens: Mapping[str, str], name: str) -> tuple[RGB, float] | None:
    """The colour of a token, following ``var()`` references; None if not a colour or cyclic."""
    seen = {name}
    value = tokens.get(name)
    while value is not None:
        colour = parse_colour(value)
        if colour is not None:
            return colour
        ref = _VAR_ONLY.fullmatch(value.strip())
        if ref is None or ref[1] in seen:
            return None
        seen.add(ref[1])
        value = tokens.get(ref[1])
    return None


@dataclass
class _Scale:
    colours: list[tuple[str, RGB]] = field(default_factory=list)
    error: str | None = None


def _scale(tokens: Mapping[str, str], prefix: str) -> _Scale:
    """The tokens ``prefix0..prefixN`` in order; an error if an index is odd or missing."""
    scale = _Scale()
    indexed: dict[int, str] = {}
    for name in tokens:
        if not name.startswith(prefix):
            continue
        suffix = name[len(prefix) :]
        if not (suffix.isascii() and suffix.isdecimal()):
            scale.error = f"{name}: a scale step must be named {prefix}<0..n>"
            return scale
        indexed[int(suffix)] = name
    if sorted(indexed) != list(range(len(indexed))):
        scale.error = f"{prefix}: steps must be numbered 0..{len(indexed) - 1} without gaps"
        return scale
    for i in range(len(indexed)):
        colour = _resolve(tokens, indexed[i])
        if colour is None:
            scale.error = f"{indexed[i]} is not a colour"
            return scale
        scale.colours.append((indexed[i], colour[0]))
    return scale


# --- reading files ---------------------------------------------------------------------------


class _Attrs(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.attrs: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.attrs += [(k.lower(), v) for k, v in attrs if v is not None]


def _attributes(text: str) -> list[tuple[str, str]]:
    parser = _Attrs()
    parser.feed(_HTML_COMMENT.sub("", text))
    parser.close()
    return parser.attrs


def _is_markup(path: Path) -> bool:
    return path.suffix in {".html", ".svg"}


def _stylesheets(path: Path, text: str) -> list[str]:
    """The CSS of a file without comments: the file itself, or its ``<style>`` blocks."""
    if _is_markup(path):
        blocks = _STYLE_BLOCK.findall(_HTML_COMMENT.sub("", text))
        return [_CSS_COMMENT.sub("", b) for b in blocks]
    return [_CSS_COMMENT.sub("", text)]


def _declaration_lists(path: Path, text: str) -> list[str]:
    """Every declaration list (``prop: value; ...``): rule bodies and ``style`` attributes."""
    lists = [body for css in _stylesheets(path, text) for body in _BLOCK.findall(css)]
    if _is_markup(path):
        lists += [value for name, value in _attributes(text) if name == "style"]
    return lists


# --- rule 1: colours only in tokens.css ------------------------------------------------------


def _colours_in(value: str) -> list[str]:
    """The colour values in one CSS value (quoted strings removed)."""
    bare = _QUOTED.sub("", value)
    found = [m[0] for m in _HEX.finditer(bare)]
    found += [m[0] + "...)" for m in _COLOUR_FUNCTION.finditer(bare)]
    found += [w for w in _WORD.findall(bare) if w.lower() in _NAMED_COLOURS]
    return found


def check_raw_colours(files: Mapping[Path, str]) -> list[Problem]:
    """Rule 1: no colour value outside ``tokens.css``."""
    problems = []
    for path, text in files.items():
        if path.name == TOKENS_FILE:
            continue
        for declarations in _declaration_lists(path, text):
            for declaration in declarations.split(";"):
                _, _, value = declaration.partition(":")
                problems += [
                    Problem(path, f"raw colour {c!r}: use a token") for c in _colours_in(value)
                ]
        if _is_markup(path):
            for name, value in _attributes(text):
                if name in _COLOUR_ATTRS and value.strip().lower() not in _COLOUR_KEYWORDS:
                    msg = f"{name}={value!r}: colour SVG through a class or style, not an attribute"
                    problems.append(Problem(path, msg))
    return problems


# --- rule 2: declared vars -------------------------------------------------------------------


def check_undefined_vars(files: Mapping[Path, str], tokens: Mapping[str, str]) -> list[Problem]:
    """Rule 2: every ``var(--x)`` refers to a declared custom property."""
    bare = {path: _strip_comments(text) for path, text in files.items()}
    declared = set(tokens)
    for text in bare.values():
        declared |= {m[1] for m in _DECLARED_NAME.finditer(text)}
    problems = []
    for path, text in bare.items():
        for name in sorted({m[1] for m in _VAR_USE.finditer(text)} - declared):
            problems.append(Problem(path, f"var({name}) is not declared"))
    return problems


# --- rule 3: contrast ------------------------------------------------------------------------


def check_contrast(
    tokens: Mapping[str, str], *, surfaces: Sequence[str], minimums: Mapping[str, float]
) -> list[Problem]:
    """Rule 3: each foreground token on each surface meets its WCAG minimum ratio."""
    where = Path(TOKENS_FILE)
    problems = []
    colours: dict[str, RGB] = {}
    for name in dict.fromkeys([*surfaces, *minimums]):
        colour = _resolve(tokens, name)
        if colour is None:
            problems.append(Problem(where, f"{name} is missing or not a colour"))
        elif colour[1] < _OPAQUE:
            problems.append(Problem(where, f"{name} is translucent: contrast is undefined"))
        else:
            colours[name] = colour[0]
    for fg, minimum in minimums.items():
        for bg in surfaces:
            if fg not in colours or bg not in colours:
                continue
            ratio = contrast_ratio(colours[fg], colours[bg])
            if ratio < minimum:
                msg = f"{fg} on {bg}: contrast {ratio:.2f}:1 < {minimum:g}:1"
                problems.append(Problem(where, msg))
    return problems


def check_block_contrast(files: Mapping[Path, str], tokens: Mapping[str, str]) -> list[Problem]:
    """Rule 3: text on a token background set in the same CSS block reaches 4.5:1."""
    pairs: set[tuple[str, str]] = set()
    for path, text in files.items():
        for body in (b for css in _stylesheets(path, text) for b in _BLOCK.findall(css)):
            bg_match, fg_match = _BACKGROUND_VAR.search(body), _COLOR_VAR.search(body)
            if bg_match and fg_match:
                pairs.add((bg_match[1], fg_match[1]))
    problems: list[Problem] = []
    for bg, fg in sorted(pairs):
        problems += check_contrast(tokens, surfaces=(bg,), minimums={fg: TEXT_MIN_RATIO})
    return problems


# --- rule 4: scales --------------------------------------------------------------------------


def check_sequential(tokens: Mapping[str, str], *, prefix: str) -> list[Problem]:
    """Rule 4: the sequential scale has >= 3 colours and its L* rises at every step."""
    where = Path(TOKENS_FILE)
    scale = _scale(tokens, prefix)
    if scale.error:
        return [Problem(where, scale.error)]
    if len(scale.colours) < MIN_SCALE_STEPS:
        return [Problem(where, f"{prefix}: needs >= {MIN_SCALE_STEPS} colours")]
    values = [(k, lightness(rgb)) for k, rgb in scale.colours]
    for (k0, l0), (k1, l1) in itertools.pairwise(values):
        if l1 <= l0:
            msg = f"{k1} (L* {l1:.1f}) is not lighter than {k0} (L* {l0:.1f})"
            return [Problem(where, msg)]
    return []


def check_diverging(tokens: Mapping[str, str], *, prefix: str) -> list[Problem]:
    """Rule 4: an odd diverging scale, extreme L* in the middle, arms monotonic and even."""
    where = Path(TOKENS_FILE)
    scale = _scale(tokens, prefix)
    if scale.error:
        return [Problem(where, scale.error)]
    n = len(scale.colours)
    if n < MIN_SCALE_STEPS or n % 2 == 0:
        return [Problem(where, f"{prefix}: needs an odd number (>= {MIN_SCALE_STEPS}) of colours")]
    values = [lightness(rgb) for _, rgb in scale.colours]
    mid = n // 2
    sign = 1.0 if values[mid] > values[0] else -1.0
    for i in range(mid):
        left, right = values[i], values[-1 - i]
        rising = sign * (values[i + 1] - left) > 0 and sign * (values[-2 - i] - right) > 0
        if not rising:
            return [
                Problem(where, f"{prefix}: lightness must move towards the middle on both arms")
            ]
        if abs(left - right) > DIVERGING_ARM_TOLERANCE_L:
            msg = (
                f"{prefix}{i} and {prefix}{n - 1 - i}: L* {left:.1f} vs {right:.1f} "
                f"(> {DIVERGING_ARM_TOLERANCE_L:g})"
            )
            return [Problem(where, msg)]
    return []


# --- rule 5: status markup -------------------------------------------------------------------


@dataclass
class _Status:
    depth: int
    has_icon: bool = False
    words: str = ""
    skip_depth: int | None = None  # inside the icon or a visually hidden element


class _StatusParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.open: list[_Status] = []
        self.bad: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = (dict(attrs).get("class") or "").split()
        is_status = bool(_STATUS_CLASS.search(" ".join(classes)))
        if tag in _VOID_TAGS:
            if is_status:
                self.bad.append(f"line {self.getpos()[0]}: a status cannot be a <{tag}>")
            return
        self.depth += 1
        if is_status:
            self.open.append(_Status(depth=self.depth))
            return
        if not self.open or self.open[-1].skip_depth is not None:
            return
        if _ICON_CLASS in classes:
            self.open[-1].has_icon = True
            self.open[-1].skip_depth = self.depth
        elif _HIDDEN_CLASS in classes:
            self.open[-1].skip_depth = self.depth

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TAGS:
            return
        if self.open:
            status = self.open[-1]
            if status.skip_depth == self.depth:
                status.skip_depth = None
            if status.depth == self.depth:
                self.open.pop()
                if not status.has_icon or not status.words.strip():
                    self.bad.append(f"line {self.getpos()[0]}: needs an icon and a visible word")
        self.depth -= 1

    def handle_data(self, data: str) -> None:
        if self.open and self.open[-1].skip_depth is None:
            self.open[-1].words += data


def check_status_markup(files: Mapping[Path, str]) -> list[Problem]:
    """Rule 5: each ``status--pass|warn|fail`` has a ``status__icon`` and a visible word."""
    problems = []
    for path, text in files.items():
        if not _is_markup(path):
            continue
        parser = _StatusParser()
        parser.feed(_HTML_COMMENT.sub("", text))
        parser.close()
        problems += [Problem(path, f"status {where}") for where in parser.bad]
    return problems


# --- rule 6: offline -------------------------------------------------------------------------


def _remote_attribute(name: str, value: str) -> bool:
    if name == "srcset":
        return any(_REMOTE_URL.match(candidate) for candidate in value.split(","))
    return name in _URL_ATTRS and _REMOTE_URL.match(value) is not None


def check_no_remote(files: Mapping[Path, str]) -> list[Problem]:
    """Rule 6: no remote resource in an attribute, ``url()`` or ``@import``."""
    problems = []
    for path, text in files.items():
        css = _stylesheets(path, text)
        remote = False
        if _is_markup(path):
            attrs = _attributes(text)
            css += [value for name, value in attrs if name == "style"]
            remote = any(_remote_attribute(name, value) for name, value in attrs)
        if remote or any(_REMOTE_CSS.search(c) for c in css):
            problems.append(Problem(path, "loads a resource from the network (the app is offline)"))
    return problems


# --- command line ----------------------------------------------------------------------------


def palette_problems(tokens: Mapping[str, str]) -> list[Problem]:
    """Rules 3 and 4 on the token set alone."""
    zone_minimums = {k: NON_TEXT_MIN_RATIO for k in tokens if k.startswith(ZONE_PREFIX)}
    problems = check_contrast(
        tokens, surfaces=SURFACES, minimums=FOREGROUND_MINIMUMS | zone_minimums
    )
    for surface, foreground in FILLED_PAIRS:
        problems += check_contrast(
            tokens, surfaces=(surface,), minimums={foreground: TEXT_MIN_RATIO}
        )
    problems += check_sequential(tokens, prefix=SEQUENTIAL_PREFIX)
    problems += check_diverging(tokens, prefix=DIVERGING_PREFIX)
    return problems


def main(argv: Sequence[str]) -> int:
    """Check the mockups in ``argv[0]``; print the problems; 0 if none, else 1."""
    root = Path(argv[0])
    files = {
        p.relative_to(root): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*"))
        if p.suffix in CHECKED_SUFFIXES and "tests" not in p.relative_to(root).parts
    }
    tokens_text = files.get(Path(TOKENS_FILE))
    if tokens_text is None:
        problems = [Problem(Path(TOKENS_FILE), "missing")]
    else:
        tokens = parse_tokens(tokens_text)
        problems = [
            *check_raw_colours(files),
            *check_undefined_vars(files, tokens),
            *check_status_markup(files),
            *check_no_remote(files),
            *palette_problems(tokens),
            *check_block_contrast(files, tokens),
        ]
    for problem in problems:
        sys.stderr.write(f"{problem}\n")
    if not problems:
        sys.stderr.write(f"mockups OK: {len(files)} files\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["."]))
