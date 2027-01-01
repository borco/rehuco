"""Which images of the Content Images grid are selected (#817).

Plain Python, positions in browse order and nothing of Qt: the grid says what a gesture reaches, and this keeps what is
selected, which image is **current** -- what the arrows move from and the status line names -- and where a range
started.
"""

from collections.abc import Collection, Iterable, Sequence


class ImageSelection:
    """The selected images, the current one among them, and the anchor a range is taken from.

    The current image is always a selected one; with nothing selected there is none. Every change answers whether it
    changed anything, so its caller tells others only then.
    """

    def __init__(self) -> None:
        self.__indexes: set[int] = set()
        self.__current: int | None = None
        self.__anchor: int | None = None

    def __contains__(self, index: int) -> bool:
        return index in self.__indexes

    def __len__(self) -> int:
        return len(self.__indexes)

    @property
    def indexes(self) -> tuple[int, ...]:
        """The selected images, in browse order."""
        return tuple(sorted(self.__indexes))

    @property
    def current(self) -> int | None:
        """The current image, or ``None`` with nothing selected."""
        return self.__current

    @property
    def anchor(self) -> int | None:
        """Where the next range starts, or ``None`` with nothing selected."""
        return self.__anchor

    def select_only(self, index: int | None) -> bool:
        """Select one image and no other.

        :param index: the image, or ``None`` to select nothing.
        :returns: whether anything changed.
        """
        return self.__set(set() if index is None else {index}, index, index)

    def toggle(self, indexes: Sequence[int]) -> bool:
        """Add images, or take them out when all of them are selected already -- one image, or a group's.

        The first one added becomes current. Once the current image is taken out, the nearest one still selected is:
        the next in browse order, else the previous.

        :param indexes: the images, in browse order; at least one.
        :returns: whether anything changed, which it always does.
        """
        if not self.__indexes.issuperset(indexes):
            return self.__set(self.__indexes.union(indexes), indexes[0], indexes[0])
        kept = self.__indexes.difference(indexes)
        current = self.__current
        if current is not None and current not in kept:
            current = min((index for index in kept if index > current), default=max(kept, default=None))
        return self.__set(kept, current, current)

    def select_range(self, indexes: Collection[int], start: int, current: int) -> bool:
        """Select the images of a range and no others.

        :param indexes: the images.
        :param start: where it starts, one of them, and the next one too.
        :param current: the one it was taken to, one of them.
        :returns: whether anything changed.
        """
        return self.__set(set(indexes), current, start)

    def select_all(self, indexes: Sequence[int]) -> bool:
        """Select every image there is to select. The current one stays when it is one of them, else the first becomes
        current; so does where a range starts, else the current one.

        :param indexes: the images, in browse order; with none, nothing is selected.
        :returns: whether anything changed.
        """
        taken = set(indexes)
        current = self.__current if self.__current in taken else next(iter(indexes), None)
        return self.__set(taken, current, self.__anchor if self.__anchor in taken else current)

    def __set(self, indexes: set[int], current: int | None, anchor: int | None) -> bool:
        """Take a new selection.

        :param indexes: the selected images.
        :param current: the current one.
        :param anchor: where the next range starts.
        :returns: whether the selection or the current image changed.
        """
        changed = indexes != self.__indexes or current != self.__current
        self.__indexes, self.__current, self.__anchor = indexes, current, anchor
        return changed


def spanned(start: int, targets: Sequence[int], folded: Iterable[Collection[int]]) -> set[int]:
    """The images a range takes: every one from its start to the far end of what it was taken to, and all of every
    folded group it reaches, such a group being one item.

    :param start: where the range starts.
    :param targets: what it is taken to, an image or a group's images, in browse order.
    :param folded: the images of each folded group.
    :returns: the images.
    """
    reached = set(range(min(start, targets[0]), max(start, targets[-1]) + 1))
    return reached.union(*(group for group in folded if not reached.isdisjoint(group)))
