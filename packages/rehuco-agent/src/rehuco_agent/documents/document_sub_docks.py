"""One document's sub-docks and toolbar, over a dock manager its host lends ([[plugins#dock-shell]], #380)."""

# one cohesive module: this is the document's whole sub-dock set -- its docks, its toolbar, its banner
# rows and the state they persist -- and a scoped disable reads better than an arbitrary split
# (same precedent as test_rehu_document_model.py, [[appendices.code-conventions]])
# pylint: disable=too-many-lines

import json
import os
from collections.abc import Callable, Hashable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, cast, override
from urllib.parse import urlsplit

import cbor2
import PySide6QtAds as QtAds
from borco_pyside.logging import LogWidget
from borco_pyside.qtads import QtAdsFocusTracker, QtAdsLayout, QtAdsMaximizeHandler, QtAdsTitleBarActionVisibility
from borco_pyside.theming import ActionIconThemeHandler, GlyphActionIconThemeHandler
from borco_pyside.widgets import MessageBanner, MessageBannerSeverity, ToolBarStretch
from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, Qt, QUrl, Signal, SignalInstance
from PySide6.QtGui import QAction, QColor, QDesktopServices, QDropEvent, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QToolBar, QWidget, QWidgetAction
from rehuco_core import (
    ASSET_PLUGIN,
    DEFAULT_IMAGE_EXTRACTOR,
    IMAGE_EXTENSIONS,
    REFERENCE_IMAGES_PLUGIN,
    TUTORIAL_PLUGIN,
    TaskQueue,
    backup_path,
    originals_to_back_up,
    read_image_marks,
    staging_origin,
)
from rehuco_core.access import ResourceKey
from rehuco_core.scraping.image_pipeline import MIME_EXTENSIONS, ImageBytes

from ..app_logging import LOG_VIEW_ICON_RESOURCE, build_log_widget, shared_log_bridge
from ..asking_deleter import AskingDeleter
from ..commands import SAVE_DOCUMENT, shared_command_registry
from ..delete_confirmation import confirm_delete
from ..dialogs.rename_holders_dialog import RenameHoldersDialog
from ..fields import FieldsTab, StatefulWidget
from ..fields.type_field import type_label
from ..fields.widgets import (
    CuratingImageLightbox,
    ImageExporter,
    ImageLightbox,
    ImageSelector,
    ImageSource,
    PathImageSource,
    ScreenshotRowsImageSource,
    ThumbnailLoader,
    TypeBadge,
    viewer_mode_for,
)
from ..fields.widgets.image_export import ORIGINAL_FILE_MIME
from ..fields.widgets.overlay_surface import OverlayMode
from ..glyphs import FIND_HOLDERS_GLYPH
from ..logged_banner import LoggedBanner, Notice
from ..recycle_bin_deleter import configured_deleter
from ..resource_events import ResourceEvents
from ..scraping.url_drop import UrlDrop
from ..settings.default_layout_settings import GROUP as DEFAULT_LAYOUT_GROUP
from ..settings.default_layout_settings import DefaultLayoutSettings, shared_default_layout_settings_in
from ..settings.deletion_settings import DeletionKind
from ..settings.excluded_files_settings import shared_excluded_files_settings
from ..settings.image_viewer_settings import ImageViewerSettings, shared_image_viewer_settings
from ..settings.logs_settings import shared_logs_settings
from ..settings.maximized_view import (
    CONTENT_SET,
    CURATED_SET,
    CURATING_SET,
    FOLDER_SET,
    LIGHTBOX_KIND,
    PLAYER_KIND,
    MaximizedView,
)
from ..settings.persistent_settings import staging_folder
from ..settings.reference_images_settings import shared_reference_images_settings
from .active_viewer import ACTIVE_VIEWER
from .catalog_roots import CatalogRoots
from .checksum_actions import ChecksumActions
from .checksum_view import ChecksumView
from .content_images import (
    ContentDisplayFlags,
    ContentImagesModel,
    ContentImagesPanel,
    ContentImagesView,
    ImageCopies,
)
from .conversion_backup_actions import ConversionBackupActions
from .document_fields import EDITOR_IMAGES_TAB, EDITOR_MAIN_TAB, VIEWER_DESCRIPTION_TAB, build_document_form
from .files_view import FilesView
from .image_downloads import ImageDownloads
from .image_scans import ImageScans
from .latest_runner import LatestRunner
from .license_panel import LicensePanel
from .maximized_restore import folder_images, is_wide, relative_key, resolve_key
from .name_suggestion_model import NameSuggestionModel
from .notes_panel import NotesPanel
from .pending_saves import PendingSaves
from .player_view import PlayerView
from .record_moves import RecordMoves
from .rehu_document_image_organizer import RehuDocumentImageOrganizer
from .rehu_document_model import USER_STATE_FIELD_NAMES, RehuDocumentModel
from .save_or_prompt_retry import save_or_prompt_retry
from .scrape_actions import ScrapeActions
from .source_views import OnDiskView, SavePreviewView
from .storage_wait import StorageWait
from .video_tree_view import VideoTreeView
from .waiting_overlay import WaitingOverlay
from .watch_progress_recorder import WatchProgressRecorder
from .web_search_action import WebSearchAction

STATE_DOCK_MANAGER_KEY: Final = "dock_manager"
"""The dock layout (`~borco_pyside.qtads.QtAdsLayout`, #102). Each dock's entry carries its persisting widgets'
own state (`StatefulWidget`), so a dock the layout drops takes nothing else with it. A dock set that differs from
the widget's restores too (#320): a dock the layout names but this document lacks is skipped, and one it never
names is put back hidden where construction puts it."""
STATE_STASHED_SIZES_KEY: Final = "stashed_sizes"
STATE_CURRENT_DOCK_KEY: Final = "current_dock"
STATE_MAXIMIZED_DOCK_KEY: Final = "maximized_dock"
"""The name of the sub-dock filling the document, beside the layout since one is always captured unmaximized (#576).
Not in :meth:`DocumentSubDocks.save_layout_state`: a default layout is no place for it."""
STATE_IMAGE_STRIP_VISIBLE_KEY: Final = "image_strip_visible"
"""Whether this document's maximized image viewer shows its thumbnail row (#161). Read defensively: a
missing value falls back to the shared setting's default."""

DOCUMENTS_LAYOUT_NAMESPACE: Final = DEFAULT_LAYOUT_GROUP
"""The settings group the Documents dock's per-type default layouts sit under (#62, #320) --
``default_layout/<type>``. A host keeping its own set of defaults passes another namespace, so saving a default
there never changes what a document opens into."""

SAVE_ICON_RESOURCE: Final = ":/icons/document_save.svg"
REVERT_ICON_RESOURCE: Final = ":/icons/document_revert.svg"
CONVERT_KEEP_BACKUPS_ICON_RESOURCE: Final = ":/icons/tc_convert_with_backup.svg"
CONVERT_DISCARD_ICON_RESOURCE: Final = ":/icons/tc_convert.svg"
UPGRADE_ICON_RESOURCE: Final = ":/icons/rehu_upgrade.svg"
SAVE_PREVIEW_ICON_RESOURCE: Final = ":/icons/document_save_preview.svg"
ON_DISK_ICON_RESOURCE: Final = ":/icons/document_on_disk.svg"
CHECKSUM_ICON_RESOURCE: Final = ":/icons/document_checksum.svg"
FILES_ICON_RESOURCE: Final = ":/icons/document_file_browser.svg"
CONTENT_IMAGES_ICON_RESOURCE: Final = ":/icons/document_content_reference_images.svg"
PLAYER_ICON_RESOURCE: Final = ":/icons/document_content_tutorials.svg"
TREE_ICON_RESOURCE: Final = ":/icons/document_video_tree.svg"
NOTES_ICON_RESOURCE: Final = ":/icons/document_video_notes.svg"
LICENSE_ICON_RESOURCE: Final = ":/icons/document_license.svg"
DEFAULT_LAYOUT_ICON_RESOURCE: Final = ":/icons/document_default_layout.svg"

SAVE_PREVIEW_DOCK_NAME: Final = "save_preview"
ON_DISK_DOCK_NAME: Final = "on_disk"
LOG_DOCK_NAME: Final = "log"
CHECKSUM_DOCK_NAME: Final = "checksums"
FILES_DOCK_NAME: Final = "files"
CONTENT_IMAGES_DOCK_NAME: Final = "content_images"
STAGE_TREE_NAME: Final = "stage_tree"
STAGE_NOTES_NAME: Final = "stage_notes"
"""Object names of the player's own views of the tree and the notes, whose state is kept apart from the docks'."""

PLAYER_DOCK_NAME: Final = "player"
TREE_DOCK_NAME: Final = "tree"
NOTES_DOCK_NAME: Final = "notes"
LICENSE_DOCK_NAME: Final = "license"
"""Object names of the read-only inspection docks (#111), this resource's own log (#200), its
per-file checksum table (#244), its own folder (#266), its content images (#221) and a tutorial's player (#317);
namespaced apart from the ``viewer:``/``editor:`` docks, and the keys `restore_state` restores their
hidden-by-default visibility under."""

SAVE_PREVIEW_DOCK_TITLE: Final = "Save Preview"
ON_DISK_DOCK_TITLE: Final = "On Disk"
LOG_DOCK_TITLE: Final = "Log"
CHECKSUM_DOCK_TITLE: Final = "Checksums"
FILES_DOCK_TITLE: Final = "Files"
CONTENT_IMAGES_DOCK_TITLE: Final = "Content Images"
PLAYER_DOCK_TITLE: Final = "Player"
TREE_DOCK_TITLE: Final = "Tree"
NOTES_DOCK_TITLE: Final = "Notes"
LICENSE_DOCK_TITLE: Final = "License"
"""Tab titles of the read-only inspection docks (#111) -- the live model serialization (what a Save would
write) and the verbatim on-disk file -- of this resource's own log (#200), of its own folder (#266), of
its content images (#221, #392) and of a tutorial's player (#317)."""

LOG_DOCK_MIN_HEIGHT: Final = 120
CHECKSUM_DOCK_MIN_HEIGHT: Final = 90
FILES_DOCK_MIN_HEIGHT: Final = 140
CONTENT_IMAGES_DOCK_MIN_HEIGHT: Final = 160
PLAYER_DOCK_MIN_HEIGHT: Final = 220
TREE_DOCK_MIN_HEIGHT: Final = 160
NOTES_DOCK_MIN_HEIGHT: Final = 160
LICENSE_DOCK_MIN_HEIGHT: Final = 160
IMAGES_DOCK_MIN_HEIGHT: Final = 200
"""Size floors a splitter drag can't cross, chosen by eye against a real layout so each dock keeps its
header and summary readable rather than being squeezed to a sliver."""

CHANGED_ON_DISK_MESSAGE: Final = (
    "This file was changed outside the app while you have unsaved edits here. "
    "Revert loads the file as it is now and discards them; Save keeps both when the other change "
    "touched only per-user fields, and otherwise lists what differs for you to choose from."
)
"""The notice for a document whose file changed on disk under unsaved edits (#487, #416)."""

CONFLICT_MESSAGE: Final = (
    "This file's details were changed elsewhere since you opened it, so it was not saved. "
    "Save again to compare the two and choose; Revert loads the file as it is now."
)
"""The notice for a document whose last save was refused as a conflict (#416)."""

UNREADABLE_SIDECAR_REMEDY: Final = (
    " That user's state is left out here and the file is never written over; fix or remove it, then Revert."
)
"""What follows the reason a per-user sidecar could not be read (#568, [[data-model#single-file]])."""

OWN_SIDECAR_MESSAGE: Final = (
    "Your own state — rating, flags and learning paths — is read-only until that file is fixed."
)
"""The notice added when the unreadable sidecar is the current user's own: the details stay editable (#568)."""

SAVING_MESSAGE: Final = "Saving…"
"""The notice for a document whose save has been handed to a job and has not come back yet (#497)."""

READING_MESSAGE: Final = "Reading {path}…"
"""The notice for a document waiting for its file to be read, its editors locked until it arrives (#564)."""

WAITING_STORAGE_MESSAGE: Final = "Waiting for the storage of {path} to answer…"
"""The notice for a document a session restored whose storage was asked and has not answered yet (#698)."""

OFFLINE_STORAGE_MESSAGE: Final = (
    "The storage of {path} does not answer. It is asked again while this document is in front, and each time its"
    " tab is shown."
)
"""The notice for a document a session restored whose storage did not answer (#698)."""

STORAGE_WAIT_NOTICES: Final = {
    StorageWait.ASKING: (MessageBannerSeverity.INFO, WAITING_STORAGE_MESSAGE),
    StorageWait.OFFLINE: (MessageBannerSeverity.WARNING, OFFLINE_STORAGE_MESSAGE),
}
"""How the banner says each thing a document's storage is waited for: the row's severity and its message (#698)."""

RESTORING_PLAYER_MESSAGE: Final = "Restoring the player…"
"""What stands in for a maximized player the session remembers, until it can be opened (#698)."""

RESTORING_VIEWER_MESSAGE: Final = "Restoring the image viewer…"
"""What stands in for a maximized image viewer the session remembers, until it can be opened (#698)."""

LEAVE_MAXIMIZED_HINT: Final = "Double-click or press Esc to leave the maximized view."
"""What a view being restored says about getting out of it (#698)."""

GONE_REMEDY: Final = " Nothing is saved until it is back; Revert or closing the document discards the edits."
"""What follows the sentence naming a document's missing file or folder (#497)."""

FIND_HOLDERS_TOOLTIP: Final = "Find what is holding its files"
"""The magnifier on a rename refused over an open handle (#505)."""

UPGRADE_MESSAGE: Final = "This document uses an older format — click the Upgrade button to bring it up to date."
"""The upgrade offer's inline banner message (#89, [[data-model#schema-version]]); names the toolbar
button by the label it actually carries, the same way the banner already names Revert/Convert as *the*
remedy for every lock reason. The specs' own user-facing word for this is "upgrade" -- "migration" stays
the internal name."""

APPLY_DEFAULT_LAYOUT_TOOLTIP: Final = "Apply default layout"
SAVE_DEFAULT_LAYOUT_LABEL: Final = "Save current layout as default for {type}"
RESET_DEFAULT_LAYOUT_LABEL: Final = "Reset default layout for {type}"
"""What the default-layout toolbar action and its two menu entries say (#62); the two entries name the
type whose default they write and clear (#320), since a default is per type."""

TOOLBAR_TITLE: Final = "View"
"""The document toolbar's title -- what a host's own toolbar context menu lists it under."""

TYPE_DOCK_NAMES: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {
        REFERENCE_IMAGES_PLUGIN.key: frozenset({CONTENT_IMAGES_DOCK_NAME}),
        TUTORIAL_PLUGIN.key: frozenset({PLAYER_DOCK_NAME, TREE_DOCK_NAME, NOTES_DOCK_NAME}),
        ASSET_PLUGIN.key: frozenset({LICENSE_DOCK_NAME}),
    }
)
"""The sub-docks each resource type adds to the common shell ([[plugins#dock-shell]], #320), keyed by
the type's main key: a reference pack's Content Images (#221); a tutorial's player (#317); an asset's License
(#688); a collection nothing. [[plugins#core-vs-plugin]] applied to docks -- the viewers, the editors and the
inspection set are every document's, and the rest is the type's own."""


def type_dock_names(layout_type: str) -> frozenset[str]:
    """The object names of the sub-docks ``layout_type`` adds to the common shell (#320).

    :param layout_type: a type's main key, as :attr:`DocumentSubDocks.layout_type` gives it.
    :returns: the type's own dock names; empty for a type declaring none, the empty type, and a type
        whose plugin isn't installed here.
    """
    return TYPE_DOCK_NAMES.get(layout_type, frozenset())


def refuses_drops(model: RehuDocumentModel) -> bool:
    """Whether a document has nowhere for a drop to land: it is locked, still waits for its file (#564) or for its
    storage to answer (#698), or has no local path.

    :param model: the document.
    :returns: the answer.
    """
    return model.locked or model.reading is not None or model.storage_wait is not None or model.path is None


class UrlDropFilter(QObject):
    """Turns a `UrlDrop` landing on the Main Editor dock into a `ScrapeActions.submit`
    ([[acquisition-tooling#drag-drop-aids]], #272).

    **An event filter on the `~PySide6QtAds.CDockWidget` itself, not on its content grid.** A type
    switch or a revert rebuilds the grid wholesale (:meth:`DocumentSubDocks.__rebuild_field_docks`), which
    would drop a filter installed on it; the dock survives every rebuild. Qt's own drag-and-drop
    delivery already does the rest: a widget with ``acceptDrops()`` unset (every plain label, and the
    grid's own background) is skipped in favor of the nearest ancestor that has it set -- which is this
    dock, once :attr:`~PySide6QtAds.CDockWidget.setAcceptDrops` is set on it -- while a child that
    already accepts drops on its own (a `QLineEdit`, by Qt's own default) keeps taking a plain-text drop
    exactly as it always has.

    :param actions: where a recognized drop is submitted.
    :param model: the document, read for :attr:`~.RehuDocumentModel.locked`, :attr:`~.RehuDocumentModel.reading`
        and :attr:`~.RehuDocumentModel.path` -- a locked document, one still waiting for its file (#564), or one
        with no local path, refuses the drop outright rather than queuing a scrape with nowhere to land.
    :param parent: the owner; the filter goes with it.
    """

    def __init__(self, actions: ScrapeActions, model: RehuDocumentModel, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.__actions: Final = actions
        self.__model: Final = model

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt override)
        """See :meth:`QObject.eventFilter`: accept a recognized URL drop, submit it, and stop it from
        reaching the dock's own (nonexistent) drop handling; let anything else through unchanged.

        :param watched: the dock this filter is installed on.
        :param event: the event to inspect.
        :returns: whether the event was consumed here.
        """
        del watched
        if event.type() not in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            return False
        drop_event = cast(QDropEvent, event)
        if refuses_drops(self.__model):
            return False
        drop = UrlDrop.parse(drop_event.mimeData())
        if drop is None:
            return False
        drop_event.acceptProposedAction()
        if event.type() == QEvent.Type.Drop:
            self.__actions.submit(drop)
        return True


RENDERER_TAINT_FORMAT: Final = 'application/x-qt-windows-mime;value="chromium/x-renderer-taint"'
"""Chromium's only drop-carried hint of where an image or a selection came from -- the source page's
origin, scheme and host only, never the full path ([[acquisition-tooling#drop-source-url]], §15.1.1).
Present on every Chromium image drop tried; absent from Firefox and from an address-bar drag."""


