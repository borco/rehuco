"""Tests for RootHolds: what keeps a root where it is (#717)."""

from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

from rehuco_agent.documents.app_move_host import AppMoveHost
from rehuco_agent.documents.document_registry import DocumentRegistry
from rehuco_agent.rehuco.root_holds import RootHolds
from rehuco_core.access import ResourceKey

FOLDER = Path.cwd() / "fake" / "tutorials"
ROOT_ID = UUID(int=1)


def test_open_records_are_named_by_their_labels_sorted() -> None:
    """The records open under a folder are told by how each names itself, in order.

    **Test steps:**

    * hold two models under a folder, labeled out of order
    * verify the folder's records are their labels, sorted, and that the registry was asked by the folder's key
    """
    registry = Mock(spec=DocumentRegistry)
    registry.models_beneath.return_value = [Mock(label="zeta"), Mock(label="alpha")]
    holds = RootHolds(registry, Mock(spec=AppMoveHost))

    assert holds.open_records(FOLDER) == ["alpha", "zeta"]

    registry.models_beneath.assert_called_once_with(ResourceKey(FOLDER))


def test_a_move_naming_the_root_is_the_move_hosts() -> None:
    """Which move names a root is the move host's to say; the holds only pass it on.

    **Test steps:**

    * ask for the move naming a root, the host answering a label and then none
    * verify each answer is passed on, the host asked about the root
    """
    move_host = Mock(spec=AppMoveHost)
    move_host.move_naming.side_effect = ["Move to Library", None]
    holds = RootHolds(Mock(spec=DocumentRegistry), move_host)

    assert holds.move_naming(ROOT_ID) == "Move to Library"
    assert holds.move_naming(ROOT_ID) is None

    move_host.move_naming.assert_called_with(ROOT_ID)
