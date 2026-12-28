"""Tests for IdentityPage: the Identity settings category page, current + unknown usernames (#109)."""

from collections.abc import Iterator
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit
from pytest import fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.settings import identity_settings
from rehuco_agent.settings.identity_settings import IdentitySettings, shared_identity_settings
from rehuco_agent.settings.ui import identity_page
from rehuco_agent.settings.ui.identity_page import USERNAME_PROBLEM, IdentityPage
from rehuco_agent.settings.ui.settings_frame_filter import SettingsFrameFilter


# region fixtures
# Mirrors test_identity_settings.py's (and conftest.py's) FakeSettings exactly -- kept as a
# separate copy rather than a shared import, matching this codebase's settings-test convention.
# unsupported-assignment-operation: a false positive on the plain dict below, seen once this module imports QtCore
# pylint: disable=duplicate-code,unsupported-assignment-operation
class FakeSettings:  # pylint: disable=invalid-name,missing-function-docstring,redefined-builtin
    """A minimal in-memory stand-in for the ``QSettings`` group/value API (see
    ``test_identity_settings.py`` for the full rationale)."""

    def __init__(self) -> None:
        self.__data: dict[str, Any] = {}
        self.__group = ""

    def beginGroup(self, name: str) -> None:  # noqa: N802
        self.__group = f"{name}/"

    def endGroup(self) -> None:  # noqa: N802
        self.__group = ""

    def setValue(self, key: str, value: Any) -> None:  # noqa: N802
        self.__data[self.__group + key] = value

    def value(self, key: str, default: Any = None, type: Any = None) -> Any:  # noqa: A002, N802
        del type
        return self.__data.get(self.__group + key, default)


# pylint: enable=duplicate-code,unsupported-assignment-operation


@fixture(autouse=True)
def fake_persistent_settings(mocker: MockerFixture) -> FakeSettings:
    """Stand in for ``persistent_settings()`` so save/load never touch real storage.

    Patched on both modules that imported their own reference to it: the shared settings module
    (used by :func:`shared_identity_settings`'s lazy load) and the page module itself (used by
    :meth:`IdentityPage.save_changes`).
    """
    fake = FakeSettings()
    mocker.patch.object(identity_settings, "persistent_settings", return_value=fake)
    mocker.patch.object(identity_page, "persistent_settings", return_value=fake)
    return fake


@fixture(autouse=True)
def clear_shared_instance_cache() -> Iterator[None]:
    """Clear the shared settings singleton before and after every test (see
    ``test_markdown_rendering_settings.py`` for the full rationale)."""
    shared_identity_settings.cache_clear()
    yield
    shared_identity_settings.cache_clear()


# endregion


def test_starts_with_the_shared_settings_usernames(qtbot: QtBot) -> None:
    """A freshly-built page's fields reflect the shared settings' current and unknown usernames.

    **Test steps:**

    * seed the shared settings with known usernames
    * build the page
    * verify both fields show them
    """
    shared_identity_settings().current_username = "alice"
    shared_identity_settings().unknown_username = "strangers"

    page = IdentityPage()
    qtbot.addWidget(page)

    ui = page._IdentityPage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert ui.current_username_edit.text() == "alice"
    assert ui.unknown_username_edit.text() == "strangers"


def test_is_dirty_is_false_right_after_construction(qtbot: QtBot) -> None:
    """A freshly-built page (nothing edited yet) is not dirty.

    **Test steps:**

    * build the page
    * verify ``is_dirty`` is ``False``
    """
    page = IdentityPage()
    qtbot.addWidget(page)

    assert page.is_dirty() is False


def test_is_dirty_is_true_after_editing_the_current_username(qtbot: QtBot) -> None:
    """Editing the current username makes the page dirty.

    **Test steps:**

    * build the page and change the current username field
    * verify ``is_dirty`` is ``True``
    """
    page = IdentityPage()
    qtbot.addWidget(page)
    ui = page._IdentityPage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access

    ui.current_username_edit.setText("alice")

    assert page.is_dirty() is True


