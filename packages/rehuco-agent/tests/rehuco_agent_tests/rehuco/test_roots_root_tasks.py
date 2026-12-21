"""Tests for the tasks of a root that is removed or pointed at another folder (#772): asked about by the Roots view's
two edits, and taken off the queue before the change's own jobs go on it.

The queue is real and held by a gate, so everything behind it waits; the panel runs over the mock catalog of
``test_catalog_docks``.
"""

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from threading import Event
from typing import Any, Final, override
from unittest.mock import MagicMock, Mock
from uuid import UUID

from PySide6.QtWidgets import QMessageBox
from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco.catalog_jobs import CatalogJobs, RootClears, RootTaskAnswer
from rehuco_agent.rehuco.root_tasks_dialog import RootTasksDialog
from rehuco_core import (
    CatalogRoot,
    JobControl,
    JobRoot,
    RehucoRoot,
    RootChange,
    RootTask,
    ScanCatalogRootJob,
    StopRequest,
    SweepChecksumsJob,
    TaskJobBase,
    TaskQueue,
)

from .test_catalog_docks import (  # noqa: F401  # pylint: disable=unused-import
    REHUCO_PATH,
    ROOT_IDS,
    TUTORIALS,
    CatalogDocks,
    GateJob,
    fixture_cache,
    fixture_cached_rows,
    fixture_catalog,
    fixture_dock,
    fixture_held,
    fixture_machine,
    fixture_no_open_scan,
    fixture_on_disk,
    fixture_queue,
    fixture_saves,
    fixture_served,
    select_root,
    shown_labels,
    wait_for_jobs,
)
from .test_roots_root_place import (  # noqa: F401  # pylint: disable=unused-import
    NEW_FOLDER,
    TUTORIALS_FILE,
    editing,
    fixture_held_dock,
    fixture_holds,
    place_editor,
    point_at,
)
from .test_roots_unreadable_root import fixture_gone_dock  # noqa: F401  # pylint: disable=unused-import

TUTORIALS_ID: Final = UUID(ROOT_IDS[0])
PACKS_ID: Final = UUID(ROOT_IDS[1])
OTHER_CACHE: Final = Path("/fake/another/catalog.rehudb")
TIMEOUT: Final = 10.0


class RootedJob(TaskJobBase):
    """A job naming a root, which runs until it is released or stopped, and hears when it is given up on.

    :ivar past_cancel: whether it is past the point of taking a cancel.

    :param label: the job's label.
    :param root: what it says of the root.
    """

    def __init__(self, label: str, root: JobRoot) -> None:
        super().__init__()
        self.label = label
        self.roots = (root,)
        self.entered: Final = Event()
        self.release: Final = Event()
        self.abandoned: Final = Event()
        self.past_cancel = False
        self.now_cancelable: Callable[[], None] = lambda: None
        """Tells the queue to read the job again, once it runs."""

    @property
    @override
    def cancelable(self) -> bool:
        """Whether it takes a cancel."""
        return not self.past_cancel

    def run(self, control: JobControl) -> None:
        """Say it started, wait to be released, and stop if asked."""
        self.now_cancelable = control.changed
        self.entered.set()
        self.release.wait(TIMEOUT)
        self.checkpoint()

    @override
    def pause(self) -> None:
        """Stop waiting too, so the queue's shutdown is not held up."""
        super().pause()
        self.release.set()

    @override
    def cancel(self) -> bool:
        """Stop waiting too, once the cancel is taken."""
        taken = super().cancel()
        if taken:
            self.release.set()
        return taken

    def abandon(self) -> None:
        """Say it was given up on while it did not run."""
        self.abandoned.set()


def rooted(change: RootChange, label: str = "", *, catalog: Path | None = None) -> RootedJob:
    """A job naming the first root.

    :param change: what it says of a change of it.
    :param label: its label; what it says when empty.
    :param catalog: the cache of the catalog it works for, if any.
    :returns: the job.
    """
    return RootedJob(label or change.value, JobRoot(TUTORIALS_ID, change, catalog))


def labels(queue: TaskQueue) -> list[str]:
    """The labels of the rows behind the gate.

    :param queue: the queue.
    :returns: them, in order.
    """
    return [status.label for status in queue.jobs() if status.label != "gate"]


@fixture(name="open_dock")
def fixture_open_dock(held_dock: CatalogDocks, served: Any, saves: MagicMock, held: GateJob) -> CatalogDocks:
    """The docks with the served catalog open and the queue held.

    :param held_dock: the docks.
    :param served: the served document.
    :param saves: captures the writes.
    :param held: the gate holding the queue.
    :returns: the docks.
    """
    del served, saves, held
    assert held_dock.catalog.open_rehuco(REHUCO_PATH)
    return held_dock


