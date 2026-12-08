"""The mockup checker: tokens are the only place for colours, and the colours meet the spec."""

from pathlib import Path

import pytest

from check_mockups import (
    Problem,
    check_contrast,
    check_diverging,
    check_no_remote,
    check_raw_colours,
    check_sequential,
    check_status_markup,
    check_undefined_vars,
    contrast_ratio,
    lightness,
    main,
    palette_problems,
    parse_colour,
    parse_tokens,
)

MOCKUPS = Path(__file__).resolve().parents[1]
TOKENS = """
:root {
  --bg-0: #000000;
  --text-1: #ffffff;
  --seq-0: #000000;
  --seq-1: #808080;
  --seq-2: #ffffff;
  --gap: 4px; /* not a colour */
  /* --ghost: #123456; a commented-out token is not declared */
}
"""


# --- colours ---------------------------------------------------------------------------------


def test_parse_tokens_reads_custom_properties_outside_comments() -> None:
    tokens = parse_tokens(TOKENS)
    assert tokens["--bg-0"] == "#000000"
    assert tokens["--gap"] == "4px"
    assert "--ghost" not in tokens
    assert len(tokens) == 6


def test_parse_colour_reads_hex_and_rgb_forms() -> None:
    assert parse_colour("#fff") == ((255, 255, 255), 1.0)
    assert parse_colour("#0A141E") == ((10, 20, 30), 1.0)
    assert parse_colour("rgb(10, 20, 30)") == ((10, 20, 30), 1.0)
    assert parse_colour("rgb(10 20 30)") == ((10, 20, 30), 1.0)
    assert parse_colour("4px") is None


def test_parse_colour_keeps_the_alpha() -> None:
    # Hex alpha is n/255: compared with the same expression, so exact equality holds.
    assert parse_colour("#ffffff80") == ((255, 255, 255), 128 / 255)
    assert parse_colour("#fff8") == ((255, 255, 255), 136 / 255)
    assert parse_colour("rgb(0 0 0 / 0.55)") == ((0, 0, 0), 0.55)
    assert parse_colour("rgba(0, 0, 0, 0.5)") == ((0, 0, 0), 0.5)


def test_contrast_ratio_matches_wcag() -> None:
    # WCAG 2.1 §1.4.3: black on white is 21:1 and equal colours are 1:1, exactly.
    assert contrast_ratio((0, 0, 0), (255, 255, 255)) == pytest.approx(21.0)
    assert contrast_ratio((119, 119, 119), (119, 119, 119)) == pytest.approx(1.0)
    # #777 on white is the textbook 4.48:1 (just under AA); two decimals are what the tools print.
    assert contrast_ratio((119, 119, 119), (255, 255, 255)) == pytest.approx(4.48, abs=0.01)


def test_lightness_is_cie_lab_l_star() -> None:
    # CIE L* (D65): 0 for black, 100 for white. sRGB #777777 has Y = 0.1845, so
    # L* = 116 * Y^(1/3) - 16 = 50.04; the 0.01 tolerance covers the rounding of that computation.
    assert lightness((0, 0, 0)) == pytest.approx(0.0, abs=1e-9)
    assert lightness((255, 255, 255)) == pytest.approx(100.0, abs=1e-6)
    assert lightness((119, 119, 119)) == pytest.approx(50.04, abs=0.01)


# --- rule 1: colours only in tokens.css ------------------------------------------------------


def _raw(path: str, text: str) -> list[str]:
    return [p.message for p in check_raw_colours({Path(path): text})]


def test_raw_colours_are_refused_outside_the_tokens() -> None:
    files = {
        Path("tokens.css"): "--x: #123456;",
        Path("components.css"): ".a { color: #abc; background: rgb(1, 2, 3); }",
        Path("page.html"): '<div style="color: var(--x)">#1 item</div>',
    }
    problems = check_raw_colours(files)
    assert [p.path for p in problems] == [Path("components.css"), Path("components.css")]
    assert "#abc" in problems[0].message


@pytest.mark.parametrize(
    "value",
    [
        "red",
        "oklch(70% 0.1 200)",
        "lab(50% 20 30)",
        "hwb(120 10% 20%)",
        "color(srgb 1 0 0)",
        "color-mix(in srgb, var(--a), white)",
        "hsl(10 50% 50%)",
    ],
)
def test_every_colour_syntax_is_refused_in_css(value: str) -> None:
    # color-mix(..., white) is reported twice (function and keyword): one report is enough.
    assert _raw("a.css", f".a {{ border: 1px solid {value}; }}")


