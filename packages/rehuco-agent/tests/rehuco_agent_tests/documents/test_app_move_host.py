"""Tests for the host the app lends a record's move (#339): its roots read from this machine's mappings, its saves
and moves read off the queue, and its settings as they are now.
"""

import json
import logging
import threading
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any, Final
from unittest.mock import Mock
from uuid import UUID

from pytest import LogCaptureFixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.app_move_host import AppMoveHost
from rehuco_agent.settings.location_replacements_settings import LocationReplacementsSettings
from rehuco_agent.settings.move_settings import MoveSettings
from rehuco_core import (
    BUCKET_REBALANCE_KIND,
    DEFAULT_TEMPORARY_FOLDER,
    RECORD_MOVE_KIND,
    SAVE_RECORD_KIND,
    BucketChain,
    JobState,
    JobStatus,
    MappedRoot,
    MovePhase,
    MoveRecordJob,
    MoveReservation,
    RebalanceBucketsJob,
    RehurootFile,
    ReplacementRule,
    StagedCopy,
    TaskJob,
    TaskQueue,
    TemporaryFolderNaming,
)
from rehuco_core.root_mappings import FORMAT_VERSION, FORMAT_VERSION_KEY, PATH_KEY, ROOTS_KEY, STORAGE_KEY

from .test_name_suggestion_model import RootsSignals, catalog_of

ROOT_ID: Final = UUID("00000000-0000-0000-0000-000000000001")
RESERVED: Final = MoveReservation("token", folder_record=True)
"""A copy's reservation of its place (#744)."""
STAGED: Final = StagedCopy("Intro_token", "token")
"""A copy staged in the root's temporary folder (#737)."""

# a root's folder, and a mappings file never read, for the tests that read no disk (#735): asking for a temporary
# folder reads the open catalog alone
FAKE_ROOT: Final = Path("/fake/library")
FAKE_MAPPINGS: Final = Path("/fake/config/root-mappings.json")


# region roots and saves
def test_a_root_is_found_from_this_machines_mappings(tmp_path: Path) -> None:
    """A mapped root's folder is read from the mappings file when asked; an unmapped one has none.

    **Test steps:**

    * write a mappings file mapping a root, and build a host over it
    * check the root's folder is found, and another root's is not
    """
    mappings_path = tmp_path / "root-mappings.json"
    entry = {PATH_KEY: str(tmp_path / "Tutorials"), STORAGE_KEY: "local"}
    mappings_path.write_text(json.dumps({FORMAT_VERSION_KEY: FORMAT_VERSION, ROOTS_KEY: {str(ROOT_ID): entry}}))
    host = AppMoveHost(mappings_path)

    assert host.root_folder(ROOT_ID) == tmp_path / "Tutorials"
    assert host.root_folder(UUID(int=2)) is None


def test_an_unreadable_mappings_file_maps_nothing(tmp_path: Path, caplog: LogCaptureFixture) -> None:
    """A mappings file that cannot be read maps no root, and says why in the log.

    **Test steps:**

    * write a mappings file that is not JSON, and ask for a root
    * check none is found and the failure was logged
    """
    mappings_path = tmp_path / "root-mappings.json"
    mappings_path.write_text("not json")

    with caplog.at_level(logging.ERROR):
        assert AppMoveHost(mappings_path).root_folder(ROOT_ID) is None

    assert "Could not read the root mappings" in caplog.text


@mark.usefixtures("qapp")
def test_a_roots_temporary_folder_is_read_from_the_open_catalog_as_its_roots_change() -> None:
    """A root's temporary folder is the open catalog's name for it, read again when its roots change; a root it does
    not list, or any root before a catalog is followed, has the default -- a move resumed before a catalog opens still
    never splits the folder away (#735).

    **Test steps:**

    * ask a host following no catalog
    * follow a catalog mapping a root whose temporary folder is ``Staging``, and ask for it and for another root
    * rename the folder in the catalog, and check the old name is answered until its roots say they changed
    """
    signals = RootsSignals()
    root = MappedRoot(ROOT_ID, "Tutorials", "//nas/tutorials", FAKE_ROOT, temporary_folder="Staging")
    catalog = catalog_of(signals, root)
    host = AppMoveHost(FAKE_MAPPINGS)
    assert host.temporary_folder(ROOT_ID) == DEFAULT_TEMPORARY_FOLDER == "__TMP"

    host.follow_catalog(catalog)

    assert host.temporary_folder(ROOT_ID) == "Staging"
    assert host.temporary_folder(UUID(int=2)) == "__TMP"

    catalog.mapped_roots.return_value = (replace(root, temporary_folder="Renamed"),)
    assert host.temporary_folder(ROOT_ID) == "Staging"
    signals.roots_changed.emit()
    assert host.temporary_folder(ROOT_ID) == "Renamed"


