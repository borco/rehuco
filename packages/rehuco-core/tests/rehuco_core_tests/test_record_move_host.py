"""Tests for the host the app lends a record's move (#339): the stand-in with nothing installed, and the app's host
once it is.

The ``host`` and ``roots`` fixtures are :mod:`test_move_record_job`'s, imported by name.
"""

from pathlib import Path
from typing import Final
from unittest.mock import MagicMock
from uuid import UUID

from rehuco_core import (
    DEFAULT_SPLIT_LIMIT,
    DEFAULT_TEMPORARY_FOLDER,
    RecordMoveHosting,
    RehurootFile,
    ReplacementRule,
)

from rehuco_core_tests.test_move_record_job import (  # noqa: F401  # pylint: disable=unused-import
    SOURCE_ROOT,
    fixture_host,
    fixture_roots,
)

WRITTEN: Final = RehurootFile.new(Path("/r/library.rehuroot"), "//nas/data/library", "Library")


def test_with_no_host_installed_nothing_is_mapped_or_pending() -> None:
    """The stand-in maps no root, knows of no save and no move, and splits at the shipped limit (#680) with no
    replacements (#681).

    **Test steps:**

    * ask a hosting with nothing installed
    * check each answer
    """
    hosting = RecordMoveHosting()

    assert hosting.root_folder(SOURCE_ROOT) is None
    assert hosting.temporary_folder(SOURCE_ROOT) is None
    assert not hosting.save_pending(Path("/r/info.rehu"))
    assert hosting.split_limit() == DEFAULT_SPLIT_LIMIT
    assert hosting.location_rules() == ()
    assert hosting.blocking_move(SOURCE_ROOT) is None
    assert hosting.root_file(SOURCE_ROOT) is None
    hosting.root_file_written(WRITTEN)


def test_an_installed_host_answers_for_every_move(host: MagicMock, roots: dict[UUID, Path]) -> None:
    """Once installed, the app's host answers; taking it back restores the stand-in.

    **Test steps:**

    * install a host and ask each question; then take it back
    * check the host answered, and the stand-in answers again
    """
    hosting = RecordMoveHosting()
    hosting.install(host)
    host.split_limit.return_value = 75
    host.location_rules.return_value = (ReplacementRule(": ", " - "),)
    host.blocking_move.side_effect = lambda root_id: f"Move into {root_id}"

    assert hosting.root_folder(SOURCE_ROOT) == roots[SOURCE_ROOT]
    assert hosting.temporary_folder(SOURCE_ROOT) == DEFAULT_TEMPORARY_FOLDER
    host.temporary_folder.assert_called_with(SOURCE_ROOT)
    assert not hosting.save_pending(Path("/r/info.rehu"))
    assert hosting.split_limit() == 75
    assert hosting.location_rules() == (ReplacementRule(": ", " - "),)
    assert hosting.blocking_move(SOURCE_ROOT) == f"Move into {SOURCE_ROOT}"
    host.root_file.return_value = WRITTEN.path
    assert hosting.root_file(SOURCE_ROOT) == WRITTEN.path
    hosting.root_file_written(WRITTEN)
    host.root_file_written.assert_called_once_with(WRITTEN)
    hosting.install(None)

    assert hosting.root_folder(SOURCE_ROOT) is None
    assert hosting.temporary_folder(SOURCE_ROOT) is None
