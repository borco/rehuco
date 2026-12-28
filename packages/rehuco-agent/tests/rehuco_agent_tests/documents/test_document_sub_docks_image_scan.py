"""Tests for *Scan Images* in a document's Content Images dock (#323): offered with a queue, and the dock brought up to
date as a scan stops."""

# the sub-docks' parts are private
# pylint: disable=protected-access

from collections.abc import Iterator
from pathlib import Path
from typing import Final

from pytest import fixture
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.content_images import ContentImagesModel, ContentImagesView
from rehuco_agent.documents.content_images import content_images_model as model_module
from rehuco_agent.documents.document_widget import DocumentWidget
from rehuco_agent.documents.image_scans import ImageScans
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel
from rehuco_core import RehuDocument, ScanImagesJob, TaskQueue

from .test_document_widget import content_images_dock, content_images_view

RECORD: Final = Path.cwd() / "fake" / "refimages" / "info.rehu"

TIMEOUT: Final = 5000
"""How long a test waits for the worker thread, in milliseconds."""


@fixture(name="queue")
def fixture_queue() -> Iterator[TaskQueue]:
    """A real queue, shut down after the test.

    :returns: the queue.
    """
    queue = TaskQueue()
    yield queue
    queue.shutdown()


@fixture(name="widget")
def fixture_widget(qtbot: QtBot, queue: TaskQueue, mocker: MockerFixture) -> Iterator[DocumentWidget]:
    """A reference pack's document over a queue, its folder holding no images and its scans doing nothing.

    :param qtbot: pytest-qt fixture.
    :param queue: the queue.
    :param mocker: pytest-mock fixture.
    :returns: the widget, detached after the test.
    """
    mocker.patch.object(model_module, "enumerate_content_images", return_value=[])
    mocker.patch.object(ScanImagesJob, "run")
    model = RehuDocumentModel(RehuDocument({"type": "ReferenceImages", "sources": [{"title": "Hands"}]}, RECORD))
    widget = DocumentWidget(model, task_queue=queue)
    qtbot.addWidget(widget)
    yield widget
    widget.detach()


def scans_of(widget: DocumentWidget) -> ImageScans:
    """A document's image scans.

    :param widget: the document's widget.
    :returns: them.
    """
    scans = widget.sub_docks._DocumentSubDocks__image_scans  # type: ignore[attr-defined]
    assert isinstance(scans, ImageScans)
    return scans


def test_the_dock_offers_the_documents_scan(widget: DocumentWidget) -> None:
    """**Test steps:**

    * build a reference pack's widget with a queue
    * verify its grid carries the document's own action, enabled
    """
    view = content_images_view(widget)

    assert isinstance(view, ContentImagesView)
    assert view.scan_action is scans_of(widget).scan_action
    assert scans_of(widget).scan_action.isEnabled()


def test_a_document_with_no_queue_offers_no_scan(qtbot: QtBot) -> None:
    """**Test steps:**

    * build a reference pack's widget with no queue
    * verify its grid carries no scan action
    """
    model = RehuDocumentModel(RehuDocument({"type": "ReferenceImages", "sources": [{"title": "Hands"}]}))
    widget = DocumentWidget(model)
    qtbot.addWidget(widget)

    assert content_images_view(widget).scan_action is None


def test_a_scan_that_stops_is_read_by_a_dock_that_is_up(
    widget: DocumentWidget, queue: TaskQueue, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A closed dock reads the scan as it is shown, so only an open one is told.

    **Test steps:**

    * run a scan with the dock closed, then with it open
    * verify the dock's model read its rows again only the second time
    """
    refreshed = mocker.patch.object(ContentImagesModel, "refresh_scan")

    with qtbot.waitSignal(scans_of(widget).scan_stopped, timeout=TIMEOUT):
        queue.enqueue(ScanImagesJob(RECORD))
    refreshed.assert_not_called()

    content_images_dock(widget).toggleView(True)
    with qtbot.waitSignal(scans_of(widget).scan_stopped, timeout=TIMEOUT):
        queue.enqueue(ScanImagesJob(RECORD))
    refreshed.assert_called_once()
