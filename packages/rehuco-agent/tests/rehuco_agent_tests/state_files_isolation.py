"""Keeps every test off the developer's state files (#404); the fixture that does it is imported by name into the
package's ``conftest.py``, which is at its line budget."""

import json
from pathlib import Path
from typing import Any

from pytest import fixture
from pytest_mock import MockerFixture
from rehuco_agent.settings import state_file
from rehuco_core.bookmarks import BookmarksFile


class MemoryStateFiles:
    """An in-memory stand-in for the state files (#404): what :mod:`rehuco_agent.settings.state_file` would keep on
    disk, held by path, so no test ever touches a real config folder."""

    def __init__(self) -> None:
        self.files: dict[Path, str] = {}
        """Each written file's JSON text, by path."""

    def read(self, path: Path, version: int) -> dict[str, Any] | None:
        """Answer as ``read_state_file`` does for the file held at ``path``."""
        text = self.files.get(path)
        if text is None:
            return None
        try:
            values = json.loads(text)
        except ValueError:
            values = None
        if isinstance(values, dict) and values.get("version") == version:
            return values
        state_file.UNREAD.add(path)
        return None

    def read_bookmarks(self, path: Path) -> BookmarksFile:
        """Answer as ``BookmarksFile.read`` does for the file held at ``path``."""
        text = self.files.get(path)
        return BookmarksFile() if text is None else BookmarksFile.parse(text)

    def write(self, path: Path, version: int, values: dict[str, Any]) -> bool:
        """Keep the JSON ``write_state_file`` would write."""
        self.files[path] = json.dumps({"version": version, **values})
        return True


@fixture(autouse=True, name="state_files")
def fixture_isolate_state_files(mocker: MockerFixture) -> MemoryStateFiles:
    """Keep the settings that live in JSON files (#404) off the developer's real config folder.

    Patched on :mod:`~rehuco_agent.settings.state_file` itself, which the session, window and layout settings call
    through the module, so one patch covers every consumer. The bookmarks are read by their own reader (#793), and are
    written through it too.

    :returns: the in-memory files, for a test that wants to seed them or assert on what was written.
    """
    files = MemoryStateFiles()
    mocker.patch.object(state_file, "read_state_file", side_effect=files.read)
    mocker.patch.object(state_file, "write_state_file", side_effect=files.write)
    mocker.patch.object(BookmarksFile, "read", side_effect=files.read_bookmarks)
    # the stores that read JSON through the module directly remember a file that failed to read (#478),
    # process-wide; a test's damaged file must not have a later test's save set it aside
    state_file.UNREAD.clear()
    return files
