"""The `<style>` rules this program understands, and what they say about one element.

A rule is understood when its selector is one `.class`, `#id`, `tag` or `*`: its hiding, font, color and
background declarations are kept per selector. A rule with a selector that cannot be pinned to an element
(`.card td`, `:root`, `[x]`, `a:hover` ...) is not resolved, but a background it paints is remembered, so the
text on it is judged against every color such rules may paint and not given up on.
Nothing runs a browser: anything not simple enough to be sure about is left alone (the text stays visible).
"""
import re
from typing import NamedTuple

from . import css_hide as css
from .safe_html import SafeHTMLParser

MAX_CSS_CHARS = 512 * 1024  # as much as the HTML itself (sanitize.MAX_HTML_CHARS): no padding can push a rule out
MAX_CACHE_ENTRIES = 4096

_RELEVANT = frozenset(
    "display visibility opacity text-indent position left top height width max-height max-width "
    "font-size font overflow overflow-x overflow-y background background-color background-image".split()
)
_SIMPLE_SELECTOR = re.compile(r"\*|[.#]?[a-z_][\w-]*")
_BRACES = re.compile(r"[{}]")
# Pseudo-classes and pseudo-elements that paint nothing behind the text of an element at rest.
_NOT_RESTING = frozenset(
    "hover active focus focus-within focus-visible target selection before after first-line first-letter "
    "placeholder marker backdrop".split()
)


class Matched(NamedTuple):
    """What the rules say about one element: its declarations (in cascade order), the color a rule gives it
    (and whether `!important`), and the backgrounds unresolved rules may paint on it."""

    decls: list
    color: str | None
    important: bool
    painted: frozenset


def _block_end(css_text: str, start: int) -> int:
    """The index just after the `}` that closes the block opened just before `start`."""
    depth, position = 1, start
    while depth:
        found = _BRACES.search(css_text, position)
        if not found:
            return len(css_text)
        depth += 1 if found.group() == "{" else -1
        position = found.end()
    return position


class _KeyDecls:
    """What the rules of one selector say, boiled down so its size never grows with the stylesheet.

    Hiding is "any one declaration is enough", so only the first declaration of each hiding role is
    kept (a role is one half of a pair such as position:absolute plus left:-9999px). A font size is
    "last valid one wins", so only that one is kept; the same for each of the three background properties
    and for the text color (an `!important` one outranks a later one that is not).
    At most ten declarations per selector.
    """

    __slots__ = ("by_role", "font", "background", "color")

    def __init__(self):
        self.by_role: dict[str, tuple[str, str]] = {}
        self.font: tuple[str, str] | None = None
        self.background: dict[str, tuple[str, str]] = {}
        self.color: tuple[str, bool] | None = None

    def add(self, decl: tuple[str, str]) -> None:
        if decl[0].startswith("background"):
            self.background.pop(decl[0], None)  # re-added last: the order is the order of precedence
            self.background[decl[0]] = decl
            return
        if css.font_decl_is_valid(*decl):
            self.font = decl
            return
        role = css.hide_role(*decl)
        if role is not None and role not in self.by_role:
            self.by_role[role] = decl

    def add_color(self, color: tuple[str, bool]) -> None:
        if self.color is None or color[1] or not self.color[1]:
            self.color = color

    def declarations(self) -> list[tuple[str, str]]:
        return [*self.by_role.values(), *([self.font] if self.font else []), *self.background.values()]


