"""Tests for the lookups the open :class:`~rehuco_agent.rehuco.RootCatalog` passes on to its catalog (#779)."""

from collections.abc import Generator

from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_agent.rehuco import RootCatalog
from rehuco_core import TaskQueue


@fixture(name="queue")
def fixture_queue() -> Generator[TaskQueue]:
    """A real task queue, shut down when the test ends.

    :yields: the queue.
    """
    queue = TaskQueue()
    yield queue
    queue.shutdown()


@mark.usefixtures("qapp")
def test_a_uuid_is_looked_up_in_the_catalog(mocker: MockerFixture, queue: TaskQueue) -> None:
    """The rows carrying an id are the ones the catalog finds.

    **Test steps:**

    * make a mock catalog find a row by an id, and look the id up through a root catalog over it
    * verify the row, with the catalog asked for that id
    """
    catalog = mocker.Mock()
    row = mocker.Mock()
    catalog.find_by_uuid.return_value = [row]
    root_catalog = RootCatalog(queue, catalog=catalog)

    assert root_catalog.find_by_uuid("abc") == [row]
    catalog.find_by_uuid.assert_called_once_with("abc")

    root_catalog.detach()
