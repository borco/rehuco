"""Tests for ToolDiscovery: the one background search for the external tools, and what it records (#521)."""

import logging
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import Mock, call

from PySide6.QtCore import QCoreApplication
from pytest import LogCaptureFixture, fixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.pool_relay import PoolRelay
from rehuco_agent.settings.tool_discovery import ToolDiscovery, shared_tool_discovery
from rehuco_agent.settings.tools_settings import ToolDetection, ToolsSettings
from rehuco_core import EXTERNAL_TOOLS, FFMPEG_TOOL, ToolCandidate, ToolStatus
from shiboken6 import delete

INSTALL = ToolCandidate(Path("/opt/ffmpeg/bin"), "winget", ToolStatus.USABLE, (7, 1, 1))
OTHER = ToolCandidate(Path("/other/bin"), "PATH", ToolStatus.USABLE, (6, 0))


@fixture(name="tools")
def fixture_tools() -> ToolsSettings:
    """A settings object of its own, so a test records into nothing shared."""
    return ToolsSettings()


@fixture(name="discovery")
def fixture_discovery(tools: ToolsSettings, fake_tool_locator: Any) -> Iterator[ToolDiscovery]:
    """A discovery over the mock locator, stopped when the test is done.

    :param tools: where it records.
    :param fake_tool_locator: the mock locator.
    """
    discovery = ToolDiscovery(tools, fake_tool_locator)
    yield discovery
    discovery.stop()


def join_discovery() -> None:
    """Wait for every discovery thread still out to end."""
    for thread in threading.enumerate():
        if thread.name == "tool-discovery":
            thread.join(5)
            assert not thread.is_alive()


def run(qtbot: QtBot, discovery: ToolDiscovery, force: tuple[str, ...] = ()) -> None:
    """Start a run and wait until its tool has been recorded.

    :param qtbot: the pytest-qt fixture.
    :param discovery: what to run.
    :param force: the tools to search for whatever is stored.
    """
    with qtbot.waitSignal(discovery.tool_done, timeout=5000) as done:
        discovery.start(force)
    assert done.args == [FFMPEG_TOOL.ID]


def test_a_tool_never_searched_for_is_searched_for_and_recorded(
    qtbot: QtBot, tools: ToolsSettings, discovery: ToolDiscovery, fake_tool_locator: Any
) -> None:
    """The first start finds what is installed and records it, in memory.

    **Test steps:**

    * make the locator find an install and run
    * verify the install was recorded as searched for, every tool was searched for, and nothing was only verified
    """
    fake_tool_locator.detect.return_value = [INSTALL, OTHER]

    run(qtbot, discovery)
    # the first tool's report is what ``run`` waits for; the thread is still visiting the others
    qtbot.waitUntil(lambda: fake_tool_locator.detect.call_count == len(EXTERNAL_TOOLS))

    assert tools.detection(FFMPEG_TOOL.ID) == ToolDetection(True, (INSTALL, OTHER))
    assert fake_tool_locator.detect.call_args_list == [call(tool) for tool in EXTERNAL_TOOLS.values()]
    fake_tool_locator.verify.assert_not_called()


def test_a_tool_already_searched_for_is_only_verified(
    qtbot: QtBot, tools: ToolsSettings, discovery: ToolDiscovery, fake_tool_locator: Any
) -> None:
    """A later start checks that what was found is still there and searches for nothing.

    **Test steps:**

    * store two installs for FFmpeg and a search for every other tool, make verifying keep one, and run
    * verify what is recorded is the one that is still there, and nothing was searched for
    """
    tools.set_detection(FFMPEG_TOOL.ID, ToolDetection(True, (INSTALL, OTHER)))
    for tool_id in EXTERNAL_TOOLS:
        if tool_id != FFMPEG_TOOL.ID:
            tools.set_detection(tool_id, ToolDetection(True, ()))
    fake_tool_locator.verify.return_value = [OTHER]

    run(qtbot, discovery)

    assert tools.detection(FFMPEG_TOOL.ID) == ToolDetection(True, (OTHER,))
    fake_tool_locator.verify.assert_any_call(FFMPEG_TOOL, (INSTALL, OTHER))
    fake_tool_locator.detect.assert_not_called()


