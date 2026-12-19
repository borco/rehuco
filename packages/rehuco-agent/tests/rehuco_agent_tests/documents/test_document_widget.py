"""Tests for the per-document viewer/editor docks.

Editor/viewer live-binding itself ("both") is already covered at the `Field`/`FieldsForm` level
(``tests/rehuco_agent_tests/fields/test_text_field.py``); these tests cover what's specific to
:class:`DocumentWidget`:
that it wires two real docks from one model, exposes toggle actions for them, and stashes/restores
the closed-dock-size workaround ([[packaging-deployment#qml-regression]]).
"""

# one cohesive suite over DocumentWidget's docks/toolbar/banner/inspection surfaces; a scoped disable
# reads better than an arbitrary split (same precedent as test_rehu_document_model.py).
# pylint: disable=too-many-lines

# The RecordingSink double and the attach-the-bridge-to-one-logger fixture read the same here as in
# test_rehu_document_model.py and borco-pyside's test_log_bridge.py: asserting *where a record was placed*
# takes a sink that keeps what it was handed and a logger isolated from every other handler. Kept as a copy
# per module, the convention every settings test's own FakeSettings already follows here.
# pylint: disable=duplicate-code

import base64
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any, Final, cast

import cbor2
import PySide6QtAds as QtAds
from borco_core import Presence
from borco_core.logging import LOG_SCOPE_ATTRIBUTE, LogScope
from borco_pyside.logging import LogEntry, LogWidget
from borco_pyside.logging.log_model import MESSAGE_COLUMN
from borco_pyside.theming import themed_svg_icon
from borco_pyside.widgets import FlowLayout, MessageBanner, MessageBannerSeverity, ToolBarStretch
from PySide6.QtCore import QByteArray, QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QImage, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QToolBar,
    QToolButton,
    QTreeView,
    QWidget,
)
from pytest import fixture, mark, raises
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.app_logging import LOG_VIEW_ICON_RESOURCE, shared_log_bridge
from rehuco_agent.asking_deleter import AskingDeleter
from rehuco_agent.commands import SAVE_DOCUMENT, shared_command_registry
from rehuco_agent.documents.content_images import (
    ArchiveImageSource,
    ContentDisplayFlags,
    ContentImagesPanel,
    ContentImagesView,
    content_images_model,
)
from rehuco_agent.documents.document_fields import (
    EDITOR_IMAGES_TAB,
    EDITOR_MAIN_TAB,
    VIEWER_DESCRIPTION_TAB,
    VIEWER_MAIN_TAB,
)
from rehuco_agent.documents.document_sub_docks import (
    APPLY_DEFAULT_LAYOUT_TOOLTIP,
    CHECKSUM_DOCK_MIN_HEIGHT,
    CHECKSUM_ICON_RESOURCE,
    CONTENT_IMAGES_DOCK_MIN_HEIGHT,
    CONTENT_IMAGES_DOCK_NAME,
    CONTENT_IMAGES_DOCK_TITLE,
    CONTENT_IMAGES_ICON_RESOURCE,
    DEFAULT_LAYOUT_ICON_RESOURCE,
    FILES_DOCK_MIN_HEIGHT,
    FILES_ICON_RESOURCE,
    IMAGES_DOCK_MIN_HEIGHT,
    LOG_DOCK_MIN_HEIGHT,
    NOTES_DOCK_NAME,
    ON_DISK_ICON_RESOURCE,
    PLAYER_DOCK_NAME,
    RENDERER_TAINT_FORMAT,
    RESET_DEFAULT_LAYOUT_LABEL,
    SAVE_DEFAULT_LAYOUT_LABEL,
    SAVE_PREVIEW_ICON_RESOURCE,
    STATE_IMAGE_STRIP_VISIBLE_KEY,
    STATE_MAXIMIZED_DOCK_KEY,
    TREE_DOCK_NAME,
    DocumentSubDocks,
    type_dock_names,
)
from rehuco_agent.documents.document_widget import DocumentWidget
from rehuco_agent.documents.files_view import FilesView
from rehuco_agent.documents.name_suggestion_model import NameSuggestionModel
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel
from rehuco_agent.fields import PROVENANCE_ABANDONED_TYPE, FieldsForm, FieldsTab, StatefulWidget
from rehuco_agent.fields.image_scanner import AfterConversion, ScreenshotSet
from rehuco_agent.fields.type_field import NO_TYPE_LABEL
from rehuco_agent.fields.widgets import (
    AuthorsEditor,
    CuratingImageLightbox,
    ImageLightbox,
    ImageSelector,
    ImageStrip,
    MarkdownView,
    OverlayMode,
    PathEditor,
    PathImageSource,
    SingleChoiceRadioButtons,
    SourcesEditor,
    ThumbnailRow,
    TypeBadge,
)
from rehuco_agent.fields.widgets.image_lightbox import STRIP_TOGGLE_BUTTON_NAME
from rehuco_agent.fields.widgets.image_selector import AFTER_CONVERSION_COLUMN, CHECK_COLUMN, PREVIEW_PANE
from rehuco_agent.fields.widgets.image_strip import ThumbnailLabel
from rehuco_agent.fields.widgets.overlay_surface import viewer_mode_for
from rehuco_agent.logged_banner import Notice
from rehuco_agent.scraping.url_drop import UrlDrop
from rehuco_agent.settings.default_layout_settings import shared_default_layout_settings
from rehuco_agent.settings.deletion_settings import DeletionKind, shared_deletion_settings
from rehuco_agent.settings.excluded_files_settings import shared_excluded_files_settings
from rehuco_agent.settings.image_viewer_settings import shared_image_viewer_settings
from rehuco_agent.settings.logs_settings import shared_logs_settings
from rehuco_agent.settings.reference_images_settings import shared_reference_images_settings
from rehuco_core import (
    COLLECTION_PLUGIN,
    CURRENT_FORMAT_VERSION,
    REFERENCE_IMAGES_PLUGIN,
    TUTORIAL_PLUGIN,
    ChecksumReport,
    ContentImageEntry,
    ConversionBackups,
    LockReason,
    LockReasonKind,
    RehuDocument,
    TaskQueue,
    plan_screenshot_renumbering,
)

from rehuco_agent_tests.documents.test_rehu_document_model import converts_to
from rehuco_agent_tests.qt_waits import wait_destroyed
from rehuco_agent_tests.screenshot_pictures import decodable_screenshots

TC_PATH: Final = Path.cwd() / "fake" / "info.tc"
TARGET_PATH: Final = Path.cwd() / "fake" / "info.rehu"
SCREENSHOTS: Final = [Path("/fake/info00.jpg"), Path("/fake/info01.jpg"), Path("/fake/info02.jpg")]

CONFIRM_DELETE: Final = "rehuco_agent.documents.document_sub_docks.confirm_delete"
"""The up-front permanent-delete gate, where the widget looks it up (#313); ``test_delete_confirmation.py``
is its subject, and a test here reads what Discard Originals asked for."""

WAIT_TIMEOUT_MS: Final = 10_000
"""How long a cross-thread ``waitSignal`` gives the GUI thread to deliver, in milliseconds.

Generous for the reason ``test_main_window.WAIT_TIMEOUT_MS`` is: the wait is often the first event-loop
spin in the test, which first drains the deferred-deletion backlog every widget-heavy test above it left
behind -- seconds, this deep into the file -- so the budget has to cover that before it can honestly call
a signal missing (the CI-only timeout of the content-images enumeration wait, 2026-09-21)."""


# region fixtures
@fixture
def model() -> RehuDocumentModel:
    """A view-model seeded with a primary source, for the docks to bind to."""
    # matches fields/conftest.py's `model` fixture by design (same sample document shape); this
    # file lives outside that conftest's directory, so pytest won't pick it up, and duplicating
    # the shape here is more appropriate than an awkward cross-directory conftest import for one fixture
    # pylint: disable=duplicate-code
    return RehuDocumentModel(
        RehuDocument(
            {
                "type": "Tutorial",
                "sources": [
                    {"title": "Foo", "publisher": "Bar", "url": "https://example.com", "primary": True},
                ],
            }
        )
    )
    # pylint: enable=duplicate-code


@fixture
def widget(qtbot: QtBot, model: RehuDocumentModel) -> DocumentWidget:
    """A constructed :class:`DocumentWidget` over the sample model, registered for teardown."""
    widget = DocumentWidget(model)
    qtbot.addWidget(widget)
    return widget


@fixture(name="refimages_model")
def fixture_refimages_model() -> RehuDocumentModel:
    """A view-model over a reference pack -- the one type that adds a dock of its own (Content
    Images, #221) to the common shell (#320)."""
    return RehuDocumentModel(RehuDocument({"type": "ReferenceImages", "sources": [{"title": "Pack", "primary": True}]}))


@fixture(name="refimages_widget")
def fixture_refimages_widget(qtbot: QtBot, refimages_model: RehuDocumentModel) -> DocumentWidget:
    """A constructed :class:`DocumentWidget` over the reference pack, registered for teardown."""
    widget = DocumentWidget(refimages_model)
    qtbot.addWidget(widget)
    return widget


@fixture
def legacy_model() -> RehuDocumentModel:
    """A view-model wrapping a legacy ``.tc``-backed document, locked for conversion."""
    return RehuDocumentModel(
        RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}, TC_PATH, legacy_tc=True)
    )


@fixture
def legacy_widget(qtbot: QtBot, legacy_model: RehuDocumentModel) -> DocumentWidget:
    """A constructed :class:`DocumentWidget` over the legacy ``.tc``-backed model, registered for teardown."""
    widget = DocumentWidget(legacy_model)
    qtbot.addWidget(widget)
    return widget


@fixture
def new_model() -> RehuDocumentModel:
    """A not-yet-saved view-model: a brand-new document bound to a path that doesn't exist on disk yet
    (the directory-open-with-no-`info.rehu` flow, #147)."""
    return RehuDocumentModel.create_new(TARGET_PATH)


@fixture
def new_widget(qtbot: QtBot, new_model: RehuDocumentModel) -> DocumentWidget:
    """A constructed :class:`DocumentWidget` over the not-yet-saved model, registered for teardown."""
    widget = DocumentWidget(new_model)
    qtbot.addWidget(widget)
    return widget


@fixture
def older_model(mocker: MockerFixture) -> RehuDocumentModel:
    """A view-model wrapping a document loaded from an older-format file -- clean, hence upgradable (#89)."""
    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps(
            {"format_version": 1, "type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}
        ),
    )
    return RehuDocumentModel(RehuDocument.load(TARGET_PATH))


@fixture
def older_widget(qtbot: QtBot, older_model: RehuDocumentModel) -> DocumentWidget:
    """A constructed :class:`DocumentWidget` over the older-format model, registered for teardown."""
    widget = DocumentWidget(older_model)
    qtbot.addWidget(widget)
    return widget


def field_surfaces(widget: DocumentWidget) -> list[QWidget]:
    """Every field surface's content grid -- both viewers and all three editors, whichever docks
    happen to be hidden.

    A document opens as a **reader** (#299): only the two viewer docks are shown, and QtAds reparents a
    closed dock's content **out of** the widget's own child tree. So ``widget.findChildren`` sees the
    viewers alone, and anything looking for an editor has to go through the docks instead -- which is
    what this does, from the one place the private dock maps are reached.

    :param widget: the document widget to inspect.
    :returns: each viewer and editor dock's content widget, viewers first.
    """
    docks = {
        **widget.sub_docks._DocumentSubDocks__viewer_docks,  # type: ignore[attr-defined]  # pylint: disable=protected-access
        **widget.sub_docks._DocumentSubDocks__editor_docks,  # type: ignore[attr-defined]  # pylint: disable=protected-access
    }
    return [dock.widget() for dock in docks.values()]


def find_on_surfaces[T: QWidget](widget: DocumentWidget, kind: type[T]) -> list[T]:
    """Every ``kind`` widget on any of the document's field surfaces (:func:`field_surfaces`).

    :param widget: the document widget to inspect.
    :param kind: the widget type to collect.
    :returns: the matches, in surface order.
    """
    return [found for surface in field_surfaces(widget) for found in surface.findChildren(kind)]


def activate_screenshot(widget: DocumentWidget, path: Path) -> None:
    """Report a thumbnail activation from the document's viewer strip, as clicking one does.

    Goes through the real strip inside the widget's viewer dock -- the seam a click reaches -- rather
    than reaching into the field composition, which the widget keeps private.

    :param widget: the document widget whose viewer strip to activate from.
    :param path: the screenshot to report as activated.
    """
    strip = widget.findChild(ImageStrip)
    assert isinstance(strip, ImageStrip)
    strip.image_activated.emit(path)


def curate_screenshots(widget: DocumentWidget, paths: list[Path], mocker: MockerFixture) -> None:
    """Paint ``paths`` as the document's curated screenshot set, through its real viewer strip.

    The seam a curation edit and a scanner swap both reach, so the widget picks the set up exactly as
    it does in the app -- rather than reaching into the field composition it keeps private. Screenshots
    are made loadable here because the strip reports only what it actually painted (#161).

    :param widget: the document widget whose viewer strip to paint.
    :param paths: the curated screenshot set.
    :param mocker: pytest-mock fixture.
    """
    decodable_screenshots(mocker)
    strip = widget.findChild(ImageStrip)
    assert isinstance(strip, ImageStrip)
    strip.set_images(paths)


def loadable_lightbox_image(mocker: MockerFixture) -> None:
    """Make every path a maximized viewer opens decode as a real image, with no file on disk.

    Patched at the source's own seam (`PathImageSource.load`), which the viewer's maximized copy and
    its lazy thumbnail row both read through (#221).

    :param mocker: pytest-mock fixture.
    """
    mocker.patch.object(PathImageSource, "load", side_effect=lambda *_: QImage(320, 180, QImage.Format.Format_RGB32))


def lightbox_paths(lightbox: ImageLightbox) -> list[Path]:
    """The set a maximized viewer navigates, as the paths it was opened over.

    :param lightbox: the viewer.
    :returns: the paths, in order.
    """
    source = lightbox.source
    return [source.key(index) for index in range(len(source))]  # type: ignore[misc]


def strip_wraps(strip: ImageStrip) -> bool:
    """Whether ``strip`` is laying its thumbnails out wrapped rather than on one row (#70).

    :param strip: the document's own viewer strip.
    :returns: whether its scrolled content is in a wrapping layout.
    """
    content = strip.widget()
    assert content is not None
    return isinstance(content.layout(), FlowLayout)


# endregion


