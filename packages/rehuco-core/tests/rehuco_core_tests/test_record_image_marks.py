"""Tests for the marks and favorites a record keeps for its images (#326, [[reference-images#layers]])."""

import json
from typing import Any, Final

from pytest import mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import (
    BlurClass,
    ImageMarks,
    ImageRegion,
    LockReasonKind,
    RedactionLayer,
    RedactionLayers,
    RedactionMode,
    RehuDocument,
    ScanKey,
    image_key_text,
    read_image_favorites,
    read_image_marks,
    set_image_favorite,
    set_image_marks,
)
from rehuco_core.rehu_parse_limits import MAX_FILE_BYTES, excessive_entry_reason

from rehuco_core_tests.test_rehu_document import FAKE_PATH, mock_writes, reference_images_doc

A: Final[ScanKey] = ("poses/a.jpg", 1, "ff", 0)
B: Final[ScanKey] = ("poses/b.jpg", 2, "ee", 0)
A_TEXT: Final = "poses/a.jpg:1:ff:0"
B_TEXT: Final = "poses/b.jpg:2:ee:0"


# region marks
def test_marks_are_saved_in_the_block_and_read_back(mocker: MockerFixture) -> None:
    """What is made by hand for an image is in the record, the same for every user.

    **Test steps:**

    * set an image's marks: Manual with a drawing, tags and a region; save, and open what was written
    * verify they read back, sit in the block's ``images``, and nothing is under ``users`` or in a sidecar
    """
    write, sidecar_write = mock_writes(mocker)
    area = ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9))
    marks = ImageMarks(
        xxh3="0123",
        mode=RedactionMode.MANUAL,
        layers=RedactionLayers().with_layer(BlurClass.MALE_GENITALS, RedactionLayer(True, (area,))),
        tags=("male",),
        regions=(ImageRegion.create((0, 0, 0.5, 0.5), ["hand"]),),
    )
    doc = reference_images_doc({}, FAKE_PATH)

    set_image_marks(doc, {A: marks})
    doc.save()

    saved = json.loads(write.call_args[0][1])
    assert list(saved["reference_images"]["images"]) == [A_TEXT]
    assert "users" not in saved["reference_images"]
    sidecar_write.assert_not_called()
    reopened = RehuDocument(saved, FAKE_PATH)
    assert read_image_marks(reopened) == {A: marks}
    assert not reopened.lock_reasons


def test_a_write_changes_the_images_it_is_given_alone() -> None:
    """Every other image's entry stays as it is stored, and so does a key of this one that is not known here.

    **Test steps:**

    * hold two images, each with an unknown key, and set new marks on one
    * verify its known keys are the new ones, its unknown one is kept, and the other image is untouched
    """
    other = {"skip": True, "later": {"x": 1}}
    doc = reference_images_doc({"images": {B_TEXT: other, A_TEXT: {"hidden": True, "later": 2}}})

    set_image_marks(doc, {A: ImageMarks(skip=True)})

    assert doc.active_field("images") == {A_TEXT: {"skip": True, "later": 2}, B_TEXT: other}


def test_an_image_left_with_nothing_loses_its_entry() -> None:
    """Taking back the last mark leaves no trace of it, but for a key not known here.

    **Test steps:**

    * blank two of three marked images, one of which has an unknown key
    * verify that one keeps it alone, the other is gone, and blanking the last entry takes the map
    """
    doc = reference_images_doc({"images": {A_TEXT: {"xxh3": "0", "skip": True}, B_TEXT: {"skip": True, "later": 2}}})

    set_image_marks(doc, {A: ImageMarks(xxh3="0"), B: ImageMarks()})

    assert doc.active_field("images") == {B_TEXT: {"later": 2}}

    lone = reference_images_doc({"images": {A_TEXT: {"skip": True}}})
    set_image_marks(lone, {A: ImageMarks()})
    assert "images" not in lone.active_block


def test_another_type_of_record_has_no_marks() -> None:
    """A tutorial's own ``images`` is not read as marks, and cannot be written as such.

    **Test steps:**

    * read and write marks and a favorite on a tutorial with an ``images`` field
    * verify nothing is read, each write is refused, the field is as it was, and it locks nothing
    """
    doc = RehuDocument({"core": {"type": "tutorial"}, "tutorial": {"images": {A_TEXT: {"skip": True}, "odd": 1}}})

    assert not read_image_marks(doc)
    assert not read_image_favorites(doc, "admin")
    with raises(ValueError):
        set_image_marks(doc, {A: ImageMarks()})
    with raises(ValueError):
        set_image_favorite(doc, "admin", A, True)
    assert doc.active_field("images") == {A_TEXT: {"skip": True}, "odd": 1}
    assert not doc.lock_reasons


