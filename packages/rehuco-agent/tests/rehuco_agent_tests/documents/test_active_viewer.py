"""Tests for which open document is the active one (#804)."""

from PySide6.QtCore import QCoreApplication, QEvent, QObject
from pytest import fixture
from rehuco_agent.documents.active_viewer import ActiveViewer


class Document(QObject):
    """A document that counts how often another took its place."""

    def __init__(self) -> None:
        super().__init__()
        self.lost = 0

    def on_lost(self) -> None:
        """Another document is the active one."""
        self.lost += 1


@fixture(name="active")
def fixture_active() -> ActiveViewer:
    """No document active yet.

    :returns: it.
    """
    return ActiveViewer()


def test_the_document_before_is_told_once(active: ActiveViewer) -> None:
    """Claiming the place again changes nothing.

    **Test steps:**

    * have a document claim the place twice, then another
    * verify what each claim answered, who holds it, and that only the first was told, once
    """
    first, second = Document(), Document()

    assert [active.claim(first, first.on_lost), active.claim(first, first.on_lost)] == [True, False]
    assert active.is_held_by(first)
    assert active.claim(second, second.on_lost)

    assert (active.is_held_by(first), active.is_held_by(second)) == (False, True)
    assert (first.lost, second.lost) == (1, 0)


def test_only_the_active_document_can_release_the_place(active: ActiveViewer) -> None:
    """A document closed in the background leaves the active one as it is.

    **Test steps:**

    * have one document active and another release
    * verify nothing changed, then have the active one release and another claim
    * verify the one that released was not told
    """
    first, second = Document(), Document()
    active.claim(first, first.on_lost)

    active.release(second)
    assert active.is_held_by(first)

    active.release(first)
    assert not active.is_held_by(first)
    active.claim(second, second.on_lost)
    assert first.lost == 0


def test_a_document_that_went_without_a_word_is_nobody(active: ActiveViewer, qapp: QCoreApplication) -> None:
    """One deleted by Qt is not called, and one collected is not kept.

    **Test steps:**

    * delete the active document's object, and have another claim the place
    * verify the deleted one was not told
    * let go of the second, and have a third claim it
    """
    first, second, third = Document(), Document(), Document()
    active.claim(first, first.on_lost)
    first.deleteLater()
    qapp.sendPostedEvents(first, QEvent.Type.DeferredDelete)

    active.claim(second, second.on_lost)
    assert first.lost == 0

    del second
    assert active.claim(third, third.on_lost)
    assert active.is_held_by(third)
