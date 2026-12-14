"""Archive indexer: discover every conversation in Takeout ZIPs without loading the JSON.

Pass 1 (build_index) verifies archive checksums and streams each My Activity.json
once, keeping only a tiny summary per record. Pass 2 (load_conversation) streams
again and fully parses only the records owned by one conversation.

Grouping rule (derived from the real archive, see tests):
* A record with exactly one conversation URL belongs to that conversation.
* A record with several URLs (Branched copies, some Prompted) belongs to ONE
  owner: the candidate URL that has its own single-URL records and whose
  records are nearest in time. If no candidate has such records, the first URL
  owns it. The other URLs are kept as `also_ids`; conversations are never merged.
* Records with no conversation URL (Created canvas, Cleared feedback...) are
  counted as unassigned and not shown as conversations.
* Identical (time, action, title, payload) rows across ZIPs are counted once.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import os
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Iterable

import ijson

from .models import ExtractionResult
from .takeout import (
    Cancelled, MissingActivityFile, TakeoutError, _CountingReader, _parse_time, _sort_key,
    check_zip, find_activity_member, parse_record, zlib_error, EXPECTED_PATH, _attachments,
)
from .htmltext import html_to_text
from .urls import ConversationRef, conversation_id_from_activity_url

ProgressCb = Callable[[float, str], None]


@dataclass
class _Lite:
    zi: int
    ordn: int
    ts: float | None
    action: str
    ids: tuple
    title: str
    atts: tuple
    text: str = ""


@dataclass
class ConversationSummary:
    conversation_id: str
    url: str
    title: str = ""
    first_dt: datetime | None = None
    last_dt: datetime | None = None
    record_count: int = 0
    attachment_refs: int = 0                     # DISTINCT attachment file names across its records
    attachment_names: set = field(default_factory=set)
    branched_records: int = 0
    also_ids: set = field(default_factory=set)   # other conversation URLs seen on its multi-URL records
    only_linked: bool = True                     # True while it has no single-URL record of its own
    uncertain_records: int = 0                   # owned records whose ownership was not unambiguous
    keys: list = field(default_factory=list)     # (zip index, ordinal) of owned records
    search_text: str = ""                         # lowercase prompt + response text for full-text search (size-capped)


@dataclass
class ArchiveIndex:
    zip_paths: list
    conversations: dict = field(default_factory=dict)
    scanned_records: int = 0
    unassigned_records: int = 0
    skipped_malformed: int = 0
    duplicates_removed: int = 0
    multi_url_records: int = 0
    fingerprints: list = field(default_factory=list)      # (size, mtime_ns) of every ZIP at index time
    unassigned_keys: list = field(default_factory=list)   # (zip index, ordinal) of records with no conversation URL
    uncertain: list = field(default_factory=list)          # audit trail: ownership assigned without a unique candidate
    warnings: list = field(default_factory=list)
    sha256: list = field(default_factory=list)            # SHA-256 of every ZIP at index time

    def listing(self) -> list:
        """Conversations, most recent activity first."""
        def k(c):
            return (c.last_dt is not None, c.last_dt.timestamp() if c.last_dt else 0.0)
        return sorted(self.conversations.values(), key=k, reverse=True)


def _short(text: str, n: int = 90) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1] + "\u2026"


def _activity_jobs(zip_paths) -> list:
    paths = list(zip_paths)
    if not paths:
        raise TakeoutError("No ZIP files were selected.")
    jobs = []
    for zi, p in enumerate(paths):
        chk = check_zip(p)
        if not chk.ok:
            raise TakeoutError(f"{os.path.basename(p)}: {chk.error}")
        with zipfile.ZipFile(p) as zf:
            info = find_activity_member(zf)
            if info:
                jobs.append((zi, p, info.filename, info.file_size))
    if not jobs:
        raise MissingActivityFile(
            f"None of the selected ZIP files contains '{EXPECTED_PATH}'.\n"
            "Make sure you exported only 'Gemini Apps' from Google Takeout in JSON format "
            "and selected every ZIP part of the export."
        )
    return jobs


def _stream(jobs, progress, is_cancelled, label):
    """Yield (zip index, ordinal, record) for every record, with progress and cancellation."""
    total = sum(j[3] for j in jobs) or 1
    done = 0
    last = [0.0]
    for zi, path, member, size in jobs:
        base = os.path.basename(path)
        read = [0]

        def on_bytes(n, _r=read, _b=base, _d=done):
            _r[0] += n
            if is_cancelled and is_cancelled():
                raise Cancelled()
            if progress:
                frac = min((_d + _r[0]) / total, 1.0)
                if frac - last[0] >= 0.005 or frac >= 1.0:
                    last[0] = frac
                    progress(frac, f"{label} {_b}...")

        try:
            with zipfile.ZipFile(path) as zf, zf.open(member) as raw:
                for ordn, rec in enumerate(ijson.items(_CountingReader(raw, on_bytes), "item", use_float=True)):
                    yield zi, ordn, rec
        except ijson.JSONError as exc:
            raise TakeoutError(f"'My Activity.json' in {base} is not valid JSON ({exc}). Export as JSON, not HTML.")
        except (zipfile.BadZipFile, OSError, zlib_error()) as exc:
            raise TakeoutError(f"Could not read {base}: {exc}")
        done += size


def _rec_ids(rec: dict) -> list:
    ids: list = []
    details = rec.get("details")
    if isinstance(details, list):
        for d in details:
            if isinstance(d, dict):
                c = conversation_id_from_activity_url(d.get("url"))
                if c and c not in ids:
                    ids.append(c)
    return ids


RECORD_TEXT_CAP = 20_000        # chars kept per record
CONVERSATION_TEXT_CAP = 200_000  # chars kept per conversation


def _search_text(rec: dict, title: str) -> str:
    """Normalised lowercase prompt + response text of one record."""
    action, _, rest = title.partition(" ")
    parts = [rest if action == "Prompted" else title]
    items = rec.get("safeHtmlItem")
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and isinstance(it.get("html"), str) and it["html"].strip():
                parts.append(html_to_text(it["html"]))
    return " ".join(" ".join(parts).lower().split())[:RECORD_TEXT_CAP]


def _att_names(rec: dict) -> tuple:
    """Distinct attachment file names, using the same rules as takeout._attachments (so counts match the opened view)."""
    return tuple(a.filename for a in _attachments(rec))


def choose_owner(ids: tuple, ts: float | None, singles: dict) -> str:
    """Pick the single conversation that owns a multi-URL record."""
    cands = [i for i in ids if singles.get(i)]
    if not cands:
        return ids[0]
    if len(cands) == 1 or ts is None:
        return cands[0]

    def gap(i):
        v = singles[i]
        k = bisect.bisect_left(v, ts)
        g = []
        if k > 0:
            g.append(ts - v[k - 1])
        if k < len(v):
            g.append(v[k] - ts)
        return min(g)
    return min(cands, key=lambda i: (gap(i), ids.index(i)))


def owner_is_certain(ids: tuple, singles: dict) -> bool:
    """Ownership is certain only when exactly one candidate URL has its own single-URL records."""
    return sum(1 for i in ids if singles.get(i)) == 1


def audit_report(idx: "ArchiveIndex") -> dict:
    """Everything needed to audit grouping decisions and unassigned records."""
    return {
        "archives": [{"file": os.path.basename(p), "sha256": h} for p, h in zip(idx.zip_paths, idx.sha256)],
        "scanned_records": idx.scanned_records,
        "conversations": len(idx.conversations),
        "assigned_records": sum(c.record_count for c in idx.conversations.values()),
        "unassigned_records": idx.unassigned_records,
        "unassigned_keys": [list(k) for k in idx.unassigned_keys],
        "duplicates_removed": idx.duplicates_removed,
        "skipped_malformed": idx.skipped_malformed,
        "multi_url_records": idx.multi_url_records,
        "uncertain_assignments": idx.uncertain,
        "alternative_urls": {cid: sorted(c.also_ids) for cid, c in idx.conversations.items() if c.also_ids},
    }


def _fingerprint(paths) -> list:
    out = []
    for p in paths:
        try:
            st = os.stat(p)
            out.append((st.st_size, st.st_mtime_ns))
        except OSError:
            out.append(None)
    return out


def _hash_files(paths, is_cancelled=None, progress: ProgressCb | None = None,
                start_frac: float = 0.0, end_frac: float = 1.0) -> list:
    sized = []
    for p in paths:
        try:
            sized.append((p, os.path.getsize(p)))
        except OSError as exc:
            raise TakeoutError(f"Could not read {os.path.basename(p)}: {exc}")
    total = sum(sz for _, sz in sized) or 1
    done = 0
    last = [start_frac]
    span = end_frac - start_frac
    out = []
    for p, _sz in sized:
        base = os.path.basename(p)
        h = hashlib.sha256()
        try:
            with open(p, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    if is_cancelled and is_cancelled():
                        raise Cancelled()
                    h.update(chunk)
                    done += len(chunk)
                    if progress and span > 0:
                        frac = min(start_frac + span * (done / total), end_frac)
                        if frac - last[0] >= 0.005 or frac >= end_frac:
                            last[0] = frac
                            progress(frac, f"Verifying {base}...")
        except OSError as exc:
            raise TakeoutError(f"Could not read {base}: {exc}")
        out.append(h.hexdigest())
    return out


def build_index(zip_paths: Iterable, progress: ProgressCb | None = None,
                is_cancelled: Callable[[], bool] | None = None) -> ArchiveIndex:
    paths = list(zip_paths)                      # read any iterable exactly once; order defines the record keys
    jobs = _activity_jobs(paths)
    idx = ArchiveIndex(zip_paths=paths, fingerprints=_fingerprint(paths))
    idx.sha256 = _hash_files(paths, is_cancelled, progress, 0.0, 0.25)
    stream_prog = (lambda f, m: progress(0.25 + 0.75 * f, m)) if progress else None
    lites: list = []
    seen: set = set()
    for zi, ordn, rec in _stream(jobs, stream_prog, is_cancelled, "Indexing"):
        idx.scanned_records += 1
        if not isinstance(rec, dict):
            idx.skipped_malformed += 1
            continue
        title = rec.get("title") if isinstance(rec.get("title"), str) else ""
        time = rec.get("time") if isinstance(rec.get("time"), str) else ""
        ids = tuple(_rec_ids(rec))
        body = json.dumps([rec.get(k) for k in ("safeHtmlItem", "attachedFiles", "subtitles", "imageFile")],
                          sort_keys=True, default=str)
        key = (time, title, ids, hashlib.sha256(body.encode("utf-8", "surrogatepass")).digest())
        if key in seen:
            idx.duplicates_removed += 1
            continue
        seen.add(key)
        dt = _parse_time(time)
        action, _, rest = title.partition(" ")
        lites.append(_Lite(zi, ordn, dt.timestamp() if dt else None, action, ids,
                           _short(rest if action == "Prompted" else title), _att_names(rec),
                           _search_text(rec, title)))
    # own (single-URL) activity per conversation id
    singles: dict = {}
    for r in lites:
        if len(r.ids) == 1 and r.ts is not None:
            singles.setdefault(r.ids[0], []).append(r.ts)
    for v in singles.values():
        v.sort()
    for r in lites:
        if not r.ids:
            idx.unassigned_records += 1
            idx.unassigned_keys.append((r.zi, r.ordn))
            continue
        uncertain = False
        if len(r.ids) > 1:
            idx.multi_url_records += 1
            uncertain = not owner_is_certain(r.ids, singles)
        owner = r.ids[0] if len(r.ids) == 1 else choose_owner(r.ids, r.ts, singles)
        if uncertain:
            idx.uncertain.append({
                "zip": r.zi, "ordinal": r.ordn, "action": r.action, "owner": owner,
                "candidates": list(r.ids),
                "time": datetime.fromtimestamp(r.ts).astimezone().isoformat() if r.ts is not None else None,
            })
        c = idx.conversations.get(owner)
        if c is None:
            c = ConversationSummary(owner, f"https://gemini.google.com/app/{owner}")
            idx.conversations[owner] = c
        c.keys.append((r.zi, r.ordn))
        c.record_count += 1
        if uncertain:
            c.uncertain_records += 1
        if r.text and len(c.search_text) < CONVERSATION_TEXT_CAP and r.text not in c.search_text:
            c.search_text = (c.search_text + " " + r.text)[:CONVERSATION_TEXT_CAP].strip()
        c.attachment_names.update(r.atts)
        c.attachment_refs = len(c.attachment_names)
        if r.action == "Branched":
            c.branched_records += 1
        if len(r.ids) == 1:
            c.only_linked = False
        else:
            c.also_ids.update(i for i in r.ids if i != owner)
        if r.ts is not None:
            d = datetime.fromtimestamp(r.ts).astimezone()
            if c.first_dt is None or d < c.first_dt:
                c.first_dt = d
            if c.last_dt is None or d > c.last_dt:
                c.last_dt = d
        if not c.title and r.action in ("Prompted", "Branched") and r.title:
            c.title = r.title
    # title: earliest prompt is the natural name
    first_title: dict = {}
    for r in sorted((x for x in lites if x.ids and x.title and x.action in ("Prompted", "Branched")),
                    key=lambda x: (x.ts is None, x.ts or 0.0)):
        owner = r.ids[0] if len(r.ids) == 1 else choose_owner(r.ids, r.ts, singles)
        first_title.setdefault(owner, r.title)
    for r in lites:
        r.text = ""                              # release per-record text once it is folded into the summaries
    for cid, c in idx.conversations.items():
        c.title = first_title.get(cid, c.title) or "(untitled)"
        c.also_ids.discard(cid)
    if idx.skipped_malformed:
        idx.warnings.append(f"{idx.skipped_malformed} malformed record(s) were skipped.")
    if idx.duplicates_removed:
        idx.warnings.append(f"{idx.duplicates_removed} duplicate record(s) were counted once.")
    if progress:
        progress(1.0, "Done")
    return idx


def load_conversation(idx: ArchiveIndex, conversation_id: str,
                      progress: ProgressCb | None = None,
                      is_cancelled: Callable[[], bool] | None = None,
                      strict: bool = False) -> ExtractionResult:
    """Fully parse one conversation (second streaming pass; only its records are kept)."""
    summ = idx.conversations.get(conversation_id)
    if summ is None:
        raise TakeoutError("This conversation is not in the index.")
    if idx.fingerprints and _fingerprint(idx.zip_paths) != idx.fingerprints:
        raise TakeoutError("One of the Takeout ZIP files changed or was replaced after indexing. "
                           "Use \"Change files\" and open the archive again.")
    if strict and _hash_files(idx.zip_paths, is_cancelled) != idx.sha256:
        raise TakeoutError("SHA-256 mismatch: a Takeout ZIP changed after indexing.")
    wanted = set(summ.keys)
    jobs = _activity_jobs(idx.zip_paths)
    result = ExtractionResult(ref=ConversationRef(conversation_id, summ.url), title=summ.title)
    result.sources = [j[1] for j in jobs]
    for zi, ordn, rec in _stream(jobs, progress, is_cancelled, "Opening"):
        if (zi, ordn) not in wanted or not isinstance(rec, dict):
            continue
        try:
            result.records.append(parse_record(rec))
        except Exception:
            result.skipped_malformed += 1
    result.scanned_records = len(wanted)
    result.records.sort(key=_sort_key)
    if result.skipped_malformed:
        result.warnings.append(f"{result.skipped_malformed} malformed record(s) were skipped.")
    return result