def test_a_tool_searched_for_and_not_found_is_not_searched_for_again(
    qtbot: QtBot, tools: ToolsSettings, discovery: ToolDiscovery, fake_tool_locator: Any
) -> None:
    """Finding nothing is an answer: it is only asked again when the user presses Detect.

    **Test steps:**

    * store a search that found nothing for each tool and run
    * verify no search ran
    """
    for tool_id in EXTERNAL_TOOLS:
        tools.set_detection(tool_id, ToolDetection(True, ()))
    fake_tool_locator.verify.return_value = []

    run(qtbot, discovery)

    fake_tool_locator.detect.assert_not_called()


def test_a_forced_tool_is_searched_for_again_whatever_is_stored(
    qtbot: QtBot, tools: ToolsSettings, discovery: ToolDiscovery, fake_tool_locator: Any
) -> None:
    """Detect forces the search, and what it finds replaces what was stored.

    **Test steps:**

    * store an install, make a search find another, and run forced for FFmpeg
    * verify the search ran and replaced the stored list
    """
    tools.set_detection(FFMPEG_TOOL.ID, ToolDetection(True, (INSTALL,)))
    fake_tool_locator.detect.return_value = [OTHER]

    run(qtbot, discovery, (FFMPEG_TOOL.ID,))

    assert tools.detection(FFMPEG_TOOL.ID) == ToolDetection(True, (OTHER,))


def test_a_search_that_fails_leaves_the_tool_as_it_was_and_is_reported_done(
    qtbot: QtBot, tools: ToolsSettings, discovery: ToolDiscovery, fake_tool_locator: Any
) -> None:
    """A search that raises costs only its tool, which is tried again at the next start.

    **Test steps:**

    * make the search raise and run
    * verify the tool is still not searched for, and the run reported it done
    """
    fake_tool_locator.detect.side_effect = RuntimeError("boom")

    run(qtbot, discovery)

    assert tools.detection(FFMPEG_TOOL.ID) == ToolDetection(False, ())


def test_nothing_is_written_to_disk_by_a_search(
    qtbot: QtBot, tools: ToolsSettings, discovery: ToolDiscovery, fake_tool_locator: Any, mocker: Any
) -> None:
    """The settings are written when the app writes them, not when a tool is found.

    **Test steps:**

    * spy on the settings' ``save`` and run a search that finds an install
    * verify it was never called
    """
    save = mocker.spy(tools, "save")
    fake_tool_locator.detect.return_value = [INSTALL]

    run(qtbot, discovery)

    save.assert_not_called()


@mark.usefixtures("qapp")
def test_what_a_stopped_run_still_reports_is_ignored(
    mocker: MockerFixture, tools: ToolsSettings, discovery: ToolDiscovery, fake_tool_locator: Any
) -> None:
    """Closing the app stops the run; a result already on its way must not be recorded after.

    **Test steps:**

    * make the search wait, start a run and stop it, then let the search finish and its thread end
    * let the GUI thread receive what it posted
    * verify the late report was posted and recorded nothing
    """
    release = threading.Event()

    def wait_then_find(_tool: object) -> list[ToolCandidate]:
        assert release.wait(5)
        return [INSTALL]

    fake_tool_locator.detect.side_effect = wait_then_find
    posted = mocker.spy(PoolRelay, "post")
    done: list[str] = []
    discovery.tool_done.connect(done.append)

    discovery.start()
    discovery.stop()
    release.set()
    join_discovery()
    QCoreApplication.sendPostedEvents()

    assert posted.call_count == 1
    assert tools.detection(FFMPEG_TOOL.ID) == ToolDetection(False, ())
    assert not done


