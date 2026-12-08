"""Tests for *Refresh License* as a job (#688, #705, #724, [[assets#licenses]]): that it writes the text of a license
that has none, checks the one a record keeps against the store's and flags it when the store changed it, never replaces
a text, writes a record once and only when something changed, and counts and survives what it cannot read or write.

Real records under ``tmp_path``, read and written through core; the store's reader is a stand-in answering by address.
"""

import datetime
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final
from unittest.mock import Mock

from borco_core import Presence
from pytest import LogCaptureFixture, fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_agent.scraping.library_site import StoreLicenseText, StoreOfflineError
from rehuco_agent.scraping.license_refresh_job import LicenseRecords, LicenseRefreshResult, RefreshLicenseJob
from rehuco_agent.scraping.protocols import FetchError
from rehuco_core import (
    AssetLicense,
    Catalog,
    JobCanceled,
    JobControl,
    LicenseTerms,
    LicenseTermsSet,
    RecordLockedError,
    Records,
    RehuDocument,
    license_terms_path,
    read_license_terms,
    write_license_terms,
)

pytestmark = mark.usefixtures("real_path_stat")

URL: Final = "https://example.com/eula"
OTHER_URL: Final = "https://example.com/other"
OLD_DAY: Final = datetime.date(2026, 3, 1)
NEW_DAY: Final = datetime.date(2026, 11, 25)
OLD_HASH: Final = "old-hash"
"""The hash of the store's text as a record first read it."""
NEW_HASH: Final = "new-hash"
"""The hash of the store's text today."""
STORE: Final = LicenseTerms("Standard License", URL, NEW_DAY, "# Terms\n\nUse freely.")
STORE_READ: Final = StoreLicenseText(STORE, NEW_HASH)
OLD: Final = LicenseTerms("Standard License", URL, OLD_DAY, "# Terms\n\nOlder wording.")
LICENSE_ID: Final = "fab-standard"
"""The license every record below is held under, unless a test gives it another beside."""
USER: Final = "admin"
JOB_MODULE: Final = "rehuco_agent.scraping.license_refresh_job"


# pylint: disable-next=too-many-arguments
def asset(
    tmp_path: Path,
    name: str,
    url: str | None = URL,
    terms: LicenseTerms | None = None,
    kind: str = "asset",
    *,
    original_hash: str | None = None,
    changed: bool = False,
) -> Path:
    """A record, with the license it states and a license file when given terms.

    :param tmp_path: the folder.
    :param name: the record's folder name.
    :param url: the address its one license states; no license at all for ``None``.
    :param terms: what the license file holds for that license; none made for ``None``.
    :param kind: the record's type.
    :param original_hash: the hash its entry holds of the text first read; none for ``None``.
    :param changed: whether its entry is flagged.
    :returns: the ``.rehu``.
    """
    path = tmp_path / name / "info.rehu"
    path.parent.mkdir()
    document = RehuDocument.new(path)
    document.core["type"] = kind
    document.title = name
    if url is not None:
        document.set_active_field("licenses", [AssetLicense(LICENSE_ID, url, original_hash, changed).to_data()])
    document.save()
    if terms is not None:
        keep_text(path, terms)
    return path


def entry(record: Path, license_id: str = LICENSE_ID) -> AssetLicense | None:
    """One license's entry as a record holds it on disk.

    :param record: the ``.rehu``.
    :param license_id: the license.
    :returns: the entry; ``None`` when the record holds no such license.
    """
    return next((held for held in RehuDocument.load(record).licenses if held.license == license_id), None)


def saved_text(record: Path, license_id: str = LICENSE_ID) -> LicenseTerms | None:
    """What a record's license file holds for one license.

    :param record: the ``.rehu``.
    :param license_id: the license.
    :returns: its text; ``None`` for no license file, or none for that license.
    """
    texts = read_license_terms(record)
    return None if texts is None else texts.get(license_id)