def answer_removal(
    mocker: MockerFixture, dock: CatalogDocks, answer: Callable[[Sequence[RootTask]], RootTaskAnswer | None]
) -> tuple[Mock, Mock]:
    """Answer the removal's questions.

    :param mocker: pytest-mock fixture.
    :param dock: the docks.
    :param answer: what to say of the tasks listed.
    :returns: the mocks of the question with tasks and of the one without.
    """
    choose = mocker.patch.object(dock.roots, "choose_root_tasks", side_effect=lambda _question, tasks: answer(tasks))
    return choose, mocker.patch.object(dock.roots, "confirm_remove_root", return_value=True)


def remove_tutorials(dock: CatalogDocks) -> None:
    """Select the first root and trigger Remove Root.

    :param dock: the docks.
    """
    select_root(dock, 0)
    dock.roots.remove_root_action.trigger()


def as_said(_tasks: Sequence[RootTask]) -> RootTaskAnswer:
    """The answer of a user who changed no tick."""
    return RootTaskAnswer()


# region A change of location
# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def test_the_waiting_scan_of_the_old_folder_does_not_outlive_a_change_of_location(
    qtbot: QtBot, mocker: MockerFixture, open_dock: CatalogDocks, queue: TaskQueue, held: GateJob, cache: MagicMock
) -> None:
    """The issue's own case: left waiting, the scan of the old folder would run after the clear and fill the root
    with the old folder's rows.

    **Test steps:**

    * queue a scan of the first root and point the root at another folder
    * verify only the clear and the new folder's scan are left, and that the old folder is never scanned
    """
    scans = mocker.patch("rehuco_core.rehudb_jobs.CatalogRootScan")
    open_dock.catalog.scan_root(TUTORIALS_ID)
    old = queue.jobs()[-1].serial
    point_at(mocker, open_dock, NEW_FOLDER)

    editing(open_dock, 0).location_button.click()

    assert [label.split(" ")[0] for label in labels(queue)] == ["Clear", "Scan"]
    assert old not in [status.serial for status in queue.jobs()]
    held.let_finish()
    wait_for_jobs(qtbot, queue)
    cache.clear_root.assert_called_once_with(TUTORIALS_ID)
    assert [call.args[0] for call in scans.call_args_list] == [NEW_FOLDER]


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def test_the_clear_of_an_earlier_change_goes_and_the_root_is_shown_after_the_last(
    qtbot: QtBot, mocker: MockerFixture, open_dock: CatalogDocks, queue: TaskQueue, held: GateJob, catalog: Mock
) -> None:
    """A clear taken off the queue counts as over, so the root does not stay hidden for good.

    **Test steps:**

    * point the root at one folder and then at another
    * verify one clear and one scan are left; release the queue, and verify the root is no longer hidden
    """
    for folder in (NEW_FOLDER, NEW_FOLDER.parent / "relocated-again"):
        point_at(mocker, open_dock, folder)
        editing(open_dock, 0).location_button.click()
    assert [label.split(" ")[0] for label in labels(queue)] == ["Clear", "Scan"]

    held.let_finish()
    wait_for_jobs(qtbot, queue)
    clearing = open_dock.catalog._RootCatalog__clearing  # type: ignore[attr-defined]  # pylint: disable=protected-access
    qtbot.waitUntil(lambda: not list(clearing), timeout=10_000)

    catalog.hide.reset_mock()
    open_dock.catalog.commit_roots()
    catalog.hide.assert_not_called()


def test_a_change_of_location_refused_at_the_question_changes_nothing(
    mocker: MockerFixture, open_dock: CatalogDocks, queue: TaskQueue, on_disk: dict[Path, str]
) -> None:
    """Cancel keeps the root where it is and every task on the queue.

    **Test steps:**

    * queue a scan and a balance of the root, choose a folder and refuse
    * verify the question named the root, the folder and both tasks, and nothing changed
    """
    before = on_disk.get(TUTORIALS_FILE)
    for change in (RootChange.CANCEL, RootChange.KEEP):
        queue.enqueue(rooted(change))
    _ask, confirm = point_at(mocker, open_dock, NEW_FOLDER)
    choose = mocker.patch.object(place_editor(open_dock), "choose_tasks", return_value=None)

    editing(open_dock, 0).location_button.click()

    root, folder, cached, tasks = choose.call_args.args
    assert (root.root_id, folder, cached) == (TUTORIALS_ID, NEW_FOLDER, 0)
    assert [task.status.label for task in tasks] == ["cancel", "keep"]
    confirm.assert_not_called()
    assert labels(queue) == ["cancel", "keep"]
    assert open_dock.catalog.root_paths()[TUTORIALS_ID] == TUTORIALS
    assert on_disk.get(TUTORIALS_FILE) == before


