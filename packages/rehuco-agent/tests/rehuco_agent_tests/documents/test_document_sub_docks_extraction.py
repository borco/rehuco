"""Tests for a document whose Content Images dock fills its record's store (#804): what leaving the record queues, what
hiding the dock takes back, which document goes first, and what a move or a record that may not be written holds up.

The packs are real files, and every read of an image waits until a test lets it, so a pack stays unfinished for as long
as a test needs it to.
"""

# the sub-docks' parts are private
# pylint: disable=protected-access

import json
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from typing import Any, Final

from PySide6.QtGui import QImage
from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.content_images import ContentImagesModel
from rehuco_agent.documents.content_images.scan_reader import ScanReader
from rehuco_agent.documents.document_widget import DocumentWidget
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel
from rehuco_agent.fields.widgets.detection_markers import DetectionMarker
from rehuco_agent.fields.widgets.image_source import markers_of, redaction_of
from rehuco_agent.fields.widgets.redaction_effect import RedactionEffect
from rehuco_agent.settings.reference_images_settings import shared_reference_images_settings
from rehuco_core import (
    PRIORITY_IDLE,
    REDACT_STEP,
    TAG_STEP,
    AnalysisStep,
    AnalysisSteps,
    ArchiveCache,
    BlurBox,
    BlurClass,
    ContentImageEntry,
    ImageAnalyzer,
    ImageMarks,
    LockReason,
    LockReasonKind,
    MoveRecordJob,
    PartRule,
    RehuDocument,
    ScanImagesJob,
    TaskQueue,
    enumerate_content_images,
    scan_key,
    scan_sidecar_path,
    set_image_marks,
)

from rehuco_agent_tests.documents.content_images.conftest import png_bytes
from rehuco_agent_tests.documents.test_checksum_actions import (  # noqa: F401  # pylint: disable=unused-import
    GateJob,
    fixture_held,
    fixture_queue,
    queued_rows,
)

from .test_document_widget import content_images_dock

pytestmark = mark.usefixtures("real_path_stat", "held", "reads")

NAMES: Final = ("a.png", "b.png", "c.png")
WAIT_SECONDS: Final = 10.0
"""How long a test waits for another thread before it fails."""


class Reads:  # pylint: disable=too-few-public-methods
    """Holds every read of an image until told otherwise.

    :param mocker: pytest-mock fixture.
    """

    def __init__(self, mocker: MockerFixture) -> None:
        self.names: Final[list[str]] = []
        """Every image read, or its header, as its read began."""
        self.released: Final = Event()
        """Set to let every read go on."""
        fetch = ArchiveCache.fetch

        def held(cache: ArchiveCache, entry: ContentImageEntry, limit: int | None = None) -> bytes:
            self.names.append(entry.name)
            assert self.released.wait(WAIT_SECONDS)
            return fetch(cache, entry, limit)

        mocker.patch.object(ArchiveCache, "fetch", autospec=True, side_effect=held)


@fixture(name="reads")
def fixture_reads(mocker: MockerFixture) -> Iterator[Reads]:
    """Every read, held until the test ends at the latest.

    :param mocker: pytest-mock fixture.
    :returns: them.
    """
    reads = Reads(mocker)
    yield reads
    reads.released.set()


def record_at(folder: Path) -> Path:
    """Write a reference pack's record, its id its folder's name.

    :param folder: its folder; made.
    :returns: its ``.rehu``.
    """
    folder.mkdir()
    with zipfile.ZipFile(folder / "pack.zip", "w") as archive:
        for index, name in enumerate(NAMES):
            # no two alike: images are told apart by their contents
            archive.writestr(name, png_bytes(40, 20) + bytes([index]))
    record = folder / "info.rehu"
    data = {"type": "ReferenceImages", "id": folder.name, "sources": [{"title": folder.name}]}
    record.write_text(json.dumps(data), encoding="utf-8")
    return record


@fixture(name="record")
def fixture_record(tmp_path: Path) -> Path:
    """A reference pack of three images.

    :param tmp_path: where it is.
    :returns: its ``.rehu``.
    """
    return record_at(tmp_path / "hands")


