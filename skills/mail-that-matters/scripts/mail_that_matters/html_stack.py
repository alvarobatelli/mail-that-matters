"""The stack of open HTML elements, closed the way a browser closes them.

A hidden element must stay hidden until a browser would close it. The one that matters is the stray
end tag: `</span>` does not close a `<span>` that sits below an open `<div>`, and `</div>` does not
reach out of a `<td>`. An end tag that a browser would ignore must not end a hidden element here,
or text the user never sees would flow into the visible text.

The rules are the HTML parsing spec's "any other end tag" and "has an element in scope" steps, kept
O(1) per end tag with index lists, so a hostile document cannot make closing quadratic.
"""
from . import css_hide as css

# Where the text of an element goes.
VISIBLE, HIDDEN, DROPPED = 0, 1, 2

VOID_TAGS = frozenset("area base br col embed hr img input link meta param source track wbr".split())

# The spec's "special" elements: an end tag for an ordinary element (span, b, font ...) is ignored
# when one of these sits between it and the element it would close.
SPECIAL_TAGS = frozenset(
    "address applet area article aside base basefont bgsound blockquote body br button caption center "
    "col colgroup dd details dir div dl dt embed fieldset figcaption figure footer form frame frameset "
    "h1 h2 h3 h4 h5 h6 head header hgroup hr html iframe img input keygen li link listing main marquee "
    "menu meta nav noembed noframes noscript object ol p param plaintext pre script search section "
    "select source style summary table tbody td template textarea tfoot th thead title tr track ul wbr "
    "xmp".split()
)
_SCOPE = frozenset("applet caption html table td th marquee object template".split())
# The elements an end tag may not reach across, by kind of end tag.
BARRIER_SETS = {
    "scope": _SCOPE,
    "list": _SCOPE | {"ol", "ul"},
    "button": _SCOPE | {"button"},
    "table": frozenset({"html", "table", "template"}),
}
_TABLE_PARTS = frozenset("table caption colgroup tbody td tfoot th thead tr".split())
# Elements a browser opens again after an enclosing element closed them (`<b>` inside `<div>`),
# and the ones that stop that (a table cell forgets the formatting elements inside it).
FORMATTING_TAGS = frozenset("a b big code em font i nobr s small strike strong tt u".split())
MARKER_TAGS = frozenset("applet caption marquee object td template th".split())
# Start tags a browser throws away when no table is open.
TABLE_ONLY_TAGS = frozenset("caption col colgroup tbody td tfoot th thead tr".split())
MAX_IDENTICAL = 3  # identical formatting elements a browser reopens
MAX_PLAIN = 16  # reopened formatting elements that hide nothing
MAX_REOPENED = 32  # all reopened elements; far beyond any real message


_ITEMS = frozenset({"li", "dd", "dt"})
_ITEM_PASSES = frozenset({"address", "div", "p"})  # a new <li> reaches through these to the old one
_HEADINGS = frozenset("h1 h2 h3 h4 h5 h6".split())
_CLOSES_P = frozenset(
    "address article aside blockquote center details dir div dl fieldset figcaption figure footer form "
    "h1 h2 h3 h4 h5 h6 header hgroup hr li dd dt listing main menu nav ol p pre section summary ul xmp".split()
)
_ROWS = ("td", "th", "tr")
_SECTIONS = ("tbody", "thead", "tfoot")
_IMPLIED_BY = {
    "li": ("li",), "dd": ("dd", "dt"), "dt": ("dd", "dt"),
    "td": ("td", "th"), "th": ("td", "th"), "tr": _ROWS,
    "tbody": _ROWS + _SECTIONS, "thead": _ROWS + _SECTIONS, "tfoot": _ROWS + _SECTIONS,
}


def _barrier_kind(tag: str) -> str:
    if tag in _TABLE_PARTS:
        return "table"
    return {"li": "list", "p": "button"}.get(tag, "scope")


class Frame:
    """An open element: what it is, where its text goes, and the state it passes to its children.

    `hides` is True for an element hidden by its own attributes (display:none, hidden ...). `hard` is
    True when it or an ancestor is hidden that way: nothing inside can show again. `zero` is the
    inherited font size being zero, which a descendant with a font size of its own undoes (MJML and
    other responsive templates set `font-size:0` on a cell and a real size on the block inside).
    `own_font` is the element's own font size: True zero, False above zero, None not set.
    `faded` is why the text of this very element cannot be seen against the background it sits on
    ("same_color", "low_contrast") or None; a child that paints its own background or color is judged
    again. `fade_token` is shared by an element and the children that inherit its fade, so a run of
    hidden text counts once.
    """

    __slots__ = ("tag", "mode", "bg", "color", "hides", "hard", "zero", "own_font", "faded", "fade_token")

    def __init__(self, tag: str, mode: int, bg: str | None, color: str | None, hides: bool = False,
                 hard: bool = False, zero: bool = False, own_font: bool | None = None,
                 faded: str | None = None, fade_token: list | None = None):
        self.tag, self.mode, self.bg, self.color, self.hides = tag, mode, bg, color, hides
        self.hard, self.zero, self.own_font = hard, zero, own_font
        self.faded, self.fade_token = faded, fade_token


