import json
import zipfile

import pytest

from gemini_exporter.indexer import build_index, choose_owner, load_conversation
from gemini_exporter.takeout import MissingActivityFile, TakeoutError

BASE = "Takeout/My Activity/Gemini Apps/"
A, B, C, D = "aaaaaa111111", "bbbbbb222222", "cccccc333333", "dddddd444444"


def url(i):
    return {"name": "x", "url": f"https://gemini.google.com/app/{i}"}


def rec(time, title, ids=(), resp="<p>r</p>", extra=None):
    r = {"header": "Gemini Apps", "title": title, "time": time}
    if ids:
        r["details"] = [url(i) for i in ids]
    if resp:
        r["safeHtmlItem"] = [{"html": resp}]
    r.update(extra or {})
    return r


def zipfile_with(tmp_path, name, records):
    p = tmp_path / name
    with zipfile.ZipFile(p, "w") as z:
        z.writestr(BASE + "My Activity.json", json.dumps(records))
    return str(p)


def test_groups_by_conversation_and_orders_chronologically(tmp_path):
    z = zipfile_with(tmp_path, "a.zip", [
        rec("2026-01-02T10:00:00Z", "Prompted second", [A]),
        rec("2026-01-01T10:00:00Z", "Prompted first", [A]),
        rec("2026-01-03T10:00:00Z", "Prompted other", [B]),
    ])
    idx = build_index([z])
    assert set(idx.conversations) == {A, B} and idx.scanned_records == 3
    res = load_conversation(idx, A)
    assert [r.prompt for r in res.records] == ["first", "second"]
    assert idx.conversations[A].title == "first"
    assert [c.conversation_id for c in idx.listing()] == [B, A]  # newest activity first


def test_branched_copy_goes_to_owner_and_conversations_stay_separate(tmp_path):
    z = zipfile_with(tmp_path, "a.zip", [
        rec("2026-01-01T10:00:00Z", "Prompted source msg", [A]),
        rec("2026-02-01T10:00:00Z", "Branched copied msg", [A, B]),   # B has own records -> B owns
        rec("2026-02-01T10:00:05Z", "Prompted continue", [B]),
    ])
    idx = build_index([z])
    assert idx.multi_url_records == 1
    assert idx.conversations[A].record_count == 1
    assert idx.conversations[B].record_count == 2 and idx.conversations[B].branched_records == 1
    assert A in idx.conversations[B].also_ids
    assert [r.action for r in load_conversation(idx, B).records] == ["Branched", "Prompted"]


def test_chain_of_branches_with_unowned_ids_is_not_merged(tmp_path):
    z = zipfile_with(tmp_path, "a.zip", [
        rec("2026-03-01T10:00:00Z", "Branched m", [A, B, C]),   # only C has own records
        rec("2026-03-01T10:01:00Z", "Prompted c", [C]),
        rec("2026-03-05T10:00:00Z", "Prompted unrelated", [D]),
    ])
    idx = build_index([z])
    assert set(idx.conversations) == {C, D}
    assert idx.conversations[C].record_count == 2


def test_multi_url_prompted_goes_to_nearest_candidate():
    singles = {A: [100.0, 200.0], B: [10000.0]}
    assert choose_owner((A, B), 150.0, singles) == A
    assert choose_owner((A, B), 9900.0, singles) == B
    assert choose_owner((C, B), 5.0, singles) == B          # only B has own records
    assert choose_owner((C, D), 5.0, singles) == C          # none has: first URL
    assert choose_owner((A, B), None, singles) == A


def test_records_without_url_are_unassigned_not_conversations(tmp_path):
    z = zipfile_with(tmp_path, "a.zip", [
        rec("2026-01-01T10:00:00Z", "Created Gemini Canvas titled X", resp=""),
        rec("2026-01-01T10:01:00Z", "Cleared previous feedback", resp=""),
        rec("2026-01-01T10:02:00Z", "Prompted hi", [A]),
        {"title": "Prompted no time", "details": [url(B)]},   # missing metadata
        "not a record",
    ])
    idx = build_index([z])
    assert idx.unassigned_records == 2 and idx.skipped_malformed == 1
    assert set(idx.conversations) == {A, B}
    assert idx.conversations[B].first_dt is None
    assert load_conversation(idx, B).records[0].prompt == "no time"


def test_multiple_zips_and_duplicate_rows(tmp_path):
    r1 = rec("2026-01-01T10:00:00Z", "Prompted one", [A])
    z1 = zipfile_with(tmp_path, "1.zip", [r1, rec("2026-01-01T11:00:00Z", "Prompted two", [A])])
    z2 = zipfile_with(tmp_path, "2.zip", [r1, rec("2026-01-01T12:00:00Z", "Prompted three", [A])])
    idx = build_index([z1, z2])
    assert idx.duplicates_removed == 1 and idx.conversations[A].record_count == 3
    assert [r.prompt for r in load_conversation(idx, A).records] == ["one", "two", "three"]


