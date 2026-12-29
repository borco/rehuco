"""Tests for the open-archive-handle cache (#221)."""

# the cache has many independent facets to pin down (pooling, the rename barrier, the idle close, loose images, what an
# error says); one cohesive module reads better than an arbitrary split, so the module-length cap is lifted here
# pylint: disable=too-many-lines

import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Final
from unittest.mock import MagicMock

from pytest import fixture, raises, warns
from pytest_mock import MockerFixture
from rehuco_core import ContentImageEntry, ContentUnreadableError, RenameCoordinator, list_archive_images
from rehuco_core.archive_cache import HEADER_BYTES, ArchiveCache, ArchiveHandle

from rehuco_core_tests.crafted_zips import write_future_version_zip, write_undecodable_name_zip
from rehuco_core_tests.scan_images_helpers import write_pack

MODULE: Final = "rehuco_core.archive_cache"

ARCHIVE: Final = Path("/fake/pack/pack.zip")
RENAMED_ARCHIVE: Final = Path("/fake/renamed/pack.zip")
OTHER: Final = Path("/fake/other.zip")
THIRD: Final = Path("/fake/third.zip")
MEMBER: Final = ContentImageEntry(ARCHIVE, "img.jpg", 3, 0)
OTHER_MEMBER: Final = ContentImageEntry(OTHER, "img.jpg", 3, 0)
THIRD_MEMBER: Final = ContentImageEntry(THIRD, "img.jpg", 3, 0)
PAYLOAD: Final = b"\xff\xd8\xff"


def mock_zipfile(mocker: MockerFixture, payload: bytes = PAYLOAD) -> list[MagicMock]:
    """Mock the share-delete opener and ``zipfile.ZipFile`` so every archive opens and every member
    reads as ``payload``.

    :param mocker: pytest-mock fixture.
    :param payload: what a member's bytes are.
    :returns: the zip handles handed out so far, in opening order -- appended to as archives open. Each
        carries the file it was opened on as ``.file``, whose ``.path`` is where it was opened.
    """
    handles: list[MagicMock] = []

    def open_file(path: Path) -> MagicMock:
        file = mocker.MagicMock(name=f"file:{path}")
        file.path = path
        return file

    def open_archive(file: MagicMock, *_args: object, **_kwargs: object) -> MagicMock:
        archive = mocker.MagicMock(name=str(file.path))
        archive.file = file
        member = archive.open.return_value.__enter__.return_value
        member.read.side_effect = lambda limit=None: payload if limit is None else payload[:limit]
        handles.append(archive)
        return archive

    mocker.patch(f"{MODULE}.shared_read_open", side_effect=open_file)
    mocker.patch(f"{MODULE}.zipfile.ZipFile", side_effect=open_archive)
    return handles


@fixture(name="timer", autouse=True)
def fixture_timer(mocker: MockerFixture) -> MagicMock:
    """Stand in for the idle check's timer (#355) in every test here: a real one would close handles
    two seconds into whichever test was then running. The idle-close tests run its callback by hand.

    :param mocker: pytest-mock fixture.
    :returns: the stand-in ``threading.Timer`` class.
    """
    return mocker.patch(f"{MODULE}.threading.Timer")


def idle_check(timer: MagicMock) -> Callable[[], None]:
    """The callback the most recently started idle check would run.

    :param timer: the stand-in ``threading.Timer`` class.
    :returns: the callback.
    """
    return timer.call_args.args[1]


def planted(cache: ArchiveCache) -> Any:
    """``cache``'s private handle table, for a test planting a handle of its own.

    :param cache: the cache.
    :returns: its ``OrderedDict`` of handles.
    """
    return cache._ArchiveCache__handles  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_read_returns_the_whole_member(mocker: MockerFixture) -> None:
    """A read inflates the member in full through the archive's handle.

    **Test steps:**

    * read a member
    * verify its bytes came back through one opened archive, asked for the member by name
    """
    handles = mock_zipfile(mocker)

    assert ArchiveCache().read(MEMBER) == PAYLOAD
    assert len(handles) == 1
    handles[0].open.assert_called_once_with(MEMBER.name)


def test_read_head_inflates_only_the_leading_bytes(mocker: MockerFixture) -> None:
    """A header read asks the member for its leading slice -- the default header allowance, or the
    limit given -- not the whole thing.

    **Test steps:**

    * read a member's head with a two-byte limit, then with the default
    * verify each read was bounded accordingly
    """
    handles = mock_zipfile(mocker)
    cache = ArchiveCache()

    assert cache.read_head(MEMBER, 2) == PAYLOAD[:2]
    assert cache.read_head(MEMBER) == PAYLOAD[:HEADER_BYTES]
    member = handles[0].open.return_value.__enter__.return_value
    assert [call.args for call in member.read.call_args_list] == [(2,), (HEADER_BYTES,)]


