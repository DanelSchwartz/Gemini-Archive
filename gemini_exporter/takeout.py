"""Locate and stream the Gemini activity JSON inside Google Takeout ZIP files.

The JSON is ~100 MB. It is never extracted to disk; it is streamed from the
ZIP with ijson so memory use stays small (only matching records are kept).
"""
from __future__ import annotations

import os
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable

import ijson

from .htmltext import html_to_text
from .models import ActivityRecord, Attachment, ExtractionResult
from .urls import ConversationRef, conversation_id_from_activity_url

ACTIVITY_SUFFIX = ("my activity", "gemini apps", "my activity.json")
EXPECTED_PATH = "Takeout/My Activity/Gemini Apps/My Activity.json"

ProgressCb = Callable[[float, str], None]


class TakeoutError(Exception):
    """Problem with the supplied archives; message is user-presentable."""


class MissingActivityFile(TakeoutError):
    pass


class Cancelled(Exception):
    pass


@dataclass
class ZipCheck:
    path: str
    ok: bool
    error: str = ""
    has_activity: bool = False


def _norm(name: str) -> str:
    return name.replace("\\", "/").strip("/")


def find_activity_member(zf: zipfile.ZipFile) -> zipfile.ZipInfo | None:
    """Find .../My Activity/Gemini Apps/My Activity.json (path-tolerant)."""
    fallback = None
    for info in zf.infolist():
        if info.is_dir():
            continue
        parts = [p.lower() for p in _norm(info.filename).split("/")]
        if len(parts) >= 3 and tuple(parts[-3:]) == ACTIVITY_SUFFIX:
            if len(parts) == 4 and parts[0] == "takeout":
                return info
            fallback = fallback or info
    return fallback


def check_zip(path: str) -> ZipCheck:
    """Cheap validation: exists, is a ZIP, and whether it holds the JSON."""
    if not path or not os.path.isfile(path):
        return ZipCheck(path, False, "File not found.")
    try:
        if not zipfile.is_zipfile(path):
            return ZipCheck(path, False, "This is not a valid ZIP archive.")
        with zipfile.ZipFile(path) as zf:
            return ZipCheck(path, True, "", find_activity_member(zf) is not None)
    except (zipfile.BadZipFile, OSError, NotImplementedError) as exc:
        return ZipCheck(path, False, f"Cannot read this archive ({exc}).")


class _CountingReader:
    def __init__(self, raw, on_bytes: Callable[[int], None]):
        self._raw = raw
        self._on = on_bytes

    def read(self, size: int = -1) -> bytes:
        data = self._raw.read(size)
        if data:
            self._on(len(data))
        return data


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _record_matches(rec: dict, conversation_id: str) -> bool:
    details = rec.get("details")
    if not isinstance(details, list):
        return False
    for d in details:
        if isinstance(d, dict) and conversation_id_from_activity_url(d.get("url")) == conversation_id:
            return True
    return False


def _attachments(rec: dict) -> list[Attachment]:
    found: dict[str, str] = {}
    names: dict[str, str] = {}
    subs = rec.get("subtitles")
    if isinstance(subs, list):
        for s in subs:
            if isinstance(s, dict) and isinstance(s.get("url"), str) and s["url"]:
                label = (s.get("name") or "").strip()
                label = label[1:].strip() if label.startswith("-") else label
                names[s["url"]] = label or s["url"]
    files = rec.get("attachedFiles")
    if isinstance(files, list):
        for f in files:
            if isinstance(f, str) and f:
                found[f] = names.get(f, f)
    img = rec.get("imageFile")
    if isinstance(img, str) and img:
        found.setdefault(img, names.get(img, img))
    for url, label in names.items():
        found.setdefault(url, label)
    return [Attachment(k, v) for k, v in found.items()]


