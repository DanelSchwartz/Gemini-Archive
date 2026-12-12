"""JSON exporter (UTF-8, indented): conversation metadata plus every record in chronological order."""
from __future__ import annotations

import json
import os
from datetime import datetime

from .models import ExtractionResult, local_dt


def _iso(dt) -> str | None:
    d = local_dt(dt)
    return d.isoformat() if d else None


def to_dict(result: ExtractionResult, export_date: datetime | None = None) -> dict:
    export_date = export_date or datetime.now().astimezone()
    rng = result.date_range
    return {
        "title": result.title,
        "conversation_id": result.ref.conversation_id,
        "url": result.ref.url,
        "exported_at": export_date.isoformat(),
        "counts": {
            "records": result.record_count,
            "prompts": result.prompt_count,
            "responses": result.response_count,
            "missing_responses": result.missing_response_count,
            "attachments": result.attachment_count,
        },
        "date_range": {"start": _iso(rng[0]), "end": _iso(rng[1])} if rng else None,
        "records": [
            {
                "timestamp": _iso(r.dt) or r.time,
                "action": r.action,
                "prompt": r.prompt,
                "response_text": r.response_text,
                "response_html": r.response_html,
                "attachments": [{"filename": a.filename, "display_name": a.display_name} for a in r.attachments],
            }
            for r in sorted(result.records, key=lambda r: (r.dt is None, r.dt.timestamp() if r.dt else 0.0))
        ],
    }


def write_json(result: ExtractionResult, path: str) -> str:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(to_dict(result), fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise OSError("The file could not be created.")
    return path