def test_a_handle_is_reused_across_reads(mocker: MockerFixture) -> None:
    """The archive is opened once and read through repeatedly -- the point of the cache.

    **Test steps:**

    * read two members of the same archive, twice each
    * verify the archive was opened exactly once
    """
    handles = mock_zipfile(mocker)
    cache = ArchiveCache()

    for _ in range(2):
        cache.read(MEMBER)
        cache.read(ContentImageEntry(ARCHIVE, "other.jpg", 3, 0))

    assert len(handles) == 1


def test_the_least_recently_used_handle_is_evicted_and_closed(mocker: MockerFixture) -> None:
    """Past the limit, the handle touched longest ago is closed; touching one keeps it.

    **Test steps:**

    * with a limit of two, read from A, B, then A again, then C
    * verify B's handle was closed and A's kept, so a later read of A opens nothing new and one of B
      reopens it
    """
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(limit=2)

    cache.read(MEMBER)
    cache.read(OTHER_MEMBER)
    cache.read(MEMBER)
    cache.read(THIRD_MEMBER)

    assert len(handles) == 3
    handles[1].close.assert_called_once()
    handles[0].close.assert_not_called()
    cache.read(MEMBER)
    assert len(handles) == 3
    cache.read(OTHER_MEMBER)
    assert len(handles) == 4


def test_losing_the_race_to_open_an_archive_keeps_the_winners_handle(mocker: MockerFixture) -> None:
    """Two threads opening the same archive at once: the second to insert closes its own handle and
    reads through the first's, so an archive is never held open twice.

    **Test steps:**

    * make the open, while it runs, plant a winner's handle in the cache for the same path
    * read, and verify the read went through the planted handle and the loser was closed
    """
    cache = ArchiveCache()
    winner = mocker.MagicMock(name="winner")
    winner.open.return_value.__enter__.return_value.read.return_value = PAYLOAD
    losers: list[MagicMock] = []

    def open_and_lose(file: MagicMock, *_args: object, **_kwargs: object) -> MagicMock:
        planted(cache)[ARCHIVE] = ArchiveHandle(mocker.MagicMock(), winner, False)
        loser = mocker.MagicMock(name="loser")
        loser.file = file
        losers.append(loser)
        return loser

    mocker.patch(f"{MODULE}.shared_read_open")
    mocker.patch(f"{MODULE}.zipfile.ZipFile", side_effect=open_and_lose)

    assert cache.read(MEMBER) == PAYLOAD

    winner.open.assert_called_once_with(MEMBER.name)
    losers[0].close.assert_called_once()
    losers[0].file.close.assert_called_once()
    losers[0].open.assert_not_called()


def test_a_handle_closed_by_an_eviction_under_the_read_is_looked_up_again(mocker: MockerFixture) -> None:
    """A handle found and then closed by an eviction before its lock was taken is not read through:
    the read looks the archive up again -- an eviction is no fact about the member, and the caller
    would record a failure for good. A handle that stays closed however often it is looked up reads as
    ``None``.

    **Test steps:**

    * plant a handle whose file object reads as closed once, then open
    * verify the read succeeded through that handle on its second look
    * plant one that stays closed and verify the read gives up as ``None``
    """
    cache = ArchiveCache()
    handles = planted(cache)
    flaky = mocker.MagicMock(name="flaky")
    type(flaky).fp = mocker.PropertyMock(side_effect=[None, object()])
    flaky.open.return_value.__enter__.return_value.read.return_value = PAYLOAD
    handles[ARCHIVE] = ArchiveHandle(mocker.MagicMock(), flaky, False)

    assert cache.read(MEMBER) == PAYLOAD
    flaky.open.assert_called_once_with(MEMBER.name)

    closed = mocker.MagicMock(name="closed")
    type(closed).fp = mocker.PropertyMock(return_value=None)
    handles[OTHER] = ArchiveHandle(mocker.MagicMock(), closed, False)

    assert cache.read(OTHER_MEMBER) is None
    closed.open.assert_not_called()


def test_an_unopenable_archive_reads_as_nothing(mocker: MockerFixture) -> None:
    """An archive that cannot be opened -- offline, truncated -- reads as ``None``, never raises.

    **Test steps:**

    * make the file fail to open with an ``OSError``, then the zip over it with a ``BadZipFile``
    * verify both reads come back ``None``, and the file under the bad zip was closed
    """
    truncated = mocker.MagicMock(name="truncated")
    mocker.patch(f"{MODULE}.shared_read_open", side_effect=[OSError("offline"), truncated])
    mocker.patch(f"{MODULE}.zipfile.ZipFile", side_effect=zipfile.BadZipFile("truncated"))
    cache = ArchiveCache()

    assert cache.read(MEMBER) is None
    assert cache.read_head(MEMBER) is None
    # the file a zip could not be read off is not left open behind it
    truncated.close.assert_called_once()