ROOT = Frame("", VISIBLE, None, None)


def make_frame(tag: str, parent: Frame, bg: str | None, color: str | None, hides: bool,
               own_font: bool | None) -> Frame:
    """The frame of a child element, with its text mode worked out from the parent's state."""
    if parent.mode == DROPPED:
        return Frame(tag, DROPPED, bg, color)
    hard = hides or parent.hard
    zero = parent.zero if own_font is None else own_font
    faded = css.unseen_on(color, bg) if color else None
    token = None
    if faded:
        token = parent.fade_token if parent.faded == faded else [False]
    return Frame(tag, HIDDEN if hard or zero else VISIBLE, bg, color, hides, hard, zero, own_font, faded, token)


class OpenElements:
    def __init__(self, root: Frame = ROOT):
        self._root = root  # what the stack's `top` is when nothing is open: the implicit <html><body>
        self._frames: list[Frame] = []
        self._where: dict[str, list[int]] = {}  # tag -> its positions in the stack, innermost last
        self._barriers: dict[str, list[int]] = {name: [] for name in BARRIER_SETS}
        self._special: list[int] = []
        self._stoppers: list[int] = []  # special elements that stop an implied `</li>`

    @property
    def top(self) -> Frame:
        return self._frames[-1] if self._frames else self._root

    def has(self, tag: str) -> bool:
        return bool(self._where.get(tag))

    def push(self, frame: Frame) -> None:
        position = len(self._frames)
        self._frames.append(frame)
        self._where.setdefault(frame.tag, []).append(position)
        for name, tags in BARRIER_SETS.items():
            if frame.tag in tags:
                self._barriers[name].append(position)
        if frame.tag in SPECIAL_TAGS:
            self._special.append(position)
            if frame.tag not in _ITEM_PASSES:
                self._stoppers.append(position)

    def pop(self) -> Frame:
        frame = self._frames.pop()
        position = len(self._frames)
        positions = self._where[frame.tag]
        positions.pop()
        if not positions:
            del self._where[frame.tag]
        for indexes in (*self._barriers.values(), self._special, self._stoppers):
            if indexes and indexes[-1] == position:
                indexes.pop()
        return frame

    def _match(self, tag: str, implied: bool = False) -> int | None:
        positions = self._where.get(tag)
        if not positions:
            return None
        position = positions[-1]
        if implied and tag in _ITEMS:
            blocked = self._stoppers
        else:
            blocked = self._barriers[_barrier_kind(tag)] if tag in SPECIAL_TAGS else self._special
        return None if blocked and blocked[-1] > position else position

    def implied_closes(self, tag: str) -> list[Frame]:
        """What a start tag closes by itself: `<p>` ends an open `<p>`, `<li>` an open `<li>` ..."""
        names = list(_IMPLIED_BY.get(tag, ()))
        if tag in _CLOSES_P:
            names.insert(0, "p")
        if tag in _HEADINGS and self.top.tag in _HEADINGS:
            names.append(self.top.tag)
        closed: list[Frame] = []
        for name in names:
            closed += self.close(name, implied=True)
        return closed

    def close(self, tag: str, implied: bool = False) -> list[Frame]:
        """Apply an end tag. Returns the elements it closed, innermost first (none if it is ignored).

        Formatting elements (`<b>`, `<font>`, `<a>` ...) swept up by the end tag of an element
        around them are opened again right after, as a browser does, so a hidden `<font>` keeps
        hiding what follows until its own end tag.
        """
        position = self._match(tag, implied)
        closed = []
        while position is not None and len(self._frames) > position:
            closed.append(self.pop())
        for frame in self._reopened(closed):
            self.push(make_frame(frame.tag, self.top, frame.bg, frame.color, frame.hides, frame.own_font))
        return closed

    @staticmethod
    def _reopened(closed: list[Frame]) -> list[Frame]:
        """The formatting elements to open again, outermost first.

        Like a browser's "Noah's Ark" rule, at most three identical ones are kept (innermost win), so a
        hostile run of `<div><b><div><b>...` cannot make every end tag reopen thousands of elements.
        Elements that hide themselves are not dropped for the cap on plain ones, only for the hard cap.
        """
        again: list[Frame] = []
        seen: dict[tuple, int] = {}
        plain = 0
        for frame in closed[:-1]:  # innermost first; the last one is the element the end tag named
            if frame.tag in MARKER_TAGS:
                again, seen, plain = [], {}, 0  # a table cell or similar forgets what is inside it
            elif frame.tag in FORMATTING_TAGS and frame.mode != DROPPED:
                key = (frame.tag, frame.hides, frame.own_font, frame.bg, frame.color)
                if (seen.get(key, 0) >= MAX_IDENTICAL or len(again) >= MAX_REOPENED
                        or (not frame.hides and plain >= MAX_PLAIN)):
                    continue
                seen[key] = seen.get(key, 0) + 1
                plain += not frame.hides
                again.append(frame)
        return again[::-1]
