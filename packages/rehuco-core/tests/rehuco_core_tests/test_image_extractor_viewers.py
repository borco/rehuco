"""Tests for what a viewer asks of the extractor beyond a scan (#804): an image's bytes, its full size though the store
has it, a working image of whatever size, and a rank that changes.

The packs, the one read slot and the askers are ``test_image_extractor``'s.
"""

from pathlib import Path

from pytest import fixture
from pytest_mock import MockerFixture
from rehuco_core import (
    ArchiveCache,
    Extraction,
    ImageAsker,
    ImageExtractor,
    PreviewStore,
    ReadRank,
    RenameCoordinator,
    image_extractor,
    scan_key,
)

from rehuco_core_tests.scan_images_helpers import HeldReads
from rehuco_core_tests.test_image_extractor import (  # noqa: F401  # pylint: disable=unused-import
    PACK,
    Answers,
    HeldDecodes,
    fixture_coordinator,
    fixture_extractor,
    fixture_job,
    fixture_one_slot,
    fixture_record,
    fixture_store,
    fixture_timer,
    fixture_viewer,
    images_of,
)


@fixture(name="stored")
def fixture_stored(record: Path, job: ImageAsker) -> None:
    """Have ``a.jpg`` in the store, its working image made at 16.

    :param record: the record.
    :param job: who asks for it.
    """
    answers = Answers()
    assert job.ask(images_of(record)[0], 16, answers)
    answers.next()


# region The bytes


def test_the_bytes_come_before_the_answer(record: Path, viewer: ImageAsker) -> None:
    """A viewer that draws the image itself gets its bytes as the archive holds them, whatever becomes of the decode.

    **Test steps:**

    * ask for an image's working image, its bytes wanted
    * verify the bytes came once, before the answer, and the working image with it
    """
    got: list[bytes] = []
    answers = Answers()

    def done(extraction: Extraction) -> None:
        """Pass the answer on, with what had been read by then."""
        assert got == [PACK["a.jpg"]]
        answers(extraction)

    viewer.ask(images_of(record)[0], 32, done, on_read=got.append)

    assert answers.next().image is not None
    assert len(got) == 1


def test_who_joins_after_the_read_gets_the_bytes_too(
    record: Path, job: ImageAsker, viewer: ImageAsker, mocker: MockerFixture
) -> None:
    """An image a scan is decoding is not read a second time for a viewer that wants its bytes.

    **Test steps:**

    * have a scan's image held as it is decoded, and a viewer ask for it with its bytes
    * verify the viewer has the bytes at once, and both are answered by the one read
    """
    decodes, fetched = HeldDecodes(mocker), mocker.spy(ArchiveCache, "fetch")
    entry, scan, view = images_of(record)[0], Answers(), Answers()
    got: list[bytes] = []
    job.ask(entry, 32, scan)
    decodes.begun.get(timeout=10)

    viewer.ask(entry, 32, view, on_read=got.append)

    assert got == [PACK["a.jpg"]]
    decodes.release()
    assert scan.next() == view.next()
    assert fetched.call_count == 1


# endregion

# region The full size


def test_the_full_size_is_read_though_the_store_has_the_image(
    record: Path, stored: None, store: PreviewStore, viewer: ImageAsker, mocker: MockerFixture
) -> None:
    """An image shown at its full size is read again and not decoded again: what the store has of it stays.

    **Test steps:**

    * ask for the bytes of an image the store has
    * verify they came, that nothing was decoded or changed, and that asking without them asks for nothing
    """
    del stored
    decoding = mocker.spy(image_extractor, "scan_image")
    entry, answers = images_of(record)[0], Answers()
    known = store.scan(scan_key(entry))
    got: list[bytes] = []

    assert not viewer.ask(entry, 16, answers)
    assert viewer.ask(entry, 16, answers, on_read=got.append, reread=True)

    answer = answers.next()
    assert (answer.image, answer.unreadable) == (None, None)
    assert got == [PACK["a.jpg"]]
    decoding.assert_not_called()
    assert store.scan(scan_key(entry)) == known


def test_the_full_size_of_a_new_image_leaves_its_working_image(
    record: Path, store: PreviewStore, viewer: ImageAsker
) -> None:
    """The one read serves both, when the store has nothing of the image yet.

    **Test steps:**

    * ask for the bytes of an image nobody has asked for
    * verify they came, and the store has its working image
    """
    entry, answers = images_of(record)[0], Answers()
    got: list[bytes] = []

    viewer.ask(entry, 32, answers, on_read=got.append, reread=True)

    assert answers.next().image is not None
    assert got == [PACK["a.jpg"]]
    assert store.working_image(scan_key(entry))


