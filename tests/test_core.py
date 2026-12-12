import json, os, re, zipfile
import pytest

from gemini_exporter.urls import parse_conversation_url, InvalidConversationUrl, conversation_id_from_activity_url
from gemini_exporter.takeout import extract_conversation, check_zip, TakeoutError, MissingActivityFile
from gemini_exporter.sanitize import sanitize_html
from gemini_exporter.htmltext import html_to_text
from gemini_exporter.export_txt import render_txt, write_txt
from gemini_exporter.export_html import render_html, write_html

MEMBER = "Takeout/My Activity/Gemini Apps/My Activity.json"
CID = "89fe4cf08a0290d4"
URL = f"https://gemini.google.com/app/{CID}"
# Optional: point GEMINI_TEST_TAKEOUT at your own Takeout ZIPs (os.pathsep-separated) to also run the
# real-archive checks. Without it those tests are skipped.
_REAL = [p for p in os.environ.get("GEMINI_TEST_TAKEOUT", "").split(os.pathsep) if p]
REAL1 = _REAL[0] if len(_REAL) > 0 else ""
REAL2 = _REAL[1] if len(_REAL) > 1 else ""


def rec(time, prompt, html="<p>ok</p>", cid=CID, url=None, **extra):
    r = {"header": "Gemini Apps", "title": "Prompted " + prompt, "time": time,
         "details": [{"name": url or f"https://gemini.google.com/app/{cid}", "url": url or f"https://gemini.google.com/app/{cid}"}]}
    if html is not None:
        r["safeHtmlItem"] = [{"html": html}]
    r.update(extra)
    return r


def make_zip(path, records, member=MEMBER, raw=None):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(member, raw if raw is not None else json.dumps(records, ensure_ascii=False))
    return str(path)


def run(tmp_path, records, **kw):
    z = make_zip(tmp_path / "a.zip", records, **kw)
    return extract_conversation([z], parse_conversation_url(URL))


# 1-2 URL validation / id
@pytest.mark.parametrize("u", [URL, URL + "/", URL + "?hl=en", "gemini.google.com/app/" + CID,
                               "https://gemini.google.com/u/1/app/" + CID, "  " + URL + "  "])
def test_valid_urls(u):
    ref = parse_conversation_url(u)
    assert ref.conversation_id == CID and ref.url == URL


@pytest.mark.parametrize("u", ["", "hello", "https://example.com/app/" + CID, "https://gemini.google.com/",
                               "https://gemini.google.com/share/abc123def456", "ftp://gemini.google.com/app/" + CID,
                               "https://gemini.google.com/app/"])
def test_invalid_urls(u):
    with pytest.raises(InvalidConversationUrl):
        parse_conversation_url(u)


def test_share_url_message():
    with pytest.raises(InvalidConversationUrl, match="Share"):
        parse_conversation_url("https://gemini.google.com/share/abc123def456")


# 3-4 matching + trailing slash
def test_matching_and_trailing_slash(tmp_path):
    recs = [rec("2026-01-01T10:00:00Z", "a", url=URL + "/"), rec("2026-01-01T11:00:00Z", "b"),
            rec("2026-01-01T12:00:00Z", "other", cid="ffffffffffff")]
    r = run(tmp_path, recs)
    assert [x.prompt for x in r.records] == ["a", "b"]
    assert conversation_id_from_activity_url(URL + "/") == CID
    assert conversation_id_from_activity_url(None) is None


def test_exact_id_not_substring(tmp_path):
    r = run(tmp_path, [rec("2026-01-01T10:00:00Z", "x", cid=CID + "99")])
    assert r.record_count == 0


def test_multi_url_record(tmp_path):
    rr = rec("2026-01-01T10:00:00Z", "x")
    rr["details"].append({"url": "https://gemini.google.com/app/608c729679b42518"})
    assert run(tmp_path, [rr]).record_count == 1


# 5-6 sorting, multiple records
def test_chronological(tmp_path):
    recs = [rec("2026-03-01T10:00:00Z", "third"), rec("2026-01-01T10:00:00Z", "first"), rec("2026-02-01T10:00:00Z", "second")]
    r = run(tmp_path, recs)
    assert [x.prompt for x in r.records] == ["first", "second", "third"]
    assert r.date_range[0] < r.date_range[1]
    assert r.prompt_count == 3 and r.response_count == 3


