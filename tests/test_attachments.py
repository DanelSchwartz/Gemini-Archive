import os
import zipfile
from pathlib import Path

import pytest

from gemini_exporter import attachments as A

BASE = "Takeout/My Activity/Gemini Apps/"


def mk(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return str(path)


@pytest.fixture
def zips(tmp_path):
    z1 = mk(tmp_path / "1.zip", {BASE + "My Activity.json": "[]", BASE + "1000154512.jpg": b"AAA"})
    z2 = mk(tmp_path / "2.zip", {BASE + "1000154513.jpg": b"BBBB", BASE + "doc.pdf": b"%PDF"})
    return [z1, z2]


def test_resolves_across_zip_parts_and_reports_missing(zips):
    r = A.resolve(["1000154512.jpg", "1000154513.jpg", "gone.png"], zips)
    assert set(r.available) == {"1000154512.jpg", "1000154513.jpg"} and r.missing == ["gone.png"]
    assert r.available["1000154513.jpg"].zip_path == zips[1]


def test_activity_json_is_never_an_attachment(zips):
    assert "My Activity.json" not in A.build_index(zips)


def test_copy_creates_verified_relative_links(zips, tmp_path):
    out = tmp_path / "export"
    out.mkdir()
    c = A.copy_attachments(A.resolve(["1000154512.jpg", "1000154513.jpg", "gone.png"], zips), str(out))
    assert c.links == {"1000154512.jpg": "attachments/1000154512.jpg", "1000154513.jpg": "attachments/1000154513.jpg"}
    assert c.missing == ["gone.png"] and not c.failed
    for rel in c.links.values():
        assert (out / rel).is_file()
    assert (out / "attachments" / "1000154513.jpg").read_bytes() == b"BBBB"


def test_no_folder_and_no_links_when_nothing_available(zips, tmp_path):
    c = A.copy_attachments(A.resolve(["nope.jpg"], zips), str(tmp_path))
    assert c.links == {} and not (tmp_path / "attachments").exists()


def test_unsafe_and_colliding_names_are_made_safe(tmp_path):
    z = mk(tmp_path / "z.zip", {BASE + "a:b.jpg": b"1", BASE + "A_B.jpg": b"2"})
    out = tmp_path / "o"
    out.mkdir()
    c = A.copy_attachments(A.resolve(["a:b.jpg", "A_B.jpg"], [z]), str(out))
    assert len(set(c.links.values())) == 2 and all((out / v).is_file() for v in c.links.values())
    assert all(":" not in v for v in c.links.values())


def test_size_mismatch_is_reported_not_linked(zips, tmp_path, monkeypatch):
    r = A.resolve(["1000154512.jpg"], zips)
    loc = r.available["1000154512.jpg"]
    r.available["1000154512.jpg"] = A.Location(loc.zip_path, loc.member, loc.size + 5)
    c = A.copy_attachments(r, str(tmp_path))
    assert c.failed == ["1000154512.jpg"] and c.links == {}
    assert not (tmp_path / "attachments" / "1000154512.jpg").exists()


def test_sources_unmodified(zips, tmp_path):
    before = [Path(z).read_bytes() for z in zips]
    A.copy_attachments(A.resolve(["1000154512.jpg"], zips), str(tmp_path))
    assert [Path(z).read_bytes() for z in zips] == before


def test_is_image():
    assert A.is_image("x.JPG") and A.is_image("y.webp") and not A.is_image("z.pdf")


def test_copy_never_overwrites_existing_files(zips, tmp_path):
    out = tmp_path / "export"
    (out / "attachments").mkdir(parents=True)
    old = out / "attachments" / "1000154512.jpg"
    old.write_bytes(b"USER FILE")
    c = A.copy_attachments(A.resolve(["1000154512.jpg"], zips), str(out))
    assert old.read_bytes() == b"USER FILE"
    assert c.links == {"1000154512.jpg": "attachments/1000154512_2.jpg"}
    assert (out / "attachments" / "1000154512_2.jpg").read_bytes() == b"AAA"
    c2 = A.copy_attachments(A.resolve(["1000154512.jpg"], zips), str(out))   # repeat export: reuses the identical copy
    assert c2.links == {"1000154512.jpg": "attachments/1000154512_2.jpg"} and old.read_bytes() == b"USER FILE"
    assert not (out / "attachments" / "1000154512_3.jpg").exists()


def test_reexport_reuses_identical_files_and_copies_changed_ones(zips, tmp_path):
    out = tmp_path / "export"
    c1 = A.copy_attachments(A.resolve(["1000154512.jpg", "doc.pdf"], zips), str(out))
    c2 = A.copy_attachments(A.resolve(["1000154512.jpg", "doc.pdf"], zips), str(out))
    assert c1.links == c2.links == {"1000154512.jpg": "attachments/1000154512.jpg", "doc.pdf": "attachments/doc.pdf"}
    assert sorted(os.listdir(out / "attachments")) == ["1000154512.jpg", "doc.pdf"]
    (out / "attachments" / "doc.pdf").write_bytes(b"%PDX")          # same size, different hash -> must not be reused
    c3 = A.copy_attachments(A.resolve(["doc.pdf"], zips), str(out))
    assert c3.links == {"doc.pdf": "attachments/doc_2.pdf"}
    (out / "attachments" / "1000154512.jpg").write_bytes(b"AAAA")    # different size -> not reused
    c4 = A.copy_attachments(A.resolve(["1000154512.jpg"], zips), str(out))
    assert c4.links == {"1000154512.jpg": "attachments/1000154512_2.jpg"}