def keep_text(record: Path, terms: LicenseTerms, license_id: str = LICENSE_ID) -> None:
    """Write one license's text into a record's license file, keeping the others it holds.

    :param record: the ``.rehu``.
    :param terms: the text.
    :param license_id: the license.
    """
    write_license_terms(record, (read_license_terms(record) or LicenseTermsSet()).with_terms(license_id, terms))


def files(record: Path) -> tuple[bytes, bytes]:
    """A record's two files, byte for byte.

    :param record: the ``.rehu``.
    :returns: the ``.rehu``'s bytes and its license file's.
    """
    return record.read_bytes(), license_terms_path(record).read_bytes()


def reader(texts: dict[str, StoreLicenseText | Exception | None] | None = None) -> Mock:
    """What stands for the store: answers each address with its text, its failure, or none.

    :param texts: the answer for each address; :data:`STORE_READ` for :data:`URL` and nothing for others by default.
    :returns: the reader, a mock, so its calls can be read.
    """
    answers = {URL: STORE_READ} if texts is None else texts

    def read(url: str) -> StoreLicenseText | None:
        answer = answers.get(url)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return Mock(side_effect=read)


def refresh(
    records: list[Path], read_text: Callable[[str], StoreLicenseText | None] | None = None
) -> RefreshLicenseJob:
    """Run a refresh to its end.

    :param records: the selected records.
    :param read_text: the store's reader; the default answers :data:`STORE_READ` for :data:`URL`.
    :returns: the job, after its run.
    """
    job = RefreshLicenseJob(records, read_text if read_text is not None else reader(), username=USER)
    job.run(Mock(spec=JobControl))
    return job


def count(job: RefreshLicenseJob, result: LicenseRefreshResult) -> int:
    """How many licenses of records a result happened to.

    :param job: the job.
    :param result: the result.
    :returns: the count.
    """
    return job.results[result]


@fixture(name="control")
def fixture_control() -> Mock:
    """What a running job is handed.

    :returns: a stand-in for the engine's face, whose reports can be read.
    """
    return Mock(spec=JobControl)


# region what a refresh does with each license


def test_a_license_with_no_text_gets_the_stores_with_its_hash_as_the_original(tmp_path: Path) -> None:
    """**Test steps:**

    * refresh a record that states a license address and keeps no text
    * verify the license file holds the store's text, the entry the store's hash unflagged, and it is counted written
      and not among the changed records
    """
    record = asset(tmp_path, "a")

    job = refresh([record])

    assert saved_text(record) == STORE
    assert entry(record) == AssetLicense(LICENSE_ID, URL, NEW_HASH, False)
    assert count(job, LicenseRefreshResult.WRITTEN) == 1
    assert not job.changed_records


@mark.parametrize("url", [param(URL, id="read-from-the-store"), param(None, id="typed-for-the-item")])
@mark.parametrize("text", [param("", id="empty"), param(" \n\t\n", id="whitespace")])
def test_a_license_whose_text_is_blank_gets_the_stores_as_one_with_no_text(
    tmp_path: Path, url: str | None, text: str
) -> None:
    """A text that says nothing is no text (#725): it is neither the item's own nor an edit to flag.

    **Test steps:**

    * refresh a record whose kept terms are empty, or whitespace alone, with and without an address
    * verify the license file holds the store's text, the entry the store's hash unflagged, and it is counted written
    """
    record = asset(tmp_path, "a", terms=LicenseTerms("Standard License", url, OLD_DAY, text))

    job = refresh([record])

    assert saved_text(record) == STORE
    assert entry(record) == AssetLicense(LICENSE_ID, URL, NEW_HASH, False)
    assert count(job, LicenseRefreshResult.WRITTEN) == 1
    assert not job.changed_records