def test_zip_without_activity_and_attachments_counted(tmp_path):
    empty = tmp_path / "e.zip"
    with zipfile.ZipFile(empty, "w") as z:
        z.writestr(BASE + "photo.jpg", b"x")
    z1 = zipfile_with(tmp_path, "1.zip", [
        rec("2026-01-01T10:00:00Z", "Prompted pic", [A], extra={"attachedFiles": ["photo.jpg"]})])
    idx = build_index([str(empty), z1])        # attachment-only ZIP alongside the JSON ZIP
    assert idx.conversations[A].attachment_refs == 1
    assert load_conversation(idx, A).records[0].attachments[0].filename == "photo.jpg"
    with pytest.raises(MissingActivityFile):
        build_index([str(empty)])
    with pytest.raises(TakeoutError):
        build_index([])


# ---- batch A: hardening -------------------------------------------------------------------------
from gemini_exporter.indexer import audit_report, owner_is_certain  # noqa: E402


def test_generator_input_is_read_once_and_loadable_later(tmp_path):
    z = zipfile_with(tmp_path, "a.zip", [rec("2026-01-01T10:00:00Z", "Prompted hi", [A])])
    idx = build_index(p for p in [z])                       # one-shot iterable
    assert idx.zip_paths == [z]
    assert load_conversation(idx, A).records[0].prompt == "hi"


def test_same_time_and_title_but_different_urls_are_not_merged(tmp_path):
    z = zipfile_with(tmp_path, "a.zip", [
        rec("2026-01-01T10:00:00Z", "Prompted same", [A]),
        rec("2026-01-01T10:00:00Z", "Prompted same", [B]),
        rec("2026-01-01T10:00:00Z", "Prompted same", [A]),   # true duplicate of the first
    ])
    idx = build_index([z])
    assert idx.duplicates_removed == 1
    assert idx.conversations[A].record_count == 1 and idx.conversations[B].record_count == 1


def test_attachment_count_is_distinct_names_and_matches_opened_view(tmp_path):
    z = zipfile_with(tmp_path, "a.zip", [
        rec("2026-01-01T10:00:00Z", "Prompted one", [A], extra={"attachedFiles": ["x.jpg", "y.jpg"], "imageFile": "x.jpg"}),
        rec("2026-01-01T10:01:00Z", "Prompted two", [A], extra={"attachedFiles": ["x.jpg"],
                                                                 "subtitles": [{"name": "- z.pdf", "url": "z.pdf"}]}),
    ])
    idx = build_index([z])
    assert idx.conversations[A].attachment_refs == 3          # x.jpg, y.jpg, z.pdf (subtitle-only counted)
    assert load_conversation(idx, A).attachment_count == idx.conversations[A].attachment_refs


def test_uncertain_ownership_is_recorded_for_audit(tmp_path):
    z = zipfile_with(tmp_path, "a.zip", [
        rec("2026-01-01T10:00:00Z", "Prompted own a", [A]),
        rec("2026-01-02T10:00:00Z", "Prompted own b", [B]),
        rec("2026-01-01T10:00:05Z", "Prompted shared", [A, B]),   # both have own records -> uncertain
        rec("2026-01-03T10:00:00Z", "Branched copy", [A, C]),     # only A has own records -> certain
        rec("2026-01-04T10:00:00Z", "Branched orphan", [C, D]),   # neither has own records -> uncertain
    ])
    idx = build_index([z])
    owners = {u["candidates"][0] + u["candidates"][1]: u for u in idx.uncertain}
    assert len(idx.uncertain) == 2 and idx.multi_url_records == 3
    assert owners[A + B]["owner"] == A and owners[C + D]["owner"] == C
    assert idx.conversations[A].uncertain_records == 1 and idx.conversations[C].uncertain_records == 1
    assert idx.conversations[B].uncertain_records == 0
    assert owner_is_certain((A, C), {A: [1.0]}) and not owner_is_certain((A, B), {A: [1.0], B: [2.0]})
    assert not owner_is_certain((C, D), {})


def test_audit_report_accounts_for_every_record(tmp_path):
    z = zipfile_with(tmp_path, "a.zip", [
        rec("2026-01-01T10:00:00Z", "Created Gemini Canvas titled X", resp=""),
        rec("2026-01-01T10:01:00Z", "Prompted a", [A]),
        rec("2026-01-01T10:02:00Z", "Prompted a", [A]),
        rec("2026-01-01T10:03:00Z", "Branched b", [A, B]),
        rec("2026-01-01T10:03:00Z", "Prompted a", [A]),
        "junk",
    ])
    idx = build_index([z])
    a = audit_report(idx)
    assert a["scanned_records"] == 6
    assert (a["assigned_records"] + a["unassigned_records"] + a["duplicates_removed"] + a["skipped_malformed"]) == a["scanned_records"]
    assert a["unassigned_keys"] == [[0, 0]]
    assert a["alternative_urls"] == {A: [B]}                    # B has no own records, so it is only an alternative URL
    json.dumps(a)                                              # must be JSON-serialisable


def test_replaced_or_changed_zip_is_refused_not_misread(tmp_path):
    z = zipfile_with(tmp_path, "a.zip", [rec("2026-01-01T10:00:00Z", "Prompted hi", [A])])
    idx = build_index([z])
    zipfile_with(tmp_path, "a.zip", [rec("2026-01-01T10:00:00Z", "Prompted DIFFERENT and longer", [B]),
                                    rec("2026-01-01T10:00:01Z", "Prompted more", [B])])   # same path, new content
    with pytest.raises(TakeoutError, match="changed or was replaced"):
        load_conversation(idx, A)
