"""One row of the Roots view's model, and what kinds of row there are (#378, #514).

A node stores a name only; where it is derives from its ancestors, which is the model's business
(:class:`~rehuco_agent.rehuco.roots_folder_model.RootsFolderModel`).

**One row per name** (#729): like a folder on disk, a row never holds two folders or files of one name. A row's
children change only through its own methods, which keep that, and the model announces what they did.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from rehuco_core import FileType, MappedRoot, RehucoRoot

from .roots_checksum import RowChecksum

type ShownRoot = MappedRoot | RehucoRoot
"""A root the model shows: a :class:`~rehuco_core.MappedRoot` when this machine reaches it, and so lists it; the
file's own :class:`~rehuco_core.RehucoRoot` when it does not (#514), which has a name and a location and no folder --
or, when its ``.rehuroot`` cannot be read, only that file and the reason (#577)."""


def root_where(root: ShownRoot) -> str:
    """Where a root is, as it is shown: this machine's folder, the location of a root not mapped here, or the root file
    of one that cannot be read.

    :param root: the root.
    :returns: the text.
    """
    if isinstance(root, MappedRoot):
        return str(root.path)
    return root.location if root.readable or root.fixable else str(root.file)


def root_title(root: ShownRoot) -> str:
    """What a root is called in a question about it: its label, or where it is while the label is empty.

    :param root: the root.
    :returns: the text.
    """
    return root.label or root_where(root)


def removal_question(root: ShownRoot, cached: int) -> str:
    """What a removal of a root asks, saying what goes and what stays.

    :param root: the root to remove.
    :param cached: how many cached resources go with it.
    :returns: the question.
    """
    entries = "1 cached entry is" if cached == 1 else f"{cached} cached entries are"
    return (
        f'Remove the root "{root_title(root)}" from this catalog?\n\n'
        f"Its files stay where they are, in {root_where(root)}. {entries} removed from the cache; a scan would "
        "bring them back if the folder were added again."
    )


def same_root(first: ShownRoot, second: ShownRoot) -> bool:
    """Whether a root is shown alike either way. Its maps, its file and its temporary folder are no part of its own
    equality, which a frozen dataclass hashes by, and the details pane shows them all.

    :param first: a root.
    :param second: the same root, read later.
    :returns: whether nothing shown of it changed.
    """
    shown = [(root.layouts, root.fallbacks, root.file, root.temporary_folder) for root in (first, second)]
    return first == second and shown[0] == shown[1]


class RootsNodeKind(StrEnum):
    """What a node is. The last two are placeholder rows: a column shows one while it loads, or when it could not
    be listed, and neither can be selected."""

    ROOT = "root"
    FOLDER = "folder"
    FILE = "file"
    LOADING = "loading"
    UNREACHABLE = "unreachable"


class NodeListing(StrEnum):
    """Where a root's or folder's listing stands."""

    UNLISTED = "unlisted"
    """Never asked for."""

    PENDING = "pending"
    """A listing is out. Rows already shown stay until it lands."""

    LISTED = "listed"
    """Listed, and it was reachable."""

    UNREACHABLE = "unreachable"
    """Listed, and the folder could not be read."""


PLACEHOLDER_KINDS: Final = (RootsNodeKind.LOADING, RootsNodeKind.UNREACHABLE)

LISTABLE_KINDS: Final = (RootsNodeKind.ROOT, RootsNodeKind.FOLDER)

ENTRY_KINDS: Final = (RootsNodeKind.FOLDER, RootsNodeKind.FILE)
"""The rows a listing shows, which one name names once: a root is kept by its id, and a placeholder is text."""


@dataclass(eq=False)
class RootsNode:  # pylint: disable=too-many-instance-attributes
    """One row. It stores its name only; where it is derives from its ancestors, and what it shows (:attr:`label`)
    from its name.

    :param name: the row's name -- a root's label, a folder's or file's name, or a placeholder's text. A root's name
        is the text of the field it is edited in while it is being edited, and may be empty.
    :param kind: what the row is.
    :param parent: the row above, or ``None`` for the invisible top.
    :param file_type: what a folder or file is by shape.
    :param root: the root, for a root row.
    :param size: a file's size in bytes, when the listing had it.
    :param modified: a modification time as a POSIX timestamp, when the listing had it.
    :param checksum: what the record that covers a file says about it, when one does (#457).
    :param bookkeeping: whether a file is a record, a checksum file or a screenshot.
    :param listed_at: :func:`time.monotonic` when its listing last landed, reachable or not; ``None`` until one
        has.
    :param listing_was_reachable: whether the listing that last landed could read the folder -- so its rows are what
        the folder held, for the next listing to compare with (#645).
    :param named: the folders and files under this row, by name (#729).
    """

    name: str
    kind: RootsNodeKind
    parent: RootsNode | None
    file_type: FileType = FileType.GENERIC
    root: ShownRoot | None = None
    size: int | None = None
    modified: float | None = None
    checksum: RowChecksum | None = None
    bookkeeping: bool = False
    children: list[RootsNode] = field(default_factory=list)
    row: int = 0
    listing: NodeListing = NodeListing.UNLISTED
    request: int = 0
    listed_at: float | None = None
    listing_was_reachable: bool = False
    named: dict[str, RootsNode] = field(default_factory=dict)

    def fitting(self, nodes: Sequence[RootsNode]) -> list[RootsNode]:
        """Which of ``nodes`` this row can take: all but a folder or file whose name it, or an earlier one of
        ``nodes``, already holds.

        :param nodes: the rows to add.
        :returns: those that fit, in order.
        """
        names: set[str] = set()
        fit: list[RootsNode] = []
        for node in nodes:
            if node.kind in ENTRY_KINDS:
                if node.name in self.named or node.name in names:
                    continue
                names.add(node.name)
            fit.append(node)
        return fit

    def insert(self, row: int, nodes: Sequence[RootsNode]) -> None:
        """Add rows that fit (:meth:`fitting`).

        :param row: where the first goes.
        :param nodes: the rows, in order.
        """
        self.children[row:row] = nodes
        self.named.update((node.name, node) for node in nodes if node.kind in ENTRY_KINDS)
        self.__renumber(row)

    def pop(self, row: int) -> RootsNode:
        """Take one row out.

        :param row: its row.
        :returns: the row.
        """
        gone = self.children.pop(row)
        if self.named.get(gone.name) is gone:
            del self.named[gone.name]
        self.__renumber(row)
        return gone

    def clear(self) -> list[RootsNode]:
        """Take every row out.

        :returns: the rows.
        """
        gone, self.children = self.children, []
        self.named = {}
        return gone

    def move(self, row: int, target: int) -> None:
        """Move one row.

        :param row: where it is.
        :param target: the row it ends up at.
        """
        self.children.insert(target, self.children.pop(row))
        self.__renumber(min(row, target))

    def rename(self, node: RootsNode, name: str) -> None:
        """Give a folder or file under this row a name no other row here holds.

        :param node: the row.
        :param name: its new name.
        """
        del self.named[node.name]
        node.name = name
        self.named[name] = node

    def __renumber(self, start: int) -> None:
        """Set the row of every child from ``start`` on.

        :param start: the first child whose row may have changed.
        """
        for row in range(start, len(self.children)):
            self.children[row].row = row

    @property
    def label(self) -> str:
        """What the row shows: its name -- and, for a root whose name is empty, where the root is: this machine's
        folder, or the location of a root not mapped here. Derived, never stored."""
        if self.name or self.root is None:
            return self.name
        return root_where(self.root)
