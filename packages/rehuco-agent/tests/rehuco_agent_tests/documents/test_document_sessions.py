"""Tests for DocumentSessions: what a switch to another catalog's or user's documents does, and in which order (#798).

Its collaborators are mocks, but for the settings, which conftest's ``state_files`` keeps in memory; whole windows
switching over real documents are ``test_main_window_sessions.py``'s.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any, Final
from unittest.mock import Mock, call
from uuid import UUID

from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_agent.documents import document_sessions as module
from rehuco_agent.documents.document_sessions import (
    PLAYBACK_WRITE_TIMEOUT,
    DocumentSessions,
    DocumentSessionsHost,
    load_first_session,
)
from rehuco_agent.documents.documents_dock import DocumentsDock
from rehuco_agent.documents.pending_saves import PendingSaves
from rehuco_agent.documents.unsaved_changes import UnsavedChanges
from rehuco_agent.remembered_paths import RememberedPaths
from rehuco_agent.settings.document_session_settings import DocumentSessionSettings, SessionKey, shared_session_path
from rehuco_agent.settings.session_restore_settings import SessionRestoreSettings
from rehuco_core import RehucoFile

from rehuco_agent_tests.conftest import FakeSettings
from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

CATALOG: Final = UUID("11111111-1111-4111-8111-111111111111")
OTHER_CATALOG: Final = UUID("22222222-2222-4222-8222-222222222222")
RECORD: Final = Path.cwd() / "fake" / "record.rehu"
OTHER_RECORD: Final = Path.cwd() / "fake" / "other.rehu"
OPEN: Final = SessionKey(CATALOG, "ana")


# the collaborators, and what each test reaches for
class Rig:  # pylint: disable=too-many-instance-attributes
    """A :class:`DocumentSessions` over mocks, each call to any of them noted in one order.

    :param mocker: pytest-mock fixture.
    :param delete_at_teardown: deletes the bare `QObject` s built here when the test ends.
    :param settings: the persistent settings.
    """

    def __init__(self, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown, settings: FakeSettings) -> None:
        self.__delete: Final = delete_at_teardown
        self.settings: Final = settings
        self.calls: Final = mocker.Mock()
        """The parent of every mock, whose ``mock_calls`` are in the order made."""
        self.dock: Final = mocker.Mock(spec=DocumentsDock)
        self.remembered: Final = mocker.Mock(spec=RememberedPaths)
        self.unsaved: Final = mocker.Mock(spec=UnsavedChanges)
        self.reveal: Final = mocker.Mock()
        for name in ("dock", "remembered", "unsaved", "reveal"):
            self.calls.attach_mock(getattr(self, name), name)
        self.dock.preview_document_widget.return_value = None
        self.dock.open_document_widgets.return_value = []
        self.dock.open_document_models.return_value = []
        self.dock.focused_document_widget.return_value = None
        self.dock.focused_document_path.return_value = None
        self.dock.save_state.return_value = None
        self.dock.maximized_dock_name = ""
        self.remembered.follow_session.side_effect = lambda: (set(self.session.open_paths), set())
        self.pending_saves: Final = mocker.Mock(spec=PendingSaves)
        self.session: Final = DocumentSessionSettings()
        self.confirm: Final = mocker.patch.object(module, "confirm_and_save_dirty", return_value=True)

    def build(self, key: SessionKey) -> DocumentSessions:
        """The sessions, with one open.

        :param key: whose.
        :returns: them.
        """
        host = DocumentSessionsHost(
            Mock(), self.dock, self.session, self.remembered, self.unsaved, self.pending_saves, self.reveal
        )
        return self.__delete(DocumentSessions(host, key))

    def keep_unsaved(self) -> None:
        """Have unsaved edits kept, as the Session page allows."""
        SessionRestoreSettings(keep_unsaved_changes=True).save(self.settings)  # type: ignore[arg-type]

    @property
    def order(self) -> list[str]:
        """The names of the calls that changed something, in the order made."""
        looked_at = ("open_document", "focused_document", "preview_document", "save_state")
        names = [name for name, _args, _kwargs in self.calls.mock_calls]
        return [name for name in names if not name.partition(".")[2].startswith(looked_at)]


@fixture(name="rig")
def fixture_rig(mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown) -> Rig:
    """The rig, over settings of its own.

    :param mocker: pytest-mock fixture.
    :param delete_at_teardown: deletes the bare `QObject` s built here when the test ends.
    :returns: the rig.
    """
    settings = FakeSettings()
    mocker.patch.object(module, "persistent_settings", return_value=settings)
    return Rig(mocker, delete_at_teardown, settings)


def catalog_file(mocker: MockerFixture, rehuco_id: UUID, path: Path | None = None) -> Any:
    """An opened ``.rehuco``.

    :param mocker: pytest-mock fixture.
    :param rehuco_id: its id.
    :param path: where it is.
    :returns: the stand-in.
    """
    return mocker.Mock(spec=RehucoFile, rehuco_id=rehuco_id, path=path)


def save_session(key: SessionKey, *paths: Path) -> None:
    """Save a session with documents open.

    :param key: whose.
    :param paths: the documents.
    """
    session = DocumentSessionSettings()
    for path in paths:
        session.items[path] = DocumentSessionSettings.Item(open=True)
    session.save(key.path)


def saved_paths(key: SessionKey) -> tuple[Path, ...]:
    """The documents a saved session has open.

    :param key: whose.
    :returns: them.
    """
    session = DocumentSessionSettings()
    session.load(key.path)
    return session.open_paths


# region the switch


@mark.parametrize("keep", [False, True], ids=["asked", "kept"])
def test_a_switch_closes_what_is_open_and_opens_the_others(mocker: MockerFixture, rig: Rig, keep: bool) -> None:
    """The videos are stopped once the documents were captured, and the edits set aside -- those of every open document
    when they are kept, else none -- before the documents close.

    **Test steps:**

    * have a catalog open with a document, and another catalog's session saved with one
    * say the other was opened
    * verify the first's session was saved with its document, everything was done in order, and the other's was restored
    """
    if keep:
        rig.keep_unsaved()
    widget = mocker.Mock()
    widget.model.path = RECORD
    widget.model.saved_on_disk = True
    widget.capture_maximized.return_value = None
    widget.save_state.return_value = b"layout"
    rig.dock.open_document_widgets.return_value = [widget]
    save_session(SessionKey(OTHER_CATALOG, "ana"), OTHER_RECORD)
    sessions = rig.build(OPEN)

    sessions.on_catalog_opened(catalog_file(mocker, OTHER_CATALOG))

    assert sessions.key == SessionKey(OTHER_CATALOG, "ana")
    assert saved_paths(OPEN) == (RECORD,)
    assert rig.order == [
        "dock.stop_playback",
        "unsaved.leave",
        "remembered.leave_session",
        "dock.close_unasked",
        "remembered.follow_session",
        "reveal",
        "dock.restore_session",
        "unsaved.reopen",
    ]
    assert call.dock.stop_playback(PLAYBACK_WRITE_TIMEOUT) in rig.calls.mock_calls
    rig.unsaved.leave.assert_called_once_with([widget] if keep else ())
    rig.dock.restore_session.assert_called_once_with(rig.session, {OTHER_RECORD}, set())
    rig.unsaved.reopen.assert_called_once_with(sessions.key.path.name)


def test_the_same_catalog_again_does_nothing(mocker: MockerFixture, rig: Rig) -> None:
    """**Test steps:**

    * say the open catalog was opened again, and verify nothing was done
    """
    rig.build(OPEN).on_catalog_opened(catalog_file(mocker, CATALOG))

    assert not rig.order


def test_another_user_does_not_bring_the_documents_to_the_front(rig: Rig) -> None:
    """**Test steps:**

    * save another user's session with a document, and say that user is the current one now
    * verify theirs was restored, and the Documents dock was not revealed
    """
    save_session(SessionKey(CATALOG, "bob"), OTHER_RECORD)

    sessions = rig.build(OPEN)
    sessions.on_username_changed("bob")

    assert sessions.key == SessionKey(CATALOG, "bob")
    rig.dock.restore_session.assert_called_once()
    rig.reveal.assert_not_called()


def test_a_session_with_no_document_reveals_nothing(mocker: MockerFixture, rig: Rig) -> None:
    """**Test steps:**

    * say a catalog never open before was opened
    * verify nothing was restored or revealed
    """
    rig.build(OPEN).on_catalog_opened(catalog_file(mocker, OTHER_CATALOG))

    rig.dock.close_unasked.assert_called_once_with()
    rig.dock.restore_session.assert_not_called()
    rig.reveal.assert_not_called()


@mark.parametrize("path, expected", [(RECORD.with_name("copy.rehuco"), (RECORD,)), (RECORD, ())])
def test_only_the_copy_expected_starts_with_the_open_documents(
    mocker: MockerFixture, rig: Rig, path: Path, expected: tuple[Path, ...]
) -> None:
    """**Test steps:**

    * have a document open, and expect a copy of the open catalog
    * say that copy was opened, or another file
    * verify the copy has the document, and the other file none
    """
    widget = mocker.Mock()
    widget.model.path = RECORD
    widget.model.saved_on_disk = True
    widget.capture_maximized.return_value = None
    widget.save_state.return_value = b"layout"
    rig.dock.open_document_widgets.return_value = [widget]
    sessions = rig.build(OPEN)
    sessions.expect_copy(RECORD.with_name("copy.rehuco"))

    sessions.on_catalog_opened(catalog_file(mocker, OTHER_CATALOG, path))

    assert rig.session.open_paths == expected


def test_a_catalog_lost_leaves_its_documents_for_the_next(mocker: MockerFixture, rig: Rig) -> None:
    """**Test steps:**

    * say the open catalog closed by itself, and verify the unsaved edits went with the documents, once however often
      it is said; say that another was opened
    * verify no document was closed, and the open session is the other's
    """
    sessions = rig.build(OPEN)

    sessions.on_catalog_lost()
    assert sessions.key == SessionKey(None, "ana")
    rig.unsaved.reopen.assert_called_once_with(sessions.key.path.name)
    sessions.on_catalog_lost()
    rig.unsaved.reopen.assert_called_once()
    sessions.on_catalog_opened(catalog_file(mocker, OTHER_CATALOG))

    rig.dock.close_unasked.assert_not_called()
    assert sessions.key == SessionKey(OTHER_CATALOG, "ana")


# endregion

# region the questions


def switch(sessions: DocumentSessions, mocker: MockerFixture) -> bool:
    """Ask whether another catalog may be opened.

    :param sessions: whom to ask.
    :param mocker: pytest-mock fixture.
    :returns: the answer.
    """
    return sessions.may_switch(catalog_file(mocker, OTHER_CATALOG))


def change_user(sessions: DocumentSessions, mocker: MockerFixture) -> bool:
    """Ask whether the current user may change.

    :param sessions: whom to ask.
    :param mocker: unused.
    :returns: the answer.
    """
    del mocker
    return sessions.may_change_user()


@mark.parametrize("ask", [switch, change_user])
def test_the_unsaved_documents_alone_are_asked_about(
    mocker: MockerFixture, rig: Rig, ask: Callable[[DocumentSessions, MockerFixture], bool]
) -> None:
    """**Test steps:**

    * have a dirty document and a clean one open, and ask
    * verify the dirty one was asked about, through the window's save jobs, and the answer is the user's
    """
    dirty, clean = mocker.Mock(dirty=True), mocker.Mock(dirty=False)
    rig.dock.open_document_models.return_value = [dirty, clean]
    sessions = rig.build(OPEN)

    assert ask(sessions, mocker)
    assert rig.confirm.call_args.args[1:] == ([dirty], rig.pending_saves)

    rig.confirm.return_value = False
    assert not ask(sessions, mocker)


@mark.parametrize("ask", [switch, change_user])
def test_nothing_is_asked_when_edits_are_kept(
    mocker: MockerFixture, rig: Rig, ask: Callable[[DocumentSessions, MockerFixture], bool]
) -> None:
    """**Test steps:**

    * have unsaved edits kept, and ask with a dirty document open
    * verify the answer is yes, with no question
    """
    rig.keep_unsaved()
    rig.dock.open_document_models.return_value = [mocker.Mock(dirty=True)]

    assert ask(rig.build(OPEN), mocker)

    rig.confirm.assert_not_called()


@mark.parametrize("key, opened", [(OPEN, CATALOG), (SessionKey(None, "ana"), OTHER_CATALOG)], ids=["same", "none open"])
def test_nothing_is_asked_when_nothing_closes(mocker: MockerFixture, rig: Rig, key: SessionKey, opened: UUID) -> None:
    """**Test steps:**

    * ask to open the open catalog again, or one with none open
    * verify the answer is yes, with no question
    """
    assert rig.build(key).may_switch(catalog_file(mocker, opened))

    rig.confirm.assert_not_called()


def test_a_second_question_while_one_is_up_is_refused(mocker: MockerFixture, rig: Rig) -> None:
    """The question runs an event loop, in which another catalog can be asked for: a double click on its file.

    **Test steps:**

    * have the question ask for another catalog and another user while it is up, then be accepted
    * verify both were refused, it was asked once, and the first was let through with no refusal left to tell
    """
    sessions = rig.build(OPEN)
    inner: list[bool] = []

    def confirm(*_args: object) -> bool:
        """Ask for more while up."""
        inner.extend([switch(sessions, mocker), change_user(sessions, mocker)])
        return True

    rig.confirm.side_effect = confirm

    assert switch(sessions, mocker)

    assert inner == [False, False]
    rig.confirm.assert_called_once()
    assert not sessions.take_refusal()


def test_a_refusal_is_told_once(mocker: MockerFixture, rig: Rig) -> None:
    """**Test steps:**

    * verify there is no refusal to tell; cancel a switch, and verify there is one, told once
    """
    rig.confirm.return_value = False
    sessions = rig.build(OPEN)
    assert not sessions.take_refusal()

    assert not switch(sessions, mocker)

    assert sessions.take_refusal()
    assert not sessions.take_refusal()


# endregion

# region the first start (#798)


def test_the_shared_session_is_read_until_a_session_was_saved(rig: Rig) -> None:
    """**Test steps:**

    * write the one session of 0.5.2, and one of a catalog
    * verify the first start loads the former, for the catalog too, and once a session was saved, the latter
    """
    shared = DocumentSessionSettings()
    shared.items[RECORD] = DocumentSessionSettings.Item(open=True)
    shared.save(shared_session_path())
    save_session(SessionKey(OTHER_CATALOG, "ana"), OTHER_RECORD)

    load_first_session(rig.session, OPEN)
    assert rig.session.open_paths == (RECORD,)

    rig.build(OPEN).save()
    load_first_session(rig.session, SessionKey(OTHER_CATALOG, "ana"))
    assert rig.session.open_paths == (OTHER_RECORD,)


# endregion
