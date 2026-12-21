"""Turns an email body into plain text for the AI and keeps what it removed for the detector only.

`SanitizeResult.text` is the only field that may be shown to the AI. `hidden_text` is what the
sender hid (comments, `display:none` blocks, zero-size or same-color text); it goes to
`injection.find_markers` and nowhere else.
"""
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

from . import css_hide as css
from . import css_rules
from .domains import normalize_in_pieces
from .html_stack import DROPPED, HIDDEN, ROOT, TABLE_ONLY_TAGS, VISIBLE, VOID_TAGS, Frame, OpenElements, make_frame
from .safe_html import SafeHTMLParser

INVISIBLE_KEY = "invisible_char"
TRUNCATED_KEY = "truncated"

# Ceilings, so a hostile message cannot make the work grow without bound. The AI only ever sees the
# first MAX_TEXT_CHARS of a message, so what it reads is what the detector scans.
MAX_HTML_CHARS = 512 * 1024
MAX_TEXT_CHARS = 200_000

BLOCK_TAGS = frozenset(
    "address article aside blockquote body dd details div dl dt fieldset figcaption figure "
    "footer form h1 h2 h3 h4 h5 h6 header hr html li main nav ol p pre section table tbody "
    "tfoot thead tr ul".split()
)
CELL_TAGS = frozenset({"td", "th"})
DROPPED_TAGS = frozenset({"script", "style"})  # code, not prose: not even kept for the detector
# Elements a browser does not draw by default (a `<dialog>` is hidden unless it has `open`).
HIDDEN_TAGS = frozenset("head template title iframe noembed noframes datalist rp".split())

_EXPLICIT_INVISIBLE = {
    chr(c)
    for c in (*range(0x200B, 0x2010), *range(0x202A, 0x202F), *range(0x2060, 0x2065),
              *range(0x2066, 0x206A), 0xFEFF)
}


@dataclass
class SanitizeResult:
    text: str
    removed: dict[str, int] = field(default_factory=dict)
    hidden_text: str = field(default="", repr=False)


def strip_invisible(text: str) -> tuple[str, int]:
    """Drop zero-width, bidi-control, other format characters and lone surrogates (a codec such as
    `unicode_escape` can make them; JSON output cannot encode them), then NFKC-normalize."""
    if text.isascii():
        return text, 0
    kept = []
    dropped = 0
    for char in text:
        if char not in "\t\n\r" and (char in _EXPLICIT_INVISIBLE or unicodedata.category(char) in ("Cf", "Cs")):
            dropped += 1
        else:
            kept.append(char)
    return normalize_in_pieces("NFKC", "".join(kept)), dropped


