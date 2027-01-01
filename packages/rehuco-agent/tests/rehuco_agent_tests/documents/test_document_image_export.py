"""Tests for how a document hands its one image exporter to everything that takes an image out of the app (#485).

The exporter's own behavior is covered with the widgets that use it; these cover the wiring only the document owns:
the viewer a document opens stages under the document's id, the Content Images grid is built holding the document's
exporter, and a type switch that rebuilds the form hands it over again.
"""

from pathlib import Path

from borco_pyside.widgets import MessageBannerRow
from PySide6.QtGui import QGuiApplication, QImage
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.content_images import ImageCopies
from rehuco_agent.documents.document_widget import DocumentWidget
from rehuco_agent.documents.files_view import FilesView
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel
from rehuco_agent.fields.fields_form import FieldsForm
from rehuco_agent.fields.widgets import PathImageSource
from rehuco_core import RehuDocument

from .test_document_widget import (  # noqa: F401  # pylint: disable=unused-import
    banner,
    content_images_view,
    files_dock,
    fixture_refimages_model,
    fixture_refimages_widget,
)

__EXPORTER = "_DocumentSubDocks__image_exporter"


@mark.usefixtures("real_path_stat", "clipboard")
def test_copying_from_a_viewer_the_document_opened_stages_the_image_under_the_documents_id(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """Copy in a lightbox a document opens puts a staged copy named by the document's id on the clipboard -- the
    origin the document reports and the exporter the lightbox was given are the same ones.

    **Test steps:**

    * over a document in a real folder holding a picture, open a folder viewer from the Files sub-dock
    * trigger the viewer's Copy
    * verify the clipboard holds the staged file named by the document's id and the picture's name
    """
    folder = tmp_path / "Pack"
    folder.mkdir()
    picture = folder / "a.png"
    image = QImage(8, 6, QImage.Format.Format_RGB32)
    assert image.save(str(picture))
    document = RehuDocument.new(folder / "info.rehu")
    widget = DocumentWidget(RehuDocumentModel(document))
    qtbot.addWidget(widget)
    view = files_dock(widget).widget()
    assert isinstance(view, FilesView)
    view.images_activated.emit([picture], picture)
    viewer = widget.sub_docks._DocumentSubDocks__image_viewer  # type: ignore[attr-defined]  # pylint: disable=protected-access
    assert viewer is not None
    assert viewer.copy_action is not None

    viewer.copy_action.trigger()

    held = QGuiApplication.clipboard().mimeData()
    assert held is not None
    assert document.id
    assert [Path(url.toLocalFile()).name for url in held.urls()] == [f"rehu-{document.id}__a.png"]


def test_the_content_images_grid_is_built_with_the_documents_exporter(refimages_widget: DocumentWidget) -> None:
    """The grid takes images out through the document's exporter, so what it drags and copies is named like what its
    lightbox and its strip hand over.

    **Test steps:**

    * build a widget over a reference pack
    * verify its Content Images grid holds the very exporter the sub-docks do
    """
    grid = content_images_view(refimages_widget)

    exporter = getattr(refimages_widget.sub_docks, __EXPORTER, None)
    assert exporter is not None
    assert grid._ContentImagesView__exporter is exporter  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_a_type_switch_hands_the_rebuilt_form_the_exporter_again(
    refimages_widget: DocumentWidget, refimages_model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """A switch rebuilds the form, whose fresh fields are built after the owner hands over the exporter -- so the
    hand-over runs again, with the same exporter, before they are.

    **Test steps:**

    * spy on the form's hand-over and switch the document's type
    * verify it ran again, with the sub-docks' exporter
    """
    handed = mocker.spy(FieldsForm, "connect_image_export")
    exporter = getattr(refimages_widget.sub_docks, __EXPORTER)

    refimages_model.resource_type = "tutorial"

    assert handed.call_count == 1
    assert handed.call_args.args[1] is exporter


def start_copy(widget: DocumentWidget, mocker: MockerFixture) -> ImageCopies:
    """Have the Content Images grid copy images in a thread that never answers, and its banner due.

    :param widget: the document.
    :param mocker: pytest-mock fixture.
    :returns: what copies.
    """
    mocker.patch("rehuco_agent.documents.content_images.image_copies.threading.Thread")
    copies = content_images_view(widget).copies
    assert copies is not None
    copies.copy(PathImageSource([Path("a.png"), Path("b.png")]), [0, 1])
    delay = copies._ImageCopies__delay  # type: ignore[attr-defined]  # pylint: disable=protected-access
    delay.stop()
    delay.timeout.emit()
    return copies


def copy_rows(widget: DocumentWidget) -> list[MessageBannerRow]:
    """The document's banners on a copy.

    :param widget: the document.
    :returns: them.
    """
    return [row for row in banner(widget).rows if row.text.startswith("Copying")]


def test_a_copy_of_many_images_has_a_banner_in_the_document_with_a_cancel(
    refimages_widget: DocumentWidget, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """The document's own strip says what is copied and how far it is; its *Cancel* ends it (#817).

    **Test steps:**

    * start a copy of two images and let its banner come
    * verify the text, click *Cancel*, and verify the banner is gone
    """
    copies = start_copy(refimages_widget, mocker)
    (row,) = copy_rows(refimages_widget)
    assert row.text == "Copying 2 images…"
    assert row.live == "0 done"
    assert row.action is not None
    assert row.action.text() == "Cancel"

    row.action.trigger()

    qtbot.waitUntil(lambda: not copies.notice)
    assert not copy_rows(refimages_widget)


def test_closing_the_document_ends_its_copy(refimages_widget: DocumentWidget, mocker: MockerFixture) -> None:
    """Nothing is put on the clipboard for a document that is gone (#817).

    **Test steps:**

    * start a copy and detach the document's sub-docks
    * verify the copy is over
    """
    copies = start_copy(refimages_widget, mocker)
    refimages_widget.sub_docks.detach()
    assert not copies.notice


def test_a_type_switch_that_drops_the_grid_ends_its_copy(
    refimages_widget: DocumentWidget, refimages_model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """The banner goes with the grid (#817).

    **Test steps:**

    * start a copy and switch the document to a type with no Content Images
    * verify the copy is over and the banner gone
    """
    start_copy(refimages_widget, mocker)
    stop = mocker.spy(ImageCopies, "cancel")
    refimages_model.resource_type = "tutorial"
    assert stop.call_count >= 1
    assert not copy_rows(refimages_widget)


def test_a_preview_moving_to_another_record_ends_the_copy(
    refimages_widget: DocumentWidget, refimages_model: RehuDocumentModel, mocker: MockerFixture
) -> None:
    """Also with the Content Images dock closed, when nothing is listed again: the banner is not the next record's
    (#817).

    **Test steps:**

    * start a copy with the dock closed, and have the document leave the pack it listed
    * verify the copy is over and the banner gone
    """
    del refimages_model
    copies = start_copy(refimages_widget, mocker)
    getattr(refimages_widget.sub_docks, "_DocumentSubDocks__leave_content_images")()
    assert not copies.notice
    assert not copy_rows(refimages_widget)
