"""Tests for the RehuDocumentModel reactive view-model."""

# The RecordingSink double and the attach-the-bridge-to-one-logger fixture read the same here as in
# test_rehu_document_model.py and borco-pyside's test_log_bridge.py: asserting *where a record was placed*
# takes a sink that keeps what it was handed and a logger isolated from every other handler. Kept as a copy
# per module, the convention every settings test's own FakeSettings already follows here.
# pylint: disable=duplicate-code

# the model has a broad reactive surface (common-core + type fields, seeding, revert, dirty
# tracking); its test suite is correspondingly long -- one cohesive module reads better than an
# arbitrary split, so the module-length cap is lifted here rather than fragmenting it.
# pylint: disable=too-many-lines

import json
import logging
from collections.abc import Callable, Hashable, Iterator, Sequence
from functools import partial
from pathlib import Path
from typing import Final
from unittest.mock import MagicMock

import pytest
import shiboken6
from borco_pyside.logging import LogEntry
from pytest import fixture, mark, param, raises
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.app_logging import shared_log_bridge
from rehuco_agent.documents import record_reader
from rehuco_agent.documents.rehu_document_image_scanner import RehuDocumentImageScanner
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel, key_label
from rehuco_agent.fields import FieldsTab, UnknownField
from rehuco_agent.settings.identity_settings import shared_identity_settings
from rehuco_agent.settings.screenshot_patterns_settings import shared_screenshot_patterns_settings
from rehuco_core import (
    ASSET_FIELD_NAMES,
    CURRENT_FORMAT_VERSION,
    EXCLUDED_FILE_PATTERNS,
    FORMAT_VERSION_KEY,
    SCREENSHOT_NAME_PATTERNS,
    AssetLicense,
    CoveringRecord,
    LearningPathEntry,
    LockReasonKind,
    RehuDocument,
    Relocation,
    RenameCoordinator,
    RenameYieldTimeout,
    TakenClaims,
    current_block_version,
    load_tc,
    save_record_job,
    scan_rehu_screenshot_files,
    scan_unconverted_screenshots,
    visible_learning_paths,
)
from rehuco_core.access import (
    ChangeFeed,
    KeyRelocation,
    LoadedRecord,
    Records,
    ResourceKey,
)

from rehuco_agent_tests.fields.field_testers import FieldTester as Field

FAKE: Final = Path.cwd() / "fake"
"""The folder every fake document lives in, never created; built from ``Path.cwd()`` so it is absolute on every
platform, as a document's key needs."""

TUTORIALS: Final = Path(Path.cwd().anchor) / "tutorials"
"""The folder the rename and location tests' documents live in, never created; rooted at the working directory's
anchor so it is absolute on every platform (a resource key needs that) and keeps the short names the tests read by."""


def lister_of(scanner: RehuDocumentImageScanner) -> object:
    """The screenshot lister a `RehuDocumentImageScanner` delegates :meth:`~RehuDocumentImageScanner.files` to.

    Reads the scanner's name-mangled private, so the model's wiring can be asserted without exposing
    the lister as public API.

    :param scanner: the scanner to inspect.
    :returns: the lister callable it was built with.
    """
    return scanner._RehuDocumentImageScanner__lister  # type: ignore[attr-defined]  # pylint: disable=protected-access


def unconverted_lister_of(scanner: RehuDocumentImageScanner) -> object:
    """The lister a `RehuDocumentImageScanner` finds its un-converted images with (#270).

    Read the same way, and for the same reason, as :func:`lister_of`: this is the half the configured
    screenshot patterns are bound to, so it is where a saved patterns change has to show up.

    :param scanner: the scanner to inspect.
    :returns: the lister callable it was built with.
    """
    # pylint: disable-next=protected-access
    return scanner._RehuDocumentImageScanner__unconverted_lister  # type: ignore[attr-defined]


# region fixtures
@fixture
def document() -> RehuDocument:
    """An in-memory document with a primary source carrying title/publisher/url."""
    return RehuDocument(
        {
            "type": "Tutorial",
            "sources": [
                {"title": "Foo", "publisher": "Bar", "url": "https://example.com", "primary": True},
            ],
        }
    )


@fixture
def model(document: RehuDocument) -> RehuDocumentModel:
    """A view-model wrapping the sample document."""
    return RehuDocumentModel(document)


# endregion


ON_DISK_PATH: Final = FAKE / "info.rehu"
"""Where the documents a revert reads back live; nothing is ever read from it."""


def reloads_as(mocker: MockerFixture, document: RehuDocument, change: Callable[[], None] | None = None) -> MagicMock:
    """Have the next read of a file hand back ``document``, after ``change`` -- an edit made to the file out of
    band. A revert loads its file the way any open does (#381), so this is where a test stands in for the disk.

    :param mocker: pytest-mock fixture.
    :param document: what the read returns.
    :param change: the out-of-band edit, applied to ``document`` as it is read.
    :returns: the stand-in reader, to assert on what was read.
    """

    def read(_records: Records, _key: ResourceKey, **_identity: str) -> LoadedRecord:
        if change is not None:
            change()
        return LoadedRecord(document, None, tuple(document.lock_reasons), None)

    return mocker.patch("rehuco_agent.documents.record_reader.RecordReader.read_record", side_effect=read)


def converts_to(mocker: MockerFixture, document: RehuDocument) -> MagicMock:
    """Have the next conversion of a ``.tc`` hand back ``document`` as the new record, touching no file -- the
    records' own conversion is where a test stands in for the disk (#416).

    :param mocker: pytest-mock fixture.
    :param document: the converted record.
    :returns: the stand-in conversion, to assert on what it was asked.
    """
    return mocker.patch.object(
        Records, "convert", return_value=LoadedRecord(document, None, tuple(document.lock_reasons), None)
    )


def publications(mocker: MockerFixture) -> MagicMock:
    """A spy on every change feed's publishing -- since #511 nothing the app writes is announced by the app, the
    folder's file notifier reports it.

    :param mocker: pytest-mock fixture.
    :returns: the spy on :meth:`ChangeFeed.publish`.
    """
    return mocker.spy(ChangeFeed, "publish")


@fixture(name="on_disk")
def fixture_on_disk() -> RehuDocument:
    """The sample document, as one loaded from a file -- what a revert needs, since it reads its file again."""
    return RehuDocument(
        {
            "type": "Tutorial",
            "sources": [
                {"title": "Foo", "publisher": "Bar", "url": "https://example.com", "primary": True},
            ],
        },
        ON_DISK_PATH,
    )


# region RehuDocumentModel tests
def test_model_seeds_fields_from_document_without_dirtying(model: RehuDocumentModel) -> None:
    """A freshly constructed model mirrors the document's fields and is not dirty.

    **Test steps:**

    * construct a model over a document with a populated primary source
    * verify title/publisher/url read back the document's values
    * verify the model is not dirty (seeding must not look like an edit)
    """
    assert model.title == "Foo"
    assert model.publisher == "Bar"
    assert model.url == "https://example.com"
    assert model.dirty is False
    assert model.locked is False


def test_model_is_locked_when_the_document_format_version_is_newer_than_supported() -> None:
    """A document whose ``format_version`` exceeds ``CURRENT_FORMAT_VERSION`` locks the
    model at construction ([[data-model#schema-version]]'s fail-safe-on-a-newer-file rule).

    **Test steps:**

    * construct a model over a document one version newer than this build understands
    * verify the model is locked
    """
    newer_version = CURRENT_FORMAT_VERSION + 1
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial", "format_version": newer_version}))
    assert model.locked is True


def test_model_is_not_locked_at_or_below_the_current_format_version() -> None:
    """A document at (or below, or missing) the current ``format_version`` is not locked.

    **Test steps:**

    * construct models over documents at the current version, an older version, and no version at all
    * verify none of them lock
    """
    assert RehuDocumentModel(RehuDocument({"format_version": CURRENT_FORMAT_VERSION})).locked is False
    assert RehuDocumentModel(RehuDocument({"format_version": 0})).locked is False
    assert RehuDocumentModel(RehuDocument({})).locked is False


def test_model_is_locked_for_a_legacy_tc_document() -> None:
    """A document mapped from a legacy ``.tc`` file locks the model, independent of ``format_version``
    ([[acquisition-tooling#tc-to-rehu]]'s Phase 1).

    The newer-format-version rule can never catch it: the mapping emits the **current** layout, stamp
    included, so a real `.tc`-derived document is at this build's own version. What locks it is that no
    ``.rehu`` exists for it yet -- a fact about the file, not about any schema version -- which is why
    the flag is checked separately and holds at *any* version.

    **Test steps:**

    * construct a model over a ``legacy_tc=True`` document at the current format version
    * verify the model is locked
    """
    current = CURRENT_FORMAT_VERSION
    document = RehuDocument({"format_version": current, "core": {"type": "tutorial"}}, legacy_tc=True)
    assert document.format_version == current  # not the newer-version rule's doing
    model = RehuDocumentModel(document)

    assert model.locked is True


def test_model_lock_reasons_mirror_the_documents_reasons() -> None:
    """The model's ``lock_reasons`` are the document's, and ``locked`` derives from whether any exist
    ([[data-model#write-integrity]]).

    **Test steps:**

    * construct a model over a newer-than-supported document
    * verify ``lock_reasons`` carries the document's ``NEWER_FORMAT`` reason and ``locked`` is ``True``
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial", "format_version": CURRENT_FORMAT_VERSION + 1}))
    assert [reason.kind for reason in model.lock_reasons] == [LockReasonKind.NEWER_FORMAT]
    assert model.locked is True


def test_model_over_an_invalid_field_document_locks_and_stays_clean() -> None:
    """A document with a present-but-uncoercible owned field opens locked ``INVALID_FIELD`` and never
    dirty, so editing can't save the coerced default over the original ([[data-model#write-integrity]]).

    **Test steps:**

    * construct a model over a document whose ``authors`` is present but not skip-clean
    * verify it is locked with the ``INVALID_FIELD`` reason and is not dirty
    """
    model = RehuDocumentModel(RehuDocument({"core": {"authors": 42}}))
    assert model.locked is True
    assert [reason.kind for reason in model.lock_reasons] == [LockReasonKind.INVALID_FIELD]
    assert model.dirty is False


def test_model_over_a_load_failed_document_locks_and_stays_clean(mocker: MockerFixture) -> None:
    """A model wrapping a load-failure stub is locked and never dirty -- distinct from ``create_new``'s
    empty-**dirty** state ([[data-model#write-integrity]]).

    **Test steps:**

    * build a ``MISSING`` stub via ``open_or_locked`` over a mocked-vanished file
    * wrap it in a model
    * verify the model is locked ``MISSING``, bound to the path, and not dirty
    """
    mocker.patch.object(Path, "read_text", side_effect=FileNotFoundError("gone"))
    document = RehuDocument.open_or_locked(FAKE / "info.rehu")

    model = RehuDocumentModel(document)

    assert model.locked is True
    assert [reason.kind for reason in model.lock_reasons] == [LockReasonKind.MISSING]
    assert model.path == FAKE / "info.rehu"
    assert model.dirty is False


def test_model_seeds_empty_from_a_sourceless_document() -> None:
    """A document with no sources seeds the model to empty fields without error.

    **Test steps:**

    * construct a model over a document that has no ``sources``
    * verify title/publisher/url read back as empty strings and the model is clean
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}))
    assert model.title == ""
    assert model.publisher == ""
    assert model.url == ""
    assert model.dirty is False


def test_model_seeds_location_from_the_document_path() -> None:
    """``location`` seeds from the document's file path, as a posix string.

    **Test steps:**

    * construct a model over a document loaded with an explicit path
    * verify ``model.location`` mirrors it
    """
    document = RehuDocument({"type": "Tutorial"}, TUTORIALS / "foo" / "info.rehu")
    model = RehuDocumentModel(document)

    assert model.location == (TUTORIALS / "foo" / "info.rehu").as_posix()


def test_model_seeds_location_empty_when_the_document_has_no_path(model: RehuDocumentModel) -> None:
    """A pathless document (the shared fixture) seeds ``location`` empty.

    **Test steps:**

    * read ``model.location`` off the shared fixture, which has no path
    * verify it is empty
    """
    assert model.location == ""


def test_setting_location_does_not_write_through_or_dirty(model: RehuDocumentModel, document: RehuDocument) -> None:
    """Setting ``location`` (as the viewer binding does) never touches the document or dirties the model.

    ``location`` mirrors the file path for the viewer; it isn't a document field. Renaming on disk is
    the separate :meth:`rename_location` path.

    **Test steps:**

    * set ``model.location`` to a new value
    * verify the document's path is unchanged and the model stays clean
    """
    model.location = (TUTORIALS / "bar" / "info.rehu").as_posix()

    assert document.path is None
    assert model.dirty is False


def test_rename_location_adopts_the_new_path_on_success(mocker: MockerFixture) -> None:
    """A successful rename re-points the model **and** its document at the returned path, reseeding
    ``location`` and ``current_name`` from it and leaving the model clean.

    **Test steps:**

    * build a model over a directory-scoped document and mock the core rename to succeed
    * call ``rename_location``
    * verify it returned ``True``, the core rename got the old path and the new name, and path /
      location / current_name / the document's own path all moved to the new location
    """
    document = RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_folder" / "info.rehu")
    model = RehuDocumentModel(document)
    renamed = TUTORIALS / "new_name" / "info.rehu"
    rename = mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource", return_value=renamed)

    assert model.rename_location("new_name") is True

    rename.assert_called_once_with(TUTORIALS / "old_folder" / "info.rehu", "new_name")
    assert model.path == renamed
    assert model.location == (TUTORIALS / "new_name" / "info.rehu").as_posix()
    assert model.current_name == "new_name"
    assert document.path == renamed
    assert model.dirty is False
    assert model.rename_error == ""


def test_a_rename_that_landed_is_announced_once_from_the_new_path(mocker: MockerFixture) -> None:
    """``renamed`` fires once the rename landed, with the model already at its new path -- what the registry announces
    for the cache to read the record there (#566).

    **Test steps:**

    * mock the core rename to succeed on a dirty document, its save patched
    * rename it, noting the model's path each time ``renamed`` fires
    * verify it fired once, at the new path
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_folder" / "info.rehu"))
    model.title = "New Title"
    mocker.patch.object(model, "save")
    renamed = TUTORIALS / "new_name" / "info.rehu"
    mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource", return_value=renamed)
    heard: list[Path | None] = []
    model.renamed.connect(lambda: heard.append(model.path))

    assert model.rename_location("new_name") is True

    assert heard == [renamed]


def no_location(mocker: MockerFixture) -> RehuDocumentModel:
    """A model with no path at all.

    :param mocker: unused.
    :returns: the model.
    """
    del mocker
    return RehuDocumentModel(RehuDocument({"type": "Tutorial"}))


def pending_save(mocker: MockerFixture) -> RehuDocumentModel:
    """A model whose record has a save not landed yet.

    :param mocker: pytest-mock fixture.
    :returns: the model.
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    mocker.patch.object(model, "_RehuDocumentModel__pending_save_for", return_value=MagicMock())
    return model


def failing_save(mocker: MockerFixture) -> RehuDocumentModel:
    """A dirty model whose save before the move fails.

    :param mocker: pytest-mock fixture.
    :returns: the model.
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    model.title = "New Title"
    mocker.patch.object(model, "save", side_effect=OSError(5, "offline mount"))
    return model


def failing_move(mocker: MockerFixture) -> RehuDocumentModel:
    """A clean model whose move is refused.

    :param mocker: pytest-mock fixture.
    :returns: the model.
    """
    mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource", side_effect=OSError("boom"))
    return RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))


@mark.parametrize(
    "build",
    [
        param(no_location, id="no-location"),
        param(pending_save, id="pending-save"),
        param(failing_save, id="failing-save"),
        param(failing_move, id="failing-move"),
    ],
)
def test_a_rename_that_failed_is_never_announced(
    mocker: MockerFixture, build: Callable[[MockerFixture], RehuDocumentModel]
) -> None:
    """A refused rename moved nothing, so nothing is to be read at a new path (#566).

    **Test steps:**

    * build a model whose rename is refused at one of its steps
    * rename it
    * verify it failed and ``renamed`` never fired
    """
    model = build(mocker)
    heard: list[object] = []
    model.renamed.connect(lambda: heard.append(None))

    assert model.rename_location("new_name") is False

    assert not heard


def test_rename_location_reinstalls_the_image_scanner_on_success(mocker: MockerFixture) -> None:
    """A successful rename installs a **fresh** scanner, so ``image_scanner_changed`` tells the image
    strip and the Markdown viewer that the screenshot names they hold are stale.

    **Test steps:**

    * mock the core rename to succeed on a file-scoped document
    * connect to ``image_scanner_changed`` and rename
    * verify the signal fired and the scanner object was replaced, still over the `.rehu` lister
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    original = model.image_scanner
    received: list[object] = []
    model.image_scanner_changed.connect(received.append)  # type: ignore[attr-defined]
    mocker.patch(
        "rehuco_agent.documents.rehu_document_model.rename_rehu_resource",
        return_value=TUTORIALS / "new_name.rehu",
    )

    model.rename_location("new_name")

    assert len(received) == 1
    assert model.image_scanner is not original
    assert model.image_scanner is not None
    assert lister_of(model.image_scanner) is scan_rehu_screenshot_files


def test_rescan_images_reinstalls_the_image_scanner() -> None:
    """`rescan_images` reinstalls a **fresh** scanner, the same seam a screenshot-pattern change and a
    successful rename already reinstall it through -- what an image acquired outside this model's own
    editors (a drop's own write, a scrape's downloaded URL) calls once its bytes have landed, since
    neither wrote through anything that would otherwise notice (#73).

    **Test steps:**

    * connect to ``image_scanner_changed`` and call ``rescan_images``
    * verify the signal fired once and the scanner object was replaced, still over the `.rehu` lister
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "info.rehu"))
    original = model.image_scanner
    received: list[object] = []
    model.image_scanner_changed.connect(received.append)  # type: ignore[attr-defined]

    model.rescan_images()

    assert len(received) == 1
    assert model.image_scanner is not original
    assert model.image_scanner is not None
    assert lister_of(model.image_scanner) is scan_rehu_screenshot_files


def test_rename_location_logs_the_attempt_even_when_the_move_fails(
    mocker: MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    """The attempt is logged before the move is tried, so the log records what was asked for even when the move then
    fails -- the failure itself being the banner's record, which its strip writes (#709).

    **Test steps:**

    * make the core rename fail, capturing the log around it
    * verify the "Attempting" info record was written and the failure is on ``rename_error``
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource", side_effect=OSError("boom"))

    with caplog.at_level(logging.INFO):
        model.rename_location("new_name")

    assert any(record.getMessage().startswith("Attempting") for record in caplog.records)
    assert model.rename_error


def test_rename_location_reports_a_failed_move_without_touching_the_document(mocker: MockerFixture) -> None:
    """A refused rename leaves everything as it was and explains itself through ``rename_error``, using
    the OS's own ``strerror`` rather than the full ``[Errno n] ...`` rendering.

    **Test steps:**

    * make the core rename raise ``PermissionError`` on a file-scoped document
    * call ``rename_location``
    * verify it returned ``False``, path/location are unchanged, ``rename_error`` names both names
      and the OS reason, and no holders are offered for a refusal that is not over an open handle
    """
    path = TUTORIALS / "old_file.rehu"
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, path))
    mocker.patch(
        "rehuco_agent.documents.rehu_document_model.rename_rehu_resource",
        side_effect=PermissionError(13, "Permission denied", str(path)),
    )

    assert model.rename_location("new_name") is False

    assert model.path == path
    assert model.location == (TUTORIALS / "old_file.rehu").as_posix()
    assert model.rename_error == 'Could not rename "old_file" to "new_name": Permission denied.'
    assert model.rename_held is None