@mark.usefixtures("qapp")
def test_a_roots_file_is_read_from_the_open_catalog_as_its_roots_change() -> None:
    """A root's ``.rehuroot`` is the one the open catalog read it from, asked again when its roots change; none before
    a catalog is followed, for a root it does not list, or for one with no file (#739).

    **Test steps:**

    * ask a host following no catalog
    * follow a catalog mapping a root with a file and one without, and ask for both and for another
    * move the first root's file in the catalog, and check the new one is answered once its roots say they changed
    """
    signals = RootsSignals()
    file = Path("/fake/lib.rehuroot")
    root = MappedRoot(ROOT_ID, "Tutorials", "//nas/tutorials", FAKE_ROOT, file=file)
    catalog = catalog_of(signals, root, replace(root, root_id=UUID(int=3), file=None))
    host = AppMoveHost(FAKE_MAPPINGS)
    assert host.root_file(ROOT_ID) is None

    host.follow_catalog(catalog)

    assert host.root_file(ROOT_ID) == file
    assert host.root_file(UUID(int=2)) is None
    assert host.root_file(UUID(int=3)) is None

    catalog.mapped_roots.return_value = (replace(root, file=Path("/fake/moved.rehuroot")),)
    signals.roots_changed.emit()
    assert host.root_file(ROOT_ID) == Path("/fake/moved.rehuroot")


def test_a_roots_file_a_copy_wrote_is_handed_to_the_open_catalog(qtbot: QtBot) -> None:
    """The file a copy wrote on its own thread reaches the open catalog on the GUI thread, so an edit of the root made
    next is made over it; with no catalog followed there is nobody to tell (#739).

    **Test steps:**

    * hand a host following no catalog a file, then follow a catalog and hand it one from another thread
    * check the catalog was given the second, on the GUI thread
    """
    host = AppMoveHost(FAKE_MAPPINGS)
    signals = RootsSignals()
    catalog = catalog_of(signals)
    written = Mock(spec=RehurootFile)
    given: list[tuple[object, bool]] = []
    catalog.adopt_root_file.side_effect = lambda file: given.append(
        (file, threading.current_thread() is threading.main_thread())
    )

    host.root_file_written(Mock(spec=RehurootFile))
    host.follow_catalog(catalog)
    thread = threading.Thread(target=host.root_file_written, args=(written,))
    thread.start()
    thread.join()
    assert not given
    qtbot.waitUntil(lambda: bool(given), timeout=5000)

    assert given == [(written, True)]


@mark.usefixtures("qapp")
@mark.parametrize(
    "settings_default, expected",
    [
        param("Scratch", "Scratch", id="a-usable-default"),
        param("bad/name", "__TMP", id="one-that-cannot-name-a-folder"),
    ],
)
def test_a_root_the_open_catalog_does_not_list_has_the_settings_default(
    mocker: MockerFixture, settings_default: str, expected: str
) -> None:
    """A root the open catalog does not list is given the Settings default the app lent, as every root is whose file
    names none; a default that cannot name a folder gives way to the app's own, and a listed root keeps its own name
    (#735).

    **Test steps:**

    * lend a Settings default to a naming standing in for the process-wide one
    * follow a catalog mapping a root whose temporary folder is ``Staging``
    * check a root it does not list has the default when usable, else ``__TMP``, before and after the catalog is
      followed, and the listed root still has ``Staging``
    """
    naming = TemporaryFolderNaming()
    naming.install(lambda: settings_default)
    mocker.patch("rehuco_agent.documents.app_move_host.DEFAULT_TEMPORARY_FOLDER_NAMING", naming)
    root = MappedRoot(ROOT_ID, "Tutorials", "//nas/tutorials", FAKE_ROOT, temporary_folder="Staging")
    signals = RootsSignals()
    host = AppMoveHost(FAKE_MAPPINGS)
    assert host.temporary_folder(UUID(int=2)) == expected

    host.follow_catalog(catalog_of(signals, root))

    assert host.temporary_folder(UUID(int=2)) == expected
    assert host.temporary_folder(ROOT_ID) == "Staging"


