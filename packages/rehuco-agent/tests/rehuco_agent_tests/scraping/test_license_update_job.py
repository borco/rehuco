"""Tests for the License Update as a job (#724, [[assets#licenses]]): that the store's text replaces the old one in each
chosen record still holding the original it was shown, flagged, with the store's hash as its new original, and that a
record changed meanwhile, locked or out of reach is counted and left.

Real records under ``tmp_path``, read and written through core; the store's reader is a stand-in answering by address.
"""

from pathlib import Path
from unittest.mock import Mock

from borco_core import Presence
from pytest import mark, raises
from pytest_mock import MockerFixture
from rehuco_agent.scraping.library_site import StoreOfflineError
from rehuco_agent.scraping.license_refresh_job import LicenseRefreshResult
from rehuco_agent.scraping.license_update_job import LicenseInstance, UpdateLicenseJob
from rehuco_agent.scraping.protocols import FetchError
from rehuco_core import AssetLicense, Catalog, JobCanceled, JobControl, LicenseTerms, RecordLockedError

from rehuco_agent_tests.scraping.test_license_refresh_job import (
    JOB_MODULE,
    LICENSE_ID,
    NEW_HASH,
    OLD,
    OLD_DAY,
    OLD_HASH,
    STORE,
    URL,
    USER,
    asset,
    entry,
    failing_save,
    files,
    keep_text,
    reader,
    saved_text,
)

pytestmark = mark.usefixtures("real_path_stat")


def flagged(tmp_path: Path, name: str) -> Path:
    """A record holding an old text the store changed, flagged as a refresh leaves it.

    :param tmp_path: the folder.
    :param name: the record's folder name.
    :returns: the ``.rehu``.
    """
    return asset(tmp_path, name, terms=OLD, original_hash=OLD_HASH, changed=True)


def update(records: tuple[Path, ...], read_text: Mock | None = None) -> UpdateLicenseJob:
    """Run an update of one old text to its end.

    :param records: the records chosen as holding :data:`OLD_HASH`.
    :param read_text: the store's reader; the default answers :data:`STORE_READ` for :data:`URL`.
    :returns: the job, after its run.
    """
    job = UpdateLicenseJob([LicenseInstance(LICENSE_ID, URL, OLD_HASH, records)], read_text or reader(), username=USER)
    job.run(Mock(spec=JobControl))
    return job


def test_each_record_updated_is_read_into_the_catalog_and_a_skipped_one_is_not(tmp_path: Path) -> None:
    """**Test steps:**

    * update a flagged record and one no longer flagged, over a stand-in catalog
    * verify the catalog read only the updated one, and the job keeps its row
    """
    updated = flagged(tmp_path, "a")
    skipped = asset(tmp_path, "b", terms=OLD, original_hash=OLD_HASH)
    catalog = Mock(spec=Catalog)
    catalog.reread.return_value = {3}
    job = UpdateLicenseJob(
        [LicenseInstance(LICENSE_ID, URL, OLD_HASH, (updated, skipped))], reader(), username=USER, catalog=catalog
    )

    job.run(Mock(spec=JobControl))

    catalog.reread.assert_called_once_with([updated])
    assert job.touched_rows == {3}


def test_each_chosen_record_takes_the_stores_text_and_hash_unflagged(tmp_path: Path) -> None:
    """**Test steps:**

    * update two flagged records holding one old text, the store read once
    * verify both keep the store's text now, their entries its hash unflagged, and the run says it updated two
    """
    first, second = flagged(tmp_path, "a"), flagged(tmp_path, "b")
    read_text = reader()

    job = update((first, second), read_text)

    read_text.assert_called_once_with(URL)
    assert saved_text(first) == saved_text(second) == STORE
    assert entry(first) == entry(second) == AssetLicense(LICENSE_ID, URL, NEW_HASH, False)
    assert job.outcome is not None
    assert (job.outcome.summary, job.outcome.clean) == ("2 updated", True)


