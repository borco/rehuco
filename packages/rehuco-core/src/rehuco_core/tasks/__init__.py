"""The app-wide task queue: slow work, run one job at a time per chain ([[appendices.task-queue]]).

The non-GUI half of the *task queue / dock* component ([[architecture-design#components]]) -- the layer
agent and node alike run jobs on. It holds the engine and the vocabulary a job is written in, and
nothing about how a queue is drawn.

The package is split by what a reader is here for:

- :mod:`~rehuco_core.tasks.task_job` -- what a job *is*: its states, what it can be asked, the control
  it is handed while it runs, and the snapshot an observer is given.
- :mod:`~rehuco_core.tasks.task_job_base` -- the stop protocol written once, which is what most jobs
  inherit rather than implement.
- :mod:`~rehuco_core.tasks.persistable_task_job` -- what a job adds to survive a restart, and the
  record it survives as.
- :mod:`~rehuco_core.tasks.job_roots` -- what a changed or removed root means for the jobs that name it.
- :mod:`~rehuco_core.tasks.task_job_registry` -- what turns a saved kind back into a job.
- :mod:`~rehuco_core.tasks.chain_registry` -- who owns which chain names, so two kinds of job never
  share a chain by accident.
- :mod:`~rehuco_core.tasks.task_queue_listener` -- the observation seam a dock or a status page
  implements.
- :mod:`~rehuco_core.tasks.transfer_pace` -- how fast a step goes and how long is left of it.
- :mod:`~rehuco_core.tasks.task_queue` -- :class:`~rehuco_core.tasks.TaskQueue` itself, and its worker
  thread.

Nothing here imports Qt, and nothing here knows what any job does
([[appendices.task-queue#home]]).
"""

# pylint: disable=duplicate-code
# rehuco_core re-exports every name below, so its __all__ repeats this one.

from .chain_registry import DEFAULT_CHAIN_REGISTRY, ChainFamily, ChainRegistry
from .job_roots import JobRoot, RootChange, RootedTaskJob, RootTask, tasks_of_root
from .persistable_task_job import PersistableTaskJob, TaskQueueItem
from .task_job import (
    DISK_CHAIN,
    FINISHED_JOB_STATES,
    LIBRARY_CHAIN,
    PRIORITY_BACKGROUND,
    PRIORITY_DEFAULT,
    PRIORITY_IDLE,
    PRIORITY_LOW,
    PRIORITY_URGENT,
    PROGRESS_UNIT_BYTES,
    PROGRESS_UNIT_IMAGES,
    PROGRESS_UNIT_RESOURCES,
    AbandonableTaskJob,
    JobCanceled,
    JobControl,
    JobFailed,
    JobOutcome,
    JobPaused,
    JobScope,
    JobState,
    JobStatus,
    JobWaiting,
    LeavingTaskJob,
    PartialOutputJob,
    ReleasableTaskJob,
    ReportingTaskJob,
    StopRequest,
    TaskJob,
)
from .task_job_base import TaskJobBase
from .task_job_registry import DEFAULT_TASK_JOB_REGISTRY, TaskJobRegistry
from .task_queue import (
    DEFAULT_SHUTDOWN_TIMEOUT,
    MOVABLE_JOB_STATES,
    RESTORED_UNFINISHED_STATES,
    TaskQueue,
)
from .task_queue_listener import PersistingTaskQueueListener, TaskQueueListener
from .transfer_pace import PACE_SAMPLE_SECONDS, PACE_SMOOTHING_SECONDS, TransferPace

__all__ = [
    "AbandonableTaskJob",
    "LeavingTaskJob",
    "ChainFamily",
    "ChainRegistry",
    "DEFAULT_CHAIN_REGISTRY",
    "DEFAULT_SHUTDOWN_TIMEOUT",
    "DEFAULT_TASK_JOB_REGISTRY",
    "DISK_CHAIN",
    "FINISHED_JOB_STATES",
    "JobCanceled",
    "JobControl",
    "JobFailed",
    "JobOutcome",
    "JobPaused",
    "JobRoot",
    "JobScope",
    "JobState",
    "JobStatus",
    "JobWaiting",
    "LIBRARY_CHAIN",
    "MOVABLE_JOB_STATES",
    "PACE_SAMPLE_SECONDS",
    "PACE_SMOOTHING_SECONDS",
    "PRIORITY_BACKGROUND",
    "PRIORITY_DEFAULT",
    "PRIORITY_IDLE",
    "PRIORITY_LOW",
    "PRIORITY_URGENT",
    "PROGRESS_UNIT_BYTES",
    "PROGRESS_UNIT_IMAGES",
    "PROGRESS_UNIT_RESOURCES",
    "PartialOutputJob",
    "PersistableTaskJob",
    "PersistingTaskQueueListener",
    "RESTORED_UNFINISHED_STATES",
    "ReleasableTaskJob",
    "ReportingTaskJob",
    "RootChange",
    "RootTask",
    "RootedTaskJob",
    "StopRequest",
    "TaskJob",
    "TaskJobBase",
    "TaskJobRegistry",
    "TaskQueue",
    "TaskQueueItem",
    "TaskQueueListener",
    "TransferPace",
    "tasks_of_root",
]