def test_a_full_view_goes_first_and_takes_its_thumbnail_along(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    record: Path,
    extractor: ImageExtractor,
    store: PreviewStore,
    coordinator: RenameCoordinator,
    viewer: ImageAsker,
    mocker: MockerFixture,
) -> None:
    """The image opened is read before every thumbnail, those asked for later too, and once when its thumbnail waits as
    well.

    **Test steps:**

    * hold a read, line up three thumbnails, open the first of them at full size, and ask for its size after it
    * verify it is read next and once, both its askers answered, then the newest of the others
    """
    reads, answers, full = HeldReads(mocker, "a.jpg"), Answers(), Answers()
    images = images_of(record)
    viewer.ask(images[0], 32, answers)
    reads.wait_for("a.jpg")
    with extractor.asker(store, coordinator, ReadRank.FULL_VIEW) as opened:
        viewer.ask(images[1], 32, answers)
        opened.ask(images[1], 32, full, on_read=lambda _: None, reread=True)
        viewer.ask(images[2], 32, answers)
        viewer.ask(images[3], 32, answers)

        reads.release("a.jpg")

        assert full.names(1) == ["b.jpg"]
        assert sorted(answers.names(4)) == sorted(PACK)
    assert reads.names == ["a.jpg", "b.jpg", "d.jpg", "c.jpg"]


def test_an_image_wanted_again_while_only_its_bytes_are_read(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    record: Path,
    stored: None,
    extractor: ImageExtractor,
    store: PreviewStore,
    coordinator: RenameCoordinator,
    job: ImageAsker,
) -> None:
    """A scan that wants another working image, asking as the bytes alone were just read, still gets it.

    **Test steps:**

    * have a viewer content with any size ask for the bytes of an image the store has, and a scan ask for the image at
      another size as the bytes come
    * verify the viewer was told of no image, and the scan of a new one
    """
    del stored
    entry, view, scan = images_of(record)[0], Answers(), Answers()

    def scan_too(_: bytes) -> None:
        """Have the scan ask as the bytes come."""
        job.ask(entry, 32, scan)

    with extractor.asker(store, coordinator, ReadRank.VIEWER, keeps_other_sizes=True) as viewer:
        viewer.ask(entry, 32, view, on_read=scan_too, reread=True)

        assert view.next().image is None
        image = scan.next().image
    assert image is not None and image.scan.made_for == 32


# endregion

# region Whoever asks


def test_a_viewer_is_content_with_a_working_image_of_another_size(
    record: Path, stored: None, extractor: ImageExtractor, store: PreviewStore, coordinator: RenameCoordinator
) -> None:
    """After the setting changed, a viewer has only the missing images made at the new size.

    **Test steps:**

    * ask at another size than the store has, as one who keeps other sizes, for a stored image and for a missing one
    * verify only the missing one was asked for
    """
    del stored
    answers = Answers()
    images = images_of(record)
    with extractor.asker(store, coordinator, ReadRank.VIEWER, keeps_other_sizes=True) as viewer:
        assert not viewer.ask(images[0], 32, answers)
        assert viewer.ask(images[1], 32, answers)
        assert answers.names(1) == ["b.jpg"]


def test_a_viewers_rank_changes_with_its_document(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    record: Path,
    extractor: ImageExtractor,
    store: PreviewStore,
    coordinator: RenameCoordinator,
    viewer: ImageAsker,
    mocker: MockerFixture,
) -> None:
    """What a viewer asks for after its document stopped being the active one waits behind the active one's.

    **Test steps:**

    * hold a read, have the active viewer ask, become another one, and ask again, then the new active viewer ask
    * verify the order they are read in
    """
    reads, answers = HeldReads(mocker, "a.jpg"), Answers()
    images = images_of(record)
    with extractor.asker(store, coordinator, ReadRank.VIEWER) as other:
        viewer.ask(images[0], 32, answers)
        reads.wait_for("a.jpg")
        viewer.rank, other.rank = ReadRank.VIEWER, ReadRank.ACTIVE_VIEWER
        viewer.ask(images[1], 32, answers)
        other.ask(images[2], 32, answers)
        viewer.ask(images[3], 32, answers)

        reads.release("a.jpg")

        answers.names(4)
    assert reads.names == ["a.jpg", "c.jpg", "d.jpg", "b.jpg"]


# endregion
