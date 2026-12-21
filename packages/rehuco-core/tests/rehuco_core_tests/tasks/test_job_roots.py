"""Tests for the tasks a change of a root offers a choice about: ``tasks_of_root`` over a real queue whose jobs name
roots and are never run (#772)."""

from collections.abc import Generator
from pathlib import Path
from threading import Event
from typing import Final
from uuid import UUID

from pytest import fixture
from rehuco_core import JobControl, JobRoot, JobState, RootChange, RootedTaskJob, TaskJobBase, TaskQueue, tasks_of_root

ROOT: Final = UUID(int=1)
OTHER: Final = UUID(int=2)
CACHE: Final = Path("/fake/cache/a.rehudb")
OTHER_CACHE: Final = Path("/fake/cache/b.rehudb")
TIMEOUT: Final = 5.0


class PlainJob(TaskJobBase):
    """A job that names no root, and holds the worker once it runs until released.

    :param label: the job's label.
    """

    def __init__(self, label: str) -> None:
        super().__init__()
        self.label = label
        self.entered: Final = Event()
        self.release: Final = Event()

    def run(self, control: JobControl) -> None:
        """Say it started and wait to be released."""
        del control
        self.entered.set()
        self.release.wait(TIMEOUT)


class NamingJob(PlainJob):
    """The same, naming roots.

    :param label: the job's label.
    :param roots: what it says of them.
    """

    def __init__(self, label: str, *roots: JobRoot) -> None:
        super().__init__(label)
        self.roots = roots


@fixture(name="queue")
def fixture_queue() -> Generator[TaskQueue]:
    """A real queue that starts nothing until a test lets it.

    :yields: the queue.
    """
    queue = TaskQueue()
    queue.autostart = False
    yield queue
    queue.shutdown()


def test_only_a_job_that_says_which_roots_it_names_is_one(queue: TaskQueue) -> None:
    """The protocol is a second one: a job without roots satisfies it no more than a job of today did.

    **Test steps:**

    * check a job with ``roots`` satisfies the protocol and one without does not
    * queue the one without, and verify a root has no tasks
    """
    assert isinstance(NamingJob("scan"), RootedTaskJob)
    assert not isinstance(PlainJob("plain"), RootedTaskJob)

    queue.enqueue(PlainJob("plain"))

    assert not tasks_of_root(queue, ROOT)


def test_the_tasks_of_a_root_come_in_the_queues_order_with_what_each_says(queue: TaskQueue) -> None:
    """A job about another root and one that goes on whatever is chosen are left out.

    **Test steps:**

    * queue a job of each kind about the root and one about another
    * verify the two that offer a choice, in order, each with its default
    """
    for label, root_id, change in (
        ("scan", ROOT, RootChange.CANCEL),
        ("elsewhere", OTHER, RootChange.CANCEL),
        ("removal", ROOT, RootChange.CONTINUE),
        ("balance", ROOT, RootChange.KEEP),
    ):
        queue.enqueue(NamingJob(label, JobRoot(root_id, change)))

    found = [(task.status.label, task.change) for task in tasks_of_root(queue, ROOT)]

    assert found == [("scan", RootChange.CANCEL), ("balance", RootChange.KEEP)]


def test_a_job_naming_the_root_twice_answers_with_the_name_that_offers_a_choice(queue: TaskQueue) -> None:
    """A move inside one root names it at both ends, and the end it goes to is what a removal is asked about.

    **Test steps:**

    * queue a job naming the root first as one to go on, then as one to keep
    * verify it is found, kept
    """
    queue.enqueue(NamingJob("move", JobRoot(ROOT, RootChange.CONTINUE), JobRoot(ROOT, RootChange.KEEP)))

    assert [task.change for task in tasks_of_root(queue, ROOT)] == [RootChange.KEEP]


def test_a_removal_leaves_out_the_tasks_of_another_catalog(queue: TaskQueue) -> None:
    """Two catalogs can list one root: removed from one, the other's tasks are not touched, while a job of no catalog's
    is; a change of the root itself meets them all.

    **Test steps:**

    * queue a job of each of two catalogs and one of none, all naming the root
    * verify what is found for the first catalog, and for no catalog
    """
    for label, catalog in (("here", CACHE), ("there", OTHER_CACHE), ("nobody's", None)):
        queue.enqueue(NamingJob(label, JobRoot(ROOT, RootChange.CANCEL, catalog)))

    assert [task.status.label for task in tasks_of_root(queue, ROOT, CACHE)] == ["here", "nobody's"]
    assert [task.status.label for task in tasks_of_root(queue, ROOT)] == ["here", "there", "nobody's"]


def test_a_finished_job_is_not_a_task_of_its_root(queue: TaskQueue) -> None:
    """A canceled row stays in the queue until cleared, and nothing is left to choose about it.

    **Test steps:**

    * queue a job naming the root and cancel it
    * verify the root has no tasks
    """
    serial = queue.enqueue(NamingJob("scan", JobRoot(ROOT, RootChange.CANCEL)))
    queue.cancel(serial)
    assert queue.jobs()[0].state is JobState.CANCELED

    assert not tasks_of_root(queue, ROOT)


def test_a_running_job_offers_a_choice_unless_it_said_only_until_started(queue: TaskQueue) -> None:
    """A running scan can still go; a move that runs goes on.

    **Test steps:**

    * let a job run that names one root plainly and another until started
    * verify only the first root has it as a task
    """
    job = NamingJob("both", JobRoot(ROOT, RootChange.CANCEL), JobRoot(OTHER, RootChange.KEEP, until_started=True))
    queue.enqueue(job)
    assert len(tasks_of_root(queue, OTHER)) == 1
    queue.autostart = True
    assert job.entered.wait(TIMEOUT)

    assert len(tasks_of_root(queue, ROOT)) == 1
    assert not tasks_of_root(queue, OTHER)
    job.release.set()
