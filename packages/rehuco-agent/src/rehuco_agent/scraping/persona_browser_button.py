"""The main toolbar's **Open Persona Browser** ([[acquisition-tooling#browser-persona]])."""

from typing import Final

from borco_pyside.theming import themed_svg_icon
from borco_pyside.widgets import MessageBannerSeverity
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction

from ..logged_banner import Notice
from ..settings.scrapers_settings import shared_scrapers_settings
from .persona_action import PersonaAction

PERSONA_ICON_RESOURCE: Final = ":/icons/persona.svg"


class PersonaBrowserButton(QObject):
    """Opens the persona browser for a login by hand, on the saved browser and its profile, with no trip to the
    settings (#792).

    The action is disabled while the call runs. A failure is kept in :attr:`notices`, for the window's banner, until
    it is dismissed or the action is triggered again.

    :param action: the toolbar's action.
    :param parent: the owner.
    """

    changed = Signal()
    """Fires when :attr:`notices` changes."""

    def __init__(self, action: QAction, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__action: Final = action
        self.__failure: str | None = None
        self.__runner: Final = PersonaAction(self)
        self.__runner.finished.connect(self.__on_finished)
        action.setIcon(themed_svg_icon(PERSONA_ICON_RESOURCE))
        action.triggered.connect(self.__open)

    @property
    def notices(self) -> list[Notice]:
        """Why the last try could not open the browser, or nothing."""
        if self.__failure is None:
            return []
        return [Notice(MessageBannerSeverity.ERROR, f"Open Persona Browser: {self.__failure}", dismiss=self.__dismiss)]

    def __open(self) -> None:
        """Start the call, taking back the last try's failure."""
        self.__action.setEnabled(False)
        self.__set_failure(None)
        self.__runner.open_for_login(shared_scrapers_settings().browser)

    def __on_finished(self, error: str | None) -> None:
        """Let the action be triggered again, and keep the failure.

        :param error: ``None`` when the browser opened, the failure's message otherwise.
        """
        self.__action.setEnabled(True)
        self.__set_failure(error)

    def __dismiss(self) -> None:
        """Take the failure off the banner."""
        self.__set_failure(None)

    def __set_failure(self, failure: str | None) -> None:
        """Keep ``failure`` and tell of a change.

        :param failure: the message, or ``None``.
        """
        if failure != self.__failure:
            self.__failure = failure
            self.changed.emit()
