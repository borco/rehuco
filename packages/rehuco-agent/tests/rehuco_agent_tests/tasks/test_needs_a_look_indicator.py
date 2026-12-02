"""Tests for NeedsALookIndicator: the status bar's count of the tasks that failed or finished not clean (#633).

The model it follows is a ``Mock(spec=TaskQueueModel)``, as :class:`~rehuco_agent.tasks.PendingSavesIndicator`'s tests
hold theirs: what it reads off it is a row count, ``status_at`` and the slot it connected to ``snapshot_taken``.
"""

from collections.abc import Callable
from typing import cast
from unittest.mock import Mock

from PySide6.QtWidgets import QWidget
from pytest import fixture
from pytestqt.qtbot import QtBot
from rehuco_agent.tasks.needs_a_look_indicator import NeedsALookIndicator
from rehuco_agent.tasks.task_queue_model import TaskQueueModel
from rehuco_core import SAVE_RECORD_KIND, JobState, JobStatus


def job(state: JobState, *, clean: bool = True, kind: str | None = None) -> JobStatus:
    """A job in ``state``.

    :param state: the state the job is in.
    :param clean: whether its outcome left nothing to act on.
    :param kind: the job's persistable kind.
    :returns: the status.
    """
    return JobStatus(serial=1, label="job", state=state, kind=kind, clean=clean)


def hold(model: Mock, *rows: JobStatus) -> None:
    """Make ``model`` answer ``rows`` as its rows.

    :param model: the mocked model.
    :param rows: the statuses it holds, in order.
    """
    model.rowCount.return_value = len(rows)
    model.status_at.side_effect = list(rows).__getitem__


def model_holding(*rows: JobStatus) -> Mock:
    """A mocked model holding ``rows``.

    :param rows: the statuses it holds, in order.
    :returns: the model.
    """
    model = Mock(spec=TaskQueueModel)
    hold(model, *rows)
    return model


@fixture
def host(qtbot: QtBot) -> QWidget:
    """A parent for the indicator that is never shown -- so showing the indicator opens no window.

    :param qtbot: registers it for teardown.
    :returns: the parent.
    """
    built = QWidget()
    qtbot.addWidget(built)
    return built


def indicator_over(model: Mock, host: QWidget) -> NeedsALookIndicator:
    """An indicator following ``model``, inside ``host``.

    :param model: the mocked model.
    :param host: the indicator's parent.
    :returns: the indicator.
    """
    return NeedsALookIndicator(cast(TaskQueueModel, model), host)


def resnapshot_of(model: Mock) -> Callable[[], None]:
    """The slot the indicator connected to the model's ``snapshot_taken``, to call as a re-snapshot would.

    :param model: the mocked model.
    :returns: the connected slot.
    """
    (slot,) = model.snapshot_taken.connect.call_args.args
    return slot


def test_it_is_hidden_when_nothing_needs_a_look(host: QWidget) -> None:
    """A clean run, an unfinished one, a canceled one and a failed save are nothing for it to report.

    **Test steps:**

    * build an indicator over a clean done job, a running one, a canceled one and a failed save
    * verify it is hidden
    """
    model = model_holding(
        job(JobState.DONE),
        job(JobState.RUNNING),
        job(JobState.CANCELED),
        job(JobState.FAILED, kind=SAVE_RECORD_KIND),
    )

    assert indicator_over(model, host).isHidden()


def test_one_task_is_counted_in_the_singular(host: QWidget) -> None:
    """One failed task shows, and says so in the singular.

    **Test steps:**

    * build an indicator over a failed job beside a done one
    * verify it is shown and reads *1 task needs a look*
    """
    built = indicator_over(model_holding(job(JobState.FAILED), job(JobState.DONE)), host)

    assert not built.isHidden()
    assert built.text() == "1 task needs a look"


def test_a_failed_and_an_unclean_task_are_counted_in_the_plural(host: QWidget) -> None:
    """A failed task and a done one that left something to act on both count.

    **Test steps:**

    * build an indicator over a failed job and a done one that is not clean
    * verify it reads *2 tasks need a look*
    """
    built = indicator_over(model_holding(job(JobState.FAILED), job(JobState.DONE, clean=False)), host)

    assert built.text() == "2 tasks need a look"


def test_it_follows_each_re_snapshot(host: QWidget) -> None:
    """The count is taken again on every snapshot: it appears, changes, and hides as rows fail and are cleared.

    **Test steps:**

    * build an indicator over a model holding nothing
    * re-snapshot holding two failed jobs, then one, then none
    * verify it shows *2*, then *1*, then hides
    """
    model = model_holding()
    built = indicator_over(model, host)
    resnapshot = resnapshot_of(model)
    assert built.isHidden()

    hold(model, job(JobState.FAILED), job(JobState.FAILED))
    resnapshot()
    assert not built.isHidden()
    assert built.text() == "2 tasks need a look"

    hold(model, job(JobState.FAILED))
    resnapshot()
    assert built.text() == "1 task needs a look"

    hold(model)
    resnapshot()
    assert built.isHidden()


def test_clicking_it_says_so(host: QWidget, qtbot: QtBot) -> None:
    """A click is only announced: what it opens is the caller's to wire.

    **Test steps:**

    * build an indicator over a failed job
    * click it
    * verify ``clicked`` was emitted
    """
    built = indicator_over(model_holding(job(JobState.FAILED)), host)

    with qtbot.waitSignal(built.clicked, timeout=1000):
        built.click()