def test_marks_are_carried_while_another_type_is_active(mocker: MockerFixture) -> None:
    """A record switched to another type keeps its images' marks as they are stored.

    **Test steps:**

    * save a tutorial whose inactive reference-images block has marks
    * verify the block is written as it was
    """
    write, _ = mock_writes(mocker)
    block = {"format_version": 5, "images": {A_TEXT: {"skip": True, "later": 1}}}
    doc = RehuDocument({"core": {"type": "tutorial"}, "tutorial": {}, "reference_images": block}, FAKE_PATH)

    doc.save()

    assert json.loads(write.call_args[0][1])["reference_images"] == block


@mark.parametrize(
    "images",
    [
        param([], id="a list"),
        param(None, id="null"),
        param({"a.jpg": {"skip": True}}, id="a bad key"),
        param({A_TEXT: {"skip": "yes"}, B_TEXT: {"skip": True}}, id="a bad entry"),
    ],
)
def test_marks_that_do_not_read_in_full_lock_the_record(images: Any) -> None:
    """What was made by hand is never saved over by a build that cannot read all of it.

    **Test steps:**

    * open a record with the map given
    * verify it is locked for ``images`` alone, and what does read is answered
    """
    doc = reference_images_doc({"images": images})

    assert [reason.kind for reason in doc.lock_reasons] == [LockReasonKind.INVALID_FIELD]
    assert doc.lock_reasons[0].message.startswith("images:")
    assert set(read_image_marks(doc)) <= {B}


def test_twenty_thousand_marked_images_are_within_the_caps(mocker: MockerFixture) -> None:
    """A record of a large pack, every image skipped, can be opened again: a save checks no cap.

    **Test steps:**

    * skip 20 000 images and save
    * verify what was written is within the byte cap and the entry cap
    """
    write, _ = mock_writes(mocker)
    doc = reference_images_doc({}, FAKE_PATH)
    keys = [(f"a folder of poses/pose {number:05}.jpg", 1_234_567, "0a1b2c3d", 0) for number in range(20_000)]

    set_image_marks(doc, {key: ImageMarks(xxh3="0123456789abcdef", skip=True) for key in keys})
    doc.save()

    text = write.call_args[0][1]
    assert len(text.encode()) < MAX_FILE_BYTES
    assert excessive_entry_reason(json.loads(text)) is None


# endregion


# region favorites
def test_a_favorite_is_its_users_alone() -> None:
    """Starring an image writes to one user, and another's are neither read nor changed.

    **Test steps:**

    * star and unstar images for one user, on a record where another has a favorite
    * verify each user's favorites after each step, and that nothing is in the block's own map
    """
    guest = {"images": {B_TEXT: {"favorite": True}}}
    doc = reference_images_doc({"format_version": 5, "users": {"guest": guest}})

    set_image_favorite(doc, "admin", A, True, xxh3="0123")

    assert read_image_favorites(doc, "admin") == {A}
    assert read_image_favorites(doc, "guest") == {B}
    assert doc.user_field("admin", "images") == {A_TEXT: {"xxh3": "0123", "favorite": True}}
    assert doc.user_field("guest", "images") == {B_TEXT: {"favorite": True}}
    assert "images" not in doc.active_block

    set_image_favorite(doc, "admin", A, False)

    assert not read_image_favorites(doc, "admin")
    assert doc.user_field("admin", "images") is None
    assert read_image_favorites(doc, "guest") == {B}


def test_unstarring_keeps_what_is_not_known_here() -> None:
    """A key of a user's entry this build does not know is kept, starred or not.

    **Test steps:**

    * unstar an image whose entry has an unknown key
    * verify the star alone is gone, and the image is no favorite
    """
    users = {"admin": {"images": {A_TEXT: {"favorite": True, "later": 1}}}}
    doc = reference_images_doc({"format_version": 5, "users": users})

    set_image_favorite(doc, "admin", A, False)

    assert doc.user_field("admin", "images") == {A_TEXT: {"later": 1}}
    assert not read_image_favorites(doc, "admin")


def test_favorites_that_do_not_read_in_full_lock_the_record() -> None:
    """The current user's favorites lock the record as the marks do, and another user's do not.

    **Test steps:**

    * open a record with a malformed favorite of the current user, then of another
    * verify the first is locked, with its good favorite still read, and the second is not
    """
    malformed = {"images": {A_TEXT: {"favorite": "yes"}, B_TEXT: {"favorite": True}}}

    own = reference_images_doc({"format_version": 5, "users": {"admin": malformed}})
    others = reference_images_doc({"format_version": 5, "users": {"guest": malformed}})

    assert [reason.kind for reason in own.lock_reasons] == [LockReasonKind.INVALID_FIELD]
    assert read_image_favorites(own, "admin") == {B}
    assert not others.lock_reasons


# endregion


def test_an_entry_is_named_by_the_images_key() -> None:
    """The names used above are the keys' own text.

    **Test steps:**

    * spell both keys
    * verify the texts
    """
    assert (image_key_text(A), image_key_text(B)) == (A_TEXT, B_TEXT)
