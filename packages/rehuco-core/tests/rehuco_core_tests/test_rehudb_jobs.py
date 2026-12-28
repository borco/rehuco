"""Tests for the catalog cache's queue jobs -- scanning a root and removing one (#372).

The scan and the cache are each tested on their own (`test_rehudb_scan`, `test_rehudb`); here both are mocked,
and what is asserted is the job's part: which of them it calls with what, and how it writes itself down.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Final
from unittest.mock import MagicMock
from uuid import UUID, uuid4

from pytest import fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    DEFAULT_TASK_JOB_REGISTRY,
    PROGRESS_UNIT_RESOURCES,
    REHUDB_CLEAR_ROOT_KIND,
    REHUDB_REMOVE_ROOT_KIND,
    REHUDB_SCAN_KIND,
    CatalogRecord,
    CatalogRoot,
    CatalogRootJob,
    ClearCatalogRootJob,
    HardlinkedRecord,
    JobRoot,
    RecordKind,
    RemoveCatalogRootJob,
    RenameCoordinator,
    RootChange,
    RootScanEffects,
    RootScanOutcome,
    RootScanResult,
    ScanCatalogRootJob,
    TemporaryFolderNaming,
)

CACHE: Final = Path("/fake/cache/rehuco.rehudb")
ROOT: Final = Path("/fake/library")
ROOT_ID: Final = uuid4()


# pylint: disable=duplicate-code  # the job-test convention: each module keeps its own FakeControl
class FakeControl:
    """A stand-in for the engine's :class:`~rehuco_core.JobControl`, recording what it was told."""

    def __init__(self) -> None:
        self.reports: list[tuple[int, int | None]] = []

    def report(self, done: int, total: int | None = None) -> None:
        """Record one progress report.

        :param done: units finished so far.
        :param total: units expected in all.
        """
        self.reports.append((done, total))

    def begin(self, step: str | None) -> None:
        """Ignore a step: these tests are not about one."""
        del step

    def pace(self, rate: float | None, remaining: float | None) -> None:
        """Ignore a speed: these tests are not about one."""
        del rate, remaining

    def capture(self) -> bool:
        """Ignore a state handed over: these tests are not about writing the queue down."""
        return True

    def changed(self) -> None:
        """Ignore a job's say changing: these tests are not about a row."""


@fixture(name="cache")
def fixture_cache(mocker: MockerFixture) -> MagicMock:
    """Replace the cache every job opens with a mock, entered and left like the real one.

    :param mocker: pytest-mock fixture.
    :returns: the cache a ``with`` block hands the job.
    """
    opened = mocker.patch("rehuco_core.rehudb_jobs.CatalogCache.open")
    return opened.return_value.__enter__.return_value


def scan_returning(mocker: MockerFixture, result: RootScanResult) -> MagicMock:
    """Make every root scan answer ``result``, reporting one record of progress first.

    :returns: the scan class's mock, to check how it was built.
    """
    scan_class = mocker.patch("rehuco_core.rehudb_jobs.CatalogRootScan")

    def scanning() -> RootScanResult:
        scan_class.call_args.kwargs["progress"](1)
        return result

    scan_class.return_value.scan.side_effect = scanning
    return scan_class


def scan_job() -> ScanCatalogRootJob:
    """A scan of :data:`ROOT` into :data:`CACHE`, over its own coordinator."""
    return ScanCatalogRootJob(CACHE, ROOT_ID, ROOT, root_label="library", coordinator=RenameCoordinator())


# region Scanning


def test_a_scan_applies_what_it_found(mocker: MockerFixture, cache: MagicMock) -> None:
    """A root that listed has its rows replaced -- the records read and the ones found unchanged, the rows it touched
    collected (#511) -- and with no rows to go by, the progress is a running count.

    **Test steps:**

    * make the scan find one record read and one unchanged, with no cached rows
    * run the job
    * verify the cache applied both with empty effects to collect touched rows, nothing was marked, and the progress
      counted
    """
    cache.signatures.return_value = {}
    records = (CatalogRecord("info.rehu", RecordKind.REHU),)
    result = RootScanResult(ROOT, RootScanOutcome.SCANNED, records, unchanged=("same.rehu",))
    scan_class = scan_returning(mocker, result)
    control = FakeControl()
    job = scan_job()

    job.run(control)

    cache.apply_root_scan.assert_called_once_with(
        ROOT_ID, records, unchanged=("same.rehu",), identities={}, last_watched={}, effects=RootScanEffects()
    )
    cache.mark_root_unreachable.assert_not_called()
    assert control.reports == [(0, None), (1, None)]
    assert job.result is result
    assert scan_class.call_args.kwargs["known"] == {}


