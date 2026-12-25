"""Tests for BookmarkOpener: which file a bookmark opens, and why one opens nothing (#781)."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final, cast

from pytest import fixture, mark
from pytestqt.qtbot import QtBot
from rehuco_agent.bookmarks.bookmark_opener import BookmarkOpener
from rehuco_agent.bookmarks.bookmarks_store import BookmarksStore
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.root_catalog_settings import RootCatalogSettings
from rehuco_core import RehucoFile, RehuDocument, RehuFormatError
from rehuco_core.access import LoadedRecord, ResourceKey

from rehuco_agent_tests.bookmarks_isolation import user_bookmarks_path
from rehuco_agent_tests.conftest import MemoryStateFiles
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .fake_catalog import OTHER_ROOT, ROOT, FakeCatalog, catalog_row
from .trees import bookmark, values

PATH: Final = Path.cwd() / "elsewhere" / "info.rehu"
"""Where the bookmark ``a`` says its record is."""


class FakeReader:  # pylint: disable=too-few-public-methods
    """Stands in for the documents' reader: answers at once with what a test put there."""

    def __init__(self) -> None:
        self.document = RehuDocument({"id": "a"}, PATH)
        self.asked: list[ResourceKey] = []

    def read(self, key: ResourceKey, answer: Callable[[LoadedRecord], None]) -> None:
        """Answer a read.

        :param key: the file.
        :param answer: who is told.
        """
        self.asked.append(key)
        answer(LoadedRecord(self.document, None, tuple(self.document.lock_reasons), None))


