"""A user's bookmarks of one catalog: their tree, and a reader of the file the agent keeps it in
([[plugins#bookmarks]], [[appendices.settings-pages#bookmarks-file]], #793).

- :mod:`~rehuco_core.bookmarks.bookmarks_tree` -- the tree in memory, and the file's shape it is read from and spelled
  as.
- :mod:`~rehuco_core.bookmarks.bookmarks_file` -- the file's name, and what one holds for this build.

Nothing here imports Qt or writes a file: the agent alone does.
"""

from .bookmarks_file import (
    BOOKMARKS_FOLDER_NAME,
    BOOKMARKS_VERSION,
    CHOSEN_BOOKMARKS_FILES_KEY,
    BookmarksFile,
    FileState,
    bookmarks_file_name,
    read_chosen_bookmarks_files,
)
from .bookmarks_tree import (
    APPEND,
    TOP_LEVEL,
    Bookmark,
    BookmarksTree,
    ChangeKind,
    Folder,
    Item,
    ItemKind,
    ItemRef,
    Separator,
    TreeChange,
    TreeListener,
)

__all__ = [
    "APPEND",
    "BOOKMARKS_FOLDER_NAME",
    "BOOKMARKS_VERSION",
    "Bookmark",
    "BookmarksFile",
    "BookmarksTree",
    "CHOSEN_BOOKMARKS_FILES_KEY",
    "ChangeKind",
    "FileState",
    "Folder",
    "Item",
    "ItemKind",
    "ItemRef",
    "Separator",
    "TOP_LEVEL",
    "TreeChange",
    "TreeListener",
    "bookmarks_file_name",
    "read_chosen_bookmarks_files",
]
