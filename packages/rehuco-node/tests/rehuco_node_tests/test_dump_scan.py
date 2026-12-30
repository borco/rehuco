"""Tests for ``rehuco-dump-scan``: an image scan printed as JSON (#323).

The sidecars are real files, since what is asked is whether a real one prints.
"""

import json
from pathlib import Path

from pytest import CaptureFixture, fixture, mark, raises
from rehuco_core import ListedImage, ScannedImage, ScanSidecar, WorkingImage, scan_sidecar_path
from rehuco_node.dump_scan import main


@fixture(name="record")
def fixture_record(tmp_path: Path) -> Path:
    """A record with a scan of two images, one of them broken.

    :param tmp_path: where it is written.
    :returns: the ``.rehu``, itself not there: only its sidecar is asked for.
    """
    record = tmp_path / "info.rehu"
    with ScanSidecar.open_to_write(scan_sidecar_path(record)) as sidecar:
        sidecar.write(
            [
                ScannedImage(
                    ("手.jpg", 10, "00000001", 0), 200, 100, "abc", working=WorkingImage(128, 128, 64, b"webp")
                ),
                ScannedImage(("broken.jpg", 20, "00000002", 0), error="cut short"),
            ]
        )
        sidecar.replace_listing([ListedImage("pack.zip", key) for key in sidecar.scans()])
    return record


@mark.parametrize("suffix", [".rehu", ".rehuimg"])
def test_a_scan_is_printed_by_its_record_or_its_own_name(
    record: Path, suffix: str, capsys: CaptureFixture[str]
) -> None:
    """The record and the sidecar name the same scan, a working image printed as its size.

    **Test steps:**

    * print the scan by each name
    * verify the header, both rows, the listing, the name's own characters and exit status 0
    """
    assert main([str(record.with_suffix(suffix))]) == 0

    out = capsys.readouterr().out
    dump = json.loads(out)
    assert (dump["application_id"], dump["version"]) == ("RHIM", 3)
    assert [listed["archive"] for listed in dump["listing"]] == ["pack.zip", "pack.zip"]
    assert dump["images"][0]["hash_value"] == "00000001"
    assert [(image["name"], image["error"]) for image in dump["images"]] == [
        ("手.jpg", None),
        ("broken.jpg", "cut short"),
    ]
    assert dump["images"][0]["working_image"] == {"made_for": 128, "width": 128, "height": 64, "bytes": 4}
    assert "手.jpg" in out


def test_no_scan_is_said_on_stderr(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    """A record that was never scanned prints nothing on stdout, and nothing is created beside it.

    **Test steps:**

    * print the scan of a record that has none
    * verify exit status 1, the reason on stderr, and an empty folder
    """
    assert main([str(tmp_path / "info.rehu")]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "There is no scan to read" in captured.err
    assert not list(tmp_path.iterdir())


def test_a_file_that_is_no_scan_is_said_on_stderr(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    """Another program's file at the sidecar's name is refused with the reason.

    **Test steps:**

    * print a ``.rehuimg`` holding plain text
    * verify exit status 1 and the reason on stderr
    """
    path = tmp_path / "info.rehuimg"
    path.write_text("not a database, and long enough to be read as a header" * 4, encoding="utf-8")

    assert main([str(path)]) == 1

    assert "is not a scan file" in capsys.readouterr().err


def test_another_kind_of_file_is_a_bad_command_line(capsys: CaptureFixture[str]) -> None:
    """Only a record or its sidecar is taken.

    **Test steps:**

    * name a zip
    * verify the usage error, exit status 2
    """
    with raises(SystemExit) as stopped:
        main(["pack.zip"])

    assert stopped.value.code == 2
    assert "neither a .rehu record nor a .rehuimg file" in capsys.readouterr().err