# 7-9 missing fields
def test_missing_safehtml_and_empty(tmp_path):
    recs = [rec("2026-01-01T10:00:00Z", "no html", html=None), rec("2026-01-01T11:00:00Z", "empty", html=""),
            rec("2026-01-01T12:00:00Z", "blank", html="<p> </p>")]
    r = run(tmp_path, recs)
    assert r.record_count == 3 and r.missing_response_count == 3 and r.response_count == 0
    assert "(no response recorded)" in render_txt(r)
    assert "No response recorded" in render_html(r)


def test_missing_attachment_metadata_and_nulls(tmp_path):
    bad = {"title": None, "time": None, "details": [None, {"url": None}, {"url": URL}], "attachedFiles": None,
           "imageFile": None, "subtitles": [None, {"name": 5}], "safeHtmlItem": [None, {"html": None}]}
    r = run(tmp_path, [bad, rec("2026-01-01T10:00:00Z", "ok")])
    assert r.record_count == 2 and r.attachment_count == 0


def test_attachments_detected(tmp_path):
    r = run(tmp_path, [rec("2026-01-01T10:00:00Z", "p", attachedFiles=["a.jpg", "b.pdf"], imageFile="a.jpg",
                           subtitles=[{"name": "Attached 2 files."}, {"name": "-  a.jpg", "url": "a.jpg"}])])
    assert r.attachment_count == 2
    names = [a.display_name for a in r.records[0].attachments]
    assert "a.jpg" in names and "b.pdf" in names
    assert "b.pdf" in render_txt(r) and "b.pdf" in render_html(r)


# 10-11 zips
def test_multiple_zips_only_one_has_json(tmp_path):
    z1 = make_zip(tmp_path / "1.zip", [rec("2026-01-01T10:00:00Z", "hi")])
    z2 = tmp_path / "2.zip"
    with zipfile.ZipFile(z2, "w") as z:
        z.writestr("Takeout/My Activity/Gemini Apps/pic.jpg", b"x")
    for order in ([z1, str(z2)], [str(z2), z1]):
        r = extract_conversation(order, parse_conversation_url(URL))
        assert r.record_count == 1


def test_path_variation(tmp_path):
    r = run(tmp_path, [rec("2026-01-01T10:00:00Z", "hi")], member="Takeout 2/My Activity/Gemini Apps/My Activity.json")
    assert r.record_count == 1


def test_missing_activity_json(tmp_path):
    p = tmp_path / "x.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Takeout/My Activity/Gemini Apps/My Activity.html", "<html></html>")
    assert check_zip(str(p)).has_activity is False
    with pytest.raises(MissingActivityFile, match="JSON"):
        extract_conversation([str(p)], parse_conversation_url(URL))


# 12 large
def test_large_json(tmp_path):
    filler = "<p>" + "lorem ipsum " * 100 + "</p>"
    recs = [rec(f"2026-01-01T{i % 24:02d}:00:00Z", f"p{i}", html=filler, cid=f"{i:016x}") for i in range(20000)]
    recs.append(rec("2026-01-02T00:00:00Z", "needle"))
    r = run(tmp_path, recs)
    assert r.scanned_records == 20001 and r.record_count == 1 and r.records[0].prompt == "needle"


# 13 unicode
def test_unicode_hebrew(tmp_path):
    r = run(tmp_path, [rec("2026-01-01T10:00:00Z", "שלום עולם \U0001F600", html="<p><strong>כן</strong>, יהיו לך קוביות</p>")])
    p = tmp_path / "o.txt"
    write_txt(r, str(p))
    t = p.read_bytes().decode("utf-8")
    assert "שלום עולם \U0001F600" in t and "כן, יהיו לך קוביות" in t
    h = tmp_path / "o.html"
    write_html(r, str(h))
    assert "שלום עולם" in h.read_text(encoding="utf-8") and "dir='auto'" in h.read_text(encoding="utf-8")


# 14 formatting
def test_text_formatting():
    t = html_to_text("<h2>Title</h2><p>Para one</p><ul><li>a</li><li>b</li></ul><ol><li><p>x</p></li></ol><pre><code>print(1)\n  x</code></pre>")
    assert "## Title" in t and "- a" in t and "- b" in t and "1. x" in t and "```\nprint(1)\n  x\n```" in t
    assert not re.search(r"<[a-z/]", t)


def test_html_formatting_preserved(tmp_path):
    src = "<h3>H</h3><p>a <strong>b</strong> <em>c</em> <a href='https://x.org'>l</a></p><table><tr><th>t</th></tr><tr><td>1</td></tr></table><ul><li>i</li></ul><pre><code>c</code></pre>"
    out = render_html(run(tmp_path, [rec("2026-01-01T10:00:00Z", "p", html=src)]))
    for frag in ("<h3 dir=\"auto\">", "<strong>b</strong>", "<em>c</em>", "<table>", "<ul>", "<pre>", 'href="https://x.org"'):
        assert frag in out


