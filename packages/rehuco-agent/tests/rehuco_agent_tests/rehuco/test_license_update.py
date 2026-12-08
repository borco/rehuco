"""Tests for the License Update's controller (#724, [[assets#licenses]]): the dialog it opens over the catalog's records
holding a changed license -- every one from the banner, one license and its own record from a License dock -- the
samples it reads from the records, and the job it enqueues for what the user checks.

The catalog and the queue are stand-ins; the dialog and the job are tested on their own. The dialog's widgets are
reached through its name-mangled members, as the dialog's own tests do.
"""

# pylint: disable=protected-access

import datetime
from collections.abc import Callable
from pathlib import Path
from typing import Final
from unittest.mock import ANY, Mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialogButtonBox, QWidget
from pytest import LogCaptureFixture, fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.dialogs.license_update_dialog import LicenseUpdateDialog
from rehuco_agent.rehuco.license_update import LicenseUpdate
from rehuco_agent.rehuco.license_update_relay import LicenseUpdateRequest
from rehuco_agent.scraping.license_update_job import LicenseInstance
from rehuco_core import (
    DEFAULT_RENAME_COORDINATOR,
    Catalog,
    CatalogUnreadable,
    ChangedLicenseGroup,
    LicenseTerms,
    LicenseTermsSet,
    RehuDocument,
    TaskQueue,
    write_license_terms,
)

from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

pytestmark = mark.usefixtures("real_path_stat")

EULA: Final = "https://www.fab.com/eula"
SAMPLE: Final = LicenseTerms("Standard License", EULA, datetime.date(2024, 3, 2), "Old terms.")
TIMEOUT: Final = 5_000


def record(tmp_path: Path, name: str, terms: LicenseTerms | None = SAMPLE) -> Path:
    """A record, and its Standard License text beside it when given one.

    :param tmp_path: the folder.
    :param name: the record's folder name.
    :param terms: the text kept; none for ``None``.
    :returns: the ``.rehu``.
    """
    path = tmp_path / name / "info.rehu"
    path.parent.mkdir()
    RehuDocument.new(path).save()
    if terms is not None:
        write_license_terms(path, LicenseTermsSet({"fab-standard": terms}))
    return path


class Rig:  # pylint: disable=too-few-public-methods  # a rig: its parts are what a test reads
    """The controller over a stand-in catalog and queue, and the window it shows its dialog over.

    :param qtbot: pytest-qt fixture.
    :param delete_at_teardown: what deletes the Qt objects this makes.
    """

    def __init__(self, qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> None:
        self.catalog: Final = Mock(spec=Catalog)
        self.queue: Final = Mock(spec=TaskQueue)
        self.read_text: Final = Mock()
        self.window: Final = QWidget()
        qtbot.addWidget(self.window)
        self.update: Final = delete_at_teardown(
            LicenseUpdate(self.catalog, self.queue.enqueue, self.read_text, self.window, DEFAULT_RENAME_COORDINATOR)
        )

    def open(self, qtbot: QtBot, request: object = None) -> LicenseUpdateDialog:
        """Open the dialog and wait until each old text's sample was read.

        :param qtbot: pytest-qt fixture.
        :param request: what the controller is asked with.
        :returns: the dialog.
        """
        self.update.open(request)
        qtbot.waitUntil(lambda: self.window.findChild(LicenseUpdateDialog) is not None, timeout=TIMEOUT)
        dialog = self.window.findChild(LicenseUpdateDialog)
        assert isinstance(dialog, LicenseUpdateDialog)
        qtbot.waitUntil(lambda: self.catalog.changed_license_groups.called, timeout=TIMEOUT)
        qtbot.waitUntil(lambda: settled(dialog), timeout=TIMEOUT)
        return dialog


def settled(dialog: LicenseUpdateDialog) -> bool:
    """Whether the groups arrived and every old text's sample was read, or found unreadable.

    :param dialog: the dialog.
    :returns: whether there are rows and no day is awaited any more.
    """
    model = dialog._LicenseUpdateDialog__ui.instances_view.model()  # type: ignore[attr-defined]
    return model.rowCount() > 0 and all(model.index(row, 2).data() != "…" for row in range(model.rowCount()))


def dates(dialog: LicenseUpdateDialog) -> list[str]:
    """Each old text's day, in row order.

    :param dialog: the dialog.
    :returns: the days.
    """
    model = dialog._LicenseUpdateDialog__ui.instances_view.model()  # type: ignore[attr-defined]
    return [model.index(row, 2).data() for row in range(model.rowCount()) if model.index(row, 1).data() is not None]


def click(dialog: LicenseUpdateDialog, which: QDialogButtonBox.StandardButton) -> None:
    """Click one of the dialog's buttons.

    :param dialog: the dialog.
    :param which: the button.
    """
    QTest.mouseClick(
        dialog._LicenseUpdateDialog__ui.button_box.button(which),  # type: ignore[attr-defined]
        Qt.MouseButton.LeftButton,
    )


@fixture(name="rig")
def fixture_rig(qtbot: QtBot, delete_at_teardown: DeleteAtTeardown) -> Rig:
    """The rig.

    :param qtbot: pytest-qt fixture.
    :param delete_at_teardown: what deletes the Qt objects the rig makes.
    :returns: the rig.
    """
    return Rig(qtbot, delete_at_teardown)


def test_the_banner_s_update_lists_every_changed_license_with_a_sample_s_day(
    qtbot: QtBot, rig: Rig, tmp_path: Path
) -> None:
    """**Test steps:**

    * have the catalog find two records holding one old text
    * open the dialog as the banner does
    * verify every changed license was asked for, the old text is offered with the day of the text its first record
      keeps, and the dialog deletes itself when closed
    """
    group = ChangedLicenseGroup("fab-standard", EULA, "old-hash", (record(tmp_path, "a"), record(tmp_path, "b")))
    rig.catalog.changed_license_groups.return_value = [group]

    dialog = rig.open(qtbot)

    rig.catalog.changed_license_groups.assert_called_once_with(None)
    assert dialog.chosen == (LicenseInstance("fab-standard", EULA, "old-hash", group.records),)
    assert dates(dialog) == ["2024-03-02"]
    assert dialog.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)


