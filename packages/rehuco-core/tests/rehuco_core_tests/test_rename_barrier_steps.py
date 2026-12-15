"""Tests for the yield barrier as a step run off the GUI thread meets it (#635): the before-listeners told with the
rename's lock held, and a path read before a move was heard carried across it.

Split from :mod:`test_rename_coordination`, whose fixtures and constants are imported by name.
"""

from pathlib import Path
from threading import Event

from pytest import raises
from rehuco_core import Relocation, RenameCoordinator, RenameYieldTimeout

from rehuco_core_tests.concurrency import BRIEF, SETTLE, running
from rehuco_core_tests.test_rename_coordination import (  # noqa: F401  # pylint: disable=unused-import
    CONTENT,
    DIRECTORY,
    FOLDER,
    INFO_PATH,
    RENAMED,
    fixture_coordinator,
)


def test_a_rename_waits_for_a_before_listener_and_goes_on_once_its_wait_ran_out(coordinator: RenameCoordinator) -> None:
    """A before-listener is told with the rename's own lock held, so nothing takes the files back before the step; a
    rename asked meanwhile waits for it, and goes on once the listener's bounded wait has run out -- the first step
    never running (#635).

    **Test steps:**

    * add a before-listener that, for one record, waits until released and then raises the barrier's timeout
    * run a step for that record on one thread; once it waits, run a step for another record on a second thread
    * check the second has not run while the first waits; release the first
    * check the first raised the timeout without running its step, and the second then ran
    """
    other = DIRECTORY / "other" / "info.rehu"
    waiting = Event()
    release = Event()
    first_ran = Event()
    second_ran = Event()
    raised: list[BaseException] = []

    def listener(record: Path) -> None:
        """Wait, for the first record, until released; then run out of time."""
        if record == INFO_PATH:
            waiting.set()
            release.wait(SETTLE)
            raise RenameYieldTimeout("The player did not let go.")

    def step(ran: Event) -> Relocation:
        """Note that a step ran; move nothing."""
        ran.set()
        return Relocation(())

    def first() -> None:
        """Run the first record's step, keeping what it raises."""
        try:
            coordinator.run(INFO_PATH, lambda: step(first_ran))
        except RenameYieldTimeout as error:
            raised.append(error)

    coordinator.add_before_rename_listener(listener)
    try:
        with running(first):
            assert waiting.wait(SETTLE)
            with running(lambda: coordinator.run(other, lambda: step(second_ran))):
                assert not second_ran.wait(BRIEF)
                release.set()
                assert second_ran.wait(SETTLE)
    finally:
        release.set()

    assert len(raised) == 1
    assert not first_ran.is_set()


def test_an_announced_path_is_carried_across_a_move_its_listeners_have_not_all_heard(
    coordinator: RenameCoordinator,
) -> None:
    """A step runs on its job's thread, so a path read off something that only hears of moves may be one the step has
    just left: tracked as announced, it starts where the step took it -- while the listeners are being told, and no
    longer once they have. A path its caller knows to be current is never carried (#635).

    **Test steps:**

    * add a rename listener that tracks the content file's old path, as announced and plainly, as it hears of the move
    * run a step that answers a relocation of the folder; then track the old path as announced once more
    * check the announced one made meanwhile is at the new path, and the plain one and the later one as given
    """
    during: list[Path] = []

    def listener(_relocation: Relocation) -> None:
        """Track the old path both ways."""
        during.append(coordinator.track_announced(CONTENT).path)
        during.append(coordinator.track(CONTENT).path)

    coordinator.add_rename_listener(listener)

    coordinator.run(INFO_PATH, lambda: Relocation(((FOLDER, RENAMED),)))

    assert during == [RENAMED / "content.zip", CONTENT]
    assert coordinator.track_announced(CONTENT).path == CONTENT


