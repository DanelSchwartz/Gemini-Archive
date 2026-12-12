import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import re

import pytest

from gemini_exporter.export_html import render_html
from gemini_exporter.export_txt import render_txt
from gemini_exporter.models import ExtractionResult
from gemini_exporter.urls import parse_conversation_url

pytest.importorskip("PySide6")
from gemini_exporter import gui  # noqa: E402

REF = parse_conversation_url("https://gemini.google.com/app/89fe4cf08a0290d4")


def test_exports_show_title_when_known_and_stay_unchanged_otherwise():
    titled = ExtractionResult(ref=REF, title='שלום <b>"x"</b>')
    html = render_html(titled)
    assert "<title>שלום &lt;b&gt;&quot;x&quot;&lt;/b&gt;</title>" in html and "<b>" not in html.split("<main")[0].split("<h1")[1]
    assert re.search(r"<h1 dir='auto'>שלום", html)
    assert "Title: שלום" in render_txt(titled)
    plain = ExtractionResult(ref=REF)
    assert "<title>Gemini Conversation Export</title>" in render_html(plain) and "Title:" not in render_txt(plain)


def test_branched_prefix_is_stripped_for_display_only():
    assert gui.display_title("Branched hello there") == "hello there"
    assert gui.display_title("Branched") == "Branched"
    assert gui.display_title("Prompted-like title") == "Prompted-like title"
    r = ExtractionResult(ref=REF, title="Branched hello")
    assert "Title: Branched hello" in render_txt(r)               # exports keep the Takeout text


def test_default_filename_is_safe_and_falls_back_to_id():
    r = ExtractionResult(ref=REF, title='a/b:c*"d"?<e>|' + "x" * 200)
    name = gui.default_filename(r, ".html")
    assert name.endswith(" - 89fe4cf08a0290d4.html") and not re.search(r'[<>:"/\\|?*]', name) and len(name) < 110
    assert gui.default_filename(ExtractionResult(ref=REF), ".txt") == "gemini-conversation-89fe4cf08a0290d4.txt"
    assert gui.default_filename(ExtractionResult(ref=REF, title="???"), ".txt") == "gemini-conversation-89fe4cf08a0290d4.txt"
    assert gui.default_filename(ExtractionResult(ref=REF, title="שלום עולם"), ".txt").startswith("שלום עולם - ")
