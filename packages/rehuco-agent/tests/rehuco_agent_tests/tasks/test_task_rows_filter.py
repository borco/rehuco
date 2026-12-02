"""Tests for TaskRowsFilter, is_pending_save and needs_a_look: the task queue narrowed to the saves that have not
landed (#497), or to the tasks that need a look (#633).

The filter's source is a plain ``QStandardItemModel`` whose rows answer a `JobStatus` on the status role -- the one
thing the filter reads off :class:`~rehuco_agent.tasks.task_queue_model.TaskQueueModel`, whose own tests prove it
answers that role.
"""

from typing import Final

from PySide6.QtGui import QStandardItem, QStandardItemModel
from pytest import mark
from pytest_mock import MockerFixture
from rehuco_agent.tasks.task_queue_model import TaskQueueModel
from rehuco_agent.tasks.task_rows_filter import TaskRowsFilter, is_pending_save, needs_a_look
from rehuco_core import SAVE_RECORD_KIND, JobState, JobStatus

from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

OTHER_KIND: Final = "checksum-verify"
"""A persistable job's kind that is not a save."""

STATUS_ROLE: Final = TaskQueueModel.Roles.STATUS


def status(label: str, state: JobState, kind: str | None = SAVE_RECORD_KIND) -> JobStatus:
    """A row of ``kind`` in ``state``.

    :param label: the job's label, which is also how a test reads the row back.
    :param state: the state the job is in.
    :param kind: the job's persistable kind, or ``None`` for one that is not written down.
    :returns: the status.
    """
    return JobStatus(serial=1, label=label, state=state, kind=kind)


def source_of(*rows: object) -> QStandardItemModel:
    """A one-column model whose rows answer ``rows`` on the status role.

    :param rows: what each row's status role answers, in order.
    :returns: the model.
    """
    model = QStandardItemModel()
    for payload in rows:
        item = QStandardItem()
        item.setData(payload, STATUS_ROLE)
        model.appendRow(item)
    return model


def shown_labels(proxy: TaskRowsFilter) -> list[str]:
    """The labels of the rows the filter lets through, top to bottom.

    :param proxy: the filter to read.
    :returns: the labels.
    """
    return [proxy.data(proxy.index(row, 0), STATUS_ROLE).label for row in range(proxy.rowCount())]


def filter_over(source: QStandardItemModel, delete_at_teardown: DeleteAtTeardown) -> TaskRowsFilter:
    """A filter over ``source``, the source parented to it so both go at teardown.

    :param source: the model to filter.
    :param delete_at_teardown: deletes the filter after the test.
    :returns: the filter, with no predicate.
    """
    proxy = delete_at_teardown(TaskRowsFilter())
    source.setParent(proxy)
    proxy.setSourceModel(source)
    return proxy


# region is_pending_save


@mark.parametrize("state", [state for state in JobState if state not in (JobState.DONE, JobState.CANCELED)])
def test_a_save_that_has_not_landed_is_pending(state: JobState) -> None:
    """Every save not yet settled is pending -- a failed one included, whose edits are still only in memory.

    **Test steps:**

    * describe a save in each state but done and canceled
    * verify each is pending
    """
    assert is_pending_save(status("save", state))


@mark.parametrize("state", [JobState.DONE, JobState.CANCELED])
def test_a_save_that_landed_or_was_dropped_is_not_pending(state: JobState) -> None:
    """A save that landed, or was dropped on purpose, has nothing left to wait for.

    **Test steps:**

    * describe a done save and a canceled one
    * verify neither is pending
    """
    assert not is_pending_save(status("save", state))


@mark.parametrize("kind", [None, OTHER_KIND])
def test_a_job_that_is_not_a_save_is_never_pending(kind: str | None) -> None:
    """Only a save can be a pending save, however unfinished another job is.

    **Test steps:**

    * describe a waiting job that is not written down, and a waiting one of another kind
    * verify neither is pending
    """
    assert not is_pending_save(status("job", JobState.WAITING, kind))


# endregion


# region needs_a_look


@mark.parametrize("state", [JobState.FAILED, JobState.DONE])
def test_a_failed_or_unclean_job_needs_a_look(state: JobState) -> None:
    """A failed job, and a done one that left something to act on (#712), need a look.

    **Test steps:**

    * describe a failed job and a done one that is not clean
    * verify each needs a look
    """
    assert needs_a_look(JobStatus(serial=1, label="job", state=state, kind=OTHER_KIND, clean=False))


@mark.parametrize("state", [JobState.QUEUED, JobState.RUNNING, JobState.PAUSED, JobState.WAITING, JobState.CANCELED])
def test_a_job_that_did_not_fail_needs_no_look(state: JobState) -> None:
    """An unfinished job, or one canceled on purpose, needs none.

    **Test steps:**

    * describe a job in each other state
    * verify none needs a look
    """
    assert not needs_a_look(JobStatus(serial=1, label="job", state=state, kind=OTHER_KIND))


