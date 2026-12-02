"""Tests for the Qt adapter of the change feed: what changed under the resources the app reaches (#376, #414, #511)."""

import logging
from pathlib import Path
from threading import Thread
from typing import Final, cast
from uuid import uuid4

from PySide6.QtCore import QThread
from pytest import LogCaptureFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.resource_events import ResourceEvents
from rehuco_core import Relocation, RenameCoordinator
from rehuco_core.access import (
    Changed,
    ChangeEvent,
    ChangeFeed,
    FolderChanged,
    KeyRelocation,
    Moved,
    ResourceKey,
    RootReachable,
    RootStale,
)
from shiboken6 import delete

from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

FOLDER: Final = Path.cwd() / "fake" / "library" / "pack"
RELOCATION: Final = Relocation(((FOLDER, FOLDER.with_name("kit")),))
MOVED_KEYS: Final = KeyRelocation.from_local(RELOCATION)
RECORD: Final = ResourceKey(FOLDER / "info.rehu")
OTHER_RECORD: Final = ResourceKey(FOLDER.with_name("other") / "info.rehu")
TIMEOUT: Final = 5000


def test_an_announcement_on_the_gui_thread_is_emitted_at_once(
    qtbot: QtBot, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A rename on the GUI thread is heard before the announcing call returns, so every holder has followed it
    by the time the renaming code goes on.

    **Test steps:**

    * announce a move and an access on the GUI thread, with no event loop turn
    * verify each was emitted synchronously with what was announced, the rename as keys
    """
    del qtbot
    events = delete_at_teardown(ResourceEvents())
    heard: list[object] = []
    events.moved.connect(heard.append)
    events.accessed.connect(heard.append)

    events.announce_moved(RELOCATION)
    events.announce_accessed((RECORD,))

    assert heard == [MOVED_KEYS, (RECORD,)]


def test_every_feed_event_reaches_its_signal(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """Whoever publishes on the feed -- not only the ``announce_*`` methods -- is heard on the matching signal (#414).

    **Test steps:**

    * publish one event of each kind straight onto the feed the events adapt
    * verify each signal carried its event's payload, in order
    """
    del qtbot
    feed = ChangeFeed()
    events = delete_at_teardown(ResourceEvents(feed))
    root_id = uuid4()
    heard: list[tuple[str, object]] = []
    events.moved.connect(lambda value: heard.append(("moved", value)))
    events.changed.connect(lambda value: heard.append(("changed", value)))
    events.folder_changed.connect(lambda value: heard.append(("folder_changed", value)))
    events.root_stale.connect(lambda value: heard.append(("root_stale", value)))
    events.root_reachable.connect(lambda value, reachable: heard.append(("root_reachable", (value, reachable))))

    feed.publish(Moved(MOVED_KEYS))
    feed.publish(Changed((RECORD, OTHER_RECORD)))
    feed.publish(FolderChanged(OTHER_RECORD.parent))
    feed.publish(RootStale(root_id))
    feed.publish(RootReachable(root_id, False))
    feed.publish(RootReachable(root_id, True))

    assert heard == [
        ("moved", MOVED_KEYS),
        ("changed", (RECORD, OTHER_RECORD)),
        ("folder_changed", OTHER_RECORD.parent),
        ("root_stale", root_id),
        ("root_reachable", (root_id, False)),
        ("root_reachable", (root_id, True)),
    ]


def test_a_move_is_published_on_the_feed_and_nothing_else_the_app_does_is(
    qtbot: QtBot, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A rename this machine ran goes through the feed, so another listener on it hears it (#414); the app announces
    no write of its own any more -- the notifiers report what the disk says (#511).

    **Test steps:**

    * listen on the feed the events were given
    * announce a move and an access
    * verify the feed carried the move alone, as keys
    """
    del qtbot
    feed = ChangeFeed()
    events = delete_at_teardown(ResourceEvents(feed))
    published: list[ChangeEvent] = []
    events.changes.add_listener(published.append)

    events.announce_moved(RELOCATION)
    events.announce_accessed([RECORD])

    assert events.changes is feed
    assert published == [Moved(MOVED_KEYS)]


def test_the_default_feed_is_a_private_one(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """Events built with no feed adapt one of their own, which no other events share.

    **Test steps:**

    * build two events with no feed
    * verify each has a feed, and not the same one
    * verify a change published on one's feed is not heard on the other
    """
    del qtbot
    first = delete_at_teardown(ResourceEvents())
    second = delete_at_teardown(ResourceEvents())
    heard: list[object] = []
    second.changed.connect(heard.append)

    first.changes.publish(Changed((RECORD,)))

    assert isinstance(first.changes, ChangeFeed)
    assert first.changes is not second.changes
    assert not heard


def test_an_announcement_off_the_gui_thread_arrives_on_it(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """A rename asked for on another thread still reaches the listeners on the GUI thread.

    **Test steps:**

    * announce a move from a plain worker thread
    * verify the signal arrives, on the GUI thread
    """
    events = delete_at_teardown(ResourceEvents())
    threads: list[QThread] = []
    events.moved.connect(lambda _relocation: threads.append(QThread.currentThread()))

    with qtbot.waitSignal(events.moved, timeout=TIMEOUT) as moved:
        worker = Thread(target=events.announce_moved, args=(RELOCATION,))
        worker.start()
        worker.join()

    assert moved.args == [MOVED_KEYS]
    assert threads == [events.thread()]


def test_a_rename_run_on_a_worker_is_still_landing_until_it_is_heard_here(
    qtbot: QtBot, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A move's step runs on its job's thread (#635): until its announcement has arrived on the GUI thread, a path
    read off a document is one the record has left, and the coordinator carries it; once heard, it no longer does.

    **Test steps:**

    * carry a coordinator's renames; run a step on a worker thread that moves the folder, without dispatching
    * verify nothing was heard yet, and a path under the folder as it was is tracked where the folder went
    * dispatch; verify the move was heard on the GUI thread, and the same path is now tracked as given
    """
    events = delete_at_teardown(ResourceEvents())
    coordinator = RenameCoordinator()
    events.carry_renames(coordinator)
    heard: list[tuple[object, QThread]] = []
    landing_as_heard: list[Path] = []

    def on_moved(relocation: object) -> None:
        """Note the move, and where the old path is tracked while the documents are still hearing of it."""
        heard.append((relocation, QThread.currentThread()))
        landing_as_heard.append(coordinator.track_announced(FOLDER / "info.rehu").path)

    events.moved.connect(on_moved)
    worker = Thread(target=coordinator.run, args=(FOLDER / "info.rehu", lambda: RELOCATION))
    worker.start()
    worker.join()

    assert not heard
    assert coordinator.track_announced(FOLDER / "info.rehu").path == FOLDER.with_name("kit") / "info.rehu"

    qtbot.waitUntil(lambda: bool(heard), timeout=TIMEOUT)
    qtbot.wait(1)

    assert heard == [(MOVED_KEYS, events.thread())]
    # the coordinator is told only after the signal: a slot later in line may not have followed yet
    assert landing_as_heard == [FOLDER.with_name("kit") / "info.rehu"]
    assert coordinator.track_announced(FOLDER / "info.rehu").path == FOLDER / "info.rehu"


def test_a_rename_carried_to_events_that_are_gone_is_not_left_landing(qtbot: QtBot) -> None:
    """Events deleted while a worker's rename is on its way to them hear nothing, and the coordinator, which outlives
    them, is told all the same.

    **Test steps:**

    * carry a coordinator's renames; run a step on a worker thread that moves the folder, without dispatching
    * delete the events, then dispatch
    * verify a path under the folder as it was is tracked as given
    """
    events = ResourceEvents()
    coordinator = RenameCoordinator()
    events.carry_renames(coordinator)
    worker = Thread(target=coordinator.run, args=(FOLDER / "info.rehu", lambda: RELOCATION))
    worker.start()
    worker.join()
    assert coordinator.track_announced(FOLDER / "info.rehu").path == FOLDER.with_name("kit") / "info.rehu"

    delete(events)
    qtbot.waitUntil(
        lambda: coordinator.track_announced(FOLDER / "info.rehu").path == FOLDER / "info.rehu", timeout=TIMEOUT
    )


def test_a_rename_run_on_the_gui_thread_is_heard_at_once(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """A rename the person asks for runs on the GUI thread: the documents have followed by the time it returns, so
    nothing is still landing.

    **Test steps:**

    * carry a coordinator's renames, and run a step on the GUI thread that moves the folder
    * verify the move was heard, and a path under the folder as it was is tracked as given
    """
    del qtbot
    events = delete_at_teardown(ResourceEvents())
    coordinator = RenameCoordinator()
    events.carry_renames(coordinator)
    heard: list[object] = []
    events.moved.connect(heard.append)

    coordinator.run(FOLDER / "info.rehu", lambda: RELOCATION)

    assert heard == [MOVED_KEYS]
    assert coordinator.track_announced(FOLDER / "info.rehu").path == FOLDER / "info.rehu"


def test_a_rename_under_way_as_carrying_stops_is_announced_and_not_left_landing(
    qtbot: QtBot, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A window closing while a rename's listeners are being told: the rename is still announced, and nothing waits
    for a hearing that will not be said.

    **Test steps:**

    * add a listener that stops the carrying as it hears of a rename, then carry the coordinator's renames
    * run a step that moves the folder
    * verify the move was heard, and a path under the folder as it was is tracked as given
    """
    del qtbot
    events = delete_at_teardown(ResourceEvents())
    coordinator = RenameCoordinator()
    coordinator.add_rename_listener(lambda _relocation: events.stop_carrying_renames())
    events.carry_renames(coordinator)
    heard: list[object] = []
    events.moved.connect(heard.append)

    coordinator.run(FOLDER / "info.rehu", lambda: RELOCATION)

    assert heard == [MOVED_KEYS]
    assert coordinator.track_announced(FOLDER / "info.rehu").path == FOLDER / "info.rehu"


def test_renames_are_carried_no_more_once_stopped(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """The coordinator outlives the window: its listener is taken back, once, and a rename after that is neither
    announced nor left landing.

    **Test steps:**

    * carry a coordinator's renames, stop, and stop again
    * run a step that moves the folder
    * verify nothing was heard, and a path under the folder as it was is tracked as given
    """
    del qtbot
    events = delete_at_teardown(ResourceEvents())
    coordinator = RenameCoordinator()
    events.carry_renames(coordinator)
    heard: list[object] = []
    events.moved.connect(heard.append)

    events.stop_carrying_renames()
    events.stop_carrying_renames()
    coordinator.run(FOLDER / "info.rehu", lambda: RELOCATION)

    assert not heard
    assert coordinator.track_announced(FOLDER / "info.rehu").path == FOLDER / "info.rehu"


def test_a_feed_event_published_off_the_gui_thread_arrives_on_it(
    qtbot: QtBot, delete_at_teardown: DeleteAtTeardown
) -> None:
    """An event published on the feed from another thread -- as the file notifier will (#511) -- is queued onto
    the GUI thread (#414).

    **Test steps:**

    * publish a stale root on the feed from a plain worker thread
    * verify the signal arrives, on the GUI thread
    """
    feed = ChangeFeed()
    events = delete_at_teardown(ResourceEvents(feed))
    root_id = uuid4()
    threads: list[QThread] = []
    events.root_stale.connect(lambda _root_id: threads.append(QThread.currentThread()))

    with qtbot.waitSignal(events.root_stale, timeout=TIMEOUT) as stale:
        worker = Thread(target=feed.publish, args=(RootStale(root_id),))
        worker.start()
        worker.join()

    assert stale.args == [root_id]
    assert threads == [events.thread()]


def test_a_reachability_published_off_the_gui_thread_arrives_on_it(
    qtbot: QtBot, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A root gone out of reach, as its notifier publishes it from its own thread (#511), is queued onto the GUI thread
    with the root and the flag.

    **Test steps:**

    * publish an unreachable root on the feed from a plain worker thread
    * verify the signal arrives, on the GUI thread, with the root and ``False``
    """
    feed = ChangeFeed()
    events = delete_at_teardown(ResourceEvents(feed))
    root_id = uuid4()
    threads: list[QThread] = []
    events.root_reachable.connect(lambda _root_id, _reachable: threads.append(QThread.currentThread()))

    with qtbot.waitSignal(events.root_reachable, timeout=TIMEOUT) as reachable:
        worker = Thread(target=feed.publish, args=(RootReachable(root_id, False),))
        worker.start()
        worker.join()

    assert reachable.args == [root_id, False]
    assert threads == [events.thread()]


def test_an_access_is_announced_with_the_records_opened(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """Opening a record is announced, for the catalog to verify it (#487): nothing was written, so the feed hears
    nothing.

    **Test steps:**

    * announce two records as accessed
    * verify one announcement carries both
    * verify nothing was published on the feed
    """
    del qtbot
    events = delete_at_teardown(ResourceEvents())
    heard: list[object] = []
    published: list[ChangeEvent] = []
    events.accessed.connect(heard.append)
    events.changes.add_listener(published.append)

    events.announce_accessed([RECORD, OTHER_RECORD])

    assert heard == [(RECORD, OTHER_RECORD)]
    assert not published


def test_an_event_of_no_known_kind_is_refused_loudly(
    qtbot: QtBot, caplog: LogCaptureFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """Something on the feed that is no change event is a programming error: it fails in the adapter, which the
    feed logs, and no signal is emitted.

    **Test steps:**

    * publish an object that is no change event on the feed
    * verify the failure was logged and nothing was heard
    """
    del qtbot
    feed = ChangeFeed()
    events = delete_at_teardown(ResourceEvents(feed))
    heard: list[object] = []
    for signal in (events.moved, events.changed, events.folder_changed, events.root_stale):
        signal.connect(heard.append)
    events.root_reachable.connect(lambda root_id, reachable: heard.append((root_id, reachable)))

    with caplog.at_level(logging.ERROR):
        feed.publish(cast(ChangeEvent, object()))

    assert "A change listener failed" in caplog.text
    assert not heard


def test_detached_events_hear_the_feed_no_more(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
    """Once detached, events stop adapting the feed, which outlives them (#414).

    **Test steps:**

    * detach events from their feed
    * publish a change on the feed
    * verify no signal was emitted
    """
    del qtbot
    feed = ChangeFeed()
    events = delete_at_teardown(ResourceEvents(feed))
    heard: list[object] = []
    events.changed.connect(heard.append)

    events.detach()
    feed.publish(Changed((RECORD,)))

    assert not heard
