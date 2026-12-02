"""Tests for the host the app lends a record's move (#339): its roots read from this machine's mappings, its saves
and moves read off the queue, and its settings as they are now.
"""

import json
import logging
from pathlib import Path, PurePosixPath
from typing import Any, Final
from unittest.mock import Mock
from uuid import UUID

from pytest import LogCaptureFixture, mark, param
from pytest_mock import MockerFixture
from rehuco_agent.documents.app_move_host import AppMoveHost
from rehuco_agent.settings.location_replacements_settings import LocationReplacementsSettings
from rehuco_agent.settings.move_settings import MoveSettings
from rehuco_core import (
    RECORD_MOVE_KIND,
    SAVE_RECORD_KIND,
    BucketChain,
    JobState,
    JobStatus,
    MovePhase,
    MoveRecordJob,
    ReplacementRule,
    TaskJob,
    TaskQueue,
)
from rehuco_core.root_mappings import FORMAT_VERSION, FORMAT_VERSION_KEY, PATH_KEY, ROOTS_KEY, STORAGE_KEY

ROOT_ID: Final = UUID("00000000-0000-0000-0000-000000000001")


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
    there, and for one out of the root about to remove its original (#681).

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


# endregion
