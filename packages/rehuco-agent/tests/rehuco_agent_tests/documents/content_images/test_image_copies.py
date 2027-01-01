"""Tests for copying several images out at once, off the GUI thread (#817)."""

import threading
from collections.abc import Callable, Iterator
from pathlib import Path

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction, QGuiApplication, QImage
from pytest import LogCaptureFixture, fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.content_images import ImageCopies
from rehuco_agent.documents.content_images.image_copies import NOTICE_DELAY_MS
from rehuco_agent.fields.widgets import ImageExporter
from rehuco_agent.fields.widgets.image_export import ExportReport
from rehuco_agent.fields.widgets.image_source import PathImageSource
from rehuco_agent.logged_banner import Notice

pytestmark = mark.usefixtures("real_path_stat", "clipboard")


class GatedSource(PathImageSource):
    """Images whose reads wait for a test's word, from the second one on."""

    def __init__(self, paths: list[Path]) -> None:
        super().__init__(paths)
        self.reached = threading.Event()
        """Set once a read waits."""
        self.release = threading.Event()

    def read(self, index: int) -> bytes | None:
        """See `~rehuco_agent.fields.widgets.image_source.ImageSource`."""
        if index:
            self.reached.set()
            self.release.wait(30)
        return super().read(index)


@fixture(name="paths")
def fixture_paths(tmp_path: Path) -> list[Path]:
    """Three images."""
    paths = [tmp_path / f"{name}.png" for name in "abc"]
    for path in paths:
        assert QImage(4, 4, QImage.Format.Format_RGB32).save(str(path))
    return paths


@fixture(name="gated")
def fixture_gated(paths: list[Path]) -> Iterator[GatedSource]:
    """The images behind a gate, opened at teardown whatever happened."""
    source = GatedSource(paths)
    yield source
    source.release.set()


@fixture(name="copies")
def fixture_copies(qapp: object, tmp_path: Path, delete_at_teardown: Callable[[QObject], None]) -> ImageCopies:
    """What is tested, staging into a folder of its own."""
    del qapp
    parent = QObject()
    delete_at_teardown(parent)
    return ImageCopies(ImageExporter(tmp_path / "staged", lambda: "Pack"), parent)


def clipboard_names() -> list[str]:
    """The files on the clipboard.

    :returns: their names.
    """
    held = QGuiApplication.clipboard().mimeData()
    return [] if held is None else [Path(url.toLocalFile()).name for url in held.urls()]


def test_the_clipboard_is_set_once_every_image_is_staged(copies: ImageCopies, gated: GatedSource, qtbot: QtBot) -> None:
    """It keeps what it had until then, and gets files alone, in the order asked for.

    **Test steps:**

    * put a text on the clipboard and copy three images, the second held at its read
    * verify the text is still there, then let the copy go on
    * verify the three files, no pixels, and the report
    """
    QGuiApplication.clipboard().setText("before")

    with qtbot.waitSignal(copies.finished) as finished:
        copies.copy(gated, [0, 1, 2])
        qtbot.waitUntil(gated.reached.is_set)
        assert QGuiApplication.clipboard().text() == "before"
        gated.release.set()

    assert clipboard_names() == ["rehu-Pack__a.png", "rehu-Pack__b.png", "rehu-Pack__c.png"]
    assert not QGuiApplication.clipboard().mimeData().hasImage()
    assert finished.args == [ExportReport(3, 0, 0)]