def sharing_violation() -> PermissionError:
    """A rename refused over an open handle, carrying its Windows code whatever platform the suite runs on.

    :returns: the error.
    """
    error = PermissionError(13, "The process cannot access the file because it is being used by another process")
    setattr(error, "winerror", 32)
    return error


def test_rename_location_offers_to_find_who_holds_a_refused_resource(mocker: MockerFixture) -> None:
    """A refusal over an open handle names the record to find the holders of, without asking who they are -- that
    question is slow, and waits for a click on the banner's magnifier (#505).

    **Test steps:**

    * make the core rename raise a sharing violation
    * call ``rename_location``
    * verify the banner says the operating system's reason, the record is offered, and nobody was asked
    """
    path = TUTORIALS / "old_file.rehu"
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, path))
    mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource", side_effect=sharing_violation())
    holders = mocker.patch("rehuco_agent.documents.rename_holders.file_holders")

    assert model.rename_location("new_name") is False

    assert model.rename_held == path
    assert model.rename_error == (
        'Could not rename "old_file" to "new_name": The process cannot access the file because it is being used '
        "by another process."
    )
    holders.assert_not_called()


def test_rename_location_forgets_the_holders_offer_when_a_retry_succeeds(mocker: MockerFixture) -> None:
    """The offer belongs to the failed attempt: the next attempt takes it away with the banner row.

    **Test steps:**

    * fail one rename over an open handle, then succeed the next
    * verify the record is offered after the first and not after the second
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    mocker.patch(
        "rehuco_agent.documents.rehu_document_model.rename_rehu_resource",
        side_effect=[sharing_violation(), TUTORIALS / "free.rehu"],
    )

    model.rename_location("free")
    assert model.rename_held is not None

    model.rename_location("free")

    assert model.rename_held is None


def test_rename_location_reports_a_refused_name(mocker: MockerFixture) -> None:
    """A name the core renamer refuses outright (a ``ValueError``, not an ``OSError``) reports through
    the same channel -- the banner explains, nothing is moved.

    **Test steps:**

    * make the core rename raise ``ValueError``
    * call ``rename_location``
    * verify ``False`` came back and ``rename_error`` carries the refusal
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    mocker.patch(
        "rehuco_agent.documents.rehu_document_model.rename_rehu_resource",
        side_effect=ValueError("'a/b' is not a plain file or folder name."),
    )

    assert model.rename_location("a/b") is False

    assert model.rename_error == 'Could not rename "old_file" to "a/b": \'a/b\' is not a plain file or folder name.'


def test_rename_location_clears_a_previous_error_when_a_retry_succeeds(mocker: MockerFixture) -> None:
    """``rename_error`` describes the **current** attempt: a retry that works takes the banner row away.

    **Test steps:**

    * fail one rename, then succeed the next
    * verify ``rename_error`` is set after the first and empty after the second
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    rename = mocker.patch(
        "rehuco_agent.documents.rehu_document_model.rename_rehu_resource",
        side_effect=[FileExistsError('"taken.rehu" already exists.'), TUTORIALS / "free.rehu"],
    )

    model.rename_location("taken")
    assert model.rename_error != ""

    model.rename_location("free")

    assert model.rename_error == ""
    assert rename.call_count == 2


def test_rename_location_refuses_a_document_with_no_location(mocker: MockerFixture, model: RehuDocumentModel) -> None:
    """A document with no location at all has nothing to rename: refused before any save or move is
    attempted. Distinct from a document merely not written *yet*
    (:func:`test_rename_location_renames_a_never_saved_document`), which renames fine.

    **Test steps:**

    * call ``rename_location`` on the path-less fixture model
    * verify ``False`` came back, ``rename_error`` says why, and the core rename was never called
    """
    rename = mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource")

    assert model.rename_location("new_name") is False

    assert "no location yet" in model.rename_error
    rename.assert_not_called()


def test_rename_location_renames_a_never_saved_document(mocker: MockerFixture) -> None:
    """A brand-new document -- "open in rehuco" on a folder, or an archive's companion -- renames like
    any other: it is born dirty, so the pre-move save writes its `.rehu` at the location it was bound
    to, and the rename then has a real file to move. Not being written *yet* is a reason to write it
    first, never a reason to refuse.

    **Test steps:**

    * build a ``create_new`` model bound to a folder's ``info.rehu``, never saved
    * patch ``save`` (standing in for the real write) and the core rename
    * call ``rename_location``
    * verify it saved first, then renamed, and adopted the new path
    """
    model = RehuDocumentModel.create_new(TUTORIALS / "My Tutorial" / "info.rehu")
    assert model.dirty is True
    assert model.saved_on_disk is False
    save = mocker.patch.object(model, "save")
    renamed = TUTORIALS / "Renamed" / "info.rehu"
    mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource", return_value=renamed)

    assert model.rename_location("Renamed") is True

    save.assert_called_once()
    assert model.path == renamed
    assert model.current_name == "Renamed"
    assert model.rename_error == ""


def test_rename_location_saves_first_when_dirty(mocker: MockerFixture) -> None:
    """A dirty model is saved before the move is attempted, so the files being moved aren't stale.

    **Test steps:**

    * dirty a model over a real path, then patch ``save`` and the core rename
    * call ``rename_location``
    * verify ``save`` was called
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    model.title = "New Title"
    assert model.dirty is True
    save = mocker.patch.object(model, "save")
    mocker.patch(
        "rehuco_agent.documents.rehu_document_model.rename_rehu_resource",
        return_value=TUTORIALS / "new_name.rehu",
    )

    model.rename_location("new_name")

    save.assert_called_once()