def test_a_zip_python_cannot_decode_or_support_reads_as_nothing(tmp_path: Path) -> None:
    """``zipfile`` raises ``UnicodeDecodeError`` and ``NotImplementedError`` on these; the cache reads ``None`` (#480).

    **Test steps:**

    * craft a zip with a UTF-8 flagged member name that is not UTF-8, and one claiming extract version 7.0
    * verify reading a member of each comes back ``None``
    """
    cache = ArchiveCache()

    for archive in (write_undecodable_name_zip(tmp_path / "name.zip"), write_future_version_zip(tmp_path / "v.zip")):
        assert cache.read(ContentImageEntry(archive, "a.jpg", 7, 0)) is None

    cache.close()


def test_a_missing_member_reads_as_nothing(mocker: MockerFixture) -> None:
    """A member the archive no longer holds -- a re-pack under the browse -- reads as ``None``.

    **Test steps:**

    * open the archive once, then make it raise ``KeyError`` on opening the member
    * verify the read comes back ``None``
    """
    handles = mock_zipfile(mocker)
    cache = ArchiveCache()
    cache.read(MEMBER)
    handles[0].open.side_effect = KeyError("gone")

    assert cache.read(MEMBER) is None


def test_close_closes_every_handle(mocker: MockerFixture) -> None:
    """Closing the cache closes each open handle and forgets it.

    **Test steps:**

    * read from two archives, then close the cache
    * verify both handles were closed and forgotten
    """
    handles = mock_zipfile(mocker)
    cache = ArchiveCache()
    cache.read(MEMBER)
    cache.read(OTHER_MEMBER)

    cache.close()

    for handle in handles:
        handle.close.assert_called_once()
        handle.file.close.assert_called_once()
    assert not planted(cache)


# region rename barrier (#347)
SETTLE: Final = 5.0
"""How long a test waits for another thread to reach the state it checks, in seconds."""

BRIEF: Final = 0.05
"""A wait a test *expects* to run out, in seconds."""


@fixture(name="coordinator")
def fixture_coordinator() -> RenameCoordinator:
    """A fresh coordinator per test, never the app's shared one.

    :returns: the coordinator the cache under test takes part in.
    """
    return RenameCoordinator()


@fixture(name="renamer")
def fixture_renamer(mocker: MockerFixture) -> MagicMock:
    """Mock the rename a coordinator runs: it moves :data:`ARCHIVE` to :data:`RENAMED_ARCHIVE` and
    touches no disk.

    :param mocker: pytest-mock fixture.
    :returns: the renamer instance, so a test can gate or inspect its ``rename``.
    """
    renamer = mocker.patch("rehuco_core.rename_coordination.RehuRenamer").return_value
    renamer.relocation.relocate.side_effect = lambda path: RENAMED_ARCHIVE if path == ARCHIVE else path
    return renamer


@fixture(name="must_close")
def fixture_must_close(mocker: MockerFixture) -> MagicMock:
    """Make the storage one whose readers must let go for a directory rename -- Windows' answer,
    whatever platform the suite runs on.

    :param mocker: pytest-mock fixture.
    :returns: the patched trait, so a test can answer ``False`` instead.
    """
    return mocker.patch(f"{MODULE}.readers_must_yield_for_directory_rename", return_value=True)


def rename(coordinator: RenameCoordinator) -> None:
    """Rename through ``coordinator``, the way the location editor does.

    :param coordinator: the coordinator.
    """
    coordinator.rename(ARCHIVE.parent / "info.rehu", RENAMED_ARCHIVE.parent.name)


def start(target: Callable[[], object]) -> threading.Thread:
    """Run ``target`` on a daemon thread, so a failing test cannot hang the suite behind it.

    :param target: what to run.
    :returns: the started thread.
    """
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread


def wait_until(predicate: Callable[[], bool]) -> bool:
    """Poll ``predicate`` until it holds or :data:`SETTLE` runs out.

    :param predicate: what to wait for.
    :returns: whether it came true in time.
    """
    deadline = time.monotonic() + SETTLE
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.001)
    return predicate()


def test_an_idle_handle_closes_before_the_rename_runs(
    mocker: MockerFixture, coordinator: RenameCoordinator, renamer: MagicMock, must_close: MagicMock
) -> None:
    """A handle nobody is reading is closed by the yield listener before the rename touches disk --
    the refusal #347 was filed for.

    **Test steps:**

    * read a member, leaving its archive open in the cache
    * rename, recording whether the handle and its file were closed when the rename ran
    * verify they were, and a later read reopens at the renamed path
    """
    del must_close
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(coordinator)
    cache.read(MEMBER)
    closed_when_renamed: list[bool] = []
    renamer.rename.side_effect = lambda: closed_when_renamed.append(
        handles[0].close.called and handles[0].file.close.called
    )

    rename(coordinator)

    assert closed_when_renamed == [True]
    assert cache.read(MEMBER) == PAYLOAD
    assert handles[1].file.path == RENAMED_ARCHIVE


