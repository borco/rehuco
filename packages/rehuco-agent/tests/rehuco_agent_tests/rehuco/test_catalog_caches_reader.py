"""Tests for the reader of the catalog caches (#731): read off the GUI thread, only the newest read answered, and a
failure answered and logged."""

import logging
import threading
from pathlib import Path
from typing import Final
from unittest.mock import Mock
from uuid import uuid4

from PySide6.QtCore import QCoreApplication
from pytest import LogCaptureFixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.pool_relay import PoolRelay
from rehuco_agent.rehuco.catalog_caches import CacheStatus, CatalogCacheEntry, CatalogCaches
from rehuco_agent.rehuco.catalog_caches_reader import CatalogCachesReader
from shiboken6 import delete

ENTRY: Final = CatalogCacheEntry(uuid4(), 1, 2.0, None, CacheStatus.NOT_RECORDED, "", False, 0)


def make_caches(mocker: MockerFixture) -> Mock:
    """A stand-in for the caches, answering the entry above.

    :param mocker: pytest-mock fixture.
    :returns: it.
    """
    caches = mocker.create_autospec(CatalogCaches, instance=True)
    caches.read.return_value = (ENTRY,)
    return caches


def test_the_caches_are_read_off_the_gui_thread_and_handed_back(qtbot: QtBot, mocker: MockerFixture) -> None:
    """**Test steps:**

    * have the read answer an entry, recording the thread it ran on and the open catalog's id it was given
    * ask the reader to read
    * verify the entry arrived, the open id was passed on, and the read ran on another thread
    """
    caches, open_id = make_caches(mocker), uuid4()
    threads: list[threading.Thread] = []
    caches.read.side_effect = lambda given: threads.append(threading.current_thread()) or (ENTRY,)
    reader = CatalogCachesReader(caches)

    with qtbot.waitSignal(reader.entries_read) as arrived:
        reader.read(open_id)

    assert arrived.args == [(ENTRY,)]
    caches.read.assert_called_once_with(open_id)
    assert threads and threads[0] is not threading.main_thread()


def test_a_read_asked_while_another_is_out_supersedes_it(qtbot: QtBot, mocker: MockerFixture) -> None:
    """**Test steps:**

    * hold the first read, ask for a second, and let the second answer
    * let the first answer
    * verify only the second's answer arrived
    """
    caches = make_caches(mocker)
    first_may_answer = threading.Event()
    first, second = (ENTRY,), (ENTRY, ENTRY)
    answers = iter((first, second))

    def read(_open_id: object) -> tuple[CatalogCacheEntry, ...]:
        answer = next(answers)
        if answer is first:
            first_may_answer.wait(5)
        return answer

    caches.read.side_effect = read
    reader = CatalogCachesReader(caches)
    arrived: list[object] = []
    reader.entries_read.connect(arrived.append)

    reader.read(None)
    qtbot.waitUntil(lambda: caches.read.call_count == 1)
    reader.read(None)
    qtbot.waitUntil(lambda: arrived == [second])
    first_may_answer.set()
    qtbot.wait(100)

    assert arrived == [second]


def test_a_read_that_fails_is_logged_and_answered(
    qtbot: QtBot, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """**Test steps:**

    * have the read raise
    * verify the failure arrived as a line naming the error, nothing else arrived, and the error was logged
    """
    caches = make_caches(mocker)
    caches.read.side_effect = PermissionError("denied")
    reader = CatalogCachesReader(caches)
    reader.entries_read.connect(Mock())

    with caplog.at_level(logging.ERROR), qtbot.waitSignal(reader.read_failed) as arrived:
        reader.read(None)

    assert arrived.args == ["PermissionError: denied"]
    assert any(record.exc_info for record in caplog.records)


def test_the_caches_of_this_app_are_read_when_none_are_given(
    qtbot: QtBot, mocker: MockerFixture, tmp_path: Path
) -> None:
    """**Test steps:**

    * make a reader with no caches, and have ``CatalogCaches.for_this_app`` answer an empty folder
    * read
    * verify what arrived is nothing, from the app's own caches
    """
    mocker.patch.object(CatalogCaches, "for_this_app", return_value=CatalogCaches(tmp_path, tmp_path, mocker.Mock()))
    reader = CatalogCachesReader()

    with qtbot.waitSignal(reader.entries_read) as arrived:
        reader.read(None)

    assert arrived.args == [()]


@mark.usefixtures("qapp")
def test_a_read_finished_after_the_reader_is_gone_is_dropped(mocker: MockerFixture) -> None:
    """A dialog closed while the caches are read must not be handed them: the read still answers, into the relay,
    which finds the reader gone -- never an emit on the deleted reader (#733).

    **Test steps:**

    * hold a read, delete the reader, then let the read answer
    * wait for the read's thread to end, and let the GUI thread receive what it posted
    * verify it was posted, nothing was delivered, and the thread raised nothing
    """
    release = threading.Event()
    escaped = mocker.patch("threading.excepthook")
    caches = make_caches(mocker)
    caches.read.side_effect = lambda _open_id: release.wait(5) and (ENTRY,)
    posted = mocker.spy(PoolRelay, "post")
    deliver = mocker.patch.object(CatalogCachesReader, "_CatalogCachesReader__deliver", autospec=True)
    reader = CatalogCachesReader(caches)
    reader.read(None)
    reading = next(thread for thread in threading.enumerate() if thread.name == "catalog-caches-reader")

    delete(reader)
    release.set()
    reading.join(5)
    QCoreApplication.sendPostedEvents()

    assert not reading.is_alive()
    assert posted.call_count == 1
    deliver.assert_not_called()
    escaped.assert_not_called()


def test_a_failure_of_a_read_that_was_superseded_is_not_answered(qtbot: QtBot, mocker: MockerFixture) -> None:
    """**Test steps:**

    * hold the first read, ask for a second and let it answer, then let the first raise
    * verify the second's answer arrived and no failure did
    """
    caches = make_caches(mocker)
    first_may_fail = threading.Event()
    calls: list[int] = []

    def read(_open_id: object) -> tuple[CatalogCacheEntry, ...]:
        calls.append(len(calls))
        if calls[-1] == 0:
            first_may_fail.wait(5)
            raise PermissionError("denied")
        return (ENTRY,)

    caches.read.side_effect = read
    reader = CatalogCachesReader(caches)
    arrived: list[object] = []
    reader.entries_read.connect(arrived.append)

    with qtbot.assertNotEmitted(reader.read_failed):
        reader.read(None)
        qtbot.waitUntil(lambda: len(calls) == 1)
        first = next(thread for thread in threading.enumerate() if thread.name == "catalog-caches-reader")
        reader.read(None)
        qtbot.waitUntil(lambda: arrived == [(ENTRY,)])
        first_may_fail.set()
        first.join(5)
        qtbot.wait(50)

    assert arrived == [(ENTRY,)]