def test_a_change_of_location_that_was_not_saved_drops_no_task(
    mocker: MockerFixture, open_dock: CatalogDocks, queue: TaskQueue
) -> None:
    """The root is where it was, so its tasks are right as they are.

    **Test steps:**

    * queue a scan, make the root file's write fail, and point the root elsewhere
    * verify the warning was shown and the scan still waits, alone
    """
    queue.enqueue(rooted(RootChange.CANCEL))
    warning = mocker.patch("rehuco_agent.rehuco.root_place_editor.QMessageBox.warning")
    mocker.patch("rehuco_core.rehuroot_file.atomic_write_text", side_effect=PermissionError("read-only folder"))
    point_at(mocker, open_dock, NEW_FOLDER)

    editing(open_dock, 0).location_button.click()

    warning.assert_called_once()
    assert labels(queue) == ["cancel"]


def test_a_change_of_location_meets_the_tasks_of_every_catalog(
    mocker: MockerFixture, open_dock: CatalogDocks, queue: TaskQueue
) -> None:
    """The folder changes for every catalog listing the root, so another's scan of the old one goes too; a removal is
    this catalog's alone.

    **Test steps:**

    * queue another catalog's scan of the root
    * verify a removal would not list it, and a change of location takes it off
    """
    queue.enqueue(rooted(RootChange.CANCEL, "theirs", catalog=OTHER_CACHE))
    root = open_dock.catalog.mapped_roots()[0]
    assert not open_dock.catalog.tasks_of_root(root, removal=True)
    point_at(mocker, open_dock, NEW_FOLDER)

    editing(open_dock, 0).location_button.click()

    assert "theirs" not in labels(queue)


def test_the_question_of_a_change_with_tasks_says_what_the_plain_one_does(
    mocker: MockerFixture, open_dock: CatalogDocks
) -> None:
    """The dialog asks the same question, and its button says what it does.

    **Test steps:**

    * ask both questions of one change, their boxes replaced
    * verify they say the same, and the dialog's title and button
    """
    editor = place_editor(open_dock)
    root = open_dock.catalog.mapped_roots()[0]
    box = mocker.patch(
        "rehuco_agent.rehuco.root_place_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.No
    )
    choose = mocker.patch.object(RootTasksDialog, "choose", return_value=None)

    assert not editor.confirm_location(root, NEW_FOLDER, 3)
    assert editor.choose_tasks(root, NEW_FOLDER, 3, ()) is None

    title, question, accept, tasks, _owner = choose.call_args.args
    assert (title, accept, tasks) == ("Change Location", "Change", ())
    assert question == box.call_args.args[2]
    assert str(NEW_FOLDER) in question
    assert "3 cached entries are" in question


# endregion


# region A removal
def test_a_removal_lists_the_roots_tasks_and_follows_the_ticks(
    mocker: MockerFixture, open_dock: CatalogDocks, queue: TaskQueue
) -> None:
    """The chosen tasks go before the removal of the root's rows is queued; another root's are not mentioned.

    **Test steps:**

    * queue two scans, two moves, one that goes on and one of another root, and remove the first root keeping one of
      each two
    * verify what was listed, what is left, that the removal comes last, and that the move that went was given up on
    """
    jobs = [
        rooted(RootChange.CANCEL, "scan"),
        rooted(RootChange.CANCEL, "sweep"),
        rooted(RootChange.KEEP, "move"),
        rooted(RootChange.KEEP, "copy"),
        rooted(RootChange.CONTINUE, "started"),
        RootedJob("packs", JobRoot(PACKS_ID, RootChange.CANCEL)),
    ]
    serials = {job.label: queue.enqueue(job) for job in jobs}
    choose, confirm = answer_removal(
        mocker,
        open_dock,
        lambda _tasks: RootTaskAnswer(
            kept=[serials["sweep"], serials["copy"]], dropped=[serials["scan"], serials["move"]]
        ),
    )

    remove_tutorials(open_dock)

    question, tasks = choose.call_args.args
    assert "tutorials" in question
    assert [task.status.label for task in tasks] == ["scan", "sweep", "move", "copy"]
    confirm.assert_not_called()
    assert labels(queue) == ["sweep", "copy", "started", "packs", "Remove root - tutorials"]
    assert jobs[2].abandoned.is_set()
    assert not jobs[3].abandoned.is_set()
    assert shown_labels(open_dock) == ["packs"]