def test_keywords_and_words_that_are_not_colours_pass() -> None:
    css = (
        ".a { color: currentColor; background: transparent; border-color: inherit;"
        ' font-family: "Inter", system-ui; content: "red tan"; grid-template-areas: "top top"; }'
    )
    assert _raw("a.css", css) == []


def test_id_selectors_are_not_colours() -> None:
    assert _raw("a.css", "#face, #add .b, #bed:hover { color: var(--x); }") == []


def test_colours_in_a_style_block_and_in_style_attributes_are_refused() -> None:
    html = (
        "<style>.a { color: #f00; }</style>"
        "<p style='fill:#0f0'>x</p>"
        '<p style="background: rgb(1 2 3)">y</p>'
    )
    assert len(_raw("p.html", html)) == 3


def test_an_svg_named_colour_is_refused_but_none_and_current_colour_are_not() -> None:
    html = '<rect fill="red"/><rect fill="none" stroke="currentColor"/>'
    messages = _raw("page.html", html)
    assert len(messages) == 1
    assert "red" in messages[0]


def test_a_standalone_svg_file_is_checked() -> None:
    assert len(_raw("icon.svg", '<svg><path fill="#000" d="M0 0"/></svg>')) == 1


# --- rule 2: declared vars -------------------------------------------------------------------


def test_undefined_vars_are_reported() -> None:
    tokens = parse_tokens(TOKENS)
    files = {Path("a.css"): ".a { color: var(--text-1); border-color: var(--nope); }"}
    problems = check_undefined_vars(files, tokens)
    assert len(problems) == 1
    assert "--nope" in problems[0].message


def test_comments_neither_declare_nor_use_a_var() -> None:
    tokens = parse_tokens(TOKENS)
    files = {
        Path("a.css"): "/* .x { --ghost-2: 1; } */ .a { color: var(--ghost-2); }",
        Path("b.html"): "<!-- var(--only-in-comment) --><p>x</p>",
    }
    problems = check_undefined_vars(files, tokens)
    assert [p.message for p in problems] == ["var(--ghost-2) is not declared"]


def test_a_var_declared_inline_counts() -> None:
    files = {Path("a.html"): '<p style="--c: 1px; width: var(--c)">x</p>'}
    assert check_undefined_vars(files, {}) == []


# --- rule 3: contrast ------------------------------------------------------------------------


def test_contrast_is_checked_for_every_text_and_surface_pair() -> None:
    tokens = {
        "--bg-0": "#000000",
        "--bg-1": "#777777",
        "--text-1": "#ffffff",
        "--text-3": "#444444",
    }
    problems = check_contrast(
        tokens, surfaces=("--bg-0", "--bg-1"), minimums={"--text-1": 4.5, "--text-3": 3.0}
    )
    messages = [p.message for p in problems]
    # #fff on #777 is 4.48 (< 4.5); #444 on #000 is 2.2 (< 3); #444 on #777 is 2.2 too.
    assert len(problems) == 3
    assert any("--text-1" in m and "--bg-1" in m for m in messages)


def test_a_missing_contrast_token_is_a_problem() -> None:
    problems = check_contrast({}, surfaces=("--bg-0",), minimums={"--text-1": 4.5})
    assert [p.message for p in problems] == [
        "--bg-0 is missing or not a colour",
        "--text-1 is missing or not a colour",
    ]


def test_a_translucent_contrast_token_is_a_problem() -> None:
    tokens = {"--bg-0": "#000000", "--text-1": "#ffffff80"}
    problems = check_contrast(tokens, surfaces=("--bg-0",), minimums={"--text-1": 4.5})
    assert [p.message for p in problems] == ["--text-1 is translucent: contrast is undefined"]


def test_contrast_follows_var_chains_and_stops_on_cycles() -> None:
    tokens = {"--bg-0": "#000000", "--a": "var(--b)", "--b": "#ffffff"}
    assert check_contrast(tokens, surfaces=("--bg-0",), minimums={"--a": 4.5}) == []
    loop = {"--bg-0": "#000000", "--a": "var(--b)", "--b": "var(--a)"}
    assert len(check_contrast(loop, surfaces=("--bg-0",), minimums={"--a": 4.5})) == 1


# --- rule 4: scales --------------------------------------------------------------------------


def test_sequential_scale_must_get_lighter() -> None:
    assert check_sequential(parse_tokens(TOKENS), prefix="--seq-") == []
    darker = {"--seq-0": "#000000", "--seq-1": "#ffffff", "--seq-2": "#808080"}
    assert len(check_sequential(darker, prefix="--seq-")) == 1


def test_sequential_scale_needs_at_least_three_steps() -> None:
    assert len(check_sequential({"--seq-0": "#000"}, prefix="--seq-")) == 1


