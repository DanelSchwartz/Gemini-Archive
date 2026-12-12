import re
import zipfile
from datetime import datetime, timezone

from gemini_exporter.export_html import render_html, write_html_bundle
from gemini_exporter.models import ActivityRecord, Attachment, ExtractionResult
from gemini_exporter.urls import parse_conversation_url

BASE = "Takeout/My Activity/Gemini Apps/"
REF = parse_conversation_url("https://gemini.google.com/app/89fe4cf08a0290d4")


def result(names):
    rec = ActivityRecord("2026-01-01T10:00:00Z", datetime(2026, 1, 1, 10, tzinfo=timezone.utc), "prompt", "Prompted",
                         "<p>ok</p>", "ok", [Attachment(n, n) for n in names])
    return ExtractionResult(ref=REF, records=[rec])


def make_zips(tmp_path):
    z1 = tmp_path / "1.zip"
    z2 = tmp_path / "2.zip"
    with zipfile.ZipFile(z1, "w") as z:
        z.writestr(BASE + "My Activity.json", "[]")
        z.writestr(BASE + "1000154512.jpg", b"\xff\xd8img1")
    with zipfile.ZipFile(z2, "w") as z:
        z.writestr(BASE + "1000154513.jpg", b"\xff\xd8img2")
        z.writestr(BASE + "my notes.pdf", b"%PDF")
    return [str(z1), str(z2)]


def test_bundle_links_resolve_across_zips_and_missing_are_not_linked(tmp_path):
    out = tmp_path / "export"
    out.mkdir()
    names = ["1000154512.jpg", "1000154513.jpg", "my notes.pdf", "gone.jpg"]
    rep = write_html_bundle(result(names), str(out / "conversation.html"), make_zips(tmp_path))
    assert rep["linked"] == 3 and rep["missing"] == ["gone.jpg"] and not rep["failed"]
    page = (out / "conversation.html").read_text(encoding="utf-8")
    hrefs = re.findall(r"href='(attachments/[^']+)'", page)
    assert "attachments/1000154512.jpg" in hrefs and "attachments/1000154513.jpg" in hrefs
    assert "attachments/my%20notes.pdf" in hrefs
    for h in set(hrefs):
        from urllib.parse import unquote
        assert (out / unquote(h)).is_file()  # every link resolves relative to the HTML file
    assert "gone.jpg" in page and "not in archive" in page and "attachments/gone.jpg" not in page
    assert "<img class='thumb'" in page and "img-src data: file:" in page


def test_without_links_keeps_plain_labels_and_strict_csp():
    page = render_html(result(["a.jpg"]))
    assert "<a class='att'" not in page and "<img" not in page and "img-src data:" in page and "file:" not in page


def test_no_available_attachments_creates_no_folder_or_image_csp(tmp_path):
    out = tmp_path / "e"
    out.mkdir()
    write_html_bundle(result(["nope.jpg"]), str(out / "c.html"), make_zips(tmp_path))
    assert not (out / "attachments").exists()
    assert "file:" not in (out / "c.html").read_text(encoding="utf-8")


def test_csp_still_blocks_network_and_scripts(tmp_path):
    out = tmp_path / "e"
    out.mkdir()
    write_html_bundle(result(["1000154512.jpg"]), str(out / "c.html"), make_zips(tmp_path))
    csp = re.search(r'Content-Security-Policy. content="([^"]+)"', (out / "c.html").read_text(encoding="utf-8")).group(1)
    assert "default-src 'none'" in csp and "unsafe-inline" not in csp and "http" not in csp and "@@" not in csp


def test_hostile_filename_is_escaped(tmp_path):
    z = tmp_path / "z.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(BASE + "x\"onerror=\"a.jpg", b"1")
    out = tmp_path / "o"
    out.mkdir()
    write_html_bundle(result(['x"onerror="a.jpg']), str(out / "c.html"), [str(z)])
    page = (out / "c.html").read_text(encoding="utf-8")
    assert not re.search(r"\sonerror=", page)