def test_rename_location_aborts_when_the_pre_move_save_fails(mocker: MockerFixture) -> None:
    """A pre-move save that raises ``OSError`` (an offline mount, #146) aborts the rename: nothing is
    moved, the document simply stays dirty, and ``rename_error`` explains -- this view-model has no
    widget to parent a retry/cancel dialog to, and a banner row is the channel every other failure here
    uses anyway.

    **Test steps:**

    * dirty a model, patch ``save`` to raise ``OSError``, and patch the core rename to detect a call
    * call ``rename_location``
    * verify ``False`` came back, ``rename_error`` names the save, the model is still dirty, and no
      rename was attempted
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    model.title = "New Title"
    mocker.patch.object(model, "save", side_effect=OSError(5, "offline mount"))
    rename = mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource")

    assert model.rename_location("new_name") is False

    assert model.rename_error == 'Could not save "old_file" before renaming it: offline mount.'
    assert model.dirty is True
    rename.assert_not_called()


def test_rename_location_aborts_when_the_pre_move_save_is_refused_by_a_lock(mocker: MockerFixture) -> None:
    """A save the document itself refuses raises ``ValueError``, not ``OSError`` -- a locked document's
    save is blocked ([[data-model#write-integrity]]) -- and is reported through the same channel rather
    than escaping as an unhandled error.

    **Test steps:**

    * dirty a model and patch ``save`` to raise the refusal a save-blocking lock produces
    * call ``rename_location``
    * verify ``False`` came back, ``rename_error`` carries the refusal, and no rename was attempted
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    model.title = "New Title"
    mocker.patch.object(model, "save", side_effect=ValueError("Refusing to save a locked document (missing)."))
    rename = mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource")

    assert model.rename_location("new_name") is False

    assert "Refusing to save a locked document" in model.rename_error
    rename.assert_not_called()


def test_rename_location_reports_a_resource_whose_file_has_gone_missing(mocker: MockerFixture) -> None:
    """A clean document whose file vanished out of band is refused by the core rename, and the refusal
    reaches the banner like any other -- nothing is renamed on a guess about what the set used to be.

    **Test steps:**

    * make the core rename raise ``FileNotFoundError``
    * call ``rename_location``
    * verify ``False`` came back and ``rename_error`` says the file is gone
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    mocker.patch(
        "rehuco_agent.documents.rehu_document_model.rename_rehu_resource",
        side_effect=FileNotFoundError('"old_file.rehu" is no longer on disk.'),
    )

    assert model.rename_location("new_name") is False

    assert model.rename_error == 'Could not rename "old_file" to "new_name": "old_file.rehu" is no longer on disk.'


def test_revert_clears_a_standing_rename_error(mocker: MockerFixture) -> None:
    """A revert clears a lingering rename failure along with everything else -- a revert leaves the
    model exactly as a fresh open would, and a fresh open carries no failed attempt.

    **Test steps:**

    * fail a rename so ``rename_error`` is set, then mock ``document.reload`` and revert
    * verify ``rename_error`` is empty again
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource", side_effect=OSError("boom"))
    model.rename_location("new_name")
    assert model.rename_error != ""
    mocker.patch.object(model.document, "reload")

    model.revert()

    assert model.rename_error == ""


def test_rename_location_does_not_save_when_clean(mocker: MockerFixture) -> None:
    """A clean model is not saved before attempting the move -- there is nothing to save.

    **Test steps:**

    * patch ``save`` and the core rename on a clean model
    * call ``rename_location``
    * verify ``save`` was not called
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_file.rehu"))
    assert model.dirty is False
    save = mocker.patch.object(model, "save")
    mocker.patch(
        "rehuco_agent.documents.rehu_document_model.rename_rehu_resource",
        return_value=TUTORIALS / "new_name.rehu",
    )

    model.rename_location("new_name")

    save.assert_not_called()


def test_rename_location_goes_through_the_coordinator_when_there_is_one(mocker: MockerFixture) -> None:
    """With a coordinator, the rename asks the running jobs to stand aside rather than going straight
    to disk (#241).

    **Test steps:**

    * build a model over a coordinator whose rename is mocked to succeed
    * rename
    * verify the coordinator was asked, the bare core function was not, and the new path was adopted
    """
    coordinator = RenameCoordinator()
    renamed = TUTORIALS / "new_name" / "info.rehu"
    through = mocker.patch.object(coordinator, "rename", return_value=renamed)
    direct = mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource")
    document = RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_folder" / "info.rehu")
    model = RehuDocumentModel(document, rename_coordinator=coordinator)

    assert model.rename_location("new_name") is True

    through.assert_called_once_with(TUTORIALS / "old_folder" / "info.rehu", "new_name")
    direct.assert_not_called()
    assert model.path == renamed


def test_a_rename_readers_will_not_release_fails_through_the_banner(mocker: MockerFixture) -> None:
    """A job that never lets go costs the rename its ceiling and then reports like any other refusal
    (#241).

    The reason this is a *failure* rather than a lock: the user is told what happened and may try
    again, where #240 would simply have refused to offer the rename at all.

    **Test steps:**

    * make the coordinator's rename time out waiting for readers
    * rename
    * verify it failed, said so in the banner, and left the document where it was
    """
    coordinator = RenameCoordinator()
    mocker.patch.object(coordinator, "rename", side_effect=RenameYieldTimeout("A task is still reading these files."))
    path = TUTORIALS / "old_folder" / "info.rehu"
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, path), rename_coordinator=coordinator)

    assert model.rename_location("new_name") is False

    assert "still reading these files" in model.rename_error
    assert model.path == path


def test_rename_location_goes_straight_to_disk_without_a_coordinator(mocker: MockerFixture) -> None:
    """With no coordinator there are no tracked readers to ask, so the barrier is skipped entirely.

    Not a lesser mode: it is the same operation with the empty case left out, which is what keeps every
    caller that has no running work -- most tests, and any headless use -- from having to build one.

    **Test steps:**

    * build a model with no coordinator and mock the core rename
    * rename
    * verify the core function did the work
    """
    renamed = TUTORIALS / "new_name" / "info.rehu"
    direct = mocker.patch("rehuco_agent.documents.rehu_document_model.rename_rehu_resource", return_value=renamed)
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / "old_folder" / "info.rehu"))

    assert model.rename_location("new_name") is True

    direct.assert_called_once_with(TUTORIALS / "old_folder" / "info.rehu", "new_name")
    assert model.path == renamed


@mark.parametrize(
    ("path", "expected"),
    [
        param("some_folder/info.rehu", "some_folder", id="info.rehu-uses-parent-dir"),
        param("my_tutorial.rehu", "my_tutorial", id="standalone-uses-file-stem"),
        param("some_folder/info.tc", "some_folder", id="info.tc-uses-parent-dir"),
        param("my_tutorial.tc", "my_tutorial", id="standalone-tc-uses-file-stem"),
    ],
)
def test_current_name_is_the_rename_target(path: str, expected: str) -> None:
    """``current_name`` is the folder name for a directory-scoped record, the file stem otherwise.

    A legacy ``info.tc`` is one of those (#250), so the name a rename suggestion offers to replace is the
    same one the tab shows and the same one :class:`~rehuco_core.RehuRenamer` would move.

    **Test steps:**

    * build a model over a document at ``path``
    * verify ``current_name`` is the expected rename-target name
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, TUTORIALS / path))

    assert model.current_name == expected


def test_current_name_is_empty_without_a_path(model: RehuDocumentModel) -> None:
    """A pathless document has no current name.

    **Test steps:**

    * read ``current_name`` off the pathless fixture model
    * verify it is empty
    """
    assert model.current_name == ""


def test_setting_title_emits_writes_through_and_dirties(model: RehuDocumentModel, document: RehuDocument) -> None:
    """Setting title emits its notify signal, writes through to the document, and marks dirty.

    **Test steps:**

    * bind the `title` field and connect to its notify signal
    * set ``model.title`` to a new value
    * verify the signal fired once with it, the document's primary source now holds it, and dirty is set
    """
    received: list[str] = []
    model.bind(Field[str]("title")).changed.connect(received.append)

    model.title = "New Title"

    assert received == ["New Title"]
    assert document.title == "New Title"
    assert model.dirty is True


def test_setting_publisher_and_url_write_through(model: RehuDocumentModel, document: RehuDocument) -> None:
    """Publisher and url setters write through to the document's primary source too.

    **Test steps:**

    * set ``model.publisher`` and ``model.url``
    * verify both land on the document's primary source
    """
    model.publisher = "New Publisher"
    model.url = "https://changed.example"

    assert document.publisher == "New Publisher"
    assert document.url == "https://changed.example"


def test_add_source_fills_an_empty_primary() -> None:
    """`add_source` fills the primary source's `url`/`publisher` when it has none yet, through the
    existing setters, so dirty tracking follows the usual path (#272).

    **Test steps:**

    * build a model over a document with no sources
    * call ``add_source``
    * verify the primary source now holds both, and the model is dirty
    """
    document = RehuDocument({"type": "Tutorial"})
    model = RehuDocumentModel(document)

    model.add_source("Some Publisher", "https://example.com/page")

    assert document.url == "https://example.com/page"
    assert document.publisher == "Some Publisher"
    assert model.dirty is True


def test_add_source_gives_a_primary_with_a_publisher_but_no_url_the_url() -> None:
    """A primary that names a publisher but has no URL takes the scraped page's URL and keeps its own
    publisher (#386) -- the page is not appended as a second source, so the URL is never stored twice.

    **Test steps:**

    * build a model over a primary holding a publisher and no URL
    * call ``add_source``
    * verify the URL is on the primary at once, the publisher is untouched, and there is one source
    * set the same URL by hand, as the editor's URL line does, and verify there is still one source
    """
    document = RehuDocument({"type": "Tutorial", "sources": [{"publisher": "Original", "primary": True}]})
    model = RehuDocumentModel(document)

    model.add_source("Scraped Publisher", "https://example.com/page")

    assert model.url == "https://example.com/page"
    assert document.sources == [{"publisher": "Original", "url": "https://example.com/page", "primary": True}]
    assert model.dirty is True

    model.url = "https://example.com/page"

    assert len(document.sources) == 1


def test_add_source_compares_urls_after_trimming(model: RehuDocumentModel, document: RehuDocument) -> None:
    """A scraped URL with stray whitespace still matches the source that has it (#386).

    **Test steps:**

    * call ``add_source`` with the primary's URL padded by spaces
    * verify there is still one source and the model is not dirty
    """
    model.add_source("Whatever", "  https://example.com  ")

    assert len(document.sources) == 1
    assert model.dirty is False


def test_add_source_fills_only_the_empty_publisher_of_the_matching_entry() -> None:
    """The three cases `add_source` decides by `url` alone (#366): an existing URL with a publisher is
    left as it is, an existing URL with an empty publisher gets this one, a new URL is appended -- and a
    publisher is never written onto an entry whose URL did not match, primary or not.

    **Test steps:**

    * start from a primary that already names a publisher and a second entry with an empty one
    * add the first URL again under another publisher: nothing changes
    * add the second URL again: only its empty publisher is filled, and ``sources_changed`` fires
    * add a third URL: appended with its publisher
    """
    document = RehuDocument(
        {
            "type": "Tutorial",
            "sources": [
                {"title": "T", "url": "https://www.foo.com/1", "publisher": "Foo123", "primary": True},
                {"title": "T", "url": "https://www.bar.com/123", "publisher": ""},
            ],
        }
    )
    model = RehuDocumentModel(document)
    received = 0

    def _record(*_args: object) -> None:
        nonlocal received
        received += 1

    model.sources_changed.connect(_record)  # type: ignore[attr-defined]

    model.add_source("Foo", "https://www.foo.com/1")
    assert document.sources[0]["publisher"] == "Foo123"
    assert model.dirty is False
    assert received == 0

    model.add_source("Bar", "https://www.bar.com/123")
    assert document.sources[1]["publisher"] == "Bar"
    assert document.sources[0]["publisher"] == "Foo123"
    assert model.dirty is True
    assert received == 1

    model.add_source("Baz", "https://www.baz.com/456")
    assert document.sources[2] == {"title": "T", "publisher": "Baz", "url": "https://www.baz.com/456"}
    assert len(document.sources) == 3
    assert received == 2


def test_add_source_fills_the_primary_publisher_when_its_own_url_matches() -> None:
    """The matching entry being the primary goes through the `publisher` setter, so the fill dirties and
    notifies exactly as an edit through that field does (#366).

    **Test steps:**

    * build a model over a primary holding a URL and no publisher
    * call ``add_source`` with that same URL and a publisher
    * verify the document's publisher is the scraped one and the model is dirty
    """
    document = RehuDocument({"type": "Tutorial", "sources": [{"url": "https://example.com/page", "primary": True}]})
    model = RehuDocumentModel(document)

    model.add_source("Scraped Publisher", "https://example.com/page")

    assert document.publisher == "Scraped Publisher"
    assert model.dirty is True


def test_add_source_appends_when_the_primary_already_has_a_url(
    model: RehuDocumentModel, document: RehuDocument
) -> None:
    """A second source, once the primary already has one, is appended rather than overwriting it, and
    `sources_changed` fires since that write bypasses the field setters (#272).

    **Test steps:**

    * connect to ``sources_changed``
    * call ``add_source`` with a new URL
    * verify the primary is untouched, a new entry was appended, dirty is set, and the signal fired once
    """
    received = 0

    def _record(*_args: object) -> None:
        nonlocal received
        received += 1

    model.sources_changed.connect(_record)  # type: ignore[attr-defined]

    model.add_source("Other Publisher", "https://other.example.com")

    assert document.url == "https://example.com"
    assert document.sources[-1] == {"title": "Foo", "publisher": "Other Publisher", "url": "https://other.example.com"}
    assert model.dirty is True
    assert received == 1


def test_add_source_is_a_no_op_for_a_duplicate_url(model: RehuDocumentModel, document: RehuDocument) -> None:
    """A source already present by `url` is never duplicated (#272).

    **Test steps:**

    * call ``add_source`` with the primary's own URL under another publisher
    * verify the sources are unchanged and the model is not dirty
    """
    model.add_source("Whatever", "https://example.com")

    assert document.sources == [{"title": "Foo", "publisher": "Bar", "url": "https://example.com", "primary": True}]
    assert model.dirty is False


def test_model_seeds_released_from_the_document(document: RehuDocument) -> None:
    """The ``released`` field seeds from the document's top-level value, without dirtying.

    **Test steps:**

    * set ``released`` directly on the document, then construct a fresh model over it
    * verify the model mirrors it and is clean
    """
    document.released = "2025-03"
    fresh_model = RehuDocumentModel(document)

    assert fresh_model.released == "2025-03"
    assert fresh_model.dirty is False


def test_model_seeds_released_none_when_absent(model: RehuDocumentModel) -> None:
    """``released`` seeds ``None`` (not a coerced empty string) when the document has no value for it
    ([[field-schema#deferred-items]]).

    **Test steps:**

    * read ``released`` off the shared fixture, which sets no ``released``
    * verify it is ``None``
    """
    assert model.released is None


def test_setting_released_writes_through_and_dirties(model: RehuDocumentModel, document: RehuDocument) -> None:
    """Setting ``released`` writes through to the document (not source-scoped) and marks dirty.

    **Test steps:**

    * set ``model.released``
    * verify it lands on the document directly, and the model is dirty
    """
    model.released = "2025-03-08"

    assert document.released == "2025-03-08"
    assert model.dirty is True


def test_setting_released_to_none_removes_it(model: RehuDocumentModel, document: RehuDocument) -> None:
    """Setting ``released`` to ``None`` removes the stored key rather than writing a JSON ``null``
    ([[field-schema#deferred-items]]).

    **Test steps:**

    * set ``model.released``, then set it back to ``None``
    * verify the document reads it back as ``None`` and holds no ``released`` key
    """
    model.released = "2025-03-08"

    model.released = None

    assert document.released is None
    assert "released" not in document.data["core"]


def test_model_seeds_description_from_the_document(document: RehuDocument) -> None:
    """The ``description`` field seeds from the document's top-level value, without dirtying.

    **Test steps:**

    * set ``description`` directly on the document, then construct a fresh model over it
    * verify the model mirrors it and is clean
    """
    document.description = "# Notes\n\nsome prose"
    fresh_model = RehuDocumentModel(document)

    assert fresh_model.description == "# Notes\n\nsome prose"
    assert fresh_model.dirty is False


def test_setting_description_writes_through_and_dirties(model: RehuDocumentModel, document: RehuDocument) -> None:
    """Setting ``description`` writes through to the document (top-level, not source-scoped) and dirties.

    **Test steps:**

    * set ``model.description``
    * verify it lands on the document directly, and the model is dirty
    """
    model.description = "edited prose"

    assert document.description == "edited prose"
    assert model.dirty is True


def test_model_seeds_hidden_images_from_the_document(document: RehuDocument) -> None:
    """The ``hidden_images`` field seeds from the document's top-level list, without dirtying.

    **Test steps:**

    * set ``hidden_images`` directly on the document, then construct a fresh model over it
    * verify the model mirrors it and is clean
    """
    document.hidden_images = ["info00.jpg"]
    fresh_model = RehuDocumentModel(document)

    assert fresh_model.hidden_images == ["info00.jpg"]
    assert fresh_model.dirty is False


def test_setting_hidden_images_writes_through_and_dirties(model: RehuDocumentModel, document: RehuDocument) -> None:
    """Setting ``hidden_images`` writes through to the document (top-level) and dirties.

    **Test steps:**

    * set ``model.hidden_images``
    * verify it lands on the document directly, and the model is dirty
    """
    model.hidden_images = ["info01.png"]

    assert document.hidden_images == ["info01.png"]
    assert model.dirty is True


# image_files() listing moved to rehuco_core.scan_rehu_screenshot_files -- see rehuco-core's test_rehu_screenshots.py


@mark.parametrize("attr", [param("original_size", id="original_size"), param("current_size", id="current_size")])
def test_model_seeds_size_fields_from_the_document(attr: str, document: RehuDocument) -> None:
    """``original_size``/``current_size`` seed from the document's top-level value, without dirtying.

    **Test steps:**

    * set ``attr`` directly on the document, then construct a fresh model over it
    * verify the model mirrors it and is clean
    """
    setattr(document, attr, 5368709120)
    fresh_model = RehuDocumentModel(document)

    assert getattr(fresh_model, attr) == 5368709120
    assert fresh_model.dirty is False


@mark.parametrize("attr", [param("original_size", id="original_size"), param("current_size", id="current_size")])
def test_model_seeds_size_fields_none_when_absent(attr: str, model: RehuDocumentModel) -> None:
    """``original_size``/``current_size`` seed ``None`` (not a coerced zero) when the document has no
    value for them ([[field-schema#deferred-items]]).

    **Test steps:**

    * read ``attr`` off the shared fixture, which sets neither
    * verify it is ``None``
    """
    assert getattr(model, attr) is None


@mark.parametrize("attr", [param("original_size", id="original_size"), param("current_size", id="current_size")])
def test_setting_a_size_field_writes_through_and_dirties(
    attr: str, model: RehuDocumentModel, document: RehuDocument
) -> None:
    """Setting ``original_size``/``current_size`` writes through to the document and marks dirty.

    **Test steps:**

    * set ``model.<attr>``
    * verify it lands on the document directly, and the model is dirty
    """
    setattr(model, attr, 5368709120)

    assert getattr(document, attr) == 5368709120
    assert model.dirty is True


@mark.parametrize("attr", [param("original_size", id="original_size"), param("current_size", id="current_size")])
def test_setting_a_size_field_to_none_removes_it(attr: str, model: RehuDocumentModel, document: RehuDocument) -> None:
    """Setting ``original_size``/``current_size`` to ``None`` removes the stored key rather than
    writing a JSON ``null`` ([[field-schema#deferred-items]]).

    **Test steps:**

    * set ``model.<attr>``, then set it back to ``None``
    * verify the document reads it back as ``None`` and holds no key for it
    """
    setattr(model, attr, 5368709120)

    setattr(model, attr, None)

    assert getattr(document, attr) is None
    assert attr not in document.data["core"]


def test_model_seeds_empty_lists_from_a_document_with_none(model: RehuDocumentModel) -> None:
    """A document with no list fields seeds the model's list fields to empty, without dirtying.

    **Test steps:**

    * construct a model over a document with no ``authors``/``advertised_tags``/``extra_tags``
    * verify each reads back as an empty list and the model is clean
    """
    assert model.authors == []
    assert model.advertised_tags == []
    assert model.extra_tags == []
    assert model.dirty is False


def test_model_seeds_list_fields_from_the_document() -> None:
    """The list fields seed from the document's top-level ``authors``/``advertised_tags``/``extra_tags``.

    **Test steps:**

    * construct a model over a document carrying all three lists
    * verify each field mirrors the stored value, and the model is clean
    """
    document = RehuDocument(
        {
            "type": "Tutorial",
            "authors": ["Author One"],
            "advertised_tags": ["scraped"],
            "extra_tags": ["personal"],
        }
    )
    model = RehuDocumentModel(document)

    assert model.authors == ["Author One"]
    assert model.advertised_tags == ["scraped"]
    assert model.extra_tags == ["personal"]
    assert model.dirty is False


def test_setting_authors_advertised_tags_extra_tags_write_through(
    model: RehuDocumentModel, document: RehuDocument
) -> None:
    """Setting authors/advertised_tags/extra_tags writes through to the document (not source-scoped) and dirties.

    **Test steps:**

    * set ``model.authors``, ``model.advertised_tags``, ``model.extra_tags``
    * verify all three land on the document directly, and the model is dirty
    """
    model.authors = ["New Author"]
    model.advertised_tags = ["new-tag"]
    model.extra_tags = ["extra"]

    assert document.authors == ["New Author"]
    assert document.advertised_tags == ["new-tag"]
    assert document.extra_tags == ["extra"]
    assert model.dirty is True


def test_model_seeds_a_mixed_authors_list_untouched() -> None:
    """A string/record ``authors`` mix seeds the model verbatim ([[field-schema#authors]]) -- a record
    entry is no longer flattened to a string.

    **Test steps:**

    * construct a model over a document whose ``authors`` mixes a string and a name+url record
    * verify the model mirrors both, record intact, without dirtying
    """
    document = RehuDocument({"type": "Tutorial", "authors": ["A", {"name": "B", "url": "https://b.example"}]})
    model = RehuDocumentModel(document)

    assert model.authors == ["A", {"name": "B", "url": "https://b.example"}]
    assert model.dirty is False


def test_editing_authors_preserves_another_entry_record(document: RehuDocument) -> None:
    """Editing one ``authors`` entry never shreds another entry's record ([[field-schema#authors]]).

    **Test steps:**

    * seed a document carrying a plain name plus a name+url record
    * set the model's ``authors`` to a new list keeping the record and changing the string entry
    * verify the document keeps the record as a record and takes the edited string
    """
    document.authors = ["Old Name", {"name": "Keep", "url": "https://keep.example"}]
    model = RehuDocumentModel(document)

    model.authors = ["New Name", *model.authors[1:]]

    assert document.authors == ["New Name", {"name": "Keep", "url": "https://keep.example"}]
    assert model.dirty is True


def test_setting_authors_writes_canonical_minimal_form(model: RehuDocumentModel, document: RehuDocument) -> None:
    """A name-only record set on the model is stored as a plain string; a record with a url stays a
    record -- canonical minimal form ([[field-schema#authors]]).

    **Test steps:**

    * set the model's ``authors`` to a name-only record and a name+url record
    * verify the document stores the first as a bare string and the second as a record
    """
    model.authors = [{"name": "Bare"}, {"name": "Linked", "url": "https://linked.example"}]

    assert document.authors == ["Bare", {"name": "Linked", "url": "https://linked.example"}]
    assert model.dirty is True


def test_setting_title_to_equal_value_is_a_no_op(model: RehuDocumentModel) -> None:
    """Assigning the current value emits nothing and leaves the model clean.

    **Test steps:**

    * bind the `title` field and connect to its notify signal, then assign ``title`` its current value
    * verify no signal fired and the model stayed clean (no spurious dirty)
    """
    received: list[str] = []
    model.bind(Field[str]("title")).changed.connect(received.append)

    model.title = "Foo"

    assert not received
    assert model.dirty is False


def test_setting_title_on_sourceless_document_creates_primary() -> None:
    """Editing a sourceless document creates a primary source through the view-model.

    **Test steps:**

    * build a model over a document with no ``sources``
    * set ``model.title``
    * verify the document gained a primary source holding the value
    """
    document = RehuDocument({"type": "Tutorial"})
    model = RehuDocumentModel(document)

    model.title = "Fresh"

    assert document.primary_source is not None
    assert document.title == "Fresh"


@mark.usefixtures("real_path_stat")
def test_save_writes_document_and_clears_dirty(tmp_path: Path, document: RehuDocument) -> None:
    """save() writes the document to its file and clears the dirty flag.

    **Test steps:**

    * build a model over the sample document, saved to a file under ``tmp_path``
    * dirty the model with an edit
    * call ``model.save()``
    * verify the file holds the edit and the model is clean again
    """
    path = tmp_path / "info.rehu"
    document.save(path)
    model = RehuDocumentModel(RehuDocument.load(path))

    model.title = "New Title"
    assert model.dirty is True

    model.save()

    assert RehuDocument.load(path).title == "New Title"
    assert model.dirty is False


def test_revert_reseeds_from_a_reloaded_document_and_clears_dirty(mocker: MockerFixture, on_disk: RehuDocument) -> None:
    """revert() re-reads the document and reseeds every common-core field from it, then clears dirty.

    Picks up values the model never held before (neither the original seed nor the unsaved edit),
    proving it re-reads rather than just resetting to the last-loaded snapshot (#41). Changes every
    common-core field so each write-through handler's reverting-guard early-return actually runs
    (not just title's).

    **Test steps:**

    * make an unsaved edit, dirtying the model
    * have the file read back with an out-of-band change touching every field
    * call ``model.revert()``
    * verify the file was read again, every field reflects the *reloaded* value (not the edit, not the
      original) and dirty clears
    """
    document = on_disk
    model = RehuDocumentModel(document)
    model.title = "Unsaved Edit"
    assert model.dirty is True

    def fake_reload() -> None:
        core = document.data.setdefault("core", {})
        core["sources"] = [
            {
                "title": "Reloaded Title",
                "publisher": "Reloaded Publisher",
                "url": "https://reloaded.example",
                "primary": True,
            }
        ]
        core["authors"] = ["Reloaded Author"]
        core["released"] = "2030-01"
        core["original_size"] = 5368709120
        core["current_size"] = 1073741824
        core["advertised_tags"] = ["reloaded-tag"]
        core["extra_tags"] = ["reloaded-extra"]
        core["description"] = "# Reloaded\n\nprose"
        core["hidden_images"] = ["reloaded.jpg"]

    read = reloads_as(mocker, document, fake_reload)

    model.revert()

    read.assert_called_once()
    assert read.call_args.args[1] == ResourceKey(ON_DISK_PATH)
    assert model.title == "Reloaded Title"
    assert model.publisher == "Reloaded Publisher"
    assert model.url == "https://reloaded.example"
    assert model.authors == ["Reloaded Author"]
    assert model.released == "2030-01"
    assert model.original_size == 5368709120
    assert model.current_size == 1073741824
    assert model.advertised_tags == ["reloaded-tag"]
    assert model.extra_tags == ["reloaded-extra"]
    assert model.description == "# Reloaded\n\nprose"
    assert model.hidden_images == ["reloaded.jpg"]
    assert model.dirty is False


def test_revert_recomputes_locked_from_the_reloaded_format_version(
    mocker: MockerFixture, on_disk: RehuDocument
) -> None:
    """revert() recomputes :attr:`~RehuDocumentModel.locked` from the reloaded document's
    ``format_version``, picking up an out-of-band change to it just like any other field.

    **Test steps:**

    * start with a clean, unlocked model
    * have the file read back now carrying a newer ``format_version``
    * call ``model.revert()``
    * verify the model is now locked
    """
    model = RehuDocumentModel(on_disk)
    assert model.locked is False
    newer_version = CURRENT_FORMAT_VERSION + 1

    def fake_reload() -> None:
        on_disk.data["format_version"] = newer_version

    reloads_as(mocker, on_disk, fake_reload)

    model.revert()

    assert model.locked is True


def test_revert_is_the_fix_retry_loop_over_a_load_failure(mocker: MockerFixture) -> None:
    """revert() is the fix-retry loop for an unreadable file: reverting onto a still-broken file locks in
    place without throwing, and reverting once it reads cleanly drops the lock and seeds the fields
    ([[data-model#write-integrity]]).

    **Test steps:**

    * open a real document from a mocked file
    * make the file vanish, then revert -- verify no throw, model now locked ``MISSING``, not dirty
    * make the file read cleanly again, then revert -- verify the lock drops and fields seed
    """
    path = FAKE / "info.rehu"
    mocker.patch.object(Path, "read_text", return_value=json.dumps({"core": {"type": "tutorial"}}))
    model = RehuDocumentModel(RehuDocument.load(path))
    assert model.locked is False

    mocker.patch.object(Path, "read_text", side_effect=FileNotFoundError("gone"))
    model.revert()  # must not raise
    assert model.locked is True
    assert [reason.kind for reason in model.lock_reasons] == [LockReasonKind.MISSING]
    assert model.dirty is False

    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps({"core": {"sources": [{"title": "Fixed", "primary": True}]}}),
    )
    model.revert()
    assert model.locked is False
    assert not model.lock_reasons
    assert model.title == "Fixed"


def test_revert_reseeds_type_fields_too(mocker: MockerFixture, on_disk: RehuDocument) -> None:
    """revert() also reseeds the type-field-backed scalars (bool/int) from the reloaded document.

    ``rating`` is per-user (#99), so the simulated on-disk state carries it where a real reload's
    migration would put it: under the block's ``users`` map, keyed by this document's username
    (``admin``, the default -- [[field-schema#per-user-shared]]).

    **Test steps:**

    * have the file read back with a rating change
    * call ``model.revert()``
    * verify ``model.rating`` reflects the reloaded value
    """
    model = RehuDocumentModel(on_disk)

    def fake_reload() -> None:
        on_disk.data["tutorial"] = {"users": {"admin": {"rating": -3}}}

    reloads_as(mocker, on_disk, fake_reload)

    model.revert()

    assert model.rating == -3


def test_revert_reseeds_location_from_the_document_path(mocker: MockerFixture) -> None:
    """revert() reseeds ``location`` from the document's path, discarding an in-memory change.

    **Test steps:**

    * build a model over a document with a path, then change ``location`` in memory to something else
    * have the file read back unchanged (the path stays)
    * call ``model.revert()`` and verify ``location`` snaps back to the document's path
    """
    document = RehuDocument({"type": "Tutorial"}, TUTORIALS / "foo" / "info.rehu")
    model = RehuDocumentModel(document)
    model.location = (TUTORIALS.parent / "edited" / "elsewhere").as_posix()
    reloads_as(mocker, document)

    model.revert()

    assert model.location == (TUTORIALS / "foo" / "info.rehu").as_posix()


def test_revert_does_not_write_back_to_a_sourceless_document(mocker: MockerFixture) -> None:
    """Reseeding during revert is guarded: it doesn't synthesize a primary source on a document with none.

    Without the guard, reseeding empty ``title``/``publisher``/``url`` would still call each setter,
    which creates a flagged primary source on a document that has none -- an unwanted side effect of
    a pure reseed (#41).

    **Test steps:**

    * build a model over a document with no ``sources``, and have the file read back unchanged
    * call ``model.revert()``
    * verify no primary source was synthesized
    """
    document = RehuDocument({"type": "Tutorial"}, ON_DISK_PATH)
    model = RehuDocumentModel(document)
    reloads_as(mocker, document)

    model.revert()

    assert document.sources == []


def test_revert_emits_reloaded_even_when_nothing_changed(mocker: MockerFixture) -> None:
    """Every revert emits ``reloaded``, including the reverting of a clean, unlocked document that moves
    no property at all -- the file seam is the event, not a value change (#174).

    ``dirty`` is already ``False``, ``path`` reseeds to the same path and ``lock_reasons`` to an equal
    list, so no notify signal fires; without ``reloaded`` nothing would tell a file-watching consumer
    that the bytes on disk may have just been edited out of band.

    **Test steps:**

    * build a clean, unlocked model over a document with a path, and have the file read back unchanged
    * record ``reloaded`` emissions, then revert
    * verify it fired once and the model stayed clean and unlocked
    """
    document = RehuDocument({"type": "Tutorial"}, ON_DISK_PATH)
    model = RehuDocumentModel(document)
    reloads_as(mocker, document)
    fired: list[None] = []
    model.reloaded.connect(lambda: fired.append(None))

    model.revert()

    assert fired == [None]
    assert model.dirty is False
    assert model.locked is False


def test_revert_without_a_path_propagates(model: RehuDocumentModel, document: RehuDocument) -> None:
    """revert() refuses a document that was never loaded from or saved to a file: there is nothing to read.

    **Test steps:**

    * call ``model.revert()`` on a document with no path
    * verify ``ValueError`` is raised
    """
    assert document.path is None
    with raises(ValueError, match="no path to revert from"):
        model.revert()


def test_convert_replaces_the_document_reseeds_and_unlocks(mocker: MockerFixture) -> None:
    """convert() adopts the records' ``convert`` result as the wrapped document, reseeds every field, clears
    dirty, and drops locked to ``False``.

    **Test steps:**

    * build a model over a legacy ``.tc``-backed document
    * mock the records' ``convert`` to return a fresh, unlocked document with a different title
    * call ``model.convert(keep_backups=True)``
    * verify the model now reflects the fresh document, and is unlocked and clean
    """
    tc_document = RehuDocument(
        {"type": "Tutorial", "sources": [{"title": "Old Title", "primary": True}]},
        FAKE / "info.tc",
        legacy_tc=True,
    )
    model = RehuDocumentModel(tc_document)
    assert model.locked is True

    converted = RehuDocument(
        {"type": "Tutorial", "sources": [{"title": "New Title", "primary": True}]}, FAKE / "info.rehu"
    )
    converts_to(mocker, converted)

    model.convert(keep_backups=True)

    assert model.document is converted
    assert model.title == "New Title"
    assert model.dirty is False
    assert model.locked is False


def test_convert_emits_reloaded(mocker: MockerFixture) -> None:
    """convert() emits ``reloaded`` too -- it replaces the file the model stands for, the other half of
    the file seam ``revert`` raises (#174).

    **Test steps:**

    * build a model over a legacy ``.tc``-backed document, with the records' ``convert`` mocked to a fresh document
    * record ``reloaded`` emissions, then convert
    * verify it fired once
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, FAKE / "info.tc", legacy_tc=True))
    converts_to(mocker, RehuDocument({"type": "Tutorial"}, FAKE / "info.rehu"))
    fired: list[None] = []
    model.reloaded.connect(lambda: fired.append(None))

    model.convert(keep_backups=True)

    assert fired == [None]


def test_convert_failure_does_not_emit_reloaded(mocker: MockerFixture) -> None:
    """A records ``convert`` that raises leaves the file seam uncrossed, so no ``reloaded`` fires and a
    consumer never re-reads for a conversion that didn't happen (#174).

    **Test steps:**

    * build a model over a legacy ``.tc``-backed document, with the records' ``convert`` raising ``FileExistsError``
    * record ``reloaded`` emissions, then call convert and let the error propagate
    * verify nothing fired
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, FAKE / "info.tc", legacy_tc=True))
    mocker.patch.object(Records, "convert", side_effect=FileExistsError("already converted"))
    fired: list[None] = []
    model.reloaded.connect(lambda: fired.append(None))

    with raises(FileExistsError):
        model.convert(keep_backups=True)

    assert not fired


def test_convert_passes_keep_backups_and_overwrite_through(mocker: MockerFixture) -> None:
    """convert() forwards this document's path and keyword arguments to the records' ``convert``, with the
    **current** user as the one converting.

    The username is the identity setting's current user (#622), not the unknown one the legacy document was
    opened as (#109): the ``.tc``'s per-user values that differ from a new record's are filed under the person
    converting ([[field-schema#per-user-shared]]).

    **Test steps:**

    * build a model over a legacy ``.tc``-backed document at a known path, opened as ``unknown``
    * set the current user to ``alice`` and mock the records' ``convert``
    * call ``model.convert`` with specific ``keep_backups``/``overwrite`` values
    * verify the records' ``convert`` was called with the document's key, those exact values, and ``alice``
    """
    tc_path = FAKE / "info.tc"
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, tc_path, legacy_tc=True, username="unknown"))
    shared_identity_settings().current_username = "alice"
    mock_convert = converts_to(mocker, RehuDocument({"type": "Tutorial"}, tc_path.with_suffix(".rehu")))
    deleter = mocker.Mock()
    mocker.patch("rehuco_agent.documents.rehu_document_model.configured_deleter", return_value=deleter)

    model.convert(keep_backups=False, overwrite=True)

    mock_convert.assert_called_once_with(
        ResourceKey(tc_path),
        keep_backups=False,
        overwrite=True,
        username="alice",
        excluded_patterns=EXCLUDED_FILE_PATTERNS,
        screenshot_name_patterns=SCREENSHOT_NAME_PATTERNS,
        deleter=deleter,
    )


