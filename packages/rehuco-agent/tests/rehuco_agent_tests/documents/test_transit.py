"""Tests for a record opened from inside a root's temporary folder (#739): a move's staged copy, which is read and
never changed -- not saved, renamed, moved, converted, checksummed, or rid of its backups.
"""

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Final
from unittest.mock import MagicMock
from uuid import UUID

from pytest import fixture, mark, param, raises
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.checksum_actions import ChecksumActions
from rehuco_agent.documents.conversion_backup_actions import ConversionBackupActions
from rehuco_agent.documents.document_registry import DocumentRegistry
from rehuco_agent.documents.document_widget import DocumentWidget
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel
from rehuco_agent.documents.transit import is_in_transit
from rehuco_core import (
    ConversionBackups,
    LockReason,
    LockReasonKind,
    MappedRoot,
    RehuDocument,
    TaskQueue,
)
from rehuco_core.access import ResourceKey
from rehuco_core.lock_reasons import IN_TRANSIT_MESSAGE

from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown

from .test_name_suggestion_model import RootsSignals, catalog_of

ROOT: Final = Path.cwd() / "fake" / "tutorials"
"""A root's folder, absolute on every platform."""
STAGED: Final = ROOT / "__TMP" / "Foo_token" / "info.rehu"
"""A copy staged in the root's temporary folder."""
BESIDE: Final = ROOT / "Foo" / "info.rehu"
LIB: Final = MappedRoot(UUID(int=1), "lib", "//nas/data/Lib", ROOT, temporary_folder="__TMP")
REASON: Final = LockReason(LockReasonKind.IN_TRANSIT, IN_TRANSIT_MESSAGE)


# region which path is a staged copy


@mark.parametrize(
    ("path", "expected"),
    [
        param(STAGED, True, id="a-record-in-the-folder"),
        param(ROOT / "__tmp" / "Foo_token" / "info.rehu", True, id="in-another-case"),
        param(BESIDE, False, id="beside-the-folder"),
        param(ROOT / "Foo" / "__TMP" / "info.rehu", False, id="a-folder-of-that-name-deeper"),
        param(Path.cwd() / "elsewhere" / "__TMP" / "info.rehu", False, id="under-no-root"),
    ],
)
def test_a_staged_copy_is_one_at_its_roots_top(mocker: MockerFixture, path: Path, expected: bool) -> None:
    """Only the temporary folder at a root's top holds copies in transit.

    **Test steps:**

    * ask of each path, with a root whose temporary folder is another's too
    * check the answer
    """
    mocker.patch("rehuco_agent.documents.transit.location_of", side_effect=str)
    other = replace(LIB, root_id=UUID(int=2), path=Path.cwd() / "other", temporary_folder="Staging")

    assert is_in_transit(path, (other, LIB)) is expected


def test_a_share_is_matched_however_it_is_reached(mocker: MockerFixture) -> None:
    """A share mapped by its letter and a record opened by the UNC path are one place; the mounts are asked only when
    the path names the folder somewhere.

    **Test steps:**

    * map a root by one spelling and ask of a record by the other, both answering one location
    * check it is a staged copy, and that a record beside the folder asked for no location
    """
    unc, letter = Path.cwd() / "unc", Path.cwd() / "letter"
    location = mocker.patch(
        "rehuco_agent.documents.transit.location_of",
        side_effect=lambda path: "//nas/" + path.relative_to(unc if path.is_relative_to(unc) else letter).as_posix(),
    )
    root = replace(LIB, path=letter / "Lib")

    assert not is_in_transit(unc / "Lib" / "Foo" / "info.rehu", (root,))
    location.assert_not_called()
    assert is_in_transit(unc / "Lib" / "__TMP" / "Foo" / "info.rehu", (root,))


# endregion


# region a held document


@fixture(name="served")
def fixture_served(mocker: MockerFixture) -> None:
    """Serve one tutorial as every file read.

    :param mocker: pytest-mock fixture.
    """
    mocker.patch.object(Path, "read_text", return_value=json.dumps({"format_version": 1, "type": "Tutorial"}))


@mark.usefixtures("qapp", "served")
def test_a_record_in_the_folder_opens_locked_and_one_beside_it_does_not() -> None:
    """The staged copy has the in-transit reason on its banner, which blocks a save.

    **Test steps:**

    * hold a record in a root's temporary folder and one beside it
    * check the first is in transit with that reason alone, refusing a save, and the second is neither
    """
    signals = RootsSignals()
    registry = DocumentRegistry(catalog_roots=catalog_of(signals, LIB))

    staged, beside = registry.acquire(ResourceKey(STAGED)), registry.acquire(ResourceKey(BESIDE))

    assert staged.in_transit
    assert staged.lock_reasons == [REASON]
    with raises(ValueError, match="in transit"):
        staged.save()
    assert not beside.in_transit
    assert beside.lock_reasons == []


@mark.usefixtures("qapp", "served")
def test_the_lock_follows_the_open_catalogs_roots() -> None:
    """A document restored before its catalog opens is locked once that is open, and let go when the folder is another
    one; a record not read yet is locked as it is.

    **Test steps:**

    * hold a staged copy over a catalog mapping nothing, and check it is not locked
    * map the root, then rename its temporary folder, and check the lock each time
    * revert while it is locked, and check it still is
    """
    signals = RootsSignals()
    catalog = catalog_of(signals)
    registry = DocumentRegistry(catalog_roots=catalog)
    model = registry.acquire(ResourceKey(STAGED))
    assert not model.in_transit

    catalog.mapped_roots.return_value = (LIB,)
    signals.roots_changed.emit()
    assert model.lock_reasons == [REASON]
    model.revert()
    assert model.lock_reasons == [REASON]

    catalog.mapped_roots.return_value = (replace(LIB, temporary_folder="Other"),)
    signals.roots_changed.emit()
    assert not model.in_transit
    assert model.lock_reasons == []


