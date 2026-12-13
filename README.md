# Gemini Archive (Phase 1)

Browse every conversation in your own Google Takeout (My Activity -> Gemini Apps, JSON) and export any one of them as a readable **TXT** file or a polished **HTML** chat page. HTML exports link attachments from an `attachments/` folder next to the page.

Everything runs locally. Nothing is uploaded, no Google sign-in or API key is needed, and no Share links are created.

## Quick start (Windows)

1. Install Python 3.10+ (3.14 was used for development).
2. Double-click `run.bat` (installs dependencies on first run), or:

```
py -3 -m pip install -r requirements.txt
py -3 -m gemini_exporter
```

## Exporting from Google Takeout

1. Open Google Takeout.
2. Click **Deselect all**.
3. Scroll down to **My Activity** and check its box (do NOT select the separate "Gemini" product, which only exports Gem configurations).
4. Under **My Activity**, click **Multiple formats** and change **Activity records** from HTML to **JSON**, then click **OK**.
5. Click **All activity data included**, click **Deselect all**, select **ONLY Gemini Apps**, and click **OK**.
6. Click **Next step**.
7. Click **Create export**.
8. Wait until Google notifies you that the export is ready.
9. Download the generated ZIP archive(s).

Important: Under My Activity, Activity records must be set to JSON (not HTML), and only "Gemini Apps" should be selected.

## Workflow

1. Drag your Takeout ZIP file(s) into the app (or browse). They are validated and never extracted or modified.
2. The archive is indexed automatically (about a second for ~9,000 records). `My Activity.json` is streamed from whichever ZIP holds it.
3. Pick a conversation in the sidebar (newest activity first; search matches title, date and ID). It is loaded on demand and shown as a chat.
4. Export that conversation as TXT or HTML. There is deliberately no "export all".
5. "Save audit report" writes a JSON file accounting for every record, including records without a conversation URL and conversations whose ownership is uncertain.

## Architecture

```
gemini_exporter/
  urls.py        URL validation, conversation-ID extraction
  indexer.py     Two-pass archive index: summaries first, one conversation loaded lazily
  attachments.py Locate attachments across ZIPs, copy with size verification (never overwrites)
  takeout.py     ZIP discovery + streaming extraction (ijson), dedupe, sorting
  models.py      ActivityRecord / ExtractionResult
  htmltext.py    Gemini HTML -> clean plain text (TXT exporter)
  sanitize.py    HTML sanitiser (nh3 allow-list)
  export_txt.py  TXT exporter
  export_html.py Self-contained HTML exporter (inline CSS/JS)
  gui.py         PySide6 UI; extraction runs in a QThread worker
tests/           pytest suite (core + GUI workflow, offscreen)
```

The core has no GUI imports. The ~100 MB JSON is streamed straight from the ZIP with `ijson`, and only matching records are kept in memory, so extraction of the real archive takes under a second.

## Security

- Imported HTML is sanitised with an allow-list (`nh3`): scripts, event handlers, `javascript:`/`data:` URLs, images, frames, forms, SVG and styles are removed. Links get `rel="noopener noreferrer nofollow"`.
- The exported HTML carries a strict Content-Security-Policy (`default-src 'none'`), has no external requests, and contains one small inline script for theme, copy and print buttons.
- Source ZIP files are only opened read-only.
- Exported files can contain sensitive private conversations. Store them carefully.

## Tests

```
py -3 -m pytest -q
```

The suite covers URL parsing, the indexer, grouping and audit, lazy loading, search, titles and file names, attachment copying,  ordering, duplicates, missing and null fields, empty responses, attachments, multiple/invalid ZIPs, missing `My Activity.json`, a 20,000-record file, Hebrew/Unicode, formatting, sanitisation, and the full GUI workflow. Tests using the real Takeout files are skipped automatically if those files are absent.

## Known limitations

- Takeout stores only the final text of each response. Images, charts or canvases Gemini generated are not included, and some formatting (for example link text) may already be stripped in the archive itself.
- Attachments are linked (not embedded) in HTML exports; files missing from the ZIPs are listed by name only. Name clashes in an existing `attachments/` folder get a `_2`, `_3` suffix.
- Timestamps are shown in UTC.
- A record carrying several conversation URLs (mostly 'Branched') belongs to one conversation (the candidate with its own records nearest in time); the others are noted, never merged. Records with no URL (Created, Cleared, ...) are counted but not shown.
- Search covers titles, dates and IDs, not message text.
- PDF and JSON export are not implemented yet.
- 'Branched' is hidden in the sidebar/viewer title only; exports keep Takeout's text.

## Phase 2 (not implemented)

Investigate whether Takeout product selection and export configuration can be safely automated. Also: packaging to a Windows executable (for example PyInstaller), embedding attachments, local-time display, and syntax highlighting for code blocks.
