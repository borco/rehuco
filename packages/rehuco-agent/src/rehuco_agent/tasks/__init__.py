"""The agent's half of the task queue: where the queue is kept between runs, and the dock that shows it
(#202).

The engine is `rehuco-core`'s and opens nothing ([[appendices.task-queue#home]]); this is the surface
that owns the file, decides when it is written, and hands what it read back to the engine
([[appendices.task-queue#lifetime]]) -- plus the pure view over it ([[appendices.task-queue#observation]]).

It is also where a job's progress is *rendered*: core declares what a run counts and this side decides
how that reads ([[appendices.task-queue#dock]], #248).
"""

from .already_queued import AlreadyQueued
from .needs_a_look_indicator import NeedsALookIndicator
from .pending_saves_indicator import PendingSavesIndicator
from .quit_countdown import QuitCountdown
from .quit_job import QuitJob
from .quit_question import QuitChoice, QuitQuestion
from .quit_scheduler import QuitScheduler
from .task_info_delegate import TaskInfoDelegate
from .task_progress_renderers import PROGRESS_RENDERERS, progress_text, step_text
from .task_queue_model import TaskQueueModel, state_text
from .task_queue_status_indicator import TaskQueueStatusIndicator
from .task_queue_store import TASK_QUEUE_FILENAME, TaskQueueStore, task_queue_path
from .task_queue_widget import SHOW_TASK_TEXT, TASK_STATE_COLORS, TaskQueueWidget
from .task_row_delegate import status_key
from .task_rows_filter import RowPredicate, TaskRowsFilter, is_pending_save, needs_a_look
from .task_state_delegate import TaskStateDelegate
from .task_status_icons import PENDING_STOP_ICONS, STATE_ICONS, status_icon

__all__ = [
    "AlreadyQueued",
    "PENDING_STOP_ICONS",
    "PROGRESS_RENDERERS",
    "STATE_ICONS",
    "SHOW_TASK_TEXT",
    "TASK_QUEUE_FILENAME",
    "TASK_STATE_COLORS",
    "NeedsALookIndicator",
    "PendingSavesIndicator",
    "QuitChoice",
    "QuitCountdown",
    "QuitJob",
    "QuitQuestion",
    "QuitScheduler",
    "TaskInfoDelegate",
    "TaskStateDelegate",
    "TaskQueueModel",
    "TaskQueueStatusIndicator",
    "TaskQueueStore",
    "RowPredicate",
    "TaskQueueWidget",
    "TaskRowsFilter",
    "is_pending_save",
    "needs_a_look",
    "progress_text",
    "state_text",
    "status_icon",
    "status_key",
    "step_text",
    "task_queue_path",
]
