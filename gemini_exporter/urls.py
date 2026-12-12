"""Conversation URL validation and ID extraction."""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

GEMINI_HOST = "gemini.google.com"
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
# /app/<id>  or  /u/<n>/app/<id>   (optional trailing slash)
_PATH_RE = re.compile(r"^/(?:u/\d+/)?app/([^/]+)/?$")


class InvalidConversationUrl(ValueError):
    """Raised with a user-presentable message."""


@dataclass(frozen=True)
class ConversationRef:
    conversation_id: str
    url: str  # canonical private URL


def parse_conversation_url(raw: str) -> ConversationRef:
    text = (raw or "").strip()
    if not text:
        raise InvalidConversationUrl("Please paste your Gemini conversation URL.")
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
    except ValueError:
        raise InvalidConversationUrl("This does not look like a valid URL.")
    if parts.scheme.lower() not in ("http", "https"):
        raise InvalidConversationUrl("The URL must start with https://")
    host = (parts.hostname or "").lower()
    if host != GEMINI_HOST:
        raise InvalidConversationUrl(
            "The URL must be a conversation link on gemini.google.com, "
            "for example https://gemini.google.com/app/89fe4cf08a0290d4"
        )
    path = parts.path or ""
    if path.startswith("/share/") or path.rstrip("/") == "/share":
        raise InvalidConversationUrl(
            "This looks like a Share link. Please use the original private "
            "conversation URL from your browser's address bar (it contains /app/)."
        )
    m = _PATH_RE.match(path)
    if not m or not _ID_RE.match(m.group(1)):
        raise InvalidConversationUrl(
            "Could not find a conversation ID in this URL. Open the conversation in "
            "Gemini and copy the address, which looks like "
            "https://gemini.google.com/app/89fe4cf08a0290d4"
        )
    cid = m.group(1)
    return ConversationRef(cid, f"https://{GEMINI_HOST}/app/{cid}")


def conversation_id_from_activity_url(url: object) -> str | None:
    """Lenient normalisation for URLs found in Takeout records.

    Handles trailing slashes, query strings, fragments, /u/N/ prefixes, case in
    the host name and surrounding whitespace. Returns None for anything else.
    """
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        return parse_conversation_url(url).conversation_id
    except InvalidConversationUrl:
        return None