def test_a_handle_mid_read_is_closed_by_its_reader_before_the_rename(
    mocker: MockerFixture, coordinator: RenameCoordinator, renamer: MagicMock, must_close: MagicMock
) -> None:
    """A handle a reader is on is not waited for by the listener: the reader finishes its member and
    closes the handle before leaving the hold, and only then does the rename run.

    **Test steps:**

    * open the archive, then make the next member read block until released
    * start that read, then a rename, and check the rename waits with the handle still open
    * release the read, and check it returned its bytes, the handle closed, then the rename ran
    """
    del must_close
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(coordinator)
    cache.read(MEMBER)
    reading = threading.Event()
    release = threading.Event()
    events: list[str] = []

    def blocking_read(limit: int | None = None) -> bytes:
        del limit
        reading.set()
        release.wait(SETTLE)
        return PAYLOAD

    handles[0].open.return_value.__enter__.return_value.read.side_effect = blocking_read
    handles[0].close.side_effect = lambda: events.append("close")
    renamer.rename.side_effect = lambda: events.append("rename")
    result: list[bytes | None] = []

    reader = start(lambda: result.append(cache.read(MEMBER)))
    assert reading.wait(SETTLE)
    renaming = start(lambda: rename(coordinator))
    assert wait_until(lambda: coordinator.yield_wanted)
    renaming.join(BRIEF)
    assert not events

    release.set()
    reader.join(SETTLE)
    renaming.join(SETTLE)

    assert result == [PAYLOAD]
    assert events == ["close", "rename"]


def test_a_read_during_the_rename_waits_and_opens_at_the_new_path(
    mocker: MockerFixture, coordinator: RenameCoordinator, renamer: MagicMock, must_close: MagicMock
) -> None:
    """A read asked for while the rename runs opens nothing until it is done, then reads the archive
    where it went -- never a failure recorded against the member.

    **Test steps:**

    * read once, then make the rename block until released
    * start the rename, then a read, and check the read has opened nothing new
    * release the rename, and check the read returned its bytes off the renamed archive
    """
    del must_close
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(coordinator)
    cache.read(MEMBER)
    release = threading.Event()
    renamer.rename.side_effect = lambda: release.wait(SETTLE)
    result: list[bytes | None] = []

    renaming = start(lambda: rename(coordinator))
    assert wait_until(lambda: coordinator.yield_wanted)
    reader = start(lambda: result.append(cache.read(MEMBER)))
    reader.join(BRIEF)
    assert not result
    assert len(handles) == 1

    release.set()
    renaming.join(SETTLE)
    reader.join(SETTLE)

    assert result == [PAYLOAD]
    assert handles[-1].file.path == RENAMED_ARCHIVE


def test_storage_that_does_not_lock_keeps_its_handles(
    mocker: MockerFixture, coordinator: RenameCoordinator, renamer: MagicMock, must_close: MagicMock
) -> None:
    """Where a reader need not let go -- POSIX -- a rename closes nothing, and the handle keeps reading.

    **Test steps:**

    * answer the storage trait ``False``, read, rename
    * verify the handle was never closed and a later read opens nothing new
    """
    del renamer
    must_close.return_value = False
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(coordinator)
    cache.read(MEMBER)

    rename(coordinator)

    handles[0].close.assert_not_called()
    assert cache.read(MEMBER) == PAYLOAD
    assert len(handles) == 1


def test_released_handles_reopen_where_the_archive_went(
    mocker: MockerFixture, coordinator: RenameCoordinator, renamer: MagicMock, must_close: MagicMock
) -> None:
    """Releasing the handles -- a path change -- keeps following every archive seen, so a read queued
    for an entry named before the change still finds it.

    **Test steps:**

    * read, release the handles, rename
    * verify the handle was closed, and a read by the old entry opens at the renamed path
    """
    del renamer, must_close
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(coordinator)
    cache.read(MEMBER)

    cache.release_handles()
    handles[0].close.assert_called_once()
    rename(coordinator)

    assert cache.read(MEMBER) == PAYLOAD
    assert handles[1].file.path == RENAMED_ARCHIVE


def test_closing_the_cache_leaves_the_barrier(
    mocker: MockerFixture, coordinator: RenameCoordinator, renamer: MagicMock, must_close: MagicMock
) -> None:
    """A closed cache stops listening: the coordinator outlives every document, and would otherwise
    keep each one's cache alive and called.

    **Test steps:**

    * read, close the cache, and spy on its listener's removal
    * rename, and verify the handle was closed once -- by the close, not again by the rename
    """
    del renamer, must_close
    handles = mock_zipfile(mocker)
    remove = mocker.spy(coordinator, "remove_yield_listener")
    cache = ArchiveCache(coordinator)
    cache.read(MEMBER)

    cache.close()
    rename(coordinator)

    remove.assert_called_once()
    handles[0].close.assert_called_once()