def test_convert_prefers_an_explicit_deleter_over_the_configured_one(mocker: MockerFixture) -> None:
    """An explicit ``deleter`` (#301: the document widget's own `AskingDeleter`) overrides
    `configured_deleter`, rather than being layered under it.

    **Test steps:**

    * build a model over a legacy ``.tc``-backed document
    * mock the records' ``convert`` and ``configured_deleter``
    * call ``model.convert`` with an explicit deleter
    * verify the records' ``convert`` received it, and ``configured_deleter`` was never asked
    """
    tc_path = FAKE / "info.tc"
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, tc_path, legacy_tc=True))
    mock_convert = converts_to(mocker, RehuDocument({"type": "Tutorial"}, tc_path.with_suffix(".rehu")))
    configured = mocker.patch("rehuco_agent.documents.rehu_document_model.configured_deleter")
    explicit_deleter = mocker.Mock()

    model.convert(keep_backups=False, deleter=explicit_deleter)

    assert mock_convert.call_args.kwargs["deleter"] is explicit_deleter
    configured.assert_not_called()


def test_convert_raises_for_a_non_legacy_document(mocker: MockerFixture, model: RehuDocumentModel) -> None:
    """convert() refuses to run on a document that isn't a legacy ``.tc`` mapping.

    **Test steps:**

    * mock the records' ``convert``
    * call ``model.convert()`` on the sample (non-legacy) model
    * verify ``ValueError`` and that the records' ``convert`` was never called
    """
    mock_convert = mocker.patch.object(Records, "convert")

    with raises(ValueError, match="legacy .tc"):
        model.convert(keep_backups=True)

    mock_convert.assert_not_called()


def test_convert_without_a_path_raises(mocker: MockerFixture) -> None:
    """convert() refuses to run on a legacy document that was never loaded from a file.

    **Test steps:**

    * build a model over a legacy ``.tc``-backed document with no path
    * call ``model.convert()``
    * verify ``ValueError``
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, legacy_tc=True))
    mock_convert = mocker.patch.object(Records, "convert")

    with raises(ValueError, match="no path to convert"):
        model.convert(keep_backups=True)

    mock_convert.assert_not_called()


def test_convert_failure_leaves_the_model_completely_untouched(mocker: MockerFixture) -> None:
    """A failure from the records' ``convert`` propagates and leaves ``document``/``locked``/``dirty`` exactly
    as they were before the call.

    **Test steps:**

    * build a model over a legacy ``.tc``-backed document
    * mock the records' ``convert`` to raise ``FileExistsError``
    * call ``model.convert()``
    * verify the exception propagates and the model still wraps the original document, still locked
    """
    tc_document = RehuDocument({"type": "Tutorial"}, FAKE / "info.tc", legacy_tc=True)
    model = RehuDocumentModel(tc_document)
    mocker.patch.object(Records, "convert", side_effect=FileExistsError("stale backup"))

    with raises(FileExistsError):
        model.convert(keep_backups=True)

    assert model.document is tc_document
    assert model.locked is True


def test_a_legacy_document_gets_the_same_listers_as_a_converted_one() -> None:
    """A ``.tc`` scans for the same two kinds a ``.rehu`` does -- it simply has none of the first (#270).

    Emphatically **not** the tc rename plan (`scan_tc_screenshots`): that reports each slot's
    *winner* out of renames that have not happened, which made a collision it would leave alone look
    like the one un-converted file among several that are all un-converted. What conversion will do to
    each is the *After conversion* column's to say (#293), not a lister's.

    **Test steps:**

    * construct a model over a document with ``legacy_tc=True``
    * verify its numbered lister is the ``<stem>NN`` scan, the same one a ``.rehu`` gets
    * verify its un-converted lister is bound to the shared settings' effective patterns (#281)
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, legacy_tc=True))
    assert isinstance(model.image_scanner, RehuDocumentImageScanner)

    assert lister_of(model.image_scanner) is scan_rehu_screenshot_files

    unconverted = unconverted_lister_of(model.image_scanner)
    assert isinstance(unconverted, partial)
    assert unconverted.func is scan_unconverted_screenshots
    assert unconverted.keywords["patterns"] == shared_screenshot_patterns_settings().screenshot_name_patterns


def test_nothing_beside_an_unconverted_tc_is_singled_out(mocker: MockerFixture) -> None:
    """Every pattern-matched image beside a ``.tc`` is un-converted, because none has been renamed.

    The regression this pins: listing a ``.tc`` from the rename plan made ``sample-00.jpg`` -- the file
    a conversion would leave alone, ``cover.jpg`` having won slot 00 -- the only row marked
    un-converted, while ``cover.jpg`` and ``sample-01.jpg`` looked settled. All three are equally
    un-renamed on disk, and a plan is not a state (#270, #292, #293).

    **Test steps:**

    * mock a ``.tc`` directory holding the three images, with no ``infoNN`` among them
    * read the model's scanner
    * verify the numbered half is empty and all three are un-converted, in natural-sort order
    """
    names = ["info.tc", "cover.jpg", "sample-01.jpg", "sample-00.jpg"]
    mocker.patch.object(Path, "iterdir", return_value=[Path(name) for name in names])
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, FAKE / "info.tc", legacy_tc=True))
    assert isinstance(model.image_scanner, RehuDocumentImageScanner)

    screenshots = model.image_scanner.screenshots()

    assert not screenshots.numbered
    assert [path.name for path in screenshots.unconverted] == ["cover.jpg", "sample-00.jpg", "sample-01.jpg"]


def test_a_saved_pattern_change_reinstalls_the_scanner_for_a_legacy_document() -> None:
    """Saving a changed pattern set reaches an already-open legacy document (#281): it reinstalls
    ``image_scanner``, bound to the new effective patterns, and announces it through
    ``image_scanner_changed`` -- the seam the strip, the selector and the Markdown view already rebind
    on for a ``.tc`` -> ``.rehu`` conversion.

    **Test steps:**

    * build a model over a legacy ``.tc``-backed document and record its original scanner
    * connect to ``image_scanner_changed`` and assign a new pattern to the shared settings
    * verify a fresh scanner was installed, bound to the new patterns, and the signal fired with it
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, legacy_tc=True))
    original_scanner = model.image_scanner
    received: list[RehuDocumentImageScanner | None] = []
    model.image_scanner_changed.connect(received.append)  # type: ignore[attr-defined]

    shared_screenshot_patterns_settings().patterns = (r"^shot-(\d+)$",)

    assert model.image_scanner is not original_scanner
    assert received == [model.image_scanner]
    assert isinstance(model.image_scanner, RehuDocumentImageScanner)
    unconverted = unconverted_lister_of(model.image_scanner)
    assert isinstance(unconverted, partial)
    assert unconverted.keywords["patterns"] == shared_screenshot_patterns_settings().screenshot_name_patterns


def test_a_closed_documents_model_stops_following_the_patterns() -> None:
    """The shared settings outlive every document, so the model's subscription to them is severed when
    the model is destroyed with its dock -- a saved pattern change afterward must not fire into the
    deleted object (the ``ConnectionList`` rationale `Field.bind_external` gives, applied here).

    **Test steps:**

    * build a model over a legacy ``.tc``-backed document
    * delete the model's C++ object, as closing its dock does
    * assign a new pattern to the shared settings
    * verify nothing raised -- a slot firing into the deleted model raises ``RuntimeError``, which
      pytest-qt reports as an uncaught exception in a slot
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, FAKE / "info.tc", legacy_tc=True))
    shiboken6.delete(model)
    assert not shiboken6.isValid(model)

    shared_screenshot_patterns_settings().patterns = (r"^shot-(\d+)$",)


def test_a_saved_pattern_change_reinstalls_a_normal_documents_scanner_too(model: RehuDocumentModel) -> None:
    """A non-legacy document's scanner reads the patterns as well, so a saved change reinstalls it.

    Its un-converted lister is what consults them (#270): the numbered set is ``<stem>NN`` whatever
    the patterns say, but which loose siblings count as screenshots at all is exactly the setting.

    **Test steps:**

    * read the shared (non-legacy) fixture's original scanner
    * assign a new pattern to the shared settings
    * verify ``image_scanner`` is a fresh instance, still over the ``.rehu`` lister
    """
    original_scanner = model.image_scanner

    shared_screenshot_patterns_settings().patterns = (r"^shot-(\d+)$",)

    scanner = model.image_scanner
    assert isinstance(scanner, RehuDocumentImageScanner)
    assert scanner is not original_scanner
    assert lister_of(scanner) is scan_rehu_screenshot_files
    unconverted = unconverted_lister_of(scanner)
    assert isinstance(unconverted, partial)
    assert unconverted.keywords["patterns"] == shared_screenshot_patterns_settings().screenshot_name_patterns


def test_image_scanner_lists_rehu_screenshots_for_a_normal_document(model: RehuDocumentModel) -> None:
    """A model over a normal (non-legacy) document scans with the rehu screenshot lister.

    **Test steps:**

    * read ``image_scanner`` off the shared (non-legacy) fixture
    * verify it is a ``RehuDocumentImageScanner`` over ``scan_rehu_screenshot_files``
    """
    assert isinstance(model.image_scanner, RehuDocumentImageScanner)
    assert lister_of(model.image_scanner) is scan_rehu_screenshot_files


def test_convert_reassigns_a_fresh_rehu_scanner(mocker: MockerFixture) -> None:
    """``convert()`` reassigns ``image_scanner`` to a **new** ``RehuDocumentImageScanner`` over the rehu lister,
    never derived from whatever scanner was already there.

    **Test steps:**

    * build a model over a legacy ``.tc``-backed document and record its original scanner
    * mock the records' ``convert`` to return a fresh, unlocked document
    * call ``model.convert()``
    * verify ``image_scanner`` is now a different ``RehuDocumentImageScanner`` over ``scan_rehu_screenshot_files``
    """
    tc_document = RehuDocument({"type": "Tutorial"}, FAKE / "info.tc", legacy_tc=True)
    model = RehuDocumentModel(tc_document)
    original_scanner = model.image_scanner
    converts_to(mocker, RehuDocument({"type": "Tutorial"}, FAKE / "info.rehu"))

    model.convert(keep_backups=True)

    assert isinstance(model.image_scanner, RehuDocumentImageScanner)
    assert lister_of(model.image_scanner) is scan_rehu_screenshot_files
    assert model.image_scanner is not original_scanner


def test_a_revert_installs_a_fresh_image_scanner(mocker: MockerFixture) -> None:
    """A revert loads the file as any open does (#381) and installs the image scanner afresh: that is what has
    the strip, the curation list and the description's embedded images read the folder again, now that the form
    is no longer rebuilt to do it.

    **Test steps:**

    * build a model over a normal document, record its scanner and listen for a new one
    * have the file read back unchanged, and revert
    * verify a new scanner was installed and announced
    """
    document = RehuDocument({"type": "Tutorial"}, ON_DISK_PATH)
    model = RehuDocumentModel(document)
    original_scanner = model.image_scanner
    announced: list[object] = []
    model.image_scanner_changed.connect(announced.append)  # type: ignore[attr-defined]
    reloads_as(mocker, document)

    model.revert()

    assert model.image_scanner is not original_scanner
    assert announced == [model.image_scanner]


def test_document_exposes_the_wrapped_document(model: RehuDocumentModel, document: RehuDocument) -> None:
    """The model exposes the wrapped document by identity.

    **Test steps:**

    * read ``model.document``
    * verify it is the exact document instance the model was constructed with
    """
    assert model.document is document


def test_sources_exposes_the_document_records(model: RehuDocumentModel, document: RehuDocument) -> None:
    """The model exposes the document's ``source_records`` (the list-aware seam).

    **Test steps:**

    * read ``model.sources``
    * verify it is the document's records, top first and without the ``primary`` key
    """
    assert model.sources == document.source_records
    assert "primary" not in model.sources[0]


@mark.usefixtures("real_path_stat")
def test_a_file_with_duplicate_sources_opens_clean_and_saves_as_it_is(mocker: MockerFixture, tmp_path: Path) -> None:
    """Duplicates are never acted on automatically (#386): opening does not dirty the model, and a save
    writes both entries.

    **Test steps:**

    * write a record holding the same URL twice under ``tmp_path`` and open it
    * verify the model is clean and both entries are listed
    * save, with the atomic write mocked, and verify both entries were written
    """
    url = "https://example.com/page"
    sources = [{"title": "T", "url": url, "primary": True}, {"title": "T", "url": url}]
    path = tmp_path / "info.rehu"
    path.write_text(
        json.dumps(
            {"format_version": CURRENT_FORMAT_VERSION, "core": {"type": "tutorial", "sources": sources}, "tutorial": {}}
        ),
        encoding="utf-8",
    )
    model = RehuDocumentModel(RehuDocument.load(path))
    mocker.patch("rehuco_core.record_file_lock.RecordFileLock")
    write = mocker.patch("rehuco_core.rehu_document.atomic_write_text")

    assert model.dirty is False
    assert len(model.sources) == 2

    model.save()

    assert write.call_args.args[1].count(url) == 2


def test_assigning_sources_makes_the_top_entry_the_primary() -> None:
    """Moving a source to the top changes ``title``, and the flag follows it in the document (#386).

    **Test steps:**

    * open a document with two sources, then assign them in the other order
    * verify ``title`` is the new top's, the flag sits on that entry alone, and the model is dirty
    """
    document = RehuDocument({"type": "Tutorial", "sources": [{"title": "First", "primary": True}, {"title": "Second"}]})
    model = RehuDocumentModel(document)

    model.sources = list(reversed(model.sources))

    assert model.title == "Second"
    assert document.sources == [{"title": "Second", "primary": True}, {"title": "First"}]
    assert model.dirty is True


def test_an_empty_title_on_the_top_source_stays_the_title() -> None:
    """The model's fields are the top source's own values, even when empty (#386).

    **Test steps:**

    * open a document with one source, then assign sources whose new top has a URL and no title
    * verify ``title`` is empty rather than the lower entry's, and ``url`` is the new top's
    """
    document = RehuDocument({"type": "Tutorial", "sources": [{"url": "https://a.example", "primary": True}]})
    model = RehuDocumentModel(document)

    model.sources = [{"url": "https://b.example"}, {"title": "Lower"}]

    assert model.title == ""
    assert model.url == "https://b.example"


def test_editing_the_title_updates_the_top_source_entry() -> None:
    """A scalar edit is reflected in ``sources`` at once (#386).

    **Test steps:**

    * open a document with one titled source, then set ``title``
    * verify the top entry of ``sources`` carries the new title
    """
    document = RehuDocument({"type": "Tutorial", "sources": [{"title": "Old", "primary": True}]})
    model = RehuDocumentModel(document)

    model.title = "New"

    assert model.sources[0]["title"] == "New"


def test_path_passes_through_to_the_document() -> None:
    """The model surfaces the document's path for the dock shell's reuse-by-path.

    **Test steps:**

    * build a model over a document carrying a path
    * verify ``model.path`` matches the document's path
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, FAKE / "info.rehu"))

    assert model.path == FAKE / "info.rehu"


def test_label_is_empty_for_a_document_with_no_path() -> None:
    """A document with no path yet has an empty label.

    **Test steps:**

    * build a model over a pathless document
    * verify ``model.label`` is an empty string
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}))

    assert model.label == ""


def test_label_uses_the_parent_directory_name_for_info_rehu() -> None:
    """An ``info.rehu`` document's label is its parent directory's name, trailing-slashed.

    **Test steps:**

    * build a model over an ``info.rehu`` path
    * verify ``model.label`` is the parent directory's name plus a trailing slash
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, FAKE / "sculpting" / "info.rehu"))

    assert model.label == "sculpting/"


def test_label_uses_the_bare_filename_for_a_non_info_rehu() -> None:
    """A regular (non-``info.rehu``) document's label is its own bare filename.

    **Test steps:**

    * build a model over a non-``info.rehu`` path
    * verify ``model.label`` is that file's bare name
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, FAKE / "sculpting" / "sculpting.rehu"))

    assert model.label == "sculpting.rehu"


