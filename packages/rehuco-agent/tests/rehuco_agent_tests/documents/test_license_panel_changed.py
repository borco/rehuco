"""Tests for the License panel's *License changed* row (#724, [[assets#licenses]]): shown only while the selected
license's store text changed since it was read, its [Compare] showing the kept text beside the store's, and its
[Update] asking the window for the License Update of that license, once the record is saved.

Kept apart from `test_license_panel.py`, whose helpers it imports, so that module stays under its size cap; its
autouse fixture is imported by name so it runs here too.
"""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from pytest import mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco.license_update_relay import LicenseUpdateRequest, shared_license_update_relay
from rehuco_agent.scraping.sites.fab_site import EULA_URL
from rehuco_core import AssetLicense, LockReason, LockReasonKind

from .test_license_panel import (  # noqa: F401  # pylint: disable=unused-import
    ID,
    OTHER,
    TERMS,
    fixture_reads,
    list_of,
    make_model,
    parts,
    show,
)

pytestmark = mark.usefixtures("real_path_stat")

FLAGGED = AssetLicense(ID, EULA_URL, "old-hash", True)
"""A license whose store text changed since it was read."""


def test_the_row_shows_only_while_the_selected_license_changed_at_the_store(qtbot: QtBot, tmp_path: Path) -> None:
    """**Test steps:**

    * open a record holding a flagged license and one that is not
    * verify the row is shown with both its buttons offered for the first
    * select the second and verify the row is hidden
    """
    panel = show(qtbot, make_model(tmp_path, licenses=(FLAGGED, AssetLicense(OTHER, EULA_URL, "old-hash"))))
    ui = parts(panel)

    assert ui.changed_row.isVisible()
    assert ui.changed_label.text() == "License changed"
    assert ui.compare_button.isEnabled() and ui.update_button.isEnabled()
    list_of(panel).set_current_index(1)
    assert ui.changed_row.isHidden()


def test_the_row_is_hidden_for_a_license_that_did_not_change(qtbot: QtBot, tmp_path: Path) -> None:
    """**Test steps:**

    * open a record holding a license with a hash, unflagged
    * verify the row is hidden
    """
    panel = show(qtbot, make_model(tmp_path, licenses=(AssetLicense(ID, EULA_URL, "old-hash"),)))

    assert parts(panel).changed_row.isHidden()


def test_compare_shows_the_kept_text_beside_the_store_s(qtbot: QtBot, tmp_path: Path, mocker: MockerFixture) -> None:
    """**Test steps:**

    * open a record holding a flagged license with its text
    * click the row's [Compare]
    * verify the comparison opened over the license's id, its address and its kept text
    """
    dialog = mocker.patch("rehuco_agent.documents.license_panel.LicenseCompareDialog")
    panel = show(qtbot, make_model(tmp_path, licenses=(FLAGGED,)))

    QTest.mouseClick(parts(panel).compare_button, Qt.MouseButton.LeftButton)

    assert dialog.call_args.args[:3] == (ID, EULA_URL, TERMS)
    dialog.return_value.show.assert_called_once()


@mark.parametrize("original_hash", ["old-hash", None], ids=["read-from-the-store", "edited"])
def test_update_asks_the_window_for_the_license_update_of_the_license(
    qtbot: QtBot, tmp_path: Path, original_hash: str | None
) -> None:
    """**Test steps:**

    * open a record holding a flagged license, with a hash or, edited, with none
    * click the row's [Update]
    * verify the window was asked for the update of that license's old text, naming the record
    """
    model = make_model(tmp_path, licenses=(AssetLicense(ID, EULA_URL, original_hash, True),))
    panel = show(qtbot, model)

    with qtbot.waitSignal(shared_license_update_relay().requested, timeout=1000) as asked:
        QTest.mouseClick(parts(panel).update_button, Qt.MouseButton.LeftButton)

    assert model.path is not None
    assert asked.args == [LicenseUpdateRequest(ID, EULA_URL, original_hash, model.path)]


def test_update_waits_for_the_record_to_be_saved(qtbot: QtBot, tmp_path: Path) -> None:
    """The update reads and writes the files on disk: a flag a drop set and not saved yet is not there, and other
    unsaved edits would be written under.

    **Test steps:**

    * open a record holding a license with a hash, and flag it in the document as a drop does
    * verify the row is shown with [Update] not offered while the edit is unsaved
    * mark the document clean, and verify [Update] is offered
    * give it a save that has not landed, and verify [Update] is not offered
    """
    model = make_model(tmp_path, licenses=(AssetLicense(ID, EULA_URL, "old-hash"),))
    panel = show(qtbot, model)
    ui = parts(panel)

    model.check_license(ID, "new-hash", "The store's new terms.")

    assert model.dirty
    assert ui.changed_row.isVisible() and not ui.update_button.isEnabled()
    model.dirty = False
    assert ui.update_button.isEnabled()
    model.pending_save = "a save not landed yet"
    assert not ui.update_button.isEnabled()


def test_an_update_asked_for_a_license_that_did_not_change_asks_nothing(qtbot: QtBot, tmp_path: Path) -> None:
    """**Test steps:**

    * open a record holding a license with no hash, and ask the panel for its update, as a stale click would
    * verify the window was asked nothing
    """
    panel = show(qtbot, make_model(tmp_path, licenses=(AssetLicense(ID, EULA_URL),)))

    with qtbot.assertNotEmitted(shared_license_update_relay().requested, wait=50):
        panel._LicensePanel__request_update()  # type: ignore[attr-defined]  # pylint: disable=protected-access


def test_a_locked_document_still_shows_the_row(qtbot: QtBot, tmp_path: Path) -> None:
    """The update writes the records on disk, not the document, so a lock on the document's edits does not hide it.

    **Test steps:**

    * open a record holding a flagged license, and lock the document
    * verify the row is shown with [Update] offered
    """
    model = make_model(tmp_path, licenses=(FLAGGED,))
    model.lock_reasons = [LockReason(LockReasonKind.INVALID_FIELD, "a field is wrong")]
    panel = show(qtbot, model)

    assert parts(panel).changed_row.isVisible()
    assert parts(panel).update_button.isEnabled()