class ImageDropFilter(QObject):
    """Turns anything dropped on the Images sub-dock into an acquired screenshot
    ([[acquisition-tooling#drag-drop-aids]], #73).

    The same `~PySide6QtAds.CDockWidget`-level event filter idiom `UrlDropFilter` uses, and for the same
    reason: this dock survives a type switch or a revert's wholesale grid rebuild, a filter installed on
    its content would not. Tried in order -- the first that matches wins:

    1. every local file (``file:`` in ``text/uri-list``) with a recognized image extension, read and
       written synchronously -- a multi-file drop acquires every one of them, as one batch;
    2. a drop carrying its own ``image/*`` data, written synchronously from those bytes;
    3. an ``http(s)`` link, not a selection (the same reading
       `~rehuco_agent.scraping.url_drop.UrlDrop.parse` does for the
       Main Editor) whose own path also carries a recognized image extension, downloaded through
       :attr:`__image_downloads`;
    4. any other recognized ``http(s)`` URL, and every selection, read as a **page** -- a selection's own
       ``text/html`` scraped as that page rather than fetched again, exactly as the Main Editor scrapes
       one ([[acquisition-tooling#drag-drop-aids]]) -- and scraped for its images through
       :meth:`~rehuco_agent.documents.image_downloads.ImageDownloads.submit_page` -- so a resource's
       screenshots can be re-fetched from their source page (a redesign, a fixed link, a higher-resolution
       asset) without a scrape's fields or description touching the ``.rehu`` at all.

    **A record's own screenshots are never acquired again** (#395). Dragging one -- from its strip, its images
    editor, a lightbox, or a file manager -- onto its own Images dock would add a numbered copy of an image the set
    already holds. A drop is declined when the file it really is -- the original a drag out of this app names
    (:data:`~rehuco_agent.fields.widgets.image_export.ORIGINAL_FILE_MIME`), else the dropped file itself -- is one of
    the screenshots this record's scanner lists: in its folder, and named as *its* screenshots are. Anything else is
    acquired as before: an image out of the pack's archive, a screenshot of **another** record (including one beside
    this one in the same folder), a file from anywhere. Decided once per drag, when it enters, so a drag over the dock
    does not read the folder at every move.

    **A link and an image are told apart by extension, not by drop shape.** Both reach Qt as a plain
    ``text/uri-list`` URL with nothing else distinguishing them ([[acquisition-tooling#drop-source-url]],
    §15.1.1), so the one signal available is the URL's own path -- a recognized image suffix takes case
    3, anything else (including no suffix at all) takes case 4. A selection is always case 4, whatever its
    URL: it carries markup of its own, and that markup is the page. Parsing an arbitrary page for image
    *candidates* and letting the user pick among them is the picker's job (#275), not this filter's:
    every image case 4 finds is downloaded outright, the same as a scrape's own images already are.

    :param image_downloads: where a recognized drop is written or submitted.
    :param model: the document, read for :attr:`~.RehuDocumentModel.locked`, :attr:`~.RehuDocumentModel.reading`
        and :attr:`~.RehuDocumentModel.path` -- a locked document, one still waiting for its file (#564), or one
        with no local path, refuses the
        drop outright.
    :param parent: the owner; the filter goes with it.
    """

    def __init__(
        self, image_downloads: ImageDownloads, model: RehuDocumentModel, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.__image_downloads: Final = image_downloads
        self.__model: Final = model
        self.__own: frozenset[str] | None = None
        """This record's own screenshots, as they stood when the drag over the dock entered it (#395), by their
        normalized paths; ``None`` before any drag has."""

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt override)
        """See :meth:`QObject.eventFilter`: accept a recognized image drop, act on it, and stop it from
        reaching the dock's own (nonexistent) drop handling; let anything else through unchanged.

        :param watched: the dock this filter is installed on.
        :param event: the event to inspect.
        :returns: whether the event was consumed here.
        """
        del watched
        if event.type() not in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            return False
        drop_event = cast(QDropEvent, event)
        if refuses_drops(self.__model):
            return False
        data = drop_event.mimeData()
        if event.type() == QEvent.Type.DragEnter or self.__own is None:
            self.__own = self.__own_screenshots()
        local_files = self.__local_files(data)
        if self.__is_own_drag(data, local_files):
            drop_event.ignore()
            return True
        local_files = [file for file in local_files if self.__path_key(file) not in self.__own]
        image_bytes = None if local_files else self.__image_bytes(data)
        drop = None if local_files or image_bytes is not None else UrlDrop.parse(data)
        if not local_files and image_bytes is None and drop is None:
            return False
        drop_event.acceptProposedAction()
        if event.type() == QEvent.Type.Drop:
            if local_files:
                self.__image_downloads.acquire_local(local_files)
            elif image_bytes is not None:
                self.__image_downloads.acquire_local([image_bytes])
            elif drop is not None:  # pragma: no branch -- the guard above already excludes all-None
                if drop.fragment is None and self.__looks_like_image(drop.url):
                    self.__image_downloads.submit(drop.url, self.__referrer(data))
                else:
                    self.__image_downloads.submit_page(drop)
        return True

    @staticmethod
    def __path_key(path: Path) -> str:
        """A path as screenshots are compared by: absolute, and in the file system's own case rules.

        :param path: the file.
        :returns: the key.
        """
        return os.path.normcase(os.path.abspath(path))

    def __own_screenshots(self) -> frozenset[str]:
        """The files this record's scanner lists as its screenshots, numbered or pattern-matched (#395).

        :returns: their keys; empty with no scanner.
        """
        scanner = self.__model.image_scanner
        return frozenset(self.__path_key(path) for path in scanner.files()) if scanner is not None else frozenset()

    def __is_own_drag(self, data: QMimeData, local_files: list[Path]) -> bool:
        """Whether a drag is of nothing but this record's own screenshots, so a drop would only duplicate them (#395).

        A drag out of this app names the file the image really is (:data:`ORIGINAL_FILE_MIME`), because the file it
        carries is a staged copy; any other drag is judged by the files it carries. A multi-file drop that holds one
        of them and something else is not declined: the other files are acquired, and this one left out.

        :param data: the drag's mime data.
        :param local_files: the recognized image files it carries.
        :returns: whether it is to be declined.
        """
        own = self.__own or frozenset()
        if data.hasFormat(ORIGINAL_FILE_MIME):
            return self.__path_key(Path(bytes(data.data(ORIGINAL_FILE_MIME).data()).decode())) in own
        return bool(local_files) and all(self.__path_key(file) in own for file in local_files)

    @staticmethod
    def __local_files(data: QMimeData) -> list[Path]:
        """Every ``file:`` URL in ``data`` with a recognized image extension (#73).

        A multi-file drop -- several images selected in a file manager and dropped together -- acquires
        every one of them, not only the first.

        :param data: the drop's mime data.
        :returns: the local paths, in the drop's own order; empty when none match.
        """
        if not data.hasUrls():
            return []
        files: list[Path] = []
        for url in data.urls():
            if url.isLocalFile():
                candidate = Path(url.toLocalFile())
                if candidate.suffix.lower() in IMAGE_EXTENSIONS:
                    files.append(candidate)
        return files

    @staticmethod
    def __image_bytes(data: QMimeData) -> ImageBytes | None:
        """The drop's own ``image/*`` payload, if it carries one this pipeline recognizes.

        :param data: the drop's mime data.
        :returns: the raw bytes and the mime type they were read under, or ``None``.
        """
        for mime_type in MIME_EXTENSIONS:
            if data.hasFormat(mime_type):
                return ImageBytes(data=bytes(data.data(mime_type).data()), mime_type=mime_type)
        return None

    @staticmethod
    def __looks_like_image(url: str) -> bool:
        """Whether ``url``'s own path carries a recognized image extension -- case 3 rather than case 4
        of the class docstring's list.

        :param url: the dropped URL.
        :returns: whether it looks like an image rather than a page.
        """
        return Path(urlsplit(url).path).suffix.lower() in IMAGE_EXTENSIONS

    @staticmethod
    def __referrer(data: QMimeData) -> str | None:
        """The source page's origin, if Chromium's own drop-carried hint names one
        ([[acquisition-tooling#drop-source-url]], §15.1.1).

        :param data: the drop's mime data.
        :returns: the origin URL, or ``None`` when the drop carries no such hint (every Firefox drop,
            and Chromium's own address-bar drag) or it does not decode into one.
        """
        if not data.hasFormat(RENDERER_TAINT_FORMAT):
            return None
        origin = bytes(data.data(RENDERER_TAINT_FORMAT).data()).decode("utf-8", errors="replace").strip("\x00").strip()
        return origin if origin.startswith(("http://", "https://")) else None


@dataclass(frozen=True)
class SubDockHost:
    """What the owner of a dock manager lends a document's `DocumentSubDocks` (#380).

    One per manager, and reused across every `DocumentSubDocks` built into it: `DocumentWidget` builds
    one and keeps it, and a Documents preview (#39) builds a fresh set into it each time it shows another
    document. All of it is the manager's own rather than the document's -- the focus
    tracker and the maximize toggle are per manager, the banner sits where the host's layout puts it --
    so a teardown leaves every part of it in place for the next document.
    """

    widget: QWidget
    """What the document's keyboard actions are added to -- so a command scoped to the focused document
    (`CommandScope.DOCUMENT_FOCUSED`, #41) fires only from within it -- and what its maximized image
    viewers and its dialogs open over."""

    dock_manager: QtAds.CDockManager
    """The manager the sub-docks are built into."""

    tracker: QtAdsFocusTracker
    """The manager's focus tracker, whose current dock rides the layout blob."""

    maximize_handler: QtAdsMaximizeHandler
    """The manager's maximize toggle (#341): undone for every layout capture, and on every dock toggle."""

    banner: MessageBanner
    """The inline notice strip the document's banner rows go to."""