def test_key_label_uses_the_parent_directory_name_for_info_rehu() -> None:
    """`key_label` -- the shared rule `label` and the recents menu both use (#117) -- labels an
    ``info.rehu`` record by its parent directory's name, trailing-slashed (#414).

    **Test steps:**

    * call ``key_label`` on a key to an ``info.rehu``
    * verify it returns the parent directory's name plus a trailing slash
    """
    assert key_label(ResourceKey(FAKE / "sculpting" / "info.rehu")) == "sculpting/"


def test_key_label_uses_the_bare_filename_for_a_non_info_rehu() -> None:
    """`key_label` labels a non-``info.rehu`` record by its own bare filename (#414).

    **Test steps:**

    * call ``key_label`` on a key to a non-``info.rehu`` record
    * verify it returns that file's bare name
    """
    assert key_label(ResourceKey(FAKE / "sculpting" / "sculpting.rehu")) == "sculpting.rehu"


def test_key_label_names_the_directory_for_a_legacy_info_tc() -> None:
    """`key_label` labels an ``info.tc`` by its folder too -- tc4 wrote one per resource directory (#250).

    Keying on ``info.rehu`` alone gave a catalog opened before conversion a tab strip reading ``info.tc``
    all the way across, with nothing to tell five documents apart -- which is the failure the label rule
    exists to prevent. A named ``foo.tc`` keeps its filename, the way ``foo.rehu`` does.

    **Test steps:**

    * call ``key_label`` on an ``info.tc`` key and on a named ``.tc``
    * verify the first names its folder and the second its own file
    """
    assert key_label(ResourceKey(FAKE / "sculpting" / "info.tc")) == "sculpting/"
    assert key_label(ResourceKey(FAKE / "sculpting" / "sculpting.tc")) == "sculpting.tc"


def test_bind_resolves_the_current_value_and_a_stable_changed_signal(model: RehuDocumentModel) -> None:
    """bind() resolves a field token into its current value and a stable (not fresh-per-call) signal.

    **Test steps:**

    * bind the same `title` field token twice
    * verify both bindings' values match `model.title` and their `changed` signal is the same object
    """
    first = model.bind(Field[str]("title"))
    second = model.bind(Field[str]("title"))

    assert first.value == model.title
    assert second.value == model.title
    assert first.changed is second.changed


def test_bind_set_value_writes_through_and_dirties(model: RehuDocumentModel, document: RehuDocument) -> None:
    """The binding's `set_value` writes through to the model (and so the document) and marks dirty.

    **Test steps:**

    * bind a `title` field token, then call the binding's `set_value` with a new value
    * verify `model.title` and the document both reflect it, and the model is dirty
    """
    binding = model.bind(Field[str]("title"))

    binding.set_value("New Title")

    assert model.title == "New Title"
    assert document.title == "New Title"
    assert model.dirty is True


def test_model_seeds_type_field_defaults_when_block_is_absent(model: RehuDocumentModel) -> None:
    """A document with no plugin block seeds the type-field-backed fields to their defaults, without dirtying.

    **Test steps:**

    * construct a model over a document with no ``tutorial`` block
    * verify ``complete`` defaults true, the other flags false, rating/current_count ``None``
      (absent, not a coerced zero -- [[field-schema#deferred-items]]), level empty, and it is clean
    """
    assert model.complete is True
    assert model.online is False
    assert model.favorite is False
    assert model.rating is None
    assert model.current_count is None
    assert model.level == []
    assert model.dirty is False


def test_model_seeds_type_field_values_from_the_document() -> None:
    """The type-field-backed fields seed from the document's ``type``-keyed plugin block.

    **Test steps:**

    * construct a model over a document whose ``tutorial`` block carries flags and a rating
    * verify each field mirrors the stored value, and the model is clean
    """
    document = RehuDocument({"type": "Tutorial", "tutorial": {"complete": False, "online": True, "rating": -2}})
    model = RehuDocumentModel(document)

    assert model.complete is False
    assert model.online is True
    assert model.rating == -2
    assert model.dirty is False


def test_model_coerces_malformed_type_field_values_to_defaults() -> None:
    """Malformed type-field values fall back to ``None`` -- absent and malformed both display as
    unset ([[field-schema#deferred-items]]) -- rather than crashing ([[data-model#write-integrity]]).

    **Test steps:**

    * construct a model over a document whose block holds a non-int rating and a null current_count
    * verify both coerce to ``None``
    """
    document = RehuDocument({"type": "ReferenceImages", "reference_images": {"rating": "junk", "current_count": None}})
    model = RehuDocumentModel(document)

    assert model.rating is None
    assert model.current_count is None


def test_setting_a_type_field_flag_writes_through_and_dirties(model: RehuDocumentModel, document: RehuDocument) -> None:
    """Setting a type-field-backed flag writes through to the document's plugin block and marks dirty.

    **Test steps:**

    * set ``model.complete`` false
    * verify the document's ``tutorial`` block now holds it, and the model is dirty
    """
    model.complete = False

    assert document.active_field("complete") is False
    assert model.dirty is True


def test_setting_rating_writes_through_to_the_type_fields(model: RehuDocumentModel, document: RehuDocument) -> None:
    """Setting the rating writes through to the document's plugin block -- into the ``users`` map,
    since ``rating`` is per-user ([[field-schema#per-user-shared]], #99), never inline.

    **Test steps:**

    * set ``model.rating`` to a negative value
    * verify the document's ``tutorial`` block holds it under this user, and not inline
    """
    model.rating = -4

    assert document.active_user_field("rating") == -4
    assert document.active_field("rating") is None


def test_setting_rating_to_none_removes_the_key_not_writes_null(
    model: RehuDocumentModel, document: RehuDocument
) -> None:
    """Setting ``rating`` to ``None`` **removes** the key from the ``users`` map rather than writing a
    JSON ``null`` -- the generic ``set_active_user_field`` this type-field write path uses has no
    such rule of its own, unlike `RehuDocument`'s own typed scalar properties
    ([[field-schema#deferred-items]]).

    **Test steps:**

    * set ``model.rating``, then set it back to ``None``
    * verify the per-user submap no longer holds the ``rating`` key at all
    """
    model.rating = -4

    model.rating = None

    assert document.active_user_field("rating") is None
    assert "rating" not in document.data["tutorial"]["users"][document.username]


def test_setting_current_count_round_trips_a_zero_and_clears_to_an_absent_key() -> None:
    """``current_count`` writes a genuine ``0`` through as ``0``, and clearing it **removes** the key
    rather than writing a JSON ``null`` ([[field-schema#deferred-items]], #196).

    The distinction the field exists to keep: an archive scanned and found to hold no content images is
    a stored ``0``, while one never scanned carries no key at all -- so the two are not told apart by a
    falsy read, and the editor's clear must land on the second rather than collapsing into the first.
    Inline in the block, not under ``users``: the count is a property of the resource, not of a reader
    ([[field-schema#per-user-shared]]).

    **Test steps:**

    * over a ReferenceImages document, set ``current_count`` to ``0``
    * verify the block stores the zero inline
    * clear it to ``None`` and verify the key is gone from the block
    """
    document = RehuDocument({"type": "ReferenceImages"})
    model = RehuDocumentModel(document)

    model.current_count = 0

    assert document.active_field("current_count") == 0
    assert document.active_user_field("current_count") is None

    model.current_count = None

    assert "current_count" not in document.active_block


def test_model_seeds_the_advertised_count_as_the_text_it_is() -> None:
    """``advertised_count`` seeds from the block as the string it is stored as -- an open-ended ``500+``
    reaches the editor intact rather than as a number ([[field-schema#field-types]], #198).

    **Test steps:**

    * construct a model over a ReferenceImages document claiming ``500+``
    * verify the model reads exactly that, and is clean
    """
    document = RehuDocument({"type": "ReferenceImages", "reference_images": {"advertised_count": "500+"}})
    model = RehuDocumentModel(document)

    assert model.advertised_count == "500+"
    assert model.dirty is False


def test_model_coerces_a_non_string_advertised_count_to_none() -> None:
    """A claim stored as anything but text reads as unset, the same absent-or-malformed treatment the
    optional integers get ([[field-schema#deferred-items]], [[data-model#write-integrity]]).

    **Test steps:**

    * construct a model over a block whose ``advertised_count`` is a number, and one where it is absent
    * verify both read ``None``
    """
    malformed = RehuDocumentModel(
        RehuDocument({"type": "ReferenceImages", "reference_images": {"advertised_count": 500}})
    )
    absent = RehuDocumentModel(RehuDocument({"type": "ReferenceImages"}))

    assert malformed.advertised_count is None
    assert absent.advertised_count is None


def test_setting_the_advertised_count_writes_through_and_clears_to_an_absent_key() -> None:
    """A claim writes through inline to the block, and clearing it **removes** the key rather than
    storing an empty string ([[field-schema#deferred-items]], #198).

    Inline, not under ``users``: what a pack claims about itself is a property of the resource, not of
    whoever read the listing ([[field-schema#per-user-shared]]).

    **Test steps:**

    * over a ReferenceImages document, set ``advertised_count`` to ``500+``
    * verify the block stores the text inline and the model went dirty
    * clear it to ``None`` and verify the key is gone from the block
    """
    document = RehuDocument({"type": "ReferenceImages"})
    model = RehuDocumentModel(document)

    model.advertised_count = "500+"

    assert document.active_field("advertised_count") == "500+"
    assert document.active_user_field("advertised_count") is None
    assert model.dirty is True

    model.advertised_count = None

    assert "advertised_count" not in document.active_block


def test_model_seeds_per_user_fields_from_the_users_map(document: RehuDocument) -> None:
    """The per-user fields seed from the active block's ``users`` map, not from inline block keys
    ([[field-schema#per-user-shared]], #99).

    **Test steps:**

    * file every per-user field under the document's user via ``set_active_user_field``
    * construct a model and verify each field mirrors the stored value, with the model clean
    """
    document.set_active_user_field("viewed", True)
    document.set_active_user_field("todo", True)
    document.set_active_user_field("keep", True)
    document.set_active_user_field("favorite", True)
    document.set_active_user_field("rating", 3)

    model = RehuDocumentModel(document)

    assert model.viewed is True
    assert model.todo is True
    assert model.keep is True
    assert model.favorite is True
    assert model.rating == 3
    assert model.dirty is False


@mark.parametrize("name", ["viewed", "todo", "keep", "favorite"])
def test_setting_a_per_user_flag_writes_through_to_the_users_map(
    model: RehuDocumentModel, document: RehuDocument, name: str
) -> None:
    """Setting a per-user flag files it in the block's ``users`` map, never inline
    ([[field-schema#per-user-shared]], #99), and marks the model dirty.

    **Test steps:**

    * set the flag on the model
    * verify the document holds it through the per-user accessor and not the shared one
    """
    setattr(model, name, True)

    assert document.active_user_field(name) is True
    assert document.active_field(name) is None
    assert model.dirty is True


def test_per_user_state_files_under_the_documents_own_username() -> None:
    """A per-user write lands under the username the document was **constructed** with -- the
    configured identity at open time ([[field-schema#per-user-shared]], #99).

    **Test steps:**

    * build a model over a document opened as ``alice``
    * set ``favorite`` and verify it sits at ``tutorial.users.alice``, and reads back per-user
    """
    document = RehuDocument({"type": "Tutorial"}, username="alice")
    model = RehuDocumentModel(document)

    model.favorite = True

    assert document.data["tutorial"]["users"]["alice"]["favorite"] is True
    assert document.active_user_field("favorite") is True


def test_model_seeds_duration_fields_none_when_block_is_absent(model: RehuDocumentModel) -> None:
    """The ``*_duration`` fields seed ``None`` (not a coerced zero) when the document has no plugin
    block for them ([[field-schema#deferred-items]]).

    **Test steps:**

    * read the three duration fields off the shared fixture, which has no ``tutorial`` block
    * verify all three are ``None``
    """
    assert model.original_duration is None
    assert model.current_duration is None
    assert model.advertised_duration is None


def test_model_seeds_duration_fields_from_the_document() -> None:
    """The ``*_duration`` fields seed from the document's ``type``-keyed plugin block.

    **Test steps:**

    * construct a model over a document whose ``tutorial`` block carries all three duration fields
    * verify each field mirrors the stored value
    """
    document = RehuDocument(
        {
            "type": "Tutorial",
            "tutorial": {"original_duration": 8100, "current_duration": 4050, "advertised_duration": 7800},
        }
    )
    model = RehuDocumentModel(document)

    assert model.original_duration == 8100
    assert model.current_duration == 4050
    assert model.advertised_duration == 7800


def test_setting_duration_fields_writes_through_to_the_type_fields(
    model: RehuDocumentModel, document: RehuDocument
) -> None:
    """Setting a ``*_duration`` field writes through to the document's plugin block.

    **Test steps:**

    * set ``model.original_duration``
    * verify the document's ``tutorial`` block holds it
    """
    model.original_duration = 8100

    assert document.active_field("original_duration") == 8100


def test_setting_a_duration_field_to_none_removes_the_key_not_writes_null(
    model: RehuDocumentModel, document: RehuDocument
) -> None:
    """Setting ``original_duration`` to ``None`` **removes** the key from the active block rather than
    writing a JSON ``null`` -- the generic ``set_active_field`` this (shared, not per-user) type-field
    write path uses has no such rule of its own, unlike `RehuDocument`'s own typed scalar properties
    ([[field-schema#deferred-items]]).

    **Test steps:**

    * set ``model.original_duration``, then set it back to ``None``
    * verify the active block no longer holds the key at all
    """
    model.original_duration = 8100

    model.original_duration = None

    assert document.active_field("original_duration") is None
    assert "original_duration" not in document.active_block


def test_model_seeds_level_from_the_document() -> None:
    """``level`` seeds from the document's ``type``-keyed plugin block as a list.

    **Test steps:**

    * construct a model over a document whose ``tutorial`` block carries a multi-valued ``level``
    * verify the model mirrors it
    """
    document = RehuDocument({"type": "Tutorial", "tutorial": {"level": ["beginner", "intermediate"]}})
    model = RehuDocumentModel(document)

    assert model.level == ["beginner", "intermediate"]


def test_model_coerces_malformed_level_to_the_default() -> None:
    """A non-list or mixed-type ``level`` coerces to the default, dropping only the bad items
    ([[data-model#write-integrity]]).

    **Test steps:**

    * construct a model whose ``tutorial`` block holds a non-list ``level``
    * verify it coerces to empty rather than crashing
    * construct another model whose ``level`` list mixes strings with a non-string item
    * verify only the string items survive
    """
    non_list_document = RehuDocument({"type": "Tutorial", "tutorial": {"level": "beginner"}})
    assert not RehuDocumentModel(non_list_document).level

    mixed_document = RehuDocument({"type": "Tutorial", "tutorial": {"level": ["beginner", 3]}})
    assert RehuDocumentModel(mixed_document).level == ["beginner"]


def test_setting_level_writes_through_to_the_type_fields(model: RehuDocumentModel, document: RehuDocument) -> None:
    """Setting ``level`` writes through to the document's plugin block and marks dirty.

    **Test steps:**

    * set ``model.level`` to two values
    * verify the document's ``tutorial`` block holds them, and the model is dirty
    """
    model.level = ["advanced", "any"]

    assert document.active_field("level") == ["advanced", "any"]
    assert model.dirty is True


def test_create_new_without_a_path_is_clean() -> None:
    """``create_new`` with no path starts an empty, pathless, un-dirty model.

    **Test steps:**

    * call ``RehuDocumentModel.create_new()`` with no arguments
    * verify the document has no path and the model is not dirty
    """
    model = RehuDocumentModel.create_new()

    assert model.document.path is None
    assert model.dirty is False


def test_create_new_with_a_path_is_dirty_and_bound() -> None:
    """``create_new`` with a path binds the document to it and starts the model dirty.

    Nothing is written to disk by this call -- the document only gains a default save target
    (:meth:`RehuDocument.save`'s destination); dirty signals there are unsaved changes to prompt
    for (#43's directory-open-with-no-`info.rehu` flow).

    **Test steps:**

    * call ``RehuDocumentModel.create_new(path)``
    * verify the document's path matches, the model is dirty, and it is **not** locked (an empty
      dirty-editable document about to be written -- strictly distinct from a load failure's
      empty-locked stub bound to the same kind of path, [[data-model#write-integrity]])
    """
    path = FAKE / "sculpting" / "info.rehu"

    model = RehuDocumentModel.create_new(path)

    assert model.document.path == path
    assert model.dirty is True
    assert model.locked is False
    assert not model.lock_reasons


def test_create_new_starts_not_saved_on_disk() -> None:
    """``create_new`` starts **not** :attr:`~RehuDocumentModel.saved_on_disk` -- with or without a path,
    the document has never been persisted, so there is nothing on disk to revert to (#147).

    **Test steps:**

    * call ``RehuDocumentModel.create_new`` with a path and without one
    * verify both report ``saved_on_disk`` False
    """
    assert RehuDocumentModel.create_new(FAKE / "sculpting" / "info.rehu").saved_on_disk is False
    assert RehuDocumentModel.create_new().saved_on_disk is False


def test_a_loaded_document_is_saved_on_disk(document: RehuDocument) -> None:
    """A document wrapped straight from a `RehuDocument` (a load, not ``create_new``) is
    ``saved_on_disk`` -- it stands for a file on disk, so its revert is the fix-retry loop (#147).

    **Test steps:**

    * wrap an existing ``RehuDocument`` in a model
    * verify it reports ``saved_on_disk`` True
    """
    assert RehuDocumentModel(document).saved_on_disk is True


@mark.usefixtures("real_path_stat")
def test_saving_marks_saved_on_disk(tmp_path: Path) -> None:
    """The first :meth:`~RehuDocumentModel.save` marks the model ``saved_on_disk`` -- the file now
    exists on disk, so Revert has something to revert to (#147).

    **Test steps:**

    * build a not-yet-saved model bound to a path under ``tmp_path``
    * call ``model.save()``
    * verify ``saved_on_disk`` flips to True
    """
    model = RehuDocumentModel.create_new(tmp_path / "info.rehu")
    assert model.saved_on_disk is False

    model.save()

    assert model.saved_on_disk is True


@mark.usefixtures("real_path_stat")
def test_a_save_announces_nothing(mocker: MockerFixture, tmp_path: Path) -> None:
    """A save -- the first one of a new document included -- says nothing itself: the folder's file notifier reports
    the write to every listing of the folder and the catalog (#511).

    **Test steps:**

    * build a not-yet-saved model under ``tmp_path``, and save it
    * verify the file is there and nothing was published on any change feed
    """
    path = tmp_path / "info.rehu"
    model = RehuDocumentModel.create_new(path)
    published = publications(mocker)

    model.save()

    assert path.is_file()
    published.assert_not_called()


@mark.usefixtures("real_path_stat")
def test_the_first_save_takes_the_checksums_the_new_record_covers(mocker: MockerFixture, tmp_path: Path) -> None:
    """A new record's first save moves its files' entries out of the enclosing record at once (#467); the two
    checksum files it rewrote reach the views through their folders' file notifiers, so nothing is announced (#511).

    **Test steps:**

    * build a not-yet-saved ``foo.rehu`` model under ``tmp_path`` through a coordinator, with the move mocked to
      report one
    * save it
    * verify the move was asked for that record, through that coordinator, and nothing was published
    """
    path = tmp_path / "foo.rehu"
    coordinator = RenameCoordinator()
    model = RehuDocumentModel.create_new(path, rename_coordinator=coordinator)
    source = tmp_path / "info.checksum"
    take = mocker.patch(
        "rehuco_core.save_record_job.take_enclosing_claims",
        return_value=TakenClaims(source, {"foo.zip": CoveringRecord(path, "foo.zip")}, pruned=True),
    )
    published = publications(mocker)

    model.save()

    take.assert_called_once()
    assert take.call_args.args == (path,)
    assert take.call_args.kwargs["coordinator"] is coordinator
    published.assert_not_called()