class StyleRules:
    """Hiding-, color- and background-relevant declarations of rules whose selector is one `.class`, `#id`, `tag` or `*`."""

    def __init__(self):
        self._by_key: dict[str, _KeyDecls] = {}
        self._cache: dict[tuple, Matched] = {}
        # Backgrounds painted through a selector this class does not resolve (`.card td`): by the names the
        # selector ends on, and the ones with no name at all (`:root`, `*>*`, `[x]`) that may reach anything.
        # Only the darkest and the lightest color of each are kept (`css.extremes`), so they stay tiny.
        self._painted_by_name: dict[str, frozenset] = {}
        self._painted_anywhere: frozenset = frozenset()

    def __bool__(self) -> bool:
        return bool(self._by_key or self._painted_by_name or self._painted_anywhere)

    def add_stylesheet(self, css_text: str) -> None:
        css_text = css.strip_comments(css_text)
        position = 0
        while True:
            brace = css_text.find("{", position)
            if brace == -1:
                break
            end = _block_end(css_text, brace + 1)
            # Text before the selector may be finished statements such as `@import url(x);`.
            selector = css_text[position:brace].rsplit(";", 1)[-1].strip().lower()
            body = css_text[brace + 1:end - 1]
            position = end
            if not selector.startswith("@"):  # a @media block holds rules that apply only sometimes
                self._add_rule(selector, body)
        self._cache.clear()

    def _add_rule(self, selector: str, body: str) -> None:
        wanted = [decl for decl in css.declarations(body) if decl[0] in _RELEVANT]
        color = css.rule_color(body) if "color" in body else None
        backgrounds = [decl for decl in wanted if decl[0].startswith("background")]
        for part in selector.split(","):
            part = part.strip()
            if (wanted or color) and _SIMPLE_SELECTOR.fullmatch(part):
                entry = self._by_key.setdefault(part, _KeyDecls())
                for decl in wanted:
                    entry.add(decl)
                if color:
                    entry.add_color(color)
            elif backgrounds:
                self._note_unresolved(part, css.background_of(backgrounds))

    def _note_unresolved(self, selector: str, painted: str | None) -> None:
        """A background painted by `.card td`, `:root` ...: remember its color under the names of the element
        it ends on (or anywhere, when it names none). A rule that paints nothing, or only when hovered, is no
        background at all."""
        if painted is None:
            return
        last = re.split(r"[\s>+~]+", selector)[-1]
        if _NOT_RESTING.intersection(re.findall(r"::?([\w-]+)", last)):
            return
        last = re.sub(r"\[[^\]]*\]|::?[\w-]+(?:\([^)]*\))?", "", last)
        names = re.findall(r"[.#]?[a-z_][\w-]*", last)
        if not names:
            self._painted_anywhere = css.extremes(self._painted_anywhere | {painted})
        for name in names:
            self._painted_by_name[name] = css.extremes(self._painted_by_name.get(name, frozenset()) | {painted})

    def lookup(self, tag: str, attrs: dict[str, list[str]]) -> Matched:
        """What the rules say about an element, cached per (tag, classes, ids)."""
        classes = tuple(sorted(set(" ".join(attrs.get("class", ())).lower().split())))
        ids = tuple(sorted({name.strip().lower() for name in attrs.get("id", ())}))
        key = (tag, classes, ids)
        found = self._cache.get(key)
        if found is None:
            found = self._match(tag, classes, ids)
            if len(self._cache) < MAX_CACHE_ENTRIES:
                self._cache[key] = found
        return found

    def _match(self, tag: str, classes: tuple, ids: tuple) -> Matched:
        names = ["*", tag, *("." + name for name in classes), *("#" + name for name in ids)]
        entries = [self._by_key[name] for name in names if name in self._by_key]
        color, important = None, False
        for entry in entries:  # lowest specificity first: a later rule wins, an important one outranks the rest
            if entry.color and (entry.color[1] or not important):
                color, important = entry.color
        painted = set(self._painted_anywhere)
        for name in (tag, *names[2:]):
            painted.update(self._painted_by_name.get(name, ()))
        return Matched([decl for entry in entries for decl in entry.declarations()], color, important,
                       css.extremes(painted))


class _StyleCollector(SafeHTMLParser):
    """Collects the text of the `<style>` elements that apply to a screen."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.chunks: list[str] = []
        self._size = 0
        self._inside = False

    def handle_starttag(self, tag, attrs):
        if tag == "style":
            media = (dict(attrs).get("media") or "all").strip().lower()
            self._inside = media in ("all", "screen", "")

    def handle_endtag(self, tag):
        if tag == "style":
            self._inside = False

    def handle_data(self, data):
        if self._inside and self._size < MAX_CSS_CHARS:
            self.chunks.append(data[:MAX_CSS_CHARS - self._size])
            self._size += len(data)


def collect_rules(html: str) -> StyleRules:
    """The simple rules of every `<style>` element in the document, wherever it sits."""
    rules = StyleRules()
    if "<style" not in html.lower():
        return rules
    collector = _StyleCollector()
    collector.feed(html)
    collector.close()
    for chunk in collector.chunks:
        rules.add_stylesheet(chunk)
    return rules
