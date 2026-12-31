"""Tests for :meth:`rehuco_core.ContentImageScanner.loose_entries` (#812): which of some files are a record's loose
images, for a viewer over one folder."""

from pathlib import Path

from rehuco_core import CONTENT_IMAGE_EXTENSIONS, EXCLUDED_FILE_PATTERNS, ContentImageScanner


def test_only_the_records_images_are_listed_as_the_scan_lists_them(tmp_path: Path) -> None:
    """A screenshot, a text file, a file outside the record's folder and a missing one are left out, and what is listed
    has the key a scan gives it.

    **Test steps:**

    * make a record with a loose image, its screenshot and a note
    * ask for those, a missing file and one outside the folder
    * verify the loose image alone, equal to the scan's entry
    """
    record = tmp_path / "Pack" / "info.rehu"
    (tmp_path / "Pack" / "sub").mkdir(parents=True)
    record.write_text("{}", encoding="utf-8")
    image = record.parent / "sub" / "a.png"
    screenshot = record.parent / "info00.png"
    note = record.parent / "notes.txt"
    outside = tmp_path / "b.png"
    for path in (image, screenshot, note, outside):
        path.write_bytes(b"x")
    scanner = ContentImageScanner(record, CONTENT_IMAGE_EXTENSIONS, None, EXCLUDED_FILE_PATTERNS)

    listed = scanner.loose_entries([screenshot, note, record.parent / "gone.png", outside, image])

    assert listed == scanner.scan()
    assert [entry.name for entry in listed] == ["sub/a.png"]
