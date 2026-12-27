"""A resource's content files as the tree a reader browses ([[nodes#web-pages]], #797).

Pure, over the content keys a walk answered (:mod:`rehuco_core.content_keys`): which files a record covers is
:mod:`rehuco_core.rehu_content_files`'s question, and this one leaves out what is not worth opening. A folder is made
only for a file shown under it, so one that holds subtitles alone, or only such folders, is never in the tree.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field

from .constants import SUBTITLE_EXTENSIONS
from .natural_sort import natural_path_sort_key
from .notify.change_coalescer import ATOMIC_WRITE_NAME


@dataclass(frozen=True, slots=True)
class ContentFile:
    """A file of the tree.

    :param key: its content key.
    """

    key: str

    @property
    def name(self) -> str:
        """The last part of its key; for a standalone record's file that is its extension alone."""
        return self.key.rpartition("/")[2]


@dataclass(frozen=True, slots=True)
class ContentFolder:
    """A folder of the tree.

    :param key: its POSIX path under the resource, empty for the resource itself.
    :param children: what it holds: its folders, then its files, each in natural order.
    """

    key: str = ""
    children: list[ContentFolder | ContentFile] = field(default_factory=list)

    @property
    def name(self) -> str:
        """The last part of its key."""
        return self.key.rpartition("/")[2]


def is_shown(key: str) -> bool:
    """Whether the tree lists a file: not a subtitle, nor what a crashed save left behind.

    :param key: its content key.
    """
    name = key.rpartition("/")[2]
    # by the name's end, not its suffix: a standalone record's key is the extension alone, which has none
    return not name.lower().endswith(SUBTITLE_EXTENSIONS) and ATOMIC_WRITE_NAME.match(name) is None


def shown_content_tree(keys: Iterable[str]) -> ContentFolder:
    """Arrange a resource's files under their folders, those not worth opening left out.

    :param keys: the content keys, in any order.
    :returns: the resource's own folder; numbers in names compare as numbers at every level, ``9`` before ``10``.
    """
    root = ContentFolder()
    folders = {"": root}
    for key in sorted(filter(is_shown, keys), key=natural_path_sort_key):
        parent = root
        parts = key.split("/")[:-1]
        for depth in range(1, len(parts) + 1):
            folder_key = "/".join(parts[:depth])
            if folder_key not in folders:
                folders[folder_key] = ContentFolder(folder_key)
                parent.children.append(folders[folder_key])
            parent = folders[folder_key]
        parent.children.append(ContentFile(key))
    for folder in folders.values():
        # a stable sort: each kind keeps its natural order
        folder.children.sort(key=lambda child: isinstance(child, ContentFile))
    return root