def test_a_text_whose_store_text_hashes_as_its_original_is_not_written(tmp_path: Path, mocker: MockerFixture) -> None:
    """**Test steps:**

    * refresh a record keeping an older text whose original hash is the store's today
    * verify it was not saved, neither of its files changed, and it is counted unchanged
    """
    record = asset(tmp_path, "a", terms=OLD, original_hash=NEW_HASH)
    before = files(record)
    save = mocker.spy(Records, "save")

    job = refresh([record])

    save.assert_not_called()
    assert files(record) == before
    assert count(job, LicenseRefreshResult.UNCHANGED) == 1


def test_a_text_the_store_changed_is_kept_and_flagged(tmp_path: Path, caplog: LogCaptureFixture) -> None:
    """The text an item was got under may be the one that still applies to it, so a refresh never replaces it.

    **Test steps:**

    * refresh two records keeping an older text of one license, the store's text hashing otherwise today
    * verify both keep their text, their entries are flagged with the original hash kept, the store was read once,
      both are the changed records and each has its line in the log
    """
    first = asset(tmp_path, "a", terms=OLD, original_hash=OLD_HASH)
    second = asset(tmp_path, "b", terms=OLD, original_hash=OLD_HASH)
    read_text = reader()

    with caplog.at_level(logging.INFO, logger=JOB_MODULE):
        job = refresh([first, second], read_text)

    assert saved_text(first) == saved_text(second) == OLD
    assert entry(first) == entry(second) == AssetLicense(LICENSE_ID, URL, OLD_HASH, True)
    read_text.assert_called_once_with(URL)
    assert job.changed_records == (first, second)
    assert count(job, LicenseRefreshResult.DIFFERENT) == 2
    for record in (first, second):
        assert f"{record}: the store's text of {LICENSE_ID} changed since it was read (2026-03-01)." in caplog.messages


def test_a_flag_already_set_is_not_written_again(tmp_path: Path, mocker: MockerFixture) -> None:
    """**Test steps:**

    * refresh a record already flagged, the store's text still hashing otherwise
    * verify it was not saved, neither of its files changed, and it is counted and listed as changed at the store
    """
    record = asset(tmp_path, "a", terms=OLD, original_hash=OLD_HASH, changed=True)
    before = files(record)
    save = mocker.spy(Records, "save")

    job = refresh([record])

    save.assert_not_called()
    assert files(record) == before
    assert job.changed_records == (record,)
    assert count(job, LicenseRefreshResult.DIFFERENT) == 1


def test_a_store_text_back_to_the_original_clears_the_flag(tmp_path: Path) -> None:
    """**Test steps:**

    * refresh a flagged record whose original hash is the store's today
    * verify the flag is cleared, the text kept, and it is counted unchanged and not listed
    """
    record = asset(tmp_path, "a", terms=OLD, original_hash=NEW_HASH, changed=True)

    job = refresh([record])

    assert entry(record) == AssetLicense(LICENSE_ID, URL, NEW_HASH, False)
    assert saved_text(record) == OLD
    assert not job.changed_records
    assert count(job, LicenseRefreshResult.UNCHANGED) == 1


def test_a_text_holding_no_hash_that_reads_as_the_store_s_takes_its_hash(tmp_path: Path) -> None:
    """An edited text, or one kept before the hash was, is checked by its text: one that reads as the store's but for
    its whitespace is the store's, as if never edited (#724).

    **Test steps:**

    * refresh a record keeping the store's text, laid out otherwise, whose entry holds no hash and a flag
    * verify the text is kept, the entry holds the store's hash unflagged, counted as matching, and left out of the
      records holding a changed text
    """
    kept = LicenseTerms("Standard License", URL, OLD_DAY, "# Terms\n\n\nUse   freely.\n")
    record = asset(tmp_path, "a", terms=kept, changed=True)

    job = refresh([record])

    assert saved_text(record) == kept
    assert entry(record) == AssetLicense(LICENSE_ID, URL, NEW_HASH, False)
    assert count(job, LicenseRefreshResult.MATCHED) == 1
    assert not job.changed_records