def touching(*ids: int) -> Callable[..., bool]:
    """A stand-in for :meth:`~rehuco_core.CatalogCache.apply_root_scan` that reports ``ids`` as the rows it changed.

    :param ids: the rows.
    :returns: the stand-in.
    """

    def apply(*_: object, effects: RootScanEffects, **__: object) -> bool:
        """Report the rows as touched, and answer applied."""
        effects.touched.update(ids)
        return True

    return apply


def test_a_scan_keeps_the_rows_it_changed_until_reset(mocker: MockerFixture, cache: MagicMock) -> None:
    """The ids the cache says a scan changed are the job's ``touched_rows`` once it ran, and a reset drops them with
    the result, so a retry reports its own (#511).

    **Test steps:**

    * make the cache report two rows changed by the scan it applies, and run a scan
    * verify ``touched_rows`` holds them, was empty before the run, and is empty again after a reset
    """
    cache.signatures.return_value = {}
    cache.apply_root_scan.side_effect = touching(7, 9)
    scan_returning(mocker, RootScanResult(ROOT, RootScanOutcome.SCANNED))
    job = scan_job()
    assert job.touched_rows == frozenset()

    job.run(FakeControl())

    assert job.touched_rows == frozenset({7, 9})
    job.reset()
    assert job.touched_rows == frozenset()


def catalog_root(root_id: UUID, path: Path) -> CatalogRoot:
    """A reachable cache row for a root at ``path``.

    :param root_id: the root's id.
    :param path: its folder.
    :returns: the row.
    """
    return CatalogRoot(root_id, path.name, path, 0, False, True, None)


def test_a_scan_fences_off_the_catalogs_other_roots_read_when_it_runs(mocker: MockerFixture, cache: MagicMock) -> None:
    """The other roots are what the cache holds when the job runs, its own root left out -- and a job restored from the
    saved queue, which carries no roots, reads them the same way (#498).

    **Test steps:**

    * make the cache hold the scanned root and two others
    * run a fresh job, and one restored from the first one's saved state
    * verify each scan was handed the two others and not its own root, and the saved state gained no key
    """
    other, another = catalog_root(uuid4(), Path("/fake/other")), catalog_root(uuid4(), Path("/fake/another"))
    cache.roots.return_value = [other, catalog_root(ROOT_ID, ROOT), another]
    cache.signatures.return_value = {}
    scan_class = scan_returning(mocker, RootScanResult(ROOT, RootScanOutcome.SCANNED))
    job = scan_job()
    state = job.capture_state()
    restored = DEFAULT_TASK_JOB_REGISTRY.create(REHUDB_SCAN_KIND, state)
    assert isinstance(restored, ScanCatalogRootJob)

    for each in (job, restored):
        each.run(FakeControl())

        assert scan_class.call_args.kwargs["others"] == [other, another]
    assert set(state) == {"cache", "root_id", "root_label", "path"}


@mark.parametrize(
    ("name", "listed", "settings_default", "passed_over"),
    [
        param("Staging", True, "Holding", "Staging", id="recorded"),
        param(None, True, None, "__TMP", id="none-recorded-takes-the-app-default"),
        param(None, True, "Holding", "Holding", id="none-recorded-takes-the-settings-default"),
        param("Staging", False, None, "__TMP", id="no-row-takes-the-app-default"),
        param("Staging", False, "Holding", "Holding", id="no-row-takes-the-settings-default"),
    ],
)
# pylint: disable-next=too-many-arguments,too-many-positional-arguments  # each is what a row or a setting says
def test_a_scan_passes_over_its_own_roots_temporary_folder_read_when_it_runs(
    mocker: MockerFixture,
    cache: MagicMock,
    name: str | None,
    listed: bool,
    settings_default: str | None,
    passed_over: str,
) -> None:
    """The temporary folder's name is the cache's row for the scanned root as the job runs -- never another root's;
    the default stands in for a row with none recorded, as a cache just upgraded holds, and for a root the cache
    does not list (#735).

    **Test steps:**

    * lend the Settings default, when there is one
    * make the cache hold another root with its own temporary folder, and the scanned root's row unless not listed
    * run the job
    * verify the scan was handed the scanned root's temporary folder, or the default with none recorded or no row
    """
    naming = TemporaryFolderNaming()
    naming.install(None if settings_default is None else lambda: settings_default)
    mocker.patch("rehuco_core.rehudb.DEFAULT_TEMPORARY_FOLDER_NAMING", naming)
    mocker.patch("rehuco_core.rehudb_jobs.DEFAULT_TEMPORARY_FOLDER_NAMING", naming)
    other = CatalogRoot(uuid4(), "other", Path("/fake/other"), 0, False, True, None, temporary_folder="__OTHER")
    own = CatalogRoot(ROOT_ID, ROOT.name, ROOT, 1, False, True, None, temporary_folder=name)
    cache.roots.return_value = [other, own] if listed else [other]
    cache.signatures.return_value = {}
    scan_class = scan_returning(mocker, RootScanResult(ROOT, RootScanOutcome.SCANNED))

    scan_job().run(FakeControl())

    assert scan_class.call_args.kwargs["temporary_folder"] == passed_over
    assert scan_class.call_args.kwargs["others"] == [other]