@mark.usefixtures("real_path_stat")
def test_only_the_first_save_takes_checksums(mocker: MockerFixture, tmp_path: Path) -> None:
    """A record already on disk took what it covers when it was created; a later save moves nothing (#467).

    **Test steps:**

    * build a not-yet-saved model under ``tmp_path``, with the move mocked to find nothing, and save it twice
    * verify the move was asked for once
    """
    path = tmp_path / "foo.rehu"
    model = RehuDocumentModel.create_new(path)
    take = mocker.patch("rehuco_core.save_record_job.take_enclosing_claims", return_value=None)

    model.save()
    model.save()

    take.assert_called_once()


@mark.usefixtures("real_path_stat")
def test_a_convert_announces_nothing(mocker: MockerFixture, tmp_path: Path) -> None:
    """A conversion writes a ``.rehu`` and retires the ``.tc`` without saying so: the folder's file notifier reports
    both (#511).

    **Test steps:**

    * write a legacy ``.tc`` under ``tmp_path`` and build a model over it
    * convert it
    * verify the model stands for the new record and nothing was published on any change feed
    """
    tc_path = tmp_path / "info.tc"
    tc_path.write_text("type: Tutorial\n", encoding="utf-8")
    model = RehuDocumentModel(load_tc(tc_path))
    published = publications(mocker)

    model.convert(keep_backups=True, deleter=mocker.Mock())

    assert model.path == tmp_path / "info.rehu"
    published.assert_not_called()


def test_a_relocation_moving_the_record_re_points_the_document_once() -> None:
    """A rename that moved this record is adopted, unsaved edits and all, and hearing it twice moves nothing
    more (#376).

    **Test steps:**

    * edit a model, then relocate it by a rename of its folder, twice
    * verify the key, path, location and document moved once, the second call reported no change, and the edit
      is still unsaved
    """
    path = FAKE / "sculpting" / "info.rehu"
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, path))
    model.title = "Edited"
    renamed = path.parent.with_name("modeling")
    relocation = KeyRelocation.from_local(Relocation(((path.parent, renamed),)))
    paths: list[object] = []
    model.path_changed.connect(paths.append)  # type: ignore[attr-defined]

    assert model.relocate(relocation) is True
    assert model.relocate(relocation) is False

    assert model.key == ResourceKey(renamed / "info.rehu")
    assert paths == [renamed / "info.rehu"]
    assert model.location == (renamed / "info.rehu").as_posix()
    assert model.document.path == renamed / "info.rehu"
    assert model.dirty
    assert model.title == "Edited"


def test_a_relocation_elsewhere_leaves_the_document_alone(model: RehuDocumentModel) -> None:
    """A rename that did not move this record is nothing to it, and a document with no path has nothing to
    move.

    **Test steps:**

    * relocate a located document by an unrelated rename, and the path-less fixture by any rename
    * verify neither moved
    """
    path = FAKE / "sculpting" / "info.rehu"
    located = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, path))

    assert located.relocate(KeyRelocation.from_local(Relocation(((FAKE / "other", FAKE / "else"),)))) is False
    assert located.path == path
    assert model.relocate(KeyRelocation.from_local(Relocation(((FAKE, FAKE.with_name("else")),)))) is False


def test_a_document_with_no_location_follows_no_relocation(model: RehuDocumentModel) -> None:
    """A document with no file yet has nothing a rename could move (#414).

    **Test steps:**

    * relocate the path-less fixture by a rename of a folder
    * verify it did not move and still has no key
    """
    assert model.relocate(KeyRelocation.from_local(Relocation(((FAKE, FAKE.with_name("else")),)))) is False
    assert model.key is None


def test_the_key_follows_the_path_and_is_set_first() -> None:
    """A document is keyed by its file on this machine, none when it has none, and a `path_changed` listener
    already reads the new key -- the registry re-keys on it (#414).

    **Test steps:**

    * build a path-less model and a located one, and verify their keys
    * listen to ``path_changed`` reading the key, and relocate the located one
    * verify the listener read the new key
    """
    assert RehuDocumentModel(RehuDocument({"type": "Tutorial"})).key is None
    path = FAKE / "sculpting" / "info.rehu"
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, path))
    assert model.key == ResourceKey(path)
    renamed = path.parent.with_name("modeling")
    keys_seen: list[object] = []
    model.path_changed.connect(lambda _path: keys_seen.append(model.key))  # type: ignore[attr-defined]

    model.relocate(KeyRelocation.from_local(Relocation(((path.parent, renamed),))))

    assert keys_seen == [ResourceKey(renamed / "info.rehu")]


def test_forgetting_the_folder_listing_drops_what_the_scanner_remembers(
    mocker: MockerFixture, model: RehuDocumentModel
) -> None:
    """The screenshot organizer, having just rewritten the folder, has the scanner forget it so the curation editor's
    next ask reads it again; nobody else is told -- the folder's file notifier reports the writes (#511).

    **Test steps:**

    * spy on the installed scanner's ``forget``, and on every change feed
    * forget the folder listing
    * verify the scanner forgot once, stayed installed, and nothing was published
    """
    scanner = model.image_scanner
    assert isinstance(scanner, RehuDocumentImageScanner)
    forget = mocker.spy(scanner, "forget")
    published = publications(mocker)

    model.forget_folder_listing()

    forget.assert_called_once_with()
    assert model.image_scanner is scanner
    published.assert_not_called()


def test_create_new_files_per_user_state_under_the_given_username() -> None:
    """``create_new`` hands its ``username`` to the fresh document, so the new document's per-user
    writes are filed under the configured identity ([[field-schema#per-user-shared]], #99).

    **Test steps:**

    * call ``RehuDocumentModel.create_new`` with a username
    * verify the wrapped document carries it (its per-user accessors key the ``users`` map by it)
    """
    model = RehuDocumentModel.create_new(FAKE / "sculpting" / "info.rehu", username="alice")

    assert model.document.username == "alice"


def test_create_new_mints_a_fresh_id() -> None:
    """``create_new`` gives the fresh document its own ``id`` ([[data-model#stable-identity]]) --
    minted at creation, not only at `.tc` import.

    **Test steps:**

    * call ``RehuDocumentModel.create_new`` twice
    * verify each document carries a non-empty ``id``, and the two differ
    """
    first = RehuDocumentModel.create_new()
    second = RehuDocumentModel.create_new()

    assert first.document.id != ""
    assert second.document.id != ""
    assert first.document.id != second.document.id


def test_create_pending_is_empty_clean_and_bound_without_an_identity() -> None:
    """``create_pending`` builds a session-restore placeholder (#66): bound to its path but wrapping a
    completely empty document -- in particular **no** freshly minted ``id``, which would fabricate an
    identity for a resource that already has one on disk ([[data-model#stable-identity]]) -- and,
    unlike ``create_new``, not dirty: nothing here is a document about to be written.

    **Test steps:**

    * call ``RehuDocumentModel.create_pending`` for a path
    * verify pending, path-bound, empty data, clean, and unlocked
    """
    path = FAKE / "sculpting" / "info.rehu"

    model = RehuDocumentModel.create_pending(path)

    assert model.pending is True
    assert model.path == path
    assert model.document.id == ""
    # nothing but the migrator's own format stamp -- no core block, no sources, no plugin blocks
    assert set(model.document.data) <= {"format_version"}
    assert model.dirty is False
    assert model.locked is False


def test_load_pending_reads_the_file_and_clears_pending(mocker: MockerFixture) -> None:
    """``load_pending`` performs the deferred read (#66): the placeholder reseeds from what is on
    disk, ``pending`` clears, and the flag is already down by the time the reload's own signals reach
    the consumers that were holding their I/O back on it.

    **Test steps:**

    * build a pending placeholder over a mocked file, recording ``pending`` as ``reloaded`` fires
    * call ``load_pending`` and verify the fields seeded, pending cleared, and the signal saw it down
    """
    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}),
    )
    model = RehuDocumentModel.create_pending(FAKE / "sculpting" / "info.rehu")
    pending_at_reload: list[bool] = []
    model.reloaded.connect(lambda: pending_at_reload.append(model.pending))

    model.load_pending()

    assert model.pending is False
    assert model.title == "Foo"
    assert pending_at_reload == [False]


def test_load_pending_is_a_no_op_once_loaded(mocker: MockerFixture) -> None:
    """A second ``load_pending`` -- a stale trigger after the first already ran -- reloads nothing, so
    it can never revert a document out from under live edits (#66).

    **Test steps:**

    * load a pending placeholder, then edit it dirty
    * call ``load_pending`` again and verify nothing was re-read and the edit survived
    """
    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}),
    )
    model = RehuDocumentModel.create_pending(FAKE / "sculpting" / "info.rehu")
    model.load_pending()
    model.title = "Edited"
    reload = mocker.patch.object(model.document, "reload")

    model.load_pending()

    assert reload.call_count == 0
    assert model.title == "Edited"
    assert model.dirty is True


def test_unknown_field_names_lists_unrecognized_block_keys_sorted(document: RehuDocument) -> None:
    """``unknown_field_names`` returns the live block's unrecognized keys, sorted, excluding known ones.

    **Test steps:**

    * seed the block with a known field plus two unknown keys
    * verify only the unknown keys come back, in sorted order
    """
    document.set_active_field("rating", 5)
    document.set_active_field("zeta", 1)
    document.set_active_field("alpha", 2)
    model = RehuDocumentModel(document)

    assert model.unknown_field_names() == ["alpha", "zeta"]


def test_unknown_field_names_excludes_the_collections_record_list(document: RehuDocument) -> None:
    """``collections`` is a field the Tutorial plugin **declares**, so it never reaches the newer-version
    fallback (#189).

    A settled v1 field rehuco's own importer writes -- flagged as *"comes from a newer version"* for as
    long as the model recognized only bools, ints and string lists.

    **Test steps:**

    * seed the block with a ``collections`` record list beside one genuinely unknown key
    * verify only the unknown key is reported
    """
    document.set_active_field("collections", [{"title": "Series", "index": 2}])
    document.set_active_field("mystery", 1)
    model = RehuDocumentModel(document)

    assert model.unknown_field_names() == ["mystery"]


def test_unknown_field_names_recognizes_by_the_active_types_declaration(document: RehuDocument) -> None:
    """What counts as *known* is the **active type's** declaration, not one flat list spanning every type
    ([[field-schema#resource-types]], #195).

    This is what keeps the per-type field composition from swallowing a value: a field the active type
    doesn't declare renders on no editor row, so the fallback has to report it or it would sit in the
    file with nowhere to see or drop it. The same key therefore reads as known under one type and
    unknown under another.

    **Test steps:**

    * seed a Tutorial block with a ``level`` (its own) and an ``current_count`` (ReferenceImages')
    * verify only the undeclared one is reported
    * switch the type to ``reference_images`` and verify the verdicts swap
    """
    document.set_active_field("level", ["any"])
    document.set_active_field("current_count", 12)
    model = RehuDocumentModel(document)

    assert model.unknown_field_names() == ["current_count"]

    model.resource_type = "reference_images"
    model.document.set_active_field("level", ["any"])
    model.document.set_active_field("current_count", 12)

    assert model.unknown_field_names() == ["level"]


def test_model_seeds_the_record_lists(document: RehuDocument) -> None:
    """Both record lists seed from the document **as stored** -- the records, not the sorted projection
    the viewer shows ([[field-schema#sources]], #235).

    **Test steps:**

    * seed the block with two collections and the current identity's own learning path
    * verify each reads back as the stored records, in stored order and keyed by scope
    """
    document.set_active_field("collections", [{"title": "Second", "index": 2}, {"title": "First", "index": 1}])
    document.set_active_user_field("learning_paths", [{"title": "My Order", "index": 7, "ref": 1}])
    model = RehuDocumentModel(document)

    assert model.collections == [{"title": "Second", "index": 2}, {"title": "First", "index": 1}]
    assert model.learning_paths == {"admin": [{"title": "My Order", "index": 7, "ref": 1}]}


def test_model_learning_paths_carry_every_identitys_records(document: RehuDocument) -> None:
    """The model holds every scope's records, including another identity's private paths -- *what is in
    this file* is what the editor acts on, and resolving *what am I in* is the viewer's own step
    ([[field-schema#learning-path-ownership]], #235).

    **Test steps:**

    * file a private path under another identity, a published one, and a subscription to it
    * verify all three scopes are in the model's value, and that resolving it for ``admin`` shows the
      published path and not the private one
    """
    document.set_active_field(
        "users",
        {
            "admin": {"learning_paths": [{"ref": 1}]},
            "public": {"learning_paths": [{"title": "Shared", "index": 3, "ref": 1}]},
            "foo": {"learning_paths": [{"title": "Private", "index": 1, "ref": 2}]},
        },
    )
    model = RehuDocumentModel(document)

    assert set(model.learning_paths) == {"admin", "public", "foo"}
    assert visible_learning_paths(model.learning_paths, username="admin") == [LearningPathEntry(3, "Shared")]


def test_model_reseeds_the_record_lists_on_revert(mocker: MockerFixture, on_disk: RehuDocument) -> None:
    """A revert re-reads both record lists from disk, like every other seeded field.

    **Test steps:**

    * construct a model over a document with no record lists
    * have the file read back with a collection membership, and revert
    * verify the list follows
    """
    model = RehuDocumentModel(on_disk)
    assert model.collections == []

    def fake_reload() -> None:
        on_disk.set_active_field("collections", [{"title": "Series", "index": 2}])

    reloads_as(mocker, on_disk, fake_reload)

    model.revert()

    assert model.collections == [{"title": "Series", "index": 2}]


def test_unknown_field_names_excludes_the_users_map(document: RehuDocument) -> None:
    """The block's ``users`` map is per-user storage structure (#98), not an unknown resource field --
    excluded the same way the block's own ``format_version`` stamp is (#99).

    **Test steps:**

    * file a per-user field (materializing the block's ``users`` map) beside one unknown key
    * verify only the genuinely-unknown key is reported
    """
    document.set_active_user_field("rating", 5)
    document.set_active_field("mystery", 1)
    model = RehuDocumentModel(document)

    assert model.unknown_field_names() == ["mystery"]


def test_inactive_block_keys_lists_every_block_the_type_does_not_name(document: RehuDocument) -> None:
    """``inactive_block_keys`` reports the blocks this file is merely custodian of
    ([[plugins#plugin-blocks]]).

    Installed-ness is irrelevant: ``reference_images`` has a plugin here and ``daz3d`` does not, yet
    both are inactive purely because the document's ``type`` names neither.

    **Test steps:**

    * add a ``reference_images`` and then a ``daz3d`` block beside the tutorial document's own
    * verify both come back **sorted alphabetically** (not in insertion order), and the active block is
      not among them
    """
    document.data["reference_images"] = {"current_count": 12}
    document.data["daz3d"] = {"sku": "12345"}
    document.set_active_field("rating", 5)
    model = RehuDocumentModel(document)

    assert model.inactive_block_keys() == ["daz3d", "reference_images"]


def test_bind_resolves_an_inactive_block_to_its_verbatim_contents(document: RehuDocument) -> None:
    """``bind`` resolves a whole inactive block, not just a field inside the active one
    ([[plugins#plugin-blocks]]).

    An inactive block is a *top-level* key while an unknown field is a key *inside* the active block, so
    without this the block would bind to an absent field and read as ``None``.

    **Test steps:**

    * add an inactive block and bind a field named after it
    * verify the binding carries the block's contents verbatim
    """
    document.data["reference_images"] = {"current_count": 12}
    model = RehuDocumentModel(document)

    binding = model.bind(Field("reference_images"))

    assert binding.value == {"current_count": 12}
    assert binding.changed is model.unknown_fields_changed


def test_an_inactive_blocks_binding_refuses_to_write(caplog: pytest.LogCaptureFixture, document: RehuDocument) -> None:
    """An inactive block is carried, never edited -- its setter refuses rather than writing
    ([[plugins#plugin-blocks]]).

    Whatever affordance it eventually gets is #84's, and the drop-on-abandon rule behind it is #82's
    ([[plugins#fallback-editor]]).

    **Test steps:**

    * bind an inactive block and call its setter
    * verify the block is untouched, the model is still clean, and the refusal was logged
    """
    document.data["reference_images"] = {"current_count": 12}
    model = RehuDocumentModel(document)
    binding = model.bind(Field("reference_images"))

    with caplog.at_level(logging.ERROR):
        binding.set_value({"current_count": 99})

    assert document.data["reference_images"] == {"current_count": 12}
    assert model.dirty is False
    assert "Refusing to edit inactive block" in caplog.text


def test_bind_resolves_an_unknown_field_to_its_verbatim_value(document: RehuDocument) -> None:
    """``bind`` resolves an unknown key to its stored value and the block-change signal.

    **Test steps:**

    * seed an unknown key and bind a field named after it
    * verify the binding carries the verbatim value
    """
    document.set_active_field("mystery", [1, 2, 3])
    model = RehuDocumentModel(document)
    field = Field("mystery")

    binding = model.bind(field)

    assert binding.value == [1, 2, 3]
    assert binding.changed is model.unknown_fields_changed


def test_bind_never_gives_an_unknown_field_a_property_binding(document: RehuDocument) -> None:
    """An `UnknownField` binds the block verbatim even when its name collides with a declared property
    (#195).

    Possible since recognition went per-type: a tutorial block's stray ``current_count`` is unknown
    *here* while still being a `SimpleProperty` of the model. The property read is coerced (a malformed
    value becomes the field's default), so binding it would show a value the file never carried -- the
    fallback's whole contract is verbatim ([[plugins#fallback-editor]]) -- and its notify signal would
    leave the row deaf to ``unknown_fields_changed``.

    **Test steps:**

    * seed the tutorial block with a malformed stray ``current_count`` the property would coerce away
    * bind an `UnknownField` named after it
    * verify the binding carries the raw value and the block-change signal, not the property's pair
    """
    document.set_active_field("current_count", "raw-junk")
    model = RehuDocumentModel(document)
    tab = FieldsTab("T", ":/icons/document_viewer_main.svg")

    binding = model.bind(UnknownField("current_count", viewer_tab=tab, editor_tab=tab))

    assert binding.value == "raw-junk"
    assert binding.changed is model.unknown_fields_changed
    assert model.current_count is None  # the property's own coerced read, untouched by the fallback


def test_remove_unknown_field_drops_the_key_and_dirties(document: RehuDocument) -> None:
    """``remove_unknown_field`` deletes the key, emits its signal, and marks the model dirty.

    **Test steps:**

    * seed an unknown key and record ``unknown_fields_changed`` emissions
    * remove it and verify the key is gone, the signal fired, and the model is dirty
    """
    document.set_active_field("mystery", 42)
    model = RehuDocumentModel(document)
    fired: list[None] = []
    model.unknown_fields_changed.connect(lambda: fired.append(None))

    model.remove_unknown_field("mystery")

    assert "mystery" not in document.active_block
    assert fired == [None]
    assert model.dirty is True