def test_update_enqueues_one_job_for_what_is_checked(
    qtbot: QtBot, rig: Rig, tmp_path: Path, mocker: MockerFixture
) -> None:
    """**Test steps:**

    * open the dialog over one old text and click *Update*
    * verify one update job was made over the records shown, reading the store with the controller's reader, and
      enqueued
    """
    job = mocker.patch("rehuco_agent.rehuco.license_update.UpdateLicenseJob")
    records = (record(tmp_path, "a"),)
    rig.catalog.changed_license_groups.return_value = [ChangedLicenseGroup("fab-standard", EULA, "old-hash", records)]
    dialog = rig.open(qtbot)

    click(dialog, QDialogButtonBox.StandardButton.Ok)

    job.assert_called_once_with(
        (LicenseInstance("fab-standard", EULA, "old-hash", records),),
        rig.read_text,
        username=ANY,
        coordinator=DEFAULT_RENAME_COORDINATOR,
        catalog=rig.catalog,
    )
    rig.queue.enqueue.assert_called_once_with(job.return_value)


def test_cancel_enqueues_nothing(qtbot: QtBot, rig: Rig, tmp_path: Path) -> None:
    """**Test steps:**

    * open the dialog over one old text and click *Cancel*
    * verify nothing was enqueued
    """
    rig.catalog.changed_license_groups.return_value = [
        ChangedLicenseGroup("fab-standard", EULA, "old-hash", (record(tmp_path, "a"),))
    ]
    dialog = rig.open(qtbot)

    click(dialog, QDialogButtonBox.StandardButton.Cancel)
    qtbot.wait(50)

    rig.queue.enqueue.assert_not_called()


def request(path: Path, original_hash: str | None = "old-hash") -> LicenseUpdateRequest:
    """A License dock's request for the Standard License of a record.

    :param path: the record.
    :param original_hash: the hash of the old text it holds; ``None`` for an edited text.
    :returns: the request.
    """
    return LicenseUpdateRequest("fab-standard", EULA, original_hash, path)


@mark.parametrize(
    ("groups", "expected"),
    [
        (lambda mine, other: [], lambda mine, other: [("old-hash", (mine,))]),
        (lambda mine, other: [("old-hash", (other,))], lambda mine, other: [("old-hash", (mine, other))]),
        (lambda mine, other: [("old-hash", (other, mine))], lambda mine, other: [("old-hash", (other, mine))]),
        (
            lambda mine, other: [("older-hash", (other,))],
            lambda mine, other: [("old-hash", (mine,)), ("older-hash", (other,))],
        ),
    ],
    ids=["not-in-the-catalog", "beside-others", "listed-already", "another-old-text"],
)
def test_a_dock_s_update_lists_its_license_with_its_own_record_among_them(
    qtbot: QtBot,
    rig: Rig,
    tmp_path: Path,
    groups: Callable[[Path, Path], list[tuple[str, tuple[Path, ...]]]],
    expected: Callable[[Path, Path], list[tuple[str, tuple[Path, ...]]]],
) -> None:
    """The record the dock shows is offered whether or not the catalog lists it -- a record opened outside a catalog,
    or one not scanned since its flag was set -- and only once.

    **Test steps:**

    * have the catalog find the dock's license: none of it, another record of the same old text, the dock's record
      among them, or another old text
    * open the dialog as the dock's [Update] does
    * verify only that license was asked for, and the dock's record is in its old text's row, once
    """
    mine, other = record(tmp_path, "mine"), record(tmp_path, "other")
    rig.catalog.changed_license_groups.return_value = [
        ChangedLicenseGroup("fab-standard", EULA, original_hash, records)
        for original_hash, records in groups(mine, other)
    ]

    dialog = rig.open(qtbot, request(mine))

    rig.catalog.changed_license_groups.assert_called_once_with({"fab-standard"})
    assert [(chosen.original_hash, chosen.records) for chosen in dialog.chosen] == expected(mine, other)