def test_a_move_an_acknowledging_listener_carries_is_landing_until_it_says_heard(
    coordinator: RenameCoordinator,
) -> None:
    """A listener that only carries a move to the GUI thread says when it arrived: until then an announced path is
    carried across it, and across a second move after it, oldest first; a listener that raised is not waited for, and
    one taken back stops being waited for (#635).

    **Test steps:**

    * add an acknowledging listener that keeps what it is told; move the folder, then move it again
    * check the old path, as announced, is tracked where the second move left it
    * say the first was heard: the old path is as given, and the first move's path is carried across the second
    * say the second was heard: that path is as given too
    * make the listener raise and move once more: nothing is left landing; take it back, twice, and move again:
      nothing either
    """
    told: list[Relocation] = []
    fail: list[bool] = []
    again = DIRECTORY / "newer_name"

    def listener(relocation: Relocation) -> None:
        """Keep what moved, or fail."""
        if fail:
            raise RuntimeError("no relay")
        told.append(relocation)

    coordinator.add_rename_listener(listener, acknowledges=True)
    coordinator.run(INFO_PATH, lambda: Relocation(((FOLDER, RENAMED),)))
    coordinator.run(RENAMED / "info.rehu", lambda: Relocation(((RENAMED, again),)))

    assert coordinator.track_announced(CONTENT).path == again / "content.zip"
    coordinator.heard(told[0])
    assert coordinator.track_announced(CONTENT).path == CONTENT
    assert coordinator.track_announced(RENAMED / "content.zip").path == again / "content.zip"
    coordinator.heard(told[1])
    assert coordinator.track_announced(RENAMED / "content.zip").path == RENAMED / "content.zip"

    fail.append(True)
    coordinator.run(INFO_PATH, lambda: Relocation(((FOLDER, RENAMED),)))
    assert coordinator.track_announced(CONTENT).path == CONTENT
    coordinator.remove_rename_listener(listener)
    coordinator.remove_rename_listener(listener)
    coordinator.run(INFO_PATH, lambda: Relocation(((FOLDER, RENAMED),)))
    assert coordinator.track_announced(CONTENT).path == CONTENT


def test_a_before_listener_that_ran_out_of_time_stops_the_step(coordinator: RenameCoordinator) -> None:
    """A before-listener whose bounded wait ran out raises the barrier's own timeout, and nothing moves (#635).

    **Test steps:**

    * add a before-listener raising :class:`RenameYieldTimeout`, and a rename listener
    * run a step
    * check the timeout came out, the step never ran, the flag is down, and nothing was announced
    """
    heard: list[Relocation] = []
    ran: list[bool] = []

    def listener(_record: Path) -> None:
        """Run out of time."""
        raise RenameYieldTimeout("The player did not let go.")

    def step() -> Relocation:
        """Note that it ran."""
        ran.append(True)
        return Relocation(())

    coordinator.add_before_rename_listener(listener)
    coordinator.add_rename_listener(heard.append)

    with raises(RenameYieldTimeout, match="player"):
        coordinator.run(INFO_PATH, step)

    assert not ran
    assert coordinator.yield_wanted is False
    assert not heard


def test_a_folder_holding_no_record_is_renamed_inside_the_barrier(coordinator: RenameCoordinator) -> None:
    """A root's temporary folder is renamed as a record is: readers wait, and everyone holding a path hears of it --
    but no before-listener, since no record is in it to play (#739).

    **Test steps:**

    * hold a path in the folder, add a before-listener, and run a step answering the folder's move while a reader holds
      the barrier
    * check the step waits for the reader, then ran; the path followed, and the before-listener heard nothing
    """
    before: list[Path] = []
    coordinator.add_before_rename_listener(before.append)
    location = coordinator.track(CONTENT)
    held, ran, done = Event(), Event(), Event()

    def step() -> Relocation:
        """Answer the folder's move, as a rename on the disk would be."""
        ran.set()
        return Relocation(((FOLDER, RENAMED),))

    def rename() -> None:
        """Run the step once the barrier is held, and say it is over."""
        held.wait(SETTLE)
        coordinator.run_folder(FOLDER, step)
        done.set()

    with running(rename):
        with coordinator.holding():
            held.set()
            assert not ran.wait(BRIEF)
        assert done.wait(SETTLE)

    assert location.path == RENAMED / CONTENT.name
    assert not before