# region image viewer tests
def test_activating_a_screenshot_opens_it_maximized_over_the_document(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """A screenshot activated in the viewer strip opens a maximized viewer owned by this widget (#160).

    **Test steps:**

    * make the strip's screenshot load as a real pixmap (no file on disk)
    * report an activation through the images field, as a thumbnail click does
    * verify a viewer opened, parented to this widget, on the settings' default surface
    """
    loadable_lightbox_image(mocker)

    activate_screenshot(widget, Path("/fake/info00.jpg"))

    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    assert lightbox.parentWidget() is widget
    # the read-only viewer exactly, never the one the images editor opens (#370)
    assert type(lightbox) is ImageLightbox  # pylint: disable=unidiomatic-typecheck
    # not isVisible(): this widget is never shown in these tests, and a child of a hidden parent can
    # never be visible -- isHidden() is what says the viewer was actually revealed rather than built
    assert not lightbox.isHidden()
    assert lightbox.geometry() == widget.rect()


def test_the_maximized_viewer_opens_on_the_surface_the_settings_name(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """The user's configured surface decides what opens, not this widget (#160).

    **Test steps:**

    * set the shared image-viewer settings to full-screen
    * report an activation
    * verify the viewer that opened is a window, not an overlay
    """
    loadable_lightbox_image(mocker)
    shared_image_viewer_settings().mode = OverlayMode.FULL_SCREEN

    activate_screenshot(widget, Path("/fake/info00.jpg"))

    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    assert lightbox.isWindow()


def test_take_focus_hands_the_keyboard_to_an_open_viewer(widget: DocumentWidget, mocker: MockerFixture) -> None:
    """Becoming the current document focuses its open image viewer, so ESC reaches it (#160).

    Regression: clicking a document's tab makes it current without moving focus anywhere near it, so
    an open viewer sat there unable to receive the key that dismisses it.

    **Test steps:**

    * open a viewer, then drop the focus it took on reveal
    * call ``take_focus`` as `DocumentsDock` does when this document becomes current
    * verify the viewer is this document's focus widget again
    """
    loadable_lightbox_image(mocker)
    activate_screenshot(widget, Path("/fake/info00.jpg"))
    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    lightbox.clearFocus()
    assert widget.focusWidget() is None

    widget.take_focus()

    assert widget.focusWidget() is lightbox


def test_take_focus_is_a_no_op_without_an_open_viewer(widget: DocumentWidget) -> None:
    """A document with no viewer open leaves focus exactly where the user put it.

    **Test steps:**

    * call ``take_focus`` on a document with nothing open
    * verify it focused nothing inside the document
    """
    assert widget.focusWidget() is None

    widget.take_focus()

    assert widget.focusWidget() is None


def test_a_dismissed_viewer_is_forgotten(widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot) -> None:
    """Once dismissed, the viewer is dropped, so a later ``take_focus`` doesn't chase a dead widget.

    **Test steps:**

    * open a viewer and dismiss it with ESC
    * call ``take_focus`` and verify it neither raises nor re-focuses anything
    """
    loadable_lightbox_image(mocker)
    activate_screenshot(widget, Path("/fake/info00.jpg"))
    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    with wait_destroyed(qtbot, lightbox):
        qtbot.keyClick(lightbox, Qt.Key.Key_Escape)

    widget.take_focus()

    assert widget.findChild(ImageLightbox) is None


def test_an_older_viewers_teardown_does_not_forget_a_newer_one(
    widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A second viewer opened while the first is up survives the first's teardown as the tracked one.

    Regression: full-screen mode leaves the strip reachable behind the viewer's separate window, so a
    second screenshot can open while the first is still around -- and the first's teardown must not
    null the owner's reference to the second, or ``take_focus`` goes dead for it.

    **Test steps:**

    * open two viewers in a row, then dismiss only the first
    * drop the second's focus and call ``take_focus``
    * verify the second viewer is re-focused (still the tracked one)
    """
    loadable_lightbox_image(mocker)
    activate_screenshot(widget, Path("/fake/info00.jpg"))
    first = widget.findChild(ImageLightbox)
    assert isinstance(first, ImageLightbox)
    activate_screenshot(widget, Path("/fake/info01.png"))
    second = next(viewer for viewer in widget.findChildren(ImageLightbox) if viewer is not first)

    with wait_destroyed(qtbot, first):
        qtbot.keyClick(first, Qt.Key.Key_Escape)
    second.clearFocus()
    widget.take_focus()

    assert widget.focusWidget() is second


def test_a_rescan_after_a_form_rebuild_never_reaches_the_destroyed_image_views(
    widget: DocumentWidget, model: RehuDocumentModel, qtbot: QtBot
) -> None:
    """Regression: a form rebuild destroys the images strip and curation list it replaces, and a later
    rescan must not call into either. Their scanner connection is one of the form's external bindings
    (`Field.bind_external`), severed with the rest before the rebuild; left as a raw ``connect`` on the
    model, the next rescan raised out of the dead widget (#73).

    **Test steps:**

    * switch the document's type, rebuilding the form, and wait until the old strip and list are destroyed
    * rescan the document's images
    * verify nothing raised, and the rebuilt list took the new scanner
    """
    old_strip = widget.findChild(ImageStrip)
    assert isinstance(old_strip, ImageStrip)
    old_selector = image_selector(widget)

    with wait_destroyed(qtbot, old_strip), wait_destroyed(qtbot, old_selector):
        model.resource_type = "reference_images"
    model.rescan_images()

    assert image_selector(widget).image_scanner is model.image_scanner


def test_a_screenshot_activated_after_a_type_switch_still_opens(
    widget: DocumentWidget, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """The rebuilt form's fresh images field is wired to the owner too, not just the original one.

    Regression: a type switch rebuilds every field, so wiring the activation only at construction
    would leave thumbnails dead after the first switch (#83's rebuild).

    **Test steps:**

    * make the strip's screenshot load, then switch the document's type (rebuilding the form)
    * report an activation through the rebuilt field
    * verify a viewer still opened
    """
    loadable_lightbox_image(mocker)
    model.resource_type = "reference_images"

    activate_screenshot(widget, Path("/fake/info00.jpg"))

    assert isinstance(widget.findChild(ImageLightbox), ImageLightbox)


# endregion


# region the curating viewer the images editor opens (#370)


class ScreenshotFolder:
    """A resource's screenshots in memory -- the images editor's scanner and organizer in one, and the
    files' identities, so a rename keeps a file the file it was.

    Each file carries an id that follows it through every rename, which :meth:`stat` reports as its
    inode: what a real rename keeps, and so what the viewer's rows key a file by (`ScreenshotKey`).
    The renames come from the real `plan_screenshot_renumbering`.
    """

    def __init__(self, names: list[str], unconverted: list[str] | None = None) -> None:
        self.names = list(names)
        self.unconverted = list(unconverted or [])
        self.ids = {name: number for number, name in enumerate([*self.names, *self.unconverted])}

    def screenshots(self) -> ScreenshotSet:
        """Both row kinds (`ImageScanner`)."""
        return ScreenshotSet(
            numbered=tuple(SCREENSHOT_DIRECTORY / name for name in self.names),
            unconverted=tuple(SCREENSHOT_DIRECTORY / name for name in self.unconverted),
        )

    def after_conversion(self) -> None:
        """Nothing: this is a ``.rehu`` (`ImageScanner`)."""

    def reorder(self, ordered: list[Path]) -> dict[str, str]:
        """Renumber to ``ordered`` (`ImageOrganizer`).

        :param ordered: the screenshots in the order wanted.
        :returns: what was renamed.
        """
        return self.__renumber(ordered)

    def remove(self, path: Path, remaining: list[Path], deleter: Any = None) -> dict[str, str]:
        """Drop ``path`` and renumber the survivors (`ImageOrganizer`).

        :param path: the screenshot deleted.
        :param remaining: the survivors, in the order wanted.
        :param deleter: how ``path`` is removed.
        :returns: what was renamed.
        """
        if deleter is not None:
            deleter.delete(path)
        self.ids.pop(path.name)
        if path.name in self.unconverted:
            self.unconverted.remove(path.name)
        return self.__renumber(remaining)

    def convert(self, path: Path) -> dict[str, str]:
        """Number an un-converted image into the next free slot (`ImageOrganizer`).

        :param path: the image.
        :returns: its rename.
        """
        converted = f"{SCREENSHOT_STEM}{len(self.names):02d}{path.suffix}"
        self.unconverted.remove(path.name)
        self.names.append(converted)
        # through a local: pylint_qt reads any `obj.attr[key]` in a PySide-importing module as a signal
        ids = self.ids
        ids[converted] = ids.pop(path.name)
        return {path.name: converted}

    def stat(self, path: Path) -> SimpleNamespace:
        """The file's stat, identified by its id -- raising, like a missing file, for anything else.

        :param path: the file.
        :returns: its stat.
        :raises FileNotFoundError: when ``path`` is none of these screenshots.
        """
        if path.parent != SCREENSHOT_DIRECTORY or path.name not in self.ids:
            raise FileNotFoundError(path)
        return SimpleNamespace(st_dev=1, st_ino=self.ids[path.name], st_size=1_000, st_mtime_ns=1, st_mode=0o100644)

    def __renumber(self, ordered: list[Path]) -> dict[str, str]:
        """Apply the real rename plan for ``ordered``, carrying each file's id to its new name.

        :param ordered: the numbered screenshots, in the order wanted.
        :returns: what was renamed.
        """
        renames = plan_screenshot_renumbering(SCREENSHOT_STEM, ordered)
        self.names = [renames.get(path.name, path.name) for path in ordered]
        self.ids = {renames.get(name, name): number for name, number in self.ids.items()}
        return renames


SCREENSHOT_DIRECTORY: Final = Path("/fake/curated")
SCREENSHOT_STEM: Final = "info"


def curating_editor(
    widget: DocumentWidget, mocker: MockerFixture, folder: ScreenshotFolder, hidden: list[str] | None = None
) -> ImageSelector:
    """The document's images editor, over ``folder``, with deletes answered yes and going nowhere.

    :param widget: the document widget.
    :param mocker: pytest-mock fixture.
    :param folder: the in-memory screenshots.
    :param hidden: filenames to start curated out, if any.
    :returns: the editor.
    """
    loadable_lightbox_image(mocker)
    mocker.patch.object(Path, "stat", autospec=True, side_effect=lambda path, **_: folder.stat(path))
    mocker.patch("rehuco_agent.fields.widgets.image_selector.confirm_delete", return_value=True)
    mocker.patch(
        "rehuco_agent.fields.widgets.image_selector.configured_deleter",
        return_value=mocker.Mock(delete=mocker.Mock()),
    )
    selector = image_selector(widget)
    selector.image_scanner = folder  # type: ignore[assignment]
    selector.image_organizer = folder  # type: ignore[assignment]
    selector.set_screenshots(folder.screenshots(), hidden or [])
    return selector


def open_curating(selector: ImageSelector, widget: DocumentWidget, row: int) -> CuratingImageLightbox:
    """Ask for the viewer from the images editor, as a double-click does, and return what opened.

    :param selector: the images editor.
    :param widget: the document widget.
    :param row: the row double-clicked.
    :returns: the viewer.
    """
    selector.viewer_requested.emit(row)
    viewer = widget.sub_docks._DocumentSubDocks__image_viewer  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert isinstance(viewer, CuratingImageLightbox)
    return viewer


def viewer_names(viewer: ImageLightbox) -> list[str]:
    """The filenames a viewer over the editor's rows navigates, in order.

    :param viewer: the viewer.
    :returns: the names.
    """
    source = viewer.source
    return [source.name(index) for index in range(len(source))]


def test_the_editor_opens_the_curating_viewer_over_every_row(
    widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Hidden and not-yet-numbered screenshots are what the editor is for, so its viewer steps through
    them too, in list order.

    **Test steps:**

    * seed the editor with a visible and a hidden screenshot and an unconverted image
    * ask for the viewer on the first row
    * verify a curating viewer opened over all three, and stepping reaches the last
    """
    folder = ScreenshotFolder(["info00.jpg", "info01.jpg"], ["cover.jpg"])
    selector = curating_editor(widget, mocker, folder, ["info01.jpg"])

    viewer = open_curating(selector, widget, 0)

    assert viewer_names(viewer) == ["info00.jpg", "info01.jpg", "cover.jpg"]
    qtbot.keyClick(viewer, Qt.Key.Key_End)
    assert viewer.current_index == 2


def test_space_in_the_viewer_toggles_the_row_and_dirties_the_document(
    widget: DocumentWidget, model: RehuDocumentModel, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A request the viewer sends is the editor's edit, reported exactly as a click would be.

    **Test steps:**

    * open the curating viewer on the second of two screenshots
    * press Space
    * verify the row was curated out, the document went dirty, and the viewer stayed on the image
    """
    folder = ScreenshotFolder(["info00.jpg", "info01.jpg"])
    selector = curating_editor(widget, mocker, folder)
    viewer = open_curating(selector, widget, 1)

    qtbot.keyClick(viewer, Qt.Key.Key_Space)

    assert selector.hidden_filenames() == ["info01.jpg"]
    assert model.dirty
    assert viewer.current_index == 1


def test_a_convert_and_a_delete_through_the_viewer_re_point_it(
    widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Both rename or remove files, and the viewer follows the editor's rows afterward.

    **Test steps:**

    * open the curating viewer on an unconverted image after one numbered screenshot
    * press C and verify it was numbered, and the viewer is on it under its new name
    * press Del and verify it went, and the viewer is on the screenshot left
    """
    folder = ScreenshotFolder(["info00.jpg"], ["cover.jpg"])
    selector = curating_editor(widget, mocker, folder)
    viewer = open_curating(selector, widget, 1)

    qtbot.keyClick(viewer, Qt.Key.Key_C)

    assert viewer_names(viewer) == ["info00.jpg", "info01.jpg"]
    assert viewer.current_index == 1

    qtbot.keyClick(viewer, Qt.Key.Key_Delete)

    assert viewer_names(viewer) == ["info00.jpg"]
    assert viewer.current_index == 0


def test_ctrl_up_in_the_viewer_moves_the_row_and_keeps_the_viewer_on_it(
    widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A move swaps two files' names; the viewer stays on the image it was on, at its new position.

    **Test steps:**

    * open the curating viewer on the last of three screenshots
    * press Ctrl+Up
    * verify the editor moved the row up, and the viewer is on the same file at position one
    """
    folder = ScreenshotFolder(["info00.jpg", "info01.jpg", "info02.jpg"])
    selector = curating_editor(widget, mocker, folder)
    viewer = open_curating(selector, widget, 2)
    moved = folder.ids["info02.jpg"]

    qtbot.keyClick(viewer, Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier)

    assert selector.current_index == 1
    assert viewer.current_index == 1
    assert folder.ids["info01.jpg"] == moved
    assert viewer.source.name(1) == "info01.jpg"


def test_emptying_the_editor_through_the_viewer_closes_it(
    widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """There is nothing left to look at once the last row is deleted.

    **Test steps:**

    * open the curating viewer over a single screenshot
    * press Del and verify the viewer closed
    """
    folder = ScreenshotFolder(["info00.jpg"])
    selector = curating_editor(widget, mocker, folder)
    viewer = open_curating(selector, widget, 0)

    with qtbot.waitSignal(viewer.closed, timeout=WAIT_TIMEOUT_MS):
        qtbot.keyClick(viewer, Qt.Key.Key_Delete)


def test_a_curating_viewer_ignores_a_later_curated_set_change(widget: DocumentWidget, mocker: MockerFixture) -> None:
    """The strip's curated set says nothing about the editor's rows, so it re-points nothing here.

    **Test steps:**

    * open the curating viewer over two screenshots
    * report a different curated set, as the strip does
    * verify the viewer still browses the editor's rows
    """
    folder = ScreenshotFolder(["info00.jpg", "info01.jpg"])
    selector = curating_editor(widget, mocker, folder)
    viewer = open_curating(selector, widget, 0)

    widget.sub_docks._DocumentSubDocks__on_curated_images_changed(SCREENSHOTS)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert viewer_names(viewer) == ["info00.jpg", "info01.jpg"]


# endregion


# region DocumentWidget tests
def test_model_property_exposes_the_wrapped_model(widget: DocumentWidget, model: RehuDocumentModel) -> None:
    """The widget exposes the view-model it was constructed with by identity.

    **Test steps:**

    * build a widget over a model
    * verify ``widget.model`` is that exact model
    """
    assert widget.model is model


def test_builds_a_viewer_and_an_editor_from_the_document_field_list(widget: DocumentWidget) -> None:
    """Both docks are built from the same document field list (title/publisher/url + flags).

    **Test steps:**

    * build a widget over the sample model
    * verify the text editors (``QLineEdit``) are seeded with the model's current values (a subset,
      since the spin-box editors carry their own internal line edits)
    * verify viewer labels (``QLabel``) show the same values (a subset; the ``url`` viewer renders
      as a hyperlink, not plain text, so it's checked separately) -- distinguishing them from the
      form's own row-label widgets, which show the field names, never the values
    """
    editor_texts = {editor.text() for editor in find_on_surfaces(widget, QLineEdit)}
    assert {"Foo", "Bar", "https://example.com"} <= editor_texts

    viewer_texts = {label.text() for label in find_on_surfaces(widget, QLabel)}
    assert {"Foo", "Bar"} <= viewer_texts
    assert any(
        text.startswith('<a href="https://example.com" style="color:') and text.endswith(">https://example.com</a>")
        for text in viewer_texts
    )


def test_the_main_editor_edits_the_sources_as_cards_and_the_viewer_keeps_its_rows(widget: DocumentWidget) -> None:
    """The Main Editor has the sources editor and no Title, Publisher or URL editor of its own; the viewer keeps
    those rows, showing the primary source (#391).

    **Test steps:**

    * find the sources editor on the editor surfaces
    * verify the three values of the primary source are edited only inside it
    * verify the viewer still labels and shows the primary source's title and publisher
    """
    sources = find_on_surfaces(widget, SourcesEditor)
    assert len(sources) == 1
    edits = [
        edit for edit in find_on_surfaces(widget, QLineEdit) if edit.text() in {"Foo", "Bar", "https://example.com"}
    ]
    assert len(edits) == 3
    assert all(sources[0].isAncestorOf(edit) for edit in edits)

    viewer_labels = {label.text() for label in field_surfaces(widget)[0].findChildren(QLabel)}
    assert {"Title", "Publisher", "Url", "Foo", "Bar"} <= viewer_labels


def test_a_locked_documents_sources_editor_is_disabled(legacy_widget: DocumentWidget) -> None:
    """The sources editor sits in the Main Editor, which a locked document disables as a whole (#391).

    **Test steps:**

    * find the sources editor on a locked document's editor surfaces
    * verify there is exactly one, and it is disabled
    """
    sources = find_on_surfaces(legacy_widget, SourcesEditor)

    assert len(sources) == 1
    assert not sources[0].isEnabled()


def test_a_field_status_message_bubbles_up_through_the_widget(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """A field's transient status message (the ``authors`` viewer's hovered-link URL) is re-emitted by the
    widget for the owner above to route -- the widget never drives a status bar of its own (the
    ``.window()`` trap; it reads as its own top-level ``QMainWindow`` while embedded in a dock).

    **Test steps:**

    * seed one ``authors`` record with a URL, so its viewer renders a hoverable anchor
    * build the widget and locate that anchor's ``QLabel``
    * record the widget's ``status_message`` emissions and emit the label's ``linkHovered``
    * verify the href surfaced on the widget's own signal
    """
    model.authors = [{"name": "Alice", "url": "https://example.com/alice"}]
    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    label = next(child for child in widget.findChildren(QLabel) if 'href="https://example.com/alice"' in child.text())
    messages: list[str] = []
    widget.status_message.connect(messages.append)

    label.linkHovered.emit("https://example.com/alice")

    assert messages == ["https://example.com/alice"]


def test_a_fields_filter_link_bubbles_up_through_the_widget(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """A clicked author name's ``filter://`` link is re-emitted by the widget for the window to hand to the Root
    Catalog ([[plugins#filter-urls]]).

    **Test steps:**

    * seed one author and build the widget, then locate the label linking the name
    * record the widget's ``filter_requested`` emissions and click the link
    * verify the link surfaced on the widget's own signal
    """
    model.authors = ["Alice"]
    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    label = next(child for child in widget.findChildren(QLabel) if 'href="filter://authors?name=Alice"' in child.text())
    requested: list[str] = []
    widget.filter_requested.connect(requested.append)

    label.linkActivated.emit("filter://authors?name=Alice")

    assert requested == ["filter://authors?name=Alice"]


def test_save_action_triggers_the_models_save(
    mocker: MockerFixture, widget: DocumentWidget, model: RehuDocumentModel
) -> None:
    """The save action calls the model's ``save()`` and carries the platform save shortcut.

    **Test steps:**

    * mock ``model.save``
    * dirty the model, so the (otherwise-disabled, #41) save action can actually fire
    * verify the action's shortcut is the platform's standard "Save" key sequence
    * trigger the save action
    * verify ``save`` was called
    """
    save = mocker.patch.object(model, "save")
    model.title = "New Title"

    assert widget.save_action.shortcut() == QKeySequence(QKeySequence.StandardKey.Save)

    widget.save_action.trigger()

    save.assert_called_once_with()


def test_save_action_shows_a_critical_dialog_when_the_save_fails(
    mocker: MockerFixture, widget: DocumentWidget, model: RehuDocumentModel
) -> None:
    """A save that raises ``OSError`` (an offline mount, #146) surfaces a critical dialog instead of
    propagating a traceback.

    **Test steps:**

    * mock ``model.save`` to raise ``OSError`` and the critical dialog to answer Cancel
    * dirty the model so the save action can fire
    * trigger the save action
    * verify the critical dialog was shown
    """
    mocker.patch.object(model, "save", side_effect=OSError("offline mount"))
    critical = mocker.patch.object(QMessageBox, "critical", return_value=QMessageBox.StandardButton.Cancel)
    model.title = "New Title"

    widget.save_action.trigger()

    critical.assert_called_once()


def test_save_action_retries_the_save_when_the_failure_dialog_is_retried(
    mocker: MockerFixture, widget: DocumentWidget, model: RehuDocumentModel
) -> None:
    """Answering Retry to the failing-save dialog re-attempts the save -- the transient-offline-mount
    remedy (#146).

    **Test steps:**

    * mock ``model.save`` to raise ``OSError`` once then succeed, and the critical dialog to answer Retry
    * dirty the model so the save action can fire
    * trigger the save action
    * verify ``save`` was attempted twice
    """
    save = mocker.patch.object(model, "save", side_effect=[OSError("offline mount"), None])
    mocker.patch.object(QMessageBox, "critical", return_value=QMessageBox.StandardButton.Retry)
    model.title = "New Title"

    widget.save_action.trigger()

    assert save.call_count == 2


def test_save_action_is_scoped_to_this_widgets_own_subtree(widget: DocumentWidget) -> None:
    """The save action's shortcut is scoped per-widget, not to the shared top-level window (#41).

    A plain ``WindowShortcut`` (the default) resolves to the single real top-level window every
    open document shares -- with two documents dirty at once, Qt would see two enabled actions on
    the same key sequence in that one scope and call it ambiguous, firing neither. Scoping to this
    widget's own subtree (``WidgetWithChildrenShortcut``) means the shortcut only fires for
    whichever document actually has focus (confirmed empirically before this fix landed).

    **Test steps:**

    * verify the save action's shortcut context is ``WidgetWithChildrenShortcut``
    """
    assert widget.save_action.shortcutContext() == Qt.ShortcutContext.WidgetWithChildrenShortcut


def test_two_documents_save_actions_are_bound_and_rekeyed_independently(qtbot: QtBot, widget: DocumentWidget) -> None:
    """One Save action per open document, each tracked by the registry on its own: a keymap change
    reaches both, and closing one leaves the other bound (#343).

    **Test steps:**

    * build a second document widget
    * verify both Save actions are bound to ``document.save``
    * override its key, verify both follow
    * destroy the second widget, verify only the first is still bound
    """
    other = DocumentWidget(RehuDocumentModel(RehuDocument({"type": "Tutorial"})))
    registry = shared_command_registry()

    assert registry.bound_actions(SAVE_DOCUMENT.id) == [widget.save_action, other.save_action]

    keymap = registry.keymap
    keymap.set_keys(SAVE_DOCUMENT, [QKeySequence("Ctrl+Alt+S")])
    registry.set_keymap(keymap)
    assert widget.save_action.shortcuts() == other.save_action.shortcuts() == [QKeySequence("Ctrl+Alt+S")]

    with wait_destroyed(qtbot, other):
        other.deleteLater()

    assert registry.bound_actions(SAVE_DOCUMENT.id) == [widget.save_action]


def test_the_maximize_action_toggles_the_current_dock(widget: DocumentWidget) -> None:
    """Ctrl+Shift+M does what the current dock's tab button does: maximize it, then restore (#343).

    **Test steps:**

    * make a dock current
    * trigger the maximize action, verify that dock is maximized
    * trigger it again, verify nothing is
    """
    tracker = widget._DocumentWidget__tracker  # type: ignore[attr-defined]  # pylint: disable=protected-access
    dock = next(dock for dock in widget.findChildren(QtAds.CDockWidget) if not dock.isClosed())
    tracker.set_current_dock(dock)

    widget.maximize_action.trigger()
    assert widget.maximized_dock is dock

    widget.maximize_action.trigger()
    assert widget.maximized_dock is None


def test_the_maximize_action_does_nothing_with_no_current_dock(widget: DocumentWidget) -> None:
    """With no dock current there is nothing to maximize.

    **Test steps:**

    * clear the current dock
    * trigger the maximize action
    * verify nothing is maximized
    """
    widget._DocumentWidget__tracker.set_current_dock(None)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    widget.maximize_action.trigger()

    assert widget.maximized_dock is None
    assert widget.maximize_action.shortcuts() == [QKeySequence("Ctrl+Shift+M")]


def test_revert_action_triggers_the_models_revert(
    mocker: MockerFixture, widget: DocumentWidget, model: RehuDocumentModel
) -> None:
    """The revert action calls the model's ``revert()`` (#41).

    **Test steps:**

    * mock ``model.revert``
    * trigger the revert action (enabled unconditionally, not gated on dirty)
    * verify ``revert`` was called
    """
    revert = mocker.patch.object(model, "revert")

    widget.revert_action.trigger()

    revert.assert_called_once_with()


def test_save_starts_disabled_and_revert_starts_enabled_on_a_clean_model(widget: DocumentWidget) -> None:
    """Save starts disabled (nothing to save yet); revert starts enabled regardless (#41).

    Revert also serves picking up an out-of-band change on a *clean* document, so it isn't gated on
    dirty the way save is.

    **Test steps:**

    * build a widget over a freshly-seeded (clean) model
    * verify save reports disabled and revert reports enabled
    """
    assert widget.save_action.isEnabled() is False
    assert widget.revert_action.isEnabled() is True


def test_save_enables_and_disables_with_dirty_while_revert_stays_enabled(
    widget: DocumentWidget, model: RehuDocumentModel
) -> None:
    """Save tracks the model's dirty flag live; revert is unaffected by it either way (#41).

    **Test steps:**

    * dirty the model and verify save enables while revert stays enabled
    * clean the model (as ``save()`` would) and verify save disables again while revert still stays enabled
    """
    model.title = "New Title"
    assert widget.save_action.isEnabled() is True
    assert widget.revert_action.isEnabled() is True

    model.dirty = False
    assert widget.save_action.isEnabled() is False
    assert widget.revert_action.isEnabled() is True


def test_not_yet_saved_document_starts_with_revert_disabled(new_widget: DocumentWidget) -> None:
    """A not-yet-saved document (a brand-new one bound to a not-yet-written path) starts with Revert
    **disabled** -- there is nothing on disk to revert to, and reverting it would replace the editable
    document with an empty locked ``MISSING`` stub, discarding the edits (#147).

    Save stays enabled: a path-bound new document is dirty, so it is savable even though it is not
    revertable.

    **Test steps:**

    * build a widget over a ``create_new(path)`` model
    * verify Revert reports disabled while Save reports enabled
    """
    assert new_widget.revert_action.isEnabled() is False
    assert new_widget.save_action.isEnabled() is True


@mark.usefixtures("real_path_stat")
def test_saving_a_not_yet_saved_document_enables_revert(qtbot: QtBot, tmp_path: Path) -> None:
    """The first save creates the file on disk, so Revert becomes meaningful and re-enables (#147).

    **Test steps:**

    * build a widget over a not-yet-saved model bound to a path under ``tmp_path``
    * call ``model.save()``
    * verify Revert is now enabled (and behaves as today from here on)
    """
    new_model = RehuDocumentModel.create_new(tmp_path / "info.rehu")
    new_widget = DocumentWidget(new_model)
    qtbot.addWidget(new_widget)
    assert new_widget.revert_action.isEnabled() is False

    new_model.save()

    assert new_widget.revert_action.isEnabled() is True


def test_editors_start_disabled_on_a_locked_model(qtbot: QtBot) -> None:
    """A model locked at construction ([[data-model#schema-version]]) starts with its editor
    controls disabled, so a newer-format-version file can't be edited unsafely.

    **Test steps:**

    * build a model over a document whose ``format_version`` is newer than this build understands
    * build a widget over it
    * verify every editor ``QLineEdit`` reports disabled (cascades from the disabled editor dock content)
    """
    newer_version = CURRENT_FORMAT_VERSION + 1
    locked_model = RehuDocumentModel(
        RehuDocument(
            {
                "type": "Tutorial",
                "format_version": newer_version,
                "sources": [{"title": "Foo", "publisher": "Bar", "url": "https://example.com", "primary": True}],
            }
        )
    )
    locked_widget = DocumentWidget(locked_model)
    qtbot.addWidget(locked_widget)

    editors = find_on_surfaces(locked_widget, QLineEdit)
    assert editors
    assert all(not editor.isEnabled() for editor in editors)


def test_editors_disable_and_reenable_as_locked_changes(widget: DocumentWidget, model: RehuDocumentModel) -> None:
    """The editor controls track the model's lock reasons live, same as save tracks dirty.

    **Test steps:**

    * give the model a lock reason and verify every editor disables
    * clear the reasons again and verify every editor re-enables
    """
    model.lock_reasons = [LockReason(LockReasonKind.NEWER_FORMAT, "from a newer build")]
    editors = find_on_surfaces(widget, QLineEdit)
    assert editors
    assert all(not editor.isEnabled() for editor in editors)

    model.lock_reasons = []
    assert all(editor.isEnabled() for editor in editors)


def test_normal_document_shows_save_revert_and_hides_convert_actions(widget: DocumentWidget) -> None:
    """A widget over a normal (non-legacy) document shows Save/Revert and hides both convert actions.

    **Test steps:**

    * build a widget over the sample (non-legacy) model
    * verify save/revert are visible and both convert actions are hidden
    """
    assert widget.save_action.isVisible() is True
    assert widget.revert_action.isVisible() is True
    keep_backups = widget.sub_docks._DocumentSubDocks__convert_keep_backups_action  # type: ignore[attr-defined]  # pylint: disable=protected-access
    discard = widget.sub_docks._DocumentSubDocks__convert_discard_originals_action  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert keep_backups.isVisible() is False
    assert discard.isVisible() is False


def test_legacy_document_hides_save_revert_and_shows_convert_actions(legacy_widget: DocumentWidget) -> None:
    """A widget over a legacy ``.tc``-backed document hides Save/Revert and shows both convert actions.

    Closes a latent crash for free: Revert would otherwise re-read the ``.tc`` path as JSON and raise.

    **Test steps:**

    * build a widget over a legacy model
    * verify save/revert are hidden and both convert actions are visible
    """
    assert legacy_widget.save_action.isVisible() is False
    assert legacy_widget.revert_action.isVisible() is False
    keep_backups = legacy_widget.sub_docks._DocumentSubDocks__convert_keep_backups_action  # type: ignore[attr-defined]  # pylint: disable=protected-access
    discard = legacy_widget.sub_docks._DocumentSubDocks__convert_discard_originals_action  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert keep_backups.isVisible() is True
    assert discard.isVisible() is True


def test_convert_action_with_no_existing_target_calls_model_convert(
    mocker: MockerFixture, legacy_widget: DocumentWidget, legacy_model: RehuDocumentModel
) -> None:
    """Triggering a convert action with no existing target ``.rehu`` (the common case) converts
    straight away, with no confirmation dialog.

    **Test steps:**

    * mock ``model.convert`` (the target path genuinely doesn't exist on this machine, so no
      ``Path.exists`` mocking is needed)
    * trigger the "keep backups" convert action
    * verify ``model.convert`` was called with ``keep_backups=True, overwrite=False`` and a fresh
      `~rehuco_agent.asking_deleter.AskingDeleter` (#301)
    """
    convert = mocker.patch.object(legacy_model, "convert")
    keep_backups = legacy_widget.sub_docks._DocumentSubDocks__convert_keep_backups_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    keep_backups.trigger()

    convert.assert_called_once()
    kwargs = convert.call_args.kwargs
    assert kwargs["keep_backups"] is True
    assert kwargs["overwrite"] is False
    assert isinstance(kwargs["deleter"], AskingDeleter)


def test_convert_action_prompts_before_overwriting_and_cancels_on_no(
    mocker: MockerFixture, legacy_widget: DocumentWidget, legacy_model: RehuDocumentModel
) -> None:
    """Triggering a convert action when the target ``.rehu`` already exists prompts first; answering
    No leaves the document unconverted.

    **Test steps:**

    * mock the target path as already existing and the warning dialog to answer No
    * trigger the "discard originals" convert action
    * verify ``model.convert`` was never called
    """
    mocker.patch.object(Path, "exists", autospec=True, side_effect=lambda self: self == TARGET_PATH)
    mocker.patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.No)
    convert = mocker.patch.object(legacy_model, "convert")
    discard = legacy_widget.sub_docks._DocumentSubDocks__convert_discard_originals_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    discard.trigger()

    convert.assert_not_called()


def test_convert_action_prompts_before_overwriting_and_proceeds_on_yes(
    mocker: MockerFixture, legacy_widget: DocumentWidget, legacy_model: RehuDocumentModel
) -> None:
    """Answering Yes to the overwrite prompt proceeds with ``overwrite=True``.

    **Test steps:**

    * mock the target path as already existing and the warning dialog to answer Yes
    * trigger the "discard originals" convert action
    * verify ``model.convert`` was called with ``overwrite=True``
    """
    mocker.patch.object(Path, "exists", autospec=True, side_effect=lambda self: self == TARGET_PATH)
    mocker.patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Yes)
    convert = mocker.patch.object(legacy_model, "convert")
    discard = legacy_widget.sub_docks._DocumentSubDocks__convert_discard_originals_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    discard.trigger()

    convert.assert_called_once()
    kwargs = convert.call_args.kwargs
    assert kwargs["keep_backups"] is False
    assert kwargs["overwrite"] is True


def test_a_permanent_discard_originals_asks_first_and_cancels_on_no(
    mocker: MockerFixture, legacy_widget: DocumentWidget, legacy_model: RehuDocumentModel
) -> None:
    """With the Recycle Bin off, Discard Originals is a permanent delete and is confirmed before the
    conversion starts -- through the one gate, for the backups kind -- naming what it removes; No
    leaves the ``.tc`` untouched (#312, #313).

    **Test steps:**

    * turn the Recycle Bin off and the gate to answer No
    * trigger the "discard originals" convert action
    * verify the question was put for the backups kind, named the ``.orig`` backups, and
      ``model.convert`` was never called
    """
    shared_deletion_settings().use_recycle_bin = False
    confirm = mocker.patch(CONFIRM_DELETE, return_value=False)
    convert = mocker.patch.object(legacy_model, "convert")
    discard = legacy_widget.sub_docks._DocumentSubDocks__convert_discard_originals_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    discard.trigger()

    confirm.assert_called_once()
    _parent, kind, title, text = confirm.call_args.args
    assert kind is DeletionKind.BACKUPS
    assert title == "Discard Originals"
    assert ".orig" in text
    convert.assert_not_called()


def test_a_permanent_discard_originals_proceeds_on_yes_without_asking_again(
    mocker: MockerFixture, legacy_widget: DocumentWidget, legacy_model: RehuDocumentModel
) -> None:
    """Yes to the permanent question converts, with the asking deleter built for the same kind, so
    the answer the box may have remembered reaches it too -- nothing else about the delete is asked
    (#312, #313).

    **Test steps:**

    * turn the Recycle Bin off and the gate to answer Yes
    * trigger the "discard originals" convert action
    * verify ``model.convert`` ran with ``keep_backups=False``
    """
    shared_deletion_settings().use_recycle_bin = False
    confirm = mocker.patch(CONFIRM_DELETE, return_value=True)
    convert = mocker.patch.object(legacy_model, "convert")
    discard = legacy_widget.sub_docks._DocumentSubDocks__convert_discard_originals_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    discard.trigger()

    confirm.assert_called_once()
    convert.assert_called_once()
    assert convert.call_args.kwargs["keep_backups"] is False


def test_clear_backups_without_asking_skips_the_discard_originals_question(
    mocker: MockerFixture, legacy_widget: DocumentWidget, legacy_model: RehuDocumentModel
) -> None:
    """With **Clear backups without asking** on, even a permanent Discard Originals asks nothing --
    through the real gate, which shows no box (#312).

    **Test steps:**

    * turn the Recycle Bin off and the box on
    * trigger the "discard originals" convert action
    * verify no box was shown and ``model.convert`` ran
    """
    shared_deletion_settings().use_recycle_bin = False
    shared_deletion_settings().clear_backups_without_asking = True
    shown = mocker.patch.object(QMessageBox, "exec")
    convert = mocker.patch.object(legacy_model, "convert")
    discard = legacy_widget.sub_docks._DocumentSubDocks__convert_discard_originals_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    discard.trigger()

    shown.assert_not_called()
    convert.assert_called_once()


def test_a_bin_bound_discard_originals_asks_nothing(
    mocker: MockerFixture, legacy_widget: DocumentWidget, legacy_model: RehuDocumentModel
) -> None:
    """With the Recycle Bin on (the default), Discard Originals converts straight away -- a question
    accompanies a permanent delete only (#312).

    **Test steps:**

    * leave the Recycle Bin on
    * trigger the "discard originals" convert action
    * verify no box was shown and ``model.convert`` ran
    """
    shown = mocker.patch.object(QMessageBox, "exec")
    convert = mocker.patch.object(legacy_model, "convert")
    discard = legacy_widget.sub_docks._DocumentSubDocks__convert_discard_originals_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    discard.trigger()

    shown.assert_not_called()
    convert.assert_called_once()


def test_convert_action_shows_a_critical_dialog_on_failure(
    mocker: MockerFixture, legacy_widget: DocumentWidget, legacy_model: RehuDocumentModel
) -> None:
    """A conversion failure shows a critical dialog instead of propagating.

    **Test steps:**

    * mock ``model.convert`` to raise ``OSError``
    * mock the critical dialog
    * trigger a convert action
    * verify the critical dialog was shown
    """
    mocker.patch.object(legacy_model, "convert", side_effect=OSError("disk full"))
    critical = mocker.patch.object(QMessageBox, "critical")
    keep_backups = legacy_widget.sub_docks._DocumentSubDocks__convert_keep_backups_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    keep_backups.trigger()

    critical.assert_called_once()


def test_successful_convert_flips_the_toolbar_back_to_save_revert(
    mocker: MockerFixture, legacy_widget: DocumentWidget, legacy_model: RehuDocumentModel
) -> None:
    """A real, successful conversion flips the toolbar in place: Save/Revert reappear, the convert
    actions hide, with no new dock and no reload round-trip.

    **Test steps:**

    * mock the records' ``convert`` (the access call ``model.convert`` delegates to) to return a
      fresh, unlocked document
    * trigger a convert action for real
    * verify save/revert are visible again and both convert actions are hidden
    """
    converted = RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}, TARGET_PATH)
    converts_to(mocker, converted)
    keep_backups = legacy_widget.sub_docks._DocumentSubDocks__convert_keep_backups_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    keep_backups.trigger()

    assert legacy_model.locked is False
    assert legacy_widget.save_action.isVisible() is True
    assert legacy_widget.revert_action.isVisible() is True
    assert keep_backups.isVisible() is False
    discard = legacy_widget.sub_docks._DocumentSubDocks__convert_discard_originals_action  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert discard.isVisible() is False


def test_toggle_actions_start_checked_and_toggle_off(widget: DocumentWidget) -> None:
    """The viewer/editor toggle actions are checkable, and a document opens as a reader: the viewers
    start checked and the editors unchecked (#299).

    **Test steps:**

    * build a widget
    * verify both viewer toggles report checked and the main editor's reports unchecked
    * trigger the editor action and verify it now reports checked
    * trigger a viewer action and verify it reports unchecked
    """
    assert widget.toggle_action(VIEWER_MAIN_TAB).isChecked() is True
    assert widget.toggle_action(VIEWER_DESCRIPTION_TAB).isChecked() is True
    assert widget.toggle_action(EDITOR_MAIN_TAB).isChecked() is False

    widget.toggle_action(EDITOR_MAIN_TAB).trigger()

    assert widget.toggle_action(EDITOR_MAIN_TAB).isChecked() is True

    widget.toggle_action(VIEWER_MAIN_TAB).trigger()

    assert widget.toggle_action(VIEWER_MAIN_TAB).isChecked() is False


def test_toggle_action_raises_for_a_tab_no_dock_hosts(widget: DocumentWidget) -> None:
    """Asking for the toggle action of a tab that neither the viewer nor editor hosts raises ``KeyError``.

    **Test steps:**

    * build a widget and ask for the toggle action of an unrelated tab
    * verify it raises ``KeyError``
    """
    with raises(KeyError):
        widget.toggle_action(FieldsTab("Nonexistent", ":/nope.svg"))


def test_adding_docks_from_an_empty_grid_map_builds_nothing(widget: DocumentWidget) -> None:
    """Building docks from an empty ``{tab: grid}`` mapping adds no docks and selects no current tab.

    **Test steps:**

    * invoke the dock builder with an empty grid map
    * verify it returns an empty mapping (the ``setAsCurrentTab`` step is skipped)
    """
    docks = widget.sub_docks._DocumentSubDocks__add_docks({}, "viewer", QtAds.LeftDockWidgetArea)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert docks == {}


def test_closing_a_dock_stashes_its_splitter_sizes(widget: DocumentWidget) -> None:
    """Hiding a dock stashes its containing splitter's sizes, keyed by the dock's object name.

    Exercises the closed-dock-size workaround's stash half ([[packaging-deployment#qml-regression]]):
    reads back the private stash via its name-mangled attribute, the same style already used for
    ``Application`` stand-ins in ``tests/test_app.py``, since :class:`DocumentWidget` deliberately
    doesn't expose its docks (only the toggle actions).

    **Test steps:**

    * build a widget and trigger the editor toggle action on -- a document opens as a reader, so its
      editor dock starts hidden (#299) and has to be shown before hiding it means anything
    * trigger it off again (hides the dock, firing ``viewToggled(False)``)
    * verify the stash gained an entry keyed ``"editor:Main Editor"``
    """
    widget.toggle_action(EDITOR_MAIN_TAB).trigger()
    widget.toggle_action(EDITOR_MAIN_TAB).trigger()

    stashed = widget.sub_docks._DocumentSubDocks__stashed_sizes  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert "editor:Main Editor" in stashed


def test_reopening_a_toggled_dock_restores_its_splitter_sizes(widget: DocumentWidget) -> None:
    """Showing a dock again re-applies its stashed splitter sizes.

    Exercises the closed-dock-size workaround's restore half ([[packaging-deployment#qml-regression]]).

    **Test steps:**

    * show the editor dock (it starts hidden, #299), hide it again (stashes its sizes), then show it
      once more (``viewToggled(True)``)
    * verify the toggle action reports checked again and the stash still holds the entry it restored from
    """
    widget.toggle_action(EDITOR_MAIN_TAB).trigger()
    widget.toggle_action(EDITOR_MAIN_TAB).trigger()
    widget.toggle_action(EDITOR_MAIN_TAB).trigger()

    assert widget.toggle_action(EDITOR_MAIN_TAB).isChecked() is True
    stashed = widget.sub_docks._DocumentSubDocks__stashed_sizes  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert "editor:Main Editor" in stashed


def test_stash_size_is_a_noop_for_a_dock_with_no_area(mocker: MockerFixture, widget: DocumentWidget) -> None:
    """Stashing a dock that currently has no containing area (e.g. already removed) does nothing.

    Calls the private stash helper directly with a stand-in dock, since a real ``CDockWidget``
    added via the normal flow always has an area -- this null case can't be reached through the
    public API.

    **Test steps:**

    * call the private stash helper with a stand-in dock reporting no area
    * verify the stash gained no entry for it
    """
    fake_dock = mocker.MagicMock()
    fake_dock.dockAreaWidget.return_value = None
    fake_dock.objectName.return_value = "orphaned"

    widget.sub_docks._DocumentSubDocks__stash_size(fake_dock)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    stashed = widget.sub_docks._DocumentSubDocks__stashed_sizes  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert "orphaned" not in stashed


def test_restore_size_is_a_noop_for_a_dock_with_no_area(mocker: MockerFixture, widget: DocumentWidget) -> None:
    """Restoring a dock that currently has no containing area does nothing, even with a stashed entry.

    **Test steps:**

    * seed a stashed entry, then call the private restore helper with a stand-in dock reporting
      no area
    * verify ``setSplitterSizes`` was never called
    """
    stashed = widget.sub_docks._DocumentSubDocks__stashed_sizes  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    stashed["orphaned"] = [100, 200]
    fake_dock = mocker.MagicMock()
    fake_dock.dockAreaWidget.return_value = None
    fake_dock.objectName.return_value = "orphaned"
    dock_manager = widget._DocumentWidget__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    set_sizes = mocker.patch.object(dock_manager, "setSplitterSizes")

    widget.sub_docks._DocumentSubDocks__restore_size(fake_dock)  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    set_sizes.assert_not_called()


def layout_dock_entries(layout: object) -> Iterator[dict[str, Any]]:
    """Every dock entry of a stored layout tree (`~borco_pyside.qtads.QtAdsLayout`), wherever it sits.

    :param layout: the stored tree, or any node of it.
    :returns: the entries, in tree order.
    """
    if isinstance(layout, list):
        for item in layout:
            yield from layout_dock_entries(item)
        return
    if not isinstance(layout, dict):
        return
    if "name" in layout:
        yield layout
        return
    for key in ("main", "floating", "root", "pinned", "docks", "unplaced", "area", "children"):
        yield from layout_dock_entries(layout.get(key))


def saved_dock_entries(state: bytes) -> dict[str, dict[str, Any]]:
    """The dock entries of a document's saved state, by dock name.

    :param state: what ``save_state`` or ``save_layout_state`` returned.
    :returns: each dock's entry.
    """
    return {entry["name"]: entry for entry in layout_dock_entries(cbor2.loads(state)["dock_manager"])}


def entry_widget_state(entry: dict[str, Any]) -> dict[str, bytes]:
    """The persisting widgets' state a dock entry carries (#102).

    :param entry: one dock entry.
    :returns: each `StatefulWidget`'s saved bytes by object name; nothing if the entry carries none.
    """
    if "state" not in entry:
        return {}
    return cbor2.loads(base64.b64decode(entry["state"]))


def docks_carrying(state: bytes, object_name: str) -> list[str]:
    """The docks whose saved entry carries a widget's state.

    :param state: what ``save_state`` returned.
    :param object_name: the `StatefulWidget`'s object name.
    :returns: the dock names, in tree order.
    """
    return [name for name, entry in saved_dock_entries(state).items() if object_name in entry_widget_state(entry)]


def dock_holding(widget: DocumentWidget, inner: QWidget) -> str:
    """The name of the dock whose content holds ``inner``.

    :param widget: the document widget to inspect.
    :param inner: a widget inside one of its docks.
    :returns: that dock's object name.
    """
    manager = widget._DocumentWidget__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    names = [
        name
        for name, dock in manager.dockWidgetsMap().items()
        if dock.widget() is inner or dock.widget().isAncestorOf(inner)
    ]
    assert len(names) == 1
    return names[0]


def with_dock_state(state: bytes, dock_name: str, dock_state: bytes) -> bytes:
    """A saved state with one dock's entry carrying ``dock_state`` instead of what it carried.

    :param state: what ``save_state`` returned.
    :param dock_name: the dock whose entry to change.
    :param dock_state: the raw bytes the entry should carry.
    :returns: the changed state.
    """
    values = cbor2.loads(state)
    for entry in layout_dock_entries(values["dock_manager"]):
        if entry["name"] == dock_name:
            entry["state"] = base64.b64encode(dock_state).decode("ascii")
    return cbor2.dumps(values)


def test_save_state_round_trips_the_layout_current_dock_stash_and_image_strip(
    qtbot: QtBot, widget: DocumentWidget, model: RehuDocumentModel
) -> None:
    """Everything the sub-dock state holds comes back on a fresh widget (#102): which docks are open, the
    dock that was current, the stashed sizes and the image-strip choice.

    **Test steps:**

    * open the Main Editor and On Disk, make the editor current, stash a size and show the image strip
    * save the state and restore it into a fresh widget over the same model
    * verify the same docks are open, the editor is current, and the stash and strip choice carried over
    * verify saving the fresh widget gives back every dock open or closed as it was saved
    """
    widget.toggle_action(EDITOR_MAIN_TAB).trigger()
    on_disk_dock(widget).toggleView(True)
    manager = widget._DocumentWidget__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    widget._DocumentWidget__tracker.set_current_dock(manager.findDockWidget("editor:Main Editor"))  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    stashed = widget.sub_docks._DocumentSubDocks__stashed_sizes  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    stashed["editor:Images"] = [120, 80]
    widget.sub_docks._DocumentSubDocks__image_strip_visible = True  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    state = widget.save_state()

    fresh = DocumentWidget(model)
    qtbot.addWidget(fresh)
    assert fresh.restore_state(state) is True

    assert open_field_tabs(fresh) == open_field_tabs(widget)
    assert on_disk_dock(fresh).toggleViewAction().isChecked() is True
    tracker = fresh._DocumentWidget__tracker  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert tracker.current_dock.objectName() == "editor:Main Editor"
    fresh_stashed = fresh.sub_docks._DocumentSubDocks__stashed_sizes  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert fresh_stashed["editor:Images"] == [120, 80]
    assert fresh.sub_docks._DocumentSubDocks__image_strip_visible is True  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    fresh_entries = saved_dock_entries(fresh.save_state())
    assert {name: entry["closed"] for name, entry in fresh_entries.items()} == {
        name: entry["closed"] for name, entry in saved_dock_entries(state).items()
    }


def test_save_state_round_trips_through_restore_state(widget: DocumentWidget) -> None:
    """A dock layout saved via ``save_state`` restores cleanly through ``restore_state``.

    **Test steps:**

    * show the editor dock (it starts hidden, #299) and hide it again, so its stash and dock-manager
      state both reflect a change
    * save the widget's state, then restore it into a fresh widget over the same model
    * verify the restore reports success and the stash carried over
    """
    widget.toggle_action(EDITOR_MAIN_TAB).trigger()
    widget.toggle_action(EDITOR_MAIN_TAB).trigger()

    state = widget.save_state()

    assert widget.restore_state(state) is True
    stashed = widget.sub_docks._DocumentSubDocks__stashed_sizes  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert "editor:Main Editor" in stashed


def test_restore_state_reselects_the_dock_that_was_current(widget: DocumentWidget) -> None:
    """The dock (viewer/editor) that was current is re-selected on restore, even when split.

    QtAds' own ``restoreState`` recovers only the current tab within each area, not which of the two
    split areas held focus -- so this covers the extra state ``QtAdsFocusTracker.save_state`` adds
    for that (the reported bug: a split editor/viewer always came back with the viewer current).

    **Test steps:**

    * make the editor the current dock, and save the state
    * move current away to the viewer, then restore the saved state
    * verify the editor is the current dock again, not the viewer it had moved to
    """
    manager = widget._DocumentWidget__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    tracker = widget._DocumentWidget__tracker  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    tracker.set_current_dock(manager.findDockWidget("editor:Main Editor"))
    state = widget.save_state()
    tracker.set_current_dock(manager.findDockWidget("viewer:Description View"))
    assert tracker.current_dock.objectName() == "viewer:Description View"

    assert widget.restore_state(state) is True

    assert tracker.current_dock.objectName() == "editor:Main Editor"


def test_restore_state_tolerates_a_non_bytes_current_dock_entry(widget: DocumentWidget) -> None:
    """A dict payload whose ``current_dock`` entry isn't bytes is ignored, not fed to the tracker.

    **Test steps:**

    * save the widget's real state, then replace its ``current_dock`` entry with a non-bytes value
    * call ``restore_state`` with that payload
    * verify it still reports success (the malformed current-dock entry was skipped)
    """
    payload = cbor2.loads(widget.save_state())
    payload["current_dock"] = 123

    assert widget.restore_state(cbor2.dumps(payload)) is True


def test_restore_state_rejects_malformed_bytes_and_keeps_the_layout(widget: DocumentWidget) -> None:
    """Malformed (non-cbor2) bytes are rejected rather than raising, and the layout stands.

    **Test steps:**

    * open On Disk, then call ``restore_state`` with bytes that aren't valid cbor2
    * verify it reports failure and On Disk is still open
    """
    on_disk_dock(widget).toggleView(True)

    assert widget.restore_state(b"not cbor2") is False
    assert on_disk_dock(widget).toggleViewAction().isChecked() is True


def test_restore_state_rejects_a_non_dict_payload_and_keeps_the_layout(widget: DocumentWidget) -> None:
    """A validly-encoded but wrongly-shaped payload (not a dict) is rejected rather than raising, and the
    layout stands.

    **Test steps:**

    * open On Disk, then call ``restore_state`` with cbor2-encoded bytes that decode to a list
    * verify it reports failure and On Disk is still open
    """
    on_disk_dock(widget).toggleView(True)

    assert widget.restore_state(cbor2.dumps([1, 2, 3])) is False
    assert on_disk_dock(widget).toggleViewAction().isChecked() is True


@mark.parametrize(
    "dock_manager",
    [b"an opaque QtAds blob from before #102", {"format": 0, "main": {}}, [1, 2, 3], None],
    ids=["old-blob", "other-format", "list", "missing"],
)
def test_restore_state_rejects_a_dock_manager_value_that_is_not_a_layout(
    widget: DocumentWidget, dock_manager: object
) -> None:
    """A dict payload whose ``dock_manager`` value is not a layout tree is rejected, and the layout stands --
    an old QtAds blob among them, which is what every state saved before #102 holds (#102).

    **Test steps:**

    * save the widget's state, then replace its ``dock_manager`` value (or drop it)
    * open the Main Editor, then call ``restore_state`` with that payload
    * verify it reports failure, both viewers are still shown and the Main Editor still open
    """
    payload = cbor2.loads(widget.save_state())
    if dock_manager is None:
        del payload["dock_manager"]
    else:
        payload["dock_manager"] = dock_manager
    widget.toggle_action(EDITOR_MAIN_TAB).trigger()

    assert widget.restore_state(cbor2.dumps(payload)) is False
    assert widget.toggle_action(VIEWER_MAIN_TAB).isChecked() is True
    assert widget.toggle_action(VIEWER_DESCRIPTION_TAB).isChecked() is True
    assert widget.toggle_action(EDITOR_MAIN_TAB).isChecked() is True


def test_restore_state_tolerates_a_payload_without_stashed_sizes(widget: DocumentWidget) -> None:
    """A dict payload missing the stashed-sizes entry still restores the dock manager's own state.

    **Test steps:**

    * save the widget's real state, then strip its ``stashed_sizes`` entry
    * call ``restore_state`` with that payload
    * verify it still reports success and leaves the (empty) stash untouched
    """
    payload = cbor2.loads(widget.save_state())
    del payload["stashed_sizes"]

    assert widget.restore_state(cbor2.dumps(payload)) is True
    stashed = widget.sub_docks._DocumentSubDocks__stashed_sizes  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    assert not stashed


# endregion


# region inspection docks (#111)
def save_preview_dock(widget: DocumentWidget) -> QtAds.CDockWidget:
    """Return the widget's private Save Preview dock.

    :param widget: the document widget to inspect.
    :returns: the Save Preview `CDockWidget`.
    """
    return widget.sub_docks._DocumentSubDocks__save_preview_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access


def on_disk_dock(widget: DocumentWidget) -> QtAds.CDockWidget:
    """Return the widget's private On Disk dock.

    :param widget: the document widget to inspect.
    :returns: the On Disk `CDockWidget`.
    """
    return widget.sub_docks._DocumentSubDocks__on_disk_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_the_viewer_is_two_docks_split_across_the_two_areas(widget: DocumentWidget) -> None:
    """The viewer is Main View and Description View, in different dock areas (#299).

    Main View joins the editors' left area and Description View holds the right one, where the single
    ``Viewer`` dock sat before the split -- which is what puts the two tall, scrolling halves of the old
    surface side by side instead of stacked on one page.

    **Test steps:**

    * build a widget over the sample model
    * verify the viewer docks are exactly the two new tabs, under their ``viewer:`` object names
    * verify Main View shares the main editor's area and Description View does not
    """
    docks = widget.sub_docks._DocumentSubDocks__viewer_docks  # type: ignore[attr-defined]  # pylint: disable=protected-access
    editors = widget.sub_docks._DocumentSubDocks__editor_docks  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert list(docks) == [VIEWER_MAIN_TAB, VIEWER_DESCRIPTION_TAB]
    assert docks[VIEWER_MAIN_TAB].objectName() == "viewer:Main View"
    assert docks[VIEWER_DESCRIPTION_TAB].objectName() == "viewer:Description View"

    editor_area = editors[EDITOR_MAIN_TAB].dockAreaWidget()
    assert docks[VIEWER_MAIN_TAB].dockAreaWidget() is editor_area
    assert docks[VIEWER_DESCRIPTION_TAB].dockAreaWidget() is not editor_area


def test_a_document_opens_as_a_reader_with_every_editor_hidden(widget: DocumentWidget) -> None:
    """Only the two viewers are shown at open; all three editor docks start hidden (#299).

    **Test steps:**

    * build a widget over the sample model
    * verify both viewer toggles report checked and every editor toggle reports unchecked
    """
    viewers = widget.sub_docks._DocumentSubDocks__viewer_docks  # type: ignore[attr-defined]  # pylint: disable=protected-access
    editors = widget.sub_docks._DocumentSubDocks__editor_docks  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert all(dock.toggleViewAction().isChecked() for dock in viewers.values())
    assert not any(dock.toggleViewAction().isChecked() for dock in editors.values())


def open_field_tabs(widget: DocumentWidget) -> list[FieldsTab]:
    """The viewer and editor tabs whose docks are open, viewers first.

    :param widget: the document widget to inspect.
    :returns: the tabs whose toggle reports checked.
    """
    docks = {
        **widget.sub_docks._DocumentSubDocks__viewer_docks,  # type: ignore[attr-defined]  # pylint: disable=protected-access
        **widget.sub_docks._DocumentSubDocks__editor_docks,  # type: ignore[attr-defined]  # pylint: disable=protected-access
    }
    return [tab for tab, dock in docks.items() if dock.toggleViewAction().isChecked()]


def test_a_type_less_document_opens_on_the_main_editor_alone(new_widget: DocumentWidget) -> None:
    """A brand-new, type-less document is a resource about to be filled in, so it opens on the Main
    Editor alone rather than as a reader (#354) -- every other dock hidden, still one toggle away.

    **Test steps:**

    * build a widget over a ``create_new`` model
    * verify the Main Editor is the only open viewer or editor, and it is its area's current tab
    * verify the inspection docks stay hidden and Main View can still be toggled back on
    """
    main_editor = new_widget.sub_docks._DocumentSubDocks__editor_docks[EDITOR_MAIN_TAB]  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert open_field_tabs(new_widget) == [EDITOR_MAIN_TAB]
    assert main_editor.isCurrentTab()  # pylint: disable=no-member
    assert on_disk_dock(new_widget).toggleViewAction().isChecked() is False

    new_widget.toggle_action(VIEWER_MAIN_TAB).trigger()

    assert open_field_tabs(new_widget) == [VIEWER_MAIN_TAB, EDITOR_MAIN_TAB]


def test_the_images_editor_dock_has_a_minimum_height_a_splitter_drag_cant_cross(widget: DocumentWidget) -> None:
    """A squeezed Images editor dock still reads, rather than shrinking to a sliver -- unlike the other
    editor/viewer tabs, which keep QtAds's own (near-zero) default.

    **Test steps:**

    * verify the Images tab's own minimum size hint reports the configured floor
    * verify a sibling tab (Main Editor) keeps no floor of its own
    """
    editors = widget.sub_docks._DocumentSubDocks__editor_docks  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert editors[EDITOR_IMAGES_TAB].minimumSizeHint().height() == IMAGES_DOCK_MIN_HEIGHT
    assert editors[EDITOR_MAIN_TAB].minimumSizeHint().height() != IMAGES_DOCK_MIN_HEIGHT


def test_inspection_docks_exist_and_start_hidden(widget: DocumentWidget) -> None:
    """Both inspection docks (Save Preview, On Disk) are built, but hidden by default -- a first-run
    layout shows every other dock but these (#111).

    **Test steps:**

    * build a widget over the sample model
    * verify both docks' toggle actions report unchecked (hidden)
    """
    assert save_preview_dock(widget).toggleViewAction().isChecked() is False
    assert on_disk_dock(widget).toggleViewAction().isChecked() is False


def test_inspection_dock_toggles_carry_their_own_icons(widget: DocumentWidget) -> None:
    """Each inspection dock's toggle action is themed from its own SVG, like every other dock toggle (#111).

    **Test steps:**

    * for each dock, compare its toggle action's icon against the shared themed icon for that SVG
    * verify they are the very same icon, and that the two docks' icons differ from each other
    """
    icons = {}
    for dock, resource in (
        (save_preview_dock(widget), SAVE_PREVIEW_ICON_RESOURCE),
        (on_disk_dock(widget), ON_DISK_ICON_RESOURCE),
    ):
        icon = dock.toggleViewAction().icon()
        assert icon.cacheKey() == themed_svg_icon(resource).cacheKey()
        icons[resource] = icon.cacheKey()

    assert len(set(icons.values())) == 2, "each dock must be themed from its own SVG, not a shared one"


def test_inspection_dock_toggles_are_on_the_toolbar(widget: DocumentWidget) -> None:
    """Both inspection docks' toggle actions sit on the View toolbar alongside the viewer/editor toggles (#111).

    **Test steps:**

    * gather every action across the widget's toolbars
    * verify both docks' toggle actions are among them
    """
    actions = {action for toolbar in widget.findChildren(QToolBar) for action in toolbar.actions()}
    assert save_preview_dock(widget).toggleViewAction() in actions
    assert on_disk_dock(widget).toggleViewAction() in actions


def test_building_the_inspection_docks_leaves_the_main_viewer_current(widget: DocumentWidget) -> None:
    """Adding the inspection docks doesn't disturb which viewer tab is current (#111).

    They stack into the Description View's right-hand area (#299), so that is the one a just-added
    inspection tab could steal current from -- and Main View, over in the editors' area, stays current
    there regardless.

    **Test steps:**

    * build a widget over the sample model (every inspection dock added, then hidden)
    * verify both viewer docks are the current tab in their own areas, not an inspection dock
    """
    docks = widget.sub_docks._DocumentSubDocks__viewer_docks  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert docks[VIEWER_DESCRIPTION_TAB].isCurrentTab() is True
    assert docks[VIEWER_MAIN_TAB].isCurrentTab() is True


def test_a_layout_that_never_names_the_inspection_docks_puts_them_back_hidden(widget: DocumentWidget) -> None:
    """A layout that knows nothing of the inspection docks -- one saved before they existed -- restores,
    and puts each of them back hidden beside the Description View, where construction stacks them
    (#111, #102), rather than in some invented state.

    **Test steps:**

    * save the widget's state with both inspection docks open, then drop their entries from the layout
    * restore it
    * verify it restored, both are hidden, and each sits in the Description View's area
    """
    save_preview_dock(widget).toggleView(True)
    on_disk_dock(widget).toggleView(True)
    payload = cbor2.loads(widget.save_state())
    dropped = {save_preview_dock(widget).objectName(), on_disk_dock(widget).objectName()}
    for entry in layout_dock_entries(payload["dock_manager"]):
        if entry["name"] in dropped:
            entry["name"] = "no such dock"

    assert widget.restore_state(cbor2.dumps(payload)) is True

    description = widget.sub_docks._DocumentSubDocks__viewer_docks[VIEWER_DESCRIPTION_TAB]  # type: ignore[attr-defined]  # pylint: disable=protected-access
    for dock in (save_preview_dock(widget), on_disk_dock(widget)):
        assert dock.toggleViewAction().isChecked() is False
        assert dock.dockAreaWidget() is description.dockAreaWidget()  # pylint: disable=no-member


def test_inspection_docks_open_their_own_area_when_there_are_no_viewer_docks(
    qtbot: QtBot, mocker: MockerFixture, model: RehuDocumentModel
) -> None:
    """With no viewer docks to stack into, the inspection docks fall back to opening a fresh right-side
    area rather than centering on a viewer tab, and are still built and hidden (#111).

    The document form always emits viewer tabs in practice, so this exercises the defensive fallback by
    forcing an empty viewer set.

    **Test steps:**

    * build a widget whose viewer form is empty (``make_viewer`` patched to yield no tabs)
    * verify no viewer docks exist, yet both inspection docks were still built and start hidden
    """
    mocker.patch.object(FieldsForm, "make_viewer", return_value={})
    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    assert widget.sub_docks._DocumentSubDocks__viewer_docks == {}  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert save_preview_dock(widget).toggleViewAction().isChecked() is False
    assert on_disk_dock(widget).toggleViewAction().isChecked() is False


# endregion


# region inline notice banner (#94)
def banner(widget: DocumentWidget) -> MessageBanner:
    """Return the widget's private inline notice strip.

    :param widget: the document widget to inspect.
    :returns: the widget's `MessageBanner`.
    """
    return widget._DocumentWidget__banner  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_a_clean_document_shows_no_banner_rows(widget: DocumentWidget) -> None:
    """An unlocked document's banner starts with no rows.

    **Test steps:**

    * build a widget over the clean sample model
    * verify the banner shows no message labels
    """
    assert not banner(widget).rows


def test_a_newer_format_reason_shows_its_message(widget: DocumentWidget, model: RehuDocumentModel) -> None:
    """A ``newer_format`` lock reason renders its message -- there is nothing to do about it directly
    (no remedy action exists at all, on the toolbar or otherwise).

    **Test steps:**

    * give the model a ``newer_format`` lock reason
    * verify its message shows
    """
    model.lock_reasons = [LockReason(LockReasonKind.NEWER_FORMAT, "from a newer build")]

    texts = {row.text for row in banner(widget).rows}
    assert "from a newer build" in texts


def test_an_invalid_field_reason_shows_its_message(widget: DocumentWidget, model: RehuDocumentModel) -> None:
    """An ``invalid_field`` lock reason renders its message -- Revert (its remedy) is already on this
    widget's own toolbar.

    **Test steps:**

    * give the model an ``invalid_field`` lock reason
    * verify its message shows
    """
    model.lock_reasons = [LockReason(LockReasonKind.INVALID_FIELD, "invalid authors")]

    texts = {row.text for row in banner(widget).rows}
    assert "invalid authors" in texts


def test_a_legacy_tc_reason_shows_its_message(legacy_widget: DocumentWidget) -> None:
    """A ``legacy_tc`` lock reason renders its message -- the convert actions (its remedy) are already
    on this widget's own toolbar, shown exactly while ``legacy_tc``.

    **Test steps:**

    * build a widget over a legacy ``.tc``-backed model
    * verify the banner shows its message
    """
    texts = {row.text for row in banner(legacy_widget).rows}
    assert any("legacy .tc" in text for text in texts)


def test_the_banner_rebuilds_as_lock_reasons_change(widget: DocumentWidget, model: RehuDocumentModel) -> None:
    """The banner tracks the model's lock reasons live, same as the editor docks.

    **Test steps:**

    * give the model a lock reason and verify the banner shows its message
    * clear the reasons and verify the banner shows nothing again
    """
    model.lock_reasons = [LockReason(LockReasonKind.MISSING, "file not found: /fake/info.rehu")]
    assert "file not found: /fake/info.rehu" in {row.text for row in banner(widget).rows}

    model.lock_reasons = []

    assert not banner(widget).rows


def converted_backups() -> ConversionBackups:
    """An inventory reporting retained conversion backups over the sample resource (#193).

    :returns: the inventory.
    """
    directory = Path("/fake")
    return ConversionBackups(
        rehu_path=directory / "info.rehu",
        backups=(directory / "info.tc.orig",),
        total_bytes=14_000_000,
        dropped_screenshots=0,
        converted="2023-11-14T22:13:20Z",
    )


def test_retained_conversion_backups_show_a_banner_row_and_the_discard_action(
    qtbot: QtBot, mocker: MockerFixture, model: RehuDocumentModel
) -> None:
    """The remedy sits on this widget's own toolbar and the strip only says what is true, the same
    message-only discipline every other row here follows (#193).

    **Test steps:**

    * build a widget over a resource whose inventory reports retained backups
    * verify the strip says so and the discard action is offered
    """
    mocker.patch(
        "rehuco_agent.documents.conversion_backup_actions.conversion_backups",
        return_value=converted_backups(),
    )
    model.path = Path("/fake/info.rehu")

    built = DocumentWidget(model)
    qtbot.addWidget(built)

    texts = {row.text for row in banner(built).rows}
    assert any("still has backups" in text for text in texts)
    assert built.conversion_backup_actions.discard_action.isVisible()


def test_a_resource_without_backups_shows_neither_the_row_nor_the_action(widget: DocumentWidget) -> None:
    """A document that was never converted says nothing and offers nothing -- rather than a control
    that would refuse.

    **Test steps:**

    * build a widget over the clean sample model
    * verify the strip is empty and the action is not offered
    """
    assert not banner(widget).rows
    assert not widget.conversion_backup_actions.discard_action.isVisible()


def test_a_successful_convert_clears_the_banner(
    mocker: MockerFixture, legacy_widget: DocumentWidget, legacy_model: RehuDocumentModel
) -> None:
    """A real, successful conversion clears the banner along with the lock (mirrors the toolbar flip).

    **Test steps:**

    * mock the access's convert call (the records' ``convert``) to return a fresh, unlocked document
    * trigger the toolbar's keep-backups convert action for real
    * verify the model unlocked and the banner shows no rows
    """
    converted = RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}, TARGET_PATH)
    converts_to(mocker, converted)
    keep_backups = legacy_widget.sub_docks._DocumentSubDocks__convert_keep_backups_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    keep_backups.trigger()

    assert legacy_model.locked is False
    assert not banner(legacy_widget).rows


def test_a_failed_rename_shows_an_error_banner_row(widget: DocumentWidget, model: RehuDocumentModel) -> None:
    """A rename failure reports through the same strip, as an ``error`` row -- the document is
    untouched, so there is nothing to raise a modal for (#162).

    **Test steps:**

    * set the model's ``rename_error``
    * verify the banner shows that message, on a row marked ``error``
    """
    model.rename_error = 'Could not rename "old" to "new": Permission denied.'

    strip = banner(widget)
    assert 'Could not rename "old" to "new": Permission denied.' in {row.text for row in strip.rows}
    assert "error" in {row.property("severity") for row in strip.findChildren(QWidget)}


def test_the_banner_drops_the_rename_row_once_the_error_clears(
    widget: DocumentWidget, model: RehuDocumentModel
) -> None:
    """A retry that succeeds clears ``rename_error``, and the row goes with it (#162).

    **Test steps:**

    * set ``rename_error``, then clear it
    * verify the banner is empty again
    """
    model.rename_error = 'Could not rename "old" to "new": Permission denied.'
    assert banner(widget).rows

    model.rename_error = ""

    assert not banner(widget).rows


# endregion


# region upgrade offer (#89)
def test_a_clean_older_document_shows_the_upgrade_action_and_its_banner_message(
    older_widget: DocumentWidget,
) -> None:
    """A clean, older-format document shows its upgrade toolbar button, visible exactly like the
    convert actions are during ``legacy_tc`` -- plus a message-only banner row explaining it, the same
    shape every lock reason already uses (a toolbar remedy, plus an explanatory row).

    **Test steps:**

    * build a widget over the older-format fixture
    * verify the upgrade action reports visible and the banner shows its message
    """
    assert older_widget.upgrade_action.isVisible() is True
    texts = {row.text for row in banner(older_widget).rows}
    assert any("older format" in text for text in texts)


def test_a_clean_older_document_hides_save_in_favor_of_upgrade(older_widget: DocumentWidget) -> None:
    """Save hides while the upgrade offer stands -- the meaningful write action on a clean,
    older-format document is Upgrade, not a no-op Save, the same swap ``legacy_tc`` already makes for
    Save/Revert vs. the convert actions. Revert stays visible regardless: re-reading a clean file from
    disk is still useful no matter its format version.

    **Test steps:**

    * build a widget over the older-format fixture
    * verify Save reports hidden and Revert stays visible
    """
    assert older_widget.save_action.isVisible() is False
    assert older_widget.revert_action.isVisible() is True


def test_a_current_format_document_hides_the_upgrade_action_and_shows_no_banner_row(
    widget: DocumentWidget,
) -> None:
    """A document already at the current format version has nothing to upgrade -- the sample fixture
    model, seeded with no explicit ``format_version``, is at the current one.

    **Test steps:**

    * build a widget over the sample (current-version) model
    * verify the upgrade action reports hidden and the banner shows no upgrade message
    """
    assert widget.upgrade_action.isVisible() is False
    texts = {row.text for row in banner(widget).rows}
    assert not any("older format" in text for text in texts)


def test_upgrade_action_is_on_the_toolbar(older_widget: DocumentWidget) -> None:
    """The upgrade action is a real toolbar button, same as Save/Revert/Convert -- not banner-only.

    **Test steps:**

    * build a widget over the older-format fixture (whose upgrade offer is showing)
    * verify one of the widget's toolbars carries ``upgrade_action``
    """
    actions = {action for toolbar in older_widget.findChildren(QToolBar) for action in toolbar.actions()}
    assert older_widget.upgrade_action in actions


def test_clicking_the_upgrade_action_saves_the_document(
    mocker: MockerFixture, older_widget: DocumentWidget, older_model: RehuDocumentModel
) -> None:
    """Triggering the upgrade action saves the document -- saving is the whole upgrade mechanism
    (:meth:`RehuDocumentModel.save`'s own docstring); there is no separate migrate call.

    **Test steps:**

    * mock ``model.save``
    * trigger the widget's upgrade action
    * verify ``save`` was called
    """
    save = mocker.patch.object(older_model, "save")

    older_widget.upgrade_action.trigger()

    save.assert_called_once_with()


def test_upgrade_action_shows_a_critical_dialog_when_the_save_fails(
    mocker: MockerFixture, older_widget: DocumentWidget, older_model: RehuDocumentModel
) -> None:
    """An upgrade is a save (#89), so a failing upgrade surfaces the same critical dialog a failing
    Save does (#146), not a traceback.

    **Test steps:**

    * mock ``model.save`` to raise ``OSError`` and the critical dialog to answer Cancel
    * trigger the upgrade action
    * verify the critical dialog was shown
    """
    mocker.patch.object(older_model, "save", side_effect=OSError("offline mount"))
    critical = mocker.patch.object(QMessageBox, "critical", return_value=QMessageBox.StandardButton.Cancel)

    older_widget.upgrade_action.trigger()

    critical.assert_called_once()


def test_the_upgrade_offer_clears_once_the_document_is_saved(
    mocker: MockerFixture, older_widget: DocumentWidget
) -> None:
    """A real save clears the offer -- the toolbar button hides and the banner rebuilds to drop its
    message -- live, the same as every lock reason already does (#89).

    **Test steps:**

    * mock the atomic write and the lock file, have the never-created folder read as there, and trigger the upgrade
      action for real
    * verify the upgrade action is now hidden and the banner shows no upgrade message
    """
    mocker.patch("rehuco_core.save_record_job.presence_of", return_value=Presence.PRESENT)
    mocker.patch("rehuco_core.record_file_lock.RecordFileLock")
    mocker.patch("rehuco_core.rehu_document.atomic_write_text")

    older_widget.upgrade_action.trigger()

    assert older_widget.upgrade_action.isVisible() is False
    texts = {row.text for row in banner(older_widget).rows}
    assert not any("older format" in text for text in texts)


def test_dirtying_an_upgradable_document_hides_the_upgrade_offer(
    older_widget: DocumentWidget, older_model: RehuDocumentModel
) -> None:
    """Editing an upgradable document hides its offer immediately -- toolbar button and banner message
    together -- since once dirty, the meaningful action is Save (which upgrades anyway), not a
    separate Upgrade offer.

    **Test steps:**

    * dirty the older-format model with an edit
    * verify the upgrade action is now hidden and the banner shows no upgrade message
    """
    older_model.title = "Edited"

    assert older_widget.upgrade_action.isVisible() is False
    texts = {row.text for row in banner(older_widget).rows}
    assert not any("older format" in text for text in texts)


# endregion


# region location path field
def location_editor(widget: DocumentWidget) -> PathEditor:
    """Return the widget's editor-dock location `PathEditor`.

    :param widget: the document widget to inspect.
    :returns: the location field's editor.
    """
    editors = find_on_surfaces(widget, PathEditor)
    assert len(editors) == 1
    return editors[0]


def test_save_state_round_trips_the_path_field_expand_state(qtbot: QtBot, widget: DocumentWidget) -> None:
    """The location field's expand state is persisted per-``.rehu`` and restored on a fresh widget.

    **Test steps:**

    * expand the location editor and save the widget's state; verify its state rides in the entry of the
      dock holding it, and no other (#102)
    * build a fresh widget (collapsed) and restore that state
    * verify the fresh widget's location editor is now expanded
    """
    editor = location_editor(widget)
    editor.expanded = True
    state = widget.save_state()
    assert docks_carrying(state, editor.objectName()) == [dock_holding(widget, editor)]

    fresh = DocumentWidget(
        RehuDocumentModel(RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}))
    )
    qtbot.addWidget(fresh)
    assert location_editor(fresh).expanded is False

    fresh.restore_state(state)

    assert location_editor(fresh).expanded is True


def test_save_state_round_trips_the_authors_editor_mode(qtbot: QtBot, widget: DocumentWidget) -> None:
    """The authors editor's simple/advanced choice is persisted per-``.rehu`` and restored on a fresh
    widget -- the same `StatefulWidget` ride the location field's expand state takes (#97).

    **Test steps:**

    * switch the authors editor to the record rows and save the widget's state; verify its state rides in
      the entry of the dock holding it, and no other (#102)
    * build a fresh widget (comma line) and restore that state
    * verify the fresh widget's authors editor opens in the rows
    """
    editors = find_on_surfaces(widget, AuthorsEditor)
    assert len(editors) == 1
    editors[0].set_advanced(True)
    state = widget.save_state()
    assert docks_carrying(state, editors[0].objectName()) == [dock_holding(widget, editors[0])]

    fresh = DocumentWidget(
        RehuDocumentModel(RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}))
    )
    qtbot.addWidget(fresh)
    fresh_editors = find_on_surfaces(fresh, AuthorsEditor)
    assert len(fresh_editors) == 1
    assert fresh_editors[0].advanced is False

    fresh.restore_state(state)

    assert fresh_editors[0].advanced is True


def image_selector(widget: DocumentWidget) -> ImageSelector:
    """The images editor's selector, reached through the dock registry rather than ``findChildren``.

    QtAds detaches the content of a dock sitting behind another tab from the widget tree, and the
    images editor is one of those -- the same reason ``DocumentSubDocks.__stateful_widgets_of`` is handed a dock from
    the registry instead.

    :param widget: the document widget to look in.
    :returns: its one images-editor selector.
    """
    manager = widget._DocumentWidget__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    selectors = [
        found
        for dock in manager.dockWidgetsMap().values()
        for found in (dock.widget(), *dock.widget().findChildren(ImageSelector))
        if isinstance(found, ImageSelector)
    ]
    assert len(selectors) == 1
    return selectors[0]


def test_save_state_round_trips_the_image_selector_split(qtbot: QtBot, widget: DocumentWidget) -> None:
    """The images editor's preview/list split is persisted per-``.rehu`` and restored on a fresh
    widget -- the same `StatefulWidget` ride the location field's expand state takes (#72).

    **Test steps:**

    * drag the images editor's split to a lopsided position and save the widget's state; verify its state
      rides in the entry of the dock holding it, and no other (#102)
    * build a fresh widget and restore that state
    * verify the fresh widget's images editor opens at the same split
    """
    selector = image_selector(widget)
    selector.setSizes([220, 80])
    state = widget.save_state()
    assert docks_carrying(state, selector.objectName()) == [dock_holding(widget, selector)]

    fresh = DocumentWidget(
        RehuDocumentModel(RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}))
    )
    qtbot.addWidget(fresh)
    fresh_selector = image_selector(fresh)

    fresh.restore_state(state)

    assert fresh_selector.sizes() == selector.sizes()


def test_restore_state_tolerates_dock_entries_without_widget_state(widget: DocumentWidget) -> None:
    """A layout whose dock entries carry no widget state -- a type's default, say -- still restores
    cleanly, leaving each widget as it is.

    **Test steps:**

    * expand the location editor, save the widget's state, then strip every dock entry's state
    * collapse the editor and restore
    * verify ``restore_state`` reports success and the editor stayed collapsed
    """
    editor = location_editor(widget)
    editor.expanded = True
    payload = cbor2.loads(widget.save_state())
    for entry in layout_dock_entries(payload["dock_manager"]):
        entry.pop("state", None)
    editor.expanded = False

    assert widget.restore_state(cbor2.dumps(payload)) is True
    assert editor.expanded is False


def test_restore_state_ignores_a_widget_state_entry_for_an_unknown_widget(widget: DocumentWidget) -> None:
    """A dock entry's widget state naming no widget in that dock is ignored, and the known one still
    applies.

    **Test steps:**

    * save state, then make the location editor's dock entry carry its expanded state and a bogus name
    * restore it and verify the real editor expanded and no error was raised for the bogus name
    """
    editor = location_editor(widget)
    dock_state = cbor2.dumps({editor.objectName(): b"\x01", "no_such_widget": b"\x01"})
    state = with_dock_state(widget.save_state(), dock_holding(widget, editor), dock_state)

    assert widget.restore_state(state) is True
    assert editor.expanded is True


@mark.parametrize("dock_state", [b"\x1c", cbor2.dumps([1, 2, 3])], ids=["not-cbor", "not-a-dict"])
def test_restore_state_ignores_a_dock_state_that_is_not_a_widget_map(widget: DocumentWidget, dock_state: bytes) -> None:
    """A dock entry whose state is not CBOR, or not a map of widget states, is ignored: the layout still
    restores and the dock's widgets keep what they have.

    **Test steps:**

    * expand the location editor, save the state, and replace its dock entry's state with ``dock_state``
    * collapse the editor and restore
    * verify ``restore_state`` reports success and the editor stayed collapsed
    """
    editor = location_editor(widget)
    editor.expanded = True
    state = with_dock_state(widget.save_state(), dock_holding(widget, editor), dock_state)
    editor.expanded = False

    assert widget.restore_state(state) is True
    assert editor.expanded is False


def test_clicking_a_location_suggestion_renames_through_the_model(
    mocker: MockerFixture, widget: DocumentWidget, model: RehuDocumentModel
) -> None:
    """Activating a location rename suggestion calls ``model.rename_location`` with its name.

    **Test steps:**

    * patch ``model.rename_location`` and find a suggestion label on the location editor
    * activate its link and verify the model was asked to rename to that suggestion
    """
    rename = mocker.patch.object(model, "rename_location")
    editor = location_editor(widget)
    labels = editor._PathEditor__suggestion_labels  # type: ignore[attr-defined]  # pylint: disable=protected-access
    name, label = next(iter(labels.items()))

    label.linkActivated.emit("#")

    rename.assert_called_once_with(name)


def test_an_occupied_location_suggestion_is_offered_disabled(
    mocker: MockerFixture, widget: DocumentWidget, model: RehuDocumentModel
) -> None:
    """End to end: the form wires the model's conflict answer into the editor, so a candidate something
    already occupies cannot be clicked at all (#162) -- the rename is never attempted.

    **Test steps:**

    * make the model report every candidate as occupied, and re-render the editor
    * verify the suggestion is disabled and followed by the blocked icon, and carries no link
    """
    mocker.patch.object(model, "rename_conflicts", return_value=True)
    editor = location_editor(widget)
    editor.set_suggestions(["Taken Name"])

    labels = editor._PathEditor__suggestion_labels  # type: ignore[attr-defined]  # pylint: disable=protected-access
    label = labels["Taken Name"]
    text = label._MarkedLabel__label  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert label.isEnabled() is False
    assert text._ElidedLabel__full == "Taken Name"  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert label.icon_count() == 1
    assert "<a " not in text.text()


# endregion


# region type switching (#83)
def test_destroying_the_widget_severs_its_forms_field_connections(qtbot: QtBot) -> None:
    """When the widget is destroyed, its form's fields' long-lived-signal connections are cleared, so a
    model that outlives it never fires into the destroyed widgets ([[plugins#field-toolkit]], #114).

    **Test steps:**

    * build a widget over a model, then destroy the widget and let ``destroyed`` fire
    * change a model field (the model outlives the widget), forcing its signal to emit
    * verify it does not fire into a destroyed widget (no crash)
    """
    model = RehuDocumentModel(
        RehuDocument(
            {
                "core": {"type": "tutorial", "sources": [{"title": "Foo", "primary": True}]},
                "tutorial": {"original_duration": 60},
            }
        )
    )
    widget = DocumentWidget(model)
    widget.deleteLater()
    qtbot.wait(1)  # destroyed fires -> the form's connections are cleared while the fields are still alive

    model.original_duration = 120

    assert model.original_duration == 120  # reached here without a RuntimeError from a destroyed widget


def test_a_model_outliving_its_widget_reaches_nothing_the_widget_hung_on_it(
    qtbot: QtBot, refimages_model: RehuDocumentModel
) -> None:
    """Everything a widget attaches to its model dies with the widget, so a model another holder still
    shows (#375) moves, saves and is edited without reaching into a destroyed view.

    A reference pack, because its Content Images dock is what a path change and a first save re-enumerate
    -- the two connections a lambda once kept alive past the widget -- and the rename suggestions'
    source-field subscriptions are the third.

    **Test steps:**

    * build a widget over a reference pack's model, then destroy the widget
    * move the model, take it through a first save, edit a suggestion source field and switch its type
    * verify none of it raised, and no rename-suggestion model was left hanging on the model
    """
    widget = DocumentWidget(refimages_model)
    with wait_destroyed(qtbot, widget):
        widget.deleteLater()

    refimages_model.path = TARGET_PATH
    refimages_model.saved_on_disk = False
    refimages_model.saved_on_disk = True
    refimages_model.title = "Renamed"
    refimages_model.resource_type = "tutorial"

    assert not refimages_model.findChildren(NameSuggestionModel)


def test_field_signals_after_a_switch_do_not_fire_into_deleted_widgets(qtbot: QtBot) -> None:
    """A type switch rebuilds the form, deleting every field's old widgets; the model's field signals
    firing afterward must not reach those deleted widgets ([[plugins#field-toolkit]], #114).

    The form is retained and its outgoing fields' long-lived-signal connections are cleared on the
    rebuild (`FieldsForm.clear_external`), so a lambda viewer/editor never outlives its widget. Without
    that, emitting e.g. ``complete``/``original_duration`` after the switch would crash in the old
    boolean/duration lambdas.

    **Test steps:**

    * build a widget over a document carrying boolean and duration fields, then switch its type
    * let the event loop actually destroy the old widgets
    * change several model fields (boolean, duration, tags), forcing their signals to emit
    * verify none of it fires into a deleted widget (no crash) and the live widgets reflect the change
    """
    model = RehuDocumentModel(
        RehuDocument(
            {
                "core": {"type": "tutorial", "sources": [{"title": "Foo", "primary": True}]},
                "tutorial": {"complete": False, "original_duration": 60, "extra_tags": ["a"]},
            }
        )
    )
    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    model.resource_type = "reference_images"
    qtbot.wait(1)  # destroy the old widgets, so a stale lambda would fire on a deleted widget

    model.complete = True
    model.original_duration = 120
    model.extra_tags = ["a", "b"]

    assert model.complete is True  # got here without a RuntimeError from a deleted widget


def test_repeated_type_switches_leave_exactly_one_live_suggestion_model(qtbot: QtBot) -> None:
    """Each form rebuild reuses the widget's one `NameSuggestionModel` rather than minting a fresh one,
    so repeated type switches don't accumulate suggestion models whose notify subscriptions never
    disconnect (#149).

    A leaked model stays parented to the (long-lived) widget and keeps its source-field subscriptions,
    so a single ``title`` edit would fan out to N+1 suggestion models after N switches. The widget
    builds one and threads it through every rebuild instead.

    **Test steps:**

    * build a widget, then switch its type several times (forcing a rebuild each time)
    * verify exactly one `NameSuggestionModel` is parented to the widget
    * change a source field and verify the fan-out reaches exactly that one model, not one per rebuild
    """
    model = RehuDocumentModel(
        RehuDocument(
            {
                "core": {"type": "tutorial", "sources": [{"title": "Foo", "primary": True}]},
                "tutorial": {"rating": 4},
            }
        )
    )
    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    for resource_type in ("reference_images", "tutorial", "reference_images"):
        model.resource_type = resource_type
        qtbot.wait(1)  # let the old widgets (and any leaked suggestion model) actually be destroyed

    suggestion_models = widget.findChildren(NameSuggestionModel)
    assert len(suggestion_models) == 1

    fired: list[bool] = []
    for suggestion_model in suggestion_models:
        suggestion_model.changed.connect(lambda: fired.append(True))
    model.title = "Renamed"

    assert fired == [True]  # exactly one live model reacted, not one per rebuild


def type_radio_buttons(widget: DocumentWidget) -> SingleChoiceRadioButtons:
    """Return the widget's editor-dock type selector radio group.

    :param widget: the document widget to inspect.
    :returns: the type field's editor radio group.
    """
    groups = find_on_surfaces(widget, SingleChoiceRadioButtons)
    assert len(groups) == 1
    return groups[0]


def flagged_tooltips(widget: DocumentWidget) -> dict[str, str]:
    """Collect every flagged (unknown/inactive) value label's text and provenance tooltip.

    :param widget: the document widget to inspect.
    :returns: a ``{label text: tooltip}`` mapping over the widget's flagged labels.
    """
    return {label.text(): label.toolTip() for label in widget.findChildren(QLabel) if label.property("unknown")}


@fixture
def block_model() -> RehuDocumentModel:
    """A tutorial document carrying a real ``tutorial`` block, so switching away leaves an abandoned one."""
    return RehuDocumentModel(
        RehuDocument(
            {
                "core": {"type": "tutorial", "sources": [{"title": "Foo", "primary": True}]},
                "tutorial": {"rating": 4},
            }
        )
    )


def test_switching_type_rebuilds_the_docks_with_the_abandoned_block_flagged(
    qtbot: QtBot, block_model: RehuDocumentModel
) -> None:
    """A type switch re-resolves the docks: the former-active block, absent as a flagged row before the
    switch, appears as a will-drop-on-save row afterward ([[plugins#plugin-blocks]], #83).

    This is the whole point of rebuilding rather than reactive show/hide -- the abandoned block's row
    did not exist in the pre-switch composition, so only a rebuild can add it.

    **Test steps:**

    * build a widget over a tutorial document with a real ``tutorial`` block (active, so unflagged)
    * verify nothing is flagged yet
    * switch the type to ``reference_images``
    * verify the now-inactive ``tutorial`` block appears flagged with the abandoned-type provenance
    """
    widget = DocumentWidget(block_model)
    qtbot.addWidget(widget)
    assert not flagged_tooltips(widget)

    block_model.resource_type = "reference_images"

    tooltips = flagged_tooltips(widget)
    assert tooltips["{'users': {'admin': {'rating': 4}}, 'format_version': 2}"] == PROVENANCE_ABANDONED_TYPE


def test_switching_type_keeps_the_images_editor_docks_minimum_height(
    widget: DocumentWidget, model: RehuDocumentModel
) -> None:
    """A type switch rebuilds every editor tab's content widget from scratch, which would silently drop
    the Images tab's floor if `__swap_dock_contents` didn't reapply it.

    **Test steps:**

    * switch the type, rebuilding the editor docks
    * verify the Images tab's dock still reports the configured floor
    """
    model.resource_type = "reference_images"

    editors = widget.sub_docks._DocumentSubDocks__editor_docks  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert editors[EDITOR_IMAGES_TAB].minimumSizeHint().height() == IMAGES_DOCK_MIN_HEIGHT


def test_a_rebuilt_unknown_field_row_stays_reactive_after_a_round_trip_switch(qtbot: QtBot) -> None:
    """After a round-trip switch destroys the old unknown-field row and builds a new one, the new row is
    still reactive -- clearing the old instance's `ConnectionList` does not sever the new one's
    ([[plugins#fallback-editor]], #83).

    Each `UnknownField` instance owns its own connection list, so the old row's ``clear_on_destroyed``
    only disconnects the old connections; the freshly-built row keeps its own live ones.

    **Test steps:**

    * build a widget over a tutorial document carrying an unrecognized ``mystery`` field
    * switch away and back, then let the old rows be destroyed (old connections severed)
    * verify the rebuilt ``mystery`` row is shown, then drop the field and verify it reacts by hiding --
      proving the new connection is live
    """
    model = RehuDocumentModel(
        RehuDocument(
            {
                "core": {"type": "tutorial", "sources": [{"title": "Foo", "primary": True}]},
                "tutorial": {"mystery": 1},
            }
        )
    )
    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    model.resource_type = "reference_images"
    qtbot.wait(1)
    model.resource_type = "tutorial"  # mystery is an active-block unknown again; a new row is built
    qtbot.wait(1)  # destroy the old rows, firing their clear_on_destroyed

    unknown_labels = [
        label for label in widget.findChildren(QLabel) if label.property("unknown") and label.text() == "1"
    ]
    assert unknown_labels and not any(label.isHidden() for label in unknown_labels)

    model.remove_unknown_field("mystery")

    assert all(label.isHidden() for label in unknown_labels)


def test_switching_type_updates_the_radio_selection(qtbot: QtBot, block_model: RehuDocumentModel) -> None:
    """After a switch, the rebuilt type radio group shows the newly-selected type
    ([[plugins#plugin-blocks]], #83, #310).

    **Test steps:**

    * build a widget over a tutorial document and switch its type
    * verify the (rebuilt) radio group's selected value is the new type
    """
    widget = DocumentWidget(block_model)
    qtbot.addWidget(widget)

    block_model.resource_type = "reference_images"

    assert type_radio_buttons(widget).value == "reference_images"


def test_switching_type_refocuses_the_rebuilt_main_editor_when_it_had_focus(
    qtbot: QtBot, block_model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """A type switch is driven from a control on Main Editor, which this rebuild then deletes out from
    under the click -- Qt's own focus reassignment for the widget that just lost it would otherwise land
    on whatever it finds first across the whole window, often a completely unrelated dock (#310). When
    focus was on Main Editor before the switch, it is explicitly handed back into the rebuilt grid.

    **Test steps:**

    * build a widget and fake ``QApplication.focusWidget()`` as a descendant of the outgoing Main
      Editor's content widget
    * switch the type
    * verify the rebuilt Main Editor's first focusable descendant was handed focus
    """
    widget = DocumentWidget(block_model)
    qtbot.addWidget(widget)
    outgoing_main_editor = widget.sub_docks._DocumentSubDocks__editor_docks[EDITOR_MAIN_TAB].widget()  # type: ignore[attr-defined]  # pylint: disable=protected-access,no-member
    mocker.patch(
        "rehuco_agent.documents.document_sub_docks.QApplication.focusWidget",
        return_value=outgoing_main_editor.findChildren(QWidget)[0],
    )
    focus_first_child = mocker.patch.object(widget.sub_docks, "_DocumentSubDocks__focus_first_child")

    block_model.resource_type = "reference_images"

    rebuilt_main_editor = widget.sub_docks._DocumentSubDocks__editor_docks[EDITOR_MAIN_TAB].widget()  # type: ignore[attr-defined]  # pylint: disable=protected-access,no-member
    focus_first_child.assert_called_once_with(rebuilt_main_editor)


def test_switching_type_leaves_focus_alone_when_it_was_elsewhere(
    qtbot: QtBot, block_model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """A type switch triggered while focus sits outside Main Editor (or nowhere) must not steal it in --
    the fix only puts focus *back* where it already was, never redirects it there (#310).

    **Test steps:**

    * build a widget and fake ``QApplication.focusWidget()`` as ``None``
    * switch the type
    * verify the rebuilt Main Editor was not handed focus
    """
    widget = DocumentWidget(block_model)
    qtbot.addWidget(widget)
    mocker.patch("rehuco_agent.documents.document_sub_docks.QApplication.focusWidget", return_value=None)
    focus_first_child = mocker.patch.object(widget.sub_docks, "_DocumentSubDocks__focus_first_child")

    block_model.resource_type = "reference_images"

    focus_first_child.assert_not_called()


def test_focus_first_child_skips_unfocusable_widgets_for_the_first_focusable_one(
    qtbot: QtBot, mocker: MockerFixture
) -> None:
    """The refocus helper hands focus to the first descendant that *can* take it, walking past
    ``NoFocus`` widgets such as labels, and stops there (#310).

    **Test steps:**

    * build a container holding a label, then two line edits
    * run the helper over it
    * verify only the first line edit was handed focus, with the "other" reason
    """
    container = QWidget()
    qtbot.addWidget(container)
    label = QLabel("Type", container)
    first = QLineEdit(container)
    second = QLineEdit(container)
    label_focus = mocker.patch.object(label, "setFocus")
    first_focus = mocker.patch.object(first, "setFocus")
    second_focus = mocker.patch.object(second, "setFocus")

    DocumentSubDocks._DocumentSubDocks__focus_first_child(container)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    first_focus.assert_called_once_with(Qt.FocusReason.OtherFocusReason)
    label_focus.assert_not_called()
    second_focus.assert_not_called()


def test_focus_first_child_does_nothing_without_a_focusable_widget(qtbot: QtBot, mocker: MockerFixture) -> None:
    """A container with nothing focusable in it is left alone -- no error, no focus call (#310).

    **Test steps:**

    * build a container holding only a label
    * run the helper over it
    * verify the label was not handed focus
    """
    container = QWidget()
    qtbot.addWidget(container)
    label = QLabel("Type", container)
    label_focus = mocker.patch.object(label, "setFocus")

    DocumentSubDocks._DocumentSubDocks__focus_first_child(container)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    label_focus.assert_not_called()


def test_switching_type_preserves_the_path_field_expand_state(qtbot: QtBot, block_model: RehuDocumentModel) -> None:
    """A rebuilt dock keeps a stateful widget's own UI state -- the path editor stays expanded across a
    type switch ([[plugins#plugin-blocks]], #83).

    **Test steps:**

    * build a widget, expand its location editor
    * switch the type (rebuilding the docks)
    * verify the freshly-built location editor is still expanded
    """
    widget = DocumentWidget(block_model)
    qtbot.addWidget(widget)
    location_editor(widget).expanded = True

    block_model.resource_type = "reference_images"

    assert location_editor(widget).expanded is True


def test_switching_type_tolerates_a_stateful_widget_that_disappears_across_the_switch(
    qtbot: QtBot, block_model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """A stateful widget captured before a type switch may not exist on the new type's grid -- a future
    type-specific stateful widget must drop its state on switch, not crash with a ``KeyError`` (#119).

    Today every stateful widget is type-independent, so this simulates the not-yet-existing case by
    patching the private lookup to include a ghost entry only in the pre-switch snapshot.

    **Test steps:**

    * build a widget, then patch its stateful-widget lookup so the first call (pre-switch capture) adds a
      widget absent from the second call (post-switch rebuild)
    * switch the type
    * verify no crash, and the surviving path editor still restores its own state
    """
    widget = DocumentWidget(block_model)
    qtbot.addWidget(widget)
    location_editor(widget).expanded = True

    real_stateful_widgets = widget.sub_docks._DocumentSubDocks__form_stateful_widgets  # type: ignore[attr-defined]  # pylint: disable=protected-access
    ghost = mocker.Mock(spec=StatefulWidget)
    ghost.save_state.return_value = b"ghost"
    calls: Final = []

    def fake_stateful_widgets() -> dict[str, StatefulWidget]:
        widgets = real_stateful_widgets()
        calls.append(None)
        return {**widgets, "ghost": ghost} if len(calls) == 1 else widgets

    mocker.patch.object(widget.sub_docks, "_DocumentSubDocks__form_stateful_widgets", side_effect=fake_stateful_widgets)

    block_model.resource_type = "reference_images"  # no KeyError despite "ghost" missing from the rebuilt grid

    assert location_editor(widget).expanded is True


def test_switching_type_then_reverting_does_not_fire_into_deleted_widgets(qtbot: QtBot, mocker: MockerFixture) -> None:
    """After a switch rebuilds (and deletes) the field widgets, a later model emit (a **revert**) must
    not fire into the deleted widgets ([[plugins#plugin-blocks]], #83).

    The rebuild deletes the old badge/rating/unknown-field widgets. Their ``binding.changed`` slots are
    bound methods (badge, rating) or tracked in a `ConnectionList` cleared on destruction (unknown), so
    Qt/the list severs them when the widgets die -- where a lambda capturing the widget would dangle and
    crash when revert reseeds ``resource_type``/``rating``/the unknown fields into it.

    **Test steps:**

    * build a widget over a tutorial document (with a rating and an unknown field) bound to a save path
    * switch the type, then let the event loop actually delete the old widgets
    * revert (re-reading the on-disk tutorial), and verify it reseeds back with no crash into a deleted widget
    """
    document = RehuDocument(
        {
            "core": {"type": "tutorial", "sources": [{"title": "Foo", "primary": True}]},
            "tutorial": {"rating": 4, "mystery": 1},
        },
        TARGET_PATH,
    )
    model = RehuDocumentModel(document)
    # build the widget before any read_text mock, so the description view's first markdown load isn't
    # served the mocked JSON; the mock is scoped to the revert's on-disk re-read alone
    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    model.resource_type = "reference_images"
    qtbot.wait(1)  # let deleteLater actually destroy the old widgets, so a stale slot would fire on delete

    # revert re-reads the original tutorial from disk (a fixed payload, not the now-switched in-memory data)
    # pylint: disable=duplicate-code
    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps(
            {
                "format_version": CURRENT_FORMAT_VERSION,
                "core": {"type": "tutorial", "sources": [{"title": "Foo", "primary": True}]},
                "tutorial": {"rating": 4, "mystery": 1},
            }
        ),
    )
    # pylint: enable=duplicate-code
    model.revert()

    assert model.resource_type == "tutorial"
    assert type_radio_buttons(widget).value == "tutorial"


def test_reverting_a_type_switch_drops_the_stale_inactive_block_row(qtbot: QtBot, mocker: MockerFixture) -> None:
    """Reverting a type switch must not leave the original block showing as an inactive-block row now that
    it is the active type again ([[plugins#plugin-blocks]], #83).

    After switching away, the outgoing ``tutorial`` block shows as a flagged inactive-block row. Reverting
    restores ``tutorial`` as the active type -- and because that fires ``active_block_changed``, the form
    rebuilds, so the block renders only through its own active editors, not also as a stale inactive row.

    **Test steps:**

    * build a widget over a tutorial document (with a real tutorial block) bound to a save path
    * switch away, and confirm the tutorial block now shows as a flagged inactive-block row
    * revert (re-reading the tutorial from disk) and let the rebuild settle
    * verify the type is tutorial again and nothing is flagged as inactive/unknown
    """
    document = RehuDocument(
        {"core": {"type": "tutorial", "sources": [{"title": "Foo", "primary": True}]}, "tutorial": {"rating": 4}},
        TARGET_PATH,
    )
    model = RehuDocumentModel(document)
    widget = DocumentWidget(model)  # built before any read_text mock, so the markdown view loads normally
    qtbot.addWidget(widget)

    model.resource_type = "reference_images"
    qtbot.wait(1)
    assert flagged_tooltips(widget)  # the abandoned tutorial block shows as a flagged inactive row

    # pylint: disable=duplicate-code
    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps(
            {
                "format_version": CURRENT_FORMAT_VERSION,
                "core": {"type": "tutorial", "sources": [{"title": "Foo", "primary": True}]},
                "tutorial": {"rating": 4},
            }
        ),
    )
    # pylint: enable=duplicate-code
    model.revert()
    qtbot.wait(1)

    assert type_radio_buttons(widget).value == "tutorial"
    assert not flagged_tooltips(widget)


def test_switching_type_re_locks_the_rebuilt_editors_when_the_model_is_locked(
    qtbot: QtBot, block_model: RehuDocumentModel
) -> None:
    """A rebuilt editor grid re-applies the model's lock state, so a locked document's freshly-built
    editors start disabled ([[plugins#plugin-blocks]], #83).

    **Test steps:**

    * build a widget, then simulate a lock and switch the type
    * verify the rebuilt type radio group (on the main editor) is disabled
    """
    widget = DocumentWidget(block_model)
    qtbot.addWidget(widget)
    block_model.lock_reasons = [LockReason(LockReasonKind.NEWER_FORMAT, "newer")]

    block_model.resource_type = "reference_images"

    assert type_radio_buttons(widget).isEnabled() is False


# endregion


def test_a_maximized_viewer_opens_against_the_documents_whole_curated_set(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """A clicked screenshot opens with the rest of the curated set around it to navigate (#161).

    **Test steps:**

    * paint a three-screenshot curated set in the document's viewer strip
    * activate the middle one, as a thumbnail click does
    * verify the viewer opened on it, carrying the whole set
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)

    activate_screenshot(widget, SCREENSHOTS[1])

    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    assert lightbox.current_key == SCREENSHOTS[1]
    assert lightbox_paths(lightbox) == SCREENSHOTS


def test_a_curation_edit_re_points_an_open_viewer(widget: DocumentWidget, mocker: MockerFixture) -> None:
    """An open viewer follows the strip's own curated set rather than the snapshot it opened on (#161).

    **Test steps:**

    * open a viewer over a three-screenshot set
    * re-paint the strip without the first screenshot, as a curation edit does
    * verify the open viewer is navigating the shorter set, still on the same screenshot
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)
    activate_screenshot(widget, SCREENSHOTS[2])
    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)

    curate_screenshots(widget, SCREENSHOTS[1:], mocker)

    assert lightbox_paths(lightbox) == SCREENSHOTS[1:]
    assert lightbox.current_key == SCREENSHOTS[2]


def toggle_thumbnail_row(widget: DocumentWidget, *, visible: bool) -> None:
    """Check or uncheck the open viewer's thumbnail-row toggle, as the user clicking it does.

    :param widget: the document widget whose open viewer to toggle.
    :param visible: the row visibility to switch to.
    """
    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    toggle = lightbox.findChild(QToolButton, STRIP_TOGGLE_BUTTON_NAME)
    assert isinstance(toggle, QToolButton)
    toggle.setChecked(visible)


def test_the_first_viewer_takes_its_thumbnail_row_from_the_shared_setting(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """A document never told otherwise opens its viewer on the configured starting point (#161).

    **Test steps:**

    * set the shared setting to open with the row shown, then open a viewer
    * verify the row is shown
    """
    loadable_lightbox_image(mocker)
    shared_image_viewer_settings().strip_visible = True
    reopened = DocumentWidget(widget.model)
    curate_screenshots(reopened, SCREENSHOTS, mocker)

    activate_screenshot(reopened, SCREENSHOTS[0])

    lightbox = reopened.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    assert lightbox.strip_visible


def test_toggling_the_viewers_thumbnail_row_is_remembered_by_this_document_alone(
    widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The row toggle is this document's own view state -- never written back to the shared setting.

    Regression: storing it in the shared settings let one document's toggle decide how every other
    document's viewer opened (#161).

    **Test steps:**

    * open a viewer and check the row's toggle, as the user clicking it does
    * verify the shared setting is untouched
    * dismiss that viewer and open another, verifying this document still starts with the row shown
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)
    activate_screenshot(widget, SCREENSHOTS[0])
    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    assert not lightbox.strip_visible

    toggle_thumbnail_row(widget, visible=True)

    assert shared_image_viewer_settings().strip_visible is False
    # dismissed before reopening, so the lookup below cannot land on this same viewer
    with wait_destroyed(qtbot, lightbox):
        lightbox.close()
    activate_screenshot(widget, SCREENSHOTS[0])
    reopened = widget.findChild(ImageLightbox)
    assert isinstance(reopened, ImageLightbox)
    assert reopened.strip_visible


def test_the_thumbnail_row_choice_rides_the_documents_saved_layout(
    widget: DocumentWidget, model: RehuDocumentModel, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The row is remembered per document, alongside its tabs, so it survives a close and reopen (#161).

    **Test steps:**

    * open a viewer, show its row, and save the document's state
    * restore that state into a fresh widget over the same model
    * verify a viewer opened there starts with the row shown
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)
    activate_screenshot(widget, SCREENSHOTS[0])
    toggle_thumbnail_row(widget, visible=True)
    state = widget.save_state()

    restored = DocumentWidget(model)
    qtbot.addWidget(restored)
    restored.restore_state(state)
    curate_screenshots(restored, SCREENSHOTS, mocker)
    activate_screenshot(restored, SCREENSHOTS[0])

    lightbox = restored.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    assert lightbox.strip_visible


def test_a_layout_saved_before_the_thumbnail_row_existed_falls_back_to_the_setting(
    widget: DocumentWidget, model: RehuDocumentModel, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A blob with no row entry keeps its dock layout and takes the row from the shared setting (#161).

    Regression guard for reading the entry defensively: an older state is still a perfectly good dock
    layout, and rejecting it would reset the user's tabs.

    **Test steps:**

    * strip the row entry out of a saved state, as a blob written before it existed has
    * restore it into a fresh widget with the shared setting asking for a shown row
    * verify the layout restored and the viewer opens with the row shown
    """
    loadable_lightbox_image(mocker)
    values = cbor2.loads(widget.save_state())
    del values[STATE_IMAGE_STRIP_VISIBLE_KEY]
    shared_image_viewer_settings().strip_visible = True

    restored = DocumentWidget(model)
    qtbot.addWidget(restored)
    assert restored.restore_state(cbor2.dumps(values))

    curate_screenshots(restored, SCREENSHOTS, mocker)
    activate_screenshot(restored, SCREENSHOTS[0])
    lightbox = restored.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    assert lightbox.strip_visible


def test_the_maximized_viewers_thumbnail_height_follows_the_setting(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """The maximized viewer's own row is as tall as the settings ask (#161).

    **Test steps:**

    * set a distinctive lightbox thumbnail height, then open a viewer
    * verify its row was built at that height
    """
    loadable_lightbox_image(mocker)
    shared_image_viewer_settings().lightbox_image_height = 123
    curate_screenshots(widget, SCREENSHOTS, mocker)

    activate_screenshot(widget, SCREENSHOTS[0])

    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    strip = lightbox.findChild(ThumbnailRow)
    assert isinstance(strip, ThumbnailRow)
    assert strip.maximumHeight() == 123


def test_the_document_strips_thumbnail_height_follows_the_setting(
    model: RehuDocumentModel, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A document's own image strip is as tall as the settings ask (#161).

    Read when the form is built, not pushed at strips already on screen, so a change lands on the
    next document opened -- the same non-reactive contract the viewer's surface already follows.

    **Test steps:**

    * set a distinctive preview thumbnail height, then build a document widget
    * verify its viewer strip was built at that height
    """
    del mocker
    shared_image_viewer_settings().preview_image_height = 77

    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    strip = widget.findChild(ImageStrip)
    assert isinstance(strip, ImageStrip)
    assert strip.maximumHeight() == 77


def test_the_document_strips_layout_follows_the_setting(
    model: RehuDocumentModel, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A document's own image strip wraps its thumbnails when the settings ask it to (#70).

    **Test steps:**

    * ask for wrapped thumbnails, then build a document widget
    * verify its viewer strip was built around a wrapping layout
    """
    del mocker
    shared_image_viewer_settings().preview_wrap = True

    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    strip = widget.findChild(ImageStrip)
    assert isinstance(strip, ImageStrip)
    assert strip_wraps(strip)


def test_applying_a_new_document_strip_layout_re_lays_out_the_one_on_screen(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """A layout applied in the settings re-lays out the strip already on screen (#70).

    The same show-its-own-effect contract the thumbnail height beside it follows.

    **Test steps:**

    * paint a curated set in the document's strip, then ask for wrapped thumbnails
    * verify the live strip wrapped, keeping the screenshots it was showing
    """
    curate_screenshots(widget, SCREENSHOTS, mocker)
    strip = widget.findChild(ImageStrip)
    assert isinstance(strip, ImageStrip)

    shared_image_viewer_settings().preview_wrap = True

    assert strip_wraps(strip)
    assert len(strip.findChildren(ThumbnailLabel)) == len(SCREENSHOTS)


def test_applying_a_new_document_strip_height_resizes_the_one_on_screen(
    widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A height applied in the settings resizes the strip already on screen (#161).

    So that pressing Apply shows its own effect, rather than promising something about the next
    document opened.

    **Test steps:**

    * paint a curated set in the document's strip, then change the configured preview height
    * verify the live strip resized and its thumbnails were rescaled to match
    """
    curate_screenshots(widget, SCREENSHOTS, mocker)
    strip = widget.findChild(ImageStrip)
    assert isinstance(strip, ImageStrip)

    shared_image_viewer_settings().preview_image_height = 210

    assert strip.maximumHeight() == 210
    thumbnail = strip.findChildren(ThumbnailLabel)[-1]
    # decoded again at the new height, in the background (#381)
    qtbot.waitUntil(lambda: thumbnail.pixmap().height() == 210)


def test_a_rebuilt_form_stops_the_outgoing_strip_following_the_settings(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """A type switch rebuilds the strip, and only the live one follows a later height change (#161).

    Regression guard for wiring the settings through ``bind_external``: the settings outlive any
    strip, so a connection left behind by a rebuild would fire into a destroyed widget.

    **Test steps:**

    * rebuild the document's form, as a type switch does
    * change the configured height and verify the rebuilt strip followed it
    """
    curate_screenshots(widget, SCREENSHOTS, mocker)
    widget.model.resource_type = PROVENANCE_ABANDONED_TYPE

    shared_image_viewer_settings().preview_image_height = 190

    strip = widget.findChild(ImageStrip)
    assert isinstance(strip, ImageStrip)
    assert strip.maximumHeight() == 190


def test_applying_a_new_maximized_row_height_resizes_an_open_viewer(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """A height applied in the settings resizes an open maximized viewer's own row (#161).

    **Test steps:**

    * open a viewer with its row shown, then change the configured lightbox height
    * verify the open viewer's row resized
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)
    activate_screenshot(widget, SCREENSHOTS[0])
    toggle_thumbnail_row(widget, visible=True)
    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)

    shared_image_viewer_settings().lightbox_image_height = 140

    strip = lightbox.findChild(ThumbnailRow)
    assert isinstance(strip, ThumbnailRow)
    assert strip.maximumHeight() == 140


def test_applying_the_strip_default_shows_the_row_in_an_open_viewer(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """Applying the strip setting shows the row in the viewer the user is looking at (#161).

    The point of applying it is to watch the effect, so it reaches open viewers -- and the document
    then remembers the applied value exactly as if the toggle had been clicked by hand.

    **Test steps:**

    * open a viewer with its row hidden, then turn the configured default on
    * verify the open viewer's row appeared and its toggle agrees
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)
    activate_screenshot(widget, SCREENSHOTS[0])
    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    assert not lightbox.strip_visible

    shared_image_viewer_settings().strip_visible = True

    assert lightbox.strip_visible
    strip = lightbox.findChild(ThumbnailRow)
    assert isinstance(strip, ThumbnailRow)
    assert not strip.isHidden()


def test_hiding_previews_app_wide_dismisses_an_open_maximized_viewer(
    widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Turning previews off app-wide dismisses this document's own maximized viewer too (#71).

    A maximized screenshot left open would defeat the point of decluttering, and its own thumbnail
    row would no longer be reachable to dismiss it from.

    **Test steps:**

    * open a viewer, then hide previews app-wide
    * verify the viewer is gone
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)
    activate_screenshot(widget, SCREENSHOTS[0])
    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)

    with wait_destroyed(qtbot, lightbox):
        shared_image_viewer_settings().previews_visible = False

    assert widget.findChild(ImageLightbox) is None


def test_a_rearranged_screenshot_set_sends_the_strip_back_to_disk(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """A curation edit that renames files re-reads the directory for the viewer's strip too (#72).

    The strip has its own scanner over the same directory and no way to notice a rename, so without
    the relay it would keep painting thumbnails under names that no longer exist.

    **Test steps:**

    * patch the strip's own refresh, then make the editor report a rearrangement
    * verify the strip was sent back to its scanner
    """
    decodable_screenshots(mocker)
    strip = widget.findChild(ImageStrip)
    assert isinstance(strip, ImageStrip)
    refresh = mocker.patch.object(strip, "refresh")

    image_selector(widget).screenshots_changed.emit()

    refresh.assert_called_once_with()


def test_hiding_previews_app_wide_folds_the_images_editors_preview_away(widget: DocumentWidget) -> None:
    """The app-wide previews toggle reaches the curation editor's preview pane, not only the strip (#71).

    **Test steps:**

    * hide previews app-wide, then show them again
    * verify the editor's preview pane followed both ways
    """
    selector = image_selector(widget)
    pane = selector.widget(PREVIEW_PANE)
    assert pane is not None

    shared_image_viewer_settings().previews_visible = False
    assert pane.isHidden()

    shared_image_viewer_settings().previews_visible = True
    assert not pane.isHidden()


def test_hiding_previews_app_wide_blanks_the_content_images_grid(
    refimages_widget: DocumentWidget, qtbot: QtBot
) -> None:
    """The app-wide previews toggle reaches the Content Images grid and the description's embedded
    images too -- the grid keeps only its banners, the description shows placeholders -- and a
    document built while previews are hidden starts that way (#71, #221).

    **Test steps:**

    * hide previews app-wide, then show them again; verify the grid and the description viewer
      followed both ways
    * hide them and build another document; verify both start hidden
    """
    widget = refimages_widget
    grid = content_images_view(widget)
    description = find_on_surfaces(widget, MarkdownView)[0]
    assert grid.previews_visible
    assert description.images_visible

    shared_image_viewer_settings().previews_visible = False
    assert not grid.previews_visible
    assert not description.images_visible
    shared_image_viewer_settings().previews_visible = True
    assert grid.previews_visible
    assert description.images_visible

    shared_image_viewer_settings().previews_visible = False
    other = DocumentWidget(RehuDocumentModel(RehuDocument({"type": "ReferenceImages", "sources": []})))
    qtbot.addWidget(other)
    assert not content_images_view(other).previews_visible
    assert not find_on_surfaces(other, MarkdownView)[0].images_visible


def test_previews_reappearing_does_not_reopen_a_dismissed_viewer(
    widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Turning previews back on is not remembering to reopen whatever was up -- it opens nothing (#71).

    **Test steps:**

    * open a viewer, hide previews app-wide (dismissing it), then show them again
    * verify no viewer reappeared
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)
    activate_screenshot(widget, SCREENSHOTS[0])
    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    with wait_destroyed(qtbot, lightbox):
        shared_image_viewer_settings().previews_visible = False
    assert widget.findChild(ImageLightbox) is None

    shared_image_viewer_settings().previews_visible = True

    assert widget.findChild(ImageLightbox) is None


def test_a_document_that_never_showed_a_row_follows_a_later_default(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """The starting point is resolved when a viewer opens, not when the document was built (#161).

    Regression: seeding the document at construction meant a default changed while it sat open was
    ignored by the first viewer it ever opened.

    **Test steps:**

    * change the configured default on a document that has never opened a viewer
    * open one and verify it followed the new default
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)

    shared_image_viewer_settings().strip_visible = True

    activate_screenshot(widget, SCREENSHOTS[0])
    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    assert lightbox.strip_visible


def test_a_document_that_was_told_otherwise_keeps_its_own_row_choice(
    widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A document that was actually told otherwise keeps its own answer over the default (#161).

    Opening *on* the default is not the document being told anything -- only toggling the row is (by
    hand, or by an applied setting reaching an open viewer). From then on the default no longer
    decides for it.

    **Test steps:**

    * with the default on, open a viewer and turn its row off, so the document now has its own answer
    * dismiss it and open another
    * verify it opens with the row off, against a default that still says on
    """
    loadable_lightbox_image(mocker)
    shared_image_viewer_settings().strip_visible = True
    curate_screenshots(widget, SCREENSHOTS, mocker)
    activate_screenshot(widget, SCREENSHOTS[0])
    first = widget.findChild(ImageLightbox)
    assert isinstance(first, ImageLightbox)
    assert first.strip_visible

    toggle_thumbnail_row(widget, visible=False)

    with wait_destroyed(qtbot, first):
        first.close()
    activate_screenshot(widget, SCREENSHOTS[0])
    reopened = widget.findChild(ImageLightbox)
    assert isinstance(reopened, ImageLightbox)
    assert not reopened.strip_visible
    assert shared_image_viewer_settings().strip_visible is True


# region this resource's own log dock (#200)


def log_dock(widget: DocumentWidget) -> QtAds.CDockWidget:
    """Return the widget's private log dock.

    :param widget: the document widget to inspect.
    :returns: the log `CDockWidget`.
    """
    return widget.sub_docks._DocumentSubDocks__log_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access


def log_messages(widget: DocumentWidget) -> list[str]:
    """Read every message this resource's log surface holds.

    :param widget: the document widget to inspect.
    :returns: the messages, oldest first.
    """
    model = widget.log_widget.model
    return [model.data(model.index(row, MESSAGE_COLUMN)) for row in range(model.rowCount())]


LOG_DOCUMENT_PATH: Final = Path("logged-resource.rehu").resolve()
"""A path for the scoped-log tests to be the log *of*.

The module's own ``model`` fixture is a never-saved document with no path at all -- which is its own
case (see :func:`test_a_document_with_no_path_yet_is_the_log_of_nothing`), but not the one where a
resource has a log."""


@fixture
def saved_model() -> RehuDocumentModel:
    """A view-model bound to a path, so its log surface has a scope to be attached under.

    :returns: the model.
    """
    return RehuDocumentModel(
        RehuDocument(
            {"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]},
            LOG_DOCUMENT_PATH,
        )
    )


@fixture
def saved_widget(qtbot: QtBot, saved_model: RehuDocumentModel) -> DocumentWidget:
    """A widget over the path-bearing model, registered for teardown.

    :param qtbot: pytest-qt bot.
    :param saved_model: the model to build over.
    :returns: the widget.
    """
    widget = DocumentWidget(saved_model)
    qtbot.addWidget(widget)
    return widget


@fixture
def scoped_logger() -> Iterator[logging.Logger]:
    """Provide a logger feeding the shared bridge and nothing else.

    Propagation off, so these records reach the bridge under test and never the console or another
    handler a different test left behind.

    :returns: the logger.
    """
    bridge = shared_log_bridge()
    logger = logging.getLogger("rehuco_agent.tests.document_log_dock")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.addHandler(bridge)
    yield logger
    logger.removeHandler(bridge)


def test_the_log_dock_exists_and_starts_hidden(widget: DocumentWidget) -> None:
    """This resource's log dock is built, and hidden by default like the inspection docks (#200).

    **Test steps:**

    * build a widget over the sample model
    * verify the dock exists, hosts a `LogWidget`, and its toggle reports unchecked
    """
    assert isinstance(log_dock(widget).widget(), LogWidget)
    assert widget.log_widget is log_dock(widget).widget()
    assert log_dock(widget).toggleViewAction().isChecked() is False


def test_the_log_dock_toggle_carries_the_log_view_icon(widget: DocumentWidget) -> None:
    """Its toggle is themed from the same log icon the window's own log toggle uses (#200).

    The same icon for both on purpose: they are the same kind of thing about different subjects, which
    the surrounding toolbar already says.

    **Test steps:**

    * compare the toggle action's icon against the shared themed icon for the log SVG
    * verify they are the very same icon
    """
    action = log_dock(widget).toggleViewAction()
    assert action.icon().cacheKey() == themed_svg_icon(LOG_VIEW_ICON_RESOURCE).cacheKey()


def test_the_log_dock_toggle_is_on_the_toolbar(widget: DocumentWidget) -> None:
    """Its toggle sits on the View toolbar, with the viewer/editor and inspection toggles (#200).

    **Test steps:**

    * gather every action across the widget's toolbars
    * verify the log dock's toggle action is among them
    """
    actions = {action for toolbar in widget.findChildren(QToolBar) for action in toolbar.actions()}
    assert log_dock(widget).toggleViewAction() in actions


def test_the_log_dock_hosts_its_widget_directly_not_in_a_scroll_area(widget: DocumentWidget) -> None:
    """The log dock's own table already manages its header and rows -- an outer scroll area would drag
    that header along with the rows instead (#305).

    **Test steps:**

    * verify the dock's content is parented directly on the dock, with no scroll area between them
    """
    assert log_dock(widget).widget().parentWidget() is log_dock(widget)


def test_the_log_dock_has_a_minimum_height_a_splitter_drag_cant_cross(widget: DocumentWidget) -> None:
    """A squeezed log dock still reads, rather than shrinking to a sliver.

    **Test steps:**

    * verify the dock's own minimum size hint reports the configured floor
    """
    assert log_dock(widget).minimumSizeHint().height() == LOG_DOCK_MIN_HEIGHT


def test_adding_the_log_dock_leaves_the_main_viewer_current(widget: DocumentWidget) -> None:
    """The main viewer stays the current tab, though the log dock was stacked in after it (#200).

    **Test steps:**

    * verify the first viewer dock is the current tab
    """
    viewer_docks = widget.sub_docks._DocumentSubDocks__viewer_docks  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert next(iter(viewer_docks.values())).isCurrentTab()


def test_the_log_surface_shows_only_records_about_this_resource(
    saved_widget: DocumentWidget, scoped_logger: logging.Logger, qtbot: QtBot
) -> None:
    """It is the log *of this resource*: not another's records, and not the app's unscoped ones (#200).

    A reader who wants those has the window's own log dock.

    **Test steps:**

    * log one record under this document's path, one under another path, and one unscoped
    * verify only the first arrived
    """
    scoped_logger.info("about this resource", extra={LOG_SCOPE_ATTRIBUTE: saved_widget.model.path})
    scoped_logger.info("about a different resource", extra={LOG_SCOPE_ATTRIBUTE: Path("elsewhere.rehu")})
    scoped_logger.info("about nothing in particular")
    qtbot.wait(10)

    assert log_messages(saved_widget) == ["about this resource"]


def test_an_open_scope_places_a_record_without_the_call_site_saying_so(
    saved_widget: DocumentWidget, scoped_logger: logging.Logger, qtbot: QtBot
) -> None:
    """A record logged inside an open scope lands here without naming it -- the ambient placement.

    Which is what lets `rehuco_core`'s own logging reach a resource's surface without ever having heard
    of one.

    **Test steps:**

    * log inside ``LogScope.open`` on this document's path
    * verify the record arrived
    """
    with LogScope.open(saved_widget.model.path):
        scoped_logger.warning("logged inside an open scope")
    qtbot.wait(10)

    assert log_messages(saved_widget) == ["logged inside an open scope"]


def test_the_log_surface_replays_records_made_before_it_was_shown(
    qtbot: QtBot, saved_model: RehuDocumentModel, scoped_logger: logging.Logger
) -> None:
    """A conversion that happened before this dock was first opened is in it when it is (#200).

    **Test steps:**

    * log a record under a path, then build a widget for that document
    * verify the record was replayed into its surface
    """
    scoped_logger.error("logged before this document was opened", extra={LOG_SCOPE_ATTRIBUTE: saved_model.path})

    widget = DocumentWidget(saved_model)
    qtbot.addWidget(widget)

    assert log_messages(widget) == ["logged before this document was opened"]


def test_a_renamed_resource_keeps_its_history_and_follows_its_new_path(
    saved_widget: DocumentWidget, scoped_logger: logging.Logger, qtbot: QtBot
) -> None:
    """A rename moves the thing this surface is the log of, so the sink follows the new path (#200).

    The rows already shown stay: they are this resource's own history, and the resource was renamed
    rather than replaced. Without the re-attach the dock would go quiet exactly when the document is
    busiest.

    **Test steps:**

    * log under the old path, then change the model's path
    * log under the new path
    * verify both records are shown, in order
    """
    old_path = saved_widget.model.path
    assert old_path is not None
    scoped_logger.info("before the rename", extra={LOG_SCOPE_ATTRIBUTE: old_path})
    qtbot.wait(10)

    saved_widget.model.path = old_path.with_name("renamed.rehu")
    scoped_logger.info("after the rename", extra={LOG_SCOPE_ATTRIBUTE: saved_widget.model.path})
    qtbot.wait(10)

    assert log_messages(saved_widget) == ["before the rename", "after the rename"]


def test_a_renamed_resource_stops_taking_the_old_paths_records(
    saved_widget: DocumentWidget, scoped_logger: logging.Logger, qtbot: QtBot
) -> None:
    """After a rename the old path is somebody else's business, not this resource's.

    **Test steps:**

    * change the model's path, then log under the *old* one
    * verify nothing arrived
    """
    old_path = saved_widget.model.path
    assert old_path is not None
    saved_widget.model.path = old_path.with_name("renamed.rehu")

    scoped_logger.info("about the path this document no longer has", extra={LOG_SCOPE_ATTRIBUTE: old_path})
    qtbot.wait(10)

    assert log_messages(saved_widget) == []


def test_a_document_with_no_path_yet_is_the_log_of_nothing(
    widget: DocumentWidget, scoped_logger: logging.Logger, qtbot: QtBot
) -> None:
    """A never-saved document has no scope to be the log of, so its surface attaches to nothing (#200).

    Nothing is logged *about* a resource that has no path: there is no key for a record to carry, and
    attaching under ``None`` would quietly make this surface a second app-wide log.

    **Test steps:**

    * over the never-saved sample model, log an unscoped record
    * verify the surface stayed empty
    """
    assert widget.model.path is None

    scoped_logger.info("about nothing in particular")
    qtbot.wait(10)

    assert log_messages(widget) == []


def test_a_first_save_gives_a_document_a_log_of_its_own(
    widget: DocumentWidget, scoped_logger: logging.Logger, qtbot: QtBot
) -> None:
    """Binding a path is what gives a never-saved document a log of its own (#200).

    **Test steps:**

    * give the never-saved model a path
    * log under it
    * verify the record arrived
    """
    widget.model.path = LOG_DOCUMENT_PATH

    scoped_logger.info("about it, now that it has a path", extra={LOG_SCOPE_ATTRIBUTE: LOG_DOCUMENT_PATH})
    qtbot.wait(10)

    assert log_messages(widget) == ["about it, now that it has a path"]


def test_a_resource_losing_its_path_becomes_the_log_of_nothing_again(
    saved_widget: DocumentWidget, scoped_logger: logging.Logger, qtbot: QtBot
) -> None:
    """A path cleared back to nothing detaches the surface rather than leaving it on the old path.

    The mirror of the first-save case: what a surface is the log *of* follows the model's path in both
    directions, so a document that no longer has one is the log of nothing rather than of wherever it
    used to be.

    **Test steps:**

    * clear the model's path
    * log under the path it used to have
    * verify nothing arrived
    """
    old_path = saved_widget.model.path
    assert old_path is not None

    saved_widget.model.path = None

    scoped_logger.info("about the path it used to have", extra={LOG_SCOPE_ATTRIBUTE: old_path})
    qtbot.wait(10)

    assert log_messages(saved_widget) == []


def test_the_log_surface_takes_the_configured_resource_limit(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """Every resource surface is capped at the one configured per-resource limit (#200).

    **Test steps:**

    * set the resource limit before the widget is built
    * verify the surface took it
    """
    shared_logs_settings().resource_limit = 33

    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    assert widget.log_widget.limit == 33


def test_the_resource_limit_is_held_down_to_the_app_limit(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """A resource surface is never promised more than the bridge itself keeps (#200).

    The bridge's cache is also its queue, so entries beyond the app-wide limit were dropped before they
    could reach here.

    **Test steps:**

    * set a resource limit above the app limit
    * verify the surface took the app limit instead
    """
    shared_logs_settings().app_limit = 50
    shared_logs_settings().resource_limit = 5000

    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    assert widget.log_widget.limit == 50


def test_changing_the_resource_limit_re_caps_an_open_surface(widget: DocumentWidget) -> None:
    """A limit changed in the settings dialog reaches a resource's dock that is already open.

    **Test steps:**

    * change the shared resource limit
    * verify the open surface re-capped
    """
    shared_logs_settings().resource_limit = 12

    assert widget.log_widget.limit == 12


def test_raising_the_app_limit_lifts_a_clamped_resource_surface(widget: DocumentWidget) -> None:
    """Raising the app limit gives a clamped resource surface the number it was already asked for.

    Which is why both limits' change signals are watched: the per-resource number need not have changed
    at all for what applies here to.

    **Test steps:**

    * clamp the surface by asking for more than the app limit
    * raise the app limit past it
    * verify the surface took the per-resource number
    """
    shared_logs_settings().app_limit = 40
    shared_logs_settings().resource_limit = 100
    assert widget.log_widget.limit == 40

    shared_logs_settings().app_limit = 400

    assert widget.log_widget.limit == 100


def test_a_resource_limit_of_zero_leaves_the_surface_uncapped(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """Zero reaches the surface as no cap at all, not as the app limit it would otherwise clamp to (#236).

    **Test steps:**

    * ask for everything, under an app limit that would clamp a number
    * verify the surface took no cap
    """
    shared_logs_settings().app_limit = 50
    shared_logs_settings().resource_limit = 0

    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    assert widget.log_widget.limit is None


def test_asking_for_everything_stops_an_open_surface_trimming(widget: DocumentWidget) -> None:
    """A dock already open takes the change, like any other change to either limit (#236).

    **Test steps:**

    * cap the open surface low, then ask for everything
    * verify it is uncapped
    """
    shared_logs_settings().resource_limit = 2
    assert widget.log_widget.limit == 2

    shared_logs_settings().resource_limit = 0

    assert widget.log_widget.limit is None


def test_a_number_after_everything_caps_an_open_surface_again(widget: DocumentWidget) -> None:
    """Going back to a number trims the surface there and then, not at the next restart (#236).

    The path worth covering: a buffer with no length to trim to has to become one that has it.

    **Test steps:**

    * ask for everything and fill the surface past a number
    * set that number
    * verify the surface trimmed at once
    """
    shared_logs_settings().resource_limit = 0
    widget.log_widget.handle_log_records(
        [
            LogEntry(
                logging.LogRecord("test", logging.INFO, __file__, 1, f"note {serial}", None, None),
                f"note {serial}",
                (),
                serial,
            )
            for serial in range(5)
        ]
    )

    shared_logs_settings().resource_limit = 2

    assert widget.log_widget.model.rowCount() == 2


def test_the_log_surfaces_filters_ride_the_documents_saved_layout(widget: DocumentWidget) -> None:
    """Which bands this resource's log shows is persisted with its dock layout, by protocol (#200).

    No new state key: the surface satisfies `StatefulWidget` and carries an object name, so its log
    dock's layout entry carries it the same way the path editor's dock carries its expand state (#102).

    **Test steps:**

    * hide a band and save the document's state; verify the log dock's entry, and no other, carries it
    * restore it into a fresh widget over the same model
    * verify the band came back hidden
    """
    source_ui = widget.log_widget._LogWidget__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    source_ui.show_debugs_action.setChecked(False)
    state = widget.save_state()
    assert docks_carrying(state, widget.log_widget.objectName()) == [dock_holding(widget, widget.log_widget)]

    restored = DocumentWidget(widget.model)
    restored.restore_state(state)

    restored_ui = restored.log_widget._LogWidget__ui  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert not restored_ui.show_debugs_action.isChecked()


def test_a_layout_from_another_dock_set_restores_and_reattaches_what_it_never_named(
    widget: DocumentWidget, refimages_widget: DocumentWidget, qtbot: QtBot
) -> None:
    """A layout written against a different dock set restores (#320, #102): a named dock that isn't built
    is skipped, and a built dock the layout never named is put back hidden into the Description View's
    area -- so its next toggle opens it docked there, not floating.

    **Test steps:**

    * restore a reference pack's layout (naming Content Images) onto a tutorial; verify it restored
    * restore a tutorial's layout (never naming it) onto a pack whose Content Images is open; verify it
      restored, the dock is closed and sits in the Description View's area, and toggling it on shows it
      docked beside Description View rather than floating
    """
    pack_blob = refimages_widget.save_layout_state()
    tutorial_blob = widget.save_layout_state()
    assert widget.restore_state(pack_blob) is True

    content_images = content_images_dock(refimages_widget)
    content_images.toggleView(True)
    assert refimages_widget.restore_state(tutorial_blob) is True

    description = refimages_widget.sub_docks._DocumentSubDocks__viewer_docks[VIEWER_DESCRIPTION_TAB]  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert content_images.isClosed()
    assert content_images.dockAreaWidget() is description.dockAreaWidget()  # pylint: disable=no-member
    content_images.toggleView(True)
    qtbot.wait(1)
    assert not content_images.isFloating()
    assert content_images.dockAreaWidget() is description.dockAreaWidget()  # pylint: disable=no-member


# endregion


# region checksum actions (#204)


def test_a_document_built_with_no_queue_offers_no_checksum_actions(widget: DocumentWidget) -> None:
    """Neither action exists where there is nothing to put a gigabyte-scale hash on.

    **Test steps:**

    * check the widget the plain fixture builds has no checksum pair
    """
    assert widget.checksum_actions is None


def test_the_toolbar_carries_the_checking_action_and_reaches_the_other(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """Given a queue, the main checking action sits on the toolbar and carries the other as its menu.

    **Test steps:**

    * build a widget over a real queue
    * check the toolbar carries Verify Old and Generate, and that Verify All hangs off the first
    """
    queue = TaskQueue()
    widget = DocumentWidget(model, task_queue=queue)
    qtbot.addWidget(widget)
    try:
        actions = widget.checksum_actions
        assert actions is not None
        toolbar = widget.findChildren(QToolBar)[0]
        assert actions.verify_old_action in toolbar.actions()
        assert actions.generate_action in toolbar.actions()
        assert actions.verify_action in cast(QMenu, actions.verify_old_action.menu()).actions()
    finally:
        widget.detach()
        queue.shutdown()


def test_a_checksum_finding_lands_in_the_inline_strip(
    qtbot: QtBot, mocker: MockerFixture, model: RehuDocumentModel
) -> None:
    """A run's summary reports through the same banner every other finding uses (#94).

    **Test steps:**

    * run a verify reporting a mismatch, through a real queue
    * verify the banner shows the summary, on a row marked ``warning``
    """
    mocker.patch.object(Path, "exists", autospec=True, return_value=True)
    mocker.patch(
        "rehuco_core.checksum_jobs.verify_checksums",
        return_value=ChecksumReport(statuses={"lesson1.mp4": "mismatched"}),
    )
    model.path = TARGET_PATH
    queue = TaskQueue()
    widget = DocumentWidget(model, task_queue=queue)
    qtbot.addWidget(widget)
    actions = widget.checksum_actions
    assert actions is not None
    try:
        with qtbot.waitSignal(actions.finding_changed, timeout=WAIT_TIMEOUT_MS):
            actions.verify_action.trigger()
        strip = banner(widget)
        texts = {row.text for row in strip.rows}
        severities = {row.property("severity") for row in strip.findChildren(QWidget)}
    finally:
        widget.detach()
        queue.shutdown()

    assert "Checksums verified: 1 mismatched." in texts
    assert "warning" in severities


def test_a_checksum_run_not_yet_over_is_told_in_the_inline_strip(
    qtbot: QtBot, mocker: MockerFixture, model: RehuDocumentModel
) -> None:
    """A press of Verify is answered in the banner while the run has not ended (#766).

    **Test steps:**

    * trigger a verify, through a real queue, and hold it inside its call
    * verify the banner says the run is running
    * let it end and verify the banner no longer does
    """
    reached, release = Event(), Event()

    def verify(*_args: object, **_kwargs: object) -> ChecksumReport:
        reached.set()
        release.wait(WAIT_TIMEOUT_MS / 1000)
        return ChecksumReport()

    mocker.patch.object(Path, "exists", autospec=True, return_value=True)
    mocker.patch("rehuco_core.checksum_jobs.verify_checksums", side_effect=verify)
    model.path = TARGET_PATH
    queue = TaskQueue()
    widget = DocumentWidget(model, task_queue=queue)
    qtbot.addWidget(widget)
    actions = widget.checksum_actions
    assert actions is not None
    try:
        actions.verify_action.trigger()
        assert reached.wait(WAIT_TIMEOUT_MS / 1000)
        qtbot.waitUntil(
            lambda: "Verify checksums is running." in {row.text for row in banner(widget).rows},
            timeout=WAIT_TIMEOUT_MS,
        )
        release.set()
        qtbot.waitUntil(lambda: not actions.scheduled, timeout=WAIT_TIMEOUT_MS)
        texts = {row.text for row in banner(widget).rows}
    finally:
        release.set()
        widget.detach()
        queue.shutdown()

    assert "Verify checksums is running." not in texts


def test_the_checksum_dock_toggle_carries_its_own_icon(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """The per-file checksum dock's toggle is themed from its own SVG, like the #111 pair (#244).

    **Test steps:**

    * build a widget over a real queue
    * verify the checksum dock's toggle action was themed from ``document_checksum.svg``
    """
    queue = TaskQueue()
    widget = DocumentWidget(model, task_queue=queue)
    qtbot.addWidget(widget)
    try:
        dock = widget.sub_docks._DocumentSubDocks__checksum_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access
        assert dock is not None
        icon = dock.toggleViewAction().icon()
        assert icon.cacheKey() == themed_svg_icon(CHECKSUM_ICON_RESOURCE).cacheKey()
    finally:
        widget.detach()
        queue.shutdown()


def test_the_checksum_dock_hosts_its_view_directly_not_in_a_scroll_area(qtbot: QtBot, model: RehuDocumentModel) -> None:
    """The checksum dock's own table already manages its header and rows -- an outer scroll area would
    drag that header and the summary label along with the rows instead (#305).

    **Test steps:**

    * build a widget over a real queue
    * verify the dock's content is parented directly on the dock, with no scroll area between them
    """
    queue = TaskQueue()
    widget = DocumentWidget(model, task_queue=queue)
    qtbot.addWidget(widget)
    try:
        dock = widget.sub_docks._DocumentSubDocks__checksum_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access
        assert dock is not None
        assert dock.widget().parentWidget() is dock
    finally:
        widget.detach()
        queue.shutdown()


def test_the_checksum_dock_has_a_minimum_height_a_splitter_drag_cant_cross(
    qtbot: QtBot, model: RehuDocumentModel
) -> None:
    """A squeezed checksum dock still reads, rather than shrinking to a sliver.

    **Test steps:**

    * build a widget over a real queue
    * verify the dock's own minimum size hint reports the configured floor
    """
    queue = TaskQueue()
    widget = DocumentWidget(model, task_queue=queue)
    qtbot.addWidget(widget)
    try:
        dock = widget.sub_docks._DocumentSubDocks__checksum_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access
        assert dock is not None
        assert dock.minimumSizeHint().height() == CHECKSUM_DOCK_MIN_HEIGHT
    finally:
        widget.detach()
        queue.shutdown()


# endregion


# region default layout (#62)


def test_apply_default_layout_action_is_on_the_toolbar_with_its_icon_and_tooltip(widget: DocumentWidget) -> None:
    """The apply action sits on the toolbar, themed from its own SVG, with the tooltip promised (#62).

    **Test steps:**

    * build a plain widget
    * verify the apply action is on its toolbar, themed from ``document_default_layout.svg``, and
      carries the expected tooltip
    """
    action = widget.sub_docks._DocumentSubDocks__apply_default_layout_action  # type: ignore[attr-defined]  # pylint: disable=protected-access
    toolbar = widget.findChildren(QToolBar)[0]
    assert action in toolbar.actions()
    assert action.toolTip() == APPLY_DEFAULT_LAYOUT_TOOLTIP
    assert action.icon().cacheKey() == themed_svg_icon(DEFAULT_LAYOUT_ICON_RESOURCE).cacheKey()


def test_apply_default_layout_action_closes_the_toolbar_behind_the_dock_toggles(widget: DocumentWidget) -> None:
    """The apply action is the toolbar's last action, pushed to the far end by a stretch, and the dock
    toggles sit behind a separator ahead of it (#62; #311 moved the toggles behind the document actions
    and the layout button to the end; the type badge leads the toolbar instead, #309's own follow-up --
    a trailing widget went invisible forever on a session-restored document, a confirmed Qt/
    ``QToolBarLayout`` quirk, and leading position also gives it space priority over the dock toggles
    when a narrow pane squeezes the bar into its own overflow).

    **Test steps:**

    * build a plain widget
    * verify the apply action is last, and the item before it is a ``ToolBarStretch``
    * verify the run between the separator and the stretch is dock toggles -- checkable, nothing else
    """
    action = widget.sub_docks._DocumentSubDocks__apply_default_layout_action  # type: ignore[attr-defined]  # pylint: disable=protected-access
    toolbar = widget.findChildren(QToolBar)[0]
    actions = toolbar.actions()
    assert actions[-1] is action
    assert isinstance(toolbar.widgetForAction(actions[-2]), ToolBarStretch)
    separator_index = next(index for index, entry in enumerate(actions) if entry.isSeparator())
    toggles = actions[separator_index + 1 : -2]
    assert toggles, "the dock toggles are expected between the separator and the stretch"
    assert all(toggle.isCheckable() for toggle in toggles)


def test_the_type_badge_leads_the_toolbar(widget: DocumentWidget) -> None:
    """The resource's type badge leads the toolbar (#309), showing the model's current type in the
    plugin's declared color -- first in add order, not merely first in visual position, so a squeezed
    toolbar drops its trailing actions into overflow before ever touching this one.

    **Test steps:**

    * build a widget over a tutorial model
    * verify the toolbar's first action carries a ``TypeBadge`` showing the tutorial type in its plugin color
    """
    toolbar = widget.findChildren(QToolBar)[0]
    actions = toolbar.actions()
    badge = toolbar.widgetForAction(actions[0])
    assert isinstance(badge, TypeBadge)
    assert badge.text() == "Tutorial"
    tutorial_color = TUTORIAL_PLUGIN.color
    assert tutorial_color is not None and tutorial_color in badge.styleSheet()


def test_the_type_badge_follows_a_type_change(widget: DocumentWidget, model: RehuDocumentModel) -> None:
    """The toolbar badge re-labels live when the model's type changes -- it is bound to the model, not to
    a field a form rebuild would destroy (#309).

    **Test steps:**

    * build a widget, then switch the model's type
    * verify the toolbar badge follows
    """
    toolbar = widget.findChildren(QToolBar)[0]
    badge = toolbar.widgetForAction(toolbar.actions()[0])
    assert isinstance(badge, TypeBadge)

    model.resource_type = "reference_images"

    assert badge.text() == "Reference Images"


def test_the_type_badge_is_blank_for_an_empty_type(qtbot: QtBot, new_model: RehuDocumentModel) -> None:
    """A brand-new, type-less document shows an empty, unstyled toolbar badge (#309).

    Checked by text/style, not visibility: ``TypeBadge.on_type`` deliberately never toggles
    ``setVisible`` (see its own docstring) -- a session-restored document's badge, hidden and later
    re-shown before its window is ever shown, would otherwise stay invisible forever, a confirmed
    Qt/``QToolBarLayout`` quirk.

    **Test steps:**

    * build a widget over a not-yet-typed document
    * verify the toolbar badge shows no text and carries no stylesheet
    """
    widget = DocumentWidget(new_model)
    qtbot.addWidget(widget)
    toolbar = widget.findChildren(QToolBar)[0]
    badge = toolbar.widgetForAction(toolbar.actions()[0])
    assert isinstance(badge, TypeBadge)
    assert badge.text() == ""
    assert badge.styleSheet() == ""


def test_apply_default_layout_action_carries_the_save_and_reset_entries_as_its_menu(widget: DocumentWidget) -> None:
    """One toolbar button offers Apply, and reaches Save/Reset through its own menu (#62).

    **Test steps:**

    * build a plain widget
    * verify the apply action's menu holds exactly Save then Reset, by their labels
    """
    action = widget.sub_docks._DocumentSubDocks__apply_default_layout_action  # type: ignore[attr-defined]  # pylint: disable=protected-access
    menu = cast(QMenu, action.menu())
    assert [entry.text() for entry in menu.actions()] == [
        SAVE_DEFAULT_LAYOUT_LABEL.format(type="Tutorial"),
        RESET_DEFAULT_LAYOUT_LABEL.format(type="Tutorial"),
    ]


def test_the_save_and_reset_entries_follow_the_type(
    widget: DocumentWidget, model: RehuDocumentModel, new_widget: DocumentWidget
) -> None:
    """The two entries name the type whose default they touch and follow a switch (#320); a type-less
    document's name "(no type)" and are enabled like any other's (#354).

    **Test steps:**

    * switch the tutorial to a reference pack; verify both entries now name Reference Images
    * verify a brand-new, type-less document's entries name "(no type)" and are enabled
    """
    menu = cast(QMenu, widget.sub_docks._DocumentSubDocks__apply_default_layout_action.menu())  # type: ignore[attr-defined]  # pylint: disable=protected-access

    model.resource_type = "reference_images"

    assert [entry.text() for entry in menu.actions()] == [
        SAVE_DEFAULT_LAYOUT_LABEL.format(type="Reference Images"),
        RESET_DEFAULT_LAYOUT_LABEL.format(type="Reference Images"),
    ]
    new_menu = cast(QMenu, new_widget.sub_docks._DocumentSubDocks__apply_default_layout_action.menu())  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert [entry.text() for entry in new_menu.actions()] == [
        SAVE_DEFAULT_LAYOUT_LABEL.format(type=NO_TYPE_LABEL),
        RESET_DEFAULT_LAYOUT_LABEL.format(type=NO_TYPE_LABEL),
    ]
    assert all(entry.isEnabled() for entry in new_menu.actions())


def test_save_current_layout_as_default_writes_the_current_layout(widget: DocumentWidget) -> None:
    """Triggering Save records this document's current dock layout as its type's default, and no
    other type's (#62, #320).

    **Test steps:**

    * toggle the On Disk dock visible (off by default)
    * trigger Save
    * verify the tutorial default now holds this document's current layout-only state, and it is the
      only type with one
    """
    on_disk_dock(widget).toggleView(True)

    widget.sub_docks._DocumentSubDocks__save_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert shared_default_layout_settings().states == {TUTORIAL_PLUGIN.key: widget.save_layout_state()}


def test_the_saved_default_is_layout_only(widget: DocumentWidget) -> None:
    """The default excludes per-widget state and the thumbnail-row choice -- both are per-``.rehu``
    view state by design (#25, #161), and a default must not promote one document's into every
    other's (#62).

    **Test steps:**

    * expand the location editor (so this document has widget state to leak), then trigger Save
    * verify no dock entry of the stored layout carries any state, and there is no image-strip entry
    """
    location_editor(widget).expanded = True
    widget.sub_docks._DocumentSubDocks__save_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    stored = shared_default_layout_settings().state_for(TUTORIAL_PLUGIN.key)
    entries = saved_dock_entries(stored)
    assert entries
    assert not [name for name, entry in entries.items() if "state" in entry]
    assert STATE_IMAGE_STRIP_VISIBLE_KEY not in cbor2.loads(stored)


def test_reset_default_layout_clears_only_its_types_default(widget: DocumentWidget) -> None:
    """Triggering Reset clears the default saved for this document's type and leaves every other
    type's alone (#62, #320).

    **Test steps:**

    * seed a tutorial default and a reference-images one
    * trigger Reset on the tutorial
    * verify the tutorial default is gone and the reference-images one untouched
    """
    settings = shared_default_layout_settings()
    settings.states[TUTORIAL_PLUGIN.key] = widget.save_layout_state()  # pylint: disable=unsupported-assignment-operation
    settings.states[REFERENCE_IMAGES_PLUGIN.key] = b"pack blob"  # pylint: disable=unsupported-assignment-operation

    widget.sub_docks._DocumentSubDocks__reset_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert settings.states == {REFERENCE_IMAGES_PLUGIN.key: b"pack blob"}


def test_apply_default_layout_restores_the_saved_default(widget: DocumentWidget) -> None:
    """Triggering Apply restores the shared default layout when one is set (#62).

    **Test steps:**

    * toggle the On Disk dock visible and save that as the default
    * hide it again, then trigger Apply
    * verify the dock is visible again, matching the saved default
    """
    on_disk_dock(widget).toggleView(True)
    shared_default_layout_settings().states[TUTORIAL_PLUGIN.key] = widget.save_layout_state()  # pylint: disable=unsupported-assignment-operation
    on_disk_dock(widget).toggleView(False)

    widget.sub_docks._DocumentSubDocks__apply_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert on_disk_dock(widget).toggleViewAction().isChecked() is True


def test_apply_default_layout_never_reads_another_types_default(
    widget: DocumentWidget, refimages_widget: DocumentWidget
) -> None:
    """A tutorial's Apply reads the tutorial default and nothing else: with only a reference-images
    default saved it falls back to as-built, since there is no inheritance across types (#320).

    **Test steps:**

    * save a reference-images default with On Disk visible
    * toggle the tutorial's On Disk visible, then trigger its Apply
    * verify the tutorial's On Disk is hidden again -- as-built, not the pack's default
    """
    on_disk_dock(refimages_widget).toggleView(True)
    refimages_widget.sub_docks._DocumentSubDocks__save_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert set(shared_default_layout_settings().states) == {REFERENCE_IMAGES_PLUGIN.key}
    on_disk_dock(widget).toggleView(True)

    widget.sub_docks._DocumentSubDocks__apply_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert on_disk_dock(widget).toggleViewAction().isChecked() is False


def test_apply_default_layout_falls_back_to_the_as_built_layout_when_none_is_saved(widget: DocumentWidget) -> None:
    """With no default ever saved, Apply resets this document to its own as-built layout (#62).

    An empty shared default must not be a no-op: `restore_state` itself treats an empty blob as
    "nothing to restore" and leaves the current layout untouched, which is not what the action promises.

    **Test steps:**

    * toggle the On Disk dock visible (off by default) with no shared default ever saved
    * trigger Apply
    * verify the dock is hidden again, matching the widget's own as-built layout
    """
    on_disk_dock(widget).toggleView(True)
    assert not shared_default_layout_settings().states

    widget.sub_docks._DocumentSubDocks__apply_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert on_disk_dock(widget).toggleViewAction().isChecked() is False


def test_apply_default_layout_falls_back_when_the_saved_default_is_stale(widget: DocumentWidget) -> None:
    """A default whose layout is not one this build reads must not turn Apply into a silent no-op (#62).

    ``restore_state`` rejects such a default and returns ``False``; without the fallback keying on that
    return, a non-empty-but-stale default -- what every default saved before #102 is, an opaque QtAds
    blob -- would leave the button doing nothing, forever, with no way to tell why.

    **Test steps:**

    * seed the shared default with this widget's own layout, its dock layout swapped for an old QtAds blob
    * toggle the On Disk dock visible (off as-built), then trigger Apply
    * verify the dock is hidden again -- the as-built fallback ran, not the stale blob
    """
    payload = cbor2.loads(widget.save_layout_state())
    payload["dock_manager"] = b"an opaque QtAds blob from before #102"
    shared_default_layout_settings().states[TUTORIAL_PLUGIN.key] = cbor2.dumps(payload)  # pylint: disable=unsupported-assignment-operation
    on_disk_dock(widget).toggleView(True)

    widget.sub_docks._DocumentSubDocks__apply_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert on_disk_dock(widget).toggleViewAction().isChecked() is False


def test_the_type_less_default_is_saved_reset_and_applied_like_any_types(new_widget: DocumentWidget) -> None:
    """ "(no type)" is a layout the user owns (#354): Save writes it under the empty type and no other,
    Apply restores it, and after Reset Apply falls back to the type-less as-built -- the Main Editor
    alone, not the reader build.

    **Test steps:**

    * open Main View beside the Main Editor and trigger Save; verify only the empty type holds a default
    * hide Main View, trigger Apply; verify it is open again
    * trigger Reset, then Apply; verify no default is held and the Main Editor is alone again
    """
    new_widget.toggle_action(VIEWER_MAIN_TAB).trigger()
    new_widget.sub_docks._DocumentSubDocks__save_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert shared_default_layout_settings().states == {"": new_widget.save_layout_state()}

    new_widget.toggle_action(VIEWER_MAIN_TAB).trigger()
    new_widget.sub_docks._DocumentSubDocks__apply_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert open_field_tabs(new_widget) == [VIEWER_MAIN_TAB, EDITOR_MAIN_TAB]

    new_widget.sub_docks._DocumentSubDocks__reset_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    new_widget.sub_docks._DocumentSubDocks__apply_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert not shared_default_layout_settings().states
    assert open_field_tabs(new_widget) == [EDITOR_MAIN_TAB]


def test_a_saved_type_less_default_is_what_the_next_new_document_opens_with(
    new_widget: DocumentWidget, qtbot: QtBot
) -> None:
    """A new document opened with no stored layout adopts the saved "(no type)" default (#354).

    **Test steps:**

    * open On Disk on one type-less document and save that as the default
    * build a second type-less document and adopt no stored layout
    * verify its On Disk is open
    """
    on_disk_dock(new_widget).toggleView(True)
    new_widget.sub_docks._DocumentSubDocks__save_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    second = DocumentWidget(RehuDocumentModel.create_new(TARGET_PATH))
    qtbot.addWidget(second)
    second.adopt_layout(None)

    assert on_disk_dock(second).toggleViewAction().isChecked() is True


# endregion


# region the images dock over a legacy .tc (#292)

TC_IMAGES: Final = [Path("/fake/cover.jpg"), Path("/fake/info-01.jpg")]
"""What a mocked ``.tc`` directory holds: pattern-matched images, none of them numbered yet."""


def legacy_over_images(mocker: MockerFixture, qtbot: QtBot) -> tuple[DocumentWidget, RehuDocumentModel]:
    """A widget over a legacy ``.tc`` whose directory holds :data:`TC_IMAGES`.

    Built here rather than off the ``legacy_widget`` fixture because both listers have to be mocked
    *before* the model builds its scanner.

    :param mocker: pytest-mock fixture.
    :param qtbot: pytest-qt fixture, which takes ownership of the widget.
    :returns: the widget and the model under it.
    """
    mocker.patch("rehuco_agent.documents.rehu_document_model.scan_rehu_screenshot_files", return_value=[])
    mocker.patch("rehuco_agent.documents.rehu_document_model.scan_unconverted_screenshots", return_value=TC_IMAGES)
    model = RehuDocumentModel(
        RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}, TC_PATH, legacy_tc=True)
    )
    widget = DocumentWidget(model)
    qtbot.addWidget(widget)
    return widget, model


def check_column_flags(selector: ImageSelector, row: int) -> Qt.ItemFlag:
    """The curation check box's flags on one row -- what says whether it may still be curated.

    :param selector: the images dock's selector.
    :param row: the row to read.
    :returns: the check cell's flags.
    """
    view = selector.findChild(QTreeView)
    assert isinstance(view, QTreeView)
    model = view.model()
    assert model is not None
    return model.flags(model.index(row, CHECK_COLUMN))


def test_a_legacy_tc_keeps_its_images_dock_while_the_other_editors_lock(mocker: MockerFixture, qtbot: QtBot) -> None:
    """A ``.tc``'s images are what its conversion is about to act on, so the dock stays (#292).

    Every other editor surface locks whole, exactly as before -- being lock-aware is the images
    tab's exemption, not a hole in the lock.

    **Test steps:**

    * build a widget over a legacy ``.tc``
    * verify the curation editor is enabled and every plain editor is not
    """
    widget, _model = legacy_over_images(mocker, qtbot)

    assert image_selector(widget).isEnabled() is True
    editors = find_on_surfaces(widget, QLineEdit)
    assert editors
    assert all(not editor.isEnabled() for editor in editors)


def test_a_legacy_tc_lists_its_pattern_matched_images_and_previews_the_selection(
    mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The dock is a *view* of the un-converted resource: every matched image is a row (#281, #292).

    **Test steps:**

    * build a widget over a legacy ``.tc`` whose directory holds two pattern-matched images
    * select the second row
    * verify both are listed and the preview reports that image's dimensions
    """
    mocker.patch(
        "rehuco_agent.fields.widgets.image_selector.read_preview",
        return_value=QImage(320, 180, QImage.Format.Format_RGB32),
    )
    widget, _model = legacy_over_images(mocker, qtbot)
    selector = image_selector(widget)

    selector.set_current_index(1)

    assert selector.screenshot_paths() == TC_IMAGES
    overlay = selector._ImageSelector__size_overlay  # type: ignore[attr-defined]  # pylint: disable=protected-access
    qtbot.waitUntil(lambda: overlay.text() == "320 x 180")


def test_a_legacy_tc_refuses_every_edit_its_images_dock_would_make(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Nothing here may move, remove or hide a file the conversion has not named yet (#292).

    **Test steps:**

    * build a widget over a legacy ``.tc``
    * verify the selector is read-only and its check boxes are neither checkable nor enabled
    """
    widget, _model = legacy_over_images(mocker, qtbot)
    selector = image_selector(widget)

    assert selector.read_only is True
    flags = check_column_flags(selector, 0)
    assert not flags & Qt.ItemFlag.ItemIsUserCheckable
    assert not flags & Qt.ItemFlag.ItemIsEnabled


def test_converting_in_place_hands_the_images_dock_back(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The lock drops on conversion without a reload, and so does the dock's read-only state (#292).

    **Test steps:**

    * build a widget over a legacy ``.tc`` and mock the core conversion to return an unlocked document,
      whose directory then lists the images numbered -- what a conversion leaves behind, and the only
      rows with a check box to hand back (#370)
    * trigger a convert action for real
    * verify the same selector is editable again, check boxes included
    """
    widget, model = legacy_over_images(mocker, qtbot)
    selector = image_selector(widget)
    converted = RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}, TARGET_PATH)
    converts_to(mocker, converted)
    mocker.patch("rehuco_agent.documents.rehu_document_model.scan_rehu_screenshot_files", return_value=SCREENSHOTS)
    mocker.patch("rehuco_agent.documents.rehu_document_model.scan_unconverted_screenshots", return_value=[])
    keep_backups = widget.sub_docks._DocumentSubDocks__convert_keep_backups_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    keep_backups.trigger()

    assert model.locked is False
    assert selector.read_only is False
    assert check_column_flags(selector, 0) & Qt.ItemFlag.ItemIsUserCheckable


def test_a_rehu_documents_images_dock_is_an_editor_as_before(widget: DocumentWidget) -> None:
    """An unlocked document is untouched by any of this (#292).

    **Test steps:**

    * build a widget over the sample ``.rehu`` model
    * verify its curation editor is not read-only
    """
    assert image_selector(widget).read_only is False


def after_conversion_column(selector: ImageSelector) -> tuple[bool, list[str]]:
    """Whether the *After conversion* column is showing, and what each row says in it (#293).

    :param selector: the images dock's selector.
    :returns: ``(visible, cell texts in row order)``.
    """
    view = selector.findChild(QTreeView)
    assert isinstance(view, QTreeView)
    model = view.model()
    assert model is not None
    texts = [
        model.index(row, AFTER_CONVERSION_COLUMN).data(Qt.ItemDataRole.DisplayRole) for row in range(model.rowCount())
    ]
    return not view.isColumnHidden(AFTER_CONVERSION_COLUMN), texts


def test_a_legacy_tc_shows_what_conversion_would_do_to_each_image(mocker: MockerFixture, qtbot: QtBot) -> None:
    """The *After conversion* column is present over a ``.tc`` and reads each cell off the plan (#293).

    The text lister is mocked with a known collision, so what is asserted is that the dock shows the
    plan's answer verbatim -- one source, so the column cannot disagree with what Convert then does.

    **Test steps:**

    * mock the conversion-text lister to rename ``cover.jpg`` and keep ``info-01.jpg`` for a collision
    * build a widget over a legacy ``.tc`` listing those two images
    * verify the column is visible and its two cells are the names the plan gives -- the new one, and
      the kept file's own
    """
    plan = {
        "cover.jpg": AfterConversion("info00.jpg"),
        "info-01.jpg": AfterConversion("info-01.jpg", "slot 01 taken by sample-01.jpg"),
    }
    lister = mocker.patch("rehuco_agent.documents.rehu_document_model.scan_after_conversion", return_value=plan)
    widget, _model = legacy_over_images(mocker, qtbot)

    visible, texts = after_conversion_column(image_selector(widget))

    assert visible
    assert texts == ["info00.jpg", "info-01.jpg"]
    lister.assert_called_with(TC_PATH.parent, TC_PATH.stem, patterns=mocker.ANY)


def test_converting_in_place_removes_the_after_conversion_column(mocker: MockerFixture, qtbot: QtBot) -> None:
    """Once the conversion has run there is nothing left to predict, so the column goes with the lock (#293).

    **Test steps:**

    * build a widget over a legacy ``.tc`` with a mocked text lister, and verify the column is showing
    * mock the core conversion to return an unlocked document and trigger a convert action for real
    * verify the same selector no longer shows the column
    """
    mocker.patch(
        "rehuco_agent.documents.rehu_document_model.scan_after_conversion",
        return_value={"cover.jpg": AfterConversion("info00.jpg")},
    )
    widget, _model = legacy_over_images(mocker, qtbot)
    selector = image_selector(widget)
    assert after_conversion_column(selector)[0]
    converted = RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}, TARGET_PATH)
    converts_to(mocker, converted)
    keep_backups = widget.sub_docks._DocumentSubDocks__convert_keep_backups_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    keep_backups.trigger()

    assert after_conversion_column(selector) == (False, ["", ""])


def test_a_rehu_documents_images_dock_has_no_after_conversion_column(widget: DocumentWidget) -> None:
    """A ``.rehu`` has nothing left to convert, so the column is hidden (#293).

    **Test steps:**

    * build a widget over the sample ``.rehu`` model
    * verify the column is hidden
    """
    assert after_conversion_column(image_selector(widget))[0] is False


# endregion


# region the files dock over this resource's folder (#266)


def files_dock(widget: DocumentWidget) -> QtAds.CDockWidget:
    """Return the widget's private Files dock.

    :param widget: the document widget to inspect.
    :returns: the Files `CDockWidget`.
    """
    return widget.sub_docks._DocumentSubDocks__files_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_the_files_dock_exists_and_starts_hidden(widget: DocumentWidget) -> None:
    """This resource's folder browser is built, and hidden by default like the rest of the inspection
    set (#266).

    **Test steps:**

    * build a widget over the sample model
    * verify the dock hosts a `FilesView` and its toggle reports unchecked
    """
    assert isinstance(files_dock(widget).widget(), FilesView)
    assert files_dock(widget).toggleViewAction().isChecked() is False


def test_the_files_dock_exists_without_a_queue(widget: DocumentWidget) -> None:
    """Unlike the checksum dock, this one does not need one: a folder is a folder with no queue in
    sight, and only the row that would enqueue a verify goes quiet (#266).

    **Test steps:**

    * build a widget with no task queue (the default in this suite)
    * verify the dock is there while the checksum dock is not
    """
    assert widget.checksum_actions is None
    assert isinstance(files_dock(widget).widget(), FilesView)


def test_the_files_dock_toggle_is_on_the_toolbar_with_its_own_icon(widget: DocumentWidget) -> None:
    """Its toggle sits beside the other inspection toggles and is themed from its own SVG (#266).

    **Test steps:**

    * verify the toolbar carries the dock's toggle action
    * verify a handler on that action was built from the file-browser icon's bytes
    """
    action = files_dock(widget).toggleViewAction()
    toolbar = widget.findChildren(QToolBar)[0]

    assert action in toolbar.actions()

    assert action.icon().cacheKey() == themed_svg_icon(FILES_ICON_RESOURCE).cacheKey()


def test_the_files_dock_hosts_its_view_directly_not_in_a_scroll_area(widget: DocumentWidget) -> None:
    """The Files dock's own table already manages its header and rows -- an outer scroll area would
    drag that header and the summary label along with the rows instead (#305).

    **Test steps:**

    * verify the dock's content is parented directly on the dock, with no scroll area between them
    """
    assert files_dock(widget).widget().parentWidget() is files_dock(widget)


def test_the_files_dock_has_a_minimum_height_a_splitter_drag_cant_cross(widget: DocumentWidget) -> None:
    """A squeezed Files dock still reads, rather than shrinking to a sliver.

    **Test steps:**

    * verify the dock's own minimum size hint reports the configured floor
    """
    assert files_dock(widget).minimumSizeHint().height() == FILES_DOCK_MIN_HEIGHT


def test_another_resource_activated_in_the_browser_is_relayed_out(qtbot: QtBot, widget: DocumentWidget) -> None:
    """Opening a resource is the window's act, so the browser's request leaves this widget rather than
    being served here (#266).

    **Test steps:**

    * emit the browser's own activation
    * verify the widget re-emitted it with the same path
    """
    neighbor = Path("/fake/library/sculpting/other.rehu")
    view = files_dock(widget).widget()
    assert isinstance(view, FilesView)

    with qtbot.waitSignal(widget.record_activated, timeout=WAIT_TIMEOUT_MS) as relayed:
        view.record_activated.emit(neighbor)

    assert relayed.args == [neighbor]


def test_an_image_activated_in_the_browser_opens_against_the_folder(widget: DocumentWidget) -> None:
    """The browser's set, not the curated one (#266): it is a view of the folder, so a screenshot
    curated out of the lightbox is still openable from there.

    **Test steps:**

    * emit the browser's image activation with a set the curated one does not hold
    * verify the maximized viewer opened against exactly that set
    """
    view = files_dock(widget).widget()
    assert isinstance(view, FilesView)
    folder = [Path("/fake/library/sculpting/curated-out.jpg"), Path("/fake/library/sculpting/other00.jpg")]

    view.images_activated.emit(folder, folder[0])

    viewer = widget.sub_docks._DocumentSubDocks__image_viewer  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert viewer is not None
    assert type(viewer) is ImageLightbox  # pylint: disable=unidiomatic-typecheck  # read-only, #370
    assert lightbox_paths(viewer) == folder


def test_an_activation_carrying_anything_else_opens_no_viewer(widget: DocumentWidget) -> None:
    """The signal is typed ``object`` so Python objects marshal across the hop, which means the pair it
    carries is checked here rather than by Qt: a viewer opened over something that is not a list of
    paths would fail deep inside the viewer rather than at the one place that can tell.

    **Test steps:**

    * emit the browser's image activation with a payload that is not a set of paths
    * verify no viewer opened
    """
    view = files_dock(widget).widget()
    assert isinstance(view, FilesView)

    view.images_activated.emit(None, None)

    assert widget.sub_docks._DocumentSubDocks__image_viewer is None  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_a_viewer_the_document_opens_copies_out_under_the_document_id(qtbot: QtBot) -> None:
    """Every lightbox a document opens can take its image out (#395), named by the document's id.

    **Test steps:**

    * build a widget over a new document, which has an id, and open a folder viewer from the Files sub-dock
    * verify the viewer offers Copy and a drag, and what it stages is named by the id
    """
    document = RehuDocument.new(Path.cwd() / "fake" / "library" / "sculpting" / "info.rehu")
    widget = DocumentWidget(RehuDocumentModel(document))
    qtbot.addWidget(widget)
    view = files_dock(widget).widget()
    assert isinstance(view, FilesView)
    folder = [Path("/fake/library/sculpting/a.jpg")]

    view.images_activated.emit(folder, folder[0])

    viewer = widget.sub_docks._DocumentSubDocks__image_viewer  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert viewer is not None
    assert viewer.copy_action is not None
    assert viewer.drag_enabled()
    assert document.id
    assert widget.sub_docks._DocumentSubDocks__staging_origin() == document.id  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_a_legacy_document_names_what_it_copies_out_by_its_folder(legacy_widget: DocumentWidget) -> None:
    """A ``.tc`` has no id until converted (#395): an image taken out of it is named by the record's folder.

    **Test steps:**

    * ask the legacy widget what it names an image taken out of it by
    * verify the ``info.tc``'s folder name
    """
    origin = legacy_widget.sub_docks._DocumentSubDocks__staging_origin()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert origin == TC_PATH.parent.name


def test_a_curation_edit_does_not_re_point_a_folder_viewer(widget: DocumentWidget) -> None:
    """A viewer opened from the Files sub-dock shows the folder, and a curation edit says nothing about
    the folder -- re-pointing it at the strip's set would silently swap what the reader was looking at
    (#266, against #161's re-point of the curated route).

    **Test steps:**

    * open a viewer from the browser over a folder set
    * report a changed curated set, as unchecking a screenshot does
    * verify the viewer still shows the folder set, and that a viewer opened from the strip is still
      re-pointed
    """
    view = files_dock(widget).widget()
    assert isinstance(view, FilesView)
    folder = [Path("/fake/library/sculpting/a.jpg"), Path("/fake/library/sculpting/b.jpg")]
    curated = [Path("/fake/library/sculpting/info00.jpg")]

    view.images_activated.emit(folder, folder[0])
    widget.sub_docks._DocumentSubDocks__on_curated_images_changed(curated)  # type: ignore[attr-defined]  # pylint: disable=protected-access
    viewer = widget.sub_docks._DocumentSubDocks__image_viewer  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert viewer is not None
    assert type(viewer) is ImageLightbox  # pylint: disable=unidiomatic-typecheck  # read-only, #370
    assert lightbox_paths(viewer) == folder

    viewer.close()
    widget.sub_docks._DocumentSubDocks__on_image_activated(curated[0])  # type: ignore[attr-defined]  # pylint: disable=protected-access
    widget.sub_docks._DocumentSubDocks__on_curated_images_changed(folder)  # type: ignore[attr-defined]  # pylint: disable=protected-access
    strip_viewer = widget.sub_docks._DocumentSubDocks__image_viewer  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert strip_viewer is not None
    assert lightbox_paths(strip_viewer) == folder


# endregion


# region the Content Images dock over this resource's archives (#221)


def content_images_dock(widget: DocumentWidget) -> QtAds.CDockWidget:
    """Return the widget's private Content Images dock, which a reference pack has (#320).

    :param widget: the document widget to inspect.
    :returns: the Content Images `CDockWidget`.
    """
    dock = widget.sub_docks._DocumentSubDocks__content_images_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert dock is not None
    return dock


def content_images_view(widget: DocumentWidget) -> ContentImagesView:
    """Return the grid the Content Images dock hosts.

    :param widget: the document widget to inspect.
    :returns: the view.
    """
    panel = content_images_dock(widget).widget()
    assert isinstance(panel, ContentImagesPanel)
    return panel.view


def test_the_content_images_dock_exists_and_starts_hidden(refimages_widget: DocumentWidget) -> None:
    """The archives' browse surface is built for every document, hidden by default like the rest of
    the inspection set (#221).

    **Test steps:**

    * build a refimages_widget over the sample refimages_model
    * verify the dock hosts a `ContentImagesPanel` -- the grid over its status line -- named and
      titled, with its toggle unchecked
    """
    dock = content_images_dock(refimages_widget)

    assert isinstance(dock.widget(), ContentImagesPanel)
    assert isinstance(content_images_view(refimages_widget), ContentImagesView)
    assert dock.objectName() == CONTENT_IMAGES_DOCK_NAME
    assert dock.windowTitle() == CONTENT_IMAGES_DOCK_TITLE
    assert dock.toggleViewAction().isChecked() is False


def test_the_content_images_dock_toggle_is_on_the_toolbar_with_its_own_icon(refimages_widget: DocumentWidget) -> None:
    """Its toggle sits beside the other inspection toggles, after Files, themed from its own SVG (#221).

    **Test steps:**

    * verify the toolbar carries the dock's toggle right after the Files one
    * verify the toggle's icon was built from the content-images icon
    """
    action = content_images_dock(refimages_widget).toggleViewAction()
    actions = refimages_widget.findChildren(QToolBar)[0].actions()

    assert actions.index(action) == actions.index(files_dock(refimages_widget).toggleViewAction()) + 1
    assert action.icon().cacheKey() == themed_svg_icon(CONTENT_IMAGES_ICON_RESOURCE).cacheKey()


def test_the_content_images_dock_hosts_its_view_directly_with_a_floor(refimages_widget: DocumentWidget) -> None:
    """The grid manages its own scrolling, so no scroll area wraps it, and a splitter cannot squeeze the
    dock under its floor (#221).

    **Test steps:**

    * verify the view is parented directly on the dock and the dock's minimum height is the floor
    """
    dock = content_images_dock(refimages_widget)

    assert dock.widget().parentWidget() is dock
    assert dock.minimumSizeHint().height() == CONTENT_IMAGES_DOCK_MIN_HEIGHT


def test_the_content_images_dock_is_a_reference_packs_alone(
    qtbot: QtBot, widget: DocumentWidget, refimages_widget: DocumentWidget
) -> None:
    """The dock set is the common shell plus what the type declares (#320): a reference pack has
    Content Images, a tutorial has its player (#317), and a collection has neither: a tutorial and a collection have
    no Content Images dock nor its toolbar toggle.

    **Test steps:**

    * verify the declaration names Content Images for the reference-images type alone
    * verify the reference pack built the dock and a tutorial and a collection did not
    * verify no toggle on the tutorial's or the collection's toolbar carries the dock's title
    """
    assert type_dock_names(REFERENCE_IMAGES_PLUGIN.key) == {CONTENT_IMAGES_DOCK_NAME}
    assert type_dock_names(TUTORIAL_PLUGIN.key) == {PLAYER_DOCK_NAME, TREE_DOCK_NAME, NOTES_DOCK_NAME}
    assert type_dock_names(COLLECTION_PLUGIN.key) == frozenset()
    assert type_dock_names("") == frozenset()
    assert type_dock_names("daz3d") == frozenset()

    collection = DocumentWidget(RehuDocumentModel(RehuDocument({"type": "Collection", "sources": []})))
    qtbot.addWidget(collection)
    assert content_images_dock(refimages_widget).objectName() == CONTENT_IMAGES_DOCK_NAME
    for other in (widget, collection):
        assert other.sub_docks._DocumentSubDocks__content_images_dock is None  # type: ignore[attr-defined]  # pylint: disable=protected-access
        assert other.sub_docks._DocumentSubDocks__content_images_view is None  # type: ignore[attr-defined]  # pylint: disable=protected-access
        assert CONTENT_IMAGES_DOCK_NAME not in other._DocumentWidget__dock_manager.dockWidgetsMap()  # type: ignore[attr-defined]  # pylint: disable=protected-access
        titles = [action.text() for action in other.findChildren(QToolBar)[0].actions()]
        assert CONTENT_IMAGES_DOCK_TITLE not in titles


def test_a_document_with_no_content_images_dock_ignores_its_signals(widget: DocumentWidget) -> None:
    """The slots a Content Images dock feeds -- an activation, the clamp and banner settings -- are wired
    on every document, since the settings are process-wide, and do nothing on one whose type built no
    such dock (#320).

    **Test steps:**

    * on a tutorial, report a content-image activation and change the clamp and banner settings
    * verify no viewer opened and nothing raised
    """
    widget.sub_docks._DocumentSubDocks__on_content_image_activated(0)  # type: ignore[attr-defined]  # pylint: disable=protected-access
    settings = shared_image_viewer_settings()
    settings.content_rows_min_height = 90
    settings.content_banners = False

    assert widget.findChild(ImageLightbox) is None


def test_a_type_switch_swaps_the_types_own_docks_and_applies_no_layout(
    widget: DocumentWidget, model: RehuDocumentModel, refimages_widget: DocumentWidget
) -> None:
    """Switching a document's type swaps the type's own docks for the new type's, toolbar toggles
    included, and applies no layout (#320): a tutorial switched to a reference pack gains a hidden
    Content Images and its toggle ahead of the layout button, and switching back removes both --
    while On Disk, open before the switch, stays open both times, since re-laying out on a switch
    would disturb the very arrangement the switch was made from.

    **Test steps:**

    * save a reference-images default with Content Images visible, and open the tutorial's On Disk
    * switch the tutorial to a reference pack; verify Content Images exists hidden, its toggle sits
      right before the toolbar's stretch, and On Disk is still open
    * switch back to a tutorial; verify the dock, its toggle and its manager entry are gone, the
      toolbar reads as it did before, and On Disk is still open
    """
    content_images_dock(refimages_widget).toggleView(True)
    shared_default_layout_settings().states[REFERENCE_IMAGES_PLUGIN.key] = refimages_widget.save_layout_state()  # pylint: disable=unsupported-assignment-operation
    on_disk_dock(widget).toggleView(True)
    docks_before = sorted(widget._DocumentWidget__dock_manager.dockWidgetsMap())  # type: ignore[attr-defined]  # pylint: disable=protected-access
    toolbar = widget.findChildren(QToolBar)[0]
    toggles_before = [action.text() for action in toolbar.actions()]
    stretch = widget.sub_docks._DocumentSubDocks__toolbar_stretch_action  # type: ignore[attr-defined]  # pylint: disable=protected-access

    model.resource_type = "reference_images"

    toggle = content_images_dock(widget).toggleViewAction()
    assert toggle.isChecked() is False
    assert CONTENT_IMAGES_DOCK_NAME in widget._DocumentWidget__dock_manager.dockWidgetsMap()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    actions = toolbar.actions()
    assert actions.index(toggle) == actions.index(stretch) - 1
    assert on_disk_dock(widget).toggleViewAction().isChecked() is True

    model.resource_type = "tutorial"

    assert widget.sub_docks._DocumentSubDocks__content_images_dock is None  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert CONTENT_IMAGES_DOCK_NAME not in widget._DocumentWidget__dock_manager.dockWidgetsMap()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert toggle not in toolbar.actions()
    assert [action.text() for action in toolbar.actions()] == toggles_before
    assert sorted(widget._DocumentWidget__dock_manager.dockWidgetsMap()) == docks_before  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert on_disk_dock(widget).toggleViewAction().isChecked() is True


def test_a_resource_type_change_on_a_still_pending_placeholder_builds_no_type_dock(qtbot: QtBot) -> None:
    """A placeholder is typeless until its first read, so a resource-type change reaching the rebuild
    before that read is left alone rather than acting on a type nothing has confirmed yet (#66, #320).

    **Test steps:**

    * build a widget over a pending placeholder
    * change its resource type while still pending
    * verify no Content Images dock was built and the widget is still awaiting its real type
    """
    pending = RehuDocumentModel.create_pending(Path.cwd() / "fake" / "pack" / "info.rehu")
    widget = DocumentWidget(pending)
    qtbot.addWidget(widget)

    pending.resource_type = "reference_images"

    assert widget.sub_docks._DocumentSubDocks__content_images_dock is None  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert widget.sub_docks._DocumentSubDocks__awaiting_type is True  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_remove_type_docks_ignores_a_name_that_was_never_built(refimages_widget: DocumentWidget) -> None:
    """A name `__remove_type_docks` is asked to drop but never built is ignored, not an error (#320) --
    the docstring's own "ones not built are ignored", exercised directly since every type this build
    ships declares at most one dock of its own, so a real switch never offers this method more than one
    name to consider at a time.

    **Test steps:**

    * ask the reference pack's widget to remove a dock name it never built
    * verify its one real type dock is untouched
    """
    real_dock = content_images_dock(refimages_widget)

    refimages_widget.sub_docks._DocumentSubDocks__remove_type_docks(frozenset({"never_built"}))  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert refimages_widget.sub_docks._DocumentSubDocks__content_images_dock is real_dock  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_remove_type_docks_only_runs_the_content_images_cleanup_for_its_own_name(
    refimages_widget: DocumentWidget,
) -> None:
    """Removing a dock under a name other than Content Images' tears the dock down without touching the
    Content Images bookkeeping, and removing Content Images itself tolerates its model already being
    gone -- both exercised directly, for the reason above: today's one type dock never lets a real
    switch offer this method a second name, or a model already cleared, to react to (#320).

    **Test steps:**

    * register the reference pack's one real dock under a second, unrelated name too, and clear the
      model reference `__remove_type_docks` would otherwise tear down
    * remove both names in one call
    * verify neither name is tracked afterward and nothing raised
    """
    dock = content_images_dock(refimages_widget)
    refimages_widget.sub_docks._DocumentSubDocks__type_docks["unrelated_dock"] = dock  # type: ignore[attr-defined]  # pylint: disable=protected-access,unsupported-assignment-operation
    refimages_widget.sub_docks._DocumentSubDocks__content_images_model = None  # type: ignore[attr-defined]  # pylint: disable=protected-access

    refimages_widget.sub_docks._DocumentSubDocks__remove_type_docks(  # type: ignore[attr-defined]  # pylint: disable=protected-access
        frozenset({"unrelated_dock", CONTENT_IMAGES_DOCK_NAME})
    )

    assert "unrelated_dock" not in refimages_widget.sub_docks._DocumentSubDocks__type_docks  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert CONTENT_IMAGES_DOCK_NAME not in refimages_widget.sub_docks._DocumentSubDocks__type_docks  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_a_type_switch_closes_the_outgoing_types_open_dock(
    refimages_widget: DocumentWidget, refimages_model: RehuDocumentModel
) -> None:
    """A type dock left open is closed by the switch that removes it (#320): a reference pack's Content
    Images, open when the pack is switched to a tutorial, goes away with its toggle rather than
    lingering as a dock the tutorial never declared.

    **Test steps:**

    * open the pack's Content Images, then switch the pack to a tutorial
    * verify the dock is gone from the manager and the toolbar, and the widget's fields say so
    * verify a path change afterward is ignored rather than refreshing a dock that no longer exists
    """
    content_images_dock(refimages_widget).toggleView(True)
    toggle = content_images_dock(refimages_widget).toggleViewAction()
    # not findChildren(QToolBar)[0]: an *open* Content Images now carries a QToolBar of its own (#359),
    # nested under the dock manager -- which this DFS search reaches before the widget's own "View"
    # toolbar, a sibling added later. Found by its title instead of position.
    toolbar = next(
        candidate for candidate in refimages_widget.findChildren(QToolBar) if candidate.windowTitle() == "View"
    )
    assert toggle in toolbar.actions()

    refimages_model.resource_type = "tutorial"

    assert refimages_widget.sub_docks._DocumentSubDocks__content_images_dock is None  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert refimages_widget.sub_docks._DocumentSubDocks__content_images_view is None  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert refimages_widget.sub_docks._DocumentSubDocks__content_images_model is None  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert CONTENT_IMAGES_DOCK_NAME not in refimages_widget._DocumentWidget__dock_manager.dockWidgetsMap()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert toggle not in toolbar.actions()
    refimages_model.path = Path("/fake/elsewhere/info.rehu")


def test_apply_default_layout_on_a_switched_document_applies_the_new_types_default(
    widget: DocumentWidget, model: RehuDocumentModel, refimages_widget: DocumentWidget
) -> None:
    """Apply reads the type the document has now (#320): a tutorial switched to a reference pack
    applies the pack default, onto the docks the switch gave it -- the default's Content Images entry
    lands on the dock the switch built.

    **Test steps:**

    * save a reference-images default with On Disk and Content Images open, switch the tutorial to
      a pack; verify neither is open yet, since a switch applies no layout
    * trigger Apply; verify both are open
    """
    on_disk_dock(refimages_widget).toggleView(True)
    content_images_dock(refimages_widget).toggleView(True)
    refimages_widget.sub_docks._DocumentSubDocks__save_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    model.resource_type = "reference_images"
    assert on_disk_dock(widget).toggleViewAction().isChecked() is False
    assert content_images_dock(widget).toggleViewAction().isChecked() is False

    widget.sub_docks._DocumentSubDocks__apply_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert on_disk_dock(widget).toggleViewAction().isChecked() is True
    assert content_images_dock(widget).toggleViewAction().isChecked() is True


def test_leaving_the_empty_type_applies_the_new_types_default(
    new_widget: DocumentWidget, new_model: RehuDocumentModel, refimages_widget: DocumentWidget
) -> None:
    """Picking a type for a type-less document applies that type's saved default, onto the docks the
    pick built (#354) -- the one switch that lays out, since the Main Editor alone was only ever the
    layout of having no type.

    **Test steps:**

    * save a reference-images default with On Disk and Content Images open
    * set the type-less document's type to a reference pack
    * verify both are open and the layout is the pack default's reader, not the Main Editor alone
    """
    on_disk_dock(refimages_widget).toggleView(True)
    content_images_dock(refimages_widget).toggleView(True)
    refimages_widget.sub_docks._DocumentSubDocks__save_default_layout_action.trigger()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    new_model.resource_type = "reference_images"

    assert on_disk_dock(new_widget).toggleViewAction().isChecked() is True
    assert content_images_dock(new_widget).toggleViewAction().isChecked() is True
    assert open_field_tabs(new_widget) == [VIEWER_MAIN_TAB, VIEWER_DESCRIPTION_TAB]


def test_leaving_the_empty_type_with_no_default_saved_opens_the_reader(
    new_widget: DocumentWidget, new_model: RehuDocumentModel
) -> None:
    """With no default saved for the picked type, leaving the empty type gives its as-built layout --
    the reader, the same one a typed document opens as (#354) -- and a later typed-to-typed switch
    lays nothing out.

    **Test steps:**

    * set the type-less document's type to a tutorial; verify the two viewers are the open docks
    * open On Disk, switch to a collection; verify On Disk is still open
    """
    new_model.resource_type = "tutorial"

    assert open_field_tabs(new_widget) == [VIEWER_MAIN_TAB, VIEWER_DESCRIPTION_TAB]

    on_disk_dock(new_widget).toggleView(True)
    new_model.resource_type = "collection"

    assert on_disk_dock(new_widget).toggleViewAction().isChecked() is True


def test_a_pending_type_less_document_keeps_its_stored_layout(
    new_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A session-restored document whose first read is type-less gets its stored layout, not the
    empty type's as-built (#354); one with an unusable stored layout gets the Main Editor alone.

    **Test steps:**

    * capture a type-less layout with Main View and On Disk open
    * build a widget over a pending placeholder, adopt the stored blob, then load it as type-less
    * verify Main View and On Disk are open and the Main Editor is not
    * build a second placeholder handed garbage, load it; verify the Main Editor is alone
    """
    new_widget.toggle_action(VIEWER_MAIN_TAB).trigger()
    new_widget.toggle_action(EDITOR_MAIN_TAB).trigger()
    on_disk_dock(new_widget).toggleView(True)
    stored = new_widget.save_state()
    mocker.patch.object(Path, "read_text", return_value=json.dumps({"sources": []}))

    pending = RehuDocumentModel.create_pending(Path.cwd() / "fake" / "new" / "info.rehu")
    widget = DocumentWidget(pending)
    qtbot.addWidget(widget)
    widget.adopt_layout(stored)
    pending.load_pending()

    assert open_field_tabs(widget) == [VIEWER_MAIN_TAB]
    assert on_disk_dock(widget).toggleViewAction().isChecked() is True

    garbled = RehuDocumentModel.create_pending(Path.cwd() / "fake" / "other" / "info.rehu")
    garbled_widget = DocumentWidget(garbled)
    qtbot.addWidget(garbled_widget)
    garbled_widget.adopt_layout(b"not a layout blob")
    garbled.load_pending()

    assert open_field_tabs(garbled_widget) == [EDITOR_MAIN_TAB]


def test_a_pending_documents_stored_layout_lands_on_the_docks_its_first_read_builds(
    qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A session-restore placeholder is typeless until it loads, so a reference pack's stored layout is
    restored once at open and again once the first read has built Content Images -- what it says about
    that dock lands then, and the type's saved default never steps in (#66, #320).

    **Test steps:**

    * capture a reference pack's layout with Content Images open, and save a default with it closed
    * build a widget over a pending placeholder and hand it the stored blob; verify no Content Images
      dock exists yet
    * load the placeholder as a reference pack; verify Content Images exists and is open -- the stored
      layout, not the default
    * verify a later revert re-adopts nothing
    """
    pack = DocumentWidget(RehuDocumentModel(RehuDocument({"type": "ReferenceImages", "sources": []})))
    qtbot.addWidget(pack)
    shared_default_layout_settings().states[REFERENCE_IMAGES_PLUGIN.key] = pack.save_layout_state()  # pylint: disable=unsupported-assignment-operation
    content_images_dock(pack).toggleView(True)
    stored = pack.save_state()

    mocker.patch.object(Path, "read_text", return_value=json.dumps({"type": "ReferenceImages", "sources": []}))
    pending = RehuDocumentModel.create_pending(Path.cwd() / "fake" / "pack" / "info.rehu")
    widget = DocumentWidget(pending)
    qtbot.addWidget(widget)
    widget.adopt_layout(stored)
    assert widget.sub_docks._DocumentSubDocks__content_images_dock is None  # type: ignore[attr-defined]  # pylint: disable=protected-access

    pending.load_pending()

    assert content_images_dock(widget).toggleViewAction().isChecked() is True
    content_images_dock(widget).toggleView(False)
    pending.revert()
    assert content_images_dock(widget).toggleViewAction().isChecked() is False


def test_a_pending_packs_own_area_docks_show_their_tabs_and_content_after_the_first_read(
    qtbot: QtBot, mocker: MockerFixture, tmp_path: Path
) -> None:
    """A session-restored reference pack whose stored layout gives Content Images and the Images editor
    areas of their own comes back with both open **and showing** once its first read builds them (#102):
    each tab is visible, and Content Images has enumerated its archives without a manual Refresh.

    Regression guard: placing a dock that was closed while the layout is built opened it with its tab still
    hidden -- the dock reported itself open, so nothing showed the tab again -- and the grid stayed empty
    until Refresh.

    **Test steps:**

    * open Content Images and the Images editor on a pack, each in an area of its own, and save its state
    * build a shown widget over a pending placeholder of a pack, hand it that state, and load it
    * verify both docks are open with their tabs visible
    * verify Content Images lists the enumerated entry
    """
    pack = DocumentWidget(RehuDocumentModel(RehuDocument({"type": "ReferenceImages", "sources": []})))
    qtbot.addWidget(pack)
    pack_manager = pack._DocumentWidget__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    pack_images = pack_manager.findDockWidget("editor:Images")
    pack_content = content_images_dock(pack)
    pack_manager.addDockWidget(QtAds.RightDockWidgetArea, pack_content)
    pack_manager.addDockWidget(QtAds.BottomDockWidgetArea, pack_images)
    pack_content.toggleView(True)
    pack_images.toggleView(True)
    stored = pack.save_state()

    info_path = tmp_path / "pack" / "info.rehu"
    mocker.patch.object(Path, "read_text", return_value=json.dumps({"type": "ReferenceImages", "sources": []}))
    found = [ContentImageEntry(info_path.parent / "pack.zip", "a.jpg", 0, 0)]
    mocker.patch.object(content_images_model, "enumerate_content_images", return_value=found)
    pending = RehuDocumentModel.create_pending(info_path)
    widget = DocumentWidget(pending)
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)
    widget.adopt_layout(stored)

    pending.load_pending()
    qtbot.wait(1)

    manager = widget._DocumentWidget__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access
    for dock in (content_images_dock(widget), manager.findDockWidget("editor:Images")):
        assert dock.isClosed() is False
        tab = dock.tabWidget()
        assert tab.isVisible()
    qtbot.waitUntil(lambda: len(content_images_view(widget).source) == 1, timeout=WAIT_TIMEOUT_MS)


def test_a_pending_document_with_an_unusable_stored_layout_gets_its_types_current_layout(
    qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A stored layout that cannot restore is replaced by the type's current layout -- its saved
    default -- decided at the first read, against the real type (#66, #320).

    **Test steps:**

    * save a reference-images default with Content Images open
    * build a widget over a pending placeholder handed garbage as its stored layout, then load it
    * verify Content Images exists and is open -- the pack default applied once the type was known
    """
    pack = DocumentWidget(RehuDocumentModel(RehuDocument({"type": "ReferenceImages", "sources": []})))
    qtbot.addWidget(pack)
    content_images_dock(pack).toggleView(True)
    shared_default_layout_settings().states[REFERENCE_IMAGES_PLUGIN.key] = pack.save_layout_state()  # pylint: disable=unsupported-assignment-operation

    mocker.patch.object(Path, "read_text", return_value=json.dumps({"type": "ReferenceImages", "sources": []}))
    pending = RehuDocumentModel.create_pending(Path.cwd() / "fake" / "pack" / "info.rehu")
    widget = DocumentWidget(pending)
    qtbot.addWidget(widget)
    widget.adopt_layout(b"not a layout blob")

    pending.load_pending()

    assert content_images_dock(widget).toggleViewAction().isChecked() is True


def test_showing_the_dock_enumerates_the_resources_archives(
    refimages_widget: DocumentWidget, refimages_model: RehuDocumentModel, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Enumeration waits for the dock to be shown -- it opens every archive -- and runs off the GUI
    thread through the resource's path and the configured extension set (#221).

    **Test steps:**

    * bind the refimages_model to a path, make the enumeration return one entry, and verify nothing ran yet
    * show the dock and wait for the refimages_model to reset
    * verify the enumeration ran for that path and the grid's source lists the entry
    """
    refimages_model.path = Path("/fake/refimages/info.rehu")
    found = [ContentImageEntry(Path("/fake/refimages/pack.zip"), "a.jpg", 0, 0)]
    enumeration = mocker.patch.object(content_images_model, "enumerate_content_images", return_value=found)
    assert not enumeration.called
    content_model = refimages_widget.sub_docks._DocumentSubDocks__content_images_model  # type: ignore[attr-defined]  # pylint: disable=protected-access

    with qtbot.waitSignal(content_model.modelReset, timeout=WAIT_TIMEOUT_MS):
        content_images_dock(refimages_widget).toggleView(True)

    enumeration.assert_called_with(
        refimages_model.path,
        shared_reference_images_settings().content_image_extensions,
        refimages_model.rename_coordinator,
        shared_excluded_files_settings().excluded_file_patterns,
    )
    assert len(content_images_view(refimages_widget).source) == 1


def test_a_path_change_releases_the_archive_handles_even_with_the_dock_closed(
    refimages_widget: DocumentWidget, refimages_model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """The archives open at the old path are let go of on a path change, whether or not the dock is up
    to re-enumerate -- a closed dock's cache still holds what it last read (#347).

    **Test steps:**

    * with the dock closed, spy on the cache's release
    * change the document's path
    * verify the handles were released and nothing was enumerated
    """
    enumeration = mocker.patch.object(content_images_model, "enumerate_content_images", return_value=[])
    content_model = refimages_widget.sub_docks._DocumentSubDocks__content_images_model  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert content_images_dock(refimages_widget).isClosed()
    released = mocker.spy(content_model.archive_cache, "release_handles")

    refimages_model.path = Path("/fake/renamed/info.rehu")

    released.assert_called_once()
    enumeration.assert_not_called()


def test_hiding_the_content_images_dock_closes_its_idle_archives(
    refimages_widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """Nothing reads the archives while the grid is off screen, so hiding the dock lets go of them at
    once rather than after the cache's idle period (#355).

    **Test steps:**

    * show the dock, then spy on the cache's idle close
    * hide the dock
    * verify the idle handles were closed once
    """
    mocker.patch.object(content_images_model, "enumerate_content_images", return_value=[])
    content_model = refimages_widget.sub_docks._DocumentSubDocks__content_images_model  # type: ignore[attr-defined]  # pylint: disable=protected-access
    content_images_dock(refimages_widget).toggleView(True)
    closed = mocker.spy(content_model.archive_cache, "close_idle_handles")

    content_images_dock(refimages_widget).toggleView(False)

    closed.assert_called_once()


def test_a_document_with_no_archive_opens_and_edits_with_an_empty_dock(
    refimages_widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A resource with no archive, an unreadable one, or one with no images renders nothing and raises
    nothing; the document still opens and edits (#221).

    **Test steps:**

    * make the enumeration find nothing, show the dock and paint it
    * verify the grid is empty and the document's editors are still enabled
    """
    mocker.patch.object(content_images_model, "enumerate_content_images", return_value=[])
    refimages_widget.model.path = Path("/fake/refimages/info.rehu")

    content_images_dock(refimages_widget).toggleView(True)
    qtbot.waitUntil(lambda: content_images_view(refimages_widget).layout_table is not None)
    content_images_view(refimages_widget).grab()

    assert len(content_images_view(refimages_widget).source) == 0
    assert not refimages_widget.model.locked
    assert all(surface.isEnabled() for surface in field_surfaces(refimages_widget))


def test_refresh_is_always_enabled_and_picks_up_a_zip_packed_outside_the_app(
    refimages_widget: DocumentWidget, refimages_model: RehuDocumentModel, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """The Refresh action re-lists from disk on demand, so a zip packed outside the app while the dock
    was already open is not stuck until it is closed and reopened (#359).

    **Test steps:**

    * bind the model to a path and show the dock with no archive found
    * verify the action is enabled with an empty list
    * make the next enumeration find one entry, then trigger Refresh
    * verify the enumeration ran again and the grid picked up the new entry
    """
    enumeration = mocker.patch.object(content_images_model, "enumerate_content_images", return_value=[])
    refimages_model.path = Path("/fake/refimages/info.rehu")
    content_images_dock(refimages_widget).toggleView(True)
    qtbot.waitUntil(lambda: content_images_view(refimages_widget).layout_table is not None)
    panel = content_images_dock(refimages_widget).widget()
    assert isinstance(panel, ContentImagesPanel)
    assert panel.refresh_action.isEnabled()

    found = [ContentImageEntry(Path("/fake/refimages/pack.zip"), "a.jpg", 0, 0)]
    enumeration.return_value = found
    content_model = refimages_widget.sub_docks._DocumentSubDocks__content_images_model  # type: ignore[attr-defined]  # pylint: disable=protected-access
    with qtbot.waitSignal(content_model.modelReset, timeout=WAIT_TIMEOUT_MS):
        panel.refresh_action.trigger()

    assert enumeration.call_count == 2
    assert len(content_images_view(refimages_widget).source) == 1


def test_refresh_is_enabled_on_an_unsaved_document(refimages_widget: DocumentWidget) -> None:
    """Refresh stays enabled for a document that has never been saved, where the dock has never had a
    path to enumerate (#359).

    **Test steps:**

    * verify the action is enabled while the model has no path yet
    """
    assert refimages_widget.model.path is None
    panel = content_images_dock(refimages_widget).widget()
    assert isinstance(panel, ContentImagesPanel)
    assert panel.refresh_action.isEnabled()


def test_the_first_save_re_lists_the_content_images(
    refimages_widget: DocumentWidget, refimages_model: RehuDocumentModel, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A brand-new resource's first save re-lists its content images: for one bound to a path by
    ``create_new`` (the directory-open-with-no-``info.rehu`` flow), ``path_changed`` never fires on
    that save, since the path was already set (#359).

    **Test steps:**

    * with the dock open and nothing found yet, drop the model back to not-yet-saved (a loaded document
      starts ``saved_on_disk``, so the flip to ``False`` here stands in for that starting state)
    * mark it saved on disk, as ``save()`` does on its first run
    * verify the enumeration ran again
    """
    enumeration = mocker.patch.object(content_images_model, "enumerate_content_images", return_value=[])
    refimages_model.path = Path("/fake/refimages/info.rehu")
    content_images_dock(refimages_widget).toggleView(True)
    qtbot.waitUntil(lambda: content_images_view(refimages_widget).layout_table is not None)
    assert enumeration.call_count == 1
    refimages_model.saved_on_disk = False
    enumeration.reset_mock()

    refimages_model.saved_on_disk = True

    qtbot.waitUntil(lambda: enumeration.call_count >= 1)
    enumeration.assert_called_once()


def test_a_content_image_activated_in_the_dock_opens_the_lightbox_over_the_pack(
    refimages_widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """A clicked content image opens maximized against the whole pack -- never the curated screenshot
    set, which says nothing about archive members (#221).

    **Test steps:**

    * give the dock's refimages_model two entries whose bytes decode, and activate the second
    * verify a viewer opened on position one over a two-image source, and that a curation edit leaves it
      alone
    """
    entries = [ContentImageEntry(Path("/fake/refimages/pack.zip"), f"{index}.png", 0, 0) for index in range(2)]
    content_model = refimages_widget.sub_docks._DocumentSubDocks__content_images_model  # type: ignore[attr-defined]  # pylint: disable=protected-access
    content_model.set_entries(entries, Path("/fake/refimages"))
    mocker.patch.object(ArchiveImageSource, "load", side_effect=lambda *_: QImage(20, 10, QImage.Format.Format_RGB32))

    content_images_view(refimages_widget).image_activated.emit(1)

    lightbox = refimages_widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    assert type(lightbox) is ImageLightbox  # pylint: disable=unidiomatic-typecheck  # read-only, #370
    assert lightbox.current_index == 1
    assert len(lightbox.source) == 2
    assert lightbox.current_key == entries[1].key
    refimages_widget.sub_docks._DocumentSubDocks__on_curated_images_changed(SCREENSHOTS)  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert len(lightbox.source) == 2


def test_closing_a_content_viewer_selects_the_image_it_was_on_when_asked(
    refimages_widget: DocumentWidget, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Closing a viewer opened from the dock selects, in the dock, the image it was on -- when the
    setting says so, read at the close; off, the dock is left alone. A viewer over a set the dock has
    since replaced selects nothing (#221).

    **Test steps:**

    * open a viewer from the dock, step forward and close it; verify the dock selected the new image
    * turn the setting off, open and step again, close; verify the selection did not follow
    * turn it on, open a viewer, re-enumerate the dock underneath it, close; verify no selection
    """
    entries = [ContentImageEntry(Path("/fake/refimages/pack.zip"), f"{index}.png", 0, 0) for index in range(3)]
    content_model = refimages_widget.sub_docks._DocumentSubDocks__content_images_model  # type: ignore[attr-defined]  # pylint: disable=protected-access
    content_model.set_entries(entries, Path("/fake/refimages"))
    mocker.patch.object(ArchiveImageSource, "load", side_effect=lambda *_: QImage(20, 10, QImage.Format.Format_RGB32))
    grid = content_images_view(refimages_widget)
    revealed = mocker.spy(grid, "reveal")

    def view_then_close(start: int) -> None:
        grid.image_activated.emit(start)
        lightbox = refimages_widget.findChild(ImageLightbox)
        assert isinstance(lightbox, ImageLightbox)
        qtbot.keyClick(lightbox, Qt.Key.Key_Right)
        with wait_destroyed(qtbot, lightbox):
            qtbot.keyClick(lightbox, Qt.Key.Key_Escape)

    view_then_close(0)
    assert grid.selected == 1
    revealed.assert_called_once_with(1)

    shared_image_viewer_settings().lightbox_select_last_viewed = False
    view_then_close(0)
    assert grid.selected == 1
    revealed.assert_called_once()

    shared_image_viewer_settings().lightbox_select_last_viewed = True
    grid.image_activated.emit(0)
    lightbox = refimages_widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    content_model.set_entries(entries, Path("/fake/refimages"))
    with wait_destroyed(qtbot, lightbox):
        qtbot.keyClick(lightbox, Qt.Key.Key_Escape)
    revealed.assert_called_once()


def test_content_images_never_reach_the_screenshot_strip(
    refimages_widget: DocumentWidget, refimages_model: RehuDocumentModel
) -> None:
    """The strip shows screenshots and only screenshots, and the curation editor's hidden list never
    touches a content image ([[data-model#image-meanings]], #221).

    **Test steps:**

    * give the dock's refimages_model an entry and hide an image by name in the refimages_model
    * verify the strip lists no archive member and the dock's source is unchanged
    """
    content_model = refimages_widget.sub_docks._DocumentSubDocks__content_images_model  # type: ignore[attr-defined]  # pylint: disable=protected-access
    content_model.set_entries([ContentImageEntry(Path("/fake/refimages/pack.zip"), "a.png", 0, 0)], Path("/fake"))
    strip = refimages_widget.findChild(ImageStrip)
    assert isinstance(strip, ImageStrip)
    painted: list[list[Path]] = []
    strip.images_changed.connect(painted.append)

    refimages_model.hidden_images = ["a.png"]

    assert all("pack.zip" not in str(path) for paths in painted for path in paths)
    assert len(content_images_view(refimages_widget).source) == 1


def test_applying_a_new_clamp_or_banner_choice_reaches_the_open_dock(refimages_widget: DocumentWidget) -> None:
    """The settings page's Apply re-packs every open dock: the clamp and the banner boxes are live (#221).

    **Test steps:**

    * change each of the four settings on the shared object
    * verify the grid took them
    """
    settings = shared_image_viewer_settings()
    view = content_images_view(refimages_widget)

    settings.content_rows_min_height = 90
    settings.content_rows_max_height = 300
    settings.content_banners = False
    settings.content_strip_zip_folder = False

    assert view.clamp == (90, 300)
    assert view.flags == ContentDisplayFlags(banners=False, strip_zip_folder=False)


@mark.parametrize(
    ("modifiers", "expected"),
    [
        (Qt.KeyboardModifier.NoModifier, OverlayMode.FULL_SCREEN),
        (Qt.KeyboardModifier.ShiftModifier, OverlayMode.DOCUMENT_OVERLAY),
        (Qt.KeyboardModifier.ControlModifier, OverlayMode.APP_WINDOW_OVERLAY),
        (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier, OverlayMode.FULL_SCREEN),
        (Qt.KeyboardModifier.AltModifier, OverlayMode.FULL_SCREEN),
    ],
)
def test_the_keys_held_at_activation_pick_the_viewers_surface(
    modifiers: Qt.KeyboardModifier, expected: OverlayMode
) -> None:
    """Shift opens over the document, Ctrl over the app window, Ctrl+Shift over the screen; anything
    else -- nothing, or a key with no meaning here -- means the setting (#221).

    **Test steps:**

    * resolve each modifier set against a full-screen setting
    """
    assert viewer_mode_for(modifiers, OverlayMode.FULL_SCREEN) == expected


def test_an_activation_reads_the_keys_held_at_that_moment(widget: DocumentWidget, mocker: MockerFixture) -> None:
    """The viewer opened by an activation is on the surface the held keys pick, whatever the setting.

    **Test steps:**

    * set the surface to the document overlay and activate with Ctrl+Shift held
    * verify a full-screen viewer -- a window -- opened
    """
    loadable_lightbox_image(mocker)
    shared_image_viewer_settings().mode = OverlayMode.DOCUMENT_OVERLAY
    mocker.patch.object(
        QApplication,
        "keyboardModifiers",
        return_value=Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )

    activate_screenshot(widget, Path("/fake/info00.jpg"))

    lightbox = widget.findChild(ImageLightbox)
    assert isinstance(lightbox, ImageLightbox)
    assert lightbox.isWindow()


def test_applying_a_backdrop_reaches_an_open_viewer_and_the_next(widget: DocumentWidget, mocker: MockerFixture) -> None:
    """The lightbox backdrop follows the setting live and seeds the next viewer (#221).

    **Test steps:**

    * with no viewer open, change the setting and verify nothing raises
    * open a viewer and verify it paints the configured backdrop
    * change the setting and verify the open viewer repainted; open another and verify it agrees
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)
    shared_image_viewer_settings().lightbox_backdrop = "#112233"
    activate_screenshot(widget, SCREENSHOTS[0])
    first = widget.findChild(ImageLightbox)
    assert isinstance(first, ImageLightbox)
    assert first.backdrop.name() == "#112233"

    shared_image_viewer_settings().lightbox_backdrop = "#445566"
    assert first.backdrop.name() == "#445566"

    activate_screenshot(widget, SCREENSHOTS[1])
    second = next(viewer for viewer in widget.findChildren(ImageLightbox) if viewer is not first)
    assert second.backdrop.name() == "#445566"


def test_applying_the_double_click_setting_reaches_an_open_viewer_and_the_next(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """Whether a double-click dismisses the viewer follows the setting live and seeds the next one (#221).

    **Test steps:**

    * with no viewer open, change the setting and verify nothing raises
    * open a viewer with the setting off and verify it refuses the double-click
    * turn the setting on and verify the open viewer now allows it; open another and verify it agrees
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)
    shared_image_viewer_settings().lightbox_double_click_closes = False
    activate_screenshot(widget, SCREENSHOTS[0])
    first = widget.findChild(ImageLightbox)
    assert isinstance(first, ImageLightbox)
    assert not first.double_click_closes

    shared_image_viewer_settings().lightbox_double_click_closes = True
    assert first.double_click_closes

    activate_screenshot(widget, SCREENSHOTS[1])
    second = next(viewer for viewer in widget.findChildren(ImageLightbox) if viewer is not first)
    assert second.double_click_closes


def test_applying_the_info_overlay_setting_reaches_an_open_viewer_and_the_next(
    widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """The info overlay follows the setting live, like the row height: applying it shows the overlay
    in the viewer the user is looking at, and the next viewer opens with it (#221).

    **Test steps:**

    * with no viewer open, toggle the setting and verify nothing raises
    * open a viewer with the setting off and verify its overlay is hidden
    * turn the setting on and verify the open viewer now shows it
    * open another and verify it shows the overlay too
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)
    shared_image_viewer_settings().lightbox_info_visible = True
    shared_image_viewer_settings().lightbox_info_visible = False
    activate_screenshot(widget, SCREENSHOTS[0])
    first = widget.findChild(ImageLightbox)
    assert isinstance(first, ImageLightbox)
    assert not first.info_visible

    shared_image_viewer_settings().lightbox_info_visible = True
    assert first.info_visible

    activate_screenshot(widget, SCREENSHOTS[1])
    second = next(viewer for viewer in widget.findChildren(ImageLightbox) if viewer is not first)
    assert second.info_visible


def test_the_viewer_names_a_screenshot_relative_to_the_document(
    widget: DocumentWidget, model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """The viewer's info overlay names a screenshot relative to the ``.rehu``'s directory, the way an
    archive member is named, not by its full path; a document with no path yet has no directory to
    name it from, so its viewer falls back to the full path (#221).

    **Test steps:**

    * open a viewer over the curated screenshots of a path-less document and verify the full path
    * give the document its path, open another and verify its source describes the current one as
      ``info01.jpg`` alone
    """
    loadable_lightbox_image(mocker)
    curate_screenshots(widget, SCREENSHOTS, mocker)
    activate_screenshot(widget, SCREENSHOTS[0])
    viewer = widget.findChild(ImageLightbox)
    assert isinstance(viewer, ImageLightbox)
    assert viewer.source.describe(viewer.current_index).path_text == str(SCREENSHOTS[0])

    model.path = SCREENSHOTS[0].with_name(TARGET_PATH.name)
    activate_screenshot(widget, SCREENSHOTS[1])
    second = next(other for other in widget.findChildren(ImageLightbox) if other is not viewer)
    assert second.source.describe(second.current_index).path_text == "info01.jpg"


# endregion


# region pinning is the window's, not a document's (#279)


@fixture
def auto_hide_flags() -> Iterator[None]:
    """Turn QtAds' pinning on for the duration of one test, and put the flags back afterward.

    Not autouse, unlike this module's other fixtures: the flags are a `CDockManager` **static** and
    leaving them on would decide the behavior of every later test in the session, so only the tests
    that need the button QtAds only creates under them ask for it.
    """
    previous = QtAds.CDockManager.autoHideConfigFlags()
    QtAds.CDockManager.setAutoHideConfigFlags(QtAds.CDockManager.eAutoHideFlag.DefaultAutoHideConfig)
    yield
    QtAds.CDockManager.setAutoHideConfigFlags(previous)


def test_a_documents_own_sub_docks_carry_no_pin_button(
    widget: DocumentWidget, auto_hide_flags: None, qtbot: QtBot
) -> None:
    """A viewer or editor cannot be pinned -- the sidebars belong to the main window (#279).

    QtAds puts the pin button on every area of every manager from one process-wide flag, so keeping
    it off this nested one takes `QtAdsAutoHideButtonSuppressor`, installed at construction. Asserted
    here rather than only in its own unit tests because the wiring is what can go missing.

    **Test steps:**

    * build a `DocumentWidget` with pinning turned on for the process
    * verify every one of its own dock areas ends up with a hidden pin button
    """
    del auto_hide_flags
    manager = widget._DocumentWidget__dock_manager  # type: ignore[reportAttributeAccessIssue]  # pylint: disable=protected-access

    qtbot.waitUntil(
        lambda: (
            bool(manager.openedDockAreas())
            and all(area.titleBarButton(QtAds.TitleBarButtonAutoHide).isHidden() for area in manager.openedDockAreas())
        ),
        timeout=10_000,
    )


# endregion


# region maximizing a sub-dock over the document (#341)


def maximize_button(widget: DocumentWidget, dock: QtAds.CDockWidget, qtbot: QtBot) -> QToolButton:
    """The maximize toggle on ``dock``'s tab, waited for -- the handler inserts it deferred.

    :param widget: the document widget whose handler put it there.
    :param dock: the sub-dock whose tab to read.
    :param qtbot: the bot to wait with.
    :returns: the button.
    """
    handler = widget._DocumentWidget__maximize_handler  # type: ignore[attr-defined]  # pylint: disable=protected-access
    qtbot.waitUntil(lambda: handler.button(dock) is not None, timeout=WAIT_TIMEOUT_MS)
    button = handler.button(dock)
    assert button is not None
    return button


def test_a_sub_dock_maximizes_over_the_documents_other_areas(widget: DocumentWidget, qtbot: QtBot) -> None:
    """Each sub-dock's tab carries the maximize toggle beside its close button, and it fills the
    document (#341).

    The innermost of the three nested managers: a document opens as two split viewer areas, and
    maximizing Main View's leaves it the only one open.

    **Test steps:**

    * show the widget, find Main View's maximize button
    * click it
    * verify Main View's area is the only open one, and Description View still reads open
    """
    widget.resize(800, 600)
    widget.show()
    manager = widget._DocumentWidget__dock_manager  # type: ignore[attr-defined]  # pylint: disable=protected-access
    main_view = manager.findDockWidget("viewer:Main View")
    description_view = manager.findDockWidget("viewer:Description View")
    assert main_view is not None and description_view is not None
    button = maximize_button(widget, main_view, qtbot)

    button.click()

    assert manager.openedDockAreas() == [main_view.dockAreaWidget()]
    assert not description_view.isClosed()
    assert button.isChecked()


def test_a_layout_capture_reads_a_maximized_document_undone(widget: DocumentWidget, qtbot: QtBot) -> None:
    """``save_layout_state`` and ``save_state`` capture the un-maximized layout while a sub-dock
    stands maximized, and leave it maximized afterward (#341) -- a default saved from a maximized
    document must not open every later one as a sliver.

    **Test steps:**

    * show the widget, capture the layout-only blob, maximize Main View
    * verify both captures equal the un-maximized one, and the maximize still stands after each
    """
    widget.resize(800, 600)
    widget.show()
    manager = widget._DocumentWidget__dock_manager  # type: ignore[attr-defined]  # pylint: disable=protected-access
    main_view = manager.findDockWidget("viewer:Main View")
    assert main_view is not None
    unmaximized_layout = widget.save_layout_state()
    unmaximized_state = widget.save_state()
    button = maximize_button(widget, main_view, qtbot)
    button.click()
    assert manager.openedDockAreas() == [main_view.dockAreaWidget()]

    assert widget.save_layout_state() == unmaximized_layout
    assert manager.openedDockAreas() == [main_view.dockAreaWidget()]
    # the state names the dock beside the layout (#576), which is otherwise as it was
    maximized_state = cbor2.loads(widget.save_state())
    assert maximized_state.pop(STATE_MAXIMIZED_DOCK_KEY) == main_view.objectName()
    assert {**maximized_state, STATE_MAXIMIZED_DOCK_KEY: ""} == cbor2.loads(unmaximized_state)
    assert manager.openedDockAreas() == [main_view.dockAreaWidget()]
    assert button.isChecked()


def test_a_dock_toggle_exits_maximize_before_the_size_stash_reads_it(widget: DocumentWidget, qtbot: QtBot) -> None:
    """Toggling a sub-dock while another is maximized exits the maximize first, so the
    closed-dock-size stash records the real layout rather than the collapsed one (#341).

    **Test steps:**

    * show the widget, note Description View's splitter sizes, maximize Main View
    * toggle On Disk visible through its action
    * verify the maximize exited, and Description View's area is back at its sizes
    """
    widget.resize(800, 600)
    widget.show()
    manager = widget._DocumentWidget__dock_manager  # type: ignore[attr-defined]  # pylint: disable=protected-access
    main_view = manager.findDockWidget("viewer:Main View")
    description_view = manager.findDockWidget("viewer:Description View")
    assert main_view is not None and description_view is not None
    description_area = description_view.dockAreaWidget()
    assert description_area is not None
    sizes = manager.splitterSizes(description_area)
    assert all(size > 0 for size in sizes)
    button = maximize_button(widget, main_view, qtbot)
    button.click()

    on_disk_dock(widget).toggleViewAction().trigger()

    assert not button.isChecked()
    assert len(manager.openedDockAreas()) == 2
    qtbot.waitUntil(lambda: manager.splitterSizes(description_area) == sizes, timeout=WAIT_TIMEOUT_MS)
    assert on_disk_dock(widget).toggleViewAction().isChecked()


# endregion


# region URL drop on the Main Editor dock (#272)
def _drag_enter_event(data: QMimeData) -> QDragEnterEvent:
    """A synthetic `QDragEnterEvent`, as if dragged in over the origin."""
    return QDragEnterEvent(
        QPointF(0, 0).toPoint(), Qt.DropAction.CopyAction, data, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier
    )


def _drop_event(data: QMimeData) -> QDropEvent:
    """A synthetic `QDropEvent`, as if dropped at the origin."""
    return QDropEvent(
        QPointF(0, 0), Qt.DropAction.CopyAction, data, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier
    )


def _main_editor_dock(widget: DocumentWidget) -> QtAds.CDockWidget:
    """The widget's Main Editor dock -- what `UrlDropFilter` is installed on."""
    return widget.sub_docks._DocumentSubDocks__editor_docks[EDITOR_MAIN_TAB]  # type: ignore[attr-defined]  # pylint: disable=protected-access


def _url_mime_data(url: str = "https://www.artstation.com/artwork/example") -> QMimeData:
    """A `text/uri-list` drop carrying one URL."""
    data = QMimeData()
    data.setUrls([QUrl(url)])
    return data


def _drag_onto_main_editor(widget: DocumentWidget, qtbot: QtBot, data: QMimeData) -> tuple[bool, bool]:
    """Deliver a drag-enter, then a drop, of ``data`` to the shown Main Editor dock **through Qt's own
    dispatch** (`QApplication.sendEvent`), so what is exercised is the dock's real wiring -- the
    ``setAcceptDrops`` and the installed `UrlDropFilter` -- and not the filter called by hand.

    The drop follows an enter, as a real drag does: Qt delivers a drop to nothing that has not accepted
    the enter first. ``data`` is the caller's, kept alive by it: the events hold a bare pointer to it,
    and a temporary collected under them is a use-after-free (observed as an access violation).

    :param widget: the document widget whose Main Editor dock to drop on.
    :param qtbot: pytest-qt bot.
    :param data: the drop's mime data.
    :returns: whether the enter, and then the drop, was accepted.
    """
    widget.show()
    qtbot.waitExposed(widget)
    widget.toggle_action(EDITOR_MAIN_TAB).trigger()
    dock = _main_editor_dock(widget)
    enter = _drag_enter_event(data)
    QApplication.sendEvent(dock, enter)
    if not enter.isAccepted():
        return False, False
    drop = _drop_event(data)
    QApplication.sendEvent(dock, drop)
    return True, drop.isAccepted()


def test_a_url_drop_on_the_main_editor_is_accepted_and_submitted(
    saved_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A URL drop on the Main Editor dock is accepted, and submitted to `.ScrapeActions` (#272).

    **Test steps:**

    * mock the widget's `ScrapeActions.submit`
    * drag a `text/uri-list` URL onto the dock and drop it, through Qt's own dispatch
    * verify both the enter and the drop were accepted, and `submit` got the parsed drop
    """
    scrapes = saved_widget.sub_docks._DocumentSubDocks__scrapes  # type: ignore[attr-defined]  # pylint: disable=protected-access
    submit = mocker.patch.object(scrapes, "submit")
    data = _url_mime_data()

    assert _drag_onto_main_editor(saved_widget, qtbot, data) == (True, True)

    submit.assert_called_once_with(UrlDrop(url="https://www.artstation.com/artwork/example", fragment=None))


def test_plain_text_that_is_not_a_url_is_refused(
    saved_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """Ordinary text dropped on the Main Editor dock is refused at the enter, never submitted (#272).

    **Test steps:**

    * mock the widget's `ScrapeActions.submit`
    * drag plain text that is not a URL onto the dock
    * verify the enter was refused, so no drop followed, and `submit` was never called
    """
    scrapes = saved_widget.sub_docks._DocumentSubDocks__scrapes  # type: ignore[attr-defined]  # pylint: disable=protected-access
    submit = mocker.patch.object(scrapes, "submit")
    data = QMimeData()
    data.setText("just some words")

    assert _drag_onto_main_editor(saved_widget, qtbot, data) == (False, False)

    submit.assert_not_called()


def test_a_locked_documents_main_editor_refuses_a_url_drop(
    legacy_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A URL dropped on a locked document's Main Editor is refused at the enter, never queued (#272).

    **Test steps:**

    * mock a locked document widget's `ScrapeActions.submit`
    * drag a `text/uri-list` URL onto its Main Editor dock
    * verify the enter was refused, so no drop followed, and `submit` was never called
    """
    scrapes = legacy_widget.sub_docks._DocumentSubDocks__scrapes  # type: ignore[attr-defined]  # pylint: disable=protected-access
    submit = mocker.patch.object(scrapes, "submit")
    data = _url_mime_data()

    assert _drag_onto_main_editor(legacy_widget, qtbot, data) == (False, False)

    submit.assert_not_called()


def test_a_url_drop_survives_a_type_switch(block_model: RehuDocumentModel, qtbot: QtBot, mocker: MockerFixture) -> None:
    """The drop filter is on the dock itself, not its rebuilt content grid, so it still answers a drop
    after a type switch replaces that grid (#272).

    **Test steps:**

    * build a widget, switch its type (rebuilding the Main Editor's grid)
    * drag a URL onto the same Main Editor dock and drop it
    * verify it was still submitted
    """
    block_model.path = Path("/fake/library/sculpting.rehu")
    widget = DocumentWidget(block_model)
    qtbot.addWidget(widget)
    block_model.resource_type = "reference_images"
    scrapes = widget.sub_docks._DocumentSubDocks__scrapes  # type: ignore[attr-defined]  # pylint: disable=protected-access
    submit = mocker.patch.object(scrapes, "submit")
    data = _url_mime_data()

    assert _drag_onto_main_editor(widget, qtbot, data) == (True, True)

    submit.assert_called_once()


def test_a_scrape_notice_lands_in_the_inline_strip(saved_widget: DocumentWidget, mocker: MockerFixture) -> None:
    """`ScrapeActions.changed` rebuilds the banner with its current `notice` rows (#272).

    **Test steps:**

    * fake a busy notice on the widget's `ScrapeActions` and fire ``changed``
    * verify the banner shows that row
    """
    scrapes = saved_widget.sub_docks._DocumentSubDocks__scrapes  # type: ignore[attr-defined]  # pylint: disable=protected-access
    notices = [Notice(MessageBannerSeverity.INFO, "Scraping example.com…")]
    mocker.patch.object(type(scrapes), "notice", new_callable=mocker.PropertyMock, return_value=notices)

    scrapes.changed.emit()

    assert "Scraping example.com…" in {row.text for row in banner(saved_widget).rows}


# endregion


# region image drop on the Images sub-dock (#73)
def images_dock(widget: DocumentWidget) -> QtAds.CDockWidget:
    """The widget's Images sub-dock -- what `ImageDropFilter` is installed on."""
    return widget.sub_docks._DocumentSubDocks__editor_docks[EDITOR_IMAGES_TAB]  # type: ignore[attr-defined]  # pylint: disable=protected-access


def drag_onto_images_dock(widget: DocumentWidget, qtbot: QtBot, data: QMimeData) -> tuple[bool, bool]:
    """Deliver a drag-enter, then a drop, of ``data`` to the shown Images dock **through Qt's own
    dispatch**, the same way `_drag_onto_main_editor` does for the Main Editor (#73).

    :param widget: the document widget whose Images dock to drop on.
    :param qtbot: pytest-qt bot.
    :param data: the drop's mime data.
    :returns: whether the enter, and then the drop, was accepted.
    """
    widget.show()
    qtbot.waitExposed(widget)
    widget.toggle_action(EDITOR_IMAGES_TAB).trigger()
    dock = images_dock(widget)
    enter = _drag_enter_event(data)
    QApplication.sendEvent(dock, enter)
    if not enter.isAccepted():
        return False, False
    drop = _drop_event(data)
    QApplication.sendEvent(dock, drop)
    return True, drop.isAccepted()


def local_file_mime_data(*paths: Path) -> QMimeData:
    """A ``text/uri-list`` drop carrying one or more local ``file:`` URLs."""
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
    return data


def image_bytes_mime_data(mime_type: str = "image/png") -> QMimeData:
    """A drop carrying its own recognized ``image/*`` payload."""
    data = QMimeData()
    data.setData(mime_type, QByteArray(b"\x89PNG\r\n\x1a\n"))
    return data


def taint_mime_data(url: str, origin: str | None) -> QMimeData:
    """A `_url_mime_data` drop, optionally carrying Chromium's renderer-taint origin hint.

    :param url: the URL to drop.
    :param origin: the origin to carry as the taint hint, or ``None`` to carry none at all.
    """
    data = _url_mime_data(url)
    if origin is not None:
        data.setData(RENDERER_TAINT_FORMAT, QByteArray(origin.encode("utf-8")))
    return data


def test_a_local_file_drop_on_the_images_dock_acquires_it(
    saved_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A single ``file:`` URL with a recognized image extension is acquired straight from disk (#73).

    **Test steps:**

    * mock the widget's `ImageDownloads.acquire_local`
    * drop one local ``.jpg`` on the Images dock
    * verify both the enter and the drop were accepted, and `acquire_local` got that one path
    """
    image_downloads = saved_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    acquire_local = mocker.patch.object(image_downloads, "acquire_local")
    data = local_file_mime_data(Path("/fake/dropped.jpg"))

    assert drag_onto_images_dock(saved_widget, qtbot, data) == (True, True)

    acquire_local.assert_called_once_with([Path("/fake/dropped.jpg")])


def test_multiple_local_files_in_one_drop_acquires_each(
    saved_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A multi-file drop acquires every recognized file, not only the first -- all of them in one call,
    so they are one batch (#73).

    **Test steps:**

    * mock the widget's `ImageDownloads.acquire_local`
    * drop a ``.jpg`` and a ``.png`` together on the Images dock
    * verify the drop was accepted, and `acquire_local` was called once with both paths, in order
    """
    image_downloads = saved_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    acquire_local = mocker.patch.object(image_downloads, "acquire_local")
    data = local_file_mime_data(Path("/fake/one.jpg"), Path("/fake/two.png"))

    assert drag_onto_images_dock(saved_widget, qtbot, data) == (True, True)

    acquire_local.assert_called_once_with([Path("/fake/one.jpg"), Path("/fake/two.png")])


def test_a_local_file_with_an_unrecognized_extension_is_skipped(
    saved_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A local file with no recognized image extension is left out; the recognized one beside it in
    the same drop still gets acquired (#73).

    **Test steps:**

    * mock the widget's `ImageDownloads.acquire_local`
    * drop a ``.txt`` and a ``.jpg`` together on the Images dock
    * verify the drop was accepted, and `acquire_local` got only the ``.jpg``
    """
    image_downloads = saved_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    acquire_local = mocker.patch.object(image_downloads, "acquire_local")
    data = local_file_mime_data(Path("/fake/notes.txt"), Path("/fake/dropped.jpg"))

    assert drag_onto_images_dock(saved_widget, qtbot, data) == (True, True)

    acquire_local.assert_called_once_with([Path("/fake/dropped.jpg")])


def test_an_image_data_drop_on_the_images_dock_acquires_it(
    saved_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A drop carrying its own ``image/*`` payload is acquired from those bytes (#73).

    **Test steps:**

    * mock the widget's `ImageDownloads.acquire_local`
    * drop ``image/png`` data on the Images dock
    * verify the drop was accepted, and `acquire_local` got one item whose mime type is ``image/png``
    """
    image_downloads = saved_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    acquire_local = mocker.patch.object(image_downloads, "acquire_local")
    data = image_bytes_mime_data("image/png")

    assert drag_onto_images_dock(saved_widget, qtbot, data) == (True, True)

    acquire_local.assert_called_once()
    ((acquired,),) = acquire_local.call_args.args
    assert acquired.mime_type == "image/png"


def test_a_mixed_url_and_local_file_drop_acquires_only_the_local_file(
    saved_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A drop carrying both a non-local URL and a local file only acquires the local one (#73).

    **Test steps:**

    * mock the widget's `ImageDownloads.acquire_local`
    * drop an ``https:`` image URL and a local ``.jpg`` together on the Images dock
    * verify the drop was accepted, and `acquire_local` got only the local path
    """
    image_downloads = saved_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    acquire_local = mocker.patch.object(image_downloads, "acquire_local")
    data = QMimeData()
    data.setUrls([QUrl("https://example.com/photo.jpg"), QUrl.fromLocalFile("/fake/dropped.jpg")])

    assert drag_onto_images_dock(saved_widget, qtbot, data) == (True, True)

    acquire_local.assert_called_once_with([Path("/fake/dropped.jpg")])


def test_an_image_url_drop_with_no_taint_hint_at_all_is_submitted_with_no_referrer(
    saved_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A drop carrying no renderer-taint hint whatsoever (every Firefox drop) submits with no referrer
    (#73, [[acquisition-tooling#drop-source-url]]).

    **Test steps:**

    * mock the widget's `ImageDownloads.submit`
    * drop an image-suffixed URL carrying no taint hint on the Images dock
    * verify the drop was accepted, and `submit` got the URL with no referrer
    """
    image_downloads = saved_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    submit = mocker.patch.object(image_downloads, "submit")
    data = _url_mime_data("https://example.com/photo.jpg")

    assert drag_onto_images_dock(saved_widget, qtbot, data) == (True, True)

    submit.assert_called_once_with("https://example.com/photo.jpg", None)


def test_an_image_url_drop_is_submitted_with_the_renderer_taint_origin(
    saved_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """An image-suffixed URL is submitted for download, with Chromium's renderer-taint hint as the
    ``Referer`` (#73, [[acquisition-tooling#drop-source-url]]).

    **Test steps:**

    * mock the widget's `ImageDownloads.submit`
    * drop an image-suffixed URL carrying an ``https:`` renderer-taint origin on the Images dock
    * verify the drop was accepted, and `submit` got the URL with that origin as the referrer
    """
    image_downloads = saved_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    submit = mocker.patch.object(image_downloads, "submit")
    data = taint_mime_data("https://example.com/photo.jpg", "https://example.com")

    assert drag_onto_images_dock(saved_widget, qtbot, data) == (True, True)

    submit.assert_called_once_with("https://example.com/photo.jpg", "https://example.com")


def test_a_non_http_taint_is_ignored_as_a_referrer(
    saved_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A taint hint that does not decode to an ``http(s)`` origin is dropped, not passed on (#73).

    **Test steps:**

    * mock the widget's `ImageDownloads.submit`
    * drop an image-suffixed URL whose taint hint is not a URL on the Images dock
    * verify the drop was accepted, and `submit` got the URL with no referrer
    """
    image_downloads = saved_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    submit = mocker.patch.object(image_downloads, "submit")
    data = _url_mime_data("https://example.com/photo.jpg")
    data.setData(RENDERER_TAINT_FORMAT, QByteArray(b"not-a-url"))

    assert drag_onto_images_dock(saved_widget, qtbot, data) == (True, True)

    submit.assert_called_once_with("https://example.com/photo.jpg", None)


def test_a_page_url_drop_is_submitted_as_a_page(
    saved_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A URL with no recognized image suffix is scraped as a page, not downloaded as an image (#73).

    **Test steps:**

    * mock the widget's `ImageDownloads.submit_page`
    * drop a page URL with no image suffix on the Images dock
    * verify the drop was accepted, and `submit_page` got the parsed drop with no fragment
    """
    image_downloads = saved_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    submit_page = mocker.patch.object(image_downloads, "submit_page")
    data = _url_mime_data("https://www.artstation.com/artwork/example")

    assert drag_onto_images_dock(saved_widget, qtbot, data) == (True, True)

    submit_page.assert_called_once_with(UrlDrop(url="https://www.artstation.com/artwork/example", fragment=None))


def test_a_locked_documents_images_dock_refuses_a_drop(
    legacy_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A locked document's Images dock refuses a drop at the enter, nothing acquired (#73).

    **Test steps:**

    * mock a locked document widget's `ImageDownloads.acquire_local`
    * drag a local ``.jpg`` onto its Images dock
    * verify the enter was refused, so no drop followed, and `acquire_local` was never called
    """
    image_downloads = legacy_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    acquire_local = mocker.patch.object(image_downloads, "acquire_local")
    data = local_file_mime_data(Path("/fake/dropped.jpg"))

    assert drag_onto_images_dock(legacy_widget, qtbot, data) == (False, False)

    acquire_local.assert_not_called()


def test_a_path_less_documents_images_dock_refuses_a_drop(
    widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A document with no path yet refuses a drop at the enter -- there is nowhere to write it (#73).

    **Test steps:**

    * mock a path-less document widget's `ImageDownloads.acquire_local`
    * drag a local ``.jpg`` onto its Images dock
    * verify the enter was refused, so no drop followed, and `acquire_local` was never called
    """
    image_downloads = widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    acquire_local = mocker.patch.object(image_downloads, "acquire_local")
    data = local_file_mime_data(Path("/fake/dropped.jpg"))

    assert drag_onto_images_dock(widget, qtbot, data) == (False, False)

    acquire_local.assert_not_called()


def test_an_unrecognized_drop_on_the_images_dock_is_refused(saved_widget: DocumentWidget, qtbot: QtBot) -> None:
    """Plain text carrying no URL, no image payload and no local file is refused outright (#73).

    **Test steps:**

    * drag plain text that is not a URL onto the Images dock
    * verify the enter was refused, so no drop followed
    """
    data = QMimeData()
    data.setText("just some words")

    assert drag_onto_images_dock(saved_widget, qtbot, data) == (False, False)


def test_an_image_download_notice_lands_in_the_inline_strip(
    saved_widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """`ImageDownloads.changed` rebuilds the banner with its current `notice` rows (#73).

    **Test steps:**

    * fake a busy notice on the widget's `ImageDownloads` and fire ``changed``
    * verify the banner shows that row
    """
    image_downloads = saved_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    notices = [Notice(MessageBannerSeverity.INFO, "Downloading an image…")]
    mocker.patch.object(type(image_downloads), "notice", new_callable=mocker.PropertyMock, return_value=notices)

    image_downloads.changed.emit()

    assert "Downloading an image…" in {row.text for row in banner(saved_widget).rows}


SELECTION_HTML: Final = '<p>Some <b>selected</b> text <img src="https://example.com/photo.jpg"></p>'
"""A selection's own markup: more than the link it carries, so `UrlDrop.parse` keeps it as the fragment."""


def test_a_selection_drop_on_the_images_dock_is_scraped_as_a_page(
    saved_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """A selection is always a page, its own markup included -- even when the URL it carries ends in an
    image extension -- the same drop the Main Editor scrapes (#73, [[acquisition-tooling#drag-drop-aids]]).

    **Test steps:**

    * drop a selection: an image-suffixed URL plus the selected markup around it
    * verify it went to `submit_page` with its fragment, and nothing was downloaded as an image
    """
    image_downloads = saved_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    submit = mocker.patch.object(image_downloads, "submit")
    submit_page = mocker.patch.object(image_downloads, "submit_page")
    data = _url_mime_data("https://example.com/photo.jpg")
    data.setHtml(SELECTION_HTML)

    assert drag_onto_images_dock(saved_widget, qtbot, data) == (True, True)

    submit_page.assert_called_once_with(UrlDrop(url="https://example.com/photo.jpg", fragment=SELECTION_HTML))
    submit.assert_not_called()


DROP_TARGET_PATH: Final = Path.cwd() / "fake" / "drop-target" / "info.rehu"
"""The resource the end-to-end drop tests write screenshots beside (:func:`screenshots_on_disk`)."""

DROPPED_FILE: Final = Path("/fake/downloads/dropped.jpg")
"""The local file those tests drop, read through the faked filesystem."""


@fixture
def screenshots_on_disk(mocker: MockerFixture) -> list[Path]:
    """What :data:`DROP_TARGET_PATH`'s directory holds, faked at the filesystem's edge and grown by every
    screenshot written into it (#73).

    Only the edges are replaced -- the listers the images list and the numbering read, the ``.tc`` probe
    and the exclusive create `~rehuco_core.save_screenshot` makes, and the read of :data:`DROPPED_FILE`
    -- and every other path is handed to the real filesystem, so a drop runs everything between the dock
    and the list's rows for real: the filter, `ImageDownloads`, the pipeline, the organizer, the
    numbering and the rescan.

    :param mocker: pytest-mock fixture.
    :returns: the directory's screenshots, in the order written.
    """
    files: list[Path] = []
    directory = DROP_TARGET_PATH.parent
    real_exists = Path.exists
    real_open = Path.open
    real_read_bytes = Path.read_bytes

    def exists(path: Path, *args: Any, **kwargs: Any) -> bool:
        return path in files if path.parent == directory else real_exists(path, *args, **kwargs)

    def open_path(path: Path, *args: Any, **kwargs: Any) -> Any:
        # an exclusive create is how save_screenshot writes; anything else (the .rehu read back by the
        # inspection docks) goes to the real filesystem, and finds nothing there
        if path.parent != directory or (args[0] if args else kwargs.get("mode")) != "xb":
            return real_open(path, *args, **kwargs)
        files.append(path)
        return mocker.mock_open()()

    def read_bytes(path: Path) -> bytes:
        return b"\xff\xd8\xff" if path == DROPPED_FILE else real_read_bytes(path)

    def listing(*_args: Any, **_kwargs: Any) -> list[Path]:
        return sorted(files)

    mocker.patch.object(Path, "exists", autospec=True, side_effect=exists)
    mocker.patch.object(Path, "open", autospec=True, side_effect=open_path)
    mocker.patch.object(Path, "read_bytes", autospec=True, side_effect=read_bytes)
    mocker.patch("rehuco_core.rehu_screenshot_acquisition.scan_rehu_screenshot_files", side_effect=listing)
    mocker.patch("rehuco_agent.documents.rehu_document_model.scan_rehu_screenshot_files", side_effect=listing)
    mocker.patch("rehuco_agent.documents.rehu_document_model.scan_unconverted_screenshots", return_value=[])
    return files


@fixture
def drop_target_widget(qtbot: QtBot, screenshots_on_disk: list[Path]) -> DocumentWidget:
    """A widget over :data:`DROP_TARGET_PATH`, built only once its directory is faked -- the lister the
    images list reads through is chosen when the model builds its scanner.

    :param qtbot: pytest-qt bot.
    :param screenshots_on_disk: the faked directory, requested for its ordering only.
    :returns: the widget.
    """
    del screenshots_on_disk
    model = RehuDocumentModel(
        RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}, DROP_TARGET_PATH)
    )
    widget = DocumentWidget(model)
    qtbot.addWidget(widget)
    return widget


def test_a_dropped_local_file_adds_one_row_to_the_images_list(
    drop_target_widget: DocumentWidget, screenshots_on_disk: list[Path], qtbot: QtBot
) -> None:
    """The issue's own acceptance test (#73): a ``file:`` drop on the Images dock ends as one more row in
    its list -- through the real filter, `ImageDownloads`, pipeline, organizer, numbering and rescan,
    with only the filesystem faked.

    **Test steps:**

    * open a document over an empty screenshot directory, and verify its list is empty
    * drop a local ``.jpg`` on the Images dock
    * verify one file was written, as ``info00.jpg``, and the list shows exactly that one row
    """
    assert image_selector(drop_target_widget).screenshot_paths() == []
    data = local_file_mime_data(DROPPED_FILE)

    assert drag_onto_images_dock(drop_target_widget, qtbot, data) == (True, True)

    written = DROP_TARGET_PATH.parent / "info00.jpg"
    assert screenshots_on_disk == [written]
    assert image_selector(drop_target_widget).screenshot_paths() == [written]


def test_a_dropped_png_payload_adds_one_row_to_the_images_list(
    drop_target_widget: DocumentWidget, screenshots_on_disk: list[Path], qtbot: QtBot
) -> None:
    """The acceptance test's other half (#73): a drop carrying its own ``image/png`` data ends as one
    more row too, written under the extension its mime type names.

    **Test steps:**

    * open a document over an empty screenshot directory, and verify its list is empty
    * drop ``image/png`` data on the Images dock
    * verify one file was written, as ``info00.png``, and the list shows exactly that one row
    """
    assert image_selector(drop_target_widget).screenshot_paths() == []
    data = image_bytes_mime_data("image/png")

    assert drag_onto_images_dock(drop_target_widget, qtbot, data) == (True, True)

    written = DROP_TARGET_PATH.parent / "info00.png"
    assert screenshots_on_disk == [written]
    assert image_selector(drop_target_widget).screenshot_paths() == [written]


def test_an_acquired_image_refreshes_the_conversion_backup_actions(
    saved_widget: DocumentWidget, mocker: MockerFixture
) -> None:
    """`ImageDownloads.acquired` refreshes `.ConversionBackupActions`, since an acquisition writing
    into an occupied slot can leave a new backup behind that no other seam re-reads for (#73).

    **Test steps:**

    * mock the widget's `ConversionBackupActions.refresh`
    * fire `ImageDownloads.acquired`
    * verify `refresh` was called once
    """
    image_downloads = saved_widget.sub_docks._DocumentSubDocks__image_downloads  # type: ignore[attr-defined]  # pylint: disable=protected-access
    conversion_backups = saved_widget.sub_docks._DocumentSubDocks__conversion_backups  # type: ignore[attr-defined]  # pylint: disable=protected-access
    refresh = mocker.patch.object(conversion_backups, "refresh")

    image_downloads.acquired.emit()

    refresh.assert_called_once()


# endregion


def test_the_folder_an_exported_file_is_named_relative_to_is_the_records(
    saved_widget: DocumentWidget, widget: DocumentWidget
) -> None:
    """Files taken out of a document are named relative to its record's folder (#395); a document with no path has
    none to be relative to, and they are named by their own name.

    **Test steps:**

    * ask a saved document and a pathless one for that folder
    * verify the saved record's folder, and none
    """
    saved = saved_widget.sub_docks._DocumentSubDocks__record_folder()  # type: ignore[attr-defined]  # pylint: disable=protected-access
    pathless = widget.sub_docks._DocumentSubDocks__record_folder()  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert saved == LOG_DOCUMENT_PATH.parent
    assert pathless is None