def test_is_dirty_is_true_after_editing_the_unknown_username(qtbot: QtBot) -> None:
    """Editing the unknown username makes the page dirty too.

    **Test steps:**

    * build the page and change the unknown username field
    * verify ``is_dirty`` is ``True``
    """
    page = IdentityPage()
    qtbot.addWidget(page)
    ui = page._IdentityPage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access

    ui.unknown_username_edit.setText("strangers")

    assert page.is_dirty() is True


def test_save_changes_updates_the_shared_settings_and_persists(
    qtbot: QtBot, fake_persistent_settings: FakeSettings
) -> None:
    """``save_changes`` pushes both staged usernames into the shared settings object and persists them.

    **Test steps:**

    * build the page and edit both usernames
    * call ``save_changes``
    * verify the shared settings object reflects them, cleared dirty, and a fresh load does too
    """
    page = IdentityPage()
    qtbot.addWidget(page)
    ui = page._IdentityPage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    ui.current_username_edit.setText("alice")
    ui.unknown_username_edit.setText("strangers")

    page.save_changes()

    assert shared_identity_settings().current_username == "alice"
    assert shared_identity_settings().unknown_username == "strangers"
    assert page.is_dirty() is False

    reloaded = IdentitySettings()
    reloaded.load(fake_persistent_settings)  # type: ignore[arg-type]
    assert reloaded.current_username == "alice"
    assert reloaded.unknown_username == "strangers"


def test_a_blank_staged_current_username_saves_as_the_os_login_default(qtbot: QtBot, mocker: MockerFixture) -> None:
    """A blank (whitespace-only) staged current username stands for "no name" and saves as the OS-login
    default instead -- an identity is never saved empty ([[field-schema#per-user-shared]]).

    **Test steps:**

    * build the page, blank the current-user field, and save
    * verify the shared settings hold the (mocked) OS login name
    """
    mocker.patch("getpass.getuser", return_value="alice")
    page = IdentityPage()
    qtbot.addWidget(page)
    ui = page._IdentityPage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    ui.current_username_edit.setText("   ")

    page.save_changes()

    assert shared_identity_settings().current_username == "alice"


def test_a_blank_staged_unknown_username_saves_as_the_unknown_default(qtbot: QtBot) -> None:
    """A blank (whitespace-only) staged unknown username saves as core's ``unknown`` default instead (#109).

    **Test steps:**

    * build the page, blank the unknown-user field, and save
    * verify the shared settings hold ``unknown``
    """
    page = IdentityPage()
    qtbot.addWidget(page)
    ui = page._IdentityPage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    ui.unknown_username_edit.setText("   ")

    page.save_changes()

    assert shared_identity_settings().unknown_username == "unknown"


def test_drop_changes_reverts_both_edits(qtbot: QtBot) -> None:
    """``drop_changes`` reverts both fields back to the shared settings' current values.

    **Test steps:**

    * seed the shared settings, build the page, and edit both fields
    * call ``drop_changes``
    * verify the fields are back to the shared settings' values and the page is clean
    """
    shared_identity_settings().current_username = "alice"
    shared_identity_settings().unknown_username = "strangers"
    page = IdentityPage()
    qtbot.addWidget(page)
    ui = page._IdentityPage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    ui.current_username_edit.setText("unsaved-current")
    ui.unknown_username_edit.setText("unsaved-unknown")

    page.drop_changes()

    assert ui.current_username_edit.text() == "alice"
    assert ui.unknown_username_edit.text() == "strangers"
    assert page.is_dirty() is False