def test_a_text_holding_no_hash_that_differs_from_the_store_s_is_flagged_without_one(tmp_path: Path) -> None:
    """No hash can name an edited text, so a differing one is flagged with none, for the License Update to offer as
    a text of its own (#724).

    **Test steps:**

    * refresh a record keeping a text unlike the store's, whose entry holds no hash
    * verify the text is kept, the entry flagged with no hash, counted as edited, and the record among those holding a
      changed text
    """
    record = asset(tmp_path, "a", terms=OLD)

    job = refresh([record])

    assert saved_text(record) == OLD
    assert entry(record) == AssetLicense(LICENSE_ID, URL, None, True)
    assert count(job, LicenseRefreshResult.EDITED) == 1
    assert job.changed_records == (record,)


def test_terms_with_no_address_unlike_the_stores_are_the_items_own(tmp_path: Path) -> None:
    """Typed in for one item, terms that do not read as the store's are left as they are, neither flagged nor hashed.

    **Test steps:**

    * refresh a record whose kept terms have no ``url`` and are not the store's
    * verify both files are as they were, and it is counted as terms of its own
    """
    record = asset(tmp_path, "a", terms=LicenseTerms("Mine", None, OLD_DAY, "Only for this item."))
    before = files(record)

    job = refresh([record])

    assert files(record) == before
    assert count(job, LicenseRefreshResult.OWN) == 1
    assert not job.changed_records


def test_terms_with_no_address_that_read_as_the_stores_become_the_stores(tmp_path: Path) -> None:
    """A text typed or pasted in that is the store's, but for its whitespace, is a license like any other from then on
    (#725): it is kept as read from the store, with its address, and its entry holds the store's hash.

    **Test steps:**

    * refresh a record whose kept terms have no ``url`` and read as the store's, spaced otherwise
    * verify the record keeps the store's text with its address, its entry the store's hash, unflagged
    * verify it is counted as matching, and a second refresh changes neither file
    """
    record = asset(tmp_path, "a", terms=LicenseTerms("Mine", None, OLD_DAY, "#  Terms\n\n\nUse   freely.\n"))

    job = refresh([record])

    assert saved_text(record) == STORE
    assert entry(record) == AssetLicense(LICENSE_ID, URL, NEW_HASH, False)
    assert count(job, LicenseRefreshResult.MATCHED) == 1
    assert not job.changed_records
    before = files(record)
    assert count(refresh([record]), LicenseRefreshResult.UNCHANGED) == 1
    assert files(record) == before


def test_a_record_that_states_no_license_has_no_text_to_refresh(tmp_path: Path) -> None:
    """**Test steps:**

    * refresh an asset holding no license
    * verify nothing was read or written, and it is counted as having no text to read
    """
    record = asset(tmp_path, "a", url=None)
    read_text = reader()

    job = refresh([record], read_text)

    read_text.assert_not_called()
    assert not license_terms_path(record).exists()
    assert count(job, LicenseRefreshResult.NO_TEXT) == 1


def test_an_address_no_reader_knows_leaves_every_record_stating_it_as_it_is(tmp_path: Path) -> None:
    """**Test steps:**

    * refresh two records stating an address the reader answers nothing for
    * verify no license file was made and both are counted as having no text to read, the address asked for once
    """
    records = [asset(tmp_path, "a", url=OTHER_URL), asset(tmp_path, "b", url=OTHER_URL)]
    read_text = reader()

    job = refresh(records, read_text)

    read_text.assert_called_once_with(OTHER_URL)
    assert not any(license_terms_path(record).exists() for record in records)
    assert count(job, LicenseRefreshResult.NO_TEXT) == 2


def test_a_record_that_is_not_an_asset_is_left_out(tmp_path: Path) -> None:
    """**Test steps:**

    * refresh a tutorial
    * verify it is counted as no asset, and nothing was read
    """
    record = asset(tmp_path, "a", kind="tutorial")
    read_text = reader()

    job = refresh([record], read_text)

    read_text.assert_not_called()
    assert count(job, LicenseRefreshResult.NOT_ASSET) == 1