# one cohesive thing, a document's docks, already far past the line cap for it: what its host asks of them is all here
class DocumentSubDocks(QObject):  # pylint: disable=too-many-instance-attributes,too-many-public-methods
    """One open document's **viewers** and **editors**, each in its own sub-dock
    ([[plugins#viewer-editor-both]]), with the document toolbar over them -- built into the dock manager
    a `SubDockHost` lends (#380).

    Every dock is built once, from the same :class:`RehuDocumentModel`, and stays live regardless of
    which are currently visible -- toggling a dock only hides/shows it, so an edit in the (possibly
    hidden) editor still reaches the (possibly hidden) viewer through the model's signals, making
    "both" work even when only one is on screen. A document **opens as a reader** (#299): the two
    viewer docks -- Main View on the left, Description View on the right -- are the only ones shown,
    with the editors and the inspection set hidden behind their toolbar toggles -- except a **type-less**
    document, a resource about to be filled in, which opens on the Main Editor alone (#354). The dock **set** is
    the common shell plus whatever the resource's type declares (:data:`TYPE_DOCK_NAMES`, #320),
    decided **once**, when the type is first known -- at construction, or at the deferred first read
    of a session-restore placeholder (#66) -- and swapped by a later type switch, which applies no
    layout unless it leaves the empty type (#354); a default layout is saved per type, the empty type
    included, under the namespace the host names, and a restore tolerates a blob written against
    another set. Carries the closed-dock-size workaround
    ([[packaging-deployment#qml-regression]]): `CDockManager.splitterSizes` are stashed on
    ``viewToggled(False)`` -- confirmed, against this QtAds version, to still fire with the area at
    its pre-hide size, unlike ``closeRequested`` (never emitted by a toggle-hide; that signal is
    for the ``CustomCloseHandling`` close-button flow `DocumentsDock` uses instead) -- and
    re-applied on ``viewToggled(True)``, since QtAds does not otherwise restore a closed dock's size.
    Also carries the save action (the platform save shortcut, e.g. ``Ctrl+S``), since #7's per-file
    save button/shortcut ([[data-model#write-integrity]]) has no other home in the dock shell, and a
    revert action that re-reads the document from disk (#41). Save is enabled only while the model is
    :attr:`~RehuDocumentModel.dirty` -- there is nothing to save otherwise. Revert is enabled once the
    document is :attr:`~RehuDocumentModel.saved_on_disk` -- it is also how a clean document picks up a
    change made outside this app, not just how a dirty one discards in-memory edits -- but stays
    **disabled until the document has been saved** (#147): there is nothing on disk to revert to, and
    reverting the not-yet-written path would replace the editable document with a locked ``MISSING``
    stub, discarding the edits. The editor docks' content is disabled outright
    while the model is :attr:`~RehuDocumentModel.locked` ([[data-model#schema-version]]) -- a file-wide
    or active-block ``format_version`` newer than this build understands ([[plugins#plugin-blocks]], #81),
    so editing isn't safe.

    While viewing a legacy ``.tc`` (:attr:`~RehuDocument.legacy_tc`,
    [[acquisition-tooling#tc-to-rehu]]), Save and Revert are hidden -- there is nothing to save, and
    Revert would try to re-parse the ``.tc`` path as JSON and raise -- and two convert actions take
    their place instead, each running :meth:`~RehuDocumentModel.convert`'s safe-replace sequence. On
    success the model swaps in the converted, unlocked document in place: the same toolbar swap runs
    in reverse (Save/Revert reappear, the convert actions hide) and the dock's lock marker drops, with
    no new dock and no reload round-trip.

    A clean document whose file on disk predates :data:`~rehuco_core.CURRENT_FORMAT_VERSION`, its active
    plugin block's own version ([[plugins#plugin-blocks]], #81), or both
    (:attr:`~RehuDocumentModel.upgradable`, #89) gets the same treatment as a legacy ``.tc``: Save
    hides and :attr:`upgrade_action` takes its place, since the meaningful write action on a clean,
    older-format document is the upgrade, not a no-op Save. Saving is what upgrades a document
    (:meth:`RehuDocumentModel.save`'s own docstring), so the swap runs in reverse the moment the
    document is no longer clean-and-old, whether from this action, an ordinary Save once dirtied, or a
    successful Revert. The inline notice banner also gets a row for it, same as every lock reason --
    message-only, since the remedy already sits right above the strip.

    A rename that fails (:attr:`~RehuDocumentModel.rename_error`, #162) reports through that same
    strip, as an **error** row: the resource is untouched and its editor's path field still offers
    every other name, so there is nothing to interrupt the user with a modal for.

    **The model can outlive this object** (#375) -- a registry holds it while any view does -- so a host
    that moves on to another document calls :meth:`teardown`, which lets go of the model and the
    process-wide settings synchronously and takes every dock, action and the toolbar back out of the host,
    leaving its manager ready for the next document's sub-docks.

    :param model: the reactive view-model this document's docks bind to.
    :param host: the manager to build into, and the rest of what its owner lends.
    :param layout_namespace: the settings group this document's per-type default layouts are saved
        under -- :data:`DOCUMENTS_LAYOUT_NAMESPACE` for a Documents dock, another for a host keeping a
        set of its own.
    :param task_queue: the app-wide queue this document's slow work goes on; ``None`` offers no such work.
    :param resource_events: the app's file announcements (#376), which the Files sub-dock follows; ``None``
        leaves it following only this document's own.
    :param pending_saves: the window's save jobs, which Save hands this document's edits to (#497); ``None`` saves
        here and waits.
    :param catalog_roots: the open catalog's roots, which the path row reads its root's place from (#579); ``None``
        offers none.
    :param parent: optional Qt parent.
    """

    status_message: Signal = Signal(str)
    """Re-emits a field's transient status message (the ``authors`` viewer's hovered-link URL, a
    `StatusReporter`) so the host above can route it -- an empty string clears the bar. Nothing here
    drives a status bar of its own: the host is embedded in a dock, three managers down, so the message
    bubbles up through it -- ``DocumentWidget`` -> ``DocumentsDock`` -> ``MainWindow`` -- to the genuine
    top-level window instead."""

    filter_requested: Signal = Signal(str)
    """Re-emits a field's clicked ``filter://`` link (an ``authors`` viewer's name, a `FilterRequester`) up the same
    ``DocumentWidget`` -> ``DocumentsDock`` -> ``MainWindow`` hop :attr:`status_message` makes, to the window that
    hands it to the Root Catalog ([[plugins#filter-urls]])."""

    task_requested: Signal = Signal(int)
    """The path row's task button was clicked (#741): relays the task's serial up the same hop, to the window that
    shows it in the Tasks dock."""

    task_menu_requested: Signal = Signal(int, QPoint)
    """That button's menu was asked for: relays the task's serial and the global position, as :attr:`task_requested`."""

    maximized_restored: Signal = Signal(object)
    """Emitted with the overlay of a maximized view a session remembered, just reopened, for the area to stack."""

    tools_requested: Signal = Signal()
    """Relays the player's request to set up the FFmpeg libraries up the same ``DocumentWidget`` -> ``DocumentsDock``
    -> ``MainWindow`` hop :attr:`status_message` makes, to the window that opens the Tools page (#580)."""

    record_activated: Signal = Signal(object)
    """Relays another resource's record, double-clicked in this document's Files sub-dock (#266), up to
    the window that knows how to open one.

    The same hop :attr:`status_message` makes, and for the same reason: opening a resource is the
    window's act -- it resolves the path, reveals the documents area and remembers the file in ``Open
    recents`` -- so a sub-dock three managers down reports rather than reaches. Typed as plain
    ``object`` (Python-object marshaling) for the reason ``DocumentsDock``'s own object-typed signals
    document."""

    def __init__(  # pylint: disable=too-many-statements,too-many-arguments
        self,
        model: RehuDocumentModel,
        host: SubDockHost,
        *,
        layout_namespace: str = DOCUMENTS_LAYOUT_NAMESPACE,
        task_queue: TaskQueue | None = None,
        resource_events: ResourceEvents | None = None,
        pending_saves: PendingSaves | None = None,
        catalog_roots: CatalogRoots | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.__model: Final = model
        self.__host: Final = host
        self.__pending_saves: Final = pending_saves
        self.__dock_manager: Final = host.dock_manager
        self.__tracker: Final = host.tracker
        self.__maximize_handler: Final = host.maximize_handler
        self.__banner: Final = host.banner
        self.__layout_namespace: Final = layout_namespace
        self.__resource_events: Final = resource_events

        self.__connections: Final[list[tuple[SignalInstance, Callable[..., object]]]] = []
        """Every connection made here on something that outlives this object -- the model (#375) and the
        process-wide settings -- so :meth:`teardown` severs them at once rather than when Qt gets round
        to deleting this object."""

        self.__image_viewer: ImageLightbox | None = None
        """This document's maximized image viewer while one is open (#160), so becoming the current
        document can hand it the keyboard -- see :meth:`take_focus`."""

        self.__thumbnail_loader: Final = ThumbnailLoader(self, workers=DEFAULT_IMAGE_EXTRACTOR.workers)
        """The one decode pool this document's lazy thumbnail surfaces share (#221): the Content Images
        grid and every lightbox row it opens. Per document rather than per surface, so a thumbnail the
        grid decoded is the one the lightbox's row paints. As wide as the extractor is, whose turns a pack's
        thumbnails wait for (#804)."""

        self.__image_exporter: Final = ImageExporter(
            staging_folder(),
            self.__staging_origin,
            self.__record_folder,
            lambda: shared_reference_images_settings().analysis.exports_redacted,
        )
        """What stages an image dragged or copied out of this document (#395) -- from the Content Images grid and
        from every lightbox it opens, named by this resource whichever surface it left from."""

        self.__viewer_set = CURATED_SET
        """Which set the open viewer navigates, which is what a session remembers it by (#576)."""

        self.__held_view: MaximizedView | None = None
        """The maximized view the session remembers, until what it needs is there ([[plugins#session-restore]]); what
        :meth:`capture_maximized` says until then, so quitting first loses nothing."""

        self.__held_record: ResourceKey | None = None
        """The record :attr:`__held_view` is of: a preview moving on lets go of it."""

        self.__waiting_overlay: WaitingOverlay | None = None
        """What stands on :attr:`__held_view`'s surface while the document waits for its storage, and from then until
        the view opens (#698)."""

        self.__held_set_asked = False
        """Whether a held view's set has been asked for: a folder no dock lists, or content images no dock reads."""

        self.__held_folder_lister: Final = LatestRunner(self)
        self.__held_folder_lister.read.connect(self.__on_held_folder_listed)

        self.__viewer_follows_curation = True
        """Whether an open maximized viewer is showing the **curated** set, and so is re-pointed when
        that set changes (#161) -- as opposed to a folder's images from the Files sub-dock (#266), which
        a curation edit says nothing about. Without this, unchecking a screenshot while a folder viewer
        was up would silently swap its whole set for the strip's."""

        self.__curation_selector: ImageSelector | None = None
        """The screenshots editor an open **curating** viewer was opened from (#370), and so the one
        whose rows re-point it and whose actions carry out its requests; ``None`` while the open viewer,
        if any, came from anywhere else."""

        self.__curated_images: list[Path] = []
        """This document's current curated screenshot set ([[data-model#image-meanings]]), kept in step
        with the viewer strip's own by the `ImageActivator` contract's ``curated_images_changed`` (#161).
        What a maximized viewer opens against, and what an open one is re-pointed at."""

        self.__image_strip_visible: bool | None = None
        """Whether this document's maximized viewer shows its thumbnail row (#161), or ``None`` while
        this document has never been told either way. **Per document**, and persisted with the dock
        layout (:meth:`save_state`) rather than in the shared settings: it is a view state of this
        document, like which tabs are open, so one document showing the row must not decide it for
        every other. ``None`` resolves against the shared setting **at the moment a viewer opens**, not
        at construction, so a document that has never shown a row still follows a default the user
        changes while it sits open."""

        self.__follow_image_settings(shared_image_viewer_settings())
        self.__follow_analysis_settings()

        self.__log_scope: Hashable | None = None
        """What this document's log surface is currently attached under -- its path, or ``None`` while it
        has none ([[appendices.logging#scopes]]). Held rather than re-read off the model, because a path
        change has to detach the sink from the value it was attached with, not the new one (#200)."""

        self.__log_widget: Final = build_log_widget(limit=shared_logs_settings().effective_resource_limit)
        """This resource's own log surface, built before the docks that host it."""

        self.__stashed_sizes: Final[dict[str, list[int]]] = {}
        self.__restoring_layout = False

        # the rename-suggestion compute model is built once and reused across every form rebuild, not
        # rebuilt with the form: its notify-signal subscriptions on the model last its whole life, so a
        # fresh one per type switch/revert would leak a set that never disconnects (#149). Parented to this
        # object, not the model: the model may outlive this view (#375), and one left on it per view would
        # pile up there for as long as any holder kept it.
        self.__name_suggestions: Final = NameSuggestionModel(model, catalog_roots, parent=self)
        # the whole field composition (location + images + record fields + unknown fallbacks) is
        # authored in document_fields; this object only hosts the resulting docks. The form is retained
        # (not discarded after building) so its fields outlive the widgets they built -- a field's
        # binding connections (Field.bind_external) are cleared when its widgets are destroyed, which
        # needs the field still alive at that moment (a form rebuild on a type switch/revert).
        # built once and shared with ImageDownloads below (#73): both are stateless writers of the same
        # directory, so one instance covers the curation editor's reorders/removals and an acquisition's
        # writes alike, rather than the form minting a second, redundant one of its own
        self.__image_organizer: Final = RehuDocumentImageOrganizer(model)
        # a move to a root's place that verifies or copies runs on the queue (#339): with none, only the record's own
        # root's place is offered, and moved by a rename
        self.__record_moves: Final = RecordMoves(model, task_queue, self) if task_queue is not None else None
        self.__form = build_document_form(
            model,
            name_suggestions=self.__name_suggestions,
            image_organizer=self.__image_organizer,
            record_moves=self.__record_moves,
            on_task_requested=self.task_requested.emit,
            on_task_menu_requested=self.task_menu_requested.emit,
        )
        # a field that reports a transient status message (the authors viewer's hovered-link URL, a
        # StatusReporter) emits it rather than reaching for the status bar itself; collect those and
        # bubble them up through status_message, which the host relays on to MainWindow's real bar.
        self.__form.connect_status_messages(self.status_message)
        self.__form.connect_filter_requests(self.filter_requested)
        # a clicked screenshot opens maximized here, not in the field that reported it: only this layer
        # knows the document the viewer belongs to, and it is the one that reads the user's surface
        # preference (#160)
        self.__form.connect_image_export(self.__image_exporter)
        self.__form.connect_image_activations(self.__on_image_activated, self.__on_curated_images_changed)
        # and a screenshot double-clicked in the images editor, over every row of it (#370)
        self.__form.connect_image_curations(self.__on_curation_viewer_requested, self.__on_curation_rows_changed)
        # sever the current form's long-lived-signal connections when this object is destroyed without a
        # teardown -- with its host -- so no field's lambda outlives it (the field itself is retained via
        # self.__form, so it is still alive to be cleared). Rebuilds clear the outgoing form themselves
        # (__rebuild_field_docks), and so does teardown. A lambda, not a bound method: Qt drops a connection
        # whose *receiver* is the object being destroyed, so a slot on self would never fire on its own
        # destruction -- and it must re-read self.__form, which a rebuild may have replaced. Recorded, so a
        # teardown -- which clears the form itself -- leaves nothing behind on this object either (#39). Its fields
        # are deleted then too, as a teardown deletes them, rather than left to the cyclic collector (#529).
        self.__connect(self.destroyed, lambda: self.__release_form())  # pylint: disable=unnecessary-lambda
        # one dock per FieldsTab, in two areas: Main View leads the left one with the editor tabs behind
        # it, Description View holds the right one where the single Viewer dock sat before the split
        # (#299). The editors are built first so the left area exists for Main View to stack into, and
        # hidden right after: a document opens as a **reader** -- the two viewers side by side and
        # nothing else -- with every editor one toolbar toggle away, the same way the inspection docks
        # have always started hidden (a type-less document is laid out otherwise once every dock
        # exists, #354). A user who wants the editors up at open saves that as their
        # default layout (#62), which `DocumentsDock` applies to every document with none of its own.
        self.__editor_docks: Final = self.__add_docks(
            self.__form.make_editor(model),
            "editor",
            QtAds.LeftDockWidgetArea,
            min_heights={EDITOR_IMAGES_TAB: IMAGES_DOCK_MIN_HEIGHT},
        )
        self.__viewer_docks: Final = self.__add_viewer_docks(self.__form.make_viewer(model))
        for editor_dock in self.__editor_docks.values():
            self.__hide_dock(editor_dock)
        self.__save_preview_dock, self.__on_disk_dock = self.__add_inspection_docks(model)
        self.__log_dock: Final = self.__add_log_dock(model)
        self.__checksum_dock: QtAds.CDockWidget | None = None

        # every action is parented to the host's widget, not to this object: the router (#345) reads an
        # action's parent to tell which document it belongs to, so it must lie in the host's widget tree
        self.__save_action: Final = QAction("&Save", host.widget)
        # scoped to the host's own subtree, so only the focused document's Save fires
        # (`CommandScope.DOCUMENT_FOCUSED`, #41)
        shared_command_registry().bind(self.__save_action, SAVE_DOCUMENT.id)
        ActionIconThemeHandler(self.__save_action, SAVE_ICON_RESOURCE)
        self.__save_action.triggered.connect(self.__on_save_triggered)

        self.__revert_action: Final = QAction("&Revert", host.widget)
        ActionIconThemeHandler(self.__revert_action, REVERT_ICON_RESOURCE)
        # recorded: the action outlives a teardown until its deferred delete, and must not revert the model
        # it was built for in that gap -- a preview dock has moved on to another document by then (#39)
        self.__connect(self.__revert_action.triggered, model.revert)
        # disabled until the document has been saved to disk: there is nothing on disk to revert to, and
        # reverting a not-yet-written path would replace the editable document with a locked MISSING stub,
        # silently discarding the edits (#147). The first save sets saved_on_disk and re-enables it.
        self.__revert_action.setEnabled(self.__revert_enabled())
        self.__connect(model.saved_on_disk_changed, self.__on_saved_on_disk_changed)  # type: ignore[attr-defined]

        self.__convert_keep_backups_action: Final = QAction("Convert, &Keep Backups", host.widget)
        ActionIconThemeHandler(self.__convert_keep_backups_action, CONVERT_KEEP_BACKUPS_ICON_RESOURCE)
        self.__convert_keep_backups_action.triggered.connect(lambda: self.__on_convert_triggered(keep_backups=True))

        self.__convert_discard_originals_action: Final = QAction("Convert, &Discard Originals", host.widget)
        self.__convert_discard_originals_action.setIcon(QIcon(CONVERT_DISCARD_ICON_RESOURCE))
        self.__convert_discard_originals_action.triggered.connect(
            lambda: self.__on_convert_triggered(keep_backups=False)
        )

        self.__upgrade_action: Final = QAction("&Upgrade", host.widget)
        ActionIconThemeHandler(self.__upgrade_action, UPGRADE_ICON_RESOURCE)
        # save() upgrades a stale-on-disk document as a side effect of writing it -- there is no
        # separate migrate call (RehuDocumentModel.upgradable's own docstring), so the upgrade shares
        # the Save action's own failing-save guard (#146)
        self.__upgrade_action.triggered.connect(self.__on_save_triggered)

        self.__save_action.setEnabled((model.dirty or bool(model.pending_save)) and model.reading is None)
        self.__connect(model.dirty_changed, self.__on_dirty_changed)  # type: ignore[attr-defined]
        self.__connect(model.pending_save_changed, self.__on_dirty_changed)  # type: ignore[attr-defined]

        # the two checksum actions exist only where there is a queue to put their work on (#204): a
        # gigabyte-scale hash never runs inline, so a document built without one -- a test, or any host
        # that has no queue -- offers neither rather than offering something that would block it.
        # Built before the first __banner_notices call below, which asks them what the last run found.
        self.__checksums: Final = ChecksumActions(model, task_queue, self) if task_queue is not None else None
        if self.__checksums is not None:
            self.__checksums.finding_changed.connect(self.__on_checksum_finding_changed)
            self.__checksums.scheduled_changed.connect(self.__on_checksum_finding_changed)
            # the per-file dock exists only where the actions do, for the same reason they do: it is a
            # surface for enqueuing runs, and a document built with no queue has nothing to enqueue onto
            self.__checksum_dock = self.__add_checksum_dock(model, self.__checksums)

        # built before the Files dock and the type's docks, which a tutorial's player records through (#317)
        self.__watch_progress: Final = WatchProgressRecorder(model, self)

        # unlike the checksum dock, this one exists whatever the document was built with: a folder is a
        # folder with no queue in sight, and only the one row that enqueues a verify goes quiet (#266)
        self.__files_dock: Final = self.__add_files_dock(model, self.__checksums)

        # offered by a reference pack's Content Images dock (#323), and like the checksum pair only with a queue;
        # kept here rather than with the dock, which a type change removes and builds again
        self.__image_scans: Final = ImageScans(model, task_queue, self) if task_queue is not None else None
        if self.__image_scans is not None:
            self.__image_scans.scan_stopped.connect(self.__on_image_scan_stopped)

        # the type's own docks come last, after the whole common shell (#320): today only a reference
        # pack's Content Images (#221), the one place its archives' images can be looked at. They follow
        # the type: a switch swaps them for the new type's, and a pending placeholder (#66) has no type
        # yet, so its set is completed at its first read (__rebuild_type_docks) -- which is why none of
        # these is Final
        self.__content_images_model: ContentImagesModel | None = None
        self.__content_images_read_in_load = False
        self.__content_images_kept = False
        """Whether what is seen of the images listed is kept beside the record (#804): it may be written."""
        self.__content_images_id = ""
        """The id of the record they are listed for: a preview that moved on shows another by the time its scan is
        queued."""
        self.__content_images_view: ContentImagesView | None = None
        self.__content_images_dock: QtAds.CDockWidget | None = None
        self.__player_view: PlayerView | None = None
        self.__player_dock: QtAds.CDockWidget | None = None
        self.__tree_view: VideoTreeView | None = None
        self.__notes_panel: NotesPanel | None = None
        self.__license_panel: LicensePanel | None = None
        self.__license_dock: QtAds.CDockWidget | None = None
        self.__awaiting_type = model.pending
        self.__type_docks: dict[str, QtAds.CDockWidget] = self.__add_type_docks(type_dock_names(self.layout_type))
        # the archives are found relative to the path, so a path change re-enumerates them; connected
        # once here rather than by the dock that needs it, which a type change removes and rebuilds
        self.__connect(model.path_changed, self.__on_content_images_path_changed)  # type: ignore[attr-defined]
        if self.__record_moves is not None:
            self.__record_moves.pending_changed.connect(self.__on_record_move_changed)

        # unlike the checksum pair, these need no queue: both operations are a handful of renames over
        # one directory, run inline the way `RehuDocumentModel.convert` -- their exact mirror -- is
        # (#193). Built before the first __banner_notices call below, which asks what they found. Parented
        # to the host's widget, which its confirmations open over -- so teardown deletes it by hand.
        self.__conversion_backups: Final = ConversionBackupActions(model, host.widget)
        self.__conversion_backups.changed.connect(self.__on_conversion_backups_changed)

        # what a scraped image, or an image dropped directly on the images sub-dock, is downloaded and
        # written to disk through (#73). Built before ScrapeActions, which hands every scraped image's
        # URL over to it, and before the first __banner_notices call below, which asks what it found.
        self.__image_downloads: Final = ImageDownloads(model, self.__image_organizer, parent=self)
        self.__image_downloads.changed.connect(self.__on_image_download_notice_changed)
        # an acquisition writing into an occupied slot backs the file already there up first (#73),
        # which is not a seam ConversionBackupActions.refresh already runs at on its own -- it reacts
        # to a path change, a save or a lock-reason change, none of which this is
        self.__image_downloads.acquired.connect(self.__conversion_backups.refresh)

        # a URL (or a selection carrying one) dropped on the Main Editor dock queues a scrape and applies
        # its result as an ordinary dirty edit ([[acquisition-tooling#drag-drop-aids]], #272). Built
        # before the first __banner_notices call below, which asks what it found.
        self.__scrapes: Final = ScrapeActions(model, self.__image_downloads, parent=self)
        self.__scrapes.changed.connect(self.__on_scrape_notice_changed)
        main_editor_dock: QtAds.CDockWidget = self.__editor_docks[EDITOR_MAIN_TAB]
        main_editor_dock.setAcceptDrops(True)  # pylint: disable=no-member
        self.__url_drop_filter: Final = UrlDropFilter(self.__scrapes, model, self)
        main_editor_dock.installEventFilter(self.__url_drop_filter)  # pylint: disable=no-member

        # anything dropped directly on the images sub-dock ends as a screenshot too
        # ([[acquisition-tooling#drag-drop-aids]], #73): a local file or image data is written
        # synchronously, an image URL goes through the same ImageDownloads a scrape's images do
        images_dock: QtAds.CDockWidget = self.__editor_docks[EDITOR_IMAGES_TAB]
        images_dock.setAcceptDrops(True)  # pylint: disable=no-member
        self.__image_drop_filter: Final = ImageDropFilter(self.__image_downloads, model, self)
        images_dock.installEventFilter(self.__image_drop_filter)  # pylint: disable=no-member

        # the same action on every rebuild of a refused rename's row, as `MessageBannerRow` asks (#505). Built
        # before the first __banner_notices call below, which offers it
        self.__find_holders_action: Final = QAction(FIND_HOLDERS_TOOLTIP, host.widget)
        self.__find_holders_action.setToolTip(FIND_HOLDERS_TOOLTIP)
        GlyphActionIconThemeHandler(self.__find_holders_action, FIND_HOLDERS_GLYPH.codepoint, FIND_HOLDERS_GLYPH.family)
        self.__find_holders_action.triggered.connect(self.__on_find_holders)

        self.__set_editors_locked(self.__editors_locked())
        self.__update_write_action_visibility()
        # the strip's records go to this document's own log, under its path (#709); a child of the host's banner,
        # which outlives this sub-dock set, so teardown deletes it
        self.__logged_banner: Final = LoggedBanner(
            self.__banner, lambda: self.__log_widget, self.__reveal_log_dock, lambda: self.__model.path
        )
        self.__show_banner()
        self.__connect(model.lock_reasons_changed, self.__on_lock_reasons_changed)  # type: ignore[attr-defined]
        self.__connect(model.unreadable_sidecars_changed, self.__on_sidecars_changed)  # type: ignore[attr-defined]
        self.__connect(model.user_state_locked_changed, self.__on_sidecars_changed)  # type: ignore[attr-defined]
        self.__connect(model.reading_changed, self.__on_reading_changed)  # type: ignore[attr-defined]
        self.__connect(model.storage_wait_changed, self.__on_storage_wait_changed)  # type: ignore[attr-defined]
        self.__connect(model.upgradable_changed, self.__on_upgradable_changed)  # type: ignore[attr-defined]
        self.__connect(model.changed_on_disk_changed, self.__on_upgradable_changed)  # type: ignore[attr-defined]
        self.__connect(model.conflict_changed, self.__on_upgradable_changed)  # type: ignore[attr-defined]
        self.__connect(model.rename_error_changed, self.__on_rename_error_changed)  # type: ignore[attr-defined]
        self.__connect(model.rename_held_changed, self.__on_rename_error_changed)  # type: ignore[attr-defined]
        # a save handed to a job, its row's state and a record gone are notices only, like a failed rename (#497)
        self.__connect(model.saving_changed, self.__on_rename_error_changed)  # type: ignore[attr-defined]
        self.__connect(model.pending_save_changed, self.__on_rename_error_changed)  # type: ignore[attr-defined]
        self.__connect(model.gone_changed, self.__on_rename_error_changed)  # type: ignore[attr-defined]
        self.__connect(model.progress_unsaved_changed, self.__on_rename_error_changed)  # type: ignore[attr-defined]
        self.__connect(model.active_block_changed, self.__rebuild_field_docks)
        self.__connect(model.path_changed, self.__on_path_changed)  # type: ignore[attr-defined]
        # every notice is asked again once a load settles: what is running or failed is told per record, and a
        # record loaded in place of another moves none of the signals above when its lock reasons, its rename
        # error and its upgrade offer happen to equal the last one's (#381)
        self.__connect(model.reloaded, self.__on_reloaded)
        # after the handlers above, which list the images again for reasons of their own: a record that becomes a
        # move's staged copy, or is gone, keeps nothing of what is seen from then on (#804)
        self.__connect(model.lock_reasons_changed, self.__on_content_images_writable)  # type: ignore[attr-defined]
        self.__connect(model.gone_changed, self.__on_content_images_writable)  # type: ignore[attr-defined]
        self.__connect(model.reloaded, self.__on_content_images_writable)
        self.__connect(model.reloaded, self.__on_content_images_marks)

        self.__apply_default_layout_action: Final = QAction("Apply Default Layout", host.widget)
        self.__apply_default_layout_action.setToolTip(APPLY_DEFAULT_LAYOUT_TOOLTIP)
        ActionIconThemeHandler(self.__apply_default_layout_action, DEFAULT_LAYOUT_ICON_RESOURCE)
        self.__apply_default_layout_action.triggered.connect(self.apply_default_layout)

        self.__save_default_layout_action: Final = QAction(host.widget)
        self.__save_default_layout_action.triggered.connect(self.__on_save_default_layout)

        self.__reset_default_layout_action: Final = QAction(host.widget)
        self.__reset_default_layout_action.triggered.connect(self.__on_reset_default_layout)

        # both entries name the type whose default they touch, and follow a type switch (#320)
        self.__update_default_layout_actions()
        self.__connect(model.resource_type_changed, self.__update_default_layout_actions)  # type: ignore[attr-defined]

        # the main action carries the other two as its menu, the same shape ChecksumActions gives
        # Verify Old/Verify All (#244) -- one toolbar button both applies the default and offers the
        # two ways to change it
        self.__default_layout_menu: Final = QMenu(host.widget)
        self.__default_layout_menu.addAction(self.__save_default_layout_action)
        self.__default_layout_menu.addAction(self.__reset_default_layout_action)
        self.__apply_default_layout_action.setMenu(self.__default_layout_menu)

        # added to the host's widget, whose subtree their shortcuts are scoped to; teardown takes them
        # back off it and deletes them, since the host outlives this object
        self.__host_actions: Final = (
            self.__save_action,
            self.__revert_action,
            self.__convert_keep_backups_action,
            self.__convert_discard_originals_action,
            self.__upgrade_action,
            self.__apply_default_layout_action,
        )
        for action in self.__host_actions:
            host.widget.addAction(action)

        self.__web_search: Final = WebSearchAction(model, parent=self)
        # built here and placed by the host: a `DocumentWidget` adds it as its own window's toolbar
        toolbar = QToolBar(TOOLBAR_TITLE, host.widget)
        # the resource's type badge leads the toolbar (#309): first in add order, not merely first in
        # visual position, so a QToolBar squeezed for room (a restored split layout's narrower pane,
        # #309's own follow-up bug) drops the trailing dock-toggle/layout actions into its overflow
        # menu before ever touching this one -- a passive, unclickable badge dropped into that menu
        # would be undiscoverable, unlike an action a reader would think to click.
        toolbar.addWidget(self.__build_type_badge(model))
        toolbar.addAction(self.__revert_action)
        toolbar.addAction(self.__save_action)
        toolbar.addAction(self.__upgrade_action)
        toolbar.addAction(self.__convert_keep_backups_action)
        toolbar.addAction(self.__convert_discard_originals_action)
        # offered exactly while the conversion's backups are still retained -- the same
        # visible-while-the-condition-holds shape the two convert actions above have (#193)
        toolbar.addAction(self.__conversion_backups.discard_action)
        if self.__checksums is not None:
            # Verify Old carries Verify All as its menu, so one button offers both -- and Generate is
            # visible only while there is no record for it to overwrite (#244)
            toolbar.addAction(self.__checksums.verify_old_action)
            toolbar.addAction(self.__checksums.generate_action)
        # the last of the document's own actions, so an action added to the group later goes before it
        toolbar.addAction(self.__web_search.action)
        # the dock toggles follow the document's own actions behind a separator, so the bar reads
        # "act on the document | show or hide its docks" (#311)
        toolbar.addSeparator()
        for dock in self.__common_docks():
            toolbar.addAction(dock.toggleViewAction())
        # the layout button sits at the far end on its own, away from everything that acts on the
        # document or its docks (#311). The stretch's action is what a type dock's toggle is inserted
        # ahead of (#320), so the type's toggles close the common run whenever they are built -- here,
        # or at a placeholder's first read
        self.__toolbar: Final = toolbar
        # made here, not by `addWidget()`: the wrapper of the action Qt makes there was invalidated while the action
        # lived, by another document's dock being deleted, so this document's first read failed to insert its toggles
        # (#630); a Python-made one is not (as the File menu's separator, 4ad99fa)
        self.__toolbar_stretch_action: Final = QWidgetAction(toolbar)
        self.__toolbar_stretch_action.setDefaultWidget(ToolBarStretch())
        toolbar.addAction(self.__toolbar_stretch_action)
        for dock in self.__type_docks.values():
            toolbar.insertAction(self.__toolbar_stretch_action, dock.toggleViewAction())
        toolbar.addAction(self.__apply_default_layout_action)
        # matched to the toolbar's own icon size, not a sibling button's full height (which also
        # carries the button's own hit-area margin around the glyph) -- a chip as tall as the icon
        # button itself reads oversized next to it
        toolbar.widgetForAction(toolbar.actions()[0]).setFixedHeight(toolbar.iconSize().height())

        # captured once, right after every dock exists and before any restore_state call could run --
        # what "Apply default layout" falls back to (:meth:`apply_default_layout`) while no usable
        # default is saved (#62): this document's own as-built layout, not an arbitrary one.
        # Layout-only, same subset the saved default itself is, so the fallback resets docks without
        # also resetting per-widget state the user has since changed. Captured once, reader-shaped:
        # a later dock set restores from it all the same (restore_state's tolerance, #320), and the
        # untyped variant is derived from it rather than captured (__restore_as_built, #354).
        self.__factory_state: Final = self.save_layout_state()
        # a type-less document is a resource about to be filled in, so it opens on the Main Editor
        # alone rather than as a reader (#354); a pending placeholder is type-less only until its
        # first read, and keeps the reader build its stored layout is restored over
        if not model.pending and not self.layout_type:
            self.__show_main_editor_alone()

        self.__shown_layout_type = self.layout_type
        """The type the dock set was last brought in step with (:meth:`__rebuild_type_docks`), so a
        switch can tell it is leaving the empty type (#354)."""

        self.__opened_with_state: bytes | None = None
        """The session blob a :attr:`~RehuDocumentModel.pending` placeholder was opened with (#66,
        #320), kept until its first read: the placeholder is typeless, so its type's docks don't exist
        when the blob is first restored, and what the blob says about them -- a reference pack's
        Content Images left open -- can only land once the read has built them
        (:meth:`__rebuild_type_docks`). The stored layout is what a restored document gets, not a
        default, so it is restored again then."""

    @property
    def model(self) -> RehuDocumentModel:
        """The reactive view-model wrapping this document."""
        return self.__model

    @property
    def toolbar(self) -> QToolBar:
        """The document toolbar -- type badge, write actions, dock toggles, layout button -- for the host
        to place (#380)."""
        return self.__toolbar

    @property
    def save_action(self) -> QAction:
        """Saves the document ([[data-model#write-integrity]]); bound to the ``document.save`` command."""
        return self.__save_action

    @property
    def revert_action(self) -> QAction:
        """Discards in-memory edits and reloads the document from disk (#41). Disabled until the document
        is :attr:`~RehuDocumentModel.saved_on_disk` (#147) -- there is nothing on disk to revert to
        yet."""
        return self.__revert_action

    @property
    def upgrade_action(self) -> QAction:
        """Upgrades this document to the current format by saving it (#89,
        :attr:`~RehuDocumentModel.upgradable`). Visible on the toolbar exactly while the offer stands,
        same as the convert actions during ``legacy_tc``."""
        return self.__upgrade_action

    @property
    def checksum_actions(self) -> ChecksumActions | None:
        """This document's Generate/Verify pair (#204), or ``None`` when it was built with no queue to
        put their work on."""
        return self.__checksums

    @property
    def conversion_backup_actions(self) -> ConversionBackupActions:
        """This document's Discard Backups action (#193), offered exactly while the resource still holds
        retained backups."""
        return self.__conversion_backups

    @property
    def watch_progress(self) -> WatchProgressRecorder:
        """What a player records its position through: written about every five seconds, and flushed at once when the
        player pauses, seeks, stops or closes -- and when this document closes (#316)."""
        return self.__watch_progress

    @property
    def layout_type(self) -> str:
        """The key this document's dock set and default layout are chosen by (#320): its resource
        type's main key, aliases normalized through the registry ([[plugins#plugin-blocks]]); a type
        whose plugin isn't installed keys by its own spelling, and a type-less document by ``""``."""
        return self.__model.document.plugins.main_key(self.__model.resource_type)

    def detach(self) -> None:
        """Let go of everything app-wide this document is attached to, before it is destroyed.

        Called by the host as a document is closed (`DocumentsDock`, through `DocumentWidget`), and by
        :meth:`teardown`. The queue listener needs it for the same reason `.ScrapeActions` does: each
        runs work off the GUI thread and would otherwise touch a deleted ``QObject`` once that work
        reports back. Work already under way is untouched either way -- closing a document does not
        cancel a checksum run already enqueued (its row stays in the Tasks dock) or a scrape already
        dispatched; each simply stops mattering to this document once it lands. A pack whose images are not
        all extracted yet leaves a scan for the rest (#804); quitting closes no document, so it leaves none.
        """
        self.stop_playback()
        ACTIVE_VIEWER.release(self)
        self.__leave_content_images()
        if self.__checksums is not None:
            self.__checksums.detach()
        if self.__image_scans is not None:
            self.__image_scans.detach()
        if self.__record_moves is not None:
            self.__record_moves.detach()
        self.__scrapes.detach()
        self.__image_downloads.detach()
        if self.__image_copies is not None:
            self.__image_copies.detach()
        files_view = self.__files_dock.widget()
        if isinstance(files_view, FilesView):  # pragma: no branch -- the Files dock always holds one
            files_view.detach()
        if self.__player_view is not None:
            # the player's own views of the tree and the notes share the docks' models: let them go first
            self.__player_view.panels.detach()
        if self.__tree_view is not None:
            self.__tree_view.detach()
        if self.__notes_panel is not None:
            self.__notes_panel.detach()
        if self.__license_panel is not None:
            self.__license_panel.detach()

    def stop_playback(self) -> None:
        """Stop the player, so it records where it stopped, and write at once what the recorder then holds (#317).

        What a document does before it closes, before the record it shows is swapped for another's, and before the
        app quits: nothing plays on, and no position is left waiting for a timer that will not come.
        """
        if self.__player_view is not None:
            self.__player_view.stop()
        if self.__notes_panel is not None:
            self.__notes_panel.flush()
        self.__watch_progress.flush()

    def teardown(self) -> None:
        """Take this document's sub-docks back out of the host and let go of the model, so the same
        manager can host another document's (#380) -- what a Documents preview does as it shows the next
        document (#39).

        Synchronous where it matters: every connection on the model and on the process-wide settings is
        severed before this returns, so the model -- which may outlive this object, held by a registry
        or a Documents dock (#375) -- signals nothing into it during the ``deleteLater`` gap. Then the
        form's field bindings, the log sink, every dock (out of the manager, deleted with its content),
        every action added to the host's widget, the toolbar and the banner rows go, and this object is
        deleted. The host's own parts -- its manager, focus tracker, maximize toggle and banner -- stay
        for the next document. One-shot: nothing is usable afterward.
        """
        if self.__image_viewer is not None:
            self.__image_viewer.close()
        self.__maximize_handler.restore()
        self.detach()
        # a folder still being listed for a remembered view has no document left to open it over
        self.__drop_held_view()
        self.__held_folder_lister.discard()
        for signal, slot in self.__connections:
            signal.disconnect(slot)
        self.__connections.clear()
        self.__form.clear_external()
        if self.__log_scope is not None:
            self.__log_widget.detach_from(shared_log_bridge())
            self.__log_scope = None
        for dock in (*self.__common_docks(), *self.__type_docks.values()):
            self.__hide_dock(dock)
            self.__dock_manager.removeDockWidget(dock)
            dock.deleteLater()
        self.__type_docks.clear()
        self.__form.delete_later()
        for action in self.__host_actions:
            self.__host.widget.removeAction(action)
            action.deleteLater()
        self.__save_default_layout_action.deleteLater()
        self.__reset_default_layout_action.deleteLater()
        self.__find_holders_action.deleteLater()
        self.__toolbar.deleteLater()
        self.__default_layout_menu.deleteLater()
        self.__conversion_backups.deleteLater()
        self.__logged_banner.show([])
        self.__logged_banner.deleteLater()
        self.deleteLater()

    def __release_form(self) -> None:
        """Sever the current form's long-lived-signal connections and delete its fields, as this object is destroyed
        without a teardown -- with its host."""
        self.__form.clear_external()
        self.__form.delete_later()

    def toggle_action(self, tab: FieldsTab) -> QAction:
        """The visibility-toggle action for ``tab``'s dock -- whichever viewer or editor tab it is.

        :param tab: the tab whose dock to toggle.
        :returns: that dock's checkable toggle action.
        :raises KeyError: if no dock hosts ``tab``.
        """
        dock = self.__viewer_docks.get(tab) or self.__editor_docks.get(tab)
        if dock is None:
            raise KeyError(tab)
        return dock.toggleViewAction()

    def take_focus(self) -> None:
        """Hand the keyboard to this document's open image viewer, if one is up (#160).

        Called by the host when this document becomes the current one. Clicking a document's tab makes
        it current **without** moving Qt's keyboard focus anywhere near it, which would otherwise strand
        an open viewer: it covers this document, but ESC would still be delivered to whatever holds
        focus elsewhere in the window.

        Deliberately leaves the focus alone when no viewer is open, rather than focusing something arbitrary
        inside the document -- where focus sits in an ordinary document is not this slice's business to change.

        Its content images are read before every other document's from here on (#804), whether or not it has any: the
        one before gives the place up either way.
        """
        if ACTIVE_VIEWER.claim(self, self.__on_another_is_active):
            self.__set_content_images_active(True)
        if self.__image_viewer is not None:
            self.__image_viewer.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        elif self.__player_view is not None and self.__player_view.overlay is not None:
            self.__player_view.overlay.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        elif self.__waiting_overlay is not None:
            self.__waiting_overlay.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def capture_maximized(self) -> MaximizedView | None:
        """Say what this document has maximized, and put it back: a layout captured with the player's stage lifted out
        of its dock would miss what the stage holds, and the docks are to be measured as they are under it (owner).

        :returns: the view; one not opened yet is still the one to remember. ``None`` for none.
        """
        view = self.__held_view
        # what stands in for it goes without the view being let go of: the reader did not leave it
        self.__close_waiting_overlay()
        viewer = self.__image_viewer
        if viewer is not None:
            view = view or self.__viewer_view(viewer)
            viewer.close()
        player = self.__player_view
        if player is not None and player.overlay is not None:
            mode, key = player.maximized_mode, player.current_key
            if view is None and mode is not None and key is not None:
                view = MaximizedView(PLAYER_KIND, key, mode.value)
            player.restore_from_maximized()
        return view

    def __viewer_view(self, viewer: ImageLightbox) -> MaximizedView | None:
        """What a session remembers of an open viewer.

        :param viewer: the viewer.
        :returns: the view; ``None`` for an image outside this record's folder, or none.
        """
        index, source = viewer.current_index, viewer.source
        if self.__viewer_set == CONTENT_SET:
            key = json.dumps(list(cast(tuple[object, ...], source.key(index))))
        else:
            # a row of the editor is keyed by its identity, and knows its path; any other image's key is its path
            rows = cast(ScreenshotRowsImageSource, source)
            path = rows.path(index) if self.__viewer_set == CURATING_SET else cast(Path, source.key(index))
            key = relative_key(path, self.__record_folder())
        if key is None:
            return None
        return MaximizedView(
            LIGHTBOX_KIND, key, viewer.mode.value, self.__viewer_set, viewer.info_visible, viewer.strip_visible
        )

    def restore_maximized(self, view: MaximizedView) -> None:
        """Open the view a session remembers once this document has loaded and what it shows is there, against the set
        as it is then: a key no longer in it restores nothing.

        :param view: the view.
        """
        self.__held_view = view
        self.__held_record = self.__model.key
        self.__held_set_asked = False
        self.__sync_waiting_overlay()
        self.__open_held_view()

    @property
    def holds_wide_view(self) -> bool:
        """Whether the session's view this still holds covers more than this document, so it shows whichever tab is in
        front (#698)."""
        return self.__held_view is not None and is_wide(self.__held_view.mode)

    def __drop_held_view(self) -> None:
        """Let go of the view the session remembers, and of what stood in for it."""
        self.__held_view = None
        self.__close_waiting_overlay()

    def __close_waiting_overlay(self) -> None:
        """Take away what stands in for the held view, the view itself still held."""
        overlay = self.__waiting_overlay
        if overlay is not None:
            self.__waiting_overlay = None
            overlay.close()

    def __sync_waiting_overlay(self) -> None:
        """Stand a `WaitingOverlay` on the held view's surface while the document waits for its storage, and keep
        what it says current until the view opens (#698): the window comes back as the session left it, and nothing
        opens over the reader's work once a slow share answers."""
        view = self.__held_view
        if view is None:
            return
        wait = self.__model.storage_wait
        if self.__waiting_overlay is None:
            if wait is None:
                return
            overlay = WaitingOverlay(OverlayMode.stored(view.mode, OverlayMode.DOCUMENT_OVERLAY), self.__host.widget)
            self.__waiting_overlay = overlay
            overlay.closed.connect(lambda: self.__on_waiting_overlay_closed(overlay))
            overlay.reveal()
            self.maximized_restored.emit(overlay)
        lines = [RESTORING_PLAYER_MESSAGE if view.kind == PLAYER_KIND else RESTORING_VIEWER_MESSAGE]
        if wait is StorageWait.ASKING:
            lines.append(WAITING_STORAGE_MESSAGE.format(path=self.__model.path))
        elif wait is StorageWait.OFFLINE:
            lines.append(OFFLINE_STORAGE_MESSAGE.format(path=self.__model.path))
        lines.append(LEAVE_MAXIMIZED_HINT)
        self.__waiting_overlay.say("\n".join(lines))

    def __on_waiting_overlay_closed(self, overlay: WaitingOverlay) -> None:
        """The reader dismissed what stood in for the held view: they left the maximized view, so it is let go of.

        :param overlay: the overlay that closed; one already taken away by this object changes nothing.
        """
        if self.__waiting_overlay is overlay:
            self.__waiting_overlay = None
            self.__held_view = None

    def __open_held_view(self) -> None:
        """Open the view held, if the document and the view's set are there yet. Asked at each moment one may have
        arrived: a load settling, and any of the sets changing -- as the curated one does on the way through a first
        read, whose type's docks are built after it, so a view waits for those too rather than finding none."""
        view = self.__held_view
        if view is None or self.__model.pending or self.__model.reading is not None or self.__awaiting_type:
            return
        if self.__model.key != self.__held_record:
            self.__drop_held_view()
        elif view.kind == PLAYER_KIND:
            self.__open_held_player(view)
        elif view.source == CURATED_SET:
            self.__open_held_paths(view, self.__curated_images)
        elif view.source == CURATING_SET:
            self.__open_held_curating(view)
        elif view.source == CONTENT_SET:
            self.__open_held_content(view)
        elif not self.__held_set_asked:
            self.__list_held_folder(view)

    def __open_held_paths(self, view: MaximizedView, images: list[Path]) -> None:
        """Open a held view over a list of files: waits while there are none, lets go once they don't hold its image.

        :param view: the view held.
        :param images: the set as it is now.
        """
        image = resolve_key(view.key, self.__record_folder())
        if image in images:
            self.__viewer_follows_curation = view.source == CURATED_SET
            self.__open_image_viewer(
                self.__path_source(images), images.index(cast(Path, image)), viewer_set=view.source, restored=view
            )
        elif images or image is None:
            self.__drop_held_view()

    def __open_held_curating(self, view: MaximizedView) -> None:
        """Open a held view over every row of the images editor, once it has its rows.

        :param view: the view held.
        """
        selector = next(
            (widget for widget in self.__form_stateful_widgets().values() if isinstance(widget, ImageSelector)), None
        )
        image = resolve_key(view.key, self.__record_folder())
        rows = [path for path, _ in selector.screenshot_states()] if selector is not None else []
        if selector is not None and image in rows:
            self.__open_curating_viewer(selector, rows.index(cast(Path, image)), view)
        elif rows or image is None or selector is None:
            self.__drop_held_view()

    def __open_held_content(self, view: MaximizedView) -> None:
        """Open a held view over a pack's content images, once they have been listed: read for it if the dock's being
        closed left them unread.

        :param view: the view held.
        """
        model, content_view = self.__content_images_model, self.__content_images_view
        if model is None or content_view is None:
            self.__drop_held_view()
            return
        source = content_view.source
        if len(source) == 0:
            dock = self.__content_images_dock
            if not self.__held_set_asked and dock is not None and dock.isClosed():
                self.__held_set_asked = True
                self.__list_content_images(model)
            return
        try:
            key = tuple(json.loads(view.key))
        except TypeError, ValueError:
            key = ()
        index = next((position for position in range(len(source)) if source.key(position) == key), None)
        if index is None:
            self.__drop_held_view()
            return
        self.__viewer_follows_curation = False
        viewer = self.__open_image_viewer(source, index, viewer_set=CONTENT_SET, restored=view)
        viewer.closed.connect(lambda: self.__on_content_viewer_closed(viewer, source))

    def __list_held_folder(self, view: MaximizedView) -> None:
        """List the folder of a held view from the Files sub-dock, off the GUI thread: a hidden dock has not read it.

        :param view: the view held.
        """
        image = resolve_key(view.key, self.__record_folder())
        if image is None:
            self.__drop_held_view()
            return
        self.__held_set_asked = True
        self.__held_folder_lister.start(view.key, partial(folder_images, image.parent))

    def __on_held_folder_listed(self, key: str, result: object) -> None:
        """Open a held view from the Files sub-dock over its folder, if it is still held.

        :param key: the key it was listed for.
        :param result: the images, or the error listing them ended in.
        """
        view = self.__held_view
        if view is None or view.key != key or self.__model.key != self.__held_record:
            return
        if isinstance(result, list):
            self.__open_held_paths(view, result)
        self.__drop_held_view()

    def __open_held_player(self, view: MaximizedView) -> None:
        """Maximize the player over a held view's video, which is loaded first, paused where it was left.

        :param view: the view held.
        """
        player = self.__player_view
        if player is None:
            self.__drop_held_view()
        elif player.current_key == view.key:
            self.__drop_held_view()
            player.maximize(OverlayMode.stored(view.mode, OverlayMode.DOCUMENT_OVERLAY))
            self.maximized_restored.emit(player.overlay)
        else:
            player.load_video(view.key)

    def __on_player_video_selected(self, key: object) -> None:
        """Maximize the player over a held view's video once it is selected; another selected means it is gone.

        :param key: the video's content key, or ``None`` when the player let go of its video.
        """
        view = self.__held_view
        if view is None or view.kind != PLAYER_KIND or key is None:
            return
        if key == view.key:
            self.__open_held_player(view)
        else:
            self.__drop_held_view()

    def save_state(self) -> bytes:
        """Serialize this document's dock layout (visible docks, splitter sizes) and each persisting
        widget's own state for persistence.

        Widget state (e.g. the path field's expand state) rides along here -- persisted per ``.rehu``
        together with the tab layout, not in a separate global settings section (#25). The maximized
        image viewer's thumbnail row rides along for the same reason (#161): it is this document's own
        view state, like which tabs it has open.

        :returns: cbor2-encoded state, suitable for :meth:`restore_state`
            (:class:`~rehuco_agent.settings.document_session_settings.DocumentSessionSettings.Item.state`).
        """
        # a document never read has only a placeholder's docks to capture: what it was opened with is still the truth
        if self.__awaiting_type and self.__opened_with_state is not None:
            return self.__opened_with_state
        return cbor2.dumps(
            {
                **self.__layout_state(self.__dock_widget_state),
                STATE_IMAGE_STRIP_VISIBLE_KEY: self.__image_strip_visible,
                STATE_MAXIMIZED_DOCK_KEY: self.__maximize_handler.maximized_name,
            }
        )

    def save_layout_state(self) -> bytes:
        """Serialize only this document's dock layout -- what "Save current layout as default" stores
        (#62).

        Deliberately the **layout-only subset** of :meth:`save_state`: the per-widget state and the
        thumbnail-row choice that ride the full blob are per-``.rehu`` view state by design (#25, #161),
        and a default saved from one document must not promote them into an app-wide setting every
        other document inherits. :meth:`restore_state` reads each key defensively, so this reduced
        blob restores through the same method unchanged.

        :returns: cbor2-encoded layout, suitable for :meth:`restore_state`
            (:attr:`~rehuco_agent.settings.default_layout_settings.DefaultLayoutSettings.state`).
        """
        return cbor2.dumps(self.__layout_state(None))

    def __layout_state(self, dock_state: Callable[[QtAds.CDockWidget], bytes | None] | None) -> dict[str, Any]:
        """The dock-layout entries shared by :meth:`save_state` and :meth:`save_layout_state`.

        Read with any maximized sub-dock undone for the capture (#341): a maximize is session-only,
        and a layout taken over hidden areas would record them at zero.

        :param dock_state: what each dock's entry carries, or ``None`` for the layout alone.
        """
        with self.__maximize_handler.unmaximized():
            layout = QtAdsLayout(self.__dock_manager).save(dock_state)
        return {
            STATE_DOCK_MANAGER_KEY: layout,
            STATE_STASHED_SIZES_KEY: self.__stashed_sizes,
            STATE_CURRENT_DOCK_KEY: self.__tracker.save_state(),
        }

    def restore_state(self, state: bytes) -> bool:
        """Restore a dock layout previously captured by :meth:`save_state`.

        A layout written against a **different dock set** restores too (#320) -- a type's default onto a
        document switched to that type, a reference pack's own session layout onto its still-typeless
        placeholder: a named dock that isn't built is skipped, and a built dock the layout never named is
        stacked hidden into the Description View's area, exactly where construction puts it.

        :param state: the cbor2-encoded state to restore.
        :returns: ``True`` if the dock layout was restored; ``False`` if ``state`` was empty, malformed or not
            in the expected shape -- in each of which the current layout is kept.
        """
        try:
            values: Any = cbor2.loads(state)
        except cbor2.CBORDecodeError:
            return False
        if not isinstance(values, dict):
            return False

        stashed_sizes = values.get(STATE_STASHED_SIZES_KEY)
        if isinstance(stashed_sizes, dict):
            self.__stashed_sizes.clear()
            self.__stashed_sizes.update(stashed_sizes)

        strip_visible = values.get(STATE_IMAGE_STRIP_VISIBLE_KEY)
        if isinstance(strip_visible, bool):
            self.__image_strip_visible = strip_visible

        # the restore toggles docks open and closed as it places them -- without this guard,
        # __on_view_toggled would re-apply __stashed_sizes (last updated on some earlier, unrelated hide/show
        # toggle) right on top of the sizes being restored, clobbering them with stale data
        self.__restoring_layout = True
        try:
            restored = QtAdsLayout(self.__dock_manager, pins=False).restore(
                values.get(STATE_DOCK_MANAGER_KEY),
                place_unnamed=self.__stack_hidden_beside_description_view,
                restore_dock_state=self.__restore_dock_widget_state,
            )
        finally:
            self.__restoring_layout = False
        if restored:
            # re-select the dock that was current -- the layout only recovers the current tab within
            # each area, not which of two split (viewer/editor) areas actually had focus
            current_dock_state = values.get(STATE_CURRENT_DOCK_KEY, b"")
            if isinstance(current_dock_state, bytes):
                self.__tracker.restore_state(current_dock_state)
            maximized = values.get(STATE_MAXIMIZED_DOCK_KEY)
            # a placeholder has not its type's docks yet: it restores this blob again when it has
            if isinstance(maximized, str) and not self.__model.pending:
                self.__maximize_handler.maximize_named(maximized)
        return restored

    def __dock_widget_state(self, dock: QtAds.CDockWidget) -> bytes | None:
        """The persisting widgets' state a dock's layout entry carries (#25, #102).

        :param dock: one of this document's docks.
        :returns: the cbor2-encoded states of its `StatefulWidget` instances by object name, or ``None`` if it
            has none.
        """
        widgets = self.__stateful_widgets_of(dock)
        return cbor2.dumps({name: widget.save_state() for name, widget in widgets.items()}) if widgets else None

    def __restore_dock_widget_state(self, dock: QtAds.CDockWidget, state: bytes) -> None:
        """Hand a dock's persisting widgets the state :meth:`__dock_widget_state` saved for them.

        :param dock: one of this document's docks.
        :param state: what its layout entry carried.
        """
        try:
            values: Any = cbor2.loads(state)
        except cbor2.CBORDecodeError:
            return
        if not isinstance(values, dict):
            return
        widgets = self.__stateful_widgets_of(dock)
        for name, saved in values.items():
            widget = widgets.get(name)
            if widget is not None and isinstance(saved, bytes):
                widget.restore_state(saved)

    def __form_stateful_widgets(self) -> dict[str, StatefulWidget]:
        """The persisting widgets (`StatefulWidget`) of the form's own docks: what a rebuild of the form replaces. The
        other docks keep theirs, whose state is about this record and must not carry over to the next one a preview
        loads (#576).

        Found by protocol rather than by holding references or knowing which field types persist, so persistence stays
        decoupled from the field toolkit's layout and its set of stateful widgets. A field names its stateful widget
        after itself (via ``setObjectName``), which is the key here.

        :returns: the stateful widgets, keyed by their object name.
        """
        widgets: dict[str, StatefulWidget] = {}
        for dock in (*self.__editor_docks.values(), *self.__viewer_docks.values()):
            widgets.update(self.__stateful_widgets_of(dock))
        return widgets

    @staticmethod
    def __stateful_widgets_of(dock: QtAds.CDockWidget) -> dict[str, StatefulWidget]:
        """The persisting widgets (`StatefulWidget`) in one dock, keyed by object name.

        :param dock: one of this document's docks.
        :returns: the stateful widgets, keyed by their object name.
        """
        content = dock.widget()
        return {
            widget.objectName(): widget
            for widget in (content, *content.findChildren(QWidget))
            if widget.objectName() and isinstance(widget, StatefulWidget)
        }

    def __connect(self, signal: SignalInstance, slot: Callable[..., object]) -> None:
        """Connect ``slot`` to a signal of something that outlives this object, and remember the pair
        for :meth:`teardown` to sever.

        :param signal: the model's or a process-wide setting's signal.
        :param slot: what it reaches here.
        """
        signal.connect(slot)
        self.__connections.append((signal, slot))

    def __common_docks(self) -> tuple[QtAds.CDockWidget, ...]:
        """Every dock of the common shell, in toolbar order: the viewers, the editors, then the
        inspection set -- the checksum table only where it was built.

        :returns: the docks.
        """
        inspection_docks = (self.__save_preview_dock, self.__on_disk_dock, self.__log_dock)
        if self.__checksum_dock is not None:
            inspection_docks = (*inspection_docks, self.__checksum_dock)
        inspection_docks = (*inspection_docks, self.__files_dock)
        return (*self.__viewer_docks.values(), *self.__editor_docks.values(), *inspection_docks)

    def __on_dirty_changed(self) -> None:
        """Enable save while the model holds unsaved edits, or its record has a save that has not landed -- which Save
        tries again, and settles when it failed ([[sync#unlanded-save]], #497); there is nothing to save otherwise.

        Revert isn't gated on dirty: it re-reads the document from disk (#41), which is useful even on a
        clean model, to pick up a change made outside this app. Its own gate is
        :attr:`~RehuDocumentModel.saved_on_disk` (:meth:`__on_saved_on_disk_changed`), not dirtiness.
        """
        self.__save_action.setEnabled(
            (self.__model.dirty or bool(self.__model.pending_save)) and self.__model.reading is None
        )

    def __on_saved_on_disk_changed(self, saved_on_disk: bool) -> None:
        """Enable Revert only once the document has been saved to disk at least once (#147).

        A not-yet-saved document (a brand-new one bound to a path that doesn't exist on disk yet) has no
        on-disk state to revert to. Reverting it would re-read the missing path and replace the editable
        in-memory document with an empty **locked** ``MISSING`` stub, silently discarding the user's
        edits with no way back -- so Revert stays disabled until the first save creates the file, from
        which point it re-reads from disk as usual. This only ever fires once (``False`` -> ``True`` on
        that first save); a loaded document starts :attr:`~RehuDocumentModel.saved_on_disk` and so
        Revert-enabled.

        The same first save re-enumerates the Content Images (#359): the path was already set by
        ``create_new``, so ``path_changed`` never fires, and a reader who packed zips outside the app while
        the document sat unsaved would otherwise see them only after closing and reopening the dock.
        Guarded on the transition to ``True``, so nothing re-enumerates on the way back to not-yet-saved.

        :param saved_on_disk: the model's new saved-on-disk state.
        """
        self.__revert_action.setEnabled(self.__revert_enabled())
        if saved_on_disk:
            self.__refresh_content_images()

    def __on_lock_reasons_changed(self) -> None:
        """Disable/re-enable the editor docks and rebuild the inline notice strip as the model's lock
        reasons change (e.g. on revert or a successful :meth:`~RehuDocumentModel.convert`).

        Takes no arguments and re-reads ``self.__model.lock_reasons`` itself, rather than accepting the
        signal's payload -- Qt lets a slot accept fewer arguments than the signal emits, and the banner
        needs the same live list :meth:`__banner_notices` already reads off the model, not a stale copy
        the signal happened to carry.
        """
        self.__set_editors_locked(self.__editors_locked())
        self.__update_write_action_visibility()
        self.__show_banner()

    def __on_sidecars_changed(self) -> None:
        """Make the user's own state read-only, or editable again, and rebuild the inline notice strip as the sidecars
        that cannot be read change (#568).

        Not a lock reason, so :meth:`__on_lock_reasons_changed` never hears of it: the record stays editable, and
        only the part of the form that holds the user's own state follows it.
        """
        self.__set_editors_locked(self.__editors_locked())
        self.__show_banner()

    def __on_reading_changed(self) -> None:
        """Lock the editors, disable Save and Revert, and say so while the document waits for its file to be read --
        and undo all three once it arrives (#564): nothing it shows meanwhile is what an edit or a save would be based
        on."""
        self.__set_editors_locked(self.__editors_locked())
        self.__on_dirty_changed()
        self.__revert_action.setEnabled(self.__revert_enabled())
        self.__show_banner()

    def __show_banner(self) -> None:
        """Show the document's banners as they stand now, each written to this document's log as it appears."""
        self.__logged_banner.show(self.__banner_notices())

    def __reveal_log_dock(self) -> None:
        """Show this document's Log sub-dock and bring it to the front of its tabs, for a double-clicked banner."""
        self.__log_dock.toggleView(True)
        self.__log_dock.setAsCurrentTab()

    def __storage_wait_rows(self) -> list[Notice]:
        """The notice for a document waiting for its storage to answer (#698).

        :returns: one row saying its storage was asked, or did not answer; none for a document that waits for nothing.
        """
        wait = self.__model.storage_wait
        if wait is None:
            return []
        severity, message = STORAGE_WAIT_NOTICES[wait]
        return [Notice(severity, message.format(path=self.__model.path))]

    def __on_storage_wait_changed(self) -> None:
        """Lock the editors, disable Revert and say so while the document waits for its storage to answer, and undo
        all three once it has (#698); what stands in for a maximized view it has follows."""
        self.__set_editors_locked(self.__editors_locked())
        self.__revert_action.setEnabled(self.__revert_enabled())
        self.__show_banner()
        self.__sync_waiting_overlay()

    def __revert_enabled(self) -> bool:
        """Whether Revert has a file to read again: one saved to disk (#147), not being read already (#564), on storage
        that is not being waited for (#698).

        :returns: the answer.
        """
        model = self.__model
        return model.saved_on_disk and model.reading is None and model.storage_wait is None

    def __editors_locked(self) -> bool:
        """Whether the editors are locked: a lock reason stands, or the document waits for its file to be read, or for
        its storage to answer.

        :returns: the answer.
        """
        return self.__model.locked or self.__model.reading is not None or self.__model.storage_wait is not None

    def __on_upgradable_changed(self) -> None:
        """Swap the toolbar's write action and rebuild the inline notice strip as the model's upgrade
        offer appears or clears (#89) -- the same toolbar-plus-banner shape
        :meth:`__on_lock_reasons_changed` already drives for every lock reason.

        Takes no arguments and re-reads ``self.__model.upgradable`` itself, same as
        :meth:`__on_lock_reasons_changed` does for its own signal.
        """
        self.__update_write_action_visibility()
        self.__show_banner()

    def __on_checksum_finding_changed(self) -> None:
        """Rebuild the inline notice strip as a checksum run reports what it established (#204).

        The banner half of :meth:`__on_upgradable_changed`'s shape with no toolbar half, exactly as
        :meth:`__on_rename_error_changed` is: a verify finding a mismatch changes nothing about what
        this document can do -- the record is a claim about the *files*, and the document is still
        perfectly editable -- so there is nothing to swap, only something to say.
        """
        self.__show_banner()

    def __on_conversion_backups_changed(self) -> None:
        """Rebuild the inline notice strip as this resource's retained backups appear or go (#193).

        The banner half of :meth:`__on_upgradable_changed`'s shape with no toolbar half here: the two
        actions hide and show themselves off the same condition, so there is nothing left for this to
        swap -- only something to say.
        """
        self.__show_banner()

    def __on_scrape_notice_changed(self) -> None:
        """Rebuild the inline notice strip as a dropped-URL scrape starts, finishes, or fails (#272).

        The banner half of :meth:`__on_upgradable_changed`'s shape with no toolbar half: a scrape's
        outcome changes nothing about what this document can do -- there is no remedy action to swap,
        only something to say.
        """
        self.__show_banner()

    def __on_image_download_notice_changed(self) -> None:
        """Rebuild the inline notice strip as an image acquisition starts, finishes, or fails (#73).

        The same shape as :meth:`__on_scrape_notice_changed`, and for the same reason: an acquisition's
        outcome changes nothing about what this document can do."""
        self.__show_banner()

    def __on_path_changed(self, _path: Path | None) -> None:
        """Let go of what belonged to the record shown before, when another is loaded in its place (#381) --
        what a teardown and a fresh build did when a preview rebuilt its docks for each record. A rename is the
        same record, and keeps all of it.

        An open image viewer goes: it shows the last record's pictures, or follows a curation that is now
        another record's. The thumbnail row's visibility and the stashed dock sizes are per record, so the
        next one starts from the settings, as a freshly opened one does.

        :param _path: the model's new path; unused.
        """
        if not self.__model.loading:
            return
        if self.__image_viewer is not None:
            self.__image_viewer.close()
        if self.__player_view is not None:
            self.__player_view.let_go_of_restored_video()
        self.__image_strip_visible = None
        self.__stashed_sizes.clear()

    def __on_reloaded(self) -> None:
        """Rebuild the inline notice strip once a load settles -- see where this is connected -- and read the content
        images again: a reload is how a changed zip is picked up, and the dock should not wait for its own Refresh.
        A load that moved the path has just read them (:meth:`__on_content_images_path_changed`), and does not again.

        A player dock that is already shown loads the video watched last of the record just loaded (#317): a record
        opened into a preview, or a deferred load that settles after the layout showed the dock, is no toggle of it.
        """
        self.__show_banner()
        if (
            self.__player_view is not None
            and self.__player_dock is not None
            and self.__player_dock.toggleViewAction().isChecked()
        ):
            self.__player_view.load_last()
        if self.__content_images_read_in_load:
            self.__content_images_read_in_load = False
        else:
            self.__refresh_content_images()
        self.__open_held_view()

    def __on_rename_error_changed(self) -> None:
        """Rebuild the inline notice strip as a failed rename is reported or cleared (#162).

        The banner half of :meth:`__on_upgradable_changed`'s shape with no toolbar half: a failed rename
        changes nothing about what this document can do -- it is still exactly the document it was, at
        the path it was -- so there is nothing to swap, only something to say. Takes no arguments and
        re-reads the model, same as its siblings.
        """
        self.__show_banner()

    def __on_find_holders(self) -> None:
        """Open the dialog listing what holds the files of the record whose rename was refused (#505).

        Not modal and deleted on close: the user may well switch to a program it names, and a second click opens a
        second, freshly asked list.
        """
        record = self.__model.rename_held
        if record is None:
            return
        dialog = RenameHoldersDialog(record, self.__host.widget)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()

    def __rebuild_field_docks(self) -> None:
        """Re-resolve the document's field composition into the existing viewer/editor docks after a
        type switch (:attr:`~RehuDocumentModel.active_block_changed`, #83).

        A type switch makes a different block active ([[plugins#plugin-blocks]]): the outgoing block's
        editors must go away, the incoming block's fields render, and the set of unknown-field and
        inactive-block fallback rows changes -- whole rows that the fallbacks' own reactive show/hide
        can't add or remove, so the grids are rebuilt rather than merely toggled. Each existing field
        dock keeps its identity, position, and toggle action (the field tabs are fixed surfaces); only
        its **content grid** is swapped. The type's *own* docks follow the type (#320,
        :meth:`__rebuild_type_docks`): the outgoing type's are closed and removed, toggle and all, and
        the incoming type's are built hidden -- so a pack switched to a tutorial loses Content Images
        and its toolbar button, and the reverse switch gets them back. No layout is applied by a
        switch: the docks the user is working in, the one the switch was made from among them, stay
        as they are -- unless it leaves the empty type, which applies the new type's layout (#354). A
        session-restore placeholder's first read completes its set the same way, and is also when the
        session blob it was opened with is restored onto the completed set (:attr:`__opened_with_state`).

        A stateful widget's own UI state (e.g. the path editor's expand toggle) is captured before the
        swap and restored into its freshly-built counterpart afterward -- keyed by object name, the same
        contract :meth:`save_state` persists -- so a switch doesn't reset it. Today the set of stateful
        widgets is preserved (the leading fields, the path editor among them, are on every type), but a
        captured name is looked up defensively rather than assumed present, so a future type-specific
        stateful widget that disappears across a switch drops its state instead of crashing. The editors
        are re-locked to match the model, since a rebuilt grid starts enabled.

        The switch is itself driven from a control on Main Editor (the type field), which this method
        then deletes out from under the user's own click -- and Qt's automatic focus reassignment for a
        keyboard focus that just lost its widget searches the *whole* top-level window's focus chain,
        landing on whatever it finds first, often a completely unrelated dock (Log, Documents, ...). The
        focus tracker (`QtAdsFocusTracker`) faithfully follows real Qt focus, so that dock then visibly
        picks up the "current" highlight -- distracting, since nothing the user did asked to leave Main
        Editor (#310). Capturing whether focus was on Main Editor *before* the swap, and handing it back
        into the rebuilt grid afterward, keeps it there instead of leaving Qt to pick a new home for it.
        """
        focus_widget = QApplication.focusWidget()
        refocus_main_editor = (
            EDITOR_MAIN_TAB in self.__editor_docks
            and focus_widget is not None
            and self.__editor_docks[EDITOR_MAIN_TAB].widget().isAncestorOf(focus_widget)  # pylint: disable=no-member
        )
        saved_state = {name: widget.save_state() for name, widget in self.__form_stateful_widgets().items()}
        # sever the outgoing form's long-lived-signal connections *before* its widgets are swapped out and
        # destroyed -- deterministically, while its fields are still alive -- so no stale lambda fires into
        # a deleted widget later (a subsequent revert/switch). Then replace the retained form.
        outgoing = self.__form
        outgoing.clear_external()
        self.__form = build_document_form(
            self.__model,
            name_suggestions=self.__name_suggestions,
            image_organizer=self.__image_organizer,
            record_moves=self.__record_moves,
            on_task_requested=self.task_requested.emit,
            on_task_menu_requested=self.task_menu_requested.emit,
        )
        # re-route the rebuilt form's fresh fields' status messages; the outgoing form's fields drop
        # their connection as they are collected (Qt severs a dead QObject sender's connections).
        self.__form.connect_status_messages(self.status_message)
        self.__form.connect_filter_requests(self.filter_requested)
        self.__form.connect_image_export(self.__image_exporter)
        self.__form.connect_image_activations(self.__on_image_activated, self.__on_curated_images_changed)
        self.__form.connect_image_curations(self.__on_curation_viewer_requested, self.__on_curation_rows_changed)
        editor_min_heights = {EDITOR_IMAGES_TAB: IMAGES_DOCK_MIN_HEIGHT}
        self.__swap_dock_contents(self.__editor_docks, self.__form.make_editor(self.__model), editor_min_heights)
        self.__swap_dock_contents(self.__viewer_docks, self.__form.make_viewer(self.__model))
        outgoing.delete_later()
        self.__set_editors_locked(self.__editors_locked())
        rebuilt = self.__form_stateful_widgets()
        for name, state in saved_state.items():
            widget = rebuilt.get(name)
            if widget is not None:
                widget.restore_state(state)
        if refocus_main_editor:
            self.__focus_first_child(self.__editor_docks[EDITOR_MAIN_TAB].widget())  # pylint: disable=no-member
        self.__rebuild_type_docks()

    def __rebuild_type_docks(self) -> None:
        """Bring the type's own docks in step with the type the document has now (#320): after a type
        switch, and at a session-restore placeholder's first read (#66).

        The docks the outgoing type declared and the incoming one doesn't are closed and removed, their
        toolbar toggles with them; the ones the incoming type adds are built hidden, exactly as a
        loaded document builds them, their toggles closing the toolbar's common run. A dock both
        declare is kept as it is, since nothing about it changed. No layout is applied by a switch,
        except one **leaving the empty type** (#354): a type-less document was on the Main Editor alone
        only because it had no type, so picking one gives it that type's current layout -- its saved
        default, else as-built -- once the type's docks exist for it to land on. A revert that moves a
        type-less document onto a typed file leaves the empty type the same way.

        A placeholder is built typeless, so its first read is where its real type's docks arrive; then,
        **once**, the same rule as at open (:meth:`adopt_layout`): the stored layout it was opened
        with, restored again so what it says about the new docks lands, else the type's current layout.
        A pending placeholder is left alone -- it has no type to follow yet.
        """
        if self.__model.pending:
            return
        left_untyped = not self.__shown_layout_type and bool(self.layout_type)
        self.__shown_layout_type = self.layout_type
        wanted = type_dock_names(self.layout_type)
        built = frozenset(self.__type_docks)
        if wanted != built:
            self.__remove_type_docks(built - wanted)
            added = self.__add_type_docks(wanted - built)
            for dock in added.values():
                self.__toolbar.insertAction(self.__toolbar_stretch_action, dock.toggleViewAction())
            self.__type_docks.update(added)
        if self.__awaiting_type:
            self.__awaiting_type = False
            opened_with, self.__opened_with_state = self.__opened_with_state, None
            self.adopt_layout(opened_with)
        elif left_untyped:
            self.apply_default_layout()

    def __remove_type_docks(self, names: frozenset[str]) -> None:
        """Close and tear down the type docks ``names`` (#320), the mirror of :meth:`__add_type_docks`.

        Each is hidden first -- guarded, so the hide isn't stashed as a user toggle -- then taken out of
        the manager and off the toolbar, and deleted with its content. The Content Images model is this
        object's own child rather than the dock's, so it is let go here too, and the fields that name
        the dock go back to ``None`` so the reactive paths that read them (a path change, a settings
        change, an activation) see no dock, the way a type without one does.

        :param names: the dock names to remove; ones not built are ignored.
        """
        for name in names:
            dock = self.__type_docks.pop(name, None)
            if dock is None:
                continue
            self.__let_go_of_type_view(name)
            self.__hide_dock(dock)
            self.__toolbar.removeAction(dock.toggleViewAction())
            self.__dock_manager.removeDockWidget(dock)
            self.__stashed_sizes.pop(name, None)
            dock.deleteLater()
            if name == CONTENT_IMAGES_DOCK_NAME:
                if self.__content_images_model is not None:
                    self.__content_images_model.close()
                    self.__content_images_model.deleteLater()
                self.__content_images_model = None
                self.__content_images_view = None
                self.__content_images_dock = None
            if name == PLAYER_DOCK_NAME:
                self.__player_view = None
                self.__player_dock = None
            if name == TREE_DOCK_NAME:
                self.__tree_view = None
            if name == NOTES_DOCK_NAME:
                self.__notes_panel = None
            if name == LICENSE_DOCK_NAME:
                self.__license_panel = None
                self.__license_dock = None

    def __let_go_of_type_view(self, name: str) -> None:
        """Let the view of a type dock about to be removed stop following the document and everything else it follows
        (#320, #688).

        :param name: the dock's name.
        """
        if name == CONTENT_IMAGES_DOCK_NAME and self.__image_copies is not None:
            self.__image_copies.cancel()
        if name in (PLAYER_DOCK_NAME, TREE_DOCK_NAME, NOTES_DOCK_NAME) and self.__player_view is not None:
            self.__player_view.panels.detach()
        if name == PLAYER_DOCK_NAME and self.__player_view is not None:
            self.__player_view.stop()
        if name == TREE_DOCK_NAME and self.__tree_view is not None:
            self.__tree_view.detach()
        if name == NOTES_DOCK_NAME and self.__notes_panel is not None:
            self.__notes_panel.detach()
        if name == LICENSE_DOCK_NAME and self.__license_panel is not None:
            self.__license_panel.detach()

    def __add_type_docks(self, names: frozenset[str]) -> dict[str, QtAds.CDockWidget]:
        """Build the docks ``names`` asks for, each hidden and stacked with the inspection set (#320).

        The one place a dock object name is turned into a built dock, so the per-type declaration
        (:data:`TYPE_DOCK_NAMES`) stays a list of names and this object stays the only thing that knows
        how each is made.

        :param names: the type's dock names (:func:`type_dock_names`).
        :returns: the built docks, keyed by object name.
        """
        docks: dict[str, QtAds.CDockWidget] = {}
        if CONTENT_IMAGES_DOCK_NAME in names:
            self.__content_images_model = ContentImagesModel(self.__model.rename_coordinator, self)
            self.__content_images_model.set_active(ACTIVE_VIEWER.is_held_by(self))
            self.__content_images_model.set_moving(self.__is_record_moving())
            self.__set_analysis(self.__content_images_model)
            self.__content_images_model.set_marks(read_image_marks(self.__model.document))
            self.__content_images_view = self.__build_content_images_view(self.__content_images_model)
            # connected after the view is built, so the view has taken the new source by the time this asks it
            self.__content_images_model.modelReset.connect(self.__open_held_view)
            self.__content_images_dock = self.__add_content_images_dock(self.__content_images_view)
            docks[CONTENT_IMAGES_DOCK_NAME] = self.__content_images_dock
        if PLAYER_DOCK_NAME in names:
            self.__player_view = PlayerView(self.__model, self.__watch_progress, self.__host.widget, self.__host.widget)
            self.__player_view.tools_requested.connect(self.tools_requested)
            self.__player_view.video_changed.connect(self.__on_player_video_selected)
            self.__player_dock = self.__add_player_dock(self.__player_view)
            docks[PLAYER_DOCK_NAME] = self.__player_dock
        if TREE_DOCK_NAME in names:
            self.__tree_view = VideoTreeView(self.__model, self.__host.widget, self.__resource_events)
            docks[TREE_DOCK_NAME] = self.__add_tree_dock(self.__tree_view)
        if NOTES_DOCK_NAME in names:
            self.__notes_panel = NotesPanel(self.__model, self.__host.widget)
            docks[NOTES_DOCK_NAME] = self.__add_notes_dock(self.__notes_panel)
        if LICENSE_DOCK_NAME in names:
            self.__license_panel = LicensePanel(self.__model, self.__host.widget)
            self.__license_dock = self.__add_license_dock(self.__license_panel)
            docks[LICENSE_DOCK_NAME] = self.__license_dock
        self.__add_player_panels()
        return docks

    def __add_player_panels(self) -> None:
        """Give the player its own views of the tree and the notes, beside the picture (#575).

        They share the docks' models -- the same rows and videos, the same text in the editors -- and behave as the
        docks do: a click shows a video's notes, a double-click plays it, a link seeks.
        """
        player, tree, notes = self.__player_view, self.__tree_view, self.__notes_panel
        if player is None or tree is None or notes is None:
            return
        stage_tree = VideoTreeView(
            self.__model, self.__host.widget, self.__resource_events, tree=tree.tree, compact=True
        )
        stage_notes = NotesPanel(self.__model, self.__host.widget, notes=notes.notes)
        # the docks' own views go by their class's name: state is kept by object name, so these go by another
        stage_tree.setObjectName(STAGE_TREE_NAME)
        stage_notes.setObjectName(STAGE_NOTES_NAME)
        stage_tree.video_activated.connect(self.__on_video_activated)
        stage_tree.video_clicked.connect(self.__on_video_clicked)
        stage_notes.video_link_activated.connect(self.__on_video_link)
        player.video_changed.connect(stage_tree.set_current)
        stage_tree.set_current(player.current_key)
        player.panels.attach(stage_tree, stage_notes)

    @staticmethod
    def __focus_first_child(widget: QWidget) -> None:
        """Give keyboard focus to the first focusable descendant of ``widget``, if any (#310).

        How :meth:`__rebuild_field_docks` hands focus back into the rebuilt Main Editor grid once it
        exists -- generic over whatever field happens to lead the grid, rather than reaching for one
        field's own widget type.

        :param widget: the container to search.
        """
        for child in widget.findChildren(QWidget):
            if child.focusPolicy() != Qt.FocusPolicy.NoFocus:
                child.setFocus(Qt.FocusReason.OtherFocusReason)
                return

    def __swap_dock_contents(
        self,
        docks: dict[FieldsTab, QtAds.CDockWidget],
        grids: dict[FieldsTab, QWidget],
        min_heights: Mapping[FieldsTab, int] | None = None,
    ) -> None:
        """Replace each dock's content widget with the freshly-built grid for its tab, disposing the old.

        The old content is taken out (not deleted by ``setWidget``) and ``deleteLater``-d, so its
        editors' connections to the model are torn down after the current signal unwinds -- deferred, not
        immediate, since the very type selector that triggered this rebuild is one of the widgets being replaced.
        Every existing dock's tab is in ``grids`` (the tab set is fixed across a switch -- the leading
        fields keep every surface populated), so the grid is looked up directly rather than skipped.

        :param docks: the existing docks, keyed by tab.
        :param grids: the freshly-built ``{tab: grid}`` for the same surface, one per existing dock.
        :param min_heights: a size floor per tab -- the new grid is a fresh widget with no minimum of
            its own, so a tab :meth:`__add_docks` gave one keeps it across the swap instead of quietly
            losing it.
        """
        for tab, dock in docks.items():
            old = dock.takeWidget()
            new = grids[tab]
            min_height = (min_heights or {}).get(tab)
            if min_height is not None:
                new.setMinimumHeight(min_height)
            dock.setWidget(new)
            old.deleteLater()

    def __checksum_notices(self) -> list[Notice]:
        """The banners of this document's checksum runs: the one not yet over (#766), then what the last one found
        (#204).

        :returns: the rows, none for a document with no checksum actions.
        """
        checksums = self.__checksums
        if checksums is None:
            return []
        notices: list[Notice] = []
        if checksums.scheduled:
            notices.append(Notice(MessageBannerSeverity.INFO, checksums.scheduled))
        if checksums.finding:
            severity = MessageBannerSeverity.INFO if checksums.finding_clean else MessageBannerSeverity.WARNING
            notices.append(Notice(severity, checksums.finding, dismiss=checksums.dismiss_finding))
        return notices

    def __banner_notices(self) -> list[Notice]:
        """Build the inline notice strip's current banners: one per active lock reason (#94), the upgrade
        offer (#89) when the document has one, and the last rename failure (#162) while one stands.

        A banner that is an **outcome** carries its owner's dismiss (#709): the rename failure, the checksum finding,
        the conversion-backup notice, a scrape's last failure and an image acquisition's. A **condition** does not:
        it goes when its cause goes, and dismissing a lock would hide why the document is locked.

        A remedy button only where none is already on screen -- the magnifier on a rename refused over an open handle,
        a waiting re-fetch's Cancel: the lock's is on this document's own toolbar (Revert, always visible except
        during ``legacy_tc``; the convert actions, visible exactly during it; :attr:`upgrade_action`, visible exactly
        while :attr:`~RehuDocumentModel.upgradable`), and a failed rename's in the editor's own path field, whose
        remedy is picking a different name from the suggestions that produced the last one.

        The rename row is an **error**, not a warning: warnings here describe a state that makes acting
        unsafe, while this describes an action that already went wrong
        (`MessageBannerSeverity`) and left the document as it was.

        :returns: one row per :attr:`~RehuDocumentModel.lock_reasons` entry, in the same order, then one per
            :attr:`~RehuDocumentModel.unreadable_sidecars` entry and a row saying so while the user's own state is
            read-only (#568), then a row while the document waits for its storage
            (:attr:`~RehuDocumentModel.storage_wait`, #698), then a reading row while
            the document waits for its file (:attr:`~RehuDocumentModel.reading`, #564), then an error row while
            the document's file or folder is :attr:`~RehuDocumentModel.gone` (#497), then a refused-save
            row while :attr:`~RehuDocumentModel.conflict` stands (#416), or else a changed-on-disk row while
            :attr:`~RehuDocumentModel.changed_on_disk` is set (#487), then a pending-save row while
            :attr:`~RehuDocumentModel.pending_save` says something and no conflict row shows, or else a saving row
            while :attr:`~RehuDocumentModel.saving`, then an upgrade row when
            :attr:`~RehuDocumentModel.upgradable` is set, then a row while
            :attr:`~RehuDocumentModel.progress_unsaved` says watch progress is not being saved (#316), then a rename
            row when
            :attr:`~RehuDocumentModel.rename_error` is non-empty -- with the magnifier while
            :attr:`~RehuDocumentModel.rename_held` names the record (#505) -- then the checksum and conversion-backup
            rows, then whatever `.ScrapeActions.notice` says about the current or last dropped scrape
            (#272), then whatever `.ImageDownloads.notice` says about an image acquisition in flight or
            its last failure (#73), then a row while many content images are being copied out, with its *Cancel* (#817).
        """
        model = self.__model
        notices = [Notice(MessageBannerSeverity.WARNING, reason.message) for reason in model.lock_reasons]
        notices.extend(
            Notice(MessageBannerSeverity.WARNING, reason + UNREADABLE_SIDECAR_REMEDY)
            for reason in model.unreadable_sidecars
        )
        if model.user_state_locked:
            notices.append(Notice(MessageBannerSeverity.WARNING, OWN_SIDECAR_MESSAGE))
        notices.extend(self.__storage_wait_rows())
        if model.reading is not None:
            notices.append(Notice(MessageBannerSeverity.INFO, READING_MESSAGE.format(path=model.reading)))
        if model.gone:
            notices.append(Notice(MessageBannerSeverity.ERROR, model.gone + GONE_REMEDY))
        if model.conflict is not None:
            notices.append(Notice(MessageBannerSeverity.WARNING, CONFLICT_MESSAGE))
        elif model.changed_on_disk:
            notices.append(Notice(MessageBannerSeverity.WARNING, CHANGED_ON_DISK_MESSAGE))
        # what the row says comes first: a save out there is *pending* or *waiting* until it is writing, which is the
        # one moment its row says nothing and *Saving…* is the honest word
        if model.pending_save and model.conflict is None:
            notices.append(Notice(MessageBannerSeverity.WARNING, model.pending_save))
        elif model.saving:
            notices.append(Notice(MessageBannerSeverity.INFO, SAVING_MESSAGE))
        if model.upgradable:
            notices.append(Notice(MessageBannerSeverity.INFO, UPGRADE_MESSAGE))
        if model.progress_unsaved:
            notices.append(Notice(MessageBannerSeverity.WARNING, model.progress_unsaved))
        if model.rename_error:
            find_holders = self.__find_holders_action if model.rename_held is not None else None
            notices.append(
                Notice(
                    MessageBannerSeverity.ERROR, model.rename_error, find_holders, dismiss=model.dismiss_rename_error
                )
            )
        notices.extend(self.__checksum_notices())
        if self.__conversion_backups.notice:
            # information, not a warning: retained backups are the resource's own original .tc and
            # screenshots, worth knowing about but nothing here is at risk (#193, #290)
            notices.append(
                Notice(
                    MessageBannerSeverity.INFO,
                    self.__conversion_backups.notice,
                    dismiss=self.__conversion_backups.dismiss_notice,
                )
            )
        notices.extend(self.__scrapes.notice)
        notices.extend(self.__image_downloads.notice)
        if self.__image_copies is not None:
            notices.extend(self.__image_copies.notice)
        return notices

    @property
    def __image_copies(self) -> ImageCopies | None:
        """What copies several images of the Content Images grid at once (#817), while there is that grid."""
        return None if self.__content_images_view is None else self.__content_images_view.copies

    def __set_editors_locked(self, locked: bool) -> None:
        """Apply the document's lock to the editor docks -- a lock reason stands
        ([[data-model#write-integrity]]), so editing isn't safe: a newer ``format_version``
        ([[data-model#schema-version]]), or a legacy ``.tc`` awaiting conversion.

        Only the content widget is disabled, not the dock itself: the tab/toggle stay usable, so the
        editor is still viewable, just not editable.

        A **lock-aware** surface is the exception (`LockAware`, #292): it is left enabled and told the
        lock instead, so the field on it can keep showing what it shows and gray only what edits --
        the curation editor's rows and preview are exactly what a `.tc` about to be converted is
        worth looking at. Every field is told either way, since a tab that lost its exemption (a
        rebuild composing an ordinary field onto it) must still see the lock it is now under.

        :param locked: whether the document is locked.
        """
        exempt = self.__form.lock_aware_editor_tabs
        for tab, dock in self.__editor_docks.items():
            dock.widget().setEnabled(not locked or tab in exempt)
        self.__form.set_locked(locked)
        # a part of the form, not the whole of it (#568): the user's own state while their own sidecar is unreadable
        self.__form.set_read_only_fields(USER_STATE_FIELD_NAMES if self.__model.user_state_locked else frozenset())

    def __update_write_action_visibility(self) -> None:
        """Swap the toolbar's write action for whichever one is actually meaningful right now,
        re-reading :attr:`~RehuDocument.legacy_tc` and :attr:`~RehuDocumentModel.upgradable` off the
        model directly rather than taking either as a parameter (both :meth:`__on_lock_reasons_changed`
        and :meth:`__on_upgradable_changed` call this on their own signal, and each needs the *other*
        condition's current value too).

        Two independent swaps, never both active at once (a legacy ``.tc`` has no ``.rehu`` on disk at
        any version yet, so it is never :attr:`~RehuDocumentModel.upgradable`):

        - **legacy_tc**: Save/Revert hide, the two convert actions take their place -- but for a move's staged copy
          (:attr:`~RehuDocumentModel.in_transit`, #739), which nothing may write to.
        - **upgradable**: Save hides, :attr:`upgrade_action` takes its place -- the meaningful write
          action on a clean, older-format document is the upgrade, not a no-op Save; once dirty (or
          once the upgrade lands), :attr:`~RehuDocumentModel.upgradable` drops and Save reappears.

        Revert is unaffected by ``upgradable`` -- re-reading a clean file from disk is still useful
        regardless of its format version, so it stays visible whenever it isn't ``legacy_tc``.
        """
        legacy_tc = self.__model.document.legacy_tc
        upgradable = self.__model.upgradable
        self.__save_action.setVisible(not legacy_tc and not upgradable)
        self.__revert_action.setVisible(not legacy_tc)
        convertible = legacy_tc and not self.__model.in_transit
        self.__convert_keep_backups_action.setVisible(convertible)
        self.__convert_discard_originals_action.setVisible(convertible)
        self.__upgrade_action.setVisible(upgradable)

    def __on_save_triggered(self) -> None:
        """Save this document: hand its edits to the window's save jobs and go back to editing (#497), or -- with
        none -- save here, surfacing an I/O failure as a retry/cancel dialog (#146).

        Backs both the Save action and the Upgrade action -- an upgrade *is* a save
        (:attr:`~RehuDocumentModel.upgradable`). Nothing here depends on whether the save succeeded: the model's own
        signals drive every follow-on (dirty clears, the upgrade offer drops, the banner says what is pending).
        """
        if self.__pending_saves is not None:
            self.__pending_saves.save(self.__host.widget, self.__model)
        else:
            save_or_prompt_retry(self.__host.widget, self.__model)

    def adopt_layout(self, state: bytes | None) -> None:
        """Give a document being opened its layout (#62, #320) -- what `DocumentsDock` calls once the
        widget is parented into the hierarchy (restoring earlier feeds saved splitter sizes to a
        never-laid-out widget). Two cases and no third:

        - opened with a **stored** layout (a session restore): that layout; if it cannot restore
          (corrupted, or not a layout), the type's current layout -- its saved default,
          else as-built;
        - opened with **none** (a file opened fresh): the type's current layout, the same way.

        A :attr:`~RehuDocumentModel.pending` placeholder keeps its stored blob
        (:attr:`__opened_with_state`) to restore again once its first read has built its type's docks,
        and the fallback is decided then, against the real type.

        :param state: the document's own stored layout, or ``None`` when it has none.
        """
        if state is not None and self.__model.pending:
            self.restore_state(state)
            self.__opened_with_state = state
            return
        if state is not None and self.restore_state(state):
            return
        # the empty type's as-built is not the reader build a placeholder was made with, so it is
        # applied even with no default saved -- a placeholder whose first read is untyped (#354)
        if self.__default_layouts().state_for(self.layout_type) or not self.layout_type:
            self.apply_default_layout()

    def apply_default_layout(self) -> None:
        """Apply this type's saved default dock layout, or this document's own as-built layout when no
        **usable** default is saved for it (#62, #320) -- the toolbar action's slot, and what
        :meth:`adopt_layout` reaches for on a document opened with no stored layout. Reads the type
        the document has **now**: a tutorial switched to a reference pack applies the pack default,
        onto the docks it has.

        Falls back on :meth:`restore_state` *failing*, not merely on the stored blob being empty: an
        empty blob is "never saved" (or reset), but a non-empty one can be just as unusable --
        corrupted, or not a layout -- and treating it as a default would make this
        a permanent silent no-op rather than the reset the action promises.
        """
        if not self.restore_state(self.__default_layouts().state_for(self.layout_type)):
            self.__restore_as_built()

    def __default_layouts(self) -> DefaultLayoutSettings:
        """The per-type default layouts of this document's namespace (#380).

        :returns: the shared settings for :attr:`__layout_namespace`.
        """
        return shared_default_layout_settings_in(self.__layout_namespace)

    def __restore_as_built(self) -> None:
        """Restore this document's as-built layout for the type it has now: the reader build captured
        at construction, narrowed to the Main Editor alone for the empty type (#354)."""
        self.restore_state(self.__factory_state)
        if not self.layout_type:
            self.__show_main_editor_alone()

    def __show_main_editor_alone(self) -> None:
        """Lay this document out as a type-less one opens (#354): the Main Editor shown and current,
        both viewers hidden. Every other editor, the inspection set and the type's own docks are
        hidden as-built already; everything stays one toolbar toggle away."""
        for viewer_dock in self.__viewer_docks.values():
            self.__hide_dock(viewer_dock)
        main_editor_dock = self.__editor_docks[EDITOR_MAIN_TAB]
        self.__show_dock(main_editor_dock)
        main_editor_dock.setAsCurrentTab()  # pylint: disable=no-member

    def __on_save_default_layout(self) -> None:
        """Save this document's current dock layout as the default every newly opened document of its
        type adopts (#62, #320) -- the layout-only subset (:meth:`save_layout_state`), never
        per-document widget state."""
        settings = self.__default_layouts()
        settings.states[self.layout_type] = self.save_layout_state()  # pylint: disable=unsupported-assignment-operation
        settings.save()

    def __on_reset_default_layout(self) -> None:
        """Clear this type's saved default layout and no other's (#62, #320); a later "Apply default
        layout" falls back to each document's own as-built layout again."""
        settings = self.__default_layouts()
        settings.states.pop(self.layout_type, None)
        settings.save()

    def __update_default_layout_actions(self) -> None:
        """Label the Save/Reset entries with the type whose default they touch (#320) -- "(no type)"
        included: the empty type's layout is saved and reset like any other's (#354)."""
        label = type_label(self.layout_type)
        self.__save_default_layout_action.setText(SAVE_DEFAULT_LAYOUT_LABEL.format(type=label))
        self.__reset_default_layout_action.setText(RESET_DEFAULT_LAYOUT_LABEL.format(type=label))

    def __on_image_activated(self, path: Path) -> None:
        """Open ``path`` maximized, on whichever surface the user's settings ask for (#160).

        Opens against the whole curated set (#161), not the one screenshot: ``path`` says where to
        start, and the viewer navigates from there. The viewer is parented to the host's widget in every
        mode, so a document closed underneath it takes it down too -- there is no way to be left with
        a screenshot of a document that no longer exists. It deletes itself on dismiss, so nothing is
        retained here between openings; a second click while one is up -- reachable in full-screen
        mode, whose separate window leaves the strip exposed -- simply opens a newer viewer, and the
        tracked reference follows the newest.

        :param path: the screenshot the user clicked in the strip.
        """
        self.__viewer_follows_curation = True
        images = self.__curated_images if path in self.__curated_images else [path]
        self.__open_image_viewer(self.__path_source(images), images.index(path), viewer_set=CURATED_SET)

    def __record_folder(self) -> Path | None:
        """The folder this document's record sits in -- what an image file taken out is named relative to (#395).

        :returns: the folder; ``None`` while the document has no local path.
        """
        path = self.__model.path
        return path.parent if path is not None else None

    def __staging_origin(self) -> str:
        """What an image taken out of this document is named by: its id, else where its record is (#395).

        Asked at every export, so a record saved for the first time, or renamed, since the document opened is
        named as it is now.

        :returns: the origin, as :func:`rehuco_core.staging_origin` says.
        """
        return staging_origin(self.__model.document.id, self.__model.path)

    def __path_source(self, images: list[Path]) -> PathImageSource:
        """An image source over ``images`` that names each relative to this document's directory.

        :param images: the files, in navigation order.
        :returns: the source.
        """
        path = self.__model.path
        return PathImageSource(images, path.parent if path is not None else None)

    def __on_folder_images_activated(self, images: object, clicked: object) -> None:
        """Open an image double-clicked in the Files sub-dock, against its whole folder (#266).

        Deliberately **not** :attr:`__curated_images`: the browser is a view of the folder, so what it
        opens is every image sitting there -- a screenshot curated out of the lightbox, and a
        neighboring resource's, included ([[data-model#image-meanings]]). The set arrives with the
        activation rather than being recomputed here, since the browser is the thing that knows which
        folder is on screen.

        :param images: the folder's image paths, in the order the browser draws them.
        :param clicked: the one to open first.
        """
        if isinstance(images, list) and isinstance(clicked, Path) and clicked in images:
            self.__viewer_follows_curation = False
            self.__open_image_viewer(self.__path_source(images), images.index(clicked), viewer_set=FOLDER_SET)

    def __on_video_activated(self, key: str, position: float | None = None) -> None:
        """Play a video double-clicked in the Files or Tree sub-dock, in this document's one player (#317, #572).

        It jumps to that video of the whole tutorial, whichever folder the browser is in, and plays it from where it
        was left -- or from ``position``, the time of a timestamp in the Tree. Told first, so the dock that shows next
        finds the player already asked and does not load another; the dock is then shown and made current, so a
        video started from the browser is seen playing. A second double-click while one plays points the same player
        at the other video rather than opening another.

        :param key: the content key of the video to play.
        :param position: where to start it, in seconds; ``None`` for where it was left.
        """
        if self.__player_view is None or self.__player_dock is None:
            return
        self.__player_view.jump(key, position)
        self.__player_dock.toggleView(True)
        self.__player_dock.setAsCurrentTab()
        self.__on_video_clicked(key)

    def __on_video_clicked(self, key: str) -> None:
        """Show the notes of a video clicked in the Files or Tree sub-dock, without loading it in the player (#573).

        :param key: the content key of the video.
        """
        if self.__notes_panel is not None:  # pragma: no branch -- a tutorial has its notes whenever it has these docks
            self.__notes_panel.set_video(key)

    def __on_surface_clicked(self) -> None:
        """Show the notes of the video the player has loaded again, after a click on its picture (#573)."""
        if (
            self.__notes_panel is not None and self.__player_view is not None
        ):  # pragma: no branch -- a tutorial has both
            self.__notes_panel.set_video(self.__player_view.current_key)

    def __on_video_link(self, key: str, position: float | None) -> None:
        """Take the player to the video a link in a note names, at the time it gives (#573).

        A video already loaded goes to the time and plays or stays paused as it was; another is loaded paused there,
        as previous and next load theirs. The player is shown, so the reader sees where the link led.

        :param key: the content key of the video.
        :param position: the time in seconds, or ``None`` for none.
        """
        if self.__player_view is None or self.__player_dock is None:  # pragma: no cover  (a tutorial has both)
            return
        self.__player_view.seek(key, position)
        self.__player_dock.toggleView(True)
        self.__player_dock.setAsCurrentTab()
        self.__on_video_clicked(key)

    def __on_note_requested(self, key: str, position: float) -> None:
        """Add a timestamp to a video's notes, as the player's *Add note at* asks (#573): recorded, with the notes dock,
        its mode and the focus left as they are (#574).

        :param key: the content key of the video.
        :param position: the time in seconds the timestamp is at.
        """
        if self.__notes_panel is not None:  # pragma: no branch -- the player and the notes come and go together
            self.__notes_panel.add_note(key, position)

    def __on_notes_toggled(self, visible: bool) -> None:
        """Write what was typed as the notes dock is closed (#573).

        :param visible: whether the dock is now shown.
        """
        if not visible and self.__notes_panel is not None:
            self.__notes_panel.flush()

    def __on_player_toggled(self, visible: bool) -> None:
        """Load the video watched last as the player's dock is shown, and stop the player as it is closed (#317).

        **Shown:** the player loads, paused, the video the reader watched last, where they left it -- nothing plays
        until they press play. **Closed:** nothing plays on out of sight and the file is let go, so the folder can be
        renamed: the OS refuses to rename a folder with a video open in it, and a closed dock is the moment the Content
        Images dock lets go of its archives for the same reason (#355). Where it stopped is recorded.

        :param visible: whether the dock is now shown.
        """
        if self.__player_view is None:  # pragma: no cover  (only the player's own dock reports it, and it has a view)
            return
        if visible:
            self.__player_view.load_last()
        else:
            self.__player_view.stop()

    def __on_content_image_activated(self, index: int) -> None:
        """Open a content image double-clicked in the Content Images dock, against the whole pack (#221).

        Not :attr:`__curated_images` either: an archive's members are what the grid shows, and a
        curation edit says nothing about them ([[data-model#image-meanings]]).

        :param index: the clicked position in the dock's source.
        """
        if self.__content_images_view is None:
            return
        self.__viewer_follows_curation = False
        source = self.__content_images_view.source
        viewer = self.__open_image_viewer(source, index, viewer_set=CONTENT_SET)
        viewer.closed.connect(lambda: self.__on_content_viewer_closed(viewer, source))

    def __on_content_viewer_closed(self, viewer: ImageLightbox, source: ImageSource) -> None:
        """Select the image the viewer was on when it closed back in the grid, scrolled into view and
        its group expanded if it was collapsed -- when the setting asks for it (#221).

        The setting is read **now**, at the close, which is the only moment it applies: flipping it
        while a viewer is up decides what that viewer's close does. Skipped when the grid has since
        been re-enumerated under the viewer: its positions would then name other images.

        :param viewer: the viewer that closed.
        :param source: the grid's source it was opened over.
        """
        if not shared_image_viewer_settings().lightbox_select_last_viewed:
            return
        if self.__content_images_view is None or self.__content_images_view.source is not source:
            return
        self.__content_images_view.reveal(viewer.current_index)

    def __open_image_viewer[Viewer: ImageLightbox](
        self,
        source: ImageSource,
        index: int,
        viewer_class: Callable[..., Viewer] = ImageLightbox,
        *,
        viewer_set: str,
        restored: MaximizedView | None = None,
    ) -> Viewer:
        """Open ``source[index]`` maximized, on whichever surface the settings ask for.

        Shared by the four activation routes -- the viewer strip's curated set (#161), the Files
        sub-dock's folder (#266), the Content Images dock's archives (#221) and the images editor's
        rows (#370) -- so where a maximized image opens, what it is parented to and how it is tracked
        are decided once rather than per caller. Every route gets the read-only `ImageLightbox` unless
        it names another class: only the images editor does, for its `CuratingImageLightbox`.

        :param source: the set the viewer navigates.
        :param index: where in that set to start.
        :param viewer_class: what to build -- `ImageLightbox` or a subclass taking the same arguments.
        :param viewer_set: which set ``source`` is, for a session to remember it by.
        :param restored: the session's view this reopens, whose surface, info and row it takes over the settings'.
        :returns: the viewer, revealed.
        """
        # whichever route opens this one, it is not the editor's until that route says so (#370)
        self.__curation_selector = None
        # and whichever opens it, the reader has moved on from what the session remembered
        self.__drop_held_view()
        self.__viewer_set = viewer_set
        settings = shared_image_viewer_settings()
        # resolved here, not at construction: a document that has never shown a row follows whatever
        # the shared setting says right now, including a change applied while it sat open (#161)
        strip_visible = settings.strip_visible if self.__image_strip_visible is None else self.__image_strip_visible
        mode = viewer_mode_for(QApplication.keyboardModifiers(), settings.mode)
        info_visible = settings.lightbox_info_visible
        if restored is not None:
            mode = OverlayMode.stored(restored.mode, mode)
            strip_visible = strip_visible if restored.strip is None else restored.strip
            info_visible = info_visible if restored.info is None else restored.info
        viewer = viewer_class(
            source,
            index,
            mode,
            self.__host.widget,
            loader=self.__thumbnail_loader,
            strip_visible=strip_visible,
            strip_height=settings.lightbox_image_height,
            info_visible=info_visible,
            backdrop=QColor(settings.lightbox_backdrop),
            double_click_closes=settings.lightbox_double_click_closes,
            exporter=self.__image_exporter,
        )
        self.__image_viewer = viewer
        # cleared on both paths: dismissal (which hides it before Qt gets round to deleting it) and
        # destruction by any other route, so take_focus can never reach a viewer that is on its way out
        viewer.closed.connect(lambda: self.__on_image_viewer_gone(viewer))
        viewer.destroyed.connect(lambda: self.__on_image_viewer_gone(viewer))
        viewer.strip_visible_changed.connect(self.__on_strip_visible_changed)
        viewer.reveal()
        if restored is not None:
            self.maximized_restored.emit(viewer)
        return viewer

    def __on_curated_images_changed(self, images: list[Path]) -> None:
        """Adopt a rebuilt curated screenshot set, and re-point an open viewer at it (#161).

        Fires for the field's initial population as much as for a later curation edit or scanner swap,
        which is what makes the set available before the first thumbnail can be clicked.

        :param images: the field's whole current screenshot set, in strip order.
        """
        self.__curated_images = list(images)
        if self.__image_viewer is not None and self.__viewer_follows_curation:
            self.__image_viewer.set_source(self.__path_source(self.__curated_images))
        self.__open_held_view()

    def __on_curation_viewer_requested(self, selector: ImageSelector, row: int) -> None:
        """Open a curating viewer over every row of the images editor, on ``row`` (#370).

        Every row, not the curated set: a hidden screenshot and one not yet numbered are exactly what
        the editor is for. The viewer's four requests go straight to the editor's own slots, which
        carry them out through the list's actions -- so the viewer answers the same rules the buttons
        do and never touches a file itself. Both ends are QObjects, so either one dying drops them; and
        the editor dying first (a form rebuild) closes the viewer, which would otherwise browse rows
        nothing could act on any more.

        :param selector: the images editor asking.
        :param row: the row double-clicked.
        """
        self.__open_curating_viewer(selector, row)

    def __open_curating_viewer(self, selector: ImageSelector, row: int, restored: MaximizedView | None = None) -> None:
        """Open a curating viewer over every row of the images editor, its requests going to the editor.

        :param selector: the images editor.
        :param row: the row to start on.
        :param restored: the session's view this reopens, if it does.
        """
        self.__viewer_follows_curation = False
        viewer = self.__open_image_viewer(
            self.__rows_source(selector), row, CuratingImageLightbox, viewer_set=CURATING_SET, restored=restored
        )
        self.__curation_selector = selector
        viewer.delete_requested.connect(selector.delete_requested_at)
        viewer.visibility_toggle_requested.connect(selector.toggle_visibility_at)
        viewer.convert_requested.connect(selector.convert_requested_at)
        viewer.move_requested.connect(selector.move_requested_at)
        selector.destroyed.connect(viewer.close)

    def __on_curation_rows_changed(self, selector: ImageSelector) -> None:
        """Re-point an open curating viewer at the editor's rebuilt rows (#370).

        The rows' keys are the files themselves, so the viewer keeps the image it was on through a
        move or a convert -- both renames -- and falls back to the position a delete emptied, which is
        the row the editor made current in its place; an emptied list closes it.

        :param selector: the images editor whose rows changed.
        """
        if self.__image_viewer is not None and self.__curation_selector is selector:
            self.__image_viewer.set_source(self.__rows_source(selector))
        self.__open_held_view()

    def __rows_source(self, selector: ImageSelector) -> ScreenshotRowsImageSource:
        """An image source over every row of ``selector``, naming each relative to this document's directory.

        :param selector: the images editor.
        :returns: the source.
        """
        path = self.__model.path
        return ScreenshotRowsImageSource(selector.screenshot_states(), path.parent if path is not None else None)

    def __on_strip_visible_changed(self, visible: bool) -> None:
        """Remember the viewer's thumbnail-row choice as the user toggles it (#161).

        Kept **here**, on the document, and persisted with its dock layout -- deliberately *not*
        written back to the shared settings, which would let one document's toggle decide how every
        other document's viewer opens. The viewer reports the toggle rather than storing it either
        way, so it stays free of any dependency on where the answer is kept.

        :param visible: the row's new visibility.
        """
        self.__image_strip_visible = visible

    def __on_default_strip_visible_changed(self, visible: bool) -> None:
        """Apply the newly-configured starting point to this document's viewer if one is open (#161).

        So that applying the setting is something the user can *see* happen, rather than a promise
        about the next viewer they open. A viewer picks it up through its own toggle, which reports
        back through :meth:`__on_strip_visible_changed` -- so the document ends up remembering the
        applied value exactly as if the user had clicked the toggle themselves. A document with no
        viewer open is left alone: it resolves the setting afresh whenever it does open one.

        :param visible: the newly-configured starting visibility.
        """
        if self.__image_viewer is not None:
            self.__image_viewer.set_strip_visible(visible)

    def __on_lightbox_image_height_changed(self, height: int) -> None:
        """Resize an open viewer's thumbnail row to the newly-configured height (#161).

        :param height: the newly-configured row height.
        """
        if self.__image_viewer is not None:
            self.__image_viewer.set_strip_height(height)

    def __follow_analysis_settings(self) -> None:
        """Have the Content Images dock follow the settings of tagging and redaction as they change (#805)."""
        # the `<name>_changed` signals are what `SimpleProperty` synthesizes; the checker cannot see them
        analysis: Any = shared_reference_images_settings().analysis
        for signal in (
            analysis.redaction_enabled_changed,
            analysis.analyze_on_read_changed,
            analysis.redo_outdated_on_read_changed,
            analysis.detector_changed,
            analysis.rules_changed,
            analysis.show_detection_markers_changed,
        ):
            self.__connect(signal, self.__on_analysis_settings_changed)

    def __on_analysis_settings_changed(self) -> None:
        """Tell the images listed what is to be done to each before it is shown, and what is drawn over it."""
        if self.__content_images_model is not None:
            self.__set_analysis(self.__content_images_model)

    @staticmethod
    def __set_analysis(content_model: ContentImagesModel) -> None:
        """Hand a model the settings of tagging and redaction as they are now.

        :param content_model: the images' model.
        """
        analysis = shared_reference_images_settings().analysis
        content_model.set_analysis(
            enabled=analysis.analyze_on_read,
            redaction=analysis.redaction_enabled,
            redo_outdated=analysis.redo_outdated_on_read,
        )
        content_model.set_redaction(
            analysis.rules if analysis.redaction_enabled else None, analysis.shows_detection_markers
        )

    def __follow_image_settings(self, image_settings: ImageViewerSettings) -> None:
        """Subscribe to every image setting this document applies live: the maximized viewer's row,
        height, info overlay, backdrop and double-click dismissal, the app-wide previews toggle (#161,
        #71, #221), and the Content Images dock's clamp and banners (#221).

        Bound methods of this QObject, so Qt severs them when this object is destroyed, and remembered
        for :meth:`teardown` to sever sooner -- the settings object is a process-wide singleton that long
        outlives any one document.

        :param image_settings: the shared settings.
        """
        # the `<name>_changed` signals are what `SimpleProperty` synthesizes; the checker cannot see them
        settings: Any = image_settings
        subscriptions = (
            (settings.strip_visible_changed, self.__on_default_strip_visible_changed),
            (settings.lightbox_image_height_changed, self.__on_lightbox_image_height_changed),
            (settings.previews_visible_changed, self.__on_previews_visible_changed),
            (settings.lightbox_info_visible_changed, self.__on_lightbox_info_visible_changed),
            (settings.lightbox_backdrop_changed, self.__on_lightbox_backdrop_changed),
            (settings.lightbox_double_click_closes_changed, self.__on_lightbox_double_click_closes_changed),
            (settings.content_rows_min_height_changed, self.__on_content_rows_changed),
            (settings.content_rows_max_height_changed, self.__on_content_rows_changed),
            (settings.content_banners_changed, self.__on_content_banners_changed),
            (settings.content_strip_zip_folder_changed, self.__on_content_banners_changed),
        )
        for signal, slot in subscriptions:
            self.__connect(signal, slot)

    def __on_lightbox_info_visible_changed(self, visible: bool) -> None:
        """Show or hide an open viewer's info overlay as the setting is applied (#221) -- the same
        live push :meth:`__on_lightbox_image_height_changed` makes, so Apply is something to watch.

        :param visible: the newly-configured visibility.
        """
        if self.__image_viewer is not None:
            self.__image_viewer.set_info_visible(visible)

    def __on_lightbox_backdrop_changed(self, color: str) -> None:
        """Repaint an open viewer's backdrop as the setting is applied (#221), the same live push the
        row height and the info overlay get.

        :param color: the newly-configured color, as ``#rrggbb``.
        """
        if self.__image_viewer is not None:
            self.__image_viewer.set_backdrop(QColor(color))

    def __on_lightbox_double_click_closes_changed(self, closes: bool) -> None:
        """Allow or refuse an open viewer's double-click dismissal as the setting is applied (#221).

        :param closes: whether a double-click on the image now closes the viewer.
        """
        if self.__image_viewer is not None:
            self.__image_viewer.set_double_click_closes(closes)

    def __on_content_rows_changed(self) -> None:
        """Re-pack the Content Images dock under the newly-applied row-height clamp (#221).

        Connected to both bounds' signals and reads neither payload: the view takes the pair, and
        either one changing means the pair did.
        """
        if self.__content_images_view is not None:
            settings = shared_image_viewer_settings()
            self.__content_images_view.set_clamp(settings.content_rows_min_height, settings.content_rows_max_height)

    def __on_content_banners_changed(self) -> None:
        """Re-pack the Content Images dock under the newly-applied banner boxes (#221), same shape as
        :meth:`__on_content_rows_changed`."""
        if self.__content_images_view is not None:
            self.__content_images_view.set_flags(self.__content_display_flags())

    @staticmethod
    def __content_display_flags() -> ContentDisplayFlags:
        """The banner boxes as currently applied.

        :returns: the flags.
        """
        settings = shared_image_viewer_settings()
        return ContentDisplayFlags(settings.content_banners, settings.content_strip_zip_folder)

    def __on_previews_visible_changed(self, visible: bool) -> None:
        """Blank the Content Images grid's thumbnails, and dismiss this document's maximized viewer,
        the moment previews are hidden app-wide (#71, #221).

        Hiding previews is meant to clear every image off screen -- a maximized one left open
        would defeat that, and its own thumbnail row would no longer be reachable to dismiss it from.
        Previews reappearing opens nothing back up: the point was decluttering, not remembering to
        reopen whatever happened to be up. A document with no viewer open is left alone either way.

        :param visible: whether previews are newly visible; ``False`` dismisses an open viewer.
        """
        if self.__content_images_view is not None:
            self.__content_images_view.set_previews_visible(visible)
        if not visible and self.__image_viewer is not None:
            self.__image_viewer.close()

    def __on_image_viewer_gone(self, viewer: ImageLightbox) -> None:
        """Forget ``viewer`` once dismissed or destroyed -- unless a newer one already replaced it (#160).

        Identity-guarded rather than clearing blindly: in full-screen mode the strip stays reachable
        behind the viewer's separate window, so a second screenshot can open while the first is still
        being torn down, and the first's late ``destroyed`` must not null the reference to the second.

        :param viewer: the viewer reporting itself gone.
        """
        if self.__image_viewer is viewer:
            self.__image_viewer = None
            self.__curation_selector = None

    def __on_convert_triggered(self, *, keep_backups: bool) -> None:
        """Convert this document, confirming first if it would overwrite an already-converted ``.rehu``,
        and -- for Discard Originals -- if the discard is permanent.

        One deletion policy (#312): with the originals bound for the Recycle Bin nothing is asked up
        front, and the `AskingDeleter` puts the permanent question only if the bin then proves
        unreachable; with the bin off, the discard is confirmed here, naming the ``.orig`` files it
        will remove. Both questions are silenced by **Clear backups without asking**, the box each of
        them carries (#313) -- `confirm_delete` is the whole of that gate. Two dialogs in the rare
        overwrite-and-discard case rather than one merged question: they are different decisions, and
        a No to either leaves the ``.tc`` untouched.

        :param keep_backups: whether to keep ``.orig`` backups of the ``.tc`` and legacy screenshots.
        """
        parent = self.__host.widget
        path = self.__model.path
        target = path.with_suffix(".rehu") if path is not None else None
        buttons = QMessageBox.StandardButton
        overwrite = False
        if target is not None and target.exists():
            answer = QMessageBox.warning(
                parent,
                "Overwrite Existing File",
                f'"{target.name}" already exists. Convert and overwrite it?',
                buttons.Yes | buttons.No,
                buttons.No,
            )
            if answer != buttons.Yes:
                return
            overwrite = True
        # what a discard would actually delete: the .orig siblings a conversion parks the originals
        # under, so either question can name them rather than the files they came from
        backups = [backup_path(original) for original in originals_to_back_up(path, target)] if path and target else []
        if not keep_backups:
            listed = "\n".join(f"  {backup.name}" for backup in backups)
            question = f"Permanently delete the originals after converting? This cannot be undone.\n\n{listed}"
            if not confirm_delete(parent, DeletionKind.BACKUPS, "Discard Originals", question):
                return
        try:
            self.__model.convert(
                keep_backups=keep_backups,
                overwrite=overwrite,
                deleter=AskingDeleter(configured_deleter(), DeletionKind.BACKUPS, parent=parent, files=backups),
            )
        except OSError as exc:
            QMessageBox.critical(parent, "Conversion Failed", f"Could not convert the document:\n\n{exc}")

    def __add_docks(
        self,
        grids: dict[FieldsTab, QWidget],
        kind: str,
        position: QtAds.DockWidgetArea,
        area: QtAds.CDockAreaWidget | None = None,
        min_heights: Mapping[FieldsTab, int] | None = None,
    ) -> dict[FieldsTab, QtAds.CDockWidget]:
        """Build one dock per tab, stacked together into a single area, theming each dock's toggle
        action from the tab's SVG icon.

        :param grids: the ``{tab: grid widget}`` mapping (from `FieldsForm`).
        :param kind: ``"viewer"`` or ``"editor"`` -- namespaces the dock object names.
        :param position: the dock area the first tab opens into when ``area`` is ``None``; later tabs
            stack into whichever area that turns out to be.
        :param area: an existing area to stack every tab into instead of opening one at ``position``
            -- how Main View joins the editors' left area rather than taking a third of the width to
            itself (#299).
        :param min_heights: a size floor per tab, for the tabs whose content looks bad squeezed thin --
            most tabs are left with QtAds's own (near-zero) default.
        :returns: the built docks, keyed by tab.
        """
        docks: dict[FieldsTab, QtAds.CDockWidget] = {}
        for tab, widget in grids.items():
            dock = self.__make_dock(
                f"{kind}:{tab.text}", tab.text, widget, min_content_height=(min_heights or {}).get(tab)
            )
            if area is None:
                area = self.__dock_manager.addDockWidget(position, dock)
            else:
                self.__dock_manager.addDockWidget(QtAds.CenterDockWidgetArea, dock, area)
            ActionIconThemeHandler(dock.toggleViewAction(), tab.icon)
            docks[tab] = dock
        if docks:
            # later tabs open as the current one; make the first (e.g. the main editor) current instead
            next(iter(docks.values())).setAsCurrentTab()
        return docks

    def __add_viewer_docks(self, grids: dict[FieldsTab, QWidget]) -> dict[FieldsTab, QtAds.CDockWidget]:
        """Build the viewer docks across **both** areas: Description View alone on the right, every
        other viewer tab stacked into the editors' left area (#299).

        Splitting them is the point of the split: the strip and the description are the two tall,
        scrolling things the old single surface held, and side by side they no longer compete with the
        record fields -- or each other -- for height. Main View leads the left area (a just-added dock
        opens as its area's current tab, and the editors behind it are hidden immediately after), so a
        document still opens showing read-only fields on the left, exactly where the main editor's own
        first tab used to be.

        :param grids: the whole ``{tab: grid widget}`` viewer mapping (from `FieldsForm`).
        :returns: the built docks, keyed by tab, Main View first -- the order the toolbar's toggles and
            :meth:`toggle_action`'s lookup both read.
        """
        editor_area = next(iter(self.__editor_docks.values())).dockAreaWidget() if self.__editor_docks else None
        main_grids = {tab: grid for tab, grid in grids.items() if tab is not VIEWER_DESCRIPTION_TAB}
        description_grids = {tab: grid for tab, grid in grids.items() if tab is VIEWER_DESCRIPTION_TAB}
        return {
            **self.__add_docks(main_grids, "viewer", QtAds.LeftDockWidgetArea, area=editor_area),
            **self.__add_docks(description_grids, "viewer", QtAds.RightDockWidgetArea),
        }

    def __hide_dock(self, dock: QtAds.CDockWidget) -> None:
        """Hide ``dock`` as part of building the default layout, without the hide being mistaken for a
        user toggle.

        Guarded like a layout restore: a programmatic hide is not a user toggle, so
        :meth:`__on_view_toggled` must not stash the (zero, area-collapsed) sizes it would see here and
        later re-apply when the dock is shown.

        :param dock: the dock to start hidden.
        """
        self.__restoring_layout = True
        try:
            dock.toggleView(False)
        finally:
            self.__restoring_layout = False

    def __show_dock(self, dock: QtAds.CDockWidget) -> None:
        """Show ``dock`` as part of building a layout -- :meth:`__hide_dock`'s twin, guarded the same
        way so :meth:`__on_view_toggled` does not re-apply stashed sizes from some unrelated toggle.

        :param dock: the dock to show.
        """
        self.__restoring_layout = True
        try:
            dock.toggleView(True)
        finally:
            self.__restoring_layout = False

    def __description_view_dock(self) -> QtAds.CDockWidget | None:
        """The Description View dock -- the right-hand area's own, which every hidden inspection dock
        stacks into and which is put back as that area's current tab afterward (#299).

        The right area is where the single ``Viewer`` dock sat before the split, so stacking there keeps
        the inspection set exactly where revealing one has always put it.

        :returns: that dock; whichever viewer dock exists when this document composes no Description
            View, and ``None`` when it has no viewer docks at all.
        """
        return self.__viewer_docks.get(VIEWER_DESCRIPTION_TAB) or next(iter(self.__viewer_docks.values()), None)

    def __add_inspection_docks(self, model: RehuDocumentModel) -> tuple[QtAds.CDockWidget, QtAds.CDockWidget]:
        """Build the two read-only inspection docks (#111) -- the live **Save Preview** and the verbatim
        **On Disk** file -- stacked as tabs beside the viewer docks but **hidden by default**.

        Both are built once and reused for the model's lifetime rather than rebuilt per reveal, but
        neither tracks the model on the per-keystroke path while hidden: `SavePreviewView` defers its
        re-serialization until next shown, and `OnDiskView` only re-reads at file-touching seams
        regardless of visibility. Each is stacked into the Description View's right-hand area
        (:meth:`__description_view_dock`) so revealing it lands where the single ``Viewer`` dock's tabs
        always were, then hidden -- and that viewer is put back as the current tab by
        :meth:`__add_hidden_inspection_dock` itself, matching :meth:`__add_docks`'s own choice.

        :param model: the view-model both inspection views render from.
        :returns: the ``(save_preview, on_disk)`` docks (both hidden), for the toolbar to add their
            toggle actions.
        """
        save_preview = self.__add_hidden_inspection_dock(
            SAVE_PREVIEW_DOCK_NAME,
            SAVE_PREVIEW_DOCK_TITLE,
            SAVE_PREVIEW_ICON_RESOURCE,
            SavePreviewView(model, self.__host.widget),
        )
        on_disk = self.__add_hidden_inspection_dock(
            ON_DISK_DOCK_NAME, ON_DISK_DOCK_TITLE, ON_DISK_ICON_RESOURCE, OnDiskView(model, self.__host.widget)
        )
        return save_preview, on_disk

    def __build_type_badge(self, model: RehuDocumentModel) -> TypeBadge:
        """Build the resource's type badge, bound to ``model`` so it outlives every form rebuild (#309).

        Painted with the colors the resource's plugin declares for itself, resolved through the registry
        each time so a `convert_tc` swap of ``model.document`` is picked up -- an undeclared color (or a
        not-installed type) falls back to the theme's selection color ([[plugins#plugin-blocks]], #83).
        Driven from the model rather than a field binding, which a type switch's form rebuild destroys.

        :param model: the view-model whose type the badge shows.
        :returns: the badge, seeded to the model's current type and kept live.
        """
        badge = TypeBadge(
            lambda type_key: (model.document.plugins.color(type_key), model.document.plugins.text_color(type_key)),
            type_label,
        )
        badge.on_type(model.resource_type)
        self.__connect(model.resource_type_changed, badge.on_type)  # type: ignore[attr-defined]
        return badge

    def __add_log_dock(self, model: RehuDocumentModel) -> QtAds.CDockWidget:
        """Build **this resource's own** log dock, stacked with the inspection docks and hidden (#200).

        Scoped to the document's **path** ([[appendices.logging#scopes]]), so this surface shows the
        records made about this resource and neither another's nor the app's unscoped ones -- the reader
        who wants those has the window's own log dock. The path is the scope rather than this model
        object because `rehuco_core` is where most of the work is logged, and it knows a path and has
        never heard of a view-model.

        Attached at construction, so the replay puts a conversion that happened before this dock was
        first opened into it ([[appendices.logging#replay]]).

        :param model: the view-model whose path this surface is the log of.
        :returns: the dock, hidden.
        """
        # the `<name>_changed` signals are what `SimpleProperty` synthesizes; the checker cannot see them
        settings: Any = shared_logs_settings()
        dock = self.__add_hidden_inspection_dock(
            LOG_DOCK_NAME,
            LOG_DOCK_TITLE,
            LOG_VIEW_ICON_RESOURCE,
            self.__log_widget,
            insert_mode=QtAds.CDockWidget.eInsertMode.ForceNoScrollArea,
            min_content_height=LOG_DOCK_MIN_HEIGHT,
        )
        self.__log_scope = model.path
        if self.__log_scope is not None:
            self.__log_widget.attach_to(shared_log_bridge(), self.__log_scope)
        self.__connect(model.path_changed, self.__on_log_scope_changed)  # type: ignore[attr-defined]
        self.__connect(settings.resource_limit_changed, self.__on_resource_log_limit_changed)
        self.__connect(settings.app_limit_changed, self.__on_resource_log_limit_changed)
        return dock

    def __add_checksum_dock(self, model: RehuDocumentModel, actions: ChecksumActions) -> QtAds.CDockWidget:
        """Build the per-file checksum dock, stacked with the inspection docks and hidden (#244).

        The same shape and the same place as the #111 pair: hidden by default, its toggle on this
        document's own toolbar.

        :param model: the view-model whose record the table shows.
        :param actions: the document's checksum actions, whose checking pair the dock's toolbar shares.
        :returns: the dock, hidden.
        """
        dock = self.__add_hidden_inspection_dock(
            CHECKSUM_DOCK_NAME,
            CHECKSUM_DOCK_TITLE,
            CHECKSUM_ICON_RESOURCE,
            ChecksumView(model, actions, self.__host.widget),
            insert_mode=QtAds.CDockWidget.eInsertMode.ForceNoScrollArea,
            min_content_height=CHECKSUM_DOCK_MIN_HEIGHT,
        )
        return dock

    def __add_files_dock(self, model: RehuDocumentModel, checksums: ChecksumActions | None) -> QtAds.CDockWidget:
        """Build this resource's own folder browser, stacked with the inspection docks and hidden (#266).

        The same shape and the same place as the #111 pair: hidden by default, its toggle on this
        document's own toolbar. Three of its four activations leave this dock -- a verify goes to the
        document's own checksum actions, a maximized image to :meth:`__on_folder_images_activated`, and
        another resource's record on up through :attr:`record_activated` -- because the browser knows
        what a file *is* and none of what to do about it.

        It follows the app's file announcements (#376) -- a checksum run of this document's finishing among
        them, which the checksum actions announce through the model -- so a verify launched from the
        browser itself becomes visible in it when it lands.

        :param model: the view-model whose folder the browser shows.
        :param checksums: this document's checksum actions, whose *Verify All* the record's row calls,
            or ``None`` where there is no queue to enqueue one on.
        :returns: the dock, hidden.
        """
        # the *action*'s trigger rather than the method behind it: a disabled QAction triggers nothing,
        # so the row honors exactly the enablement the toolbar's Verify does instead of enqueuing a run
        # the toolbar would have refused
        view = FilesView(
            model,
            self.__host.widget,
            verify=None if checksums is None else checksums.verify_action.trigger,
            resource_events=self.__resource_events,
        )
        view.record_activated.connect(self.record_activated)
        view.images_activated.connect(self.__on_folder_images_activated)
        view.video_activated.connect(self.__on_video_activated)
        view.video_clicked.connect(self.__on_video_clicked)
        view.license_activated.connect(self.__on_license_activated)
        view.status_message.connect(self.status_message)
        return self.__add_hidden_inspection_dock(
            FILES_DOCK_NAME,
            FILES_DOCK_TITLE,
            FILES_ICON_RESOURCE,
            view,
            insert_mode=QtAds.CDockWidget.eInsertMode.ForceNoScrollArea,
            min_content_height=FILES_DOCK_MIN_HEIGHT,
        )

    def __build_content_images_view(self, content_model: ContentImagesModel) -> ContentImagesView:
        """Build the justified-row grid over ``content_model``, seeded from the applied settings (#221).

        :param content_model: the entries and their dimensions.
        :returns: the view, wired to open a double-clicked image maximized.
        """
        settings = shared_image_viewer_settings()
        view = ContentImagesView(
            content_model,
            self.__thumbnail_loader,
            self.__host.widget,
            min_height=settings.content_rows_min_height,
            max_height=settings.content_rows_max_height,
            flags=self.__content_display_flags(),
            exporter=self.__image_exporter,
            scan_action=None if self.__image_scans is None else self.__image_scans.scan_action,
        )
        view.set_previews_visible(settings.previews_visible)
        view.image_activated.connect(self.__on_content_image_activated)
        if view.copies is not None:  # pragma: no branch -- this grid always has an exporter
            view.copies.changed.connect(self.__show_banner)
        return view

    def __add_content_images_dock(self, view: ContentImagesView) -> QtAds.CDockWidget:
        """Build the Content Images dock, stacked with the inspection docks and hidden (#221) -- a
        reference pack's own dock (#320), not every document's.

        The same shape and the same place as the #111 pair. Its archives are enumerated **when the
        dock is shown**, not at construction: enumeration opens every archive the resource holds, over
        a NAS mount for the packs that matter, and a document opened to read its fields should not pay
        that. Re-enumerated on every show, which is also how a changed extension set (the Images /
        Files page) reaches it; on a path change (connected at construction, since the archives are
        found relative to it); on the document's first save; and on the panel's own Refresh (#359),
        the one seam a reader controls -- what picks up a zip packed outside the app.

        :param view: the grid.
        :returns: the dock, hidden.
        """
        panel = ContentImagesPanel(view, self.__host.widget)
        # always enabled (#359): the dock's own toggle-and-path-change refresh seams miss a stacked-tab
        # switch and a document's first save, so this is the one way to pick up a change made outside
        # the app on demand -- and the isClosed() guard `__refresh_content_images` otherwise keeps is
        # moot here, since the action only fires while this panel is on screen to be clicked or focused
        panel.refresh_requested.connect(self.__refresh_content_images)
        dock = self.__add_hidden_inspection_dock(
            CONTENT_IMAGES_DOCK_NAME,
            CONTENT_IMAGES_DOCK_TITLE,
            CONTENT_IMAGES_ICON_RESOURCE,
            panel,
            insert_mode=QtAds.CDockWidget.eInsertMode.ForceNoScrollArea,
            min_content_height=CONTENT_IMAGES_DOCK_MIN_HEIGHT,
        )
        dock.viewToggled.connect(self.__on_content_images_toggled)
        return dock

    def __add_player_dock(self, view: PlayerView) -> QtAds.CDockWidget:
        """Build a tutorial's player dock, stacked with the inspection docks and hidden (#317) -- the tutorial's
        own dock (#320), not every document's.

        The same shape and the same place as the #111 pair: hidden by default, its toggle on this document's own
        toolbar. It opens when a video is double-clicked in the Files sub-dock, and stops when it is closed.

        :param view: the player.
        :returns: the dock, hidden.
        """
        dock = self.__add_hidden_inspection_dock(
            PLAYER_DOCK_NAME,
            PLAYER_DOCK_TITLE,
            PLAYER_ICON_RESOURCE,
            view,
            insert_mode=QtAds.CDockWidget.eInsertMode.ForceNoScrollArea,
            min_content_height=PLAYER_DOCK_MIN_HEIGHT,
        )
        dock.viewToggled.connect(self.__on_player_toggled)
        return dock

    def __add_tree_dock(self, view: VideoTreeView) -> QtAds.CDockWidget:
        """Build a tutorial's tree dock, stacked with the inspection docks and hidden (#572), and follow the player.

        Its row actions sit on the dock's title bar, and a video or timestamp double-clicked in it plays in the
        document's one player, as one double-clicked in the Files sub-dock does.

        :param view: the tree.
        :returns: the dock, hidden.
        """
        dock = self.__add_hidden_inspection_dock(
            TREE_DOCK_NAME,
            TREE_DOCK_TITLE,
            TREE_ICON_RESOURCE,
            view,
            insert_mode=QtAds.CDockWidget.eInsertMode.ForceNoScrollArea,
            min_content_height=TREE_DOCK_MIN_HEIGHT,
        )
        dock.setTitleBarActions(view.title_bar_actions)
        QtAdsTitleBarActionVisibility(dock)
        view.video_activated.connect(self.__on_video_activated)
        view.video_clicked.connect(self.__on_video_clicked)
        if self.__player_view is not None:  # pragma: no branch -- a tutorial builds its player first
            self.__player_view.video_changed.connect(view.set_current)
            view.set_current(self.__player_view.current_key)
        return dock

    def __add_notes_dock(self, panel: NotesPanel) -> QtAds.CDockWidget:
        """Build a tutorial's notes dock, stacked with the inspection docks and hidden (#573), and follow the player.

        Its *Edit* action sits on the dock's title bar. The panel shows the notes of the video the player has loaded,
        its links take the player to a time, and the player's *Add note* opens it in edit.

        :param panel: the notes panel.
        :returns: the dock, hidden.
        """
        dock = self.__add_hidden_inspection_dock(
            NOTES_DOCK_NAME,
            NOTES_DOCK_TITLE,
            NOTES_ICON_RESOURCE,
            panel,
            insert_mode=QtAds.CDockWidget.eInsertMode.ForceNoScrollArea,
            min_content_height=NOTES_DOCK_MIN_HEIGHT,
        )
        dock.setTitleBarActions(panel.title_bar_actions)
        QtAdsTitleBarActionVisibility(dock)
        dock.viewToggled.connect(self.__on_notes_toggled)
        panel.video_link_activated.connect(self.__on_video_link)
        if self.__player_view is not None:  # pragma: no branch -- a tutorial builds its player first
            self.__player_view.video_changed.connect(panel.follow_player)
            self.__player_view.note_requested.connect(self.__on_note_requested)
            self.__player_view.surface_clicked.connect(self.__on_surface_clicked)
            panel.set_video(self.__player_view.current_key)
        return dock

    def __add_license_dock(self, panel: LicensePanel) -> QtAds.CDockWidget:
        """Build an asset's License dock, stacked with the inspection docks and hidden (#688).

        Its *Edit* action sits on the dock's title bar, and a double-click on the record's ``.rehuterms`` in the Files
        sub-dock shows it (:meth:`__on_license_activated`).

        :param panel: the license panel.
        :returns: the dock, hidden.
        """
        dock = self.__add_hidden_inspection_dock(
            LICENSE_DOCK_NAME,
            LICENSE_DOCK_TITLE,
            LICENSE_ICON_RESOURCE,
            panel,
            insert_mode=QtAds.CDockWidget.eInsertMode.ForceNoScrollArea,
            min_content_height=LICENSE_DOCK_MIN_HEIGHT,
        )
        dock.setTitleBarActions(panel.title_bar_actions)
        QtAdsTitleBarActionVisibility(dock)
        return dock

    def __on_license_activated(self, path: object) -> None:
        """Show the license text of a record whose ``.rehuterms`` was double-clicked in the Files sub-dock (#688): in
        the License dock, in view mode -- or in the system's app where the record's type has no such dock.

        :param path: the sidecar, as the object-typed relay carried it.
        """
        panel, dock = self.__license_panel, self.__license_dock
        if panel is None or dock is None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            return
        panel.set_editing(False)
        dock.toggleView(True)
        dock.setAsCurrentTab()

    def __on_content_images_toggled(self, visible: bool) -> None:
        """Re-enumerate when the Content Images dock is shown; let go of its archives when it is hidden.

        Nothing reads the archives while the grid is off screen, so the handles close then rather than
        after the cache's own idle period (#355) -- a folder is renameable from Explorer the moment
        the dock goes. The rest of an open pack is still extracted (#804), and opens them again until it is done.

        :param visible: whether the dock is now shown.
        """
        if visible:
            self.__refresh_content_images()
            return
        self.__withdraw_content_images()
        self.__let_go_of_archives(wait_for_readers=False)

    def __on_content_images_path_changed(self) -> None:
        """Let go of the archives at the old path and re-enumerate at the new one (#347).

        The handles are released whether or not the dock is up to show anything: a closed dock's cache
        still holds whatever it last read, and those are exactly the files that moved.

        A preview moving on to another record changes the path as well, and leaves the one before (#804).
        """
        if self.__model.loading:
            self.__leave_content_images()
        self.__let_go_of_archives(wait_for_readers=True)
        self.__refresh_content_images()
        # a preview moving to another file changes the path and reloads in one go; the reload need not open every
        # archive a second time
        self.__content_images_read_in_load = self.__model.loading

    def __let_go_of_archives(self, wait_for_readers: bool) -> None:
        """Close the Content Images dock's open archives, if this type has the dock (#347, #355).

        :param wait_for_readers: close every handle, each once the read on it finishes -- a path
            change, whose handles name files that moved -- rather than only the ones nobody is reading
            now, which is all a hidden dock needs and never waits.
        """
        if self.__content_images_model is None:
            return
        if wait_for_readers:
            self.__content_images_model.release_archives()
        else:
            self.__content_images_model.close_idle_archives()

    def __on_image_scan_stopped(self) -> None:
        """Show what a scan of this record has written, in a Content Images dock that is up (#323); one that is not
        reads it as it is shown."""
        dock, content_model = self.__content_images_dock, self.__content_images_model
        if dock is not None and content_model is not None and not dock.isClosed():
            content_model.refresh_scan()

    def __refresh_content_images(self) -> None:
        """Re-enumerate this resource's content images, if the dock exists and is up to show them
        (#221, #320)."""
        if self.__content_images_dock is None or self.__content_images_model is None:
            return
        if self.__content_images_dock.isClosed():
            return
        self.__list_content_images(self.__content_images_model)

    def __list_content_images(self, content_model: ContentImagesModel) -> None:
        """Enumerate this resource's content images, with the settings as they are now. What is seen of them is kept
        beside a record that may be written (#804).

        :param content_model: the images' model.
        """
        settings = shared_reference_images_settings()
        self.__content_images_kept = self.__image_scans is not None and self.__image_scans.writable
        self.__content_images_id = self.__model.document.id
        content_model.refresh(
            self.__model.path,
            settings.content_image_extensions,
            shared_excluded_files_settings().excluded_file_patterns,
            settings.working_image_size if self.__content_images_kept else None,
        )

    def __on_content_images_marks(self) -> None:
        """Hand the images' model what the record, as it has just been read, says of each by hand (#814)."""
        if self.__content_images_model is not None:
            self.__content_images_model.set_marks(read_image_marks(self.__model.document))

    def __on_content_images_writable(self) -> None:
        """List the images again when the record may be written that could not be, or the other way round; a load in
        progress is waited for."""
        content_model = self.__content_images_model
        if content_model is None or self.__image_scans is None or self.__model.loading:
            return
        writable = self.__image_scans.writable
        if writable == self.__content_images_kept:
            return
        self.__content_images_kept = writable
        if not writable:
            # at once: whatever comes before the images are listed again is not to be kept either
            content_model.close()
        self.__refresh_content_images()

    def __is_record_moving(self) -> bool:
        """Whether a move of this record is unfinished: waiting, running or paused."""
        pending = None if self.__record_moves is None else self.__record_moves.pending
        return pending is not None and not pending.stopped

    def __on_record_move_changed(self) -> None:
        """Have nothing written beside a record while a move of it is unfinished (#804): the move compares the
        original's files, and one that changed fails it."""
        if self.__model.loading:
            # another record's moves are told already, and the one shown before is to be left as it stands: its own
            # move may be under way
            self.__leave_content_images()
        if self.__content_images_model is not None:
            self.__content_images_model.set_moving(self.__is_record_moving())

    def __leave_content_images(self) -> None:
        """Let go of the pack listed, for a document being closed or a preview moving on: what is left of it to extract
        is queued as a scan nobody asked for, behind every other job (#804). Nothing when it was left already."""
        content_model = self.__content_images_model
        if content_model is None:
            return
        if self.__image_copies is not None:  # pragma: no branch -- a listed pack always has its grid
            self.__image_copies.cancel()
        record = content_model.record_left_over
        if record is not None and self.__image_scans is not None:
            self.__image_scans.scan_what_is_left(record, self.__content_images_id)
        self.__withdraw_content_images()
        content_model.close()

    def __withdraw_content_images(self) -> None:
        """Take back what this document's viewers wait for of its content images, and have what was found so far written
        (#804); what is on screen still is asked for again."""
        if self.__content_images_model is None or self.__content_images_view is None:
            return
        # the loader first: nothing released below is to be taken for a broken image
        self.__thumbnail_loader.withdraw_all()
        self.__content_images_model.withdraw_screen()
        self.__content_images_model.flush()
        self.__content_images_view.viewport().update()

    def __set_content_images_active(self, active: bool) -> None:
        """Have this document's content images read before every other document's, or after the active one's (#804).
        What waits is asked for again, since it keeps the place in line it was given.

        :param active: whether it is the active document.
        """
        if self.__content_images_model is not None:
            self.__content_images_model.set_active(active)
        self.__withdraw_content_images()

    def __on_another_is_active(self) -> None:
        """Give the first place up to another document."""
        self.__set_content_images_active(False)

    def __on_log_scope_changed(self, path: Path | None) -> None:
        """Re-scope this resource's log surface when its path changes (#52's landmine, for a log).

        A rename or a first save moves the thing this surface is the log *of*; records made from then on
        carry the new path, so the sink has to be re-attached under it or the dock goes quiet exactly
        when the document is busiest.

        The rows already shown stay: they are this resource's own history, and the resource was renamed
        rather than replaced. A document with no local path attaches nothing at all -- the save that gives
        it one is what gives it a scope to be the log of.

        :param path: the model's new path, or ``None``.
        """
        bridge = shared_log_bridge()
        if self.__log_scope is not None:
            self.__log_widget.detach_from(bridge)
            # another record loaded in its place (a preview moving on, #381) is not a rename: its history is
            # not this one's, and attaching replays its own
            if self.__model.loading:
                self.__log_widget.clear()
                # the banners' records went with it: each banner the new record shows is written again, as its own
                self.__logged_banner.forget()
        self.__log_scope = path
        if path is not None:
            self.__log_widget.attach_to(bridge, path)

    def __on_resource_log_limit_changed(self, limit: int) -> None:
        """Re-cap this resource's log surface as either configured limit changes.

        Connected to **both** signals, and reads neither payload: what applies here is
        :attr:`~rehuco_agent.settings.logs_settings.LogsSettings.effective_resource_limit`, which is the
        per-resource limit held down to the app-wide one -- so raising the app limit can raise this
        surface's cap without the per-resource number having changed at all, and no cap at all is a
        third thing neither payload could carry (#236).

        :param limit: the newly-configured limit; unused, see above.
        """
        del limit
        self.__log_widget.limit = shared_logs_settings().effective_resource_limit

    @property
    def log_widget(self) -> LogWidget:
        """This resource's own log surface (#200) -- the log of the records made about it."""
        return self.__log_widget

    def __add_hidden_inspection_dock(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        name: str,
        title: str,
        icon: str,
        content: QWidget,
        insert_mode: QtAds.CDockWidget.eInsertMode = QtAds.CDockWidget.eInsertMode.AutoScrollArea,
        min_content_height: int | None = None,
    ) -> QtAds.CDockWidget:
        """Build one inspection dock, theme its toggle from ``icon``, stack it into the Description
        View's area, and start it hidden (#111).

        :param name: the dock's object name.
        :param title: the dock's tab title.
        :param icon: the SVG resource its toggle action is themed from.
        :param content: the view widget the dock hosts.
        :param insert_mode: how ``content`` is inserted into the dock (#305) -- ``ForceNoScrollArea``
            for a view that already manages its own scrolling end-to-end, so QtAds doesn't wrap it in an
            outer scroll area that drags its header and summary along with the rows.
        :param min_content_height: a size floor a splitter drag can't cross, or ``None`` for QtAds's own
            (near-zero) default.
        :returns: the built dock, hidden.
        """
        dock = self.__make_dock(name, title, content, insert_mode, min_content_height)
        ActionIconThemeHandler(dock.toggleViewAction(), icon)
        self.__stack_hidden_beside_description_view(dock)
        return dock

    def __stack_hidden_beside_description_view(self, dock: QtAds.CDockWidget) -> None:
        """Stack ``dock`` into the Description View's area and hide it -- how every inspection dock is
        placed at construction (#111), and where a restored layout's unmentioned dock is put back
        (:meth:`restore_state`, #320).

        :param dock: the dock to place; a fresh one, or one a restored layout never named.
        """
        neighbor = self.__description_view_dock()
        area = neighbor.dockAreaWidget() if neighbor is not None else None
        if area is not None:
            self.__dock_manager.addDockWidget(QtAds.CenterDockWidgetArea, dock, area)
        else:
            # only reachable with no viewer docks at all, which this document's composition never is
            self.__dock_manager.addDockWidget(QtAds.RightDockWidgetArea, dock)
        # hidden by default: a first-run layout shows the two viewers and none of these
        self.__hide_dock(dock)
        # a just-added dock opens as the current tab, which would leave an arbitrary inspection tab
        # current; put the viewer it was stacked beside back. Done here rather than by each caller,
        # which is what every one of them used to do with its own copy of this guard
        if neighbor is not None:
            neighbor.setAsCurrentTab()

    def __make_dock(
        self,
        name: str,
        title: str,
        widget: QWidget,
        insert_mode: QtAds.CDockWidget.eInsertMode = QtAds.CDockWidget.eInsertMode.AutoScrollArea,
        min_content_height: int | None = None,
    ) -> QtAds.CDockWidget:
        dock = QtAds.CDockWidget(self.__dock_manager, title)
        dock.setObjectName(name)
        dock_features = QtAds.CDockWidget.DockWidgetFeature
        dock.setFeatures(
            dock_features.DockWidgetFocusable
            | dock_features.DockWidgetClosable
            | dock_features.DockWidgetForceCloseWithArea
            | dock_features.DockWidgetMovable
        )
        dock.setWidget(widget, insert_mode)
        if min_content_height is not None:
            # QtAds's own minimumSizeHint() ignores the content by default, so a splitter drag can
            # squeeze a dock to near nothing regardless of what the content widget's own minimum says
            # -- this mode is what makes the splitter actually honor it (measured offscreen).
            widget.setMinimumHeight(min_content_height)
            dock.setMinimumSizeHintMode(QtAds.CDockWidget.eMinimumSizeHintMode.MinimumSizeHintFromContentMinimumSize)
        dock.viewToggled.connect(lambda visible: self.__on_view_toggled(dock, visible))
        return dock

    def __on_view_toggled(self, dock: QtAds.CDockWidget, visible: bool) -> None:
        """Stash ``dock``'s splitter sizes as it hides, or restore them as it reappears -- after
        exiting a maximized sub-dock, if one stands (#341).

        The exit comes first here rather than being left to the handler's own hooks: this slot is
        connected as the dock is built, before the handler's, so it would otherwise stash the
        sizes of a layout with the sibling areas still collapsed and later restore that sliver.

        No-op while :meth:`restore_state` is actively running -- see the comment there.

        :param dock: the dock whose visibility changed.
        :param visible: the dock's new visibility.
        """
        if self.__restoring_layout:
            return
        self.__maximize_handler.restore()
        if visible:
            self.__restore_size(dock)
        else:
            self.__stash_size(dock)

    def __stash_size(self, dock: QtAds.CDockWidget) -> None:
        """Record the containing splitter's size distribution before ``dock`` hides.

        :param dock: the dock about to hide.
        """
        area = dock.dockAreaWidget()
        if area is not None:
            self.__stashed_sizes[dock.objectName()] = (  # pylint: disable=unsupported-assignment-operation
                self.__dock_manager.splitterSizes(area)
            )

    def __restore_size(self, dock: QtAds.CDockWidget) -> None:
        """Re-apply ``dock``'s stashed splitter sizes now that it is visible again.

        :param dock: the dock that just became visible.
        """
        area = dock.dockAreaWidget()
        sizes = self.__stashed_sizes.get(dock.objectName())
        if sizes and area is not None and len(sizes) == len(self.__dock_manager.splitterSizes(area)):
            self.__dock_manager.setSplitterSizes(area, sizes)
