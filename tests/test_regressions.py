import json
import time
import zipfile

import pytest

from gemini_exporter.attachments import resolve
from gemini_exporter.indexer import build_index, load_conversation
from gemini_exporter.sanitize import sanitize_html, strip_empty_blocks
from gemini_exporter.takeout import TakeoutError

CID = "abcdef123456"
ACTIVITY = "Takeout/My Activity/Gemini Apps/My Activity.json"


def _zip(path, members):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return str(path)


def _rec(html):
    return {"title": "Prompted hi", "time": "2026-01-01T00:00:00Z",
            "details": [{"url": f"https://gemini.google.com/app/{CID}"}], "safeHtmlItem": [{"html": html}]}


def test_nbsp_run_is_fast():
    start = time.time()
    strip_empty_blocks("<p>" + "\xa0" * 5000 + "x</p>")
    assert time.time() - start < 1


def test_only_absolute_links_survive():
    out = sanitize_html('<a href="../x.py">a</a><a href="//h/s">b</a><a href="https://ok.example">c</a>')
    assert "x.py" not in out and "//h/s" not in out and "https://ok.example" in out


def test_different_responses_are_both_kept(tmp_path):
    z = _zip(tmp_path / "a.zip", {ACTIVITY: json.dumps([_rec("<p>A</p>"), _rec("<p>B</p>"), _rec("<p>B</p>")])})
    idx = build_index([z])
    assert idx.conversations[CID].record_count == 2 and idx.duplicates_removed == 1


def test_same_name_different_content_is_ambiguous(tmp_path):
    a = _zip(tmp_path / "a.zip", {"Takeout/My Activity/Gemini Apps/f.txt": "one"})
    b = _zip(tmp_path / "b.zip", {"Takeout/My Activity/Gemini Apps/f.txt": "two"})
    assert resolve(["f.txt"], [a, b]).ambiguous == ["f.txt"]
    assert "f.txt" in resolve(["f.txt"], [a, a]).available


def test_strict_mode_checks_sha256(tmp_path):
    z = _zip(tmp_path / "a.zip", {ACTIVITY: json.dumps([_rec("<p>A</p>")])})
    idx = build_index([z])
    assert load_conversation(idx, CID, strict=True).record_count == 1
    idx.sha256 = ["0" * 64]
    with pytest.raises(TakeoutError):
        load_conversation(idx, CID, strict=True)