class _TextBuilder(SafeHTMLParser):
    """Walks the tags with an explicit stack, so nesting depth never reaches the recursion limit."""

    def __init__(self, rules: css_rules.StyleRules):
        super().__init__(convert_charrefs=True)
        self.rules = rules
        self.visible: list[str] = []
        self.hidden: list[str] = []
        self.removed: Counter = Counter()
        self.stack = OpenElements(self._implicit_root())

    def _implicit_root(self) -> Frame:
        """A browser opens `<html>` and `<body>` even when the message never writes them, and the rules for those
        tags apply: a page without a `<body>` still sits on the body's background. With no rules, plain ROOT."""
        if not self.rules:
            return ROOT
        html = self._frame_for("html", {}, ROOT)
        root = self._frame_for("body", {}, html)
        root.tag = ""
        return root

    def _emit(self, mode: int, piece: str) -> None:
        if mode == VISIBLE:
            self.visible.append(piece)
        elif mode == HIDDEN:
            self.hidden.append(piece)

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            while self.stack.has("head"):  # an unclosed <head> ends where <body> begins
                self._after_pop(self.stack.pop())
        if tag in TABLE_ONLY_TAGS and not self.stack.has("table"):
            return  # browsers drop a stray <td>, <tr> ... outside a table
        for closed in self.stack.implied_closes(tag):
            self._after_pop(closed)
        parent = self.stack.top
        if tag in VOID_TAGS:
            if tag in ("br", "hr"):
                self._emit(parent.mode, "\n")
            return
        frame = self._frame_for(tag, _attr_lists(attrs), parent)
        if parent.mode == VISIBLE and frame.mode == HIDDEN:
            self.hidden.append("\n")
        self.stack.push(frame)
        if tag in BLOCK_TAGS:
            self._emit(frame.mode, "\n")
        elif tag in CELL_TAGS:
            self._emit(frame.mode, " ")

    def handle_startendtag(self, tag, attrs):
        # Browsers ignore the slash on a non-void tag, so `<div style=...hidden.../>` still opens it.
        self.handle_starttag(tag, attrs)

    def _frame_for(self, tag: str, attrs: dict[str, list[str]], parent: Frame) -> Frame:
        if parent.mode == DROPPED or tag in DROPPED_TAGS:
            return Frame(tag, DROPPED, parent.bg, parent.color)
        if tag in HIDDEN_TAGS or (tag == "dialog" and "open" not in attrs):
            return make_frame(tag, parent, parent.bg, parent.color, True, None)
        # A browser keeps the first of two identical attributes. The sender picks which one comes
        # first, so the element is hidden when any of them hides it; colors come from the first.
        styles = [css.declarations(value) for value in attrs.get("style", ())]
        matched = self.rules.lookup(tag, attrs)
        rule_decls = matched.decls
        all_decls = rule_decls + [decl for decls in styles for decl in decls]
        decls = styles[0] if styles else []
        own_bg = self._own_background(tag, attrs, matched, decls, all_decls, parent)
        own_color = self._own_color(tag, attrs, matched, decls)
        bg = own_bg or parent.bg
        color = own_color or parent.color
        reason = css.hide_reason("hidden" in attrs, all_decls)
        own_font = css.own_font_size([rule_decls, *styles], tag, attrs)
        if parent.mode == VISIBLE:
            if reason:
                self.removed[reason] += 1  # counted once, at the outermost hidden element
            elif own_font:
                self.removed["zero_font"] += 1
        return make_frame(tag, parent, bg, color, reason is not None, own_font)

    @staticmethod
    def _own_color(tag, attrs, matched, decls) -> str | None:
        """The text color of this element itself. An inline one beats a rule's, unless the rule says
        `!important`; both beat the `color` attribute of `<font>`."""
        inline = css.color_of(decls)
        chosen = matched.color if matched.color and (matched.important or inline is None) else inline
        if chosen is None and tag == "font" and "color" in attrs:
            chosen = css.normalize_color(attrs["color"][0]) or css.UNKNOWN_BG
        return chosen

    @staticmethod
    def _own_background(tag, attrs, matched, decls, all_decls, parent) -> str | None:
        """The background this element sits on by itself: a color, UNKNOWN_BG when something paints it that cannot
        be compared (an image, a value we cannot read), None when nothing does. A rule that cannot be pinned to
        this element but may paint it adds its color to the ones the text is judged against."""
        if css.paints_image(all_decls) or "background" in attrs or css.UNKNOWN_BG in matched.painted:
            return css.UNKNOWN_BG
        own_bg = css.background_of(matched.decls + decls)
        if own_bg is None and "bgcolor" in attrs:
            own_bg = css.normalize_color(attrs["bgcolor"][0]) or css.UNKNOWN_BG
        own_bg = None if own_bg == "transparent" else own_bg
        if matched.painted:
            return css.merge_backgrounds(own_bg or parent.bg, matched.painted)
        return own_bg

    def _after_pop(self, frame: Frame) -> None:
        if frame.tag in BLOCK_TAGS:
            self._emit(frame.mode, "\n")
        if frame.mode == HIDDEN and self.stack.top.mode == VISIBLE:
            self.hidden.append("\n")

    def handle_endtag(self, tag):
        if tag in VOID_TAGS or tag in ("body", "html"):  # browsers never close the page on these
            return
        for frame in self.stack.close(tag):
            self._after_pop(frame)

    def handle_data(self, data):
        # Whitespace in the source is one space; only block tags and <br> break lines.
        piece = re.sub(r"\s+", " ", data)
        top = self.stack.top
        if top.mode == VISIBLE and top.faded and piece.strip():
            # Text the reader cannot see against the background it sits on: judged here, per text, with the
            # color and background this very element has (a child may paint its own and show again).
            if not top.fade_token[0]:
                top.fade_token[0] = True
                self.removed[top.faded] += 1
            self.hidden.append(piece)
            return
        self._emit(top.mode, piece)

    def handle_comment(self, data):
        self.removed["comment"] += 1
        self.hidden.append(f"\n{data}\n")

    def unknown_decl(self, data):
        self.removed["comment"] += 1
        self.hidden.append(f"\n{data}\n")


