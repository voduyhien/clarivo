"""Check the static mockups against the design system (docs/spec/ui-design.md, task 3.1).

Run from ``ui/mockups``: ``uv run --project ../../engine python check_mockups.py .``
(``make mockups``).

Rules:
1. Colours live only in ``tokens.css``; every other file uses ``var(--…)`` (SVG through classes or
   ``style``, because presentation attributes such as ``fill="…"`` do not take ``var()``).
2. Every ``var(--x)`` used is declared somewhere.
3. Text and controls meet WCAG 2.1 contrast (§1.4.3 text 4.5:1, §1.4.11 non-text 3:1) on every
   surface.
4. The sequential scale gets lighter at every step (CIE L*), so dB and STI read the same in grey.
   The diverging scale has its extreme in the middle and two arms of even lightness.
5. A status (pass, warning, fail) always shows an icon and a word, never colour alone.
6. Nothing is loaded from the network: the app runs offline on site.
"""

from __future__ import annotations

import itertools
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Final

TOKENS_FILE: Final = "tokens.css"

# Surfaces that text and controls sit on, darkest first (ui-design.md §2.1).
SURFACES: Final = ("--bg-0", "--bg-1", "--bg-2")
# WCAG 2.1 §1.4.3: body text 4.5:1. §1.4.11: user-interface components and graphics 3:1, used for
# hint text (never the only carrier of information), control borders and zone colours on the plan.
TEXT_MIN_RATIO: Final = 4.5
NON_TEXT_MIN_RATIO: Final = 3.0
FOREGROUND_MINIMUMS: Final = {
    "--text-1": TEXT_MIN_RATIO,
    "--text-2": TEXT_MIN_RATIO,
    "--text-3": NON_TEXT_MIN_RATIO,
    "--accent-text": TEXT_MIN_RATIO,
    "--ok": TEXT_MIN_RATIO,
    "--warn": TEXT_MIN_RATIO,
    "--fail": TEXT_MIN_RATIO,
    "--border-strong": NON_TEXT_MIN_RATIO,
}
# Foreground on a filled control: (surface, foreground).
FILLED_PAIRS: Final = (("--estop-bg", "--estop-text"), ("--accent", "--accent-on"))
ZONE_PREFIX: Final = "--zone-"
SEQUENTIAL_PREFIX: Final = "--seq-"
DIVERGING_PREFIX: Final = "--div-"
MIN_SCALE_STEPS: Final = 3
# Largest L* difference between the two arms of the diverging scale at the same distance from the
# middle: about one just-noticeable difference (CIELAB ΔE ≈ 2.3, Sharma 2003), rounded up.
DIVERGING_ARM_TOLERANCE_L: Final = 3.0

_RGB_MAX: Final = 255.0
_HEX_DIGITS_SHORT: Final = (3, 4)
_HEX_DIGITS_LONG: Final = (6, 8)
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

_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_DECLARATION = re.compile(r"(--[\w-]+)\s*:\s*([^;]+);")
_VAR_USE = re.compile(r"var\(\s*(--[\w-]+)")
_HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_FUNCTION_COLOUR = re.compile(r"\b(?:rgba?|hsla?)\([^)]*\)")
_RGB = re.compile(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)")
_REMOTE_CSS = re.compile(r"(?:url\(\s*['\"]?|@import\s+['\"])https?://", re.IGNORECASE)
_REMOTE_PREFIX = re.compile(r"^\s*https?://", re.IGNORECASE)
_STYLE_BLOCK = re.compile(r"<style[^>]*>(.*?)</style>", re.DOTALL | re.IGNORECASE)
_STYLE_ATTR = re.compile(r"\sstyle\s*=\s*\"([^\"]*)\"", re.IGNORECASE)
# SVG presentation attributes that take a colour; they do not resolve var(), so only these
# keywords are allowed there and colours go through classes or `style`.
_COLOUR_ATTRS: Final = frozenset({"fill", "stroke", "stop-color", "flood-color", "color"})
_COLOUR_KEYWORDS: Final = frozenset({"none", "currentcolor", "transparent", "inherit"})
_URL_ATTRS: Final = frozenset({"src", "href", "srcset", "poster", "data", "action"})
_VOID_TAGS: Final = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
)
_STATUS_CLASS = re.compile(r"\bstatus--(?:pass|warn|fail)\b")
_ICON_CLASS = "status__icon"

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


def parse_colour(value: str) -> RGB | None:
    """``#rgb``, ``#rgba``, ``#rrggbb``, ``#rrggbbaa`` or ``rgb(r, g, b)``; alpha is ignored."""
    text = value.strip()
    if text.startswith("#"):
        digits = text[1:]
        if len(digits) in _HEX_DIGITS_SHORT:
            digits = "".join(c * 2 for c in digits[:3])
        elif len(digits) in _HEX_DIGITS_LONG:
            digits = digits[:6]
        else:
            return None
        try:
            return (int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16))
        except ValueError:
            return None
    match = _RGB.match(text)
    if match:
        return (int(match[1]), int(match[2]), int(match[3]))
    return None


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