def parse_record(rec: dict) -> ActivityRecord:
    title = rec.get("title")
    title = title if isinstance(title, str) else ""
    action, _, rest = title.partition(" ")
    if action == "Prompted":
        prompt = rest
    else:
        prompt = title  # e.g. 'Branched ...' / 'Created ...' kept verbatim
    items = rec.get("safeHtmlItem")
    chunks: list[str] = []
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and isinstance(it.get("html"), str) and it["html"].strip():
                chunks.append(it["html"])
    html = "\n".join(chunks)
    time = rec.get("time") if isinstance(rec.get("time"), str) else ""
    return ActivityRecord(
        time=time,
        dt=_parse_time(time),
        prompt=prompt.strip(),
        action=action,
        response_html=html,
        response_text=html_to_text(html),
        attachments=_attachments(rec),
    )


def _sort_key(r: ActivityRecord):
    return (r.dt is None, r.dt or datetime.min.replace(tzinfo=timezone.utc), r.time)


def extract_conversation(
    zip_paths: Iterable[str],
    ref: ConversationRef,
    progress: ProgressCb | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> ExtractionResult:
    """Search every archive for records of the conversation. Pure function:
    no GUI imports, safe to run in a worker thread."""
    paths = [p for p in zip_paths]
    result = ExtractionResult(ref=ref)
    if not paths:
        raise TakeoutError("No ZIP files were selected.")

    jobs: list[tuple[str, str, int]] = []
    for p in paths:
        chk = check_zip(p)
        if not chk.ok:
            raise TakeoutError(f"{os.path.basename(p)}: {chk.error}")
        with zipfile.ZipFile(p) as zf:
            info = find_activity_member(zf)
            if info:
                jobs.append((p, info.filename, info.file_size))
    if not jobs:
        raise MissingActivityFile(
            f"None of the selected ZIP files contains '{EXPECTED_PATH}'.\n"
            "Make sure you exported only 'Gemini Apps' from Google Takeout in JSON "
            "format (not HTML), and that you selected the archive that holds "
            "'My Activity.json'. Google may split an export into several ZIP files; "
            "select all of them."
        )

    total = sum(j[2] for j in jobs) or 1
    done = 0
    seen: set[tuple] = set()
    matched: list[ActivityRecord] = []
    last_report = [0.0]

    def report(extra: int, msg: str) -> None:
        if progress:
            frac = min((done + extra) / total, 1.0)
            if frac - last_report[0] >= 0.005 or frac >= 1.0:
                last_report[0] = frac
                progress(frac, msg)

    for path, member, size in jobs:
        result.sources.append(path)
        base = os.path.basename(path)
        read_in_file = [0]

        def on_bytes(n: int, _b=read_in_file, _base=base) -> None:
            _b[0] += n
            if is_cancelled and is_cancelled():
                raise Cancelled()
            report(_b[0], f"Searching {_base}...")

        try:
            with zipfile.ZipFile(path) as zf, zf.open(member) as raw:
                reader = _CountingReader(raw, on_bytes)
                for rec in ijson.items(reader, "item", use_float=True):
                    result.scanned_records += 1
                    if not isinstance(rec, dict):
                        result.skipped_malformed += 1
                        continue
                    if not _record_matches(rec, ref.conversation_id):
                        continue
                    try:
                        parsed = parse_record(rec)
                    except Exception:
                        result.skipped_malformed += 1
                        continue
                    key = (parsed.time, parsed.action, parsed.prompt, parsed.response_text)
                    if key in seen:
                        result.duplicates_removed += 1
                        continue
                    seen.add(key)
                    matched.append(parsed)
        except ijson.JSONError as exc:
            raise TakeoutError(
                f"'My Activity.json' in {base} is not valid JSON ({exc}). "
                "If you chose HTML as the export format, repeat the export with JSON."
            )
        except (zipfile.BadZipFile, OSError, zlib_error()) as exc:
            raise TakeoutError(f"Could not read {base}: {exc}")
        done += size

    matched.sort(key=_sort_key)
    result.records = matched
    if result.skipped_malformed:
        result.warnings.append(f"{result.skipped_malformed} malformed record(s) were skipped.")
    if result.duplicates_removed:
        result.warnings.append(f"{result.duplicates_removed} duplicate record(s) were removed.")
    if progress:
        progress(1.0, "Done")
    return result


def zlib_error():
    import zlib
    return zlib.error