def test_a_reader_closes_its_handle_even_once_it_has_left_the_cache(
    mocker: MockerFixture, coordinator: RenameCoordinator, renamer: MagicMock, must_close: MagicMock
) -> None:
    """A handle dropped from the cache while a reader was on it -- an eviction mid-read -- is still
    closed by that reader when a rename is waiting, and nothing else is dropped in its place.

    **Test steps:**

    * open the archive, then make the next read drop the handle from the cache and block until released
    * start that read and a rename, release the read
    * verify the handle closed before the rename ran
    """
    del must_close
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(coordinator)
    cache.read(MEMBER)
    reading = threading.Event()
    release = threading.Event()
    events: list[str] = []

    def evicted_read(limit: int | None = None) -> bytes:
        del limit
        planted(cache).clear()
        reading.set()
        release.wait(SETTLE)
        return PAYLOAD

    handles[0].open.return_value.__enter__.return_value.read.side_effect = evicted_read
    handles[0].close.side_effect = lambda: events.append("close")
    renamer.rename.side_effect = lambda: events.append("rename")

    reader = start(lambda: cache.read(MEMBER))
    assert reading.wait(SETTLE)
    renaming = start(lambda: rename(coordinator))
    assert wait_until(lambda: coordinator.yield_wanted)
    release.set()
    reader.join(SETTLE)
    renaming.join(SETTLE)

    assert events == ["close", "rename"]


def test_the_listener_leaves_a_handle_someone_else_already_dropped(
    mocker: MockerFixture, coordinator: RenameCoordinator, renamer: MagicMock, must_close: MagicMock
) -> None:
    """An idle handle that leaves the cache while the listener is closing it is not dropped a second
    time -- the entry by then may be another handle's.

    **Test steps:**

    * open two archives, and make the first one's close plant a stand-in under its path
    * rename
    * verify both handles closed and the stand-in is still in the cache
    """
    del renamer, must_close
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(coordinator)
    cache.read(MEMBER)
    cache.read(OTHER_MEMBER)
    stand_in = ArchiveHandle(mocker.MagicMock(), mocker.MagicMock(), False)
    handles[0].close.side_effect = lambda: planted(cache).__setitem__(ARCHIVE, stand_in)

    rename(coordinator)

    handles[0].close.assert_called_once()
    handles[1].close.assert_called_once()
    assert planted(cache) == {ARCHIVE: stand_in}


# endregion


# region idle close (#355)
def test_reads_start_one_idle_check(mocker: MockerFixture, timer: MagicMock) -> None:
    """A burst of reads keeps a single check pending rather than one per read, and it is a daemon so
    it never holds the app open at exit.

    **Test steps:**

    * read three times from a cache with a known idle period
    * verify one timer was started, for that period, as a daemon
    """
    mock_zipfile(mocker)
    cache = ArchiveCache(idle_after=7.0)

    for _ in range(3):
        cache.read(MEMBER)

    timer.assert_called_once()
    assert timer.call_args.args[0] == 7.0
    assert timer.return_value.daemon is True
    timer.return_value.start.assert_called_once_with()


def test_an_idle_cache_closes_every_handle(mocker: MockerFixture, timer: MagicMock) -> None:
    """Once reads stop, nothing stays open -- including a handle no rename would ask to close, since
    Explorer or another host renaming the folder cannot ask at all.

    **Test steps:**

    * read from two archives, one of them on storage whose readers need not yield for a rename
    * run the idle check once the idle period has passed
    * verify both handles closed, no further check was started, and a later read reopens
    """
    mocker.patch(f"{MODULE}.readers_must_yield_for_directory_rename", side_effect=lambda path: path == ARCHIVE)
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(idle_after=0.0)
    cache.read(MEMBER)
    cache.read(OTHER_MEMBER)

    idle_check(timer)()

    for handle in handles:
        handle.close.assert_called_once()
        handle.file.close.assert_called_once()
    timer.assert_called_once()
    cache.read(MEMBER)
    assert len(handles) == 3


def test_a_check_that_comes_too_early_waits_out_the_rest(mocker: MockerFixture, timer: MagicMock) -> None:
    """A read since the check was started pushes the close back rather than cutting a burst short.

    **Test steps:**

    * read from a cache whose idle period has not yet run out
    * run the idle check
    * verify nothing closed, and a new check was started for no longer than the period
    """
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(idle_after=1000.0)
    cache.read(MEMBER)

    idle_check(timer)()

    handles[0].close.assert_not_called()
    assert timer.call_count == 2
    assert 0 < timer.call_args.args[0] <= 1000.0