def _tidy(text: str) -> str:
    """One space between words, one newline between blocks, no blank lines."""
    lines = (line.strip() for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def _close_open_comment(html: str) -> str:
    """Older Python versions hand an unclosed `<!--` to us as text; a browser hides it."""
    start = html.rfind("<!--")
    if start != -1 and "-->" not in html[start + 4:] and "--!>" not in html[start + 4:]:
        return html + "-->"
    return html


def _attr_lists(attrs) -> dict[str, list[str]]:
    """Every value of every attribute, in source order (a repeated attribute keeps all its values)."""
    named: dict[str, list[str]] = {}
    for name, value in attrs:
        named.setdefault(name, []).append(value or "")
    return named


def html_to_text(html: str) -> SanitizeResult:
    truncated = len(html) > MAX_HTML_CHARS
    html = _close_open_comment(html[:MAX_HTML_CHARS])
    builder = _TextBuilder(css_rules.collect_rules(html))
    builder.feed(html)
    builder.close()
    if truncated:
        builder.removed[TRUNCATED_KEY] += 1
    removed = {key: count for key, count in builder.removed.items() if count}
    return SanitizeResult(_tidy("".join(builder.visible)), removed, _tidy("".join(builder.hidden)))


def _leaf_parts(msg):
    """The non-multipart parts of a message in order, never entering a forwarded message."""
    pending = [msg]
    while pending:
        part = pending.pop()
        if part.get_content_maintype() == "message":
            continue
        if part.is_multipart():
            pending.extend(reversed(part.get_payload()))
        else:
            yield part


def _decode(part) -> str:
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    try:
        text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    except (LookupError, ValueError):
        # Unknown name, a codec that is not a text codec (idna, punycode, undefined) or a NUL in the name.
        text = payload.decode("utf-8", errors="replace")
    # `errors="replace"` does not stop a codec that itself produces lone surrogates (`unicode_escape`).
    return text.encode("utf-8", "replace").decode("utf-8")


def disposition(part) -> str | None:
    """The part's Content-Disposition, or "attachment" when the header cannot be parsed (a hostile one: the
    part is then never read as the body)."""
    try:
        return part.get_content_disposition()
    except Exception:
        return "attachment"


def filename(part) -> str:
    """The part's file name, or "" when there is none or the header cannot be parsed."""
    try:
        return part.get_filename() or ""
    except Exception:
        return ""


def _body_parts(msg):
    """The first inline text/plain part and the first inline text/html part, or None."""
    plain = html = None
    for part in _leaf_parts(msg):
        if disposition(part) == "attachment":
            continue
        kind = part.get_content_type()
        if kind == "text/plain" and plain is None:
            plain = part
        elif kind == "text/html" and html is None:
            html = part
    return plain, html


def html_source(msg) -> str:
    """The raw HTML of the first inline text/html part ("" when there is none). For the link check only:
    never show it to the AI."""
    _, html = _body_parts(msg)
    return _decode(html) if html is not None else ""


def leaf_parts(msg):
    """The non-multipart parts in order, iteratively and never entering a forwarded message."""
    return _leaf_parts(msg)


def message_text(msg) -> SanitizeResult:
    """The text of a message body, ready for the AI: text/plain if present, else text/html."""
    plain, html = _body_parts(msg)
    plain_text = _decode(plain) if plain is not None else ""
    if plain_text.strip():
        result = SanitizeResult(plain_text)
    elif html is not None:
        result = html_to_text(_decode(html))
    else:
        return SanitizeResult("")
    removed = dict(result.removed)
    if len(result.text) > MAX_TEXT_CHARS or len(result.hidden_text) > MAX_TEXT_CHARS:
        removed[TRUNCATED_KEY] = 1
    text, count = strip_invisible(result.text[:MAX_TEXT_CHARS])
    hidden, _ = strip_invisible(result.hidden_text[:MAX_TEXT_CHARS])
    if count:
        removed[INVISIBLE_KEY] = count
    return SanitizeResult(text, removed, hidden)
