"""Tests for which images are selected, which is current and where a range starts (#817)."""

from pytest import mark
from rehuco_agent.documents.content_images import ImageSelection
from rehuco_agent.documents.content_images.image_selection import spanned


def state(selection: ImageSelection) -> tuple[tuple[int, ...], int | None, int | None]:
    """All a selection says.

    :param selection: it.
    :returns: the selected images, the current one and the anchor.
    """
    return selection.indexes, selection.current, selection.anchor


def test_selecting_one_replaces_whatever_was_selected() -> None:
    """One image is the whole selection, the current one and the anchor; none is an empty one.

    **Test steps:**

    * select all of five, then one, then it again, then nothing
    * verify the state after each, and that only the repeat changed nothing
    """
    selection = ImageSelection()
    assert state(selection) == ((), None, None)
    assert selection.select_all(range(5))

    assert selection.select_only(3)
    assert state(selection) == ((3,), 3, 3)
    assert 3 in selection and 2 not in selection and len(selection) == 1
    assert not selection.select_only(3)
    assert selection.select_only(None)
    assert state(selection) == ((), None, None)


def test_toggling_adds_an_image_and_makes_it_current_or_takes_it_out() -> None:
    """An added image is current and starts the next range; one taken out leaves a current one that is not it.

    **Test steps:**

    * toggle 4, 1 and 7 in, then 4, which is not current, out
    * verify the current image and the anchor each time
    """
    selection = ImageSelection()

    for index in (4, 1, 7):
        assert selection.toggle([index])
        assert (selection.current, selection.anchor) == (index, index)
    assert selection.indexes == (1, 4, 7)

    assert selection.toggle([4])
    assert state(selection) == ((1, 7), 7, 7)


def test_the_nearest_selected_image_becomes_current_once_the_current_one_is_out() -> None:
    """The next in browse order, else the previous, else none.

    **Test steps:**

    * select 1, 7 and 4, the last one current, and take it out; take out 7, then 1
    * verify the current image went to 7, to 1, and to none
    """
    selection = ImageSelection()
    for index in (1, 7, 4):
        selection.toggle([index])

    for taken_out, current in ((4, 7), (7, 1), (1, None)):
        selection.toggle([taken_out])
        assert selection.current == current
        assert selection.anchor == current
    assert not selection.indexes


def test_toggling_a_group_adds_what_it_lacks_and_takes_it_out_only_when_whole() -> None:
    """Some or none of a group selected: all of it is added. All of it selected: all of it goes.

    **Test steps:**

    * with one image of a group and one outside it selected, toggle the group twice
    * verify the group was added whole, its first image current, then taken out whole
    """
    selection = ImageSelection()
    selection.toggle([9])
    selection.toggle([3])

    selection.toggle([2, 3, 4])
    assert state(selection) == ((2, 3, 4, 9), 2, 2)
    selection.toggle([2, 3, 4])
    assert state(selection) == ((9,), 9, 9)


def test_a_range_replaces_the_selection_and_keeps_its_start() -> None:
    """A second range from the same start takes the place of the first.

    **Test steps:**

    * select 3, take a range to 5, then one to 1
    * verify each range alone is selected, its end current, the anchor still 3
    * take a range with nothing selected and verify its start is the anchor
    """
    selection = ImageSelection()
    selection.select_only(3)

    assert selection.select_range({3, 4, 5}, 3, 5)
    assert state(selection) == ((3, 4, 5), 5, 3)
    assert selection.select_range({1, 2, 3}, 3, 1)
    assert state(selection) == ((1, 2, 3), 1, 3)
    assert not selection.select_range({1, 2, 3}, 3, 1)

    selection.select_only(None)
    selection.select_range({6, 7}, 6, 7)
    assert state(selection) == ((6, 7), 7, 6)


def test_selecting_all_keeps_the_current_image_and_the_anchor() -> None:
    """The current image stays; with none, or one that is not to be selected, it is the first. Of nothing, nothing is.

    **Test steps:**

    * select all of none, then all of four from nothing, then from a range ending at 1, then the last two, then none
    * verify the state each time
    """
    selection = ImageSelection()
    assert not selection.select_all([])
    assert selection.select_all(range(4))
    assert state(selection) == ((0, 1, 2, 3), 0, 0)
    assert not selection.select_all(range(4))

    selection.select_only(2)
    selection.select_range({1, 2}, 2, 1)
    assert selection.select_all(range(4))
    assert state(selection) == ((0, 1, 2, 3), 1, 2)

    assert selection.select_all([2, 3])
    assert state(selection) == ((2, 3), 2, 2)
    assert selection.select_all([])
    assert state(selection) == ((), None, None)


@mark.parametrize(
    ("start", "targets", "taken"),
    [
        (1, [2], {1, 2}),
        (2, [1], {1, 2}),
        (1, [6], {1, 2, 3, 4, 5, 6}),
        (1, [3, 4, 5], {1, 2, 3, 4, 5}),
        (6, [3, 4, 5], {3, 4, 5, 6}),
        (4, [6], {3, 4, 5, 6}),
        (6, [7], {6, 7, 9}),
    ],
)
def test_a_range_takes_every_collapsed_group_it_reaches_whole(start: int, targets: list[int], taken: set[int]) -> None:
    """A collapsed group is one item, wherever the range starts or ends, and also when its images are not in one run.

    **Test steps:**

    * with 3 to 5 in one collapsed group and 7 and 9 in another, take ranges that miss, cross, end in and start in one
    * verify the images taken
    """
    assert spanned(start, targets, [[3, 4, 5], [7, 9]]) == taken
