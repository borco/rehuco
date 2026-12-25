"""Shorthand for the trees the bookmarks tests read and compare."""

# pylint: disable=duplicate-code  # the agent's tests have the same helpers: each package's tests stand on their own

from typing import Any

from rehuco_core.bookmarks import Bookmark, BookmarksTree, Folder

SEPARATOR: dict[str, Any] = {"type": "separator"}


def bookmark(uid: str) -> dict[str, Any]:
    """A bookmark as the file holds it.

    :param uid: its record's id, which its name and path are made from.
    :returns: the item.
    """
    return {"type": "bookmark", "uid": uid, "name": uid.upper(), "path": f"T:/{uid}/info.rehu"}


def folder(folder_id: str, *children: dict[str, Any]) -> dict[str, Any]:
    """A folder as the file holds it.

    :param folder_id: its id, which its name is made from.
    :param children: its items.
    :returns: the item.
    """
    return {"type": "folder", "id": folder_id, "name": folder_id.title(), "children": list(children)}


def values(*items: dict[str, Any], recent: tuple[str, ...] = ()) -> dict[str, Any]:
    """A file's values.

    :param items: its top level.
    :param recent: its recent folders, the most recent first.
    :returns: the values, version included.
    """
    return {"version": 1, "recent_folders": list(recent), "items": list(items)}


def outline(tree: BookmarksTree, at: Folder | None = None) -> list[Any]:
    """A tree as nested lists: a bookmark's uid, ``-`` for a separator, and a folder's id followed by its items.

    :param tree: the tree.
    :param at: the folder to start from; the top level by default.
    :returns: the outline.
    """
    lines: list[Any] = []
    for item in (at or tree.root).children:
        if isinstance(item, Folder):
            lines.append([item.folder_id, *outline(tree, item)])
        else:
            lines.append(item.uid if isinstance(item, Bookmark) else "-")
    return lines