def test_a_removal_refused_at_the_question_changes_nothing(
    mocker: MockerFixture, open_dock: CatalogDocks, queue: TaskQueue, saves: MagicMock
) -> None:
    """Cancel keeps the root and its tasks.

    **Test steps:**

    * queue a scan of the root, remove the root and refuse
    * verify nothing was written, both roots are listed and the scan waits
    """
    queue.enqueue(rooted(RootChange.CANCEL))
    answer_removal(mocker, open_dock, lambda _tasks: None)
    saves.reset_mock()

    remove_tutorials(open_dock)

    saves.assert_not_called()
    assert shown_labels(open_dock) == ["tutorials", "packs"]
    assert labels(queue) == ["cancel"]


def test_a_root_without_tasks_is_asked_about_as_before(
    mocker: MockerFixture, open_dock: CatalogDocks, queue: TaskQueue
) -> None:
    """The dialog is only for tasks; without any, the plain question is asked.

    **Test steps:**

    * queue a job of another root and remove the first
    * verify the plain question alone was asked
    """
    queue.enqueue(RootedJob("packs", JobRoot(PACKS_ID, RootChange.CANCEL)))
    choose, confirm = answer_removal(mocker, open_dock, as_said)

    remove_tutorials(open_dock)

    choose.assert_not_called()
    confirm.assert_called_once()
    assert labels(queue) == ["packs", "Remove root - tutorials"]


def test_a_removal_that_was_not_saved_drops_no_task(
    mocker: MockerFixture, open_dock: CatalogDocks, queue: TaskQueue, saves: MagicMock
) -> None:
    """The root is still the catalog's.

    **Test steps:**

    * queue a scan, make the catalog's write fail and remove the root
    * verify the scan still waits, alone
    """
    queue.enqueue(rooted(RootChange.CANCEL))
    answer_removal(mocker, open_dock, as_said)
    mocker.patch.object(open_dock.roots, "_RootsPanel__warn_unsaved")
    saves.side_effect = PermissionError("read-only folder")

    remove_tutorials(open_dock)

    assert labels(queue) == ["cancel"]


def test_the_queue_is_read_again_once_the_question_is_answered(
    mocker: MockerFixture, open_dock: CatalogDocks, queue: TaskQueue
) -> None:
    """The app runs on under the dialog: a task that finished stays as it is, and one queued since gets what it says.

    **Test steps:**

    * queue a scan, and remove the root; while asked, cancel that scan from elsewhere and queue a scan and a balance
    * verify the canceled row is still there, the new scan went and the new balance stays
    """
    first = queue.enqueue(rooted(RootChange.CANCEL, "first"))

    def meanwhile(_tasks: Sequence[RootTask]) -> RootTaskAnswer:
        queue.cancel(first)
        queue.enqueue(rooted(RootChange.CANCEL, "late scan"))
        queue.enqueue(rooted(RootChange.KEEP, "late balance"))
        return RootTaskAnswer(dropped=[first])

    answer_removal(mocker, open_dock, meanwhile)

    remove_tutorials(open_dock)

    assert labels(queue) == ["first", "late balance", "Remove root - tutorials"]


def test_a_removals_dialog_reads_remove(mocker: MockerFixture, open_dock: CatalogDocks) -> None:
    """The button says what it does.

    **Test steps:**

    * ask the real question with the dialog replaced
    * verify its title and button
    """
    choose = mocker.patch.object(RootTasksDialog, "choose", return_value=None)

    assert open_dock.roots.choose_root_tasks("Remove it?", ()) is None

    choose.assert_called_once_with("Remove Root", "Remove it?", "Remove", (), open_dock.roots)