type OpenRecord = Callable[[Path], DocumentWidget]


@fixture(name="open_record")
def fixture_open_record(qtbot: QtBot, queue: TaskQueue) -> OpenRecord:
    """Opens records, their Content Images docks up and their images listed.

    :param qtbot: pytest-qt fixture.
    :param queue: the queue.
    :returns: the opener.
    """

    def open_record(record: Path) -> DocumentWidget:
        data = json.loads(record.read_text(encoding="utf-8"))
        widget = DocumentWidget(RehuDocumentModel(RehuDocument(data, record)), task_queue=queue)
        qtbot.addWidget(widget, before_close_func=DocumentWidget.detach)
        content_images_dock(widget).toggleView(True)
        qtbot.waitUntil(lambda: len(images_of(widget).entries) == len(NAMES))
        return widget

    return open_record


def images_of(widget: DocumentWidget) -> ContentImagesModel:
    """A document's content images.

    :param widget: the document's widget.
    :returns: their model.
    """
    model = widget.sub_docks._DocumentSubDocks__content_images_model  # type: ignore[attr-defined]
    assert isinstance(model, ContentImagesModel)
    return model


def scans(queue: TaskQueue) -> list[tuple[Path | None, str, bool, int]]:
    """The scans queued.

    :param queue: the queue.
    :returns: each one's record, the id it carries, whether it is idle, and its priority.
    """
    found: list[tuple[Path | None, str, bool, int]] = []
    for row in queued_rows(queue):
        job = queue.job(row.serial)
        if isinstance(job, ScanImagesJob):
            found.append((job.source, job.resource_id, job.idle, row.priority))
    return found


class Load(Thread):
    """An image waited for as a loader's thread does.

    :param images: the document's images.
    """

    def __init__(self, images: ContentImagesModel) -> None:
        super().__init__(daemon=True)
        self.__source: Final = images.source
        self.image: QImage | None = None
        """What came, once the thread is over."""
        self.start()

    def run(self) -> None:
        """Load the last image."""
        self.image = self.__source.load(len(NAMES) - 1, 10)


# region leaving the record


def test_a_change_of_the_analysis_settings_reaches_an_open_dock(
    mocker: MockerFixture, open_record: OpenRecord, record: Path
) -> None:
    """The dock follows the settings as they change, with no need to list the images again (#805).

    **Test steps:**

    * open a record with analysis off, its analyzer holding a step that has something to run
    * turn analysis on, and verify an image is held
    * turn it off, and verify none is
    """
    analyzer = ImageAnalyzer(AnalysisSteps((AnalysisStep(TAG_STEP, 1),)), workers=1)
    mocker.patch("rehuco_agent.documents.content_images.content_images_model.DEFAULT_IMAGE_ANALYZER", analyzer)
    images = images_of(open_record(record))
    settings = shared_reference_images_settings().analysis
    assert not images.source.is_held(0)

    settings.analyze_on_read = True
    assert images.source.is_held(0)

    settings.analyze_on_read = False
    assert not images.source.is_held(0)


def test_a_change_of_the_detector_reaches_an_open_dock(
    mocker: MockerFixture, open_record: OpenRecord, record: Path
) -> None:
    """The images already on screen wait for the detector just chosen, and go on when there is none (#324).

    **Test steps:**

    * have the redaction step follow the setting, as the app does before any window
    * open a record with redaction on and no detector, and verify no image is held
    * choose a detector, and verify one is
    * choose none, and verify none is
    """
    steps = AnalysisSteps(())
    analyzer = ImageAnalyzer(steps, workers=1)
    mocker.patch("rehuco_agent.documents.content_images.content_images_model.DEFAULT_IMAGE_ANALYZER", analyzer)
    settings: Any = shared_reference_images_settings().analysis
    settings.redaction_enabled = True
    settings.analyze_on_read = True

    def use(detector: str) -> None:
        steps.register(AnalysisStep(REDACT_STEP, 1 if detector else 0))

    settings.detector_changed.connect(use)
    images = images_of(open_record(record))
    assert not images.source.is_held(0)

    settings.detector = "server:http://localhost"
    assert images.source.is_held(0)

    settings.detector = ""
    assert not images.source.is_held(0)


