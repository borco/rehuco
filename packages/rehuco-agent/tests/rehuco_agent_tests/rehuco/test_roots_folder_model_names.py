"""Tests for the Roots view's model showing a name once in a folder, as the folder on disk holds it once (#729).

The folders are real, under ``tmp_path``, as in the model's other tests.
"""

from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from PySide6.QtCore import QPersistentModelIndex
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco.roots_folder_model import RootsFolderModel
from rehuco_core import DirectoryListing, Relocation, RootFolderLister

from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .test_roots_folder_model import (  # noqa: F401  # pylint: disable=unused-import
    WAIT_TIMEOUT_MS,
    Recorder,
    child,
    library_fixture,
    make_model,
    make_root,
    names,
    open_folder,
    wait_listed,
)


def test_a_listing_that_names_a_file_twice_shows_it_once(
    qtbot: QtBot, library: Path, delete_at_teardown: DeleteAtTeardown, mocker: MockerFixture
) -> None:
    """A row is never added under a name its folder shows already, whether the listing that names it twice is the
    folder's first or a later one.

    **Test steps:**

    * have every listing name ``file2.mp4`` twice
    * show a root, and list it again
    * verify each time that every name is shown once, in order
    """
    listing = RootFolderLister.list

    def repeating(lister: RootFolderLister, *args: Any, **kwargs: Any) -> DirectoryListing:
        """The real listing, with ``file2.mp4`` named a second time.

        :param lister: the lister asked.
        :param args: what it was asked with.
        :param kwargs: what it was asked with, by name.
        :returns: the listing.
        """
        listed = listing(lister, *args, **kwargs)
        twice = next(entry for entry in listed.entries if entry.name == "file2.mp4")
        return replace(listed, entries=(*listed.entries, twice))

    mocker.patch.object(RootFolderLister, "list", autospec=True, side_effect=repeating)
    expected = ["alpha", "beta", "file2.mp4", "file10.mp4"]
    model = make_model(delete_at_teardown, qtbot, [make_root(library)])
    root = model.index(0, 0)
    assert names(model, root) == expected

    assert model.relist(root)
    wait_listed(qtbot, model, root)

    assert names(model, root) == expected


def test_a_relist_puts_rows_shown_out_of_order_in_place_and_shows_each_once(
    qtbot: QtBot, library: Path, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A relist makes a column the listing's whatever order its rows were in: the rows are moved, not added again,
    and the model is not reset.

    **Test steps:**

    * show a root listed in reverse character order, and hold an index on ``alpha``
    * list it again in the real order
    * verify every name is shown once, in natural order, the held index followed ``alpha``, rows were moved, and
      nothing was inserted or reset
    """
    with patch(
        "rehuco_agent.rehuco.roots_folder_model.natural_sort_key", side_effect=lambda name: [-ord(c) for c in name]
    ):
        model = make_model(delete_at_teardown, qtbot, [make_root(library)])
    root = model.index(0, 0)
    assert names(model, root) == ["beta", "alpha", "file2.mp4", "file10.mp4"]
    held = QPersistentModelIndex(child(model, root, "alpha"))
    recorder = Recorder(model)

    assert model.relist(root)
    wait_listed(qtbot, model, root)

    assert names(model, root) == ["alpha", "beta", "file2.mp4", "file10.mp4"]
    assert held.data() == "alpha"
    assert recorder.count("moved") > 0
    assert recorder.count("inserted") == 0
    assert recorder.count("reset") == 0


def test_a_rename_onto_a_name_the_folder_shows_removes_the_renamed_row(
    qtbot: QtBot, library: Path, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A file renamed over another the folder shows leaves that one row: the name is shown already, and the old one
    is gone. The folder is listed again, so the row left shows the file it now is.

    **Test steps:**

    * load ``alpha`` holding a second, larger file, and hold an index on it
    * on disk, rename the note over that file, and tell the model
    * verify the note's row is gone, the other is shown once and the held index still names it, and nothing was reset
    * verify the row left comes to show the note's size
    """
    (library / "alpha" / "zzz.txt").write_text("zzz", encoding="utf-8")
    model = make_model(delete_at_teardown, qtbot, [make_root(library)])
    alpha = child(model, model.index(0, 0), "alpha")
    open_folder(qtbot, model, alpha)
    held = QPersistentModelIndex(child(model, alpha, "zzz.txt"))
    recorder = Recorder(model)
    source, destination = library / "alpha" / "note.txt", library / "alpha" / "zzz.txt"
    source.replace(destination)

    model.relocate(Relocation(((source, destination),)))

    assert names(model, alpha) == ["sub", "zzz.txt"]
    assert held.data() == "zzz.txt"
    assert recorder.count("removed") == 1
    assert recorder.count("reset") == 0
    assert held.data(RootsFolderModel.SIZE_ROLE) == 3
    qtbot.waitUntil(lambda: held.data(RootsFolderModel.SIZE_ROLE) == 1, timeout=WAIT_TIMEOUT_MS)
