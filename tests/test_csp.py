import base64, hashlib, re

from gemini_exporter.export_html import render_html
from gemini_exporter.models import ExtractionResult
from gemini_exporter.urls import parse_conversation_url


def _hash(text):
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode('utf-8')).digest()).decode('ascii') + "'"


def test_csp_uses_hashes_not_unsafe_inline():
    page = render_html(ExtractionResult(ref=parse_conversation_url('https://gemini.google.com/app/89fe4cf08a0290d4')))
    csp = re.search(r'Content-Security-Policy. content="([^"]+)"', page).group(1)
    assert 'unsafe-inline' not in csp and "base-uri 'none'" in csp and "form-action 'none'" in csp
    css = re.search(r'<style>(.*?)</style>', page, re.S).group(1)
    js = re.search(r'<script>(.*?)</script>', page, re.S).group(1)
    assert _hash(css) in csp and _hash(js) in csp
    assert '@@' not in csp
