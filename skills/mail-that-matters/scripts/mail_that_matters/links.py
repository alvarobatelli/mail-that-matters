"""The real domains behind the links of a message. Reads text only: nothing is ever fetched or opened.

Only `http` and `https` links count. A link whose visible text names one site while the address goes to
another (`mismatch`) is the classic phishing shape, and so is a host written in punycode (`punycode`).
"""
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import unquote

from .domains import MAX_DOMAIN_CHARS, org_domain, punycode_domain
from .safe_html import SafeHTMLParser
from .sanitize import MAX_HTML_CHARS, MAX_TEXT_CHARS

MAX_LINKS = 500
MAX_LINK_TEXT = 200
MAX_ANCHORS = 10 * MAX_LINKS  # anchors read before deduplication, so repeats cannot crowd out new links

_URL_IN_TEXT = re.compile(r"(?<![\w@.-])(?:https?://|www\.)[^\s<>\"'`]+", re.IGNORECASE)
_TRAILING_PUNCTUATION = ".,;:!?)]}>'\""
_TEXT_EDGES = _TRAILING_PUNCTUATION + "\u203a\u00bb\u2026\u2039\u00ab([{<\u00a0 \t"  # what may wrap an address
_CONTROL = re.compile(r"[\x00-\x20\x7f]+")
_SCHEME = re.compile(r"(?:https?:/*|//+)", re.IGNORECASE)  # `http:x`, `https:///x` and scheme-relative `//x`
_GENERIC_SECOND_LEVEL = frozenset("co com net org gov edu ac".split())
_BARE_ADDRESS = re.compile(r"^(?:[^\W_][\w-]*\.)+[^\W\d_]{2,24}(?::\d{1,5})?(?:[/?#]\S*)?$")
_FILE_EXTENSIONS = frozenset(
    "pdf doc docx xls xlsx ppt pptx zip rar txt csv png jpg jpeg gif htm html exe xml json".split()
)


@dataclass(frozen=True)
class Link:
    text: str  # what the reader sees
    href_domain: str  # where the link really goes (lowercase host, no port, no userinfo)
    text_domain: str | None  # the host the visible text names, when the text looks like an address
    mismatch: bool  # text_domain exists and belongs to a different organisation than href_domain
    punycode: bool  # some label of href_domain is written as `xn--...`


def _host_of(url: str) -> str:
    """Host of an http(s) URL the way a browser reads it; "" when there is none or it is not http(s).

    Parsed by hand, never raising: whitespace and control characters vanish, `\\` acts as `/`, any run
    of slashes (even none) follows `http:` or `https:`, a leading `//` means https, the userinfo
    (everything up to the last `@` of the authority) and the port are dropped, and the host is
    percent-decoded.
    """
    url = _CONTROL.sub("", url).replace("\\", "/")
    start = _SCHEME.match(url)
    if not start:
        return ""
    authority = re.split(r"[/?#]", url[start.end():], maxsplit=1)[0].rpartition("@")[2]
    if authority.startswith("["):
        host, closed, _ = authority[1:].partition("]")
        host = host if closed else ""
    else:
        host = authority.partition(":")[0]
    host = _CONTROL.sub("", unquote(host)).lower().rstrip(".")
    return punycode_domain(host[: MAX_DOMAIN_CHARS + 1])[:MAX_DOMAIN_CHARS] if host else ""


def _with_scheme(url: str) -> str:
    """URLs written in prose may start at `www.`; a browser would open them as http."""
    return "http://" + url if url[:4].lower() == "www." else url


def _text_host(text: str) -> str | None:
    """Host named by visible link text: the first URL inside it, or the whole text when it is a bare address."""
    match = _URL_IN_TEXT.search(text)
    if match:
        return _host_of(_with_scheme(match.group(0).rstrip(_TRAILING_PUNCTUATION))) or None
    candidate = text.strip(_TEXT_EDGES)
    if _BARE_ADDRESS.match(candidate):
        host = re.split(r"[/?#:]", candidate, maxsplit=1)[0].lower()
        if host.rsplit(".", 1)[-1] not in _FILE_EXTENSIONS:
            return punycode_domain(host) or None
    return None


def _same_site(first: str, second: str) -> bool:
    """Equal hosts, one a label-boundary subdomain of the other, or hosts sharing a real organisation.

    The organisational domain of a host under a bare registry such as `co.za` is the registry itself,
    which unrelated parties share, so it proves nothing.
    """
    if first == second or first.endswith("." + second) or second.endswith("." + first):
        return True
    org = org_domain(first)
    if org != org_domain(second):
        return False
    labels = org.split(".")
    return not (len(labels) == 2 and labels[0] in _GENERIC_SECOND_LEVEL and len(labels[1]) == 2)


def _make_link(text: str, href: str) -> Link | None:
    host = _host_of(href)
    if not host:
        return None
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    text = " ".join(text.split())[:MAX_LINK_TEXT]
    text_domain = _text_host(text)
    mismatch = text_domain is not None and not _same_site(text_domain, host)
    return Link(text, host, text_domain, mismatch, any(label.startswith("xn--") for label in host.split(".")))


class _AnchorCollector(SafeHTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[str, str]] = []  # (visible text, href)
        self._href: str | None = None
        self._text: list[str] = []
        self._skip = 0  # depth inside script or style

    def _close(self) -> None:
        if self._href is not None and len(self.found) < MAX_ANCHORS:
            self.found.append(("".join(self._text), self._href))
        self._href, self._text = None, []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "a":
            self._close()
            self._href = next((value for name, value in attrs if name == "href"), None) or None  # first wins

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "a":
            self._close()

    def handle_data(self, data):
        if self._href is not None and not self._skip:
            self._text.append(data)

    def finish(self) -> list[tuple[str, str]]:
        self._close()
        return self.found


def _html_anchors(html: str) -> list[tuple[str, str]]:
    parser = _AnchorCollector()
    try:
        parser.feed(html[:MAX_HTML_CHARS])
        parser.close()
    except Exception:  # a malformed page keeps the anchors read so far
        pass
    return parser.finish()


def _text_urls(text: str) -> list[tuple[str, str]]:
    urls = (match.group(0).rstrip(_TRAILING_PUNCTUATION) for match in _URL_IN_TEXT.finditer(text[:MAX_TEXT_CHARS]))
    return [(url, _with_scheme(url)) for url in urls]


def extract_links(html: str | None, text: str | None) -> list[Link]:
    """Every distinct http(s) link of the HTML anchors and the plain-text URLs, capped at MAX_LINKS."""
    pairs = _html_anchors(html) if html else []
    pairs += _text_urls(text) if text else []
    links: dict[Link, None] = {}
    for visible, href in pairs:
        link = _make_link(visible, href)
        if link is not None:
            links[link] = None
            if len(links) >= MAX_LINKS:
                break
    return list(links)