@fixture(name="catalog")
def fixture_catalog(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> FakeCatalog:
    """A catalog with no rows.

    :param qtbot: pytest-qt fixture, so an application exists.
    :param delete_at_teardown: deletes it.
    :returns: the catalog.
    """
    del qtbot
    return delete_at_teardown(FakeCatalog())


@fixture(name="store")
def fixture_store(delete_at_teardown: DeleteAtTeardown, state_files: MemoryStateFiles) -> BookmarksStore:
    """A store of ``a`` at :data:`PATH`, ``b`` with no path and ``c`` with a relative one.

    :param delete_at_teardown: deletes it.
    :param state_files: where its file is.
    :returns: the store.
    """
    file = RehucoFile.new()
    items = values(
        bookmark("a") | {"path": PATH.as_posix()}, bookmark("b") | {"path": ""}, bookmark("c") | {"path": "c/info.rehu"}
    )
    state_files.files[user_bookmarks_path(file.rehuco_id)] = json.dumps(items)
    store = delete_at_teardown(BookmarksStore(delete_at_teardown(RootCatalogSettings()), shared_identity_settings()))
    store.open_catalog(file)
    return store


@fixture(name="reader")
def fixture_reader() -> FakeReader:
    """The documents' reader, finding the bookmark's record at its path.

    :returns: the reader.
    """
    return FakeReader()


@fixture(name="said")
def fixture_said() -> list[str]:
    """What the opener refused with.

    :returns: the reasons.
    """
    return []


@fixture(name="opened")
def fixture_opened() -> list[Path]:
    """What the opener asked to open.

    :returns: the files.
    """
    return []


@fixture(name="opener")
def fixture_opener(
    store: BookmarksStore, catalog: FakeCatalog, reader: FakeReader, said: list[str], opened: list[Path]
) -> BookmarkOpener:
    """The opener.

    :param store: the bookmarks.
    :param catalog: the catalog.
    :param reader: the reader.
    :param said: where its reasons go.
    :param opened: where its files go.
    :returns: the opener.
    """
    opener = BookmarkOpener(store, cast(Any, catalog), cast(Any, reader), store)
    opener.refused.connect(said.append)
    opener.open_requested.connect(opened.append)
    return opener


# pylint: disable-next=too-many-arguments, too-many-positional-arguments
def test_the_first_copy_that_can_be_reached_opens_and_the_bookmark_follows_it(
    opener: BookmarkOpener,
    store: BookmarksStore,
    catalog: FakeCatalog,
    reader: FakeReader,
    opened: list[Path],
    mocker: Any,
) -> None:
    """**Test steps:**

    * give a record a copy under a root that is away, one under a root not mapped here and one that is there, and open
    * verify the last opens with no file read, and the bookmark names it
    * open again, and verify the bookmark is not written a second time
    """
    del catalog.folders[ROOT]
    catalog.rows["a"] = [catalog_row("a"), catalog_row("a", OTHER_ROOT)]
    expected = catalog.folders[OTHER_ROOT] / "a" / "info.rehu"

    opener.open("a")

    assert opened == [expected]
    assert not reader.asked
    found = store.find("a")
    assert found is not None and found.path == expected.as_posix()

    set_path = mocker.patch.object(store, "set_path")
    opener.open("a")

    assert opened == [expected, expected]
    set_path.assert_not_called()


def test_a_record_whose_every_root_is_away_opens_nothing(
    opener: BookmarkOpener, catalog: FakeCatalog, reader: FakeReader, said: list[str], opened: list[Path]
) -> None:
    """**Test steps:**

    * put both roots of a record's copies away, and open it
    * verify nothing opens, its stored path is not tried, and the reason names the roots
    """
    catalog.rows["a"] = [catalog_row("a"), catalog_row("a", OTHER_ROOT)]
    catalog.unreachable = {ROOT, OTHER_ROOT}

    opener.open("a")

    assert not opened and not reader.asked
    assert said == ["Failed to open the bookmark A. Its root cannot be reached: Root 1, Root 2."]


@mark.parametrize("problem", ["", "locked"], ids=["no-row", "unreadable-cache"])
# pylint: disable-next=too-many-arguments, too-many-positional-arguments
def test_without_a_row_the_file_at_the_bookmarks_path_opens(
    opener: BookmarkOpener, catalog: FakeCatalog, reader: FakeReader, said: list[str], opened: list[Path], problem: str
) -> None:
    """**Test steps:**

    * open a bookmark the cache has no row for, or cannot be asked about
    * verify the file at its path is read, and opens
    """
    catalog.problem = problem

    opener.open("a")

    assert reader.asked == [ResourceKey(PATH)]
    assert opened == [PATH] and not said


@mark.parametrize(
    "document, reason",
    [
        (RehuDocument({"id": "another"}, PATH), f"{PATH} is another record's now."),
        (RehuDocument.locked_stub_for_error(PATH, FileNotFoundError("gone")), f"{PATH} is not there."),
        (RehuDocument.locked_stub_for_error(PATH, RehuFormatError("damaged")), f"{PATH} cannot be read."),
    ],
    ids=["another-record", "missing", "damaged"],
)
def test_a_file_that_is_not_the_records_opens_nothing(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    opener: BookmarkOpener,
    reader: FakeReader,
    said: list[str],
    opened: list[Path],
    document: RehuDocument,
    reason: str,
) -> None:
    """**Test steps:**

    * open a bookmark whose path holds another record, nothing, or a damaged file
    * verify nothing opens, and the reason says which
    """
    reader.document = document

    opener.open("a")

    assert not opened
    assert said == [f"Failed to open the bookmark A. {reason}"]


def test_a_bookmark_with_no_usable_path_opens_nothing(
    opener: BookmarkOpener, reader: FakeReader, said: list[str], opened: list[Path]
) -> None:
    """**Test steps:**

    * open a bookmark with no path, one with a relative path, and a record that is not bookmarked
    * verify nothing is read or opened, and the first two say why
    """
    for uid in ("b", "c", "z"):
        opener.open(uid)

    assert not opened and not reader.asked
    assert said == [
        "Failed to open the bookmark B. The open catalog does not hold its record, and it has no path.",
        "Failed to open the bookmark C. The open catalog does not hold its record, "
        f"and {Path('c/info.rehu')} is no path.",
    ]


@mark.parametrize("by_path", [False, True], ids=["by-row", "by-path"])
def test_an_open_for_the_preview_asks_for_that_instead(
    opener: BookmarkOpener, catalog: FakeCatalog, opened: list[Path], by_path: bool
) -> None:
    """**Test steps:**

    * open for the preview a bookmark the cache has a row for, or none
    * verify the preview was asked for, and no document
    """
    catalog.rows["a"] = [] if by_path else [catalog_row("a")]
    previewed: list[Path] = []
    opener.preview_requested.connect(previewed.append)

    opener.open("a", preview=True)

    assert len(previewed) == 1 and not opened
    assert (previewed[0] == PATH) == by_path
