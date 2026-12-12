"""Tests for the step a move writes down before it takes it (#736): how it is saved, where a record lands, and how
the disk says whether the step was taken."""

from pathlib import Path
from typing import Any

from borco_core import Presence
from pytest import mark, param, raises
from rehuco_core import MoveCleanup, MoveStep, PendingStep

RECORD = Path("/a/Old/Intro/info.rehu")
"""A folder record's ``.rehu`` where it was."""

DESTINATION = Path("/b/Smith")
"""The folder its own entry lands in."""

LANDED = DESTINATION / "Intro [2024]" / "info.rehu"
"""Its ``.rehu`` once it moved."""

CLEANUP = MoveCleanup(("/a/Old/Intro/content.zip",), ("/a/Old/Intro",), "/a/Old", "/a")
"""What a detached original leaves."""


# region being written down


@mark.parametrize("step", [PendingStep(MoveStep.RENAME), PendingStep(MoveStep.DETACH, CLEANUP)])
def test_a_pending_step_comes_back_as_it_was_written(step: PendingStep) -> None:
    """A step read back from its own state is the same step; no state is no step.

    **Test steps:**

    * write a rename and a detach down, and read each back
    * check each comes back equal, and that ``None`` reads as no step
    """
    assert PendingStep.from_state(step.to_state()) == step
    assert PendingStep.from_state(None) is None


@mark.parametrize(
    "state",
    [
        param("detach", id="not an object"),
        param({"step": "split"}, id="not a step a move takes"),
        param({"step": "detach", "cleanup": None}, id="a detach with nothing to clean up"),
        param({"step": "rename", "cleanup": CLEANUP.to_state()}, id="a rename with a cleanup"),
    ],
)
def test_a_pending_step_that_is_not_one_is_refused(state: Any) -> None:
    """A saved step that no move could have written is refused, rather than read as some step.

    **Test steps:**

    * read back each shape a move never writes
    * check each is refused
    """
    with raises(ValueError, match="pending step"):
        PendingStep.from_state(state)


# endregion

# region what the disk says


def test_a_record_lands_in_its_new_folder_or_under_its_new_name() -> None:
    """A folder record's ``.rehu`` keeps its name inside the new folder; a file record's takes the new name.

    **Test steps:**

    * ask where a folder record and a file record land
    * check each
    """
    assert PendingStep.landing(RECORD, DESTINATION, "Intro [2024]") == LANDED
    assert PendingStep.landing(Path("/a/Old/foo.rehu"), DESTINATION, "bar") == DESTINATION / "bar.rehu"


@mark.parametrize(
    ("here", "there", "taken"),
    [
        param(Presence.PRESENT, Presence.PRESENT, False, id="still where it was, a copy beside it"),
        param(Presence.PRESENT, Presence.GONE, False, id="still where it was"),
        param(Presence.GONE, Presence.PRESENT, True, id="gone from there, at its new place"),
        param(Presence.GONE, Presence.GONE, False, id="at neither end"),
        param(Presence.OFFLINE, Presence.PRESENT, None, id="where it was does not answer"),
        param(Presence.GONE, Presence.OFFLINE, None, id="its new place does not answer"),
    ],
)
def test_the_disk_says_whether_a_step_was_taken(here: Presence, there: Presence, taken: bool | None) -> None:
    """A step was taken when the record is gone from where it was and is where it was going; an end that does not
    answer leaves it unsaid.

    **Test steps:**

    * ask whether a step was taken, the record's old and new places answering as given
    * check the answer
    """
    answers = {RECORD: here, LANDED: there}

    assert PendingStep.taken(RECORD, DESTINATION, "Intro [2024]", answers.__getitem__) is taken


def test_a_step_cannot_be_read_off_a_destination_nobody_can_name() -> None:
    """With no destination folder the landing place cannot be asked, so a record gone from where it was is left
    unsaid; one still there has not moved all the same.

    **Test steps:**

    * ask with no destination, the record gone and then present
    * check the first is unsaid and the second is not taken
    """
    assert PendingStep.taken(RECORD, None, "Intro [2024]", lambda _: Presence.GONE) is None
    assert PendingStep.taken(RECORD, None, "Intro [2024]", lambda _: Presence.PRESENT) is False


# endregion
