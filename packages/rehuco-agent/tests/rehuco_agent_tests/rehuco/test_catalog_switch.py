"""Tests for the root catalog asking before another ``.rehuco`` takes the open one's place, and for the open documents
a copy starts with (#798).

The files are the ``/fake`` ones of the catalog docks' tests, the catalog a mock.
"""

from collections.abc import Generator
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_agent.rehuco import RootCatalog
from rehuco_agent.settings.document_session_settings import DocumentSessionSettings, SessionKey
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_core import TaskQueue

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

pytestmark = mark.usefixtures("served", "saves", "qapp")

RECORD = Path.cwd() / "fake" / "record.rehu"


@fixture(name="confirm")
def fixture_confirm(mocker: MockerFixture) -> Mock:
    """The question whether a catalog may take the open one's place, answered yes.

    :param mocker: pytest-mock fixture.
    :returns: the stand-in.
    """
    return mocker.Mock(return_value=True)


@fixture(name="root_catalog")
def fixture_root_catalog(queue: TaskQueue, catalog: Mock, confirm: Mock) -> Generator[RootCatalog]:
    """A root catalog over the mock catalog, giving every copy an id of its own, with nothing open.

    :param queue: the queue its jobs run on.
    :param catalog: the mock catalog.
    :param confirm: the question.
    :yields: the catalog, detached when the test ends.
    """
    root_catalog = RootCatalog(
        queue, catalog=catalog, ask_split_copy=lambda _copy, _original: True, confirm_switch=confirm
    )
    yield root_catalog
    root_catalog.detach()


def test_a_refused_switch_leaves_the_open_catalog_as_it_was(
    root_catalog: RootCatalog, catalog: Mock, confirm: Mock, on_disk: dict[Path, str]
) -> None:
    """**Test steps:**

    * open a catalog, then refuse to switch; open another file and create a new one
    * verify each was asked about, neither opened, no cache was made and the new file was not written, and the first
      is open as it was
    """
    assert root_catalog.open_rehuco(REHUCO_PATH)
    before = root_catalog.file
    confirm.reset_mock()
    catalog.prepare.reset_mock()
    confirm.return_value = False

    assert not root_catalog.open_rehuco(OTHER_PATH)
    assert not root_catalog.new_rehuco(Path("/fake/new.rehuco"))

    assert confirm.call_count == 2
    catalog.prepare.assert_not_called()
    assert root_catalog.file is before
    assert Path("/fake/new.rehuco") not in on_disk


def test_a_file_that_cannot_be_read_is_not_asked_about(
    mocker: MockerFixture, root_catalog: RootCatalog, confirm: Mock
) -> None:
    """**Test steps:**

    * make reading a catalog fail, and open one
    * verify it did not open, with a reason, and nothing was asked
    """
    mocker.patch("rehuco_agent.rehuco.root_catalog.RehucoFile.load", side_effect=OSError("no such share"))

    assert not root_catalog.open_rehuco(REHUCO_PATH)

    assert "no such share" in root_catalog.load_error
    confirm.assert_not_called()


def test_a_copy_starts_with_the_current_users_open_documents(root_catalog: RootCatalog) -> None:
    """**Test steps:**

    * open a catalog, save a session of it for the current user and one for another, and open a copy of the file
    * verify the copy's new id has the current user's documents, and none of the other's
    """
    user = shared_identity_settings().current_username
    session = DocumentSessionSettings()
    session.items[RECORD] = DocumentSessionSettings.Item(open=True)
    assert root_catalog.open_rehuco(REHUCO_PATH)
    session.save(SessionKey(UUID(REHUCO_ID), user).path)
    session.save(SessionKey(UUID(REHUCO_ID), "another").path)

    assert root_catalog.open_rehuco(OTHER_PATH)

    assert root_catalog.file is not None
    copied, others = DocumentSessionSettings(), DocumentSessionSettings()
    copied.load(SessionKey(root_catalog.file.rehuco_id, user).path)
    others.load(SessionKey(root_catalog.file.rehuco_id, "another").path)
    assert copied.open_paths == (RECORD,)
    assert not others.items