def test_a_scan_reports_the_roots_it_met_and_the_records_it_found_twice_until_reset(
    mocker: MockerFixture, cache: MagicMock
) -> None:
    """``met_roots`` is the last scan's, and ``hardlinked`` every second name dropped -- the scan's own, within the
    root, and the cache's, across roots -- both empty before a run and after a reset (#498).

    **Test steps:**

    * make the scan meet a root and drop one name of its own, with an identity, and the cache drop another across roots
    * check both properties are empty before the run
    * run the job; verify the identities reached the cache, the met root, and both dropped names, the scan's first
    * reset; verify both are empty again
    """
    met = uuid4()
    across = HardlinkedRecord(uuid4(), "elsewhere.rehu", ROOT_ID, "b.rehu")
    result = RootScanResult(
        ROOT,
        RootScanOutcome.SCANNED,
        identities={"a.rehu": "1:2"},
        hardlinked=(("a.rehu", "c.rehu"),),
        met_roots=frozenset({met}),
    )

    def apply(*_: object, effects: RootScanEffects, **__: object) -> bool:
        """Drop one more name across roots, and answer applied."""
        effects.hardlinked.append(across)
        return True

    cache.signatures.return_value = {}
    cache.apply_root_scan.side_effect = apply
    scan_returning(mocker, result)
    job = scan_job()
    assert (job.met_roots, job.hardlinked) == (frozenset(), ())

    job.run(FakeControl())

    assert cache.apply_root_scan.call_args.kwargs["identities"] == {"a.rehu": "1:2"}
    assert job.met_roots == frozenset({met})
    assert job.hardlinked == (HardlinkedRecord(ROOT_ID, "a.rehu", ROOT_ID, "c.rehu"), across)
    job.reset()
    assert (job.met_roots, job.hardlinked) == (frozenset(), ())


def test_a_rescan_compares_against_the_cached_rows_and_reports_against_their_count(
    mocker: MockerFixture, cache: MagicMock
) -> None:
    """The root's rows are what the scan skips by, and how many there were is the total -- raised, not exceeded,
    when more turn up.

    **Test steps:**

    * make the cache hold two rows, and the scan report three records of progress
    * run the job
    * verify the scan was handed the rows, and the progress counted against two, then three
    """
    known = {"a.rehu": mocker.sentinel.a, "b.rehu": mocker.sentinel.b}
    cache.signatures.return_value = known
    scan_class = mocker.patch("rehuco_core.rehudb_jobs.CatalogRootScan")

    def scanning() -> RootScanResult:
        for done in (1, 2, 3):
            scan_class.call_args.kwargs["progress"](done)
        return RootScanResult(ROOT, RootScanOutcome.SCANNED)

    scan_class.return_value.scan.side_effect = scanning
    control = FakeControl()

    scan_job().run(control)

    cache.signatures.assert_called_once_with(ROOT_ID)
    assert scan_class.call_args.kwargs["known"] is known
    assert control.reports == [(0, 2), (1, 2), (2, 2), (3, 3)]


@mark.parametrize("outcome", [RootScanOutcome.OFFLINE, RootScanOutcome.WENT_OFFLINE])
def test_an_offline_root_keeps_its_rows(mocker: MockerFixture, cache: MagicMock, outcome: RootScanOutcome) -> None:
    """Nothing is applied; the root is marked, and the job still finishes, having touched no row -- not even the ones an
    earlier run of it did (#511).

    **Test steps:**

    * run a scan that touches a row, then run the same job again over a root that is offline
    * verify the second run applied nothing, marked the root unreachable, and left ``touched_rows`` empty
    """
    cache.signatures.return_value = {}
    cache.apply_root_scan.side_effect = touching(3)
    scan_class = scan_returning(mocker, RootScanResult(ROOT, RootScanOutcome.SCANNED))
    job = scan_job()
    job.run(FakeControl())
    cache.apply_root_scan.reset_mock()
    scan_class.return_value.scan.side_effect = None
    scan_class.return_value.scan.return_value = RootScanResult(ROOT, outcome)

    job.run(FakeControl())

    cache.apply_root_scan.assert_not_called()
    cache.mark_root_unreachable.assert_called_once_with(ROOT_ID)
    assert job.touched_rows == frozenset()


