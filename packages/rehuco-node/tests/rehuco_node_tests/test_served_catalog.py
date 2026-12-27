"""Tests for ServedCatalog: the agent's open catalog as the node reads it (#515)."""

import threading
from pathlib import Path
from uuid import UUID, uuid4

from borco_core.path_presence import Presence
from pytest import mark
from pytest_mock import MockerFixture
from rehuco_core import AppFolders, RehucoFile, RootMappings, WatchRules
from rehuco_node import served_catalog
from rehuco_node.served_catalog import CatalogFiles, CatalogState, ServedCatalog, ServedRoot


def agent_settings(folder: Path, current: str) -> None:
    """Write the agent's settings file naming the open catalog.

    :param folder: the app folder.
    :param current: the catalog's path, empty when none is open.
    """
    (folder / "rehuco-agent.ini").write_text(f"[rehuco]\ncurrent_path={current}\n", encoding="utf-8")


def test_no_settings_file_or_no_open_catalog_serves_nothing(tmp_path: Path) -> None:
    """A machine the agent never ran on, or with no catalog open, has nothing to serve.

    **Test steps:**

    * read with no settings file, then with an empty current path
    """
    catalog = ServedCatalog(AppFolders.single(tmp_path))

    assert catalog.read() == CatalogState()
    agent_settings(tmp_path, "")
    assert catalog.read() == CatalogState()


def test_the_open_catalogs_mapped_roots_are_served_with_their_presence(tmp_path: Path, mocker: MockerFixture) -> None:
    """Each root this machine maps is listed by label, reachable only when its folder is there.

    **Test steps:**

    * name a catalog in the settings; fake the catalog, its mappings and each folder's presence
    * verify the labels and answers, where the catalog's own files are, and which files were read
    """
    agent_settings(tmp_path, (tmp_path / "c.rehuco").as_posix())
    rehuco_id = uuid4()
    load = mocker.patch.object(RehucoFile, "load", return_value=mocker.Mock(rehuco_id=rehuco_id))
    mappings = mocker.patch.object(RootMappings, "load")
    first = mocker.Mock(label="Tutorials", path=Path("x"), root_id=uuid4())
    second = mocker.Mock(label="Art", path=Path("y"), root_id=uuid4())
    mappings.return_value.mapped.return_value = (first, second)
    mocker.patch.object(served_catalog, "presence_of", side_effect=[Presence.PRESENT, Presence.OFFLINE])

    state = ServedCatalog(AppFolders.single(tmp_path)).read()

    assert state == CatalogState(
        True,
        (
            ServedRoot("Tutorials", True, first.root_id, Path("x")),
            ServedRoot("Art", False, second.root_id, Path("y")),
        ),
        CatalogFiles(rehuco_id, tmp_path / f"{rehuco_id}.rehudb", tmp_path / "catalogs"),
    )
    load.assert_called_once_with(tmp_path / "c.rehuco")
    mappings.assert_called_once_with(tmp_path / "root-mappings.json")


def test_a_users_bookmarks_are_where_the_agent_keeps_them(tmp_path: Path, mocker: MockerFixture) -> None:
    """A file chosen in the agent's settings is read there; another user's stays in the bookmarks folder.

    **Test steps:**

    * store a chosen file for one user, as the agent's settings file spells it, and read the catalog
    * ask for that user's file, spelled differently, and for another's
    """
    rehuco_id = UUID(int=7)
    agent_settings(tmp_path, "c.rehuco")
    with (tmp_path / "rehuco-agent.ini").open("a", encoding="utf-8") as file:
        file.write(
            "\n[root_catalog]\n"
            f'user_bookmarks_files="{{\\"{rehuco_id}.user-ioan.bookmarks.json\\": \\"T:/mine.json\\"}}"\n'
        )
    mocker.patch.object(RehucoFile, "load", return_value=mocker.Mock(rehuco_id=rehuco_id))
    mocker.patch.object(RootMappings, "load").return_value.mapped.return_value = ()

    files = ServedCatalog(AppFolders.single(tmp_path)).read().files

    assert files is not None
    assert files.bookmarks_path("IOAN") == Path("T:/mine.json")
    assert files.bookmarks_path("ana") == tmp_path / "catalogs" / f"{rehuco_id}.user-ana.bookmarks.json"


