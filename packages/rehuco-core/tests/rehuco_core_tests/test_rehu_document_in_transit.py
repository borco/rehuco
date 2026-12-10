"""Tests for a document opened from inside a root's temporary folder: a move's staged copy, locked in transit (#735).

Whoever opens the file knows the roots and sets :attr:`RehuDocument.in_transit`; the document locks itself and refuses
to save, across a revert ([[data-model#write-integrity]]).
"""

import json
from pathlib import Path

import pytest
from pytest_mock import MockerFixture
from rehuco_core import LockReasonKind, RehuDocument
from rehuco_core.lock_reasons import IN_TRANSIT_MESSAGE, SAVE_BLOCKING_LOCK_KINDS

from rehuco_core_tests.test_rehu_document import FAKE_PATH, TUTORIAL, load_doc, mock_file_contents, mock_writes


def test_in_transit_is_a_save_blocking_lock_kind() -> None:
    """Saving a copy about to be promoted or removed would edit nothing that lasts, so a save refuses (#735).

    **Test steps:**

    * verify ``IN_TRANSIT`` is among the save-blocking kinds
    """
    assert LockReasonKind.IN_TRANSIT in SAVE_BLOCKING_LOCK_KINDS


def test_a_document_is_not_in_transit_until_told(mocker: MockerFixture) -> None:
    """A loaded document is no staged copy unless whoever opened it says so (#735).

    **Test steps:**

    * load a clean document
    * verify it is not in transit and has no lock reason
    """
    doc = load_doc(mocker, TUTORIAL)

    assert doc.in_transit is False
    assert not doc.lock_reasons


def test_a_document_in_transit_lists_the_reason_first() -> None:
    """``IN_TRANSIT`` comes before whatever else locks the document (#735).

    **Test steps:**

    * build a document whose ``authors`` is malformed, and mark it in transit
    * verify the reasons are ``IN_TRANSIT`` with its message, then ``INVALID_FIELD``
    """
    doc = RehuDocument({"core": {"authors": 42}}, FAKE_PATH)

    doc.in_transit = True

    assert doc.in_transit is True
    assert [reason.kind for reason in doc.lock_reasons] == [LockReasonKind.IN_TRANSIT, LockReasonKind.INVALID_FIELD]
    assert doc.lock_reasons[0].message == IN_TRANSIT_MESSAGE


def test_a_document_no_longer_in_transit_drops_the_reason(mocker: MockerFixture) -> None:
    """The reason is recomputed from the flag on every read (#735).

    **Test steps:**

    * load a clean document, mark it in transit and then not
    * verify no lock reason is left
    """
    doc = load_doc(mocker, TUTORIAL)
    doc.in_transit = True

    doc.in_transit = False

    assert not doc.lock_reasons


def test_save_refuses_while_in_transit(mocker: MockerFixture) -> None:
    """A staged copy refuses to save, so no edit lands on a copy about to be promoted or removed (#735).

    **Test steps:**

    * load a clean document and mark it in transit
    * mock the writers to prove they are never reached
    * verify ``save()`` raises and nothing was written
    """
    doc = load_doc(mocker, TUTORIAL)
    doc.in_transit = True
    write, sidecar_write = mock_writes(mocker)

    with pytest.raises(ValueError, match="Refusing to save"):
        doc.save()
    write.assert_not_called()
    sidecar_write.assert_not_called()


def test_reload_keeps_the_document_in_transit(mocker: MockerFixture) -> None:
    """A revert does not move the file out of the temporary folder, so the lock stays (#735).

    **Test steps:**

    * load a clean document, mark it in transit, and ``reload()``
    * verify it is still in transit and locked so
    """
    doc = load_doc(mocker, TUTORIAL)
    doc.in_transit = True

    doc.reload()

    assert doc.in_transit is True
    assert [reason.kind for reason in doc.lock_reasons] == [LockReasonKind.IN_TRANSIT]


def test_a_load_failure_in_transit_reports_only_its_load_failure(mocker: MockerFixture) -> None:
    """A stub whose file is gone says so alone: its load failure is what there is to fix (#735).

    **Test steps:**

    * open a vanished file as a ``MISSING`` stub, and mark it in transit
    * verify the sole reason is ``MISSING``
    """
    mocker.patch.object(Path, "read_text", side_effect=FileNotFoundError("gone"))
    doc = RehuDocument.open_or_locked(FAKE_PATH)

    doc.in_transit = True

    assert [reason.kind for reason in doc.lock_reasons] == [LockReasonKind.MISSING]


def test_a_stub_fixed_by_a_reload_in_transit_is_locked_in_transit(mocker: MockerFixture) -> None:
    """Once the file reads again, the in-transit lock the stub's failure hid shows (#735).

    **Test steps:**

    * open a vanished file as a ``MISSING`` stub, and mark it in transit
    * make the path read as a valid payload, then ``reload()``
    * verify the sole reason is ``IN_TRANSIT``
    """
    mocker.patch.object(Path, "read_text", side_effect=FileNotFoundError("gone"))
    doc = RehuDocument.open_or_locked(FAKE_PATH)
    doc.in_transit = True

    mock_file_contents(mocker, json.dumps(TUTORIAL))
    doc.reload()

    assert [reason.kind for reason in doc.lock_reasons] == [LockReasonKind.IN_TRANSIT]