def test_a_handle_being_read_is_left_for_the_next_check(mocker: MockerFixture, timer: MagicMock) -> None:
    """The idle check never waits on a reader: it skips the handle, closes the rest, and checks again.

    **Test steps:**

    * read from two archives, then take the first handle's lock as a reader mid-read would
    * run the idle check once the period has passed
    * verify the busy handle stayed open, the other closed, and another check was started
    """
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(idle_after=0.0)
    cache.read(MEMBER)
    cache.read(OTHER_MEMBER)
    busy = planted(cache)[ARCHIVE]

    with busy.lock:
        idle_check(timer)()

    handles[0].close.assert_not_called()
    handles[1].close.assert_called_once()
    assert timer.call_count == 2


def test_close_idle_handles_skips_a_handle_being_read(mocker: MockerFixture) -> None:
    """What hiding the Content Images dock asks for closes whatever nobody is reading, at once.

    **Test steps:**

    * read from two archives, and take the first handle's lock as a reader would
    * close the idle handles
    * verify only the unlocked one closed and left the cache
    """
    handles = mock_zipfile(mocker)
    cache = ArchiveCache()
    cache.read(MEMBER)
    cache.read(OTHER_MEMBER)
    busy = planted(cache)[ARCHIVE]

    with busy.lock:
        cache.close_idle_handles()

    handles[0].close.assert_not_called()
    handles[1].close.assert_called_once()
    assert list(planted(cache)) == [ARCHIVE]


def test_a_closed_cache_starts_no_more_checks(mocker: MockerFixture, timer: MagicMock) -> None:
    """A cache going away cancels its pending check, and neither that check nor a late read starts
    another.

    **Test steps:**

    * read once, so a check is pending, then close the cache
    * verify the pending check was canceled
    * run it anyway and read again, and verify no second check was started
    """
    mock_zipfile(mocker)
    cache = ArchiveCache(idle_after=0.0)
    cache.read(MEMBER)
    check = idle_check(timer)

    cache.close()

    timer.return_value.cancel.assert_called_once_with()
    check()
    cache.read(MEMBER)
    timer.assert_called_once()


def test_a_closed_cache_opens_nothing(mocker: MockerFixture) -> None:
    """A read that reaches a closed cache -- a pool job finishing after the document went away -- gets
    nothing, rather than a handle no one will close.

    **Test steps:**

    * close a cache, then read through it
    * verify the read answered nothing and no archive was opened
    """
    handles = mock_zipfile(mocker)
    cache = ArchiveCache()
    cache.close()

    assert cache.read(MEMBER) is None
    assert not handles


def test_an_open_that_lands_after_the_close_is_closed_not_kept(mocker: MockerFixture) -> None:
    """An archive opened while the cache was closing is closed on arrival, the same as one that lost the
    race to another thread.

    **Test steps:**

    * make the archive's open close the cache first, as a close on another thread would
    * read, and verify the read answered nothing and the handle was closed rather than cached
    """
    handles = mock_zipfile(mocker)
    cache = ArchiveCache()
    mocker.patch(f"{MODULE}.shared_read_open", side_effect=lambda path: (cache.close(), mocker.MagicMock(path=path))[1])

    assert cache.read(MEMBER) is None
    assert len(handles) == 1
    handles[0].close.assert_called_once()
    assert not planted(cache)


# endregion


# region loose images (#392)
LOOSE: Final = ContentImageEntry(None, "img.jpg", 3, file=ARCHIVE.parent / "img.jpg", mtime=1)
"""A loose image beside :data:`ARCHIVE`, in the folder the rename fixtures move."""


def mock_loose(mocker: MockerFixture, payload: bytes = PAYLOAD) -> tuple[MagicMock, list[MagicMock]]:
    """Mock the share-delete opener so a loose file reads as ``payload``, and ``zipfile.ZipFile`` so a
    test can prove no archive was opened.

    :param mocker: pytest-mock fixture.
    :param payload: the file's bytes.
    :returns: the patched opener, for call-arg assertions, and the files it opened so far, in order.
    """
    files: list[MagicMock] = []

    def open_file(path: Path) -> MagicMock:
        file = mocker.MagicMock(name=f"file:{path}")
        stream = file.__enter__.return_value
        stream.read.side_effect = lambda limit=None: payload if limit is None else payload[:limit]
        files.append(file)
        return file

    mocker.patch(f"{MODULE}.zipfile.ZipFile", side_effect=AssertionError("no archive for a loose image"))
    return mocker.patch(f"{MODULE}.shared_read_open", side_effect=open_file), files


