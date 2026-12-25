"""**Bookmark This Rehu** and its key ([[plugins#bookmarks]], #782)."""

from typing import Final, cast

from borco_pyside.shortcuts import BindingRole, keys_text
from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QDialog, QWidget
from rehuco_core.bookmarks import TOP_LEVEL, Bookmark, ItemKind, ItemRef

from ..commands import BOOKMARKS_ADD, shared_command_registry
from ..documents.document_widget import DocumentWidget
from ..documents.documents_dock import DocumentsDock
from ..documents.rehu_document_model import RehuDocumentModel
from ..settings.persistent_settings import persistent_settings
from ..settings.root_catalog_settings import RootCatalogSettings
from .bookmark_dialog import BookmarkDialog, BookmarkOutcome
from .bookmarks_store import BookmarksStore


class Bookmarker(QObject):
    """Bookmarks the focused document, or edits its bookmark.

    **Two actions, one command.** :attr:`action` is the menu's and only names the key, in its text, where a menu shows
    one. The key itself is carried by
    another, added to ``window``, which is disabled while the focused widget has a key of its own that is the same: a
    list editor's ``Ctrl+D`` duplicates its entry, and two actions on one key would fire neither.

    Both are enabled only with a catalog open and a focused document that can be bookmarked: not a legacy ``.tc``,
    which has no id, nor a document with no location.

    :param store: the bookmarks.
    :param documents: the open documents, and which is focused.
    :param settings: what keeps *Show editor when saving*.
    :param window: the window the key is added to, which the dialog opens over.
    """

    def __init__(
        self, store: BookmarksStore, documents: DocumentsDock, settings: RootCatalogSettings, window: QWidget
    ) -> None:
        super().__init__(window)
        self.__store: Final = store
        self.__settings: Final = settings
        self.__window: Final = window
        self.__model: RehuDocumentModel | None = None
        """The focused document's model, followed while it is."""

        registry = shared_command_registry()
        self.action: Final = QAction(self)
        registry.bind(self.action, BOOKMARKS_ADD.id, tooltip=BOOKMARKS_ADD.description, role=BindingRole.LABEL)
        self.__name_key()
        self.action.triggered.connect(lambda _checked=False: self.bookmark())
        self.__key_action: Final = QAction(BOOKMARKS_ADD.name, self)
        registry.bind(self.__key_action, BOOKMARKS_ADD.id)
        self.__key_action.triggered.connect(lambda _checked=False: self.bookmark())
        window.addAction(self.__key_action)

        documents.document_focus_changed.connect(self.__on_document_focus_changed)
        store.catalog_changed.connect(self.refresh)
        registry.keymap_changed.connect(self.__on_keymap_changed)
        application = cast(QApplication, QApplication.instance())
        application.focusChanged.connect(self.__on_focus_changed)
        self.__on_document_focus_changed(documents.focused_document_widget())

    @property
    def available(self) -> bool:
        """Whether there is a focused document that can be bookmarked."""
        model = self.__model
        return (
            self.__store.catalog_id is not None
            and model is not None
            and model.path is not None
            and not model.document.legacy_tc
            and bool(model.document.id)
        )

    def refresh(self, *_what_changed: object) -> None:
        """Enable the actions as the catalog, the focused document and the focused widget allow."""
        available = self.available
        self.action.setEnabled(available)
        self.__key_action.setEnabled(available and not self.__is_key_taken(QApplication.focusWidget()))

    def bookmark(self) -> None:
        """Bookmark the focused document: ask for the name and folder, or save at once when the editor is not wanted.
        A record bookmarked already opens its bookmark's editor."""
        model = self.__model
        if model is None or model.path is None or not self.available:
            return
        uid, path = model.document.id, model.path
        title = model.document.title or model.current_name
        # another machine may have changed a shared file
        self.__store.reload()
        found = self.__store.find(uid)
        if found is None and not self.__settings.show_bookmark_editor:
            self.__store.add(uid, title, path)
            return
        catalog_id = self.__store.catalog_id
        dialog = self.__make_dialog(found, title)
        try:
            self.ask(dialog)
            # the box is the machine's, as Firefox's is: kept however the dialog was left
            self.__keep_show_editor(dialog.show_editor)
            # an answer is for the catalog it was asked over
            if dialog.outcome is None or self.__store.catalog_id != catalog_id:
                return
            if dialog.outcome is BookmarkOutcome.REMOVE:
                self.__store.delete([ItemRef(ItemKind.BOOKMARK, uid)])
                return
            if found is None:
                self.__store.add(uid, dialog.name.strip() or title, path, dialog.folder_id)
            else:
                self.__store.file_bookmark(uid, dialog.name.strip(), dialog.folder_id)
        finally:
            dialog.deleteLater()

    def ask(self, dialog: BookmarkDialog) -> QDialog.DialogCode:
        """Show the dialog and wait; the one modal behind the command, so a test replaces it.

        :param dialog: the dialog.
        :returns: how it closed.
        """
        return QDialog.DialogCode(dialog.exec())

    def __make_dialog(self, found: Bookmark | None, title: str) -> BookmarkDialog:
        """The dialog for a record.

        :param found: its bookmark, if it has one.
        :param title: the document's title.
        :returns: the dialog, on the bookmark's name and folder, or on the title and the most recent folder.
        """
        if found is None:
            name, folder_id = title, self.__store.tree.recent_folder
        else:
            name = found.name
            folder_id = found.parent.folder_id if found.parent is not None else TOP_LEVEL
        return BookmarkDialog(
            self.__store,
            name=name,
            folder_id=folder_id,
            is_edit=found is not None,
            show_editor=self.__settings.show_bookmark_editor,
            parent=self.__window,
        )

    def __keep_show_editor(self, show_editor: bool) -> None:
        """Keep the *Show editor when saving* box, if it changed.

        :param show_editor: what it is now.
        """
        if show_editor != self.__settings.show_bookmark_editor:
            self.__settings.show_bookmark_editor = show_editor
            self.__settings.save(persistent_settings())

    def __on_document_focus_changed(self, widget: DocumentWidget | None) -> None:
        """Follow the newly focused document: its id and path change as it is read, converted or replaced.

        :param widget: the focused document's widget, or ``None``.
        """
        model = widget.model if widget is not None else None
        if model is not self.__model:
            for followed, connect in ((self.__model, False), (model, True)):
                if followed is None:
                    continue
                for signal in (followed.reloaded, followed.path_changed):  # type: ignore[attr-defined]
                    if connect:
                        signal.connect(self.refresh)
                    else:
                        signal.disconnect(self.refresh)
            self.__model = model
        self.refresh()

    def __name_key(self) -> None:
        """Write the command's key beside the menu entry: after a tab, where a menu draws one, without arming it."""
        keys = keys_text(shared_command_registry().keys(BOOKMARKS_ADD.id))
        self.action.setText(f"&Bookmark This Rehu\t{keys}" if keys else "&Bookmark This Rehu")

    def __on_keymap_changed(self) -> None:
        """Name the new key, and judge anew whether the focused widget takes it."""
        self.__name_key()
        self.refresh()

    def __on_focus_changed(self, _old: QWidget | None, _new: QWidget | None) -> None:
        """Give the key up, or take it back, as the focus moves."""
        self.refresh()

    def __is_key_taken(self, focus: QWidget | None) -> bool:
        """Whether the focused widget has an action of its own on the command's key.

        :param focus: the focused widget, if any.
        :returns: whether it does.
        """
        keys = shared_command_registry().keys(BOOKMARKS_ADD.id)
        if focus is None:
            return False
        return any(
            action.shortcutContext() == Qt.ShortcutContext.WidgetShortcut
            and any(key in keys for key in action.shortcuts())
            for action in focus.actions()
        )
