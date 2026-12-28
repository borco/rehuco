"""What the window's banner says of the bookmarks: a file this version does not write, and a change that failed
([[appendices.settings-pages#bookmarks-file]], #780)."""

from typing import Final

from borco_pyside.widgets import MessageBannerSeverity
from PySide6.QtCore import QObject, Signal
from rehuco_core.bookmarks import FileState

from ..logged_banner import Notice
from .bookmarks_store import BookmarksStore


class BookmarksNotices(QObject):
    """Says what stands in the way of the open catalog's bookmarks.

    **The file**: a warning when a newer version saved it and this one can show it, an error when it cannot be read.
    **The last change that failed**: an error saying what was not done and why, replaced by the next one and gone once
    a change is made.

    **Each can be sent away**: the file's until the catalog opens again, another file is shown, or the file is not what
    it was.

    :param store: the bookmarks.
    :param parent: optional Qt parent.
    """

    notices_changed = Signal()
    """The banner's notices changed: :attr:`notices` says what they are now."""

    def __init__(self, store: BookmarksStore, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__store: Final = store
        self.__dismissed = False
        self.__failure = ""
        store.file_state_changed.connect(self.__on_file_state_changed)
        store.change_refused.connect(self.__on_change_refused)
        store.changed.connect(self.__dismiss_failure)

    @property
    def notices(self) -> list[Notice]:
        """What the window's banner says of the bookmarks; nothing while all is well."""
        notices: list[Notice] = []
        if not self.__dismissed:
            path = self.__store.path
            match self.__store.file_state:
                case FileState.NEWER:
                    text = (
                        f"The bookmarks in {path} were saved by a newer version of rehuco. They are shown as far as "
                        "this version can read them, and cannot be changed here."
                    )
                    notices.append(Notice(MessageBannerSeverity.WARNING, text, dismiss=self.__dismiss))
                case FileState.UNREADABLE:
                    text = (
                        f"The bookmarks file {path} cannot be read. It is left as it is, and nothing is changed in it."
                    )
                    notices.append(Notice(MessageBannerSeverity.ERROR, text, dismiss=self.__dismiss))
        if self.__failure:
            notices.append(Notice(MessageBannerSeverity.ERROR, self.__failure, dismiss=self.__dismiss_failure))
        return notices

    def report(self, failure: str) -> None:
        """Say that something asked of the bookmarks could not be done, as a change that failed is said.

        :param failure: what was not done, and why.
        """
        self.__on_change_refused(failure)

    def __on_file_state_changed(self) -> None:
        """Say it anew: another file is shown, or the file is not what it was."""
        self.__dismissed = False
        self.notices_changed.emit()

    def __on_change_refused(self, failure: str) -> None:
        """Say the change that failed, in place of the one before.

        :param failure: what was not done, and why.
        """
        self.__failure = failure
        self.notices_changed.emit()

    def __dismiss(self) -> None:
        """Send the file's banner away."""
        self.__dismissed = True
        self.notices_changed.emit()

    def __dismiss_failure(self) -> None:
        """Send the failed change's banner away, if there is one: at the reader's word, or because a change was
        made."""
        if self.__failure:
            self.__failure = ""
            self.notices_changed.emit()
