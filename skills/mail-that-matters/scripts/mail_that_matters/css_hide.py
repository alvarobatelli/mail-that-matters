"""What inline styles say about whether text can be seen (the rules of `<style>` are in `css_rules`).

Everything here is a plain function over `(name, value)` declaration pairs, lowercased and in
source order. Nothing runs a browser: a rule is only understood when it is simple enough to be sure
about, and anything else is left alone (the text stays visible).
"""
import re
from functools import lru_cache
from html.parser import HTMLParser

# The bg of an element that paints an image or a gradient: unknown, so no color can be said to match it.
UNKNOWN_BG = "?"

_NAMED_COLORS = {
    "white": "#ffffff", "black": "#000000", "red": "#ff0000", "green": "#008000",
    "blue": "#0000ff", "yellow": "#ffff00", "gray": "#808080", "grey": "#808080",
    "silver": "#c0c0c0", "lime": "#00ff00", "navy": "#000080", "orange": "#ffa500",
}
_HEX = re.compile(r"#([0-9a-f]{3,8})")
_RGB = re.compile(r"rgba?\(\s*([\d.%]+)\s*[, ]\s*([\d.%]+)\s*[, ]\s*([\d.%]+)\s*(?:[,/]\s*([\d.%]+)\s*)?\)")
_NUMBER = re.compile(r"([+-]?(?:\d+\.?\d*|\.\d+))\s*([a-z%]*)")


def _channel(value: str) -> int:
    number = float(value.rstrip("%"))
    return round(number * 2.55) if value.endswith("%") else round(number)


def normalize_color(value: str) -> str | None:
    """A comparable form of a CSS color: '#rrggbb', 'transparent', or None when unknown."""
    value = value.strip().lower()
    if value in _NAMED_COLORS:
        return _NAMED_COLORS[value]
    if value == "transparent":
        return "transparent"
    hexed = _HEX.fullmatch(value)
    if hexed:
        digits = hexed.group(1)
        if len(digits) in (3, 4):
            digits = "".join(ch * 2 for ch in digits[:3])
        return "#" + digits[:6] if len(digits) >= 6 else None
    rgb = _RGB.fullmatch(value)
    if rgb:
        try:
            if rgb.group(4) is not None and float(rgb.group(4).rstrip("%")) == 0:
                return "transparent"
            return "#%02x%02x%02x" % tuple(min(255, _channel(rgb.group(i))) for i in (1, 2, 3))
        except ValueError:
            return None
    return None


def first_color(value: str) -> str | None:
    """The color inside a `background` shorthand such as 'url(x) no-repeat #fff'."""
    for token in re.findall(r"rgba?\([^)]*\)|#[0-9a-f]+|[a-z]+", re.sub(r"url\([^)]*\)", " ", value)):
        color = normalize_color(token)
        if color:
            return color
    return None


def strip_comments(css: str) -> str:
    """Remove `/* ... */` in one pass (an unclosed one runs to the end, as in a browser)."""
    if "/*" not in css:
        return css
    parts, position = [], 0
    while True:
        start = css.find("/*", position)
        if start == -1:
            parts.append(css[position:])
            break
        parts.append(css[position:start])
        end = css.find("*/", start + 2)
        if end == -1:
            break
        position = end + 2
    return " ".join(parts)


def declarations(style: str | None) -> list[tuple[str, str]]:
    """Every `name: value` pair of a style, lowercased, in order."""
    pairs = []
    for part in strip_comments(style or "").split(";"):
        name, sep, value = part.partition(":")
        if sep:
            value = re.sub(r"\s*!\s*important\s*$", "", value.strip().lower())
            pairs.append((name.strip().lower(), re.sub(r"\s+", " ", value)))
    return pairs


def is_zero(value: str) -> bool:
    match = _NUMBER.fullmatch(value)
    return bool(match) and float(match.group(1)) == 0


def near_zero_opacity(value: str) -> bool:
    """opacity 0, or so close to it that nothing shows ("0.02", "2%")."""
    match = _NUMBER.fullmatch(value)
    if not match or match.group(2) not in ("", "%"):
        return False
    number = float(match.group(1)) / (100 if match.group(2) else 1)
    return 0 <= number <= NEAR_ZERO_OPACITY