def test_a_loose_image_reads_whole_and_in_part_without_a_kept_handle(mocker: MockerFixture, timer: MagicMock) -> None:
    """A loose image is read straight off its file, whole or its leading bytes, and nothing is kept
    open -- so no idle check is started either.

    **Test steps:**

    * read a loose image whole, then its first byte
    * verify the bytes, that each read opened the file once and closed it, and that no handle or idle
      check was left behind
    """
    opener, files = mock_loose(mocker)
    cache = ArchiveCache()

    assert cache.read(LOOSE) == PAYLOAD
    assert cache.read_head(LOOSE, 1) == PAYLOAD[:1]
    assert [call.args for call in opener.call_args_list] == [(LOOSE.file,), (LOOSE.file,)]
    assert len(files) == 2
    for file in files:
        file.__exit__.assert_called_once()
    assert not planted(cache)
    timer.assert_not_called()


def test_an_unreadable_loose_image_reads_as_nothing(mocker: MockerFixture) -> None:
    """A loose file that will not open -- deleted, or on a share gone away -- answers ``None``.

    **Test steps:**

    * make the opener raise ``OSError`` and read a loose image
    * verify the read answered nothing
    """
    mocker.patch(f"{MODULE}.shared_read_open", side_effect=OSError("gone"))

    assert ArchiveCache().read(LOOSE) is None


def test_a_closed_cache_reads_no_loose_image(mocker: MockerFixture) -> None:
    """A loose read reaching a closed cache gets nothing, as an archive read does.

    **Test steps:**

    * close a cache, then read a loose image through it
    * verify nothing was answered and nothing opened
    """
    opener, _ = mock_loose(mocker)
    cache = ArchiveCache()
    cache.close()

    assert cache.read(LOOSE) is None
    opener.assert_not_called()


def test_an_entry_naming_neither_an_archive_nor_a_file_reads_as_nothing(mocker: MockerFixture) -> None:
    """An entry with no archive and no file has nothing to read, and answers ``None`` rather than raising.

    **Test steps:**

    * read an entry built with neither
    * verify nothing was answered and nothing opened
    """
    opener, _ = mock_loose(mocker)

    assert ArchiveCache().read(ContentImageEntry(None, "img.jpg", 3)) is None
    opener.assert_not_called()


def test_a_loose_read_during_the_rename_waits_and_opens_at_the_new_path(
    mocker: MockerFixture, coordinator: RenameCoordinator, renamer: MagicMock
) -> None:
    """A loose read asked for while the rename runs waits for it, then reads the file where it went --
    the same tracked location an archive is opened at (#392, #347).

    **Test steps:**

    * read the loose image once, so its location is tracked, then make the rename block until released
    * start the rename, then a read, and check the read has not opened the file again
    * release the rename, and check the read returned its bytes off the moved file
    """
    moved = RENAMED_ARCHIVE.parent / "img.jpg"
    renamer.relocation.relocate.side_effect = lambda path: moved if path == LOOSE.file else path
    opener, _ = mock_loose(mocker)
    cache = ArchiveCache(coordinator)
    cache.read(LOOSE)
    release = threading.Event()
    renamer.rename.side_effect = lambda: release.wait(SETTLE)
    result: list[bytes | None] = []

    renaming = start(lambda: rename(coordinator))
    assert wait_until(lambda: coordinator.yield_wanted)
    reader = start(lambda: result.append(cache.read(LOOSE)))
    reader.join(BRIEF)
    assert not result
    assert opener.call_count == 1

    release.set()
    renaming.join(SETTLE)
    reader.join(SETTLE)

    assert result == [PAYLOAD]
    assert opener.call_args.args == (moved,)


# endregion


# region telling an archive from an image (#801)
@fixture(name="pack")
def fixture_pack(tmp_path: Path) -> Path:
    """A real archive of two images: what tells members apart is what `zipfile` reads of them.

    :param tmp_path: the test's folder.
    :returns: its path.
    """
    return write_pack(tmp_path / "pack.zip", {"a.jpg": b"first", "b.jpg": b"second"})


@fixture(name="cache")
def fixture_cache() -> Iterator[ArchiveCache]:
    """A cache, closed after the test so its files can go.

    :yields: the cache.
    """
    cache = ArchiveCache()
    yield cache
    cache.close()


def test_fetch_returns_the_bytes_asked_for(pack: Path, cache: ArchiveCache, tmp_path: Path) -> None:
    """A member and a loose image are fetched whole or in part.

    **Test steps:**

    * fetch a member whole and its first two bytes, then a loose image
    * verify the bytes
    """
    first = list_archive_images(pack, (".jpg",))[0]
    loose = tmp_path / "loose.jpg"
    loose.write_bytes(b"loose")

    assert cache.fetch(first) == b"first"
    assert cache.fetch(first, 2) == b"fi"
    assert cache.fetch(ContentImageEntry(None, "loose.jpg", 5, file=loose, mtime=1)) == b"loose"