@mark.parametrize(
    ("stored", "username", "rules"),
    [
        ("", "login", WatchRules()),
        ("[identity]\nusername=Ioan\n\n[videos]\nmark_file_viewed_at_end=false\n", "Ioan", WatchRules(False, True)),
        (
            "[identity]\nusername=???\n\n[videos]\nmark_tutorial_viewed_on_last_file=false\n",
            "login",
            WatchRules(True, False),
        ),
    ],
)
def test_the_agents_user_and_its_viewed_rules_are_read(
    tmp_path: Path, mocker: MockerFixture, stored: str, username: str, rules: WatchRules
) -> None:
    """What a web player's write needs of the agent's settings (#441); a name that names no file is not used.

    **Test steps:**

    * read the open catalog with neither stored, with both, and with an unusable name
    """
    agent_settings(tmp_path, "c.rehuco")
    with (tmp_path / "rehuco-agent.ini").open("a", encoding="utf-8") as file:
        file.write(f"\n{stored}")
    mocker.patch.object(served_catalog, "default_username", return_value="login")
    mocker.patch.object(RehucoFile, "load", return_value=mocker.Mock(rehuco_id=UUID(int=7)))
    mocker.patch.object(RootMappings, "load").return_value.mapped.return_value = ()

    state = ServedCatalog(AppFolders.single(tmp_path)).read()

    assert (state.agent_username, state.watch_rules) == (username, rules)


def test_a_read_lands_in_the_background_and_is_not_repeated_at_once(tmp_path: Path, mocker: MockerFixture) -> None:
    """The first refresh reads on a thread; one right after does nothing, and a later one reads again.

    **Test steps:**

    * fake the read and the clock
    * refresh, wait for the thread, refresh again at once and after the interval
    """
    state = CatalogState(True)
    read = mocker.patch.object(ServedCatalog, "read", return_value=state)
    clock = mocker.patch(f"{served_catalog.__name__}.time.monotonic", return_value=100.0)
    start = mocker.spy(threading.Thread, "start")
    catalog = ServedCatalog(AppFolders.single(tmp_path))

    catalog.refresh_later()
    start.call_args.args[0].join(5)
    catalog.refresh_later()
    assert read.call_count == 1
    assert catalog.state is state

    clock.return_value = 100.0 + served_catalog.REFRESH_SECONDS
    catalog.refresh_later()
    start.call_args.args[0].join(5)

    assert read.call_count == 2


def test_a_read_that_fails_serves_nothing(tmp_path: Path, mocker: MockerFixture, caplog) -> None:
    """A catalog that cannot be read is logged, and the last one is not served for it.

    **Test steps:**

    * make the read raise and refresh
    """
    mocker.patch.object(ServedCatalog, "read", side_effect=ValueError("broken"))
    start = mocker.spy(threading.Thread, "start")
    catalog = ServedCatalog(AppFolders.single(tmp_path))

    catalog.refresh_later()
    start.call_args.args[0].join(5)

    assert catalog.state == CatalogState()
    assert "could not read the open catalog" in caplog.text


def test_a_read_still_running_is_not_started_again(tmp_path: Path, mocker: MockerFixture) -> None:
    """A share that does not answer holds one thread, not one per refresh.

    **Test steps:**

    * hold the first read, refresh again, then release it
    """
    release = threading.Event()

    def held(_catalog: ServedCatalog) -> CatalogState:
        release.wait(5)
        return CatalogState(True)

    read = mocker.patch.object(ServedCatalog, "read", autospec=True, side_effect=held)
    start = mocker.spy(threading.Thread, "start")
    catalog = ServedCatalog(AppFolders.single(tmp_path))

    catalog.refresh_later()
    catalog.refresh_later()
    release.set()
    start.call_args.args[0].join(5)

    assert read.call_count == 1
    assert start.call_count == 1
