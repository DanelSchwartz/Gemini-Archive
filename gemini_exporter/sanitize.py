"""Sanitise imported Gemini HTML. Nothing from the export is ever executed."""
from __future__ import annotations

import re

import nh3

ALLOWED_TAGS = {
    "a", "abbr", "b", "blockquote", "br", "caption", "code", "dd", "del", "div",
    "dl", "dt", "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "ins", "kbd",
    "li", "mark", "ol", "p", "pre", "q", "s", "samp", "small", "span", "strong",
    "sub", "sup", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul",
}
_DIR_TAGS = ("p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "td", "th", "span")
# Every one of these gets dir="auto" so mixed Hebrew/English blocks pick their own direction.
AUTO_DIR_TAGS = ("p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "td", "th")
ALLOWED_ATTRS = {t: {"dir"} for t in _DIR_TAGS}
ALLOWED_ATTRS.update({
    "a": {"href", "title"},
    "ol": {"start", "dir"},
    "td": {"colspan", "rowspan", "dir"},
    "th": {"colspan", "rowspan", "dir"},
    "code": {"class"},
    "pre": {"class"},
    "abbr": {"title"},
})
# Content (not just the tags) of these elements is dropped entirely.
DROP_CONTENT = {"script", "style", "iframe", "object", "embed", "template", "noscript", "svg", "math", "form", "textarea", "select"}
URL_SCHEMES = {"http", "https", "mailto"}

# Blocks holding nothing but whitespace, zero-width/bidi marks, <br> and stray dots/bullets are noise.
_JUNK = r"(?:\s|&nbsp;|&#160;|&#xa0;|&ZeroWidthSpace;|[.\u2026\u00b7\u2022\u200b-\u200f\u2060\ufeff\u202a-\u202e\u2066-\u2069]|<br\s*/?>)*"
_EMPTY_BLOCK = re.compile(r"<(p|li|h[1-6]|blockquote|ul|ol)(?:\s[^>]*)?>" + _JUNK + r"</\1\s*>", re.I)


def strip_empty_blocks(html: str) -> str:
    """Remove empty / dot-only <p>, <li>, headings, blockquotes (and lists emptied by that). Works on raw or clean HTML."""
    prev = None
    while prev != html:
        prev, html = html, _EMPTY_BLOCK.sub("", html)
    return html


def _keep_attr(tag: str, attr: str, value: str) -> str | None:
    """Drop relative and protocol-relative hrefs: only absolute http(s)/mailto links survive."""
    if tag == "a" and attr == "href" and not value.lower().startswith(("http://", "https://", "mailto:")):
        return None
    return value


def sanitize_html(html: str | None) -> str:
    """Return safe HTML: no scripts, event handlers, javascript:/data: URLs,
    images, frames or other active/remote content. Links get rel=noopener."""
    if not html:
        return ""
    cleaned = nh3.clean(
        html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRS,
        clean_content_tags=DROP_CONTENT,
        url_schemes=URL_SCHEMES,
        link_rel="noopener noreferrer nofollow",
        strip_comments=True,
        attribute_filter=_keep_attr,
        set_tag_attribute_values={t: {"dir": "auto"} for t in AUTO_DIR_TAGS},
    )
    return strip_empty_blocks(cleaned)
