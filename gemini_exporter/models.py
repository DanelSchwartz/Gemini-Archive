"""Data model shared by the extractor and exporters."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .urls import ConversationRef


def local_dt(dt: datetime | None) -> datetime | None:
    """Convert an aware timestamp to the machine's local timezone (same convention as the indexer)."""
    return dt.astimezone() if dt else None


def fmt_local(dt: datetime | None, seconds: bool = False) -> str:
    """'2026-01-02 14:05 +0200' in local time; empty string for None."""
    d = local_dt(dt)
    return d.strftime("%Y-%m-%d %H:%M:%S %z" if seconds else "%Y-%m-%d %H:%M %z").strip() if d else ""


@dataclass
class Attachment:
    filename: str          # name as stored in the Takeout folder
    display_name: str      # friendlier name when known


@dataclass
class ActivityRecord:
    time: str                      # raw ISO timestamp from Takeout
    dt: datetime | None            # parsed timestamp (aware; shown in local time) or None
    prompt: str                    # user prompt, 'Prompted ' prefix removed
    action: str                    # 'Prompted', 'Branched', ... (first word of title)
    response_html: str             # original Gemini HTML (may be empty)
    response_text: str             # clean plain text of the response
    attachments: list[Attachment] = field(default_factory=list)

    @property
    def has_response(self) -> bool:
        return bool(self.response_text.strip())


@dataclass
class ExtractionResult:
    ref: ConversationRef
    title: str = ""                 # optional; set when the conversation came from the archive index
    records: list[ActivityRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    scanned_records: int = 0
    skipped_malformed: int = 0
    duplicates_removed: int = 0
    sources: list[str] = field(default_factory=list)  # zips that held the JSON

    @property
    def record_count(self) -> int:
        return len(self.records)

    @property
    def prompt_count(self) -> int:
        return sum(1 for r in self.records if r.prompt.strip())

    @property
    def response_count(self) -> int:
        return sum(1 for r in self.records if r.has_response)

    @property
    def missing_response_count(self) -> int:
        return sum(1 for r in self.records if not r.has_response)

    @property
    def attachment_count(self) -> int:
        return len({a.filename for r in self.records for a in r.attachments})

    @property
    def date_range(self) -> tuple[datetime, datetime] | None:
        ds = [r.dt for r in self.records if r.dt]
        return (min(ds), max(ds)) if ds else None