def test_html_self_contained(tmp_path):
    out = render_html(run(tmp_path, [rec("2026-01-01T10:00:00Z", "p")]))
    assert not re.search(r"(src|href)=['\"]https?://(?!gemini)", out)
    assert "<link" not in out and "@import" not in out and out.count("<script") == 1


# 15 sanitization
@pytest.mark.parametrize("evil", [
    "<script>alert(1)</script><p>x</p>", "<img src=x onerror=alert(1)>", "<p onclick='a()'>x</p>",
    "<a href='javascript:alert(1)'>x</a>", "<iframe src='https://evil.example'></iframe>",
    "<a href='data:text/html;base64,AAAA'>x</a>", "<svg onload=alert(1)></svg>", "<object data='x'></object>",
    "<form action='https://e.example'><input></form>", "<style>body{background:url(https://e.example)}</style>"])
def test_sanitization(evil):
    s = sanitize_html(evil).lower()
    for bad in ("<script", "onerror", "onclick", "onload", "javascript:", "<iframe", "data:", "<svg", "<object", "<form", "<style", "<img", "evil.example", "e.example"):
        assert bad not in s


def test_sanitize_keeps_safe_and_rel():
    s = sanitize_html("<p>a <b>b</b> <a href='https://ok.org'>l</a></p>")
    assert "<b>b</b>" in s and "noopener" in s


# 16 duplicates
def test_duplicates(tmp_path):
    a = rec("2026-01-01T10:00:00Z", "same")
    r = run(tmp_path, [a, dict(a), rec("2026-01-01T10:00:00Z", "different")])
    assert r.record_count == 2 and r.duplicates_removed == 1 and r.warnings


def test_duplicates_across_zips(tmp_path):
    a = rec("2026-01-01T10:00:00Z", "same")
    z1, z2 = make_zip(tmp_path / "1.zip", [a]), make_zip(tmp_path / "2.zip", [a])
    assert extract_conversation([z1, z2], parse_conversation_url(URL)).record_count == 1


# 17 not found
def test_not_found(tmp_path):
    r = run(tmp_path, [rec("2026-01-01T10:00:00Z", "x", cid="abcdef123456")])
    assert r.record_count == 0 and r.date_range is None


# 18 invalid zips
def test_invalid_zip(tmp_path):
    p = tmp_path / "bad.zip"
    p.write_bytes(b"this is not a zip")
    assert check_zip(str(p)).ok is False
    with pytest.raises(TakeoutError, match="not a valid ZIP"):
        extract_conversation([str(p)], parse_conversation_url(URL))
    assert check_zip(str(tmp_path / "nope.zip")).ok is False
    with pytest.raises(TakeoutError):
        extract_conversation([], parse_conversation_url(URL))


def test_malformed_json(tmp_path):
    with pytest.raises(TakeoutError, match="not valid JSON"):
        run(tmp_path, None, raw="<html>not json</html>")


def test_malformed_records_skipped(tmp_path):
    r = run(tmp_path, ["junk", 5, None, rec("2026-01-01T10:00:00Z", "ok")])
    assert r.record_count == 1 and r.skipped_malformed == 3


def test_source_not_modified(tmp_path):
    z = make_zip(tmp_path / "a.zip", [rec("2026-01-01T10:00:00Z", "ok")])
    before = open(z, "rb").read()
    extract_conversation([z], parse_conversation_url(URL))
    assert open(z, "rb").read() == before


# regression on the real archives
@pytest.mark.skipif(not (os.path.isfile(REAL1) and os.path.isfile(REAL2)), reason="real Takeout archives not available")
def test_real_takeout_regression(tmp_path):
    r = extract_conversation([REAL1, REAL2], parse_conversation_url(URL))
    assert r.record_count >= 540
    # the only response-less records hold nothing but stray '.' bullets (filtered on purpose)
    assert all(not re.sub(r'<[^>]+>|\s', '', x.response_html).strip('.') for x in r.records if not x.has_response)
    assert all(x.dt for x in r.records)
    assert [x.dt for x in r.records] == sorted(x.dt for x in r.records)
    assert r.records[0].prompt.startswith("מה כדאי להכין אחרי אימון")
    txt = tmp_path / "r.txt"; htm = tmp_path / "r.html"
    write_txt(r, str(txt)); write_html(r, str(htm))
    assert txt.stat().st_size > 100000 and htm.stat().st_size > 100000
    h = htm.read_text(encoding="utf-8").lower()
    assert "javascript:" not in h and not re.search(r"\son[a-z]+=", h)