@mark.parametrize(
    "state, kind, pending",
    [
        param(JobState.QUEUED, SAVE_RECORD_KIND, True, id="queued"),
        param(JobState.RUNNING, SAVE_RECORD_KIND, True, id="running"),
        param(JobState.WAITING, SAVE_RECORD_KIND, True, id="waiting"),
        param(JobState.PAUSED, SAVE_RECORD_KIND, True, id="paused"),
        param(JobState.FAILED, SAVE_RECORD_KIND, True, id="failed"),
        param(JobState.DONE, SAVE_RECORD_KIND, False, id="landed"),
        param(JobState.CANCELED, SAVE_RECORD_KIND, False, id="dropped"),
        param(JobState.RUNNING, RECORD_MOVE_KIND, False, id="no-save"),
    ],
)
def test_a_save_is_pending_while_its_row_has_not_landed(
    tmp_path: Path, state: JobState, kind: str, pending: bool
) -> None:
    """A save of the record is pending, read off the queue, until its row lands or is dropped -- a failed one's edits
    are still only in memory -- and only for its own record; with no queue yet, none is (#635).

    **Test steps:**

    * ask a host with no queue; then follow a queue holding one row of the record, in each state
    * check the answer for the record, and that another record has none
    """
    record = tmp_path / "info.rehu"
    queue = Mock(spec=TaskQueue)
    queue.jobs.return_value = (Mock(spec=JobStatus, serial=1, kind=kind, state=state, source=record),)
    host = AppMoveHost(tmp_path / "root-mappings.json")
    assert not host.save_pending(record)

    host.follow_queue(queue)

    assert host.save_pending(record) is pending
    assert not host.save_pending(tmp_path / "other.rehu")


def test_the_split_limit_is_the_move_settings_as_they_are_now(tmp_path: Path, mocker: MockerFixture) -> None:
    """A move asks the limit when it splits, so the host answers what the Files page saved last (#680).

    **Test steps:**

    * build a host over move settings holding one limit, then change it
    * verify the host answers the new one
    """
    moves = MoveSettings()
    mocker.patch("rehuco_agent.documents.app_move_host.shared_move_settings", return_value=moves)
    host = AppMoveHost(tmp_path / "root-mappings.json")

    moves.split_limit = 300

    assert host.split_limit() == 300


def test_the_location_rules_are_the_replacements_as_they_are_now(tmp_path: Path, mocker: MockerFixture) -> None:
    """A rebalance renders a layout's places as the path row does, with the table its page holds now (#681).

    **Test steps:**

    * build a host over a replacement table, then change the table
    * verify the host answers the new one
    """
    replacements = LocationReplacementsSettings()
    mocker.patch(
        "rehuco_agent.documents.app_move_host.shared_location_replacements_settings",
        return_value=replacements,
    )
    host = AppMoveHost(tmp_path / "root-mappings.json")

    replacements.rules = (ReplacementRule("|", "-"),)

    assert host.location_rules() == (ReplacementRule("|", "-"),)


def bucketed_mover(phase: MovePhase = MovePhase.MOVE, **options: Any) -> Mock:
    """A move into a bucketed place of :data:`ROOT_ID`, its buckets read and no part of a copy there.

    :param phase: where it is.
    :param options: overrides of the attributes set.
    :returns: the move's stand-in.
    """
    attributes: dict[str, Any] = {
        "source_root": None,
        "destination_root": ROOT_ID,
        "chains": (BucketChain(PurePosixPath("fab"), ("0",)),),
        "partial": None,
        "reservation": None,
        "staged": None,
    }
    return Mock(spec=MoveRecordJob, phase=phase, **(attributes | options))


def mover_out(phase: MovePhase) -> Mock:
    """A move out of :data:`ROOT_ID` to another root's plain place.

    :param phase: where it is.
    :returns: the move's stand-in.
    """
    return bucketed_mover(phase, source_root=ROOT_ID, destination_root=UUID(int=2), chains=())


