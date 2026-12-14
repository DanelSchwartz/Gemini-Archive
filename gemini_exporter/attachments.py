"""Resolve conversation attachments across all Takeout ZIPs and copy them next to an HTML export.

Read-only on the archives: members are streamed out one at a time, nothing is extracted wholesale.
A file is reported as available only if it was found AND its copied size matches the ZIP's recorded size.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import zipfile
from dataclasses import dataclass, field

GEMINI_DIR = "my activity/gemini apps/"
ACTIVITY_NAME = "my activity.json"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class Location:
    zip_path: str
    member: str
    size: int


def build_index(zip_paths) -> dict[str, list[Location]]:
    """file name -> every place it appears in the 'My Activity/Gemini Apps' folders of the given ZIPs."""
    idx: dict[str, list[Location]] = {}
    for p in zip_paths:
        try:
            with zipfile.ZipFile(p) as zf:
                for i in zf.infolist():
                    low = i.filename.replace("\\", "/").lower()
                    if i.is_dir() or GEMINI_DIR not in low or low.endswith("/" + ACTIVITY_NAME):
                        continue
                    name = i.filename.replace("\\", "/").rsplit("/", 1)[-1]
                    idx.setdefault(name, []).append(Location(p, i.filename, i.file_size))
        except (zipfile.BadZipFile, OSError):
            continue
    return idx


@dataclass
class Resolution:
    available: dict[str, Location] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    ambiguous: list[str] = field(default_factory=list)   # same name, different content


def _distinct_contents(hits: list[Location]) -> bool:
    if len({h.size for h in hits}) > 1:
        return True
    try:
        return len({_sha256_member(h) for h in hits}) > 1
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError):
        return True


def resolve(filenames, zip_paths, index=None) -> Resolution:
    index = index if index is not None else build_index(zip_paths)
    folded: dict[str, list[Location]] = {}
    for k, v in index.items():
        folded.setdefault(k.casefold(), []).extend(v)
    res = Resolution()
    for name in dict.fromkeys(filenames):  # unique, keep order
        hits = index.get(name) or folded.get(name.casefold())
        if not hits:
            res.missing.append(name)
        elif len(hits) > 1 and _distinct_contents(hits):
            res.ambiguous.append(name)      # never guess which file the record meant
        else:
            res.available[name] = hits[0]
    return res


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_member(loc: Location) -> str:
    h = hashlib.sha256()
    with zipfile.ZipFile(loc.zip_path) as zf, zf.open(loc.member) as src:
        for chunk in iter(lambda: src.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def _same_as_existing(path: str, loc: Location) -> bool:
    """True if path already holds exactly the bytes of the ZIP member (size + SHA-256)."""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) != loc.size:
            return False
        return _sha256_file(path) == _sha256_member(loc)
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError):
        return False


def _existing_identical(name: str, loc: Location, target: str, existing: set[str]) -> str | None:
    """Name of an already-present file (name, name_2, name_3...) holding exactly the ZIP member's bytes."""
    base = _BAD.sub("_", name).strip(" .") or "attachment"
    stem, ext = os.path.splitext(base)
    n, cand = 1, base
    while cand.casefold() in existing:
        if _same_as_existing(os.path.join(target, cand), loc):
            return cand
        n += 1
        cand = f"{stem}_{n}{ext}"
    return None


def _safe_name(name: str, used: set[str]) -> str:
    base = _BAD.sub("_", name).strip(" .") or "attachment"
    stem, ext = os.path.splitext(base)
    cand, n = base, 1
    while cand.casefold() in used:
        n += 1
        cand = f"{stem}_{n}{ext}"
    used.add(cand.casefold())
    return cand


@dataclass
class CopyResult:
    links: dict[str, str] = field(default_factory=dict)   # original name -> relative link (forward slashes)
    missing: list[str] = field(default_factory=list)       # not in any ZIP
    failed: list[str] = field(default_factory=list)        # found but copy/size check failed
    ambiguous: list[str] = field(default_factory=list)


def copy_attachments(res: Resolution, dest_dir: str, folder: str = "attachments") -> CopyResult:
    """Stream each available attachment into dest_dir/folder. Only verified copies get a link."""
    out = CopyResult(missing=list(res.missing), ambiguous=list(res.ambiguous))
    target = os.path.join(dest_dir, folder)
    used: set[str] = set()
    used_before: set[str] = set()
    if res.available:
        os.makedirs(target, exist_ok=True)
        used_before = set()
        try:   # never overwrite files that are already there: pick a unique name instead
            used_before = {n.casefold() for n in os.listdir(target)}
            used.update(used_before)
        except OSError:
            pass
    for name, loc in res.available.items():
        same = _existing_identical(name, loc, target, used_before)
        if same:
            out.links[name] = f"{folder}/{same}"      # identical file from an earlier export: reuse it
            continue
        safe = _safe_name(name, used)
        path = os.path.join(target, safe)
        try:
            with zipfile.ZipFile(loc.zip_path) as zf, zf.open(loc.member) as src, open(path, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 256)
            if os.path.getsize(path) != loc.size:
                raise OSError("size mismatch")
        except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError):
            out.failed.append(name)
            try:
                os.remove(path)
            except OSError:
                pass
            continue
        out.links[name] = f"{folder}/{safe}"
    return out


def is_image(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in IMAGE_EXT
