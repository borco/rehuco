"""Tests for BookmarksNotices: what the window's banner says of a bookmarks file a newer version wrote (#780)."""

import json
from pathlib import Path
from typing import Final

from borco_pyside.widgets import MessageBannerSeverity
from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_agent.bookmarks.bookmarks_notices import BookmarksNotices
from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore
from rehuco_agent.settings import state_file
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .trees import bookmark, values

NEWER: Final = json.dumps({**values(bookmark("a")), "version": 2})
UNREADABLE: Final = json.dumps({"version": 2, "tree": {}})
DAMAGED: Final = "not json"


@fixture(name="file")
def file_fixture() -> RehucoFile:
    """The catalog the store opens.

    :returns: it.
    """
    return RehucoFile.new()


@fixture(name="path")
def path_fixture(file: RehucoFile) -> Path:
    """Where the catalog's bookmarks are.

    :param file: the catalog.
    :returns: the path.
    """
    return user_bookmarks_path(file.rehuco_id)


@fixture(name="store")
def store_fixture(delete_at_teardown: DeleteAtTeardown) -> BookmarksStore:
    """A store with no catalog open.

    :param delete_at_teardown: deletes it and its settings.
    :returns: the store.
    """
    return delete_at_teardown(BookmarksStore(delete_at_teardown(RootCatalogSettings()), shared_identity_settings()))


@fixture(name="notices")
def notices_fixture(store: BookmarksStore) -> BookmarksNotices:
    """The notices of the store.

    :param store: the store.
    :returns: them.
    """
    return BookmarksNotices(store, store)


def test_a_file_of_this_version_says_nothing(
    store: BookmarksStore, notices: BookmarksNotices, file: RehucoFile
) -> None:
    """**Test steps:**

    * verify nothing is said with no catalog open, nor with one whose bookmarks are this version's
    """
    assert not notices.notices
    store.open_catalog(file)
    assert not notices.notices


def test_a_newer_file_that_is_shown_is_a_warning_that_can_be_sent_away(
    store: BookmarksStore, notices: BookmarksNotices, file: RehucoFile, path: Path, state_files: MemoryStateFiles
) -> None:
    """Reading the same file again must not bring back what the reader sent away.

    **Test steps:**

    * open a catalog whose bookmarks a later version saved: verify a warning naming the file
    * dismiss it: verify it is gone, and still is once the file is read again
    * open the catalog again: verify it is back, and gone once the catalog is let go
    """
    state_files.files[path] = NEWER
    heard: list[int] = []
    notices.notices_changed.connect(lambda: heard.append(len(notices.notices)))

    store.open_catalog(file)
    [notice] = notices.notices
    assert notice.severity is MessageBannerSeverity.WARNING
    assert str(path) in notice.text
    assert notice.dismiss is not None

    notice.dismiss()
    store.reload()
    assert not notices.notices

    store.open_catalog(file)
    store.close_catalog()
    assert heard == [1, 0, 1, 0]


@mark.parametrize("text", [UNREADABLE, DAMAGED], ids=["newer", "damaged"])
def test_a_file_that_cannot_be_read_is_an_error_that_can_be_sent_away(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    store: BookmarksStore,
    notices: BookmarksNotices,
    file: RehucoFile,
    path: Path,
    state_files: MemoryStateFiles,
    text: str,
) -> None:
    """What was sent away comes back when the file is no longer what it was said of.

    **Test steps:**

    * open a catalog whose bookmarks are damaged, or a later version's in a shape this one cannot read
    * verify an error naming the file; dismiss it, and verify it is gone, and still is once the file is read again
    * have the file hold what this version can read, and read it again: verify the warning
    """
    state_files.files[path] = text

    store.open_catalog(file)

    [notice] = notices.notices
    assert notice.severity is MessageBannerSeverity.ERROR
    assert str(path) in notice.text
    assert notice.dismiss is not None

    notice.dismiss()
    store.reload()
    assert not notices.notices

    state_files.files[path] = NEWER
    store.reload()
    assert [notice.severity for notice in notices.notices] == [MessageBannerSeverity.WARNING]


def test_a_change_that_failed_is_an_error_until_one_is_made_or_it_is_sent_away(
    mocker: MockerFixture, store: BookmarksStore, notices: BookmarksNotices, file: RehucoFile
) -> None:
    """**Test steps:**

    * make a write fail, and bookmark two records: verify one error, saying the second was not added
    * dismiss it: verify it is gone
    * fail again, then let a change be written: verify the error is gone with it
    """
    store.open_catalog(file)
    failing = mocker.patch.object(state_file, "write_state_file", return_value=False)
    store.add("a", "A", Path("T:/a.rehu"))
    store.add("b", "B", Path("T:/b.rehu"))

    [notice] = notices.notices
    assert notice.severity is MessageBannerSeverity.ERROR
    assert notice.text.startswith("Failed to add the bookmark B. ")
    assert notice.dismiss is not None
    notice.dismiss()
    assert not notices.notices

    store.add("a", "A", Path("T:/a.rehu"))
    assert len(notices.notices) == 1
    mocker.stop(failing)
    assert store.add("a", "A", Path("T:/a.rehu"))
    assert not notices.notices


def test_a_change_refused_on_a_newer_file_is_said_beside_the_files_warning(
    store: BookmarksStore, notices: BookmarksNotices, file: RehucoFile, path: Path, state_files: MemoryStateFiles
) -> None:
    """**Test steps:**

    * open a catalog whose bookmarks a later version saved, and ask for a removal
    * verify the file's warning, then an error saying the removal failed because of the newer version
    """
    state_files.files[path] = NEWER
    store.open_catalog(file)

    store.delete([])

    warning, error = notices.notices
    assert (warning.severity, error.severity) == (MessageBannerSeverity.WARNING, MessageBannerSeverity.ERROR)
    assert error.text.startswith("Failed to remove the bookmarks. ")
    assert "newer version" in error.text


def test_a_failure_reported_to_them_is_an_error_like_a_refused_change(notices: BookmarksNotices) -> None:
    """**Test steps:**

    * report a failure
    * verify it is said as an error
    """
    notices.report("Failed to import the bookmarks.")

    assert [(notice.severity, notice.text) for notice in notices.notices] == [
        (MessageBannerSeverity.ERROR, "Failed to import the bookmarks.")
    ]
