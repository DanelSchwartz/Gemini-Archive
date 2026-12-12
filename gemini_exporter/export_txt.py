"""Plain-text exporter (UTF-8, no HTML tags)."""
from __future__ import annotations

import os
from datetime import datetime

from .models import ActivityRecord, ExtractionResult, fmt_local

BAR = "=" * 60


def format_ts(rec: ActivityRecord) -> str:
    if rec.dt:
        return fmt_local(rec.dt, seconds=True)
    return rec.time or "unknown"


def render_txt(result: ExtractionResult, export_date: datetime | None = None) -> str:
    export_date = export_date or datetime.now().astimezone()
    out: list[str] = [
        "GEMINI CONVERSATION EXPORT",
        *([f"Title: {result.title}"] if result.title else []),
        f"Conversation URL: {result.ref.url}",
        f"Conversation ID: {result.ref.conversation_id}",
        f"Export Date: {export_date.strftime('%Y-%m-%d %H:%M:%S %Z').strip()}",
        f"User Prompts: {result.prompt_count}",
        f"Gemini Responses: {result.response_count}",
        "",
        BAR,
        "",
    ]
    for rec in result.records:
        ts = format_ts(rec)
        out += ["USER", f"Timestamp: {ts}", ""]
        out.append(rec.prompt if rec.prompt.strip() else "(no prompt text)")
        if rec.attachments:
            out.append("")
            out.append("Attachments:")
            out += [f"  - {a.display_name}" for a in rec.attachments]
        out += ["", "GEMINI", f"Timestamp: {ts}", ""]
        out.append(rec.response_text if rec.has_response else "(no response recorded)")
        out += ["", BAR, ""]
    return "\n".join(out)


def write_txt(result: ExtractionResult, path: str) -> str:
    text = render_txt(result)
    with open(path, "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write(text)
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise OSError("The file could not be created.")
    return path