def test_a_catalog_that_cannot_be_read_lists_the_dock_s_record_alone_and_is_logged(
    qtbot: QtBot, rig: Rig, tmp_path: Path, caplog: LogCaptureFixture
) -> None:
    """**Test steps:**

    * make the catalog unreadable, and open the dialog as the dock's [Update] does
    * verify the dock's record is offered alone and the failure logged
    """
    mine = record(tmp_path, "mine")
    rig.catalog.changed_license_groups.side_effect = CatalogUnreadable("locked")

    dialog = rig.open(qtbot, request(mine))

    assert [chosen.records for chosen in dialog.chosen] == [(mine,)]
    assert "could not be found: locked" in caplog.text


def test_edited_texts_share_a_row_only_with_the_same_text(qtbot: QtBot, rig: Rig, tmp_path: Path) -> None:
    """No hash tells edited texts apart, so their records are split by text: the same words, laid out otherwise, share
    a row; each other text, and the records whose text cannot be read, have one of their own (#724).

    **Test steps:**

    * have the catalog find one group of edited texts -- two of one text, one of another, one keeping none -- and a
      group of an original text
    * open the dialog
    * verify the edited texts are three rows, in the order their texts first appear, each with the text it shows for
      the update to tell it by, and the original's group is kept
    """
    day = datetime.date(2026, 5, 1)
    one = record(tmp_path, "one", LicenseTerms("Standard License", EULA, day, "Mine."))
    two = record(tmp_path, "two", LicenseTerms("Standard License", EULA, day, "  Mine. "))
    other = record(tmp_path, "other", LicenseTerms("Standard License", EULA, day, "Theirs."))
    none = record(tmp_path, "none", None)
    original = record(tmp_path, "original")
    rig.catalog.changed_license_groups.return_value = [
        ChangedLicenseGroup("fab-standard", EULA, None, (one, other, none, two)),
        ChangedLicenseGroup("fab-standard", EULA, "old-hash", (original,)),
    ]

    dialog = rig.open(qtbot)

    assert dialog.chosen == (
        LicenseInstance("fab-standard", EULA, None, (one, two), "Mine."),
        LicenseInstance("fab-standard", EULA, None, (other,), "Theirs."),
        LicenseInstance("fab-standard", EULA, None, (none,)),
        LicenseInstance("fab-standard", EULA, "old-hash", (original,)),
    )


def test_a_dock_s_update_of_an_edited_text_lists_its_record_by_its_text(qtbot: QtBot, rig: Rig, tmp_path: Path) -> None:
    """**Test steps:**

    * have the catalog find another record of the same edited text, and one of another, while the dock asks for its own
      record's edited text, which the catalog does not list yet
    * open the dialog as the dock's [Update] does
    * verify the dock's record shares a row with the record of the same text, and the other text has its own
    """
    day = datetime.date(2026, 5, 1)
    mine = record(tmp_path, "mine", LicenseTerms("Standard License", EULA, day, "Mine."))
    same = record(tmp_path, "same", LicenseTerms("Standard License", EULA, day, "Mine."))
    other = record(tmp_path, "other", LicenseTerms("Standard License", EULA, day, "Theirs."))
    rig.catalog.changed_license_groups.return_value = [ChangedLicenseGroup("fab-standard", EULA, None, (same, other))]

    dialog = rig.open(qtbot, request(mine, None))

    assert [chosen.records for chosen in dialog.chosen] == [(mine, same), (other,)]


def test_a_record_keeping_no_text_shows_no_day(qtbot: QtBot, rig: Rig, tmp_path: Path) -> None:
    """**Test steps:**

    * have the catalog find a record that keeps no text of the license, and one whose license file is broken
    * open the dialog
    * verify neither old text shows a day
    """
    broken = record(tmp_path, "broken")
    broken.with_suffix(".rehuterms").write_text("no header", encoding="utf-8")
    rig.catalog.changed_license_groups.return_value = [
        ChangedLicenseGroup("fab-standard", EULA, "old-hash", (record(tmp_path, "none", None),)),
        ChangedLicenseGroup("fab-standard", EULA, "older-hash", (broken,)),
    ]

    dialog = rig.open(qtbot)

    assert dates(dialog) == ["", ""]