def test_an_edited_text_takes_the_stores_only_while_it_is_the_text_shown_flagged(tmp_path: Path) -> None:
    """An edited text holds no hash, so it is told by its text: one edited again since is another text, whether the
    edit left it unflagged or a refresh flagged it again meanwhile (#724).

    **Test steps:**

    * update three records shown holding one edited text with no hash: one still holding it, flagged; one edited
      since, no longer flagged; one edited since and flagged again
    * verify the first keeps the store's text now, its entry the store's hash unflagged
    * verify the other two are as they were, counted changed meanwhile
    """
    again = LicenseTerms("Standard License", URL, OLD_DAY, "Edited once more.")
    edited = asset(tmp_path, "a", terms=OLD, changed=True)
    since = asset(tmp_path, "b", terms=OLD)
    flagged_again = asset(tmp_path, "c", terms=again, changed=True)
    before = files(since), files(flagged_again)
    shown = " ".join(OLD.text.split())

    job = UpdateLicenseJob(
        [LicenseInstance(LICENSE_ID, URL, None, (edited, since, flagged_again), shown)], reader(), username=USER
    )
    job.run(Mock(spec=JobControl))

    assert saved_text(edited) == STORE
    assert entry(edited) == AssetLicense(LICENSE_ID, URL, NEW_HASH, False)
    assert (files(since), files(flagged_again)) == before
    assert job.results[LicenseRefreshResult.CHANGED] == 2


def test_two_old_texts_of_one_license_read_its_store_once(tmp_path: Path) -> None:
    """**Test steps:**

    * update two instances of one license: records holding two different old texts
    * verify the store was read once and every record updated
    """
    first = flagged(tmp_path, "a")
    second = asset(tmp_path, "b", terms=OLD, original_hash="older-hash", changed=True)
    read_text = reader()
    job = UpdateLicenseJob(
        [
            LicenseInstance(LICENSE_ID, URL, OLD_HASH, (first,)),
            LicenseInstance(LICENSE_ID, URL, "older-hash", (second,)),
        ],
        read_text,
        username=USER,
    )

    job.run(Mock(spec=JobControl))

    read_text.assert_called_once_with(URL)
    assert job.results[LicenseRefreshResult.UPDATED] == 2


@mark.parametrize(
    ("original_hash", "changed", "terms"),
    [
        (OLD_HASH, False, OLD),
        (NEW_HASH, True, OLD),
        (OLD_HASH, True, LicenseTerms("Mine", None, OLD_DAY, "Typed since.")),
    ],
    ids=["no-longer-flagged", "another-original", "typed-since"],
)
def test_a_record_that_no_longer_holds_the_text_shown_is_left_as_it_is(
    tmp_path: Path, original_hash: str, changed: bool, terms: LicenseTerms
) -> None:
    """The user decided about the text they were shown, not about whatever is there now.

    **Test steps:**

    * make a chosen record hold something else: checked again, updated already, or a text typed since
    * update it
    * verify both its files are as they were and it is counted changed meanwhile
    """
    record = asset(tmp_path, "a", terms=terms, original_hash=original_hash, changed=changed)
    before = files(record)

    job = update((record,))

    assert files(record) == before
    assert job.results[LicenseRefreshResult.CHANGED] == 1
    assert job.outcome is not None and not job.outcome.clean


def test_a_record_that_lost_its_text_or_its_license_is_left_as_it_is(tmp_path: Path) -> None:
    """**Test steps:**

    * choose a flagged record whose text was removed since, and one stating another address
    * update them
    * verify neither was given the store's text, and both are counted changed meanwhile
    """
    no_text = asset(tmp_path, "a", original_hash=OLD_HASH, changed=True)
    elsewhere = asset(tmp_path, "b", url="https://example.com/other", terms=OLD, original_hash=OLD_HASH, changed=True)

    job = update((no_text, elsewhere))

    assert saved_text(no_text) is None
    assert saved_text(elsewhere) == OLD
    assert job.results[LicenseRefreshResult.CHANGED] == 2