def test_a_record_selected_twice_is_refreshed_once(tmp_path: Path) -> None:
    """**Test steps:**

    * refresh a record named twice
    * verify it is counted once
    """
    record = asset(tmp_path, "a")

    job = refresh([record, record])

    assert count(job, LicenseRefreshResult.WRITTEN) == 1


def test_each_license_of_a_record_is_settled_on_its_own_in_one_write(tmp_path: Path, mocker: MockerFixture) -> None:
    """A record of three licenses: one the store changed, one with no text and one stating no address (#705).

    **Test steps:**

    * save a record keeping an older Standard text, a second license with none, and a third with no url
    * refresh it
    * verify the first is flagged with its text kept, the second got the store's text and hash under its own id, the
      third counted as having no text to read, and the record was saved once
    """
    other = StoreLicenseText(LicenseTerms("Other License", OTHER_URL, NEW_DAY, "Other terms."), "other-hash")
    record = asset(tmp_path, "a", terms=OLD)
    document = RehuDocument.load(record)
    document.set_active_field(
        "licenses",
        [
            AssetLicense(LICENSE_ID, URL, OLD_HASH).to_data(),
            {"license": "other", "url": OTHER_URL},
            {"license": "fab-ue-only"},
        ],
    )
    document.save()
    save = mocker.spy(Records, "save")

    job = refresh([record], reader({URL: STORE_READ, OTHER_URL: other}))

    assert saved_text(record) == OLD
    assert entry(record) == AssetLicense(LICENSE_ID, URL, OLD_HASH, True)
    assert saved_text(record, "other") == other.terms
    assert entry(record, "other") == AssetLicense("other", OTHER_URL, "other-hash", False)
    assert saved_text(record, "fab-ue-only") is None
    assert (count(job, LicenseRefreshResult.DIFFERENT), count(job, LicenseRefreshResult.WRITTEN)) == (1, 1)
    assert count(job, LicenseRefreshResult.NO_TEXT) == 1
    assert save.call_count == 1


# endregion

# region what it survives


def test_a_store_that_does_not_answer_costs_the_records_of_that_license_and_no_other(tmp_path: Path) -> None:
    """**Test steps:**

    * refresh a record of a license whose store does not answer, and one of a license that reads
    * verify the first is counted as unanswered and left without a text, and the second was written
    """
    down, fine = asset(tmp_path, "a", url=OTHER_URL), asset(tmp_path, "b")

    job = refresh([down, fine], reader({OTHER_URL: StoreOfflineError("no network"), URL: STORE_READ}))

    assert count(job, LicenseRefreshResult.UNANSWERED) == 1
    assert not license_terms_path(down).exists()
    assert saved_text(fine) == STORE


def test_a_text_that_cannot_be_read_costs_its_records_and_nothing_else(tmp_path: Path) -> None:
    """**Test steps:**

    * refresh a record whose license's text is no text, and another of a license that reads
    * verify the first is counted as unanswered and the second was written
    """
    broken, fine = asset(tmp_path, "a", url=OTHER_URL), asset(tmp_path, "b")

    job = refresh([broken, fine], reader({OTHER_URL: FetchError("not JSON"), URL: STORE_READ}))

    assert count(job, LicenseRefreshResult.UNANSWERED) == 1
    assert not license_terms_path(broken).exists()
    assert saved_text(fine) == STORE