def test_an_open_dock_redraws_as_the_redaction_settings_change(
    open_record: OpenRecord, record: Path, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """What is drawn over an image is as the settings say now, with nothing scanned again (#325).

    **Test steps:**

    * open a record whose images each have one region stored, redaction off, and verify nothing is to be drawn
    * turn redaction on, change the effect, then switch the region's part off; verify each reaches the open dock, which
      is told to redraw
    * turn the detection markers on, and verify the dock is told to redraw and has the region's marker (#813)
    * turn redaction off with the markers still on, and verify the marker is gone
    """
    box = BlurBox(BlurClass.FEMALE_NIPPLES, 0.5, 0.25, 0.25, 0.75, 0.75)
    mocker.patch.object(ScanReader, "blur_boxes", return_value=(box,))
    settings: Any = shared_reference_images_settings().analysis
    images = images_of(open_record(record))
    assert redaction_of(images.source, 0) is None

    with qtbot.waitSignal(images.released):
        settings.redaction_enabled = True
    drawn = redaction_of(images.source, 0)
    assert drawn is not None
    assert (len(drawn.areas), drawn.effect) == (1, RedactionEffect.BLUR)

    with qtbot.waitSignal(images.released):
        settings.rules = replace(settings.rules, effect=RedactionEffect.SOLID)
    drawn = redaction_of(images.source, 0)
    assert drawn is not None
    assert drawn.effect is RedactionEffect.SOLID

    with qtbot.waitSignal(images.released):
        settings.rules = replace(settings.rules, female_nipples=PartRule(redacted=False))
    drawn = redaction_of(images.source, 0)
    assert drawn is None

    assert markers_of(images.source, 0) == ()
    with qtbot.waitSignal(images.released):
        settings.show_detection_markers = True
    assert markers_of(images.source, 0) == (DetectionMarker.YELLOW,)

    with qtbot.waitSignal(images.released):
        settings.redaction_enabled = False
    assert markers_of(images.source, 0) == ()


def test_an_open_dock_follows_the_records_marks_as_it_is_read(
    open_record: OpenRecord, record: Path, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """What the record says of an image by hand reaches the dock as it opens and as it is read again (#814).

    **Test steps:**

    * skip an image in the record, open it with redaction on, and verify nothing is to be drawn over that image
    * write it as no longer skipped, revert the document, and verify the region is drawn over
    """
    box = BlurBox(BlurClass.FEMALE_NIPPLES, 0.5, 0.25, 0.25, 0.75, 0.75)
    mocker.patch.object(ScanReader, "blur_boxes", return_value=(box,))
    shared_reference_images_settings().analysis.redaction_enabled = True
    key = scan_key(enumerate_content_images(record)[0])

    def write(marks: ImageMarks) -> None:
        document = RehuDocument.load(record)
        set_image_marks(document, {key: marks})
        document.save()

    write(ImageMarks(skip=True))
    widget = open_record(record)
    images = images_of(widget)

    assert [redaction_of(images.source, index) is None for index in range(2)] == [True, False]

    write(ImageMarks())
    with qtbot.waitSignal(images.released):
        widget.model.revert()

    assert redaction_of(images.source, 0) is not None


def test_a_change_of_the_analysis_settings_passes_a_document_without_content_images(
    qtbot: QtBot, queue: TaskQueue, tmp_path: Path
) -> None:
    """A document of another type has no dock to tell (#805).

    **Test steps:**

    * open a tutorial, then turn analysis on
    * verify it has no content images dock still
    """
    record = tmp_path / "info.rehu"
    record.write_text(json.dumps({"type": "Tutorial", "id": "other"}), encoding="utf-8")
    model = RehuDocumentModel(RehuDocument(json.loads(record.read_text(encoding="utf-8")), record))
    widget = DocumentWidget(model, task_queue=queue)
    qtbot.addWidget(widget, before_close_func=DocumentWidget.detach)

    shared_reference_images_settings().analysis.analyze_on_read = True

    assert widget.findChild(ContentImagesModel) is None


def test_closing_a_document_queues_a_scan_of_what_is_left(
    open_record: OpenRecord, record: Path, queue: TaskQueue
) -> None:
    """The pack not finished is finished later, behind every other job; closing says so once.

    **Test steps:**

    * open a pack and close it with nothing read yet, twice over
    * verify one idle scan of it at 20, carrying its id
    """
    widget = open_record(record)

    widget.detach()
    widget.detach()

    assert scans(queue) == [(record, "hands", True, PRIORITY_IDLE)]


def test_closing_a_finished_pack_queues_nothing(
    open_record: OpenRecord, record: Path, queue: TaskQueue, reads: Reads, qtbot: QtBot
) -> None:
    """**Test steps:**

    * open a pack, wait until all of it is extracted and close it
    * verify no scan is queued and its sidecar is written
    """
    widget = open_record(record)
    reads.released.set()
    qtbot.waitUntil(lambda: images_of(widget).record_left_over is None)

    widget.detach()

    assert not scans(queue)
    qtbot.waitUntil(scan_sidecar_path(record).exists)


def test_closing_a_document_whose_images_were_never_shown_queues_nothing(
    qtbot: QtBot, record: Path, queue: TaskQueue
) -> None:
    """It was no open pack: a record looked at for its details is not scanned for it.

    **Test steps:**

    * open a pack's document with its dock closed, and close it
    * verify no scan is queued
    """
    data = json.loads(record.read_text(encoding="utf-8"))
    widget = DocumentWidget(RehuDocumentModel(RehuDocument(data, record)), task_queue=queue)
    qtbot.addWidget(widget)

    widget.detach()

    assert not scans(queue)


def test_a_preview_that_moves_on_leaves_a_scan_of_the_record_before(
    open_record: OpenRecord, record: Path, tmp_path: Path, queue: TaskQueue, qtbot: QtBot
) -> None:
    """The next record is loaded into the same docks, so each is left as the one after it arrives, under its own name
    and id.

    **Test steps:**

    * open a pack and load another in its place, then close
    * verify a scan of the first as the second came, and one of the second at the close
    """
    other = record_at(tmp_path / "feet")
    widget = open_record(record)

    widget.model.load(other)
    qtbot.waitUntil(lambda: any(entry.archive == other.parent / "pack.zip" for entry in images_of(widget).entries))
    assert scans(queue) == [(record, "hands", True, PRIORITY_IDLE)]

    widget.detach()
    assert scans(queue)[1:] == [(other, "feet", True, PRIORITY_IDLE)]


# endregion

# region letting go of the screen


def test_hiding_the_dock_leaves_nobody_waiting(
    open_record: OpenRecord, record: Path, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """What the grid asked for is taken back, and what was found so far written rather than kept for the timer.

    **Test steps:**

    * wait for an image as the grid does, and close the dock
    * verify the wait ended with no image, and the store was told to write
    """
    widget = open_record(record)
    flushed = mocker.spy(ContentImagesModel, "flush")
    load = Load(images_of(widget))
    qtbot.wait(50)
    assert load.is_alive()

    content_images_dock(widget).toggleView(False)

    load.join(WAIT_SECONDS)
    assert load.image is not None and load.image.isNull()
    flushed.assert_called()


def test_the_document_in_front_goes_first(
    open_record: OpenRecord, record: Path, tmp_path: Path, mocker: MockerFixture
) -> None:
    """Told as each comes to the front, and once: coming to the front again changes nothing.

    **Test steps:**

    * open two packs, bring the first to the front twice, then the second
    * verify what each one's images were told, and in what order
    """
    first, second = open_record(record), open_record(record_at(tmp_path / "feet"))
    told = mocker.spy(ContentImagesModel, "set_active")

    first.take_focus()
    first.take_focus()
    second.take_focus()

    assert [call.args for call in told.call_args_list] == [
        (images_of(first), True),
        (images_of(first), False),
        (images_of(second), True),
    ]


def test_a_document_without_content_images_takes_the_first_place_too(
    open_record: OpenRecord, record: Path, queue: TaskQueue, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """The pack behind it is no longer what is looked at: what it asked for goes behind, and what it found is written.

    **Test steps:**

    * bring a pack to the front, then a tutorial
    * verify the pack was told it is not in front any more, and to write
    """
    pack = open_record(record)
    tutorial = DocumentWidget(
        RehuDocumentModel(RehuDocument({"type": "Tutorial", "sources": [{"title": "Hands"}]})), task_queue=queue
    )
    qtbot.addWidget(tutorial, before_close_func=DocumentWidget.detach)
    pack.take_focus()
    told = mocker.spy(ContentImagesModel, "set_active")
    flushed = mocker.spy(ContentImagesModel, "flush")

    tutorial.take_focus()

    told.assert_called_once_with(images_of(pack), False)
    flushed.assert_called_once_with(images_of(pack))


# endregion

# region what may not be written


def test_a_pack_whose_record_is_being_moved_waits(
    open_record: OpenRecord, record: Path, queue: TaskQueue, reads: Reads, qtbot: QtBot
) -> None:
    """The move compares the original's files, so nothing is written beside it, and leaving it queues nothing; once the
    move is out of the queue's way the rest goes on.

    **Test steps:**

    * queue a move of a record, open the record
    * verify the rest is not read
    * cancel the move
    * verify it is read, and closing the document queues its scan
    """
    move = MoveRecordJob(record)
    serial = queue.enqueue(move)
    widget = open_record(record)
    qtbot.wait(100)
    assert (reads.names, images_of(widget).record_left_over) == ([], None)

    queue.cancel(serial)

    qtbot.waitUntil(lambda: bool(reads.names))
    widget.detach()
    assert scans(queue) == [(record, "hands", True, PRIORITY_IDLE)]


@mark.parametrize("moving", [param("hands", id="the one left"), param("feet", id="the one that came")])
def test_a_move_holds_up_its_own_record_only(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    open_record: OpenRecord, record: Path, tmp_path: Path, queue: TaskQueue, qtbot: QtBot, moving: str
) -> None:
    """A preview moving on is told of the new record's moves while the old one's images are still listed.

    **Test steps:**

    * queue a move of one of two records, open the first and load the second in its place, then close
    * verify only the other one's scan is queued
    """
    other = record_at(tmp_path / "feet")
    queue.enqueue(MoveRecordJob(tmp_path / moving / "info.rehu"))
    widget = open_record(record)

    widget.model.load(other)
    qtbot.waitUntil(lambda: any(entry.archive == other.parent / "pack.zip" for entry in images_of(widget).entries))
    widget.detach()

    assert [name for _source, name, _idle, _priority in scans(queue)] == ["feet" if moving == "hands" else "hands"]


def test_a_record_that_went_keeps_nothing(
    open_record: OpenRecord, record: Path, queue: TaskQueue, reads: Reads, qtbot: QtBot
) -> None:
    """Its images are listed again and shown without the store, which would write beside a record that is not there.

    **Test steps:**

    * open a pack and have its record go, then every read go on
    * verify the images are listed again, nothing is left over, and closing writes and queues nothing
    """
    widget = open_record(record)
    images = images_of(widget)

    with qtbot.waitSignal(images.modelReset):
        widget.model.lock_reasons = [LockReason(LockReasonKind.MISSING, "not there")]
    reads.released.set()

    assert len(images.entries) == len(NAMES)
    assert images.record_left_over is None
    widget.detach()
    qtbot.wait(100)
    assert not scans(queue)
    assert not scan_sidecar_path(record).exists()


def test_a_record_that_came_back_is_extracted_again(open_record: OpenRecord, record: Path, qtbot: QtBot) -> None:
    """Listed again on its own, with nothing to press.

    **Test steps:**

    * open a pack, have its record go and come back
    * verify the images are listed again and are left to extract
    """
    widget = open_record(record)
    images = images_of(widget)
    with qtbot.waitSignal(images.modelReset):
        widget.model.lock_reasons = [LockReason(LockReasonKind.MISSING, "not there")]

    with qtbot.waitSignal(images.modelReset):
        widget.model.lock_reasons = []

    assert images.record_left_over == record


# endregion
