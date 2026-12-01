"""Tests for opening a ``.rehuco`` that is a copy of another (#730): it is offered an id of its own before its cache is
touched, a moved one is followed without a question, and a failed save of the new id refuses the open.

The files are the ``/fake`` ones of the catalog docks' tests (``served``, ``saves``), the catalog a mock: what is
checked is which cache each open names, and what the file and the remembered state hold afterward.
"""

import json
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import UUID

from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_agent.rehuco import RootCatalog
from rehuco_agent.settings.catalog_state_store import CatalogState
from rehuco_core import RehucoChangedError, RehucoFile, TaskQueue

from rehuco_agent_tests.conftest import MemoryCatalogStateStore

from .test_catalog_docks import (  # noqa: F401  # pylint: disable=unused-import
    OTHER_PATH,
    REHUCO_ID,
    REHUCO_PATH,
    fixture_cache,
    fixture_cached_rows,
    fixture_catalog,
    fixture_machine,
    fixture_no_open_scan,
    fixture_on_disk,
    fixture_queue,
    fixture_saves,
    fixture_served,
)

pytestmark = mark.usefixtures("served", "saves")

LAYOUT: dict[str, Any] = {"format": 1, "main": {"split": "h", "sizes": [300, 500], "children": []}}


@fixture(name="ask")
def fixture_ask(mocker: MockerFixture) -> Mock:
    """The question whether a copy gets an id of its own, answered yes.

    :param mocker: pytest-mock fixture.
    :returns: the stand-in.
    """
    return mocker.Mock(return_value=True)


@fixture(name="root_catalog")
def fixture_root_catalog(queue: TaskQueue, catalog: Mock, ask: Mock) -> Generator[RootCatalog]:
    """A root catalog over the mock catalog, asking ``ask`` about a copy, with nothing open.

    :param queue: the queue its jobs run on.
    :param catalog: the mock catalog.
    :param ask: the question.
    :yields: the catalog, detached when the test ends.
    """
    root_catalog = RootCatalog(queue, catalog=catalog, ask_split_copy=ask)
    yield root_catalog
    root_catalog.detach()


def opened_caches(catalog: Mock) -> list[str]:
    """The names of the caches the mock catalog was asked to prepare, in order.

    :param catalog: the mock catalog.
    :returns: the file names.
    """
    return [call.args[0].name for call in catalog.prepare.call_args_list]


@mark.usefixtures("qapp")
def test_a_copy_gets_an_id_of_its_own_and_its_originals_browsers(
    root_catalog: RootCatalog,
    catalog: Mock,
    ask: Mock,
    catalog_store: MemoryCatalogStateStore,
    on_disk: dict[Path, str],
) -> None:
    """A copy opened after its original is asked about, and if accepted is saved with a new id, the original's browsers,
    and a cache of its own; the original keeps its cache and its browsers.

    **Test steps:**

    * open a catalog and give its id some browsers, then open a copy of the file
    * verify the question named the copy and the original
    * verify the copy's file holds a new id, and the catalog is open on it
    * verify the copy's cache is named by the new id, and the original's cache was opened once only
    * verify the new id has the browsers and the copy's path, and the original's id still has them and its path
    """
    assert root_catalog.open_rehuco(REHUCO_PATH)
    catalog_store.states[UUID(REHUCO_ID)].layout = LAYOUT

    assert root_catalog.open_rehuco(OTHER_PATH)

    ask.assert_called_once_with(OTHER_PATH, REHUCO_PATH)
    new_id = json.loads(on_disk[OTHER_PATH])["id"]
    assert new_id != REHUCO_ID
    assert root_catalog.file is not None
    assert root_catalog.file.rehuco_id == UUID(new_id)
    assert opened_caches(catalog) == [f"{REHUCO_ID}.rehudb", f"{new_id}.rehudb"]
    assert catalog_store.states[UUID(new_id)] == CatalogState(LAYOUT, "", None, OTHER_PATH)
    assert catalog_store.states[UUID(REHUCO_ID)] == CatalogState(LAYOUT, "", None, REHUCO_PATH)
    assert REHUCO_PATH not in on_disk


@mark.parametrize("change", ["gone", "other-id"])
@mark.usefixtures("qapp")
def test_a_moved_catalog_is_followed_without_a_question(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    root_catalog: RootCatalog,
    catalog: Mock,
    ask: Mock,
    catalog_store: MemoryCatalogStateStore,
    on_disk: dict[Path, str],
    change: str,
) -> None:
    """A file whose id was remembered at a path that is gone, or now holds another id, is that catalog moved: it keeps
    its cache and its browsers, and its new path is remembered.

    **Test steps:**

    * remember the id at another path, which is gone or holds another id
    * open the file
    * verify nothing was asked, the file was not written, and the cache is the id's own
    * verify the file's path is remembered
    """
    remembered = Path("/fake/gone.txt")
    if change == "other-id":
        remembered = Path("/fake/elsewhere.rehuco")
        on_disk[remembered] = json.dumps({"format_version": 4, "id": "c0ffee00-0000-4000-8000-000000000000"})
    catalog_store.states[UUID(REHUCO_ID)] = CatalogState(LAYOUT, "", None, remembered)

    assert root_catalog.open_rehuco(REHUCO_PATH)

    ask.assert_not_called()
    assert REHUCO_PATH not in on_disk
    assert opened_caches(catalog) == [f"{REHUCO_ID}.rehudb"]
    assert catalog_store.states[UUID(REHUCO_ID)] == CatalogState(LAYOUT, "", None, REHUCO_PATH)


