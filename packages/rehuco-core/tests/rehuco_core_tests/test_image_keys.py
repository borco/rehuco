"""Tests for the text an image's key has in a record (#326, [[reference-images#image-identity]])."""

from pytest import mark, param, raises
from rehuco_core import ScanKey, image_key_text, parse_image_key


@mark.parametrize(
    ("key", "text"),
    [
        param(("poses/a.jpg", 1234, "0a1b2c3d", 0), "poses/a.jpg:1234:0a1b2c3d:0", id="member"),
        param(("a.jpg", 1234, "", 1766000000000000000), "a.jpg:1234::1766000000000000000", id="loose image"),
        param(("odd:name:1.jpg", 5, "ff", 0), "odd:name:1.jpg:5:ff:0", id="colons in the name"),
    ],
)
def test_a_key_reads_back_from_its_text(key: ScanKey, text: str) -> None:
    """A key and its text say the same, whatever is in the name.

    **Test steps:**

    * spell the key, and read the text back
    * verify both
    """
    assert image_key_text(key) == text
    assert parse_image_key(text) == key


@mark.parametrize(
    "text",
    [
        param("a.jpg", id="a name alone"),
        param("a.jpg:5:ff", id="no date"),
        param(":5:ff:0", id="no name"),
        param("a.jpg:big:ff:0", id="a size that is no number"),
        param("a.jpg:5:ff:", id="an empty date"),
        param("a.jpg:05:ff:0", id="a size spelled another way"),
        param("a.jpg: 5:ff:0", id="a size with a space"),
    ],
)
def test_a_text_that_is_no_key_is_refused(text: str) -> None:
    """Only the one spelling of a key is read, so two texts never name one image.

    **Test steps:**

    * read the text
    * verify it is refused
    """
    with raises(ValueError):
        parse_image_key(text)