def test_fetch_names_the_file_that_could_not_be_read(pack: Path, cache: ArchiveCache, tmp_path: Path) -> None:
    """A missing file, a file that is no archive, an archive packed again since it was listed, and an entry naming no
    file each raise naming the file, not the image.

    **Test steps:**

    * fetch an image of each
    * verify each error carries the file's path
    """
    gone = tmp_path / "gone.jpg"
    no_zip = tmp_path / "text.zip"
    no_zip.write_bytes(b"not a zip")
    first = list_archive_images(pack, (".jpg",))[0]
    write_pack(pack, {"a.jpg": b"repacked"})

    for entry, path in (
        (ContentImageEntry(None, "gone.jpg", 1, file=gone), gone),
        (ContentImageEntry(no_zip, "a.jpg", 1), no_zip),
        (first, pack),
        (ContentImageEntry(None, "nowhere.jpg", 1), Path("nowhere.jpg")),
    ):
        with raises(ContentUnreadableError) as raised:
            cache.fetch(entry)
        assert raised.value.path == path
        assert str(path) in str(raised.value)

    # a surface goes on showing what the archive holds under the name now
    assert cache.read(first) == b"repacked"


def test_fetch_lets_a_broken_members_own_error_out(pack: Path, cache: ArchiveCache) -> None:
    """An image that is there and damaged is told apart from an archive that cannot be read; a surface gets nothing.

    **Test steps:**

    * damage a member's bytes and fetch it
    * verify the error is the zip's own, and that `read` answers nothing
    """
    first = list_archive_images(pack, (".jpg",))[0]
    pack.write_bytes(pack.read_bytes().replace(b"first", b"fired"))

    with raises(zipfile.BadZipFile):
        cache.fetch(first)
    assert cache.read(first) is None


def test_an_archive_that_fails_as_it_is_read_is_unreadable(mocker: MockerFixture) -> None:
    """A share that goes in the middle of a member says nothing about the image.

    **Test steps:**

    * make reading a member raise ``OSError``
    * verify the error names the archive
    """
    member = ContentImageEntry(ARCHIVE, "img.jpg", 3, 7)
    handles = mock_zipfile(mocker)
    cache = ArchiveCache()
    cache.read(member)
    planted(cache)[ARCHIVE].members[("img.jpg", 3, 7)] = object()
    handles[0].open.side_effect = OSError("the network path was not found")

    with raises(ContentUnreadableError, match="network path") as raised:
        cache.fetch(member)
    assert raised.value.path == ARCHIVE


def test_two_members_of_one_name_are_told_apart(cache: ArchiveCache, tmp_path: Path) -> None:
    """An archive may hold a name twice; each entry reads its own bytes, whichever way it is asked.

    **Test steps:**

    * write a zip with one name twice, and read both entries both ways
    * verify both contents come back
    """
    pack = tmp_path / "twice.zip"
    with zipfile.ZipFile(pack, "w") as archive, warns(UserWarning, match="Duplicate name"):
        archive.writestr("a.jpg", b"one")
        archive.writestr("a.jpg", b"other")
    entries = list_archive_images(pack, (".jpg",))

    assert {cache.fetch(entry) for entry in entries} == {b"one", b"other"}
    assert {cache.read(entry) for entry in entries} == {b"one", b"other"}


# endregion


# region kept open (#804)
def test_a_cache_kept_open_closes_nothing_until_it_may_idle(mocker: MockerFixture, timer: MagicMock) -> None:
    """A scan that steps aside for a viewer has its archive open still when its turn comes; once nobody keeps it, the
    handle closes after its idle period, though nothing was read since.

    **Test steps:**

    * keep a cache open twice, read, and run the idle check: the handle stays, and no check follows
    * let it idle once, and verify nothing is started; let it idle again, and run the check that starts
    * verify the handle closed
    """
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(idle_after=0.0)
    cache.keep_open()
    cache.keep_open()
    cache.read(MEMBER)

    idle_check(timer)()
    handles[0].close.assert_not_called()
    cache.let_idle()
    timer.assert_called_once()

    cache.let_idle()
    assert timer.call_count == 2
    idle_check(timer)()
    handles[0].close.assert_called_once()


def test_a_cache_kept_open_still_closes_when_asked(mocker: MockerFixture) -> None:
    """Keeping it open is against the idle period alone: a hidden dock's ask, and a closed cache's end, go through.

    **Test steps:**

    * keep a cache open, read, close its idle handles, read again and close it
    * verify both handles closed, and that letting it idle afterwards starts nothing
    """
    handles = mock_zipfile(mocker)
    cache = ArchiveCache(idle_after=0.0)
    cache.keep_open()
    cache.read(MEMBER)

    cache.close_idle_handles()
    handles[0].close.assert_called_once()
    cache.read(MEMBER)
    cache.close()
    handles[1].close.assert_called_once()
    cache.let_idle()


# endregion