@mark.usefixtures("qapp")
def test_a_declined_copy_opens_as_it_was_and_is_asked_again(
    root_catalog: RootCatalog,
    catalog: Mock,
    ask: Mock,
    catalog_store: MemoryCatalogStateStore,
    on_disk: dict[Path, str],
) -> None:
    """A copy told no keeps its id and shares its original's cache, nothing is remembered, and the next open asks again.

    **Test steps:**

    * open a catalog, then a copy of it, answering no
    * verify the copy's file was not written, and both opens named the original's cache
    * verify the remembered path is still the original's
    * open the copy again
    * verify it was asked about again
    """
    ask.return_value = False
    assert root_catalog.open_rehuco(REHUCO_PATH)

    assert root_catalog.open_rehuco(OTHER_PATH)

    ask.assert_called_once_with(OTHER_PATH, REHUCO_PATH)
    assert OTHER_PATH not in on_disk
    assert opened_caches(catalog) == [f"{REHUCO_ID}.rehudb"] * 2
    assert catalog_store.states[UUID(REHUCO_ID)].rehuco_path == REHUCO_PATH
    assert root_catalog.open_rehuco(OTHER_PATH)
    assert ask.call_count == 2


@mark.usefixtures("qapp")
def test_a_copy_whose_new_id_cannot_be_saved_is_not_opened(
    mocker: MockerFixture, root_catalog: RootCatalog, catalog: Mock, catalog_store: MemoryCatalogStateStore
) -> None:
    """A copy changed on disk since it was read is not overwritten and not opened, the shared cache untouched, and the
    catalog open before it stays open.

    **Test steps:**

    * open a catalog, then make a save of a ``.rehuco`` fail as another machine's change does
    * open a copy of the file
    * verify the open failed saying why, the cache was not prepared again, and the first catalog is still open
    * verify no state was made for a new id
    """
    assert root_catalog.open_rehuco(REHUCO_PATH)
    mocker.patch.object(RehucoFile, "save", side_effect=RehucoChangedError("The .rehuco changed on disk: x"))

    assert not root_catalog.open_rehuco(OTHER_PATH)

    assert "an id of its own" in root_catalog.load_error
    assert "changed on disk" in root_catalog.load_error
    assert opened_caches(catalog) == [f"{REHUCO_ID}.rehudb"]
    assert root_catalog.rehuco_path == REHUCO_PATH
    assert list(catalog_store.states) == [UUID(REHUCO_ID)]


@mark.usefixtures("qapp")
def test_the_same_catalog_opened_again_is_not_asked_about(root_catalog: RootCatalog, ask: Mock) -> None:
    """Reopening the open file, from the recents say, is no copy of itself.

    **Test steps:**

    * open a catalog twice
    * verify nothing was asked
    """
    assert root_catalog.open_rehuco(REHUCO_PATH)
    assert root_catalog.open_rehuco(REHUCO_PATH)

    ask.assert_not_called()


@mark.usefixtures("qapp")
def test_a_catalog_with_no_one_to_ask_opens_a_copy_sharing_the_cache(
    queue: TaskQueue, catalog: Mock, on_disk: dict[Path, str]
) -> None:
    """A catalog built without a question, as with no window around it, never changes a file's id.

    **Test steps:**

    * open a catalog, then a copy of it, with no question given
    * verify the copy's file was not written and both opens named the original's cache
    """
    root_catalog = RootCatalog(queue, catalog=catalog)
    try:
        assert root_catalog.open_rehuco(REHUCO_PATH)

        assert root_catalog.open_rehuco(OTHER_PATH)

        assert OTHER_PATH not in on_disk
        assert opened_caches(catalog) == [f"{REHUCO_ID}.rehudb"] * 2
    finally:
        root_catalog.detach()


def test_a_catalog_just_created_is_remembered_so_its_copy_is_found(
    root_catalog: RootCatalog, ask: Mock, catalog_store: MemoryCatalogStateStore, on_disk: dict[Path, str]
) -> None:
    """A new ``.rehuco`` is where its id came from, so a copy of it is asked about at its first open.

    **Test steps:**

    * create a catalog
    * verify its path is remembered under its id
    * open a copy of its file
    * verify the question named the copy and the new catalog
    """
    assert root_catalog.new_rehuco(REHUCO_PATH)
    assert root_catalog.file is not None
    assert catalog_store.states[root_catalog.file.rehuco_id].rehuco_path == REHUCO_PATH
    on_disk[OTHER_PATH] = on_disk[REHUCO_PATH]

    assert root_catalog.open_rehuco(OTHER_PATH)

    ask.assert_called_once_with(OTHER_PATH, REHUCO_PATH)