def test_a_run_already_stopped_visits_no_tool(
    tools: ToolsSettings, discovery: ToolDiscovery, fake_tool_locator: Any
) -> None:
    """A run outdated before it reaches a tool does not search for it.

    **Test steps:**

    * run the thread's work directly with its stop event already set
    * verify nothing was searched for, verified, posted or recorded
    """
    stop = threading.Event()
    stop.set()
    plan = [(FFMPEG_TOOL, ToolDetection(), False)]
    relay = Mock(spec=PoolRelay)

    discovery._ToolDiscovery__run(relay, 1, stop, plan)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    fake_tool_locator.detect.assert_not_called()
    relay.post.assert_not_called()
    assert tools.detection(FFMPEG_TOOL.ID) == ToolDetection()


@mark.usefixtures("qapp")
def test_a_report_to_a_discovery_that_was_deleted_is_dropped(
    mocker: MockerFixture, tools: ToolsSettings, fake_tool_locator: Any
) -> None:
    """The window may be gone while the thread is still searching: its report still goes into the relay, which finds
    the discovery gone and delivers nothing -- never an emit on the deleted discovery (#733).

    **Test steps:**

    * delete the discovery, then run the thread's work directly and let the GUI thread receive what it posted
    * verify the search ran, its report was posted, and nothing was delivered or recorded
    """
    fake_tool_locator.detect.return_value = [INSTALL]
    deliver = mocker.patch.object(ToolDiscovery, "_ToolDiscovery__deliver", autospec=True)
    relay = PoolRelay.instance()
    posted = mocker.spy(relay, "post")
    deleted = ToolDiscovery(tools, fake_tool_locator)
    plan = [(FFMPEG_TOOL, ToolDetection(), False)]
    delete(deleted)

    deleted._ToolDiscovery__run(relay, 1, threading.Event(), plan)  # type: ignore[attr-defined]  # pylint: disable=protected-access
    QCoreApplication.sendPostedEvents()

    fake_tool_locator.detect.assert_called_once_with(FFMPEG_TOOL)
    assert posted.call_count == 1
    deliver.assert_not_called()
    assert tools.detection(FFMPEG_TOOL.ID) == ToolDetection()


def test_the_shared_discovery_is_one_object_over_the_shared_settings() -> None:
    """The start-up search and the Tools page's Detect are the same run.

    **Test steps:**

    * ask for the shared discovery twice
    * verify it is the same object
    """
    assert shared_tool_discovery() is shared_tool_discovery()


def test_an_install_the_search_judged_unusable_is_logged_and_not_recorded(
    qtbot: QtBot, tools: ToolsSettings, discovery: ToolDiscovery, fake_tool_locator: Any, caplog: LogCaptureFixture
) -> None:
    """Nobody acts on an unusable row in the Tools page, so a search keeps the usable installs and logs the rest
    (#319, #592).

    **Test steps:**

    * make the search find a usable install, a static build and one too old
    * verify only the usable one is recorded, and each of the others was logged at WARNING with its folder and reason
    """
    static = ToolCandidate(Path("/static/bin"), "scoop", ToolStatus.NO_LIBRARIES, None, "A static build.")
    old = ToolCandidate(Path("/old/bin"), "PATH", ToolStatus.TOO_OLD, (2, 0), "Version 3.0 or newer is needed.")
    fake_tool_locator.detect.return_value = [static, INSTALL, old]

    with caplog.at_level(logging.WARNING, logger="rehuco_agent.settings.tool_discovery"):
        run(qtbot, discovery)

    assert tools.detection(FFMPEG_TOOL.ID) == ToolDetection(True, (INSTALL,))
    said = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert any(str(static.folder) in line and "A static build." in line for line in said)
    assert any(str(old.folder) in line and "3.0 or newer" in line for line in said)
    assert not any(str(INSTALL.folder) in line for line in said)