def test_the_update_replaces_its_license_s_text_alone(tmp_path: Path) -> None:
    """**Test steps:**

    * keep a text of another license beside the flagged one
    * update the flagged one
    * verify the other license's text is as it was
    """
    other = LicenseTerms("Other License", "https://example.com/other", OLD_DAY, "Other terms.")
    record = flagged(tmp_path, "a")
    keep_text(record, other, "other")

    update((record,))

    assert saved_text(record) == STORE
    assert saved_text(record, "other") == other


@mark.parametrize("failure", [StoreOfflineError("no network"), FetchError("not JSON"), None])
def test_a_store_text_that_cannot_be_read_updates_nothing(tmp_path: Path, failure: Exception | None) -> None:
    """**Test steps:**

    * update a record while the store does not answer, answers no text, or states none there
    * verify the record is as it was and counted as its text not read
    """
    record = flagged(tmp_path, "a")
    before = files(record)

    job = update((record,), reader({URL: failure}))

    assert files(record) == before
    assert job.results[LicenseRefreshResult.UNANSWERED] == 1


def test_a_locked_record_is_counted_and_the_rest_are_updated(tmp_path: Path, mocker: MockerFixture) -> None:
    """**Test steps:**

    * make one record's save meet someone else's lock
    * update it and a free one
    * verify the first keeps its old text and is counted locked, and the other was updated
    """
    locked, free = flagged(tmp_path, "a"), flagged(tmp_path, "b")
    failing_save(mocker, locked, lambda record: RecordLockedError(record, None))

    job = update((locked, free))

    assert saved_text(locked) == OLD
    assert saved_text(free) == STORE
    assert (job.results[LicenseRefreshResult.LOCKED], job.results[LicenseRefreshResult.UPDATED]) == (1, 1)


def test_a_record_out_of_reach_is_counted_offline_or_gone(tmp_path: Path, mocker: MockerFixture) -> None:
    """**Test steps:**

    * choose a record that was deleted, and one on a share that does not answer
    * update them
    * verify one is counted gone and the other offline
    """
    gone = flagged(tmp_path, "a")
    gone.unlink()
    offline = flagged(tmp_path, "b")
    mocker.patch(f"{JOB_MODULE}.presence_of", return_value=Presence.OFFLINE)
    real_open = UpdateLicenseJob._open  # pylint: disable=protected-access

    def unreachable(self: UpdateLicenseJob, record: Path) -> object:
        if record == offline:
            self._unreachable(record, OSError("the network name is gone"))  # pylint: disable=protected-access
            return None
        return real_open(self, record)

    mocker.patch.object(UpdateLicenseJob, "_open", autospec=True, side_effect=unreachable)

    job = update((gone, offline))

    assert (job.results[LicenseRefreshResult.GONE], job.results[LicenseRefreshResult.OFFLINE]) == (1, 1)


def test_progress_label_and_cancel(tmp_path: Path) -> None:
    """**Test steps:**

    * build an update of two records and verify its label counts them
    * run it and verify the engine was told each record done
    * ask a fresh one to cancel and verify it unwinds having written nothing
    """
    records = (flagged(tmp_path, "a"), flagged(tmp_path, "b"))
    job = UpdateLicenseJob([LicenseInstance(LICENSE_ID, URL, OLD_HASH, records)], reader(), username=USER)
    control = Mock(spec=JobControl)
    assert job.label == "Update License - 2 records"

    job.run(control)
    canceled = UpdateLicenseJob([LicenseInstance(LICENSE_ID, URL, OLD_HASH, records)], reader(), username=USER)
    canceled.cancel()

    assert [call.args for call in control.report.call_args_list] == [(1, 2), (2, 2)]
    with raises(JobCanceled):
        canceled.run(Mock(spec=JobControl))