def test_drop_inactive_block_removes_the_block_emits_and_dirties(document: RehuDocument) -> None:
    """``drop_inactive_block`` deletes a whole foreign block, emits ``unknown_fields_changed``, and marks
    the model dirty ([[plugins#fallback-editor]], #84).

    The block-level sibling of :meth:`remove_unknown_field` -- the explicit *drop* of a carried foreign
    block, on the same signal the reactive fallback rows re-read to hide themselves.

    **Test steps:**

    * add a foreign ``reference_images`` block and record ``unknown_fields_changed`` emissions
    * drop it and verify the block is gone, the signal fired, and the model is dirty
    """
    document.data["reference_images"] = {"current_count": 12}
    model = RehuDocumentModel(document)
    fired: list[None] = []
    model.unknown_fields_changed.connect(lambda: fired.append(None))

    model.drop_inactive_block("reference_images")

    assert "reference_images" not in document.data
    assert fired == [None]
    assert model.dirty is True


def test_drop_inactive_block_is_a_noop_for_the_active_block(document: RehuDocument) -> None:
    """``drop_inactive_block`` refuses the active block, staying clean and silent ([[plugins#fallback-editor]],
    #84).

    The core's :meth:`~rehuco_core.RehuDocument.remove_block` never drops the active block, so this
    reports nothing and leaves the model exactly as it was -- a stale button click is harmless.

    **Test steps:**

    * over a tutorial document whose active block is present, drop the active ``tutorial`` block
    * verify the block is untouched, no signal fired, and the model stayed clean
    """
    document.data["tutorial"] = {"rating": 4}
    model = RehuDocumentModel(document)
    fired: list[None] = []
    model.unknown_fields_changed.connect(lambda: fired.append(None))

    model.drop_inactive_block("tutorial")

    assert "tutorial" in document.data
    assert not fired
    assert model.dirty is False


def test_a_freshly_loaded_older_clean_document_is_upgradable(mocker: MockerFixture) -> None:
    """A document read from an older-``format_version`` file, still clean, is :attr:`upgradable` (#89).

    **Test steps:**

    * mock a file whose stamped ``format_version`` predates the current one
    * load it and wrap it in a model
    * verify the model reports ``upgradable``
    """
    mocker.patch.object(Path, "read_text", return_value=json.dumps({"format_version": 1, "type": "Tutorial"}))
    document = RehuDocument.load(FAKE / "info.rehu")

    model = RehuDocumentModel(document)

    assert model.upgradable is True


def test_a_document_at_the_current_format_version_is_not_upgradable(mocker: MockerFixture) -> None:
    """A document already at :data:`CURRENT_FORMAT_VERSION` has nothing to upgrade.

    **Test steps:**

    * mock a file already stamped at the current format version
    * load it and wrap it in a model
    * verify the model does not report ``upgradable``
    """
    mocker.patch.object(
        Path, "read_text", return_value=json.dumps({"format_version": CURRENT_FORMAT_VERSION, "type": "Tutorial"})
    )
    document = RehuDocument.load(FAKE / "info.rehu")

    model = RehuDocumentModel(document)

    assert model.upgradable is False


def test_a_freshly_loaded_document_with_a_stale_block_is_upgradable(mocker: MockerFixture) -> None:
    """A document whose file-wide version is current but whose active block predates its plugin is still
    :attr:`upgradable` -- one offer covers either stale layer (#81, #89, [[plugins#plugin-blocks]]).

    The real ``tutorial`` plugin's block chain is at head 1 (#98), so a v0 ``tutorial`` block on disk is
    genuinely behind -- no stand-in registry needed.

    **Test steps:**

    * mock a file at the current file-wide version whose ``tutorial`` block is unstamped (v0)
    * load it and wrap it in a model
    * verify the model reports ``upgradable``
    """
    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps(
            {"format_version": CURRENT_FORMAT_VERSION, "core": {"type": "tutorial"}, "tutorial": {}}
        ),
    )
    document = RehuDocument.load(FAKE / "info.rehu")

    model = RehuDocumentModel(document)

    assert model.upgradable is True


def test_a_document_current_at_both_layers_is_not_upgradable(mocker: MockerFixture) -> None:
    """Neither the file nor the active block is stale, so there is nothing to offer (#81, #89).

    **Test steps:**

    * mock a file at the current file-wide version, block already at the plugin's own version
    * load it and wrap it in a model
    * verify the model does not report ``upgradable``
    """
    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps(
            {
                "format_version": CURRENT_FORMAT_VERSION,
                "core": {"type": "tutorial"},
                "tutorial": {"format_version": current_block_version("tutorial")},
            }
        ),
    )
    document = RehuDocument.load(FAKE / "info.rehu")

    model = RehuDocumentModel(document)

    assert model.upgradable is False


@mark.usefixtures("real_path_stat")
def test_saving_a_block_only_upgradable_document_clears_the_offer(mocker: MockerFixture, tmp_path: Path) -> None:
    """Saving upgrades whichever layer was stale, block included -- the same single-remedy contract the
    file-wide offer already has (:meth:`RehuDocumentModel.save`, #81).

    **Test steps:**

    * write a record whose active block alone predates its plugin under ``tmp_path``
    * load it, confirming it starts upgradable
    * save
    * verify the offer clears
    """
    path = tmp_path / "info.rehu"
    path.write_text(
        json.dumps({"format_version": CURRENT_FORMAT_VERSION, "core": {"type": "tutorial"}, "tutorial": {}}),
        encoding="utf-8",
    )
    document = RehuDocument.load(path)
    model = RehuDocumentModel(document)
    assert model.upgradable is True

    mocker.patch("rehuco_core.record_file_lock.RecordFileLock")
    mocker.patch("rehuco_core.rehu_document.atomic_write_text")
    model.save()

    assert model.upgradable is False


def test_a_pathless_document_is_never_upgradable(model: RehuDocumentModel) -> None:
    """A document with no file on disk (the shared fixture) is never upgradable -- there is no file to
    have been written at an older version.

    **Test steps:**

    * read ``upgradable`` off the pathless shared fixture model
    * verify it is ``False``
    """
    assert model.upgradable is False