@mark.usefixtures("held")
def test_a_root_whose_file_went_missing_still_has_its_tasks(
    gone_dock: CatalogDocks, queue: TaskQueue, catalog: Mock
) -> None:
    """Its identity is read from the cache's row of its file; a root the cache never held has no tasks.

    **Test steps:**

    * queue a scan of a root, and verify the unreadable root has no tasks while the cache holds no row of it
    * make the cache answer that root for the missing file, and verify the scan is found
    """
    assert gone_dock.catalog.file is not None
    # astroid reads a root as a signal
    # pylint: disable=no-member
    lost: RehucoRoot = gone_dock.catalog.file.roots[2]
    assert not lost.readable
    serial = queue.enqueue(rooted(RootChange.CANCEL))
    assert not gone_dock.catalog.tasks_of_root(lost, removal=True)

    held_row = CatalogRoot(TUTORIALS_ID, "gone", TUTORIALS, 0, False, True, 1.0, lost.file)
    catalog.root_read_from.side_effect = lambda _file: held_row

    assert [task.status.serial for task in gone_dock.catalog.tasks_of_root(lost, removal=True)] == [serial]


# endregion


# region The tasks themselves
@mark.parametrize("kind", [param("scan"), param("sweep")])
def test_a_job_from_before_a_restart_is_found_by_its_root(open_dock: CatalogDocks, queue: TaskQueue, kind: str) -> None:
    """The root's identity comes back with the job, whatever its label or folder say.

    **Test steps:**

    * restore a scan, or a sweep, of the root from its saved state and queue it
    * verify the root lists it
    """
    restored: ScanCatalogRootJob | SweepChecksumsJob
    if kind == "scan":
        saved = ScanCatalogRootJob(OTHER_CACHE, TUTORIALS_ID, TUTORIALS, root_label="x").capture_state()
        restored = ScanCatalogRootJob()
    else:
        saved = SweepChecksumsJob(TUTORIALS, root_id=TUTORIALS_ID).capture_state()
        restored = SweepChecksumsJob()
    restored.restore_state(json.loads(json.dumps(saved)))
    serial = queue.enqueue(restored)

    tasks = open_dock.catalog.tasks_of_root(open_dock.catalog.mapped_roots()[0], removal=False)

    assert [task.status.serial for task in tasks] == [serial]


def test_a_running_task_that_goes_is_stopped_and_one_past_a_cancel_goes_on(qtbot: QtBot, queue: TaskQueue) -> None:
    """A running scan stops at its next look, its row gone at once; a job no cancel can take back keeps its row.

    **Test steps:**

    * let a job of the root run that takes no cancel, drop the root's tasks, and verify its row stays
    * make it take one, drop them again, and verify the row is gone and the job was asked to stop
    """
    jobs = CatalogJobs(queue)
    job = rooted(RootChange.CANCEL)
    job.past_cancel = True
    serial = queue.enqueue(job)
    assert job.entered.wait(TIMEOUT)

    jobs.drop_root_tasks(TUTORIALS_ID, RootTaskAnswer(dropped=[serial]))
    assert labels(queue) == ["cancel"]

    job.past_cancel = False
    job.now_cancelable()
    qtbot.waitUntil(lambda: queue.jobs()[0].cancelable, timeout=10_000)
    jobs.drop_root_tasks(TUTORIALS_ID, RootTaskAnswer(dropped=[serial]))

    assert queue.jobs() == ()
    assert job.stop_requested is StopRequest.CANCEL
    job.release.set()
    jobs.detach()


def test_a_move_that_started_under_the_question_goes_on(queue: TaskQueue) -> None:
    """Chosen to go while it waited, it copies by the time the answer comes, and a started move is never taken off.

    **Test steps:**

    * let a job run that offers a choice only until it starts, and drop it as chosen while it waited
    * verify its row stays and nothing asked it to stop
    """
    jobs = CatalogJobs(queue)
    job = RootedJob("move", JobRoot(TUTORIALS_ID, RootChange.KEEP, until_started=True))
    serial = queue.enqueue(job)
    assert job.entered.wait(TIMEOUT)

    jobs.drop_root_tasks(TUTORIALS_ID, RootTaskAnswer(dropped=[serial]))

    assert labels(queue) == ["move"]
    assert job.stop_requested is None
    job.release.set()
    jobs.detach()


def test_clears_are_counted_until_the_last_ended() -> None:
    """A root is being cleared while any of its clears is left; an end nobody counted is none's.

    **Test steps:**

    * count two clears of one root, end them one by one, and end one more
    * count one and forget them all
    """
    clears = RootClears()
    clears.began(TUTORIALS_ID)
    clears.began(TUTORIALS_ID)
    clears.ended(TUTORIALS_ID)
    assert list(clears) == [TUTORIALS_ID]
    clears.ended(TUTORIALS_ID)
    clears.ended(TUTORIALS_ID)
    assert not list(clears)

    clears.began(TUTORIALS_ID)
    clears.forget()
    assert not list(clears)


# endregion
