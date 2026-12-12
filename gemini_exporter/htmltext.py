"""Convert Gemini response HTML to clean, readable plain text (no tags)."""
from __future__ import annotations

import re
from html.parser import HTMLParser

from .sanitize import strip_empty_blocks

_BLOCK = {"p", "div", "section", "article", "header", "footer", "hr", "table"}
_HEADINGS = {f"h{i}" for i in range(1, 7)}
_SKIP = {"script", "style", "template", "iframe", "object", "embed"}


class _Converter(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.buf = ""
        self.lists: list[list] = []   # [kind, counter]
        self.pre = 0
        self.skip = 0
        self.bq = 0
        self.li = 0
        self.item_start = False
        self.hrefs: list[str | None] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None

    # -- helpers -------------------------------------------------------
    def _nl(self, n: int) -> None:
        if not self.buf:
            return
        if not self.pre:
            self.buf = self.buf.rstrip(" ")
        have = len(self.buf) - len(self.buf.rstrip("\n"))
        if have < n:
            self.buf += "\n" * (n - have)

    def _emit(self, text: str) -> None:
        self.item_start = False
        if self.cell is not None:
            self.cell.append(text)
            return
        if self.bq and (not self.buf or self.buf.endswith("\n")):
            text = "> " * self.bq + text
        self.buf += text

    # -- parser callbacks ---------------------------------------------
    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        a = dict(attrs)
        if self.cell is not None:
            if tag in ("br", "p", "div", "li"):
                self.cell.append(" ")
            return
        if tag == "br":
            self._emit("\n")
        elif tag in _BLOCK:
            if not (self.li and self.item_start):
                self._nl(1 if self.li else 2)
            if tag == "hr":
                self._emit("-" * 40)
                self._nl(2)
        elif tag in _HEADINGS:
            self._nl(2)
            self._emit("#" * int(tag[1]) + " ")
        elif tag in ("ul", "ol"):
            self._nl(1 if self.lists else 2)
            start = 1
            try:
                start = int(a.get("start") or 1)
            except ValueError:
                pass
            self.lists.append([tag, start])
        elif tag == "li":
            self._nl(1)
            self.li += 1
            depth = max(len(self.lists) - 1, 0)
            marker = "- "
            if self.lists and self.lists[-1][0] == "ol":
                marker = f"{self.lists[-1][1]}. "
                self.lists[-1][1] += 1
            self._emit("    " * depth + marker)
            self.item_start = True
        elif tag == "pre":
            self._nl(2)
            self._emit("```\n")
            self.pre += 1
        elif tag == "blockquote":
            self._nl(2)
            self.bq += 1
        elif tag == "table":
            self._nl(2)
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th"):
            self.cell = []
        elif tag == "a":
            self.hrefs.append(a.get("href"))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in ("br", "hr"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self.skip = max(self.skip - 1, 0)
            return
        if self.skip:
            return
        if tag in ("td", "th"):
            if self.cell is not None and self.row is not None:
                self.row.append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
            self.cell = None
            return
        if self.cell is not None:
            return
        if tag == "tr":
            if self.row is not None:
                self._nl(1)
                self._emit(" | ".join(self.row))
                self._nl(1)
            self.row = None
        elif tag in _BLOCK or tag in _HEADINGS:
            self._nl(1 if (self.li and tag in _BLOCK) else 2)
        elif tag in ("ul", "ol"):
            if self.lists:
                self.lists.pop()
            self._nl(1 if self.lists else 2)
        elif tag == "li":
            self.li = max(self.li - 1, 0)
            self._nl(1)
        elif tag == "pre":
            self.pre = max(self.pre - 1, 0)
            self._nl(1)
            self._emit("```")
            self._nl(2)
        elif tag == "blockquote":
            self.bq = max(self.bq - 1, 0)
            self._nl(2)
        elif tag == "a":
            href = self.hrefs.pop() if self.hrefs else None
            if href and href.lower().startswith(("http://", "https://", "mailto:")):
                tail = self.buf[-300:]
                if href not in tail:
                    self._emit(f" ({href})")

    def handle_data(self, data):
        if self.skip or not data:
            return
        if self.pre:
            self._emit(data)
            return
        text = re.sub(r"\s+", " ", data)
        if self.cell is None and (not self.buf or self.buf.endswith("\n")):
            text = text.lstrip(" ")
        if text:
            self._emit(text)


def html_to_text(html: str | None) -> str:
    if not html:
        return ""
    conv = _Converter()
    conv.feed(strip_empty_blocks(html))
    conv.close()
    text = conv.buf.replace("\r\n", "\n")
    text = "\n".join(line.rstrip() if not line.startswith("```") else line for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