@mark.parametrize(
    "job, state, kind, waits",
    [
        param(bucketed_mover(), JobState.RUNNING, RECORD_MOVE_KIND, True, id="running"),
        param(bucketed_mover(), JobState.PAUSED, RECORD_MOVE_KIND, True, id="paused"),
        param(bucketed_mover(MovePhase.SPLIT), JobState.WAITING, RECORD_MOVE_KIND, True, id="waiting-to-split"),
        param(bucketed_mover(reservation=RESERVED), JobState.QUEUED, RECORD_MOVE_KIND, False, id="reserved-queued"),
        param(bucketed_mover(reservation=RESERVED), JobState.PAUSED, RECORD_MOVE_KIND, False, id="reserved-paused"),
        param(bucketed_mover(reservation=RESERVED), JobState.RUNNING, RECORD_MOVE_KIND, True, id="reserved-running"),
        param(
            bucketed_mover(reservation=RESERVED, partial=Path("/r")),
            JobState.PAUSED,
            RECORD_MOVE_KIND,
            True,
            id="reserved-paused-half-copied",
        ),
        param(
            bucketed_mover(reservation=RESERVED, staged=STAGED, partial=Path("/r/__TMP/Intro_token")),
            JobState.PAUSED,
            RECORD_MOVE_KIND,
            False,
            id="staged-paused-half-copied",
        ),
        param(
            bucketed_mover(reservation=RESERVED, staged=STAGED, partial=Path("/r/__TMP/Intro_token")),
            JobState.RUNNING,
            RECORD_MOVE_KIND,
            True,
            id="staged-running",
        ),
        param(
            bucketed_mover(staged=STAGED, partial=Path("/r/__TMP/Intro_token")),
            JobState.FAILED,
            RECORD_MOVE_KIND,
            False,
            id="staged-failed-copy-kept",
        ),
        param(bucketed_mover(), JobState.FAILED, RECORD_MOVE_KIND, False, id="failed"),
        param(bucketed_mover(partial=Path("/r")), JobState.FAILED, RECORD_MOVE_KIND, True, id="failed-half-copied"),
        param(bucketed_mover(partial=Path("/r")), JobState.CANCELED, RECORD_MOVE_KIND, True, id="canceled-copy-kept"),
        param(mover_out(MovePhase.MOVE), JobState.RUNNING, RECORD_MOVE_KIND, False, id="out-still-copying"),
        param(mover_out(MovePhase.FINISH), JobState.RUNNING, RECORD_MOVE_KIND, True, id="out-finishing"),
        param(mover_out(MovePhase.CLEANUP), JobState.PAUSED, RECORD_MOVE_KIND, True, id="out-paused-in-cleanup"),
        param(mover_out(MovePhase.CLEANUP), JobState.FAILED, RECORD_MOVE_KIND, False, id="out-cleanup-failed"),
        param(bucketed_mover(MovePhase.DONE), JobState.RUNNING, RECORD_MOVE_KIND, False, id="done"),
        param(bucketed_mover(chains=()), JobState.RUNNING, RECORD_MOVE_KIND, False, id="buckets-not-read"),
        param(bucketed_mover(destination_root=UUID(int=2)), JobState.RUNNING, RECORD_MOVE_KIND, False, id="elsewhere"),
        param(None, JobState.RUNNING, RECORD_MOVE_KIND, False, id="gone-meanwhile"),
        param(Mock(spec=TaskJob), JobState.RUNNING, SAVE_RECORD_KIND, False, id="no-move"),
    ],
)
def test_a_move_whose_files_a_rebalance_would_take_is_told(
    tmp_path: Path, job: TaskJob | None, state: JobState, kind: str, waits: bool
) -> None:
    """A rebalance waits for a move that read its buckets under the root until it ends, or while part of its copy is
    there, and for one out of the root about to remove its original (#681) -- but not for a copy only holding its
    reservation, which is found again by name wherever the rebalance carries it, until it runs (#744) -- nor for one
    whose copy waits in the root's temporary folder, which a rebalance never touches (#737).

    **Test steps:**

    * follow a queue holding one job, in each state a move can be in
    * ask which move blocks a rebalance of the root
    * verify its label, or none
    """
    queue = Mock(spec=TaskQueue)
    queue.jobs.return_value = (Mock(spec=JobStatus, serial=1, kind=kind, state=state, label="Move to Library"),)
    queue.job.return_value = job
    host = AppMoveHost(tmp_path / "root-mappings.json")
    assert host.blocking_move(ROOT_ID) is None
    host.follow_queue(queue)

    assert host.blocking_move(ROOT_ID) == ("Move to Library" if waits else None)