def test_a_legacy_tc_document_is_never_upgradable() -> None:
    """A legacy ``.tc``-backed document is never upgradable -- it has no ``.rehu`` on disk at any
    version yet (:attr:`~rehuco_core.RehuDocument.on_disk_format_version` reads ``None`` for it).

    **Test steps:**

    * build a model over a legacy ``.tc``-backed document
    * verify ``upgradable`` is ``False``
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}, FAKE / "info.tc", legacy_tc=True))

    assert model.upgradable is False


def test_an_older_dirty_document_is_not_upgradable(mocker: MockerFixture) -> None:
    """An older document with unsaved edits is not :attr:`upgradable` -- its remedy is Save, which
    upgrades anyway, so no separate offer is needed (the issue's own File/Dirty table).

    **Test steps:**

    * load an older-format document (clean, so upgradable) and confirm it starts upgradable
    * edit a field, dirtying the model
    * verify ``upgradable`` drops to ``False`` immediately (live, off ``dirty_changed``)
    """
    mocker.patch.object(Path, "read_text", return_value=json.dumps({"format_version": 1, "type": "Tutorial"}))
    document = RehuDocument.load(FAKE / "info.rehu")
    model = RehuDocumentModel(document)
    assert model.upgradable is True

    model.title = "Edited"

    assert model.upgradable is False


def test_an_older_locked_document_is_not_upgradable(mocker: MockerFixture) -> None:
    """An older document that is also locked (e.g. a present-but-uncoercible field) is not
    :attr:`upgradable` -- ``save()`` refuses a save-blocking lock, so offering Upgrade would only
    raise.

    **Test steps:**

    * mock an older-format file whose ``authors`` is present but not skip-clean (``INVALID_FIELD``)
    * load it and wrap it in a model
    * verify the model is locked and not upgradable
    """
    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps({"format_version": 1, "type": "Tutorial", "authors": 42}),
    )
    document = RehuDocument.load(FAKE / "info.rehu")

    model = RehuDocumentModel(document)

    assert model.locked is True
    assert model.upgradable is False


def test_saving_an_upgradable_document_clears_the_offer(mocker: MockerFixture, tmp_path: Path) -> None:
    """``save()`` -- the upgrade mechanism itself, per its own docstring -- restamps the document and
    immediately clears :attr:`upgradable`, even though the model was never dirty (the Upgrade path).

    **Test steps:**

    * load a clean, older-format document, confirming it starts upgradable
    * call ``model.save()`` for real (the atomic write is mocked away)
    * verify ``upgradable`` is now ``False``
    """
    mocker.patch.object(Path, "read_text", return_value=json.dumps({"format_version": 1, "type": "Tutorial"}))
    mocker.patch("rehuco_core.record_file_lock.RecordFileLock")
    mocker.patch("rehuco_core.rehu_document.atomic_write_text")
    document = RehuDocument.load(tmp_path / "info.rehu")
    model = RehuDocumentModel(document)
    assert model.upgradable is True
    assert model.dirty is False

    model.save()

    assert model.upgradable is False


def test_revert_recomputes_upgradable_from_the_reloaded_version(mocker: MockerFixture) -> None:
    """``revert()`` recomputes :attr:`upgradable` from the reloaded document, picking up an
    out-of-band version change the same way it does for every other field.

    Drives a real reload (mocking ``Path.read_text``, not ``document.reload`` itself) rather than
    hand-setting the document's private on-disk-version bookkeeping, since that's set only by
    :meth:`~rehuco_core.RehuDocument.load`/:meth:`~rehuco_core.RehuDocument.reload`/
    :meth:`~rehuco_core.RehuDocument.save`, not by editing ``data`` directly.

    **Test steps:**

    * load a clean, older-format document
    * mock ``Path.read_text`` to now return the file stamped at the current version
    * call ``model.revert()``
    * verify ``upgradable`` dropped to ``False``
    """
    path = FAKE / "info.rehu"
    mocker.patch.object(Path, "read_text", return_value=json.dumps({"format_version": 1, "type": "Tutorial"}))
    model = RehuDocumentModel(RehuDocument.load(path))
    assert model.upgradable is True

    mocker.patch.object(
        Path, "read_text", return_value=json.dumps({"format_version": CURRENT_FORMAT_VERSION, "type": "Tutorial"})
    )

    model.revert()

    assert model.upgradable is False


def test_remove_unknown_field_is_a_noop_when_absent(document: RehuDocument) -> None:
    """Removing an absent key changes nothing -- no signal, no dirtying.

    **Test steps:**

    * record ``unknown_fields_changed`` emissions on a clean model
    * remove a key that isn't there
    * verify nothing fired and the model stayed clean
    """
    model = RehuDocumentModel(document)
    fired: list[None] = []
    model.unknown_fields_changed.connect(lambda: fired.append(None))

    model.remove_unknown_field("nonexistent")

    assert not fired
    assert model.dirty is False


# endregion


# region Type switching (#83, [[plugins#plugin-blocks]])
def test_resource_type_seeds_from_the_documents_type_without_dirtying(document: RehuDocument) -> None:
    """The model seeds ``resource_type`` from the document's (normalized) type, clean
    ([[plugins#plugin-blocks]], #83).

    **Test steps:**

    * wrap a ``Tutorial`` document
    * verify ``resource_type`` is the normalized main key and the model is clean
    """
    model = RehuDocumentModel(document)

    assert model.resource_type == "tutorial"
    assert model.dirty is False


def test_switching_type_claims_the_new_block_reseeds_it_and_dirties(document: RehuDocument) -> None:
    """Setting ``resource_type`` switches the active block, re-seeds its known fields, marks dirty, and
    fires ``active_block_changed`` ([[plugins#plugin-blocks]], #83).

    **Test steps:**

    * seed a ``reference_images`` block with an ``current_count`` beside the tutorial document's own
    * record ``active_block_changed`` emissions, then switch the type to it
    * verify the document's active type followed, the known ``current_count`` re-seeded from the new
      block, the model dirtied, and the composition-change signal fired
    """
    document.data["reference_images"] = {"current_count": 12}
    model = RehuDocumentModel(document)
    fired: list[None] = []
    model.active_block_changed.connect(lambda: fired.append(None))

    model.resource_type = "reference_images"

    assert model.document.type == "reference_images"
    assert model.current_count == 12
    assert model.dirty is True
    assert fired == [None]


def test_switching_type_reseeds_the_record_lists(document: RehuDocument) -> None:
    """The record lists are block-scoped, so a type switch re-reads them from the newly-active block
    ([[field-schema#sources]], #189).

    **Test steps:**

    * give the tutorial block one collection and the ``reference_images`` block another
    * switch the type
    * verify the incoming block's record list is what the model holds
    """
    document.set_active_field("collections", [{"title": "Tutorial Series", "index": 1}])
    document.data["reference_images"] = {"collections": [{"title": "Image Series", "index": 5}]}
    model = RehuDocumentModel(document)
    assert model.collections == [{"title": "Tutorial Series", "index": 1}]

    model.resource_type = "reference_images"

    assert model.collections == [{"title": "Image Series", "index": 5}]


def test_switching_type_leaves_the_common_core_fields_untouched(document: RehuDocument) -> None:
    """A type switch re-seeds only the block-scoped scalars, never the common-core fields -- it is not a
    reload ([[plugins#plugin-blocks]], #83).

    **Test steps:**

    * switch the tutorial document to ``reference_images``
    * verify title/publisher/url (common core) are unchanged
    """
    model = RehuDocumentModel(document)

    model.resource_type = "reference_images"

    assert model.title == "Foo"
    assert model.publisher == "Bar"
    assert model.url == "https://example.com"


def test_switching_type_normalizes_an_alias_onto_the_property(document: RehuDocument) -> None:
    """An alias spelling normalizes to its plugin's main key, and the property reflects the stored
    spelling ([[plugins#plugin-blocks]], #83).

    **Test steps:**

    * switch the type using the ``ReferenceImages`` alias
    * verify both the document and the reconciled property carry the main key
    """
    model = RehuDocumentModel(document)

    model.resource_type = "ReferenceImages"

    assert model.document.type == "reference_images"
    assert model.resource_type == "reference_images"


def test_switching_type_away_and_back_revives_the_block_from_memory(document: RehuDocument) -> None:
    """Switching away then back is non-destructive: the block's values come back from memory
    ([[plugins#plugin-blocks]]'s resurrection, #83).

    **Test steps:**

    * seed a ``reference_images`` block, switch to it, then away to tutorial, then back
    * verify the revived block's ``current_count`` re-seeds unchanged
    """
    document.data["reference_images"] = {"current_count": 12}
    model = RehuDocumentModel(document)

    model.resource_type = "reference_images"
    model.resource_type = "tutorial"
    model.resource_type = "reference_images"

    assert model.current_count == 12


def test_switching_to_a_type_with_no_block_starts_empty(document: RehuDocument) -> None:
    """Switching to a type the file has no block for starts an empty active block -- the known scalars
    reset to their defaults ([[plugins#plugin-blocks]], #83).

    **Test steps:**

    * seed the tutorial block with a rating, then switch to a never-before-used ``reference_images`` type
    * verify the ``current_count`` reads its absent default (``None``) rather than leaking the old block
    """
    document.set_active_field("rating", 5)
    model = RehuDocumentModel(document)

    model.resource_type = "reference_images"

    assert model.current_count is None
    assert model.rating is None


def test_inactive_block_fates_splits_abandoned_from_foreign(document: RehuDocument) -> None:
    """``inactive_block_fates`` marks a claimed-then-abandoned block as dropped-on-save and a
    never-claimed foreign block as carried ([[plugins#plugin-blocks]]'s steps 1 vs 4, #83).

    **Test steps:**

    * seed an untouched foreign ``reference_images`` block beside the opening tutorial block
    * switch to a **third** type (``collection``), so both earlier blocks are now inactive
    * verify the abandoned ``tutorial`` block is flagged dropped and the never-claimed foreign one carried
    """
    document.data["reference_images"] = {"current_count": 12}
    document.set_active_field("rating", 4)  # give the tutorial block substance to abandon
    model = RehuDocumentModel(document)

    model.resource_type = "collection"

    assert model.inactive_block_fates() == [("reference_images", False), ("tutorial", True)]


def test_available_types_unions_installed_mains_with_the_documents_own_block_keys(document: RehuDocument) -> None:
    """``available_types`` offers every installed plugin's main key plus any block the document already
    carries -- so a not-installed foreign block stays selectable for resurrection
    ([[plugins#plugin-blocks]], #83).

    **Test steps:**

    * add a foreign ``audiopack`` block the build has no plugin for
    * verify the offer list leads with the installed mains, then the extra block key
    """
    document.data["audiopack"] = {"bpm": 120}
    model = RehuDocumentModel(document)

    assert model.available_types() == ["tutorial", "reference_images", "collection", "asset", "audiopack"]


def test_reverting_a_type_switch_rebuilds_the_composition_without_re_switching(mocker: MockerFixture) -> None:
    """Reverting a type switch restores the on-disk type and fires ``active_block_changed`` so the form
    rebuilds -- without the reseed being mistaken for a fresh switch ([[plugins#plugin-blocks]], #83).

    A reverted document begins a clean session: the type switched to is forgotten and the property returns
    to what the file says. Because that makes a *different* block active again, the composition must
    re-resolve (else the switched-to block lingers as a stale inactive-block row) -- but the reseed runs
    under the seed guard, so no fresh switch is claimed and the model doesn't re-dirty.

    **Test steps:**

    * load a tutorial document from disk and switch its type to ``reference_images`` (dirtying it)
    * record ``active_block_changed``, then revert
    * verify the type reseeds back to tutorial, the composition change fired once, and the model is clean
    """
    path = FAKE / "info.rehu"
    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps({"format_version": CURRENT_FORMAT_VERSION, "core": {"type": "Tutorial"}}),
    )
    model = RehuDocumentModel(RehuDocument.load(path))
    model.resource_type = "reference_images"
    fired: list[None] = []
    model.active_block_changed.connect(lambda: fired.append(None))

    model.revert()

    assert model.resource_type == "tutorial"
    assert fired == [None]
    assert model.dirty is False


def test_revert_always_rebuilds_the_composition(mocker: MockerFixture) -> None:
    """Every revert fires ``active_block_changed`` so the form rebuilds from scratch, even a value-only
    revert that switched no type -- a revert is defined to leave the model as a fresh open would
    ([[plugins#plugin-blocks]], #83).

    Rather than decide which structural axis a reload moved (type, unknown fields, or inactive-block
    fates), the coarse user-driven revert just rebuilds -- correct by construction, and cheap.

    **Test steps:**

    * load a tutorial document, edit a field (dirtying it) without switching type
    * record ``active_block_changed``, then revert
    * verify the type is unchanged, the rebuild fired once, and the model is clean
    """
    path = FAKE / "info.rehu"
    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps({"format_version": CURRENT_FORMAT_VERSION, "core": {"type": "Tutorial"}}),
    )
    model = RehuDocumentModel(RehuDocument.load(path))
    model.title = "Edited"
    fired: list[None] = []
    model.active_block_changed.connect(lambda: fired.append(None))

    model.revert()

    assert model.resource_type == "tutorial"
    assert fired == [None]
    assert model.dirty is False


def test_reverting_a_type_round_trip_restores_a_foreign_blocks_carry_or_drop(mocker: MockerFixture) -> None:
    """A revert restores a block's carry-vs-drop shape, so a block switched *to* and back this session
    regains its drop button ([[plugins#fallback-editor]], #84).

    A revert resets the session's claim set to the reloaded type, so a **claimed-then-abandoned** block
    (switched to, then away from) becomes **never-claimed foreign** again -- carried, with a drop button --
    even though the active type is ``tutorial`` throughout. The bug this guards: before revert rebuilt the
    form unconditionally, the block stayed flagged will-drop-on-save with no drop button until the file
    was closed and reopened; now the rebuild restores its fate, matching a fresh open.

    **Test steps:**

    * load a tutorial document also carrying a foreign ``reference_images`` block
    * switch the type to ``reference_images`` and back to ``tutorial`` -- now that block is abandoned
    * record ``active_block_changed``, then revert
    * verify the active type is unchanged, the composition change fired, and the block's fate is
      carried-again (not dropped)
    """
    path = FAKE / "info.rehu"
    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps(
            {
                "format_version": CURRENT_FORMAT_VERSION,
                "core": {"type": "Tutorial"},
                "reference_images": {"current_count": 12},
            }
        ),
    )
    model = RehuDocumentModel(RehuDocument.load(path))
    model.resource_type = "reference_images"
    model.resource_type = "tutorial"
    assert ("reference_images", True) in model.inactive_block_fates()  # abandoned before revert
    fired: list[None] = []
    model.active_block_changed.connect(lambda: fired.append(None))

    model.revert()

    assert model.resource_type == "tutorial"
    assert fired == [None]
    assert ("reference_images", False) in model.inactive_block_fates()  # carried foreign again


# endregion


def test_editing_the_collections_writes_through_and_dirties(document: RehuDocument) -> None:
    """A memberships edit reaches the block and marks the model dirty, like every other write-through
    ([[field-schema#sources]], #235).

    **Test steps:**

    * set the model's collections to one record carrying a key no editor shows
    * verify the block holds exactly that record, and the model is dirty
    """
    model = RehuDocumentModel(document)

    model.collections = [{"title": "Series", "index": 2, "url": "https://example.com"}]

    assert document.active_field("collections") == [{"title": "Series", "index": 2, "url": "https://example.com"}]
    assert model.dirty is True


def test_clearing_the_collections_removes_the_key(document: RehuDocument) -> None:
    """Absent is not empty: an emptied membership list takes its key with it rather than storing ``[]``
    ([[field-schema#deferred-items]]).

    **Test steps:**

    * seed a membership, then clear it through the model
    * verify the key is gone from the block
    """
    document.set_active_field("collections", [{"title": "Series"}])
    model = RehuDocumentModel(document)

    model.collections = []

    assert "collections" not in document.active_block


def test_editing_the_learning_paths_writes_every_scope_through(document: RehuDocument) -> None:
    """A learning-path edit spans scopes: an owned record here, a subscription there
    ([[field-schema#learning-path-ownership]], #235).

    **Test steps:**

    * write one owned path for ``admin`` and a subscription for ``foo``
    * verify each landed under its own identity, and the model is dirty
    """
    model = RehuDocumentModel(document)

    model.learning_paths = {"admin": [{"title": "Mine", "index": 1, "ref": 1}], "foo": [{"ref": 1}]}

    users = document.active_block["users"]
    assert users["admin"]["learning_paths"] == [{"title": "Mine", "index": 1, "ref": 1}]
    assert users["foo"]["learning_paths"] == [{"ref": 1}]
    assert model.dirty is True


def test_seeding_the_record_lists_is_not_an_edit(document: RehuDocument) -> None:
    """The seed guard matters more here than for a scalar: a seed assigns the very records it just read,
    so an unguarded write-through would dirty every document merely by opening it.

    **Test steps:**

    * open a document already carrying both record lists
    * verify the model is clean
    """
    document.set_active_field("collections", [{"title": "Series", "index": 2}])
    document.set_active_user_field("learning_paths", [{"title": "Mine", "index": 1, "ref": 1}])

    assert RehuDocumentModel(document).dirty is False


# region what a resource's log says about it (#200)

LOGGED_PATH: Final = Path("logged-resource.rehu").resolve()
"""The path the scoped-log tests are the log *of*; nothing is ever written to it -- every filesystem
call these tests would make is mocked, the same way the save/revert tests above do it."""


class RecordingSink:
    """A `LogRecordSink` that keeps every entry it is given, for asserting on scope and level."""

    def __init__(self) -> None:
        self.entries: list[LogEntry] = []

    def handle_log_records(self, entries: Sequence[LogEntry]) -> None:
        """Keep a batch.

        :param entries: the entries handed over.
        """
        self.entries.extend(entries)

    def messages_at(self, level: int) -> list[str]:
        """The messages kept at exactly ``level``.

        :param level: the level to filter by.
        :returns: the matching messages, in order.
        """
        return [entry.message for entry in self.entries if entry.record.levelno == level]


@fixture
def scoped_sink(qtbot: QtBot) -> Iterator[Callable[[Hashable | None], RecordingSink]]:
    """Provide a way to record what the shared bridge routes to one scope.

    The model's own logger, the reader's a model reads a file through (#381, #564), and the save job's a model
    writes it through (#497) are attached to the bridge with propagation off, so these records reach the bridge under
    test and neither the console nor a handler another test left behind.

    :param qtbot: pytest-qt bot, whose event loop the bridge's queued dispatch needs.
    :returns: a callable taking a scope -- or ``None`` for a sink that sees everything, which is what a
        path-less document's records are -- and returning the sink attached under it.
    """
    del qtbot  # only needed so a QApplication and an event loop exist
    bridge = shared_log_bridge()
    loggers = [
        logging.getLogger(RehuDocumentModel.__module__),
        logging.getLogger(record_reader.__name__),
        logging.getLogger(save_record_job.__name__),
    ]
    previous = [(logger.propagate, logger.level) for logger in loggers]
    for logger in loggers:
        # DEBUG explicitly: this logger's own level is NOTSET, so without it the effective floor is the root
        # logger's -- which under pytest is WARNING, and would silently drop every info these tests assert on
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        logger.addHandler(bridge)
    sinks: list[RecordingSink] = []

    def attach(scope: Hashable | None = None) -> RecordingSink:
        sink = RecordingSink()
        if scope is None:
            bridge.add_sink(sink)
        else:
            bridge.add_scoped_sink(sink, scope)
        sinks.append(sink)
        return sink

    yield attach
    for sink in sinks:
        bridge.remove_sink(sink)
    for logger, (propagate, level) in zip(loggers, previous, strict=True):
        logger.removeHandler(bridge)
        logger.propagate = propagate
        logger.setLevel(level)


@fixture
def saved_document() -> RehuDocument:
    """A document bound to a path, so what happens to it has a scope to be logged under.

    :returns: the document.
    """
    return RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}, LOGGED_PATH)


@mark.usefixtures("real_path_stat")
def test_saving_logs_under_this_documents_own_scope(
    tmp_path: Path, scoped_sink: Callable[..., RecordingSink], qtbot: QtBot
) -> None:
    """A save is logged, and placed under the resource it saved (#200).

    **Test steps:**

    * build a model over a document bound to a file under ``tmp_path``, and attach a sink for its path
    * save through the model
    * verify the save was recorded under that scope
    """
    path = tmp_path / "info.rehu"
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}, path))
    sink = scoped_sink(path)

    model.save()
    qtbot.wait(10)

    assert any(str(path) in message for message in sink.messages_at(logging.INFO))


def test_reverting_logs_under_this_documents_own_scope(
    mocker: MockerFixture, saved_document: RehuDocument, scoped_sink: Callable[..., RecordingSink], qtbot: QtBot
) -> None:
    """A revert is logged, and placed under the resource it re-read (#200).

    **Test steps:**

    * have the file read back unchanged, and attach a sink for its path
    * revert through the model
    * verify the revert was recorded under that scope
    """
    reloads_as(mocker, saved_document)
    model = RehuDocumentModel(saved_document)
    sink = scoped_sink(LOGGED_PATH)

    model.revert()
    qtbot.wait(10)

    assert any("Reverted" in message for message in sink.messages_at(logging.INFO))


def test_a_deferred_load_logs_as_a_read_not_a_revert(
    mocker: MockerFixture, scoped_sink: Callable[..., RecordingSink], qtbot: QtBot
) -> None:
    """The deferred session-restore read logs in the eager open's exact words -- *Read ... as ...* --
    not as a *Reverted* (#66, #200): nobody reverted anything, and the record should say what
    actually happened, which is the same this-file-was-read event an eager open logs; *when* it
    happened is already the record's timestamp.

    **Test steps:**

    * attach a sink for a pending placeholder's path, with the file's content mocked
    * complete the deferred load
    * verify a *Read* record was placed under that scope, and no *Reverted* one
    """
    mocker.patch.object(
        Path,
        "read_text",
        return_value=json.dumps({"type": "Tutorial", "sources": [{"title": "Foo", "primary": True}]}),
    )
    model = RehuDocumentModel.create_pending(LOGGED_PATH)
    sink = scoped_sink(LOGGED_PATH)

    model.load_pending()
    qtbot.wait(10)

    messages = sink.messages_at(logging.INFO)
    assert any(message.startswith("Read ") for message in messages)
    assert not any("Reverted" in message for message in messages)


def test_a_lock_leaves_its_record_to_the_banner(scoped_sink: Callable[..., RecordingSink], qtbot: QtBot) -> None:
    """A lock reason's record is its banner's, which the document's strip writes as the banner appears (#709): the
    model writes no copy of it, so the log never says it twice.

    **Test steps:**

    * attach a sink for a locked document's path
    * build the model over it
    * verify it is locked, and wrote no warning
    """
    sink = scoped_sink(LOGGED_PATH)

    model = RehuDocumentModel(RehuDocument({FORMAT_VERSION_KEY: CURRENT_FORMAT_VERSION + 1}, LOGGED_PATH))
    qtbot.wait(10)

    assert model.lock_reasons
    assert sink.messages_at(logging.WARNING) == []


def test_an_upgrade_offer_leaves_its_record_to_the_banner(
    mocker: MockerFixture, scoped_sink: Callable[..., RecordingSink], qtbot: QtBot
) -> None:
    """The upgrade offer's record is its banner's, which the document's strip writes as the banner appears (#709): the
    model writes no copy of it.

    **Test steps:**

    * mock a file stamped at an older format version, and attach a sink for its path
    * load it and wrap it in a model
    * verify the offer stands, and the model wrote neither an info nor a warning
    """
    mocker.patch.object(Path, "read_text", return_value=json.dumps({FORMAT_VERSION_KEY: 1, "type": "Tutorial"}))
    sink = scoped_sink(LOGGED_PATH)

    model = RehuDocumentModel(RehuDocument.load(LOGGED_PATH))
    qtbot.wait(10)

    assert model.upgradable
    assert sink.messages_at(logging.INFO) == []
    assert sink.messages_at(logging.WARNING) == []


def test_a_clean_current_document_reports_nothing_about_its_state(
    mocker: MockerFixture, scoped_sink: Callable[..., RecordingSink], qtbot: QtBot
) -> None:
    """A document with no lock and no upgrade offer has nothing to say about itself (#200).

    The log is what happened, not a status line: an ordinary document opening is the read record the
    dock area writes, and nothing more.

    **Test steps:**

    * mock a file at the current format version, and attach a sink for its path
    * load it and wrap it in a model
    * verify neither a warning nor an info was recorded
    """
    mocker.patch.object(
        Path, "read_text", return_value=json.dumps({FORMAT_VERSION_KEY: CURRENT_FORMAT_VERSION, "type": "Tutorial"})
    )
    sink = scoped_sink(LOGGED_PATH)

    RehuDocumentModel(RehuDocument.load(LOGGED_PATH))
    qtbot.wait(10)

    assert sink.messages_at(logging.WARNING) == []
    assert sink.messages_at(logging.INFO) == []


def test_a_failed_rename_leaves_its_record_to_the_banner(
    scoped_sink: Callable[..., RecordingSink], qtbot: QtBot
) -> None:
    """A failed rename's record is its banner's, which the document's strip writes as the banner appears (#709): the
    model only says it on ``rename_error``.

    **Test steps:**

    * attach a sink over everything, since a path-less document's records are unscoped
    * attempt to rename a document that has no location yet
    * verify ``rename_error`` says why, and the model wrote no error
    """
    model = RehuDocumentModel.create_new()
    sink = scoped_sink()

    assert model.rename_location("whatever") is False
    qtbot.wait(10)

    assert model.rename_error
    assert sink.messages_at(logging.ERROR) == []


def test_dismissing_a_rename_error_clears_it_and_its_held_record(qtbot: QtBot) -> None:
    """The banner's ``[x]`` on a failed rename forgets the failure and the record it offered to find holders of (#709).

    **Test steps:**

    * set a rename failure and the record it holds
    * dismiss it
    * verify both are cleared
    """
    del qtbot
    model = RehuDocumentModel.create_new()
    model.rename_held = Path("held.rehu")
    model.rename_error = "Could not rename it."

    model.dismiss_rename_error()

    assert model.rename_error == ""
    assert model.rename_held is None


# endregion

# region write_declared_field


def test_a_declared_field_is_written_through_the_model_s_property_where_it_has_one() -> None:
    """A field with a property on the model is set through it, so its signal fires as for an edit (#701).

    **Test steps:**

    * write ``released`` on a tutorial's model, watching its notify signal
    * verify the signal fired, the model and the record hold the value, and the model is dirty
    """
    model = RehuDocumentModel(RehuDocument({"type": "Tutorial"}))

    received: list[str] = []
    model.released_changed.connect(received.append)  # type: ignore[attr-defined]

    model.write_declared_field("released", "2020")

    assert received == ["2020"]
    assert (model.released, model.document.released, model.dirty) == ("2020", "2020", True)


def test_a_declared_field_with_no_model_property_is_written_into_the_block() -> None:
    """A field the model has no property for reaches the record's block and dirties the model, instead of
    staying behind as an attribute of the model (#701).

    **Test steps:**

    * write a field no property of the model is named for, on an asset's model
    * verify the asset block holds the value and the model is dirty
    * verify the model itself gained no attribute of that name
    """
    model = RehuDocumentModel(RehuDocument({"type": "asset"}))

    model.write_declared_field("made_up", ["a"])

    assert (model.document.active_field("made_up"), model.dirty) == (["a"], True)
    assert not hasattr(model, "made_up")


ASSET_BLOCK: Final = {
    "kind": "model",
    "licenses": [
        {"license": "cc-by-4.0", "url": "https://creativecommons.org/licenses/by/4.0/"},
        {"license": "fab-ue-only"},
    ],
    "formats": ["fbx", "obj"],
    "compatibility": {"unreal": "5.0-5.5"},
    "source_updated": "2025-09-08",
    "advertised_version": "1.2",
    "current_version": "1.1",
    "advertised_size": 123,
    "advertised_triangles": "1000-4999",
    "advertised_texture_size": "1024,2048",
    "triangles": 4200,
    "texture_size": 2048,
    "acquired": "2024-05-03T12:34:56.789123Z",
}
"""Every field of the asset block ([[assets#block]]), each holding a value of its own type."""


def test_the_model_seeds_every_asset_field_from_the_block() -> None:
    """Each field the asset type declares of its own has a property on the model, read from the block (#701), its
    licenses as entries (#705).

    **Test steps:**

    * verify the sample block names every asset field the core declares
    * construct a model over an asset whose block holds them all
    * verify each property holds its value, the licenses as the entries they store, and the model is not dirty
    """
    assert set(ASSET_BLOCK) == set(ASSET_FIELD_NAMES)
    model = RehuDocumentModel(RehuDocument({"type": "asset", "asset": dict(ASSET_BLOCK)}))

    plain = {name: value for name, value in ASSET_BLOCK.items() if name != "licenses"}
    assert {name: getattr(model, name) for name in plain} == plain
    assert model.licenses == AssetLicense.read_list(ASSET_BLOCK["licenses"])
    assert model.dirty is False


def test_the_model_reads_a_malformed_or_absent_asset_field_as_not_known() -> None:
    """A value of the wrong type reads as the field's empty value, and a map keeps only its string values (#701).

    **Test steps:**

    * construct a model over an asset whose text, number, list and map fields each hold the wrong type
    * verify each reads empty, and a map with one string value keeps that one
    * verify an asset with an empty block reads every field empty
    """
    block = {"kind": 7, "advertised_size": "big", "formats": "fbx", "compatibility": ["unreal"]}
    malformed = RehuDocumentModel(RehuDocument({"type": "asset", "asset": block}))
    mixed = RehuDocumentModel(
        RehuDocument({"type": "asset", "asset": {"compatibility": {"unreal": "5.5", "unity": 6}}})
    )
    absent = RehuDocumentModel(RehuDocument({"type": "asset"}))

    for model in (malformed, absent):
        assert (model.kind, model.advertised_size, model.formats, model.compatibility) == (None, None, [], {})
    assert mixed.compatibility == {"unreal": "5.5"}


@mark.parametrize(
    ("name", "value"),
    [
        param("kind", "plugin", id="text"),
        param("advertised_size", 2048, id="a number"),
        param("formats", ["glb"], id="a list"),
        param("compatibility", {"blender": ">=4,<5"}, id="a map"),
    ],
)
def test_setting_an_asset_field_writes_through_to_the_block(name: str, value: object) -> None:
    """An edit of an asset property lands in the asset block and dirties the model (#701).

    **Test steps:**

    * set the property on an asset's model
    * verify the block holds the value and the model is dirty
    """
    model = RehuDocumentModel(RehuDocument({"type": "asset"}))

    setattr(model, name, value)

    assert (model.document.active_field(name), model.dirty) == (value, True)


def test_clearing_an_optional_asset_field_removes_its_key() -> None:
    """An optional asset field set to ``None`` leaves the block, never a JSON ``null`` (#701).

    **Test steps:**

    * over an asset holding a kind and a size, set both to ``None``
    * verify neither key is in the block
    """
    document = RehuDocument({"type": "asset", "asset": {"kind": "model", "advertised_size": 5}})
    model = RehuDocumentModel(document)

    model.kind = None
    model.advertised_size = None

    assert not {"kind", "advertised_size"} & set(document.active_block)


def test_an_assets_licenses_are_written_through_and_none_removes_the_key() -> None:
    """The licenses are an edit of the record, and an asset holding none has no key for them (#705).

    **Test steps:**

    * over an asset holding one license, give the model two
    * verify the block holds both as stored and the model is dirty
    * give it none and verify the key is gone
    """
    document = RehuDocument({"type": "asset", "asset": {"licenses": [{"license": "fab-standard"}]}})
    model = RehuDocumentModel(document)

    model.licenses = [AssetLicense("fab-standard"), AssetLicense("cc-by-4.0", "https://example.com/cc")]

    assert document.active_block["licenses"] == [
        {"license": "fab-standard"},
        {"license": "cc-by-4.0", "url": "https://example.com/cc"},
    ]
    assert model.dirty
    model.licenses = []
    assert "licenses" not in document.active_block


def test_emptying_an_assets_formats_or_compatibility_removes_its_key() -> None:
    """An emptied list or map leaves the block as a cleared scalar does: a missing field is *not known*, and ``[]`` or
    ``{}`` in the file would say no more (#678). A tutorial's emptied levels stay an empty list.

    **Test steps:**

    * over an asset holding formats and a compatibility entry, empty both
    * verify neither key is in the block, both read empty, and the model is dirty
    * over a tutorial holding a level, empty it and verify the key stays, as an empty list
    """
    document = RehuDocument({"type": "asset", "asset": {"formats": ["fbx"], "compatibility": {"unreal": "5.5"}}})
    model = RehuDocumentModel(document)

    model.formats = []
    model.compatibility = {}

    assert not {"formats", "compatibility"} & set(document.active_block)
    assert (model.formats, model.compatibility, model.dirty) == ([], {}, True)
    tutorial = RehuDocument({"type": "tutorial", "tutorial": {"level": ["beginner"]}})
    RehuDocumentModel(tutorial).level = []
    assert tutorial.active_block["level"] == []


# endregion
