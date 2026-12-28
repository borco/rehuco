"""Tests for a resource's files as a tree (#797, [[nodes#web-pages]])."""

from pytest import mark
from rehuco_core import ContentFolder, shown_content_tree


def outline(folder: ContentFolder) -> list[object]:
    """A folder's content as nested lists: a file's name, or a folder's name and what it holds.

    :param folder: the folder.
    """
    return [
        (child.name, outline(child)) if isinstance(child, ContentFolder) else child.name for child in folder.children
    ]


def test_files_stand_under_their_folders() -> None:
    """**Test steps:**

    * arrange files of two levels, given out of order
    * verify the nesting, and the keys of a folder and of its file
    """
    tree = shown_content_tree(["b.zip", "a/inner/two.mp4", "a/one.mp4"])

    assert outline(tree) == [("a", [("inner", ["two.mp4"]), "one.mp4"]), "b.zip"]
    folder = tree.children[0]
    assert isinstance(folder, ContentFolder)
    assert [child.key for child in folder.children] == ["a/inner", "a/one.mp4"]


def test_files_come_after_folders_and_numbers_in_names_are_compared_as_numbers() -> None:
    """At every level the folders are first, and nine comes before ten for folders and for files.

    **Test steps:**

    * arrange names a plain sort would put the other way
    """
    keys = [
        "10 End/1.mp4",
        "9 Mid/lesson 10.mp4",
        "9 Mid/lesson 9.mp4",
        "9 Mid/more/a.mp4",
        "file10.zip",
        "file9.zip",
        "9.5 notes.md",
    ]

    assert outline(shown_content_tree(keys)) == [
        ("9 Mid", [("more", ["a.mp4"]), "lesson 9.mp4", "lesson 10.mp4"]),
        ("10 End", ["1.mp4"]),
        "9.5 notes.md",
        "file9.zip",
        "file10.zip",
    ]


@mark.parametrize("name", ["a.srt", "a.en.VTT", "a.ass", "a.ssa", "a.sub", "a.idx", "a.sup", "a.smi"])
def test_subtitles_are_hidden(name: str) -> None:
    """**Test steps:**

    * arrange a subtitle beside its video
    """
    assert outline(shown_content_tree([name, "a.mp4"])) == ["a.mp4"]


def test_a_folder_with_nothing_shown_is_hidden_at_any_depth() -> None:
    """**Test steps:**

    * arrange a folder of subtitles only, one holding only such folders, and one with a file beside such a folder
    """
    keys = ["subs/a.srt", "deep/en/a.srt", "deep/fr/more/a.vtt", "mixed/subs/a.srt", "mixed/a.mp4"]

    assert outline(shown_content_tree(keys)) == [("mixed", ["a.mp4"])]


def test_what_a_crashed_save_left_is_hidden() -> None:
    """**Test steps:**

    * arrange a save's temporary file beside another ``.tmp``
    """
    assert outline(shown_content_tree(["info.rehu.abcd1234.tmp", "notes.tmp"])) == ["notes.tmp"]


def test_a_standalone_records_file_is_its_extension() -> None:
    """**Test steps:**

    * arrange the keys of ``foo.rehu``'s video and subtitle
    """
    assert outline(shown_content_tree([".mp4", ".srt"])) == [".mp4"]


def test_no_files_make_an_empty_tree() -> None:
    """**Test steps:**

    * arrange nothing
    """
    assert shown_content_tree([]) == ContentFolder()