@mark.parametrize(
    "state, names",
    [
        param(JobState.QUEUED, True, id="queued"),
        param(JobState.RUNNING, True, id="running"),
        param(JobState.PAUSED, True, id="paused"),
        param(JobState.WAITING, True, id="waiting"),
        param(JobState.FAILED, True, id="failed"),
        param(JobState.CANCELED, True, id="canceled"),
        param(JobState.DONE, False, id="done"),
    ],
)
@mark.parametrize("end", ["source_root", "destination_root", "staged"])
def test_a_move_names_a_root_in_every_state_short_of_done(
    tmp_path: Path, state: JobState, names: bool, end: str
) -> None:
    """A root is held by any move row of the Tasks list that names it at either end, or that has its copy staged there
    (#743), until the row is done (#717).

    **Test steps:**

    * follow a queue holding one move that names the root at one end or stages its copy there, in each state
    * ask which move names the root
    * verify its label, or none once it is done
    """
    queue = Mock(spec=TaskQueue)
    queue.jobs.return_value = (
        Mock(spec=JobStatus, serial=1, kind=RECORD_MOVE_KIND, state=state, label="Move to Library"),
    )
    move = Mock(spec=MoveRecordJob, source_root=None, destination_root=None, staged=None)
    setattr(move, end, StagedCopy("Foo_token", "token", root=ROOT_ID) if end == "staged" else ROOT_ID)
    queue.job.return_value = move
    host = AppMoveHost(tmp_path / "root-mappings.json")
    assert host.move_naming(ROOT_ID) is None
    host.follow_queue(queue)

    assert host.move_naming(ROOT_ID) == ("Move to Library" if names else None)


@mark.parametrize("state", [JobState.QUEUED, JobState.RUNNING, JobState.FAILED])
def test_a_rebalance_of_the_root_names_it_until_it_is_done(tmp_path: Path, state: JobState) -> None:
    """A bucket rebalance resolves the root's folder as it runs, so it holds the root like a move does (#717).

    **Test steps:**

    * follow a queue holding a rebalance of the root, in each state short of done, then done
    * verify its label names the root, and none once it is done
    """
    queue = Mock(spec=TaskQueue)
    status = Mock(spec=JobStatus, serial=1, kind=BUCKET_REBALANCE_KIND, state=state, label="Balance buckets")
    queue.jobs.return_value = (status,)
    queue.job.return_value = Mock(spec=RebalanceBucketsJob, root_id=ROOT_ID)
    host = AppMoveHost(tmp_path / "root-mappings.json")
    host.follow_queue(queue)

    assert host.move_naming(ROOT_ID) == "Balance buckets"
    assert host.move_naming(UUID(int=2)) is None
    status.state = JobState.DONE
    assert host.move_naming(ROOT_ID) is None


@mark.parametrize(
    "kind, job",
    [
        param(
            RECORD_MOVE_KIND,
            Mock(spec=MoveRecordJob, source_root=UUID(int=2), destination_root=UUID(int=3), staged=None),
            id="elsewhere",
        ),
        param(RECORD_MOVE_KIND, None, id="gone-meanwhile"),
        param(SAVE_RECORD_KIND, Mock(spec=TaskJob), id="no-move"),
    ],
)
def test_a_move_not_naming_the_root_does_not_name_it(tmp_path: Path, kind: str, job: TaskJob | None) -> None:
    """Moves between other roots, a row whose job has gone, and jobs that are no move hold nothing (#717).

    **Test steps:**

    * follow a queue holding one such row, in a state short of done
    * verify no move names the root
    """
    queue = Mock(spec=TaskQueue)
    queue.jobs.return_value = (Mock(spec=JobStatus, serial=1, kind=kind, state=JobState.RUNNING, label="Move"),)
    queue.job.return_value = job
    host = AppMoveHost(tmp_path / "root-mappings.json")
    host.follow_queue(queue)

    assert host.move_naming(ROOT_ID) is None


# endregion