def test_seed_defaults_stages_the_factory_values_over_saved_ones(qtbot: QtBot, mocker: MockerFixture) -> None:
    """``seed_defaults`` shows what a fresh install would -- this machine's login and ``unknown`` --
    as a staged edit against whatever is saved (#342).

    **Test steps:**

    * pin the OS login, seed the shared settings with other names, and build the page
    * call ``seed_defaults``
    * verify both fields show the factory values and the page is dirty
    """
    mocker.patch("getpass.getuser", return_value="login-name")
    shared_identity_settings().current_username = "alice"
    shared_identity_settings().unknown_username = "strangers"
    page = IdentityPage()
    qtbot.addWidget(page)
    ui = page._IdentityPage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access

    page.seed_defaults()

    assert ui.current_username_edit.text() == "login-name"
    assert ui.unknown_username_edit.text() == IdentitySettings().unknown_username
    assert page.is_dirty() is True


def test_frame_filter_discovers_the_pages_frame_and_its_text(qtbot: QtBot) -> None:
    """A `SettingsFrameFilter` finds the page's labeled frame and filters it by its text (#67).

    Guards the page's ``.ui`` frame structure: the identity frame must be a discoverable top-level
    frame whose gathered caption text (including the "Current user" field label) drives the filter.

    **Test steps:**

    * build a frame filter over the page, then filter by the current-user label's text
    * verify the identity frame stays shown; filter by a non-matching term and verify it hides
    """
    page = IdentityPage()
    qtbot.addWidget(page)
    frame_filter = SettingsFrameFilter(page, "Identity")
    ui = page._IdentityPage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access

    frame_filter.apply("current user", show_full_on_title_match=False)
    assert ui.identity_frame.isVisibleTo(page) is True

    frame_filter.apply("no-such-term", show_full_on_title_match=False)
    assert ui.identity_frame.isVisibleTo(page) is False


@mark.parametrize("field", ["current_username", "unknown_username"])
def test_a_name_that_names_no_file_says_why_and_is_never_saved(qtbot: QtBot, field: str) -> None:
    """Such a user would have no sidecar and no bookmarks file (#793).

    **Test steps:**

    * type ``???`` in a field and save
    * verify the reason is shown under that field alone, the page cannot be saved, and the saved name is as it was
    * type a name in Cyrillic, one with an accent, and none: verify the reason is gone each time
    """
    page = IdentityPage()
    qtbot.addWidget(page)
    ui = page._IdentityPage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    labels = {name: getattr(ui, f"{name}_problem_label") for name in ("current_username", "unknown_username")}
    assert page.can_save() and all(label.isHidden() for label in labels.values())
    before = getattr(shared_identity_settings(), field)
    edit = getattr(ui, f"{field}_edit")
    edit.setText("???")

    assert labels[field].text() == USERNAME_PROBLEM
    assert [name for name, label in labels.items() if not label.isHidden()] == [field]
    assert page.is_dirty() and not page.can_save()
    page.save_changes()
    assert getattr(shared_identity_settings(), field) == before
    assert edit.text() == "???"

    for name in ("\u0418\u0432\u0430\u043d", "Ioan C\u0103lin", " "):
        edit.setText(name)
        assert page.can_save() and labels[field].isHidden()


def test_a_names_white_space_is_cleaned_as_it_is_saved(qtbot: QtBot) -> None:
    """**Test steps:**

    * type a name with a tab and runs of spaces, and save
    * verify it is saved and shown with single spaces and none at the ends
    * add spaces to it, and verify that is no edit
    """
    page = IdentityPage()
    qtbot.addWidget(page)
    ui = page._IdentityPage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    ui.current_username_edit.setText("  Ioan \t  C\u0103lin ")

    page.save_changes()

    assert shared_identity_settings().current_username == "Ioan C\u0103lin"
    assert ui.current_username_edit.text() == "Ioan C\u0103lin"
    ui.current_username_edit.setText(" Ioan   C\u0103lin")
    assert not page.is_dirty()


# region another current user (#798)