def test_a_scan_reads_through_its_coordinator_and_checkpoint(mocker: MockerFixture, cache: MagicMock) -> None:
    """The job's own stop protocol reaches every listing and every read.

    **Test steps:**

    * run a job over a coordinator of its own
    * verify the scan was built over the root, that coordinator and the job's own checkpoint
    """
    del cache
    scan_class = scan_returning(mocker, RootScanResult(ROOT, RootScanOutcome.SCANNED))
    coordinator = RenameCoordinator()
    job = ScanCatalogRootJob(CACHE, ROOT_ID, ROOT, coordinator=coordinator)

    job.run(FakeControl())

    assert scan_class.call_args.args == (ROOT,)
    assert scan_class.call_args.kwargs["coordinator"] is coordinator
    checkpoint = scan_class.call_args.kwargs["checkpoint"]
    assert (checkpoint.__self__, checkpoint.__name__) == (job, "checkpoint")


def test_a_retried_scan_reports_its_own_run(mocker: MockerFixture, cache: MagicMock) -> None:
    """Resetting drops the last scan's result along with the stop request.

    **Test steps:**

    * run a scan, then reset the job
    * verify it holds no result
    """
    del cache
    scan_returning(mocker, RootScanResult(ROOT, RootScanOutcome.SCANNED))
    job = scan_job()
    job.run(FakeControl())

    job.reset()

    assert job.result is None


def test_a_scan_that_names_nothing_refuses_to_run() -> None:
    """A job built bare and never restored says what it is missing rather than scanning nothing.

    **Test steps:**

    * run a job naming nothing, and one naming no root
    * verify each raises ``ValueError`` saying what is missing
    """
    with raises(ValueError, match="no folder"):
        ScanCatalogRootJob().run(FakeControl())
    with raises(ValueError, match="no root"):
        ScanCatalogRootJob(CACHE, root=ROOT).run(FakeControl())


def test_a_root_removal_with_no_cache_refuses_to_run() -> None:
    """There is no file to remove the root from.

    **Test steps:**

    * run a removal naming no cache
    * verify ``ValueError``
    """
    with raises(ValueError, match="no cache"):
        RemoveCatalogRootJob(None, ROOT_ID).run(FakeControl())


def test_a_scan_counts_resources_and_is_named_for_its_root() -> None:
    """What the queue reads off it.

    **Test steps:**

    * build a scan
    * verify its kind, progress unit, label, folder, interruptibility and validation
    """
    job = scan_job()

    assert job.kind == REHUDB_SCAN_KIND
    assert job.progress_unit == PROGRESS_UNIT_RESOURCES
    assert job.label == "Scan - library"
    assert job.source == ROOT
    assert job.safely_interruptible
    assert job.validate() is None


def test_a_scan_with_nothing_to_scan_says_so() -> None:
    """A job built bare, and never restored, cannot start.

    **Test steps:**

    * build a job naming nothing, and one naming no folder
    * verify what each says is missing
    """
    assert ScanCatalogRootJob().validate() == "This task names no catalog root."
    assert ScanCatalogRootJob(CACHE, ROOT_ID).validate() == "This task names no folder to scan."


def test_a_scan_survives_the_saved_queue() -> None:
    """Paths and ids, written down and read back.

    **Test steps:**

    * restore a scan from its saved state
    * verify its cache, root, folder and label
    """
    restored = DEFAULT_TASK_JOB_REGISTRY.create(REHUDB_SCAN_KIND, scan_job().capture_state())

    assert isinstance(restored, ScanCatalogRootJob)
    assert (restored.cache_path, restored.root_id, restored.source) == (CACHE, ROOT_ID, ROOT)
    assert restored.label == "Scan - library"


@mark.parametrize(
    "state",
    [
        {"cache": "", "root_id": str(ROOT_ID), "path": str(ROOT)},
        {"cache": str(CACHE), "root_id": "not a uuid", "path": str(ROOT)},
        {"cache": str(CACHE), "path": str(ROOT)},
        {"cache": str(CACHE), "root_id": str(ROOT_ID)},
    ],
)
def test_a_malformed_saved_scan_is_dropped(state: dict[str, str]) -> None:
    """The registry logs and drops a state that does not describe a runnable job.

    **Test steps:**

    * restore a scan from a state missing or misspelling one part
    * verify nothing is restored
    """
    assert DEFAULT_TASK_JOB_REGISTRY.create(REHUDB_SCAN_KIND, state) is None