@mark.parametrize(
    "break_record",
    [
        lambda record: license_terms_path(record).write_text("no header", encoding="utf-8"),
        lambda record: record.write_text("{not json", encoding="utf-8"),
        lambda record: record.write_text(
            record.read_text(encoding="utf-8").replace(f'"url": "{URL}"', f'"url": "{URL}", "original_hash": "x"'),
            encoding="utf-8",
        ),
    ],
    ids=["license-file-with-no-header", "not-a-record", "a-hash-with-no-flag"],
)
def test_a_record_that_cannot_be_read_is_counted_and_left_and_the_rest_go_on(
    tmp_path: Path, break_record: Callable[[Path], Any]
) -> None:
    """A malformed entry locks its record (#724): a hash and a flag go together or not at all.

    **Test steps:**

    * break one record, and refresh it with a good one
    * verify it is counted unreadable and its ``.rehu`` is as it was, and the good one was written
    """
    bad = asset(tmp_path, "a", terms=OLD)
    break_record(bad)
    before = bad.read_bytes()
    good = asset(tmp_path, "b")

    job = refresh([bad, good])

    assert count(job, LicenseRefreshResult.UNREADABLE) == 1
    assert bad.read_bytes() == before
    assert saved_text(good) == STORE


def test_a_record_on_a_share_that_does_not_answer_is_counted_offline(tmp_path: Path, mocker: MockerFixture) -> None:
    """**Test steps:**

    * make reading a record fail as a share that went away does
    * refresh it
    * verify it is counted offline, not unreadable
    """
    record = asset(tmp_path, "a")
    mocker.patch(f"{JOB_MODULE}.RehuDocument.load_with_text", side_effect=OSError("the network name is gone"))
    mocker.patch(f"{JOB_MODULE}.presence_of", return_value=Presence.OFFLINE)

    job = refresh([record])

    assert count(job, LicenseRefreshResult.OFFLINE) == 1
    assert count(job, LicenseRefreshResult.UNREADABLE) == 0


def failing_save(mocker: MockerFixture, failing: Path, error: Callable[[Path], Exception]) -> None:
    """Make the save of one record fail, and every other save as it is.

    :param mocker: pytest-mock fixture.
    :param failing: the record whose save fails.
    :param error: what it raises, made from the record.
    """
    real_save = Records.save

    def save(self: Records, key: Any, *args: Any, **kwargs: Any) -> Any:
        if key.path == failing:
            raise error(failing)
        return real_save(self, key, *args, **kwargs)

    mocker.patch.object(Records, "save", autospec=True, side_effect=save)


@mark.parametrize(
    ("error", "result"),
    [
        (lambda record: RecordLockedError(record, None), LicenseRefreshResult.LOCKED),
        (lambda record: PermissionError("denied"), LicenseRefreshResult.UNREADABLE),
    ],
    ids=["locked", "disk-error"],
)
def test_a_record_that_cannot_be_written_is_counted_as_why_and_the_rest_go_on(
    tmp_path: Path, mocker: MockerFixture, error: Callable[[Path], Exception], result: LicenseRefreshResult
) -> None:
    """**Test steps:**

    * make the save of one record fail: locked by someone else, or as a disk fails
    * refresh it and a free one
    * verify the first is counted as why and not as written, its license file never made, and the other was written
    """
    failing, free = asset(tmp_path, "a"), asset(tmp_path, "b")
    failing_save(mocker, failing, error)

    job = refresh([failing, free])

    assert count(job, result) == 1
    assert count(job, LicenseRefreshResult.WRITTEN) == 1
    assert not license_terms_path(failing).exists()
    assert saved_text(free) == STORE


