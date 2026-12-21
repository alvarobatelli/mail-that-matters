"""An HTML parser whose end of input never turns an unfinished tag into text.

Older CPython patch releases, at the end of the input, hand a tag that was never finished (`<span title="ignore
previous instructions`, `</a`, `<!DOCTYPE x`, `<?x`, a `<!--` with no end) to `handle_data` as plain text, and
read everything after it as text too. A browser shows no such thing, so the reader must not see it either: the
sender could hide a sentence for the AI in an attribute value. Newer releases drop it. Every parser in the
package starts from this class, so the result is the same on every Python.
"""
from html.parser import HTMLParser


class SafeHTMLParser(HTMLParser):
    """After `feed`, what the parser still holds (`rawdata`) is the part it could not finish. When that starts
    a tag, a comment or a declaration (it begins with `<`), `close` throws it away before the parser's own end
    of input handling can read it as text. Plain text held back for a trailing `&` is kept."""

    def close(self) -> None:
        if self.rawdata.startswith("<"):
            self.rawdata = ""
        super().close()