# endregion

# region Removing a root


def test_removing_a_root_removes_it_from_the_cache(cache: MagicMock) -> None:
    """One step, one call.

    **Test steps:**

    * run a removal
    * verify the cache removed the root once, and the progress went from none to all
    """
    control = FakeControl()

    RemoveCatalogRootJob(CACHE, ROOT_ID, root_label="library").run(control)

    cache.remove_root.assert_called_once_with(ROOT_ID)
    assert control.reports == [(0, 1), (1, 1)]


def test_a_root_removal_survives_the_saved_queue() -> None:
    """Restored by kind, named as it was.

    **Test steps:**

    * restore a removal from its saved state
    * verify its class, cache, root and label, and that it is not safely interruptible
    """
    job = RemoveCatalogRootJob(CACHE, ROOT_ID, root_label="library")

    restored = DEFAULT_TASK_JOB_REGISTRY.create(REHUDB_REMOVE_ROOT_KIND, job.capture_state())

    assert isinstance(restored, RemoveCatalogRootJob)
    assert (restored.cache_path, restored.root_id, restored.label) == (CACHE, ROOT_ID, "Remove root - library")
    assert not restored.safely_interruptible


# endregion

# region Clearing a root


def test_clearing_a_root_clears_it_in_the_cache(cache: MagicMock) -> None:
    """One step, one call -- and the root is not removed (#717).

    **Test steps:**

    * run a clear
    * verify the cache cleared the root once, removed nothing, and the progress went from none to all
    """
    control = FakeControl()

    ClearCatalogRootJob(CACHE, ROOT_ID, root_label="library").run(control)

    cache.clear_root.assert_called_once_with(ROOT_ID)
    cache.remove_root.assert_not_called()
    assert control.reports == [(0, 1), (1, 1)]


def test_a_root_clear_with_no_cache_refuses_to_run() -> None:
    """There is no file to clear the root in.

    **Test steps:**

    * run a clear naming no cache
    * verify ``ValueError``
    """
    with raises(ValueError, match="no cache"):
        ClearCatalogRootJob(None, ROOT_ID).run(FakeControl())


def test_a_root_clear_survives_the_saved_queue() -> None:
    """Restored by kind, named as it was, and a kind of its own -- not a removal's.

    **Test steps:**

    * restore a clear from its saved state
    * verify its class, cache, root and label, that it is not safely interruptible, and that its kind is not the
      removal's
    """
    job = ClearCatalogRootJob(CACHE, ROOT_ID, root_label="library")

    restored = DEFAULT_TASK_JOB_REGISTRY.create(REHUDB_CLEAR_ROOT_KIND, job.capture_state())

    assert isinstance(restored, ClearCatalogRootJob)
    assert (restored.cache_path, restored.root_id, restored.label) == (CACHE, ROOT_ID, "Clear root - library")
    assert not restored.safely_interruptible
    assert REHUDB_CLEAR_ROOT_KIND != REHUDB_REMOVE_ROOT_KIND


def test_a_root_clear_runs_beside_the_scans_on_one_chain() -> None:
    """A clear queued before a scan runs first, because both take turns in the disk chain (#717).

    **Test steps:**

    * build a clear and a scan
    * verify they declare the same chain
    """
    assert ClearCatalogRootJob(CACHE, ROOT_ID).chain == scan_job().chain


# endregion


# region The root it names


@mark.parametrize(
    ("kind", "change"),
    [
        param(ScanCatalogRootJob, RootChange.CANCEL, id="a scan"),
        param(ClearCatalogRootJob, RootChange.CANCEL, id="a clear"),
        param(RemoveCatalogRootJob, RootChange.CONTINUE, id="a removal"),
    ],
)
def test_a_root_job_says_what_a_change_of_its_root_means(kind: type[CatalogRootJob], change: RootChange) -> None:
    """A scan and a clear of the old folder go, a removal goes on; each for its own catalog, before and after a
    restart (#772).

    **Test steps:**

    * restore a job of the kind from a state naming a root and a cache
    * verify what it says of that root, and that one naming no root says nothing
    """
    original = scan_job() if kind is ScanCatalogRootJob else kind(CACHE, ROOT_ID, root_label="library")
    restored = kind()
    assert restored.roots == ()

    restored.restore_state(original.capture_state())

    assert original.roots == restored.roots == (JobRoot(ROOT_ID, change, CACHE),)


# endregion
