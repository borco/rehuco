"""What keeps a root where it is: the records open under it and the moves that name it (#717)."""

from pathlib import Path
from typing import Final
from uuid import UUID

from rehuco_core import ResourceKey

from ..documents.app_move_host import AppMoveHost
from ..documents.document_registry import DocumentRegistry


class RootHolds:
    """Answers whether anything in the app still holds a root by its folder.

    An open document holds its record by path, and so does everything hanging off it -- its pending saves, its lock,
    its file watch, its sub-docks' readers -- and a move names its ends by root and resolves the folder when it runs.
    Nothing announces a root's folder changing to either, so a root is not pointed elsewhere while one holds it.

    :param registry: the app's held documents.
    :param move_host: the app's move host, which reads the task queue.
    """

    def __init__(self, registry: DocumentRegistry, move_host: AppMoveHost) -> None:
        self.__registry: Final = registry
        self.__move_host: Final = move_host

    def open_records(self, folder: Path) -> list[str]:
        """The records open at or under a folder.

        :param folder: the root's folder on this machine.
        :returns: how each document names itself, sorted.
        """
        return sorted(model.label for model in self.__registry.models_beneath(ResourceKey(folder)))

    def move_naming(self, root_id: UUID) -> str | None:
        """A move on the Tasks list, short of done, naming the root at either end.

        :param root_id: the root.
        :returns: how its row names it; ``None`` when there is none.
        """
        return self.__move_host.move_naming(root_id)