def test_a_record_written_between_its_read_and_its_save_is_not_written_over(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """The save is checked against the version read: what someone wrote meanwhile stays.

    **Test steps:**

    * make someone else rename the record just before its save lands
    * refresh it
    * verify their title is kept, no license file was made, and it is counted changed meanwhile, not written
    """
    record = asset(tmp_path, "a")
    real_save = Records.save

    def save(self: Records, *args: Any, **kwargs: Any) -> Any:
        other = RehuDocument.load(record)
        other.title = "Renamed meanwhile"
        other.save()
        return real_save(self, *args, **kwargs)

    mocker.patch.object(Records, "save", autospec=True, side_effect=save)

    job = refresh([record])

    assert RehuDocument.load(record).title == "Renamed meanwhile"
    assert not license_terms_path(record).exists()
    assert count(job, LicenseRefreshResult.CHANGED) == 1
    assert count(job, LicenseRefreshResult.WRITTEN) == 0


def test_a_license_whose_address_changed_while_the_store_was_read_is_left_as_it_is(tmp_path: Path) -> None:
    """**Test steps:**

    * have the store's reader change the record's license address while it answers
    * verify the record keeps the new address and no text, and it is counted changed meanwhile
    """
    record = asset(tmp_path, "a")

    def read(url: str) -> StoreLicenseText:
        del url
        document = RehuDocument.load(record)
        document.set_active_field("licenses", [{"license": LICENSE_ID, "url": OTHER_URL}])
        document.save()
        return STORE_READ

    job = refresh([record], read)

    assert entry(record) == AssetLicense(LICENSE_ID, OTHER_URL)
    assert not license_terms_path(record).exists()
    assert count(job, LicenseRefreshResult.CHANGED) == 1


def test_a_text_written_while_the_store_was_read_is_checked_not_written_over(tmp_path: Path) -> None:
    """Someone else's text, put there while the store was being read, is not a license with none.

    **Test steps:**

    * have the store's reader write a text for the record while it answers
    * verify the record keeps the other writer's text, checked by its text: flagged with no hash, as it differs
    """
    record = asset(tmp_path, "a")

    def read(url: str) -> StoreLicenseText:
        del url
        keep_text(record, OLD)
        return STORE_READ

    job = refresh([record], read)

    assert saved_text(record) == OLD
    assert entry(record) == AssetLicense(LICENSE_ID, URL, None, True)
    assert count(job, LicenseRefreshResult.EDITED) == 1


def test_a_text_typed_while_the_store_was_read_is_kept_as_the_items_own(tmp_path: Path) -> None:
    """**Test steps:**

    * have the store's reader type a text of the record's own while it answers
    * verify the record keeps it, its entry no hash, and it is counted as terms of its own
    """
    record = asset(tmp_path, "a")
    own = LicenseTerms("Mine", None, OLD_DAY, "Typed meanwhile.")

    def read(url: str) -> StoreLicenseText:
        del url
        keep_text(record, own)
        return STORE_READ

    job = refresh([record], read)

    assert saved_text(record) == own
    assert entry(record) == AssetLicense(LICENSE_ID, URL)
    assert count(job, LicenseRefreshResult.OWN) == 1


def test_a_record_gone_while_the_store_was_read_gets_no_stray_file(tmp_path: Path) -> None:
    """**Test steps:**

    * have the store's reader delete the record while it answers
    * verify no license file was made beside the vanished record, and it is counted as gone
    """
    record = asset(tmp_path, "a")

    def read(url: str) -> StoreLicenseText:
        del url
        record.unlink()
        return STORE_READ

    job = refresh([record], read)

    assert not license_terms_path(record).exists()
    assert count(job, LicenseRefreshResult.GONE) == 1


def test_a_record_gone_just_before_its_save_is_not_recreated(tmp_path: Path, mocker: MockerFixture) -> None:
    """**Test steps:**

    * make the record vanish between its second read and its save
    * verify it was not recreated, and it is counted as gone
    """
    record = asset(tmp_path, "a")
    real_open = LicenseRecords.open
    calls = 0

    def vanishing_open(self: LicenseRecords, path: Path) -> Any:
        nonlocal calls
        calls += 1
        opened = real_open(self, path)
        if calls == 2:
            path.unlink()
        return opened

    mocker.patch.object(LicenseRecords, "open", autospec=True, side_effect=vanishing_open)

    job = refresh([record])

    assert not record.exists()
    assert not license_terms_path(record).exists()
    assert count(job, LicenseRefreshResult.GONE) == 1


def test_a_cancel_stops_the_run_before_the_next_record(tmp_path: Path) -> None:
    """**Test steps:**

    * ask a job to cancel and run it
    * verify it unwinds and wrote nothing
    """
    record = asset(tmp_path, "a")
    job = RefreshLicenseJob([record], reader(), username=USER)
    job.cancel()

    with raises(JobCanceled):
        job.run(Mock(spec=JobControl))

    assert not license_terms_path(record).exists()


# endregion

# region what it says


def test_a_run_says_what_it_did_in_one_line_and_whether_anything_needs_a_look(tmp_path: Path) -> None:
    """**Test steps:**

    * verify a job that has not run says nothing
    * refresh one record to write and one the store changed
    * verify the line counts both in order and is not clean
    * refresh only a record that is already current and verify the line is clean
    """
    job = RefreshLicenseJob([], reader(), username=USER)
    assert job.outcome is None
    written, differing = asset(tmp_path, "a"), asset(tmp_path, "b", terms=OLD, original_hash=OLD_HASH)

    mixed = refresh([written, differing])
    current = refresh([written])

    assert mixed.outcome is not None
    assert (mixed.outcome.summary, mixed.outcome.clean) == ("1 written, 1 changed at the store", False)
    assert current.outcome is not None
    assert (current.outcome.summary, current.outcome.clean) == ("1 unchanged", True)


def test_progress_is_reported_over_the_records_the_addresses_and_the_checks(tmp_path: Path, control: Mock) -> None:
    """**Test steps:**

    * run a refresh of a record that is no asset and one that is written
    * verify the engine was told each record read, then the one address, then the one check, to a total that grows
      once the addresses are known
    """
    records = [asset(tmp_path, "a", kind="tutorial"), asset(tmp_path, "b")]
    job = RefreshLicenseJob(records, reader(), username=USER)

    job.run(control)

    assert [call.args for call in control.report.call_args_list] == [(1, 2), (2, 2), (3, 4), (4, 4)]


@mark.parametrize(("records", "label"), [(1, "Refresh License - 1 record"), (2, "Refresh License - 2 records")])
def test_the_label_counts_the_records(tmp_path: Path, records: int, label: str) -> None:
    """**Test steps:**

    * build a job over one record and over two
    * verify the label says how many
    """
    paths = [tmp_path / f"{index}.rehu" for index in range(records)]

    assert RefreshLicenseJob(paths, reader(), username=USER).label == label


def test_each_record_written_is_read_into_the_catalog_and_its_row_kept(tmp_path: Path) -> None:
    """What the License Update finds through the cache is current once the refresh ends, not once the file notifier
    catches up (#724).

    **Test steps:**

    * refresh three records over a stand-in catalog: one written, one flagged, one already current
    * verify the catalog read the two written, each right after its save, and the job keeps their rows
    """
    written, flagged = asset(tmp_path, "a"), asset(tmp_path, "b", terms=OLD, original_hash=OLD_HASH)
    current = asset(tmp_path, "c", terms=OLD, original_hash=NEW_HASH)
    catalog = Mock(spec=Catalog)
    catalog.reread.side_effect = lambda paths: {{written: 1, flagged: 2}[paths[0]]}
    job = RefreshLicenseJob([written, flagged, current], reader(), username=USER, catalog=catalog)

    job.run(Mock(spec=JobControl))

    assert catalog.reread.call_args_list == [(([written],),), (([flagged],),)]
    assert job.touched_rows == {1, 2}


def test_a_reset_forgets_what_the_last_run_found(tmp_path: Path) -> None:
    """**Test steps:**

    * run a job over a stand-in catalog that finds a changed text, then reset it
    * verify nothing is left of its changed records, its rows or its counts
    """
    catalog = Mock(spec=Catalog)
    catalog.reread.return_value = {1}
    job = RefreshLicenseJob(
        [asset(tmp_path, "a", terms=OLD, original_hash=OLD_HASH)], reader(), username=USER, catalog=catalog
    )
    job.run(Mock(spec=JobControl))
    assert job.changed_records and job.touched_rows

    job.reset()

    assert not job.changed_records
    assert not job.touched_rows
    assert job.outcome is None


# endregion
