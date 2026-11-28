"""An email's HTML part reduced to text (ADR-0034), with the standard library's
`html.parser` and nothing that runs: scripts, styles and titles are dropped, block
elements end lines, and the lines inside a `<blockquote>` come out quoted (`> `), so the
reply rules that drop a plain-text quote drop an HTML one too.

Pure and bounded: the parser's events are counted, and an input that makes more than
`MAX_HTML_EVENTS` of them is refused (`HtmlTooComplexError`) instead of walked. The text
grows at most by the line prefixes, so it stays linear in the input.
"""

from __future__ import annotations

from html.parser import HTMLParser

from intentguard.domain.text import collapse_whitespace

MAX_HTML_EVENTS = 100_000
QUOTE_PREFIX = "> "
# Elements whose content is never text a person reads in the message.
_SKIPPED = frozenset({"script", "style", "title", "template", "noscript", "xml"})
# Elements that start and end a line of their own.
_BLOCKS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "td",
        "th",
        "tr",
        "ul",
    }
)


class HtmlTooComplexError(ValueError):
    """The HTML makes the parser do more than `MAX_HTML_EVENTS` steps."""


class _Reducer(HTMLParser):
    def __init__(self, *, max_events: int) -> None:
        super().__init__(convert_charrefs=True)
        self.max_events = max_events
        self.events = 0
        self.lines: list[str] = []
        self.current: list[str] = []
        self.skipping = 0  # depth inside skipped elements
        self.quoting = 0  # depth inside <blockquote>

    def _count(self) -> None:
        self.events += 1
        if self.events > self.max_events:
            raise HtmlTooComplexError

    def _end_line(self) -> None:
        line = collapse_whitespace("".join(self.current))
        self.current = []
        if line:
            self.lines.append(QUOTE_PREFIX + line if self.quoting else line)
        elif self.lines and self.lines[-1]:
            self.lines.append("")  # one blank line between paragraphs, never a run

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._count()
        if tag in _SKIPPED:
            self.skipping += 1
        elif tag in _BLOCKS:
            self._end_line()
            if tag == "blockquote":
                self.quoting += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._count()
        if tag in _BLOCKS:
            self._end_line()

    def handle_endtag(self, tag: str) -> None:
        self._count()
        if tag in _SKIPPED:
            self.skipping = max(self.skipping - 1, 0)
        elif tag in _BLOCKS:
            self._end_line()
            if tag == "blockquote":
                self.quoting = max(self.quoting - 1, 0)

    def handle_data(self, data: str) -> None:
        self._count()
        if not self.skipping:
            self.current.append(data)

    def text(self) -> str:
        """The lines so far, the last one ended, without trailing blank lines."""
        self._end_line()
        while self.lines and not self.lines[-1]:
            self.lines.pop()
        return "\n".join(self.lines)

    def handle_comment(self, data: str) -> None:
        self._count()

    def handle_decl(self, decl: str) -> None:
        self._count()

    def handle_pi(self, data: str) -> None:
        self._count()

    def unknown_decl(self, data: str) -> None:
        self._count()


def html_to_text(markup: str, *, max_events: int = MAX_HTML_EVENTS) -> str:
    """The text a reader sees in `markup`, a line per block, quoted lines prefixed `> `.

    Raises `HtmlTooComplexError` past `max_events` parser events; any other failure of
    the parser on malformed markup is the same refusal, so no input escapes as another
    exception.
    """
    reducer = _Reducer(max_events=max_events)
    try:
        reducer.feed(markup)
        reducer.close()
    except HtmlTooComplexError:
        raise
    except Exception as exc:  # the standard parser on markup it cannot read
        raise HtmlTooComplexError from exc
    return reducer.text()
