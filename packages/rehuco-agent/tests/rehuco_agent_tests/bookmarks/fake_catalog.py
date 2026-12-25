"""The open catalog as the bookmarks tests need it: the lookups a bookmark makes, answered from memory."""

from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

from PySide6.QtCore import QObject, Signal
from rehuco_core import CatalogRecord, CatalogRow, CatalogUnreadable, RecordKind
from rehuco_core.access import ResourceKey

ROOT = UUID(int=1)
OTHER_ROOT = UUID(int=2)


def catalog_row(uid: str, root_id: UUID = ROOT) -> CatalogRow:
    """A record's row.

    :param uid: its id, which its path and title are made from.
    :param root_id: its root.
    :returns: the row.
    """
    record = CatalogRecord(f"{uid}/info.rehu", RecordKind.REHU, uuid=uid, title=f"Title of {uid}")
    return CatalogRow(1, root_id, f"Root {root_id.int}", record, 0.0)


class FakeCatalog(QObject):
    """Stands in for a :class:`~rehuco_agent.rehuco.RootCatalog` of two roots.

    :param parent: optional Qt parent.
    """

    roots_changed = Signal()
    rows_changed = Signal(object)
    root_reachable = Signal(object, bool)
    scanned = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.rows: dict[str, list[CatalogRow]] = {}
        """What the cache holds, by uid."""
        self.unreachable: set[UUID] = set()
        self.folders: dict[UUID, Path] = {ROOT: Path.cwd() / "one", OTHER_ROOT: Path.cwd() / "two"}
        self.problem = ""
        """Why the cache cannot be read; empty while it can."""
        self.asked: list[str] = []
        """The records looked up."""

    def find_by_uuid(self, uuid: str) -> list[CatalogRow]:
        """The rows of a record.

        :param uuid: its id.
        :returns: the rows.
        :raises CatalogUnreadable: while there is a :attr:`problem`.
        """
        self.asked.append(uuid)
        if self.problem:
            raise CatalogUnreadable(self.problem)
        return self.rows.get(uuid, [])

    def unreachable_roots(self) -> frozenset[UUID]:
        """The roots that cannot be reached.

        :returns: their ids.
        """
        return frozenset(self.unreachable)

    def mapped_roots(self) -> tuple[SimpleNamespace, ...]:
        """The two roots, each on a server of its own.

        :returns: the roots.
        """
        return tuple(
            SimpleNamespace(root_id=root_id, location=f"//server{root_id.int}/share") for root_id in self.folders
        )

    def resource_key(self, root_id: UUID, relative: str) -> ResourceKey | None:
        """What a resource is reached by.

        :param root_id: its root.
        :param relative: its path below it.
        :returns: the key; ``None`` for a root not mapped.
        """
        folder = self.folders.get(root_id)
        return ResourceKey(folder / relative) if folder is not None else None