def edits_of(page: IdentityPage) -> tuple[QLineEdit, QLineEdit]:
    """The page's two name fields.

    :param page: the page.
    :returns: the current user's, and the unknown one's.
    """
    ui = page._IdentityPage__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    return ui.current_username_edit, ui.unknown_username_edit


def test_another_current_user_is_confirmed_before_it_is_saved(qtbot: QtBot) -> None:
    """Both names are saved by the time the change of the current one is heard: the new user's documents, opened then,
    read both.

    **Test steps:**

    * build a page whose question is accepted, and note both names as the current one changes
    * edit both fields and save
    * verify the question was asked once, before anything was saved, and both new names were there at the change
    """
    settings = shared_identity_settings()
    first = settings.current_username
    asked: list[str] = []

    def confirm() -> bool:
        """Note the name still saved, and accept."""
        asked.append(settings.current_username)
        return True

    heard: list[tuple[str, str]] = []
    page = IdentityPage(confirm)
    qtbot.addWidget(page)
    settings.current_username_changed.connect(lambda name: heard.append((name, settings.unknown_username)))
    current, unknown = edits_of(page)
    current.setText("ana")
    unknown.setText("someone")

    page.save_changes()

    assert asked == [first]
    assert heard == [("ana", "someone")]


def test_a_refused_change_puts_the_former_name_back(qtbot: QtBot) -> None:
    """**Test steps:**

    * build a page whose question is refused, edit both fields and save
    * verify the current name and its field are as they were, and the unknown name was saved
    """
    before = shared_identity_settings().current_username
    page = IdentityPage(lambda: False)
    qtbot.addWidget(page)
    current, unknown = edits_of(page)
    current.setText("ana")
    unknown.setText("someone")

    page.save_changes()

    assert shared_identity_settings().current_username == before
    assert current.text() == before
    assert shared_identity_settings().unknown_username == "someone"
    assert not page.is_dirty()


def test_only_another_current_user_is_asked_about(qtbot: QtBot) -> None:
    """**Test steps:**

    * build a page whose question fails the test, edit the unknown name and save
    * verify it was saved
    """

    def confirm() -> bool:
        """Fail: nothing is to be asked."""
        raise AssertionError("asked about the unknown user")

    page = IdentityPage(confirm)
    qtbot.addWidget(page)
    _current, unknown = edits_of(page)
    unknown.setText("someone")

    page.save_changes()

    assert shared_identity_settings().unknown_username == "someone"


def test_the_current_name_is_applied_on_its_own_only_once_typed(qtbot: QtBot) -> None:
    """**Test steps:**

    * verify a page nothing was typed in may be applied on its own
    * type in the current name, and verify it may not until Enter is pressed
    * type in the unknown name, and verify it may all along
    """
    page = IdentityPage()
    qtbot.addWidget(page)
    current, unknown = edits_of(page)
    assert page.can_auto_apply()

    qtbot.keyClicks(current, "a")
    assert not page.can_auto_apply()
    qtbot.keyClick(current, Qt.Key.Key_Return)
    assert page.can_auto_apply()

    qtbot.keyClicks(unknown, "a")
    assert page.can_auto_apply()


def test_nothing_is_saved_again_while_the_question_is_up(qtbot: QtBot) -> None:
    """The question runs an event loop, in which the settings dialog's timer goes on.

    **Test steps:**

    * build a page whose question saves again and notes whether the page may be applied on its own
    * edit the current name and save
    * verify it was asked once, that it might not, and that it may again
    """
    allowed: list[bool] = []

    def confirm() -> bool:
        """Try to save again, as the timer would."""
        allowed.append(page.can_auto_apply())
        page.save_changes()
        return True

    page = IdentityPage(confirm)
    qtbot.addWidget(page)
    edits_of(page)[0].setText("ana")

    page.save_changes()

    assert allowed == [False]
    assert page.can_auto_apply()
    assert shared_identity_settings().current_username == "ana"


# endregion
