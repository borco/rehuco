"""Keeps every test off the developer's bookmarks (#780); the fixture that does it is imported by name into the
package's ``conftest.py``, which is at its line budget."""

from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

from pytest import fixture
from rehuco_agent.bookmarks.bookmarks_store import default_bookmarks_path, shared_bookmarks_store
from rehuco_agent.settings.identity_settings import shared_identity_settings


def user_bookmarks_path(rehuco_id: UUID) -> Path:
    """Where the current user's bookmarks of a catalog are by default.

    :param rehuco_id: the catalog's id.
    :returns: the file's path.
    """
    return default_bookmarks_path(rehuco_id, shared_identity_settings().current_username)


def drop_shared_bookmarks_store() -> None:
    """Let go of the shared store, deleting the instance when one was made."""
    if shared_bookmarks_store.cache_info().currsize:  # pylint: disable=too-many-function-args  # misread lru_cache
        shared_bookmarks_store().deleteLater()
    shared_bookmarks_store.cache_clear()


@fixture(name="isolate_shared_bookmarks_store", autouse=True)
def fixture_isolate_shared_bookmarks_store() -> Iterator[None]:
    """Isolate every test from the process-wide `BookmarksStore` singleton (#780).

    Same rationale as ``conftest.py``'s ``isolate_shared_root_catalog_settings``: a `MainWindow` opening a catalog
    would otherwise leave its tree, and the settings it follows, to every later test. What the store reads and writes
    is ``state_files``' to keep in memory.
    """
    drop_shared_bookmarks_store()
    yield
    drop_shared_bookmarks_store()