def parse_tokens(css: str) -> dict[str, str]:
    """Custom properties declared in a stylesheet: name → value (comments removed)."""
    return {m[1]: m[2].strip() for m in _DECLARATION.finditer(_COMMENT.sub("", css))}


def _resolve(tokens: Mapping[str, str], name: str) -> RGB | None:
    seen: set[str] = set()
    value = tokens.get(name)
    while value is not None:
        colour = parse_colour(value)
        if colour is not None:
            return colour
        ref = _VAR_USE.match(value)
        if ref is None or ref[1] in seen:
            return None
        seen.add(ref[1])
        value = tokens.get(ref[1])
    return None


def _scale(tokens: Mapping[str, str], prefix: str) -> list[tuple[str, RGB | None]]:
    steps = [(int(k[len(prefix) :]), k) for k in tokens if k[len(prefix) :].isdigit()]
    steps = [s for s in steps if s[1].startswith(prefix)]
    return [(k, _resolve(tokens, k)) for _, k in sorted(steps)]


# --- rules -----------------------------------------------------------------------------------


def _colour_contexts(path: Path, text: str) -> list[str]:
    """The parts of a file where a colour value can appear."""
    if path.suffix == ".css":
        return [_COMMENT.sub("", text)]
    blocks = [_COMMENT.sub("", b) for b in _STYLE_BLOCK.findall(text)]
    return blocks + _STYLE_ATTR.findall(text)


class _AttrCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.attrs: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.attrs += [(k.lower(), v) for k, v in attrs if v is not None]


def _attributes(text: str) -> list[tuple[str, str]]:
    collector = _AttrCollector()
    collector.feed(text)
    collector.close()
    return collector.attrs


def check_raw_colours(files: Mapping[Path, str]) -> list[Problem]:
    """Rule 1: no colour value outside ``tokens.css``."""
    problems = []
    for path, text in files.items():
        if path.name == TOKENS_FILE:
            continue
        for context in _colour_contexts(path, text):
            for match in [*_HEX.finditer(context), *_FUNCTION_COLOUR.finditer(context)]:
                problems.append(Problem(path, f"raw colour {match[0]!r}: use a token"))
        if path.suffix == ".html":
            for name, value in _attributes(text):
                if name in _COLOUR_ATTRS and value.strip().lower() not in _COLOUR_KEYWORDS:
                    msg = f"{name}={value!r}: colour SVG through a class or style, not an attribute"
                    problems.append(Problem(path, msg))
    return problems


def check_undefined_vars(files: Mapping[Path, str], tokens: Mapping[str, str]) -> list[Problem]:
    """Rule 2: every ``var(--x)`` refers to a declared custom property."""
    declared = set(tokens)
    for text in files.values():
        declared |= {m[1] for m in _DECLARATION.finditer(_COMMENT.sub("", text))}
        declared |= {m[1] for m in re.finditer(r"(--[\w-]+)\s*:", text)}
    problems = []
    for path, text in files.items():
        for name in sorted({m[1] for m in _VAR_USE.finditer(text)} - declared):
            problems.append(Problem(path, f"var({name}) is not declared"))
    return problems


def check_contrast(
    tokens: Mapping[str, str], *, surfaces: Sequence[str], minimums: Mapping[str, float]
) -> list[Problem]:
    """Rule 3: each foreground token on each surface meets its WCAG minimum ratio."""
    where = Path(TOKENS_FILE)
    problems = []
    for name in [*surfaces, *minimums]:
        if _resolve(tokens, name) is None:
            problems.append(Problem(where, f"{name} is missing or not a colour"))
    for fg, minimum in minimums.items():
        fg_rgb = _resolve(tokens, fg)
        for bg in surfaces:
            bg_rgb = _resolve(tokens, bg)
            if fg_rgb is None or bg_rgb is None:
                continue
            ratio = contrast_ratio(fg_rgb, bg_rgb)
            if ratio < minimum:
                msg = f"{fg} on {bg}: contrast {ratio:.2f}:1 < {minimum:g}:1"
                problems.append(Problem(where, msg))
    return problems


def check_sequential(tokens: Mapping[str, str], *, prefix: str) -> list[Problem]:
    """Rule 4: the sequential scale has ≥ 3 colours and its L* rises at every step."""
    where = Path(TOKENS_FILE)
    steps = _scale(tokens, prefix)
    if len(steps) < MIN_SCALE_STEPS or any(rgb is None for _, rgb in steps):
        return [Problem(where, f"{prefix}0... needs >= {MIN_SCALE_STEPS} colours")]
    values = [(k, lightness(rgb)) for k, rgb in steps if rgb is not None]
    for (k0, l0), (k1, l1) in itertools.pairwise(values):
        if l1 <= l0:
            msg = f"{k1} (L* {l1:.1f}) is not lighter than {k0} (L* {l0:.1f})"
            return [Problem(where, msg)]
    return []


