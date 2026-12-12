import re

from gemini_exporter.export_html import render_html
from gemini_exporter.models import ExtractionResult
from gemini_exporter.urls import parse_conversation_url


def test_print_forces_light_palette():
    page = render_html(ExtractionResult(ref=parse_conversation_url('https://gemini.google.com/app/89fe4cf08a0290d4')))
    block = re.search(r'@media print\{(.*?)\}\s*</style>', page, re.S).group(1)
    assert ':root[data-theme]' in block and '--text:#000' in block and '--user:#f2f2f2' in block
