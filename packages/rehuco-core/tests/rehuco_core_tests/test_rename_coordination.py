"""Tests for the yield barrier a rename runs behind (#241).

Real threads, no mocked locks: the whole subject is what two threads do to each other, and a fake
:class:`~threading.Condition` would only prove the fake works. The filesystem underneath is mocked as
usual -- what a rename does to disk is ``test_rehu_rename``'s to check, and this is about who is allowed
to be holding a handle while it happens.

Every wait is bounded, so a broken barrier fails as a failing assertion rather than as a suite that
hangs: :data:`SETTLE` is what a test waits for something to happen, and it is generous enough that a
slow machine does not read as a defect.
"""

from pathlib import Path
from threading import Event
from typing import Any, Final

from pytest import fixture, raises
from pytest_mock import MockerFixture
from rehuco_core import RecordLockedError, Relocation, RenameCoordinator, RenameYieldTimeout, ResourceLocation

from rehuco_core_tests.concurrency import BRIEF, SETTLE, running, wait_until

DIRECTORY: Final = Path("/fake/library")
FOLDER: Final = DIRECTORY / "old_folder"
INFO_PATH: Final = FOLDER / "info.rehu"
CONTENT: Final = FOLDER / "content.zip"
NEW_NAME: Final = "new_name"
RENAMED: Final = DIRECTORY / NEW_NAME


@fixture(name="filesystem")
def fixture_filesystem(mocker: MockerFixture) -> Any:
    """Mock the filesystem so a directory-scoped rename succeeds without touching a disk.

    :param mocker: pytest-mock fixture.
    :returns: the ``Path.rename`` mock, so a test can prove the rename did or did not run.
    """
    mocker.patch.object(Path, "is_file", autospec=True, return_value=True)
    mocker.patch.object(Path, "exists", autospec=True, return_value=False)
    return mocker.patch.object(Path, "rename", autospec=True)


@fixture(name="coordinator")
def fixture_coordinator() -> RenameCoordinator:
    """A fresh coordinator per test.

    :returns: the coordinator under test.
    """
    return RenameCoordinator()


def tracked_count(coordinator: RenameCoordinator) -> int:
    """How many locations ``coordinator`` still holds a reference to.

    Reaches for the private list on purpose: the invariant under test is that a long-lived coordinator
    does not accumulate one entry per file ever read, and that is not observable from the outside --
    exposing it just to be testable would put a method in production code that nothing else wants.

    :param coordinator: the coordinator to inspect.
    :returns: the number of tracked locations, dead references included.
    """
    return len(getattr(coordinator, "_RenameCoordinator__locations"))  # noqa: B009  # name-mangled, see above


# region ResourceLocation
def test_a_location_starts_where_it_was_created() -> None:
    """A tracked location reads back the path it was given.

    **Test steps:**

    * build a location over a path and read it
    """
    assert ResourceLocation(CONTENT).path == CONTENT


def test_a_location_reports_where_it_was_moved_to() -> None:
    """Once told it moved, a location answers the new path -- the whole of "the job continues at the
    new location".

    **Test steps:**

    * move a location, then read it
    """
    location = ResourceLocation(CONTENT)
    location.moved_to(RENAMED / "content.zip")

    assert location.path == RENAMED / "content.zip"


# endregion