def test_the_banner_comes_after_a_moment_with_how_far_it_is_and_a_cancel(
    copies: ImageCopies, gated: GatedSource, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """Nothing is said of a copy at once; one still running after the delay is, until it is over. Its text never
    changes, so it is one log record.

    **Test steps:**

    * copy three images, the second held, with every step told
    * verify no notice at first, then one with the number of images, one done and *Cancel*
    * trigger *Cancel* and verify the notice goes, nothing is reported and the clipboard keeps its text
    """
    mocker.patch("rehuco_agent.documents.content_images.image_copies.PROGRESS_INTERVAL", 0)
    QGuiApplication.clipboard().setText("before")
    reports: list[object] = []
    copies.finished.connect(reports.append)
    seen: list[list[Notice]] = []
    copies.changed.connect(lambda: seen.append(copies.notice))

    copies.copy(gated, [0, 1, 2])
    assert not copies.notice
    qtbot.waitUntil(lambda: [notice.live for notice in copies.notice] == ["1 done"], timeout=NOTICE_DELAY_MS * 10)

    (notice,) = copies.notice
    assert notice.text == "Copying 3 images…"
    assert notice.dismiss is None
    assert isinstance(notice.action, QAction)
    assert notice.action.text() == "Cancel"
    notice.action.trigger()
    qtbot.waitUntil(lambda: not copies.notice)
    assert seen[-1] == []

    gated.release.set()
    wait_for_thread()
    qtbot.wait(20)
    assert not reports
    assert QGuiApplication.clipboard().text() == "before"


def wait_for_thread() -> None:
    """Wait for every copy's thread to end."""
    for thread in threading.enumerate():
        if thread.name == "image-copies":
            thread.join(30)


def test_a_canceled_copy_reads_nothing_more(copies: ImageCopies, gated: GatedSource, qtbot: QtBot) -> None:
    """It ends before its next image, and canceling nothing says nothing.

    **Test steps:**

    * cancel with nothing running and verify no change is told
    * cancel a copy held at its second image, then let the read go
    * verify the third image was never staged
    """
    changes: list[bool] = []
    copies.changed.connect(lambda: changes.append(True))
    copies.cancel()
    assert not changes

    copies.copy(gated, [0, 1, 2])
    qtbot.waitUntil(gated.reached.is_set)
    copies.cancel()
    assert changes
    gated.release.set()
    wait_for_thread()

    staged = gated.key(0).parent / "staged"  # type: ignore[union-attr]
    assert sorted(path.name for path in staged.iterdir()) == ["rehu-Pack__a.png", "rehu-Pack__b.png"]


def test_a_second_copy_takes_the_place_of_the_first(
    copies: ImageCopies, gated: GatedSource, paths: list[Path], qtbot: QtBot
) -> None:
    """The first says nothing any more, also when it is over after the second.

    **Test steps:**

    * hold a copy of three images and copy two others meanwhile
    * let the first go on once the second is over
    * verify the clipboard has the second's files, and one report came
    """
    reports: list[object] = []
    copies.finished.connect(reports.append)
    copies.copy(gated, [0, 1, 2])
    qtbot.waitUntil(gated.reached.is_set)

    with qtbot.waitSignal(copies.finished):
        copies.copy(PathImageSource(paths), [1, 2])
    gated.release.set()
    wait_for_thread()
    qtbot.wait(20)

    assert clipboard_names() == ["rehu-Pack__b.png", "rehu-Pack__c.png"]
    assert reports == [ExportReport(2, 0, 0)]


def test_progress_told_by_a_copy_that_was_replaced_is_dropped(
    copies: ImageCopies, gated: GatedSource, qtbot: QtBot, mocker: MockerFixture
) -> None:
    """What the first thread said before it was stopped arrives behind the second's start.

    **Test steps:**

    * with every step told, hold a copy at its second image, and start another, whose thread never runs, before what
      the first said is delivered
    * verify the second's count does not move
    """
    mocker.patch("rehuco_agent.documents.content_images.image_copies.PROGRESS_INTERVAL", 0)
    copies.copy(gated, [0, 1, 2])
    assert gated.reached.wait(30)
    mocker.patch("rehuco_agent.documents.content_images.image_copies.threading.Thread")
    copies.copy(gated, [1])

    qtbot.waitUntil(lambda: bool(copies.notice), timeout=NOTICE_DELAY_MS * 10)

    assert [notice.live for notice in copies.notice] == ["0 done"]


def test_a_detached_copy_says_nothing_more(copies: ImageCopies, gated: GatedSource, qtbot: QtBot) -> None:
    """A closing document is told nothing, and the clipboard is left alone.

    **Test steps:**

    * hold a copy, detach, let it go on
    * verify no signal fired and the clipboard keeps its text
    """
    QGuiApplication.clipboard().setText("before")
    copies.copy(gated, [0, 1, 2])
    qtbot.waitUntil(gated.reached.is_set)
    told: list[object] = []
    copies.changed.connect(lambda: told.append("changed"))
    copies.finished.connect(told.append)

    copies.detach()
    gated.release.set()
    wait_for_thread()
    qtbot.wait(20)

    assert not told
    assert QGuiApplication.clipboard().text() == "before"


def test_nothing_copied_leaves_the_clipboard_alone(copies: ImageCopies, tmp_path: Path, qtbot: QtBot) -> None:
    """With no image readable there is nothing to put there, and the report says why.

    **Test steps:**

    * copy two files that are not there
    * verify the report, and the clipboard's text
    """
    QGuiApplication.clipboard().setText("before")
    with qtbot.waitSignal(copies.finished) as finished:
        copies.copy(PathImageSource([tmp_path / "x.png", tmp_path / "y.png"]), [0, 1])

    assert finished.args == [ExportReport(0, 0, 2)]
    assert QGuiApplication.clipboard().text() == "before"


def test_a_copy_that_raises_still_ends(
    copies: ImageCopies, paths: list[Path], qtbot: QtBot, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """A banner never stands for good over a thread that is gone; the failure is in the log.

    **Test steps:**

    * have staging raise and copy two images
    * verify both are reported as not copied, nothing is running and the traceback is logged
    """
    mocker.patch.object(ImageExporter, "stage", side_effect=RuntimeError("boom"))
    with qtbot.waitSignal(copies.finished) as finished:
        copies.copy(PathImageSource(paths), [0, 1])

    assert finished.args == [ExportReport(0, 0, 2)]
    assert not copies.notice
    assert "Could not copy images out" in caplog.text


@mark.parametrize("when", ["before", "during"])
def test_redacted_exports_turned_on_during_a_copy_hold_for_it(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    tmp_path: Path,
    gated: GatedSource,
    qtbot: QtBot,
    mocker: MockerFixture,
    delete_at_teardown: Callable[[QObject], None],
    when: str,
) -> None:
    """An original staged before the setting was turned on does not leave after it: the copy starts over.

    **Test steps:**

    * turn redacted exports on before a copy of three images, or while it is held at its second, the first image being
      held back to be redacted
    * verify the clipboard has the other two alone, and the first is counted as held
    """
    redacts = when == "before"
    mocker.patch("rehuco_agent.fields.widgets.image_export.is_held", side_effect=lambda _source, index: index == 0)
    parent = QObject()
    delete_at_teardown(parent)
    copies = ImageCopies(ImageExporter(tmp_path / "staged", lambda: "Pack", redacts=lambda: redacts), parent)

    with qtbot.waitSignal(copies.finished) as finished:
        copies.copy(gated, [0, 1, 2])
        qtbot.waitUntil(gated.reached.is_set)
        redacts = True
        gated.release.set()

    assert finished.args == [ExportReport(2, 1, 0)]
    assert clipboard_names() == ["rehu-Pack__b.png", "rehu-Pack__c.png"]


@mark.parametrize("another", ["one image", "several images"])
def test_whatever_is_copied_later_elsewhere_ends_a_running_copy(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    copies: ImageCopies,
    gated: GatedSource,
    paths: list[Path],
    qtbot: QtBot,
    tmp_path: Path,
    delete_at_teardown: Callable[[QObject], None],
    another: str,
) -> None:
    """There is one clipboard: what a maximized image or another document put there is not replaced later.

    **Test steps:**

    * hold a copy, and copy one image through another exporter, or several through another document's copies
    * let the first go on, and verify the clipboard keeps what was copied last, and the first never finished
    """
    reports: list[object] = []
    copies.finished.connect(reports.append)
    copies.copy(gated, [0, 1, 2])
    qtbot.waitUntil(gated.reached.is_set)
    exporter = ImageExporter(tmp_path / "other", lambda: "Other")

    if another == "one image":
        assert exporter.copy(PathImageSource(paths), 2)
        expected = ["rehu-Other__c.png"]
    else:
        parent = QObject()
        delete_at_teardown(parent)
        others = ImageCopies(exporter, parent)
        with qtbot.waitSignal(others.finished):
            others.copy(PathImageSource(paths), [1, 2])
        expected = ["rehu-Other__b.png", "rehu-Other__c.png"]
    gated.release.set()
    wait_for_thread()
    qtbot.wait(20)

    assert not reports
    assert clipboard_names() == expected