def test_a_clean_done_job_needs_no_look() -> None:
    """A job that finished well is a success, however it is drawn.

    **Test steps:**

    * describe a done job whose outcome is clean
    * verify it needs no look
    """
    assert not needs_a_look(JobStatus(serial=1, label="job", state=JobState.DONE, kind=OTHER_KIND, clean=True))


@mark.parametrize("state", [JobState.FAILED, JobState.DONE])
def test_a_save_never_needs_a_look(state: JobState) -> None:
    """A failed save is a pending save, which the status bar counts already.

    **Test steps:**

    * describe a failed save and a done one that is not clean
    * verify neither needs a look
    """
    assert not needs_a_look(JobStatus(serial=1, label="save", state=state, kind=SAVE_RECORD_KIND, clean=False))


def test_the_filter_keeps_the_rows_that_need_a_look(delete_at_teardown: DeleteAtTeardown) -> None:
    """Set to the needs-a-look test, the filter keeps the failed and the unclean rows in the queue's order.

    **Test steps:**

    * build a filter over a failed job, a done clean one, a done unclean one, a running one and a failed save
    * set it to the needs-a-look test
    * verify only the failed and the unclean rows are shown
    """
    proxy = filter_over(
        source_of(
            JobStatus(serial=1, label="failed", state=JobState.FAILED, kind=OTHER_KIND),
            JobStatus(serial=2, label="done", state=JobState.DONE, kind=OTHER_KIND),
            JobStatus(serial=3, label="unclean", state=JobState.DONE, kind=OTHER_KIND, clean=False),
            JobStatus(serial=4, label="running", state=JobState.RUNNING, kind=OTHER_KIND),
            status("failed save", JobState.FAILED),
        ),
        delete_at_teardown,
    )

    proxy.set_predicate(needs_a_look)

    assert shown_labels(proxy) == ["failed", "unclean"]


# endregion


# region the filter


def test_a_new_filter_is_off_and_passes_every_row(delete_at_teardown: DeleteAtTeardown) -> None:
    """Built, the filter is off: the dock shows the whole queue until asked for less.

    **Test steps:**

    * build a filter over a done save, a waiting one and a job that is not a save
    * verify it has no predicate and lets all three through
    """
    proxy = filter_over(
        source_of(
            status("landed", JobState.DONE), status("waiting", JobState.WAITING), status("other", JobState.QUEUED, None)
        ),
        delete_at_teardown,
    )

    assert proxy.predicate is None
    assert shown_labels(proxy) == ["landed", "waiting", "other"]


def test_enabled_it_keeps_only_the_pending_saves_in_their_order(delete_at_teardown: DeleteAtTeardown) -> None:
    """On, only the saves that have not landed are left, in the queue's own order.

    **Test steps:**

    * build a filter over a mix of saves, other jobs and a row that is not a job at all, and set it to pending saves
    * verify it lets only the failed and waiting saves through, in order
    """
    proxy = filter_over(
        source_of(
            status("failed", JobState.FAILED),
            status("landed", JobState.DONE),
            status("other", JobState.WAITING, OTHER_KIND),
            "not a job",
            status("waiting", JobState.WAITING),
            status("dropped", JobState.CANCELED),
        ),
        delete_at_teardown,
    )

    proxy.set_predicate(is_pending_save)

    assert proxy.predicate is is_pending_save
    assert shown_labels(proxy) == ["failed", "waiting"]


def test_disabled_again_every_row_comes_back(delete_at_teardown: DeleteAtTeardown) -> None:
    """Turning the filter off shows the whole queue again.

    **Test steps:**

    * set a filter over a done save and a waiting one to pending saves, then clear it
    * verify it has no predicate and lets both through
    """
    proxy = filter_over(
        source_of(status("landed", JobState.DONE), status("waiting", JobState.WAITING)), delete_at_teardown
    )
    proxy.set_predicate(is_pending_save)

    proxy.set_predicate(None)

    assert proxy.predicate is None
    assert shown_labels(proxy) == ["landed", "waiting"]


def test_asking_for_the_state_it_is_in_does_not_refilter(
    delete_at_teardown: DeleteAtTeardown, mocker: MockerFixture
) -> None:
    """Setting the filter to what it already is changes nothing, so nothing is re-tested.

    **Test steps:**

    * patch a fresh filter's ``invalidate``
    * clear its predicate while it has none
    * verify it never re-filtered
    """
    proxy = filter_over(source_of(status("waiting", JobState.WAITING)), delete_at_teardown)
    invalidate = mocker.patch.object(proxy, "invalidate")

    proxy.set_predicate(None)

    invalidate.assert_not_called()


# endregion