# region the barrier
def test_a_rename_with_no_readers_runs_straight_through(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """Nothing is holding, so there is nothing to wait for.

    **Test steps:**

    * rename with no reader anywhere
    * check the new path came back, the directory moved, and the flag is down again
    """
    assert coordinator.rename(INFO_PATH, NEW_NAME) == RENAMED / "info.rehu"
    assert filesystem.call_args.args == (FOLDER, RENAMED)
    assert coordinator.yield_wanted is False


def test_a_rename_waits_for_a_holder_to_let_go(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """A reader holding a handle keeps the rename waiting, and releasing lets it through.

    The measured behavior this whole module exists for: the rename does not fail and does not force
    anything, it waits for an acknowledgment that arrives one chunk later.

    **Test steps:**

    * hold on a worker thread, then start a rename on another
    * check the flag went up and the rename has not run
    * release the hold, and check the rename completes
    """
    holding = Event()
    release = Event()
    renamed = Event()

    def reader() -> None:
        with coordinator.holding():
            holding.set()
            release.wait(SETTLE)

    def renamer() -> None:
        coordinator.rename(INFO_PATH, NEW_NAME)
        renamed.set()

    with running(reader):
        assert holding.wait(SETTLE)
        with running(renamer):
            assert wait_until(lambda: coordinator.yield_wanted)
            assert renamed.wait(BRIEF) is False
            filesystem.assert_not_called()

            release.set()

            assert renamed.wait(SETTLE)
            assert filesystem.call_args.args == (FOLDER, RENAMED)
            assert coordinator.yield_wanted is False


def test_a_reader_cannot_start_holding_while_a_rename_is_pending(
    coordinator: RenameCoordinator, filesystem: Any
) -> None:
    """A reader arriving mid-rename waits at the door rather than opening a handle the rename is about
    to trip over.

    Without this the barrier would leak: the wait could see zero holders and start renaming into a
    handle that had just been opened behind it.

    **Test steps:**

    * hold, start a rename, and wait for the flag
    * have a second reader try to hold, and check it does not get in
    * release the first hold and check the second gets in once the rename is done
    """
    holding = Event()
    release = Event()
    second_holding = Event()

    def first_reader() -> None:
        with coordinator.holding():
            holding.set()
            release.wait(SETTLE)

    def second_reader() -> None:
        with coordinator.holding():
            second_holding.set()

    with running(first_reader):
        assert holding.wait(SETTLE)
        with running(lambda: coordinator.rename(INFO_PATH, NEW_NAME)):
            assert wait_until(lambda: coordinator.yield_wanted)
            with running(second_reader):
                assert second_holding.wait(BRIEF) is False

                release.set()

                assert second_holding.wait(SETTLE)
                assert filesystem.call_args.args == (FOLDER, RENAMED)


def test_a_wedged_reader_makes_the_rename_give_up(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """A reader that never lets go costs the rename its ceiling and nothing more.

    **Test steps:**

    * hold and never release
    * rename with a short ceiling
    * check it raised, touched nothing, and left the flag down
    """
    holding = Event()
    release = Event()

    def reader() -> None:
        with coordinator.holding():
            holding.set()
            release.wait(SETTLE)

    with running(reader):
        assert holding.wait(SETTLE)

        with raises(RenameYieldTimeout):
            coordinator.rename(INFO_PATH, NEW_NAME, timeout=BRIEF)

        filesystem.assert_not_called()
        assert coordinator.yield_wanted is False
        release.set()


def test_a_failed_rename_still_releases_the_readers(coordinator: RenameCoordinator, mocker: MockerFixture) -> None:
    """A rename that fails for its own reasons does not leave the resource permanently unreadable.

    Readers come back to paths that never changed, which is correct -- nothing moved.

    **Test steps:**

    * make the ``.rehu`` missing so the rename refuses
    * check it raised, and the flag is down
    """
    mocker.patch.object(Path, "is_file", autospec=True, return_value=False)

    with raises(FileNotFoundError):
        coordinator.rename(INFO_PATH, NEW_NAME)

    assert coordinator.yield_wanted is False


def test_two_renames_do_not_share_one_flag(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """Renames serialize: the second waits for the first rather than lowering its flag underneath it.

    The failure this prevents is specific and silent -- the second rename clearing the flag mid-way
    through the first would release every reader onto a directory about to move.

    **Test steps:**

    * hold a reader, then start two renames
    * check neither ran and the flag is up
    * release, and check both landed and the flag is down
    """
    del filesystem  # the fixture mocks the disk; this test asserts on the renames' own completion
    holding = Event()
    release = Event()
    done = Event()
    finished: list[str] = []

    def reader() -> None:
        with coordinator.holding():
            holding.set()
            release.wait(SETTLE)

    def rename(name: str) -> None:
        coordinator.rename(INFO_PATH, name)
        finished.append(name)
        if len(finished) == 2:
            done.set()

    with running(reader):
        assert holding.wait(SETTLE)
        with running(lambda: rename("first")), running(lambda: rename("second")):
            assert wait_until(lambda: coordinator.yield_wanted)
            assert done.wait(BRIEF) is False

            release.set()

            assert done.wait(SETTLE)
            assert sorted(finished) == ["first", "second"]
            assert coordinator.yield_wanted is False


# endregion


# region following the rename
def test_a_tracked_location_follows_the_rename(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """Every tracked path is rewritten by the rename that moved it.

    **Test steps:**

    * track the directory, its `info.rehu` and a content file
    * rename
    * check all three now read under the new name
    """
    del filesystem
    folder = coordinator.track(FOLDER)
    record = coordinator.track(INFO_PATH)
    content = coordinator.track(CONTENT)

    coordinator.rename(INFO_PATH, NEW_NAME)

    assert folder.path == RENAMED
    assert record.path == RENAMED / "info.rehu"
    assert content.path == RENAMED / "content.zip"


def test_a_tracked_location_outside_the_rename_is_left_alone(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """A path this rename did not move reads back unchanged.

    **Test steps:**

    * track a resource in a sibling directory
    * rename
    * check it is where it was
    """
    del filesystem
    elsewhere = coordinator.track(DIRECTORY / "other" / "info.rehu")

    coordinator.rename(INFO_PATH, NEW_NAME)

    assert elsewhere.path == DIRECTORY / "other" / "info.rehu"


def test_a_location_follows_several_renames_in_a_row(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """A long job survives being renamed under repeatedly, which is the point of holding a location
    rather than a path.

    **Test steps:**

    * track a content file and rename three times
    * check it reads under the last name
    """
    del filesystem
    content = coordinator.track(CONTENT)

    coordinator.rename(INFO_PATH, "first")
    coordinator.rename(DIRECTORY / "first" / "info.rehu", "second")
    coordinator.rename(DIRECTORY / "second" / "info.rehu", "third")

    assert content.path == DIRECTORY / "third" / "content.zip"


def test_a_dropped_location_stops_being_tracked(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """A location whose job has finished is forgotten, so a long-lived coordinator does not accumulate
    one entry per file ever read.

    **Test steps:**

    * track a location and drop the only reference to it
    * rename, and check the coordinator kept nothing
    """
    del filesystem
    coordinator.track(CONTENT)

    coordinator.rename(INFO_PATH, NEW_NAME)

    assert tracked_count(coordinator) == 0


def test_locations_are_rewritten_before_readers_are_let_back_in(
    coordinator: RenameCoordinator, filesystem: Any
) -> None:
    """A reader coming back through ``holding`` never sees a moved resource and a stale location.

    The ordering the whole design rests on: were the flag lowered first, a reader could wake, re-read
    its location, and re-open the path the rename had just emptied.

    **Test steps:**

    * hold a reader, start a rename, release once the flag is up
    * have the reader re-enter and record what its location says
    * check it is the new path
    """
    del filesystem
    content = coordinator.track(CONTENT)
    holding = Event()
    release = Event()
    seen: list[Path] = []

    def reader() -> None:
        with coordinator.holding():
            holding.set()
            release.wait(SETTLE)
        with coordinator.holding():
            seen.append(content.path)

    with running(reader):
        assert holding.wait(SETTLE)
        with running(lambda: coordinator.rename(INFO_PATH, NEW_NAME)):
            assert wait_until(lambda: coordinator.yield_wanted)
            release.set()
            assert wait_until(lambda: bool(seen))

    assert seen == [RENAMED / "content.zip"]


# endregion


# region announcing
def test_a_listener_is_told_what_each_rename_moved(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """The one event, carrying the executed plan: whoever cares applies it to what they hold (#376).

    **Test steps:**

    * attach two listeners and rename twice
    * check each was called once per rename, in order, with that rename's relocation
    """
    del filesystem
    calls: list[tuple[str, Relocation]] = []
    coordinator.add_rename_listener(lambda relocation: calls.append(("first", relocation)))
    coordinator.add_rename_listener(lambda relocation: calls.append(("second", relocation)))

    coordinator.rename(INFO_PATH, "one")
    coordinator.rename(DIRECTORY / "one" / "info.rehu", "two")

    once = Relocation(((FOLDER, DIRECTORY / "one"),))
    twice = Relocation(((DIRECTORY / "one", DIRECTORY / "two"),))
    assert calls == [("first", once), ("second", once), ("first", twice), ("second", twice)]


def test_a_rename_to_its_own_name_announces_an_empty_relocation(
    coordinator: RenameCoordinator, filesystem: Any
) -> None:
    """Nothing moved, and the listener is told exactly that.

    **Test steps:**

    * rename to the folder's own name
    * check the listener got a relocation with no pairs
    """
    del filesystem
    calls: list[Relocation] = []
    coordinator.add_rename_listener(calls.append)

    coordinator.rename(INFO_PATH, FOLDER.name)

    assert calls == [Relocation()]


def test_a_listener_is_not_told_about_a_rename_that_failed(
    coordinator: RenameCoordinator, mocker: MockerFixture
) -> None:
    """Nothing moved, so there is nothing to re-read.

    **Test steps:**

    * attach a listener and make the rename refuse
    * check it was never called
    """
    mocker.patch.object(Path, "is_file", autospec=True, return_value=False)
    calls: list[Relocation] = []
    coordinator.add_rename_listener(calls.append)

    with raises(FileNotFoundError):
        coordinator.rename(INFO_PATH, NEW_NAME)

    assert not calls


def test_a_failing_listener_is_logged_and_the_rest_still_run(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """A broken observer costs itself and nothing else -- the rename already happened, and raising out
    of the notification would report a failure that did not occur.

    **Test steps:**

    * attach a listener that raises, followed by one that records
    * rename, and check it returned normally and the second listener ran
    """
    del filesystem
    calls: list[Relocation] = []

    def raising(_relocation: Relocation) -> None:
        raise RuntimeError("boom")

    coordinator.add_rename_listener(raising)
    coordinator.add_rename_listener(calls.append)

    assert coordinator.rename(INFO_PATH, NEW_NAME) == RENAMED / "info.rehu"
    assert calls == [Relocation(((FOLDER, RENAMED),))]


# endregion


# region yield listeners
def test_a_yield_listener_hears_the_flag_before_the_wait(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """An idle handle nobody holds is told to close once the flag is up and before the rename waits --
    with no lock held, so it can ask the coordinator itself (#347).

    **Test steps:**

    * hold on a worker thread, attach a yield listener recording the flag and the holder release
    * rename on another thread, and check the listener ran while the rename was still waiting
    * release the hold, and check the rename completes
    """
    del filesystem
    holding = Event()
    release = Event()
    heard: list[bool] = []
    coordinator.add_yield_listener(lambda: heard.append(coordinator.yield_wanted))

    def reader() -> None:
        with coordinator.holding():
            holding.set()
            release.wait(SETTLE)

    with running(reader):
        assert holding.wait(SETTLE)
        with running(lambda: coordinator.rename(INFO_PATH, NEW_NAME)):
            assert wait_until(lambda: heard == [True])
            assert coordinator.yield_wanted is True
            release.set()
            assert wait_until(lambda: not coordinator.yield_wanted)


def test_a_failing_yield_listener_does_not_stop_the_rename(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """A listener that raises is logged and skipped; the rest still hear, and the rename runs.

    **Test steps:**

    * attach a raising yield listener, followed by one that records
    * rename, and check it returned normally and the second listener ran
    """
    calls: list[None] = []

    def raising() -> None:
        raise RuntimeError("boom")

    coordinator.add_yield_listener(raising)
    coordinator.add_yield_listener(lambda: calls.append(None))

    assert coordinator.rename(INFO_PATH, NEW_NAME) == RENAMED / "info.rehu"
    assert calls == [None]
    assert filesystem.call_args.args == (FOLDER, RENAMED)


def test_a_removed_yield_listener_is_not_called(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """Removing stops the calls, and removing twice is tolerated.

    **Test steps:**

    * attach a yield listener, remove it twice, rename
    * check it was never called
    """
    del filesystem
    calls: list[None] = []

    def listener() -> None:
        calls.append(None)

    coordinator.add_yield_listener(listener)
    coordinator.remove_yield_listener(listener)
    coordinator.remove_yield_listener(listener)
    coordinator.rename(INFO_PATH, NEW_NAME)

    assert not calls


# endregion


# region the working directory
@fixture(name="chdir")
def fixture_chdir(mocker: MockerFixture) -> Any:
    """Stand in for ``os.chdir`` -- the test process's own working directory is never moved -- and make
    this platform one where a handle beneath a directory blocks renaming it (#355).

    :param mocker: pytest-mock fixture.
    :returns: the ``os.chdir`` stand-in.
    """
    mocker.patch("rehuco_core.rename_coordination.readers_must_yield_for_directory_rename", return_value=True)
    return mocker.patch("rehuco_core.rename_coordination.os.chdir")


def test_a_rename_steps_out_of_the_directory_it_moves_first(
    coordinator: RenameCoordinator, filesystem: Any, chdir: Any, mocker: MockerFixture
) -> None:
    """A working directory inside the folder is left for the folder's parent *before* the rename runs:
    it is a handle nobody can ask to yield, and NTFS refuses the rename over it (#355).

    **Test steps:**

    * put the working directory in a subfolder of the resource, recording chdir and rename in order
    * rename the directory-scoped resource
    * verify the process moved to the folder's parent, and did so before the rename
    """
    mocker.patch.object(Path, "cwd", return_value=FOLDER / "images")
    events: list[str] = []
    chdir.side_effect = lambda _path: events.append("chdir")
    filesystem.side_effect = lambda *_args: events.append("rename")

    coordinator.rename(INFO_PATH, NEW_NAME)

    chdir.assert_called_once_with(DIRECTORY)
    assert events == ["chdir", "rename"]


def test_a_rename_leaves_a_working_directory_outside_the_resource_alone(
    coordinator: RenameCoordinator, filesystem: Any, chdir: Any, mocker: MockerFixture
) -> None:
    """Only a working directory the rename would trip over is moved.

    **Test steps:**

    * put the working directory beside the resource, not in it
    * rename, and verify the working directory was not changed
    """
    del filesystem
    mocker.patch.object(Path, "cwd", return_value=DIRECTORY / "another_folder")

    coordinator.rename(INFO_PATH, NEW_NAME)

    chdir.assert_not_called()


def test_a_file_scoped_rename_never_moves_the_working_directory(
    coordinator: RenameCoordinator, filesystem: Any, chdir: Any, mocker: MockerFixture
) -> None:
    """A file-scoped rename respells files, which a working directory beside them does not block.

    **Test steps:**

    * put the working directory in the folder a file-scoped resource sits in, with the renamer stood
      in for (a file-scoped plan lists the folder for the resource's siblings)
    * rename it, and verify the working directory was not changed
    """
    del filesystem
    mocker.patch("rehuco_core.rename_coordination.RehuRenamer")
    mocker.patch.object(Path, "cwd", return_value=FOLDER)

    coordinator.rename(FOLDER / "pack.rehu", NEW_NAME)

    chdir.assert_not_called()


def test_a_platform_that_renames_under_open_handles_never_moves_the_working_directory(
    coordinator: RenameCoordinator, filesystem: Any, chdir: Any, mocker: MockerFixture
) -> None:
    """Where a directory renames under any handle (POSIX), there is nothing to step out of.

    **Test steps:**

    * make this a platform whose readers need not yield, with the working directory inside the resource
    * rename, and verify the working directory was not changed
    """
    del filesystem
    mocker.patch("rehuco_core.rename_coordination.readers_must_yield_for_directory_rename", return_value=False)
    mocker.patch.object(Path, "cwd", return_value=FOLDER)

    coordinator.rename(INFO_PATH, NEW_NAME)

    chdir.assert_not_called()


def test_failing_to_step_out_is_logged_and_the_rename_still_runs(
    coordinator: RenameCoordinator, filesystem: Any, chdir: Any, mocker: MockerFixture
) -> None:
    """The rename goes on to report whatever the operating system then says, rather than a failure of
    its own making.

    **Test steps:**

    * put the working directory inside the resource, and make leaving it fail
    * rename, and verify the rename still ran
    """
    mocker.patch.object(Path, "cwd", return_value=FOLDER)
    chdir.side_effect = OSError("denied")

    assert coordinator.rename(INFO_PATH, NEW_NAME) == RENAMED / "info.rehu"
    assert filesystem.call_args.args == (FOLDER, RENAMED)


# endregion


# region before-rename listeners
def test_a_before_rename_listener_is_told_which_resource_before_the_flag_goes_up(
    coordinator: RenameCoordinator, filesystem: Any
) -> None:
    """A holder that must let go of one resource's files only is told which resource is about to move, ahead of the
    yield flag and of any wait.

    **Test steps:**

    * attach a before-rename listener recording the path and whether the flag was up
    * rename
    * verify it was called once with the record's path, with the flag still down
    """
    del filesystem
    heard: list[tuple[Path, bool]] = []
    coordinator.add_before_rename_listener(lambda path: heard.append((path, coordinator.yield_wanted)))

    coordinator.rename(INFO_PATH, NEW_NAME)

    assert heard == [(INFO_PATH, False)]


def test_a_failing_before_rename_listener_does_not_stop_the_rename(
    coordinator: RenameCoordinator, filesystem: Any
) -> None:
    """**Test steps:**

    * attach a listener that raises and one after it
    * rename
    * verify the rename completed and the second listener was still called
    """
    del filesystem
    calls: list[Path] = []

    def raising(_path: Path) -> None:
        raise RuntimeError("boom")

    coordinator.add_before_rename_listener(raising)
    coordinator.add_before_rename_listener(calls.append)

    assert coordinator.rename(INFO_PATH, NEW_NAME) == RENAMED / "info.rehu"
    assert calls == [INFO_PATH]


def test_a_removed_before_rename_listener_is_not_called(coordinator: RenameCoordinator, filesystem: Any) -> None:
    """**Test steps:**

    * attach a before-rename listener, remove it twice, rename
    * verify it was never called
    """
    del filesystem
    calls: list[Path] = []
    coordinator.add_before_rename_listener(calls.append)
    coordinator.remove_before_rename_listener(calls.append)
    coordinator.remove_before_rename_listener(calls.append)

    coordinator.rename(INFO_PATH, NEW_NAME)

    assert not calls


# endregion


# region any step behind the barrier
def test_a_step_runs_behind_the_barrier_and_everyone_follows_what_it_moved(coordinator: RenameCoordinator) -> None:
    """A step that is no rename -- a verified move removing its source (#339) -- gets the same barrier: the
    before-listeners told, the readers away while it runs, every tracked location moved by what it answers, and the
    listeners told after.

    **Test steps:**

    * track a content file, add a before-listener and a rename listener
    * run a step that records whether readers were held off and answers a relocation of the folder
    * check the step saw the flag up, the location followed, the flag is down, and both listeners heard
    """
    location = coordinator.track(CONTENT)
    before: list[Path] = []
    heard: list[Relocation] = []
    coordinator.add_before_rename_listener(before.append)
    coordinator.add_rename_listener(heard.append)
    relocation = Relocation(((FOLDER, RENAMED),))
    flag_during: list[bool] = []

    def step() -> Relocation:
        flag_during.append(coordinator.yield_wanted)
        return relocation

    coordinator.run(INFO_PATH, step)

    assert flag_during == [True]
    assert location.path == RENAMED / "content.zip"
    assert coordinator.yield_wanted is False
    assert before == [INFO_PATH]
    assert heard == [relocation]


def test_a_failing_step_releases_the_readers_and_announces_nothing(coordinator: RenameCoordinator) -> None:
    """What a step raises leaves through the barrier with the readers let back in and no one told of a move.

    **Test steps:**

    * add a rename listener and run a step that raises
    * check the error came out, the flag is down, and nothing was announced
    """
    heard: list[Relocation] = []
    coordinator.add_rename_listener(heard.append)

    def step() -> Relocation:
        raise PermissionError("denied")

    with raises(PermissionError):
        coordinator.run(INFO_PATH, step)

    assert coordinator.yield_wanted is False
    assert not heard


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


def test_a_path_tracked_while_a_move_is_announced_is_carried_across_it(coordinator: RenameCoordinator) -> None:
    """A step runs on its job's thread, so a path may be picked up just after it moved and before anyone heard: a
    location made then starts where the step took it, and one made once the listeners have heard starts as given
    (#635).

    **Test steps:**

    * add a rename listener that tracks the content file's old path as it hears of the move
    * run a step that answers a relocation of the folder; then track the old path once more
    * check the first location is at the new path, and the second still at the old one
    """
    during: list[ResourceLocation] = []
    coordinator.add_rename_listener(lambda _relocation: during.append(coordinator.track(CONTENT)))

    coordinator.run(INFO_PATH, lambda: Relocation(((FOLDER, RENAMED),)))
    after = coordinator.track(CONTENT)

    assert [location.path for location in during] == [RENAMED / "content.zip"]
    assert after.path == CONTENT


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


# endregion


# region a folder moved whole (#680)


def test_a_folder_moves_whole_and_everyone_follows_every_record_beneath(
    coordinator: RenameCoordinator, tmp_path: Path
) -> None:
    """A folder move tells every record beneath it before it waits, makes the folder it lands in, renames the folder
    once, and every holder follows the one directory pair.

    **Test steps:**

    * write two records in a folder, track one, and listen before and after
    * move the folder into a bucket not yet made
    * verify both records were told first, the folder is in the bucket, the location followed, one pair announced
    """
    first, second = tmp_path / "Jane" / "A" / "info.rehu", tmp_path / "Jane" / "B.rehu"
    first.parent.mkdir(parents=True)
    first.write_text("{}", encoding="utf-8")
    second.write_text("{}", encoding="utf-8")
    location = coordinator.track(second)
    before: list[Path] = []
    heard: list[Relocation] = []
    coordinator.add_before_rename_listener(before.append)
    coordinator.add_rename_listener(heard.append)

    landed = coordinator.move_folder(tmp_path / "Jane", tmp_path / "j", "Jane", (first, second))

    assert before == [first, second]
    assert landed == tmp_path / "j" / "Jane"
    assert (landed / "A" / "info.rehu").is_file()
    assert location.path == landed / "B.rehu"
    assert heard == [Relocation(((tmp_path / "Jane", landed),))]


def test_a_folder_move_steps_out_of_the_folder(
    coordinator: RenameCoordinator, tmp_path: Path, chdir: Any, mocker: MockerFixture
) -> None:
    """A working directory inside the folder is left for its parent before the folder moves (#355).

    **Test steps:**

    * put the working directory inside a folder
    * move the folder
    * verify the process moved to the folder's parent
    """
    (tmp_path / "Jane").mkdir()
    mocker.patch.object(Path, "cwd", return_value=tmp_path / "Jane" / "A")

    coordinator.move_folder(tmp_path / "Jane", tmp_path / "j", "Jane", ())

    chdir.assert_called_once_with(tmp_path)


def test_a_folder_holding_a_locked_record_is_not_moved(
    coordinator: RenameCoordinator, tmp_path: Path, mocker: MockerFixture
) -> None:
    """A record beneath the folder another process is writing keeps the folder where it is.

    **Test steps:**

    * have every lock look held, and move a folder holding a record
    * verify the lock error, the folder where it was, and nothing announced
    """
    record = tmp_path / "Jane" / "B.rehu"
    record.parent.mkdir()
    record.write_text("{}", encoding="utf-8")
    mocker.patch(
        "rehuco_core.rename_coordination.RecordFileLock.refuse_if_held", side_effect=RecordLockedError(record, None)
    )
    heard: list[Relocation] = []
    coordinator.add_rename_listener(heard.append)

    with raises(RecordLockedError):
        coordinator.move_folder(tmp_path / "Jane", tmp_path / "j", "Jane", (record,))

    assert record.is_file()
    assert not heard


def test_a_folder_is_not_moved_onto_a_name_taken(coordinator: RenameCoordinator, tmp_path: Path) -> None:
    """Something already at the folder's new place refuses the move, both left as they were.

    **Test steps:**

    * make the folder and something at its new place
    * move it
    * verify the error and both still there
    """
    (tmp_path / "Jane").mkdir()
    (tmp_path / "j" / "Jane").mkdir(parents=True)

    with raises(FileExistsError):
        coordinator.move_folder(tmp_path / "Jane", tmp_path / "j", "Jane", ())

    assert (tmp_path / "Jane").is_dir()


# endregion
