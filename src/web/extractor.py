"""Stdlib HTML-to-readable-text, heading, and link extractor."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin

_SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "iframe", "template"})
_BLOCK_TAGS = frozenset({
    "p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6",
    "article", "section", "header", "footer", "pre", "blockquote", "hr",
})
_HEADING_TAGS = frozenset({"h1", "h2", "h3"})
_SPACE_RE = re.compile(r"[ \t\r\f\v]+")
_NEWLINES_RE = re.compile(r"\n{3,}")


@dataclass(frozen=True)
class ExtractedPage:
    title: str
    text: str
    headings: tuple[str, ...]
    links: tuple[dict[str, str], ...]


class _ReadableParser(HTMLParser):
    def __init__(self, base_url: str, max_links: int = 25) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.max_links = max_links
        self._skip_depth = 0
        self._in_title = False
        self._in_heading = False
        self._in_link_href: str | None = None
        self._title_parts: list[str] = []
        self._heading_parts: list[str] = []
        self._link_parts: list[str] = []
        self._text_parts: list[str] = []
        self.headings: list[str] = []
        self.links: list[dict[str, str]] = []
        self._seen_links: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = True
        elif t in _HEADING_TAGS:
            self._in_heading = True
            self._heading_parts.clear()
            self._text_parts.append("\n")
        elif t in _BLOCK_TAGS:
            self._text_parts.append("\n")
        if t == "a":
            href = dict(attrs).get("href") or ""
            if href and not href.startswith(("#", "javascript:", "mailto:")):
                abs_url = urljoin(self.base_url, href) if self.base_url else href
                self._in_link_href = abs_url
                self._link_parts.clear()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = False
        elif t in _HEADING_TAGS and self._in_heading:
            self._in_heading = False
            h = _SPACE_RE.sub(" ", "".join(self._heading_parts)).strip()
            if h and len(self.headings) < 20:
                self.headings.append(h[:160])
            self._text_parts.append("\n")
        elif t in _BLOCK_TAGS:
            self._text_parts.append("\n")
        if t == "a" and self._in_link_href is not None:
            href = self._in_link_href
            label = _SPACE_RE.sub(" ", "".join(self._link_parts)).strip()[:120]
            self._in_link_href = None
            if (
                label
                and href.startswith(("http://", "https://"))
                and href not in self._seen_links
                and len(self.links) < self.max_links
            ):
                self._seen_links.add(href)
                self.links.append({"text": label, "url": href})

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not data:
            return
        if self._in_title:
            self._title_parts.append(data)
        if self._in_heading:
            self._heading_parts.append(data)
        if self._in_link_href is not None:
            self._link_parts.append(data)
        self._text_parts.append(data)


def extract_readable_page(raw_html: str, *, base_url: str = "", max_links: int = 25) -> ExtractedPage:
    """Convert raw HTML into clean title, body text, headings, and outbound links."""
    parser = _ReadableParser(base_url=base_url, max_links=max_links)
    parser.feed(raw_html)
    parser.close()

    title = _SPACE_RE.sub(" ", html.unescape("".join(parser._title_parts))).strip()[:200]
    joined = "".join(parser._text_parts)
    lines = [_SPACE_RE.sub(" ", ln).strip() for ln in joined.splitlines()]
    cleaned = "\n".join(ln for ln in lines if ln)
    cleaned = _NEWLINES_RE.sub("\n\n", cleaned).strip()
    return ExtractedPage(
        title=title,
        text=cleaned,
        headings=tuple(parser.headings),
        links=tuple(parser.links),
    )