def check_diverging(tokens: Mapping[str, str], *, prefix: str) -> list[Problem]:
    """Rule 4: an odd diverging scale, extreme L* in the middle, arms monotonic and even."""
    where = Path(TOKENS_FILE)
    steps = _scale(tokens, prefix)
    if len(steps) < MIN_SCALE_STEPS or len(steps) % 2 == 0 or any(c is None for _, c in steps):
        return [
            Problem(where, f"{prefix}0... needs an odd number (>= {MIN_SCALE_STEPS}) of colours")
        ]
    values = [lightness(rgb) for _, rgb in steps if rgb is not None]
    mid = len(values) // 2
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
                f"{prefix}{i} and {prefix}{len(values) - 1 - i}: L* {left:.1f} vs {right:.1f} "
                f"(> {DIVERGING_ARM_TOLERANCE_L:g})"
            )
            return [Problem(where, msg)]
    return []


@dataclass
class _Status:
    depth: int
    has_icon: bool = False
    words: str = ""
    icon_depth: int | None = None


class _StatusParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.open: list[_Status] = []
        self.bad: list[str] = []
        self.line = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = dict(attrs).get("class") or ""
        if tag in _VOID_TAGS:
            return
        self.depth += 1
        if _STATUS_CLASS.search(classes):
            self.open.append(_Status(depth=self.depth))
        elif self.open and _ICON_CLASS in classes.split():
            self.open[-1].has_icon = True
            self.open[-1].icon_depth = self.depth

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TAGS:
            return
        if self.open:
            status = self.open[-1]
            if status.icon_depth == self.depth:
                status.icon_depth = None
            if status.depth == self.depth:
                self.open.pop()
                if not status.has_icon or not status.words.strip():
                    self.bad.append(f"line {self.getpos()[0]}")
        self.depth -= 1

    def handle_data(self, data: str) -> None:
        if self.open and self.open[-1].icon_depth is None:
            self.open[-1].words += data


def check_status_markup(files: Mapping[Path, str]) -> list[Problem]:
    """Rule 5: each ``status--pass|warn|fail`` element has a ``status__icon`` and a word."""
    problems = []
    for path, text in files.items():
        if path.suffix != ".html":
            continue
        parser = _StatusParser()
        parser.feed(text)
        parser.close()
        for where in parser.bad:
            problems.append(Problem(path, f"status without an icon and a word ({where})"))
    return problems


def check_no_remote(files: Mapping[Path, str]) -> list[Problem]:
    """Rule 6: no ``http(s)://`` resource in an attribute, ``url()`` or ``@import``."""
    problems = []
    for path, text in files.items():
        contexts = _colour_contexts(path, text)
        remote = any(_REMOTE_CSS.search(c) for c in contexts)
        if path.suffix == ".html":
            remote |= any(
                name in _URL_ATTRS and _REMOTE_PREFIX.match(value)
                for name, value in _attributes(text)
            )
        if remote:
            problems.append(Problem(path, "loads a resource from the network (the app is offline)"))
    return problems


# --- command line ----------------------------------------------------------------------------


def _palette_problems(tokens: Mapping[str, str]) -> list[Problem]:
    zones = {k: NON_TEXT_MIN_RATIO for k, _ in _scale(tokens, ZONE_PREFIX)}
    problems = check_contrast(tokens, surfaces=SURFACES, minimums=FOREGROUND_MINIMUMS | zones)
    for surface, foreground in FILLED_PAIRS:
        problems += check_contrast(
            tokens, surfaces=(surface,), minimums={foreground: TEXT_MIN_RATIO}
        )
    problems += check_sequential(tokens, prefix=SEQUENTIAL_PREFIX)
    problems += check_diverging(tokens, prefix=DIVERGING_PREFIX)
    return problems


def main(argv: Sequence[str], *, palette: bool = True) -> int:
    """Check the mockups in ``argv[0]``; print the problems; 0 if none, else 1.

    Args:
        argv: The mockup directory.
        palette: Also check contrast and scales (off for partial token sets in tests).
    """
    root = Path(argv[0])
    files = {
        p.relative_to(root): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*"))
        if p.suffix in {".css", ".html"} and "tests" not in p.relative_to(root).parts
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
        ]
        if palette:
            problems += _palette_problems(tokens)
    for problem in problems:
        sys.stderr.write(f"{problem}\n")
    if not problems:
        sys.stderr.write(f"mockups OK: {len(files)} files\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["."]))
