"""Tests for LogBridge: a sink attached while another thread logs (#718)."""

# The fixtures are test_log_bridge.py's, kept as a copy per module for the reason given there.
# pylint: disable=duplicate-code

import logging
import threading
from collections.abc import Callable, Iterator, Sequence
from typing import override

from borco_core.logging import LogScope
from borco_pyside.logging.log_bridge import LogBridge
from borco_pyside.logging.log_entry import LogEntry
from pytest import fixture
from pytestqt.qtbot import QtBot

# region helpers


class RecordingSink:
    """A `LogRecordSink` that remembers each batch it was given."""

    def __init__(self) -> None:
        self.batches: list[list[LogEntry]] = []

    @property
    def messages(self) -> list[str]:
        """Every message taken, in order, across all batches."""
        return [entry.message for batch in self.batches for entry in batch]

    def handle_log_records(self, entries: Sequence[LogEntry]) -> None:
        """Remember the batch.

        :param entries: the entries handed over.
        """
        self.batches.append(list(entries))


class LoggingSink(RecordingSink):
    """A recording sink that, on its first batch, has another thread log a record and waits for it.

    Attached before the sink under test, it is handed its batch by the dispatch an attach starts with, so the
    other thread's record lands between that dispatch and the replay: no timing decides it.

    :param log: where the other thread logs.
    """

    def __init__(self, log: logging.Logger) -> None:
        super().__init__()
        self.__log = log

    @override
    def handle_log_records(self, entries: Sequence[LogEntry]) -> None:
        first = not self.batches
        super().handle_log_records(entries)
        if first:
            thread = threading.Thread(target=self.__log.info, args=("from another thread",))
            thread.start()
            thread.join()


class LoggingScopeKey:
    """A scope key that, the first time it is compared, has another thread log a record and waits for it.

    Compared while a scoped replay is matched, which before #718 was while the cache itself was walked, so the
    append landed *inside* the walk, not around it: no timing decides whether the race happens.

    :param log: where the other thread logs.
    :param name: the scope this key stands for.
    """

    def __init__(self, log: logging.Logger, name: str) -> None:
        self.__log = log
        self.__name = name
        self.compared = False

    def __hash__(self) -> int:
        return hash(self.__name)

    def __eq__(self, other: object) -> bool:
        if not self.compared:
            self.compared = True
            thread = threading.Thread(target=self.__log_under_the_scope)
            thread.start()
            thread.join()
        return other == self.__name

    def __log_under_the_scope(self) -> None:
        """Log one record the way a job of the scope would, on the thread this runs on."""
        with LogScope.open(self.__name):
            self.__log.info("from another thread")


# endregion


# region fixtures


@fixture
def bridge() -> Iterator[LogBridge]:
    """Provide a bridge formatting messages bare, detached from ``logging`` on teardown.

    :returns: the bridge.
    """
    built = LogBridge()
    built.setFormatter(logging.Formatter("%(message)s"))
    yield built
    built.close()


@fixture
def log(bridge: LogBridge) -> Iterator[logging.Logger]:
    """Provide a logger feeding only ``bridge``, so nothing reaches the console or another test.

    :param bridge: the handler to install.
    :returns: the logger.
    """
    logger = logging.getLogger("borco_pyside.tests.log_bridge_attach")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.addHandler(bridge)
    yield logger
    logger.removeHandler(bridge)


@fixture
def deliver(qtbot: QtBot) -> Callable[[], None]:
    """Provide a way to run the queued dispatch, which needs the event loop to turn.

    :param qtbot: pytest-qt bot, ensuring a QApplication exists.
    :returns: a callable that lets pending batches reach their sinks.
    """
    return lambda: qtbot.wait(10)


# endregion


def test_a_record_logged_on_another_thread_while_a_scoped_sink_attaches_is_given_once(
    bridge: LogBridge, log: logging.Logger, deliver: Callable[[], None]
) -> None:
    """The replay is a snapshot, so a record appended during it neither breaks it nor arrives twice.

    **Test steps:**

    * log a record under a scope and dispatch it
    * attach a sink under a key that makes another thread log while the replay is matched
    * verify the attach raised nothing and the sink holds only the first record
    * let the next batch run
    * verify the sink was given the other thread's record exactly once
    """
    with LogScope.open("job"):
        log.info("first")
    bridge.add_sink(RecordingSink())
    key = LoggingScopeKey(log, "job")
    sink = RecordingSink()

    bridge.add_scoped_sink(sink, key)

    assert key.compared
    assert sink.messages == ["first"]

    deliver()

    assert sink.messages == ["first", "from another thread"]


def test_a_record_logged_on_another_thread_while_a_sink_attaches_is_given_once(
    bridge: LogBridge, log: logging.Logger, deliver: Callable[[], None]
) -> None:
    """A record landing between an attach's dispatch and its replay waits for the next batch.

    **Test steps:**

    * attach a sink that has another thread log when handed its first batch, and log a record
    * attach a second sink while that batch is still pending
    * verify the second sink holds only the first record
    * let the next batch run
    * verify the second sink was given the other thread's record exactly once
    """
    bridge.add_sink(LoggingSink(log))
    log.info("first")
    sink = RecordingSink()

    bridge.add_sink(sink)

    assert sink.messages == ["first"]

    deliver()

    assert sink.messages == ["first", "from another thread"]