@lru_cache(maxsize=4096)
def _luminance(color: str) -> float:
    """Relative luminance of '#rrggbb' (WCAG)."""
    channels = []
    for i in (1, 3, 5):
        value = int(color[i:i + 2], 16) / 255
        channels.append(value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def unseen_on(color: str, background: str | None) -> str | None:
    """Why text of `color` cannot be seen on `background`: "same_color", "low_contrast", or None.

    No background set means the page default, white. A color or background this module cannot read, or
    a background that is an image or gradient (UNKNOWN_BG), is never compared: the text stays visible.
    `background` may name several possible backgrounds joined by "|" (see `merge_backgrounds`): the text is
    unseen only when it is unseen on every one of them.
    """
    if color == "transparent":
        return "same_color"
    if color == UNKNOWN_BG:
        return None
    reasons = []
    for each in (background or "#ffffff").split("|"):
        if each == UNKNOWN_BG:
            return None
        reason = _unseen_on_one(color, each)
        if reason is None:
            return None
        reasons.append(reason)
    return reasons[0]


def _unseen_on_one(color: str, background: str) -> str | None:
    if color == background:
        return "same_color"
    light, dark = sorted((_luminance(color), _luminance(background)), reverse=True)
    return "low_contrast" if (light + 0.05) / (dark + 0.05) < LOW_CONTRAST else None


def extremes(colors) -> frozenset:
    """The colors of a set that decide whether text is unseen on all of them: the darkest and the lightest.

    Contrast with a fixed text color shrinks as a background nears that color's luminance, from either side, so
    the backgrounds the text is lost on form one interval: it covers them all exactly when it covers both ends.
    An unreadable background (UNKNOWN_BG) settles the matter on its own, since the text then stays visible.
    """
    colors = set(colors)
    if UNKNOWN_BG in colors:
        return frozenset((UNKNOWN_BG,))
    if len(colors) <= 2:
        return frozenset(colors)
    return frozenset((min(colors, key=lambda c: (_luminance(c), c)), max(colors, key=lambda c: (_luminance(c), c))))


@lru_cache(maxsize=2048)
def merge_backgrounds(base: str | None, painted: frozenset) -> str:
    """The backgrounds an element may sit on when a rule that cannot be pinned to it may also paint it: its own
    or inherited one (the page default, white, when none) and every color such a rule paints. One string, the
    colors joined by "|", so a frame keeps a single `bg`; only the darkest and the lightest are kept (see
    `extremes`), so it never grows. UNKNOWN_BG anywhere makes the whole thing unknown."""
    return "|".join(sorted(extremes(set((base or "#ffffff").split("|")) | painted)))


_UNSET_VALUES = frozenset({"", "none", "inherit", "initial", "unset", "revert", "transparent"})


def background_of(decls) -> str | None:
    """The background an element's own declarations set: '#rrggbb', UNKNOWN_BG when a value is there but
    cannot be read (hsl(), var(), currentColor, a color name we do not list, an image), None when nothing is
    set or it is transparent. The last declaration wins."""
    state = None
    for name, value in decls:
        if name not in ("background", "background-color", "background-image"):
            continue
        if "url(" in value or "gradient(" in value:
            state = UNKNOWN_BG
        elif name == "background-image":
            continue  # `none` or a keyword: the color, if any, stays
        elif value in _UNSET_VALUES:
            state = None
        else:
            state = first_color(value) or UNKNOWN_BG
    return None if state == "transparent" else state


def color_of(decls) -> str | None:
    """The text color the declarations set: '#rrggbb', 'transparent', UNKNOWN_BG for a value that cannot be
    read, None when none is set. The last declaration wins; `inherit`-like values change nothing."""
    state = None
    for name, value in decls:
        if name == "color" and value not in ("inherit", "unset", "initial", "revert", "currentcolor"):
            state = normalize_color(value) or UNKNOWN_BG
    return state


def rule_color(body: str) -> tuple[str, bool] | None:
    """The text color a rule body sets and whether it is `!important`: the last valid declaration, an important
    one outranking any later one that is not. None when the body sets no readable-or-unreadable color."""
    found = None
    for part in strip_comments(body).split(";"):
        name, sep, value = part.partition(":")
        if not sep or name.strip().lower() != "color":
            continue
        important = re.search(r"!\s*important\s*$", value.strip().lower()) is not None
        color = color_of(declarations(f"color:{value}"))
        if color is not None and (found is None or important or not found[1]):
            found = (color, important)
    return found


def paints_image(decls) -> bool:
    """True when the element draws an image or a gradient, so its real background color is unknown."""
    return any(
        name in ("background", "background-image") and ("url(" in value or "gradient(" in value)
        for name, value in decls
    )


def _leading_length(value: str) -> float | None:
    match = _NUMBER.match(value)
    return float(match.group(1)) if match else None


def hide_role(name: str, value: str) -> str | None:
    """What one declaration contributes to hiding: "hide" on its own, or one half of a pair of roles."""
    if (name, value) in (("display", "none"), ("visibility", "hidden"), ("visibility", "collapse")):
        return "hide"
    if name == "opacity" and near_zero_opacity(value):
        return "hide"
    if name in ("text-indent", "left", "top"):
        length = _leading_length(value)
        if length is None or length > -1000:
            return None
        return "hide" if name == "text-indent" else "offscreen"
    if name == "position":
        return "positioned" if value in ("absolute", "fixed") else None
    if name in ("height", "width", "max-height", "max-width"):
        return "zero_extent" if is_zero(value) else None
    if name.startswith("overflow"):
        return "overflow_hidden" if value == "hidden" else None
    return None


def hide_reason(hidden_attr: bool, decls) -> str | None:
    """Why the element itself is invisible, as a key of `removed`, or None.

    Any one declaration is enough: a later invalid value would not undo it in a browser. A zero
    font size is not here: a child can show again, see `own_font_size`.
    """
    if hidden_attr:
        return "hidden_element"
    roles = {hide_role(name, value) for name, value in decls}
    if "hide" in roles or {"positioned", "offscreen"} <= roles or {"zero_extent", "overflow_hidden"} <= roles:
        return "hidden_element"
    return None


_RELATIVE_UNITS = frozenset({"%", "em", "ex", "ch", "ic", "lh", "cap"})

# Text this small cannot be read, so it counts as hidden. Pixels per unit; the relative ones assume the
# browser default of 16px (a message cannot know the size it inherits).
TINY_PX = 1.0
_PX_PER_UNIT = {
    "px": 1.0, "pt": 4 / 3, "pc": 16.0, "in": 96.0, "cm": 96 / 2.54, "mm": 96 / 25.4, "q": 96 / 101.6,
    "em": 16.0, "rem": 16.0, "%": 0.16, "ex": 8.0, "ch": 8.0,
}
# Opacity at or below this is invisible in practice.
NEAR_ZERO_OPACITY = 0.05
# Two colors closer than this contrast ratio cannot be told apart (WCAG asks for 4.5 for readable text).
LOW_CONTRAST = 1.3


def is_tiny(number: float, unit: str) -> bool:
    factor = _PX_PER_UNIT.get(unit)
    return factor is not None and 0 < number * factor <= TINY_PX


def font_size_state(value: str) -> bool | None:
    """True: size zero or too small to read. False: a size above that. None: no size is set (inherit,
    relative, invalid)."""
    value = value.strip()
    if "(" in value:  # calc(0px), clamp(0px, ...): zero only when no digit above zero appears
        if re.match(r"(?:calc|min|max|clamp)\(", value) and not re.search(r"[1-9]", value):
            return True
        return None
    match = _NUMBER.fullmatch(value)
    if match:
        number = float(match.group(1))
        if number == 0 or is_tiny(number, match.group(2)):
            return True
        return None if number < 0 or match.group(2) in _RELATIVE_UNITS else False
    if value in ("inherit", "unset", "revert", "larger", "smaller"):
        return None
    return False if re.fullmatch(r"[a-z-]+", value) else None


def _font_shorthand_state(value: str) -> bool | None:
    """The size inside `font: bold 0/0 serif`. A unitless number above zero is a weight, not a size."""
    for token in value.split():
        size = token.split("/", 1)[0]
        match = _NUMBER.fullmatch(size)
        if match and (match.group(2) or float(match.group(1)) == 0):
            return font_size_state(size)
    return None


def own_font_size(decl_sets, tag: str, attrs: dict[str, list[str]]) -> bool | None:
    """The element's own font size: True zero, False above zero, None not set.

    `decl_sets` holds the declarations of each source (rules, each style attribute); the last valid
    size of a source wins, and when sources disagree the attacker chooses, so zero beats the rest.
    """
    states = []
    for decls in decl_sets:
        state = None
        for name, value in decls:
            if name == "font-size":
                size = font_size_state(value)
            elif name == "font":
                size = _font_shorthand_state(value)
            else:
                continue
            if size is not None:
                state = size
        states.append(state)
    if any(state is True for state in states):
        return True
    if any(state is False for state in states):
        return False
    if tag == "font" and any(re.fullmatch(r"[+-]?\d+", value.strip()) for value in attrs.get("size", ())):
        return False  # <font size="3"> is a real size
    return None


def font_decl_is_valid(name: str, value: str) -> bool:
    if name == "font-size":
        return font_size_state(value) is not None
    return name == "font" and _font_shorthand_state(value) is not None
