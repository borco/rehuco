"""Identity settings page: the current + unknown usernames per-user state is filed under (#109).

See [[field-schema#per-user-shared]].
"""

from typing import Final

from PySide6.QtWidgets import QLineEdit, QWidget
from rehuco_core import DEFAULT_UNKNOWN_USERNAME, clean_username, default_username, usable_username

from ...fields.colors import ERROR_COLOR
from ..identity_settings import IdentitySettings, shared_identity_settings
from ..persistent_settings import persistent_settings
from .identity_page_ui import Ui_IdentityPage

USERNAME_PROBLEM: Final = "A name needs a letter or a digit: it is part of the names of the user's files."


class IdentityPage(QWidget):
    """Edit the two configured usernames -- the **current** user this install's own per-user writes are
    filed under, and the **unknown** user the ``.tc`` importer files its imported state under
    ([[field-schema#per-user-shared]], #109). Setting both to the same value is allowed -- collapsing them
    into one identity is a supported configuration.

    Each edit is staged in its line edit until :meth:`save_changes` pushes both into the shared
    `IdentitySettings` instance and persists them; from then on they are what every *subsequent* document
    open/conversion reads (`DocumentsDock`) -- already-open documents keep the username they were
    constructed with (see `rehuco_agent.settings.identity_settings`). A staged value that is blank (nothing
    but whitespace) stands for "no name" and resolves to its own default instead (current ->
    :func:`~rehuco_core.default_username`, unknown ->
    :data:`~rehuco_core.DEFAULT_UNKNOWN_USERNAME`), the same fallback ``IdentitySettings.load`` applies --
    an identity is never saved empty.

    A name's white space is cleaned (:func:`~rehuco_core.clean_username`), and **a name that can name no file is
    never saved** (#793): its reason is shown under the field, and nothing is applied until it is fixed or reset
    (:meth:`can_save`).

    :param parent: optional Qt parent.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_IdentityPage()
        self.__ui.setupUi(self)
        self.__fields: Final = (
            (self.__ui.current_username_edit, self.__ui.current_username_problem_label),
            (self.__ui.unknown_username_edit, self.__ui.unknown_username_problem_label),
        )
        for edit, label in self.__fields:
            label.setStyleSheet(f"color: {ERROR_COLOR};")
            edit.textChanged.connect(self.__show_problems)

        self.drop_changes()
        self.__show_problems()

    @staticmethod
    def __problem(edit: QLineEdit) -> str:
        """Why a field's name cannot be saved.

        :param edit: the field.
        :returns: the reason; empty for a name that can, and for a blank field, which stands for the default.
        """
        name = clean_username(edit.text())
        return USERNAME_PROBLEM if name and not usable_username(name) else ""

    def __show_problems(self) -> None:
        """Say under each field why its name cannot be saved, or nothing."""
        for edit, label in self.__fields:
            problem = self.__problem(edit)
            label.setText(problem)
            label.setVisible(bool(problem))

    def can_save(self) -> bool:
        """Whether both staged names may be saved."""
        return not any(self.__problem(edit) for edit, _label in self.__fields)

    def is_dirty(self) -> bool:
        """Whether either staged username differs from the shared settings' current value."""
        settings = shared_identity_settings()
        return (
            self.__staged_current_username() != settings.current_username
            or self.__staged_unknown_username() != settings.unknown_username
        )

    def save_changes(self) -> None:
        """Push both staged usernames into the shared settings object and persist them, and show each as it was
        cleaned. Refuses while :meth:`can_save` is false."""
        if not self.can_save():
            return
        settings = shared_identity_settings()
        settings.current_username = self.__staged_current_username()
        settings.unknown_username = self.__staged_unknown_username()
        settings.save(persistent_settings())
        for edit, _label in self.__fields:
            # a blank one stays so: auto-apply saves while a name is still being typed
            cleaned = clean_username(edit.text())
            if cleaned and cleaned != edit.text():
                edit.setText(cleaned)

    def drop_changes(self) -> None:
        """Discard the staged edits, reverting both fields back to the shared settings' current values."""
        self.__show(shared_identity_settings())

    def seed_defaults(self) -> None:
        """Stage the factory values: what an unloaded `IdentitySettings` holds (#342) -- for the
        current username, this machine's login, which is the same runtime answer a fresh install
        gives."""
        self.__show(IdentitySettings())

    def __show(self, settings: IdentitySettings) -> None:
        """Fill both fields from ``settings``.

        :param settings: the values to show -- the shared object's saved ones, or a fresh one's defaults.
        """
        self.__ui.current_username_edit.setText(settings.current_username)
        self.__ui.unknown_username_edit.setText(settings.unknown_username)

    def __staged_current_username(self) -> str:
        """The current-user field's text, cleaned, with a blank result resolving to the OS-login default."""
        return clean_username(self.__ui.current_username_edit.text()) or default_username()

    def __staged_unknown_username(self) -> str:
        """The unknown-user field's text, cleaned, with a blank result resolving to the unknown default."""
        return clean_username(self.__ui.unknown_username_edit.text()) or DEFAULT_UNKNOWN_USERNAME