def test_a_scale_with_a_gap_or_odd_index_is_refused() -> None:
    gap = {"--seq-0": "#000", "--seq-2": "#888", "--seq-3": "#fff"}
    assert len(check_sequential(gap, prefix="--seq-")) == 1
    superscript = {"--seq-0": "#000", "--seq-1": "#888", "--seq-2": "#fff", "--seq-²": "#fff"}
    assert len(check_sequential(superscript, prefix="--seq-")) == 1


def test_diverging_scale_has_its_extreme_in_the_middle_and_even_arms() -> None:
    good = {"--div-0": "#202020", "--div-1": "#808080", "--div-2": "#ffffff"}
    good |= {"--div-3": "#808080", "--div-4": "#202020"}
    assert check_diverging(good, prefix="--div-") == []
    lopsided = good | {"--div-4": "#606060"}
    assert len(check_diverging(lopsided, prefix="--div-")) == 1
    even = {f"--div-{i}": "#808080" for i in range(4)}
    assert len(check_diverging(even, prefix="--div-")) == 1


def test_diverging_scale_with_even_arms_but_no_middle_extreme_is_refused() -> None:
    # Symmetric arms, but the middle is darker than its neighbours on one side only: not monotonic.
    tokens = {"--div-0": "#202020", "--div-1": "#ffffff", "--div-2": "#808080"}
    tokens |= {"--div-3": "#ffffff", "--div-4": "#202020"}
    assert len(check_diverging(tokens, prefix="--div-")) == 1


# --- rule 5: status markup -------------------------------------------------------------------


def _status(html: str) -> int:
    return len(check_status_markup({Path("a.html"): html}))


def test_status_markup_needs_an_icon_and_a_word() -> None:
    good = '<span class="status status--pass"><span class="status__icon">✓</span>Đạt</span>'
    no_icon = '<span class="status status--fail">Không đạt</span>'
    no_word = '<span class="status status--warn"><span class="status__icon">!</span></span>'
    assert _status(good) == 0
    assert _status(no_icon) == 1
    assert _status(no_word) == 1


def test_a_hidden_word_does_not_count() -> None:
    html = (
        '<span class="status status--fail"><span class="status__icon">✕</span>'
        '<span class="sr-only">Không đạt</span></span>'
    )
    assert _status(html) == 1


def test_a_status_on_a_void_element_is_reported() -> None:
    assert _status('<img class="status status--pass" alt="ok">') == 1


# --- rule 6: offline -------------------------------------------------------------------------


def test_nothing_is_loaded_from_the_network() -> None:
    files = {
        Path("a.html"): '<link href="https://fonts.example/x.css"><a href="#top">top</a>',
        Path("b.css"): '@import url("http://cdn.example/y.css"); .a { background: url(z.svg); }',
        Path("c.html"): "<p>See https://example.org in the docs.</p>",
    }
    problems = check_no_remote(files)
    assert [p.path for p in problems] == [Path("a.html"), Path("b.css")]


@pytest.mark.parametrize(
    "html",
    [
        '<script src="//cdn.example/x.js"></script>',
        '<svg><use xlink:href="https://x.example/s.svg#a"/></svg>',
        '<img srcset="a.png 1x, https://x.example/b.png 2x" alt="">',
        '<p style="background: url(//x.example/b.png)">x</p>',
    ],
)
def test_protocol_relative_and_secondary_remote_forms_are_caught(html: str) -> None:
    assert len(check_no_remote({Path("a.html"): html})) == 1


# --- the real token set and the command line -------------------------------------------------


def test_the_project_tokens_meet_every_palette_rule() -> None:
    tokens = parse_tokens((MOCKUPS / "tokens.css").read_text(encoding="utf-8"))
    assert palette_problems(tokens) == []


def test_main_checks_a_directory_and_returns_the_exit_code(tmp_path: Path) -> None:
    tokens = (MOCKUPS / "tokens.css").read_text(encoding="utf-8")
    (tmp_path / "tokens.css").write_text(tokens, encoding="utf-8")
    (tmp_path / "page.html").write_text('<p style="color: var(--text-1)">ok</p>', "utf-8")
    assert main([str(tmp_path)]) == 0
    (tmp_path / "bad.css").write_text(".a { color: #f00; }", encoding="utf-8")
    assert main([str(tmp_path)]) == 1


def test_main_reports_missing_tokens(tmp_path: Path) -> None:
    assert main([str(tmp_path)]) == 1


def test_problem_prints_path_and_message() -> None:
    assert str(Problem(Path("a.css"), "bad")) == "a.css: bad"