@mark.usefixtures("qapp", "served")
def test_a_registry_with_no_catalog_locks_nothing() -> None:
    """With no roots to ask of, no path is a staged copy.

    **Test steps:**

    * hold the staged copy in a registry given no catalog
    * check it is not locked
    """
    assert not DocumentRegistry().acquire(ResourceKey(STAGED)).in_transit


# endregion


# region what is refused


def staged_model(document: RehuDocument | None = None) -> RehuDocumentModel:
    """A model of a staged copy.

    :param document: what it shows; a tutorial when not given.
    :returns: the model.
    """
    return RehuDocumentModel(document or RehuDocument({"type": "Tutorial"}, STAGED), in_transit_of=lambda _path: True)


@mark.usefixtures("qapp")
@mark.parametrize(
    "act",
    [
        param(lambda model: model.rename_location("Bar"), id="rename"),
        param(lambda model: model.move_in_root(ROOT / "Jane", "Bar", ROOT), id="move-at-once"),
        param(lambda model: model.prepare_move("Bar"), id="move-as-a-task"),
    ],
)
def test_a_staged_copy_is_neither_renamed_nor_moved(
    mocker: MockerFixture, act: Callable[[RehuDocumentModel], bool]
) -> None:
    """The lock alone blocks only a save, and a clean record needs none to be renamed: the move under way would lose
    its copy.

    **Test steps:**

    * ask for the rename or the move
    * check it is refused, the banner saying the record is in transit, and nothing was renamed
    """
    renamed = mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource")
    moved = mocker.patch("rehuco_agent.documents.rehu_document_model.move_rehu_resource")
    model = staged_model()

    assert act(model) is False

    assert IN_TRANSIT_MESSAGE in model.rename_error
    renamed.assert_not_called()
    moved.assert_not_called()


@mark.usefixtures("qapp")
def test_a_staged_legacy_copy_is_not_converted(mocker: MockerFixture) -> None:
    """A conversion writes a record beside the original, inside the copy the move is checking.

    **Test steps:**

    * convert a staged ``.tc``
    * check it is refused, and core was asked for nothing
    """
    convert = mocker.patch("rehuco_core.access.records.convert_tc")
    document = RehuDocument({"type": "Tutorial"}, STAGED.with_suffix(".tc"), legacy_tc=True)

    with raises(ValueError, match="in transit"):
        staged_model(document).convert(keep_backups=True)

    convert.assert_not_called()


def test_a_staged_legacy_copy_offers_no_conversion(qtbot: QtBot) -> None:
    """The two convert actions a legacy record shows in place of Save are not shown for a staged one.

    **Test steps:**

    * build a widget over a staged ``.tc``
    * check both actions are hidden
    """
    document = RehuDocument({"type": "Tutorial"}, STAGED.with_suffix(".tc"), legacy_tc=True)
    widget = DocumentWidget(staged_model(document))
    qtbot.addWidget(widget)
    docks = widget.sub_docks

    for name in ("keep_backups", "discard_originals"):
        assert not getattr(docks, f"_DocumentSubDocks__convert_{name}_action").isVisible()


@mark.parametrize("recorded", [True, False])
def test_a_staged_copy_gets_no_checksums(
    qapp: object, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown, recorded: bool
) -> None:
    """Its checksum record is what the move checks the copy by: none of the verbs is offered, and none queues anything
    when asked for anyway. Once it is not a staged copy any more they come back.

    **Test steps:**

    * build the actions over a staged copy with a checksum record, or with none
    * check both are off, and that running and forgetting do nothing
    * have the folder renamed, and check the verb the record calls for comes on
    """
    del qapp
    mocker.patch.object(Path, "exists", autospec=True, return_value=recorded)
    forget = mocker.patch("rehuco_agent.documents.checksum_actions.forget_checksums")
    queue = MagicMock(spec=TaskQueue)
    queue.jobs.return_value = ()
    staged = [True]
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, STAGED), in_transit_of=lambda _path: staged[0])
    actions = delete_at_teardown(ChecksumActions(model, queue))
    assert not actions.generate_action.isEnabled()
    assert not actions.verify_action.isEnabled()

    actions.verify()
    actions.generate()
    actions.verify_selection(("a.mp4",))
    actions.generate_selection(("a.mp4",))
    assert actions.forget(("a.mp4",)) == ()
    queue.enqueue.assert_not_called()
    forget.assert_not_called()

    staged[0] = False
    model.refresh_transit()
    assert (actions.verify_action if recorded else actions.generate_action).isEnabled()


def test_a_staged_copy_offers_no_backups_to_discard(
    qapp: object, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """Its conversion backups are the move's to put in place or remove.

    **Test steps:**

    * build the action over a staged copy whose folder holds backups
    * check it is off, and the folder was not looked at
    """
    del qapp
    backups = mocker.patch(
        "rehuco_agent.documents.conversion_backup_actions.conversion_backups",
        return_value=ConversionBackups(STAGED, (STAGED.with_suffix(".tc.orig"),), 10, 0, "2023-11-14T22:13:20Z"),
    )

    actions = delete_at_teardown(ConversionBackupActions(staged_model()))

    assert not actions.discard_action.isEnabled()
    backups.assert_not_called()


# endregion
