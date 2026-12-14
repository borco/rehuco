"""Tests for `PersonaBrowser` and `BrowserPageFetcher`: no real browser or process, `start_driver` and
`subprocess.Popen` both mocked (#278)."""

import subprocess
from pathlib import Path
from unittest.mock import MagicMock

from pytest import mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core.scraping.browser_fetcher import (
    RESPONSE_STATUS_SCRIPT,
    BrowserPageFetcher,
    PersonaBrowser,
    shared_persona_browser,
)
from rehuco_core.scraping.protocols import FetchError
from rehuco_core.scraping.results import Page
from rehuco_core.scraping.scrapers_settings import Browser, ScrapersSettings
from selenium.common.exceptions import WebDriverException

URL = "https://example.com/page"
DATA = Path(Path.cwd().anchor) / "data"
"""A profile's data folder; nothing is read there."""

PROFILE = Path(Path.cwd().anchor) / "persona"
"""The persona folder handed to the browser; nothing is read there."""


def fake_driver(
    mocker: MockerFixture, *, final_url: str = URL, html: str = "<html></html>", status: object = None
) -> MagicMock:
    """A `WebDriver` stand-in whose navigation resolves immediately with a ready page.

    :param status: what the page's Navigation Timing entry reports as its ``responseStatus``
        (:data:`~rehuco_core.scraping.browser_fetcher.RESPONSE_STATUS_SCRIPT`); every other script
        answers ``"complete"``, the ready state the navigation waits for.
    """
    driver = mocker.Mock()
    driver.execute_script.side_effect = lambda script: status if script == RESPONSE_STATUS_SCRIPT else "complete"
    driver.current_url = final_url
    driver.page_source = html
    return driver


def fetch_once(browser: PersonaBrowser, *, headless: bool = True) -> Page:
    """Fetch :data:`URL` on a lease of its own, closed after it -- a scrape of one page.

    :param browser: the persona browser.
    :param headless: whether the session runs with no visible window.
    :returns: the page.
    """
    with browser.lease(Browser.FIREFOX, PROFILE, headless=headless, checkpoint=None) as lease:
        return lease.fetch(URL)


def fake_process(mocker: MockerFixture, *, alive: bool = True) -> MagicMock:
    """A `subprocess.Popen` stand-in.

    :param alive: whether :meth:`poll` answers `None` (still running) or an exit code.
    """
    process = mocker.Mock()
    process.poll.return_value = None if alive else 0
    return process


# region open_for_login


def test_open_for_login_launches_the_plain_command_and_tracks_the_process(mocker: MockerFixture) -> None:
    """Opening for login runs `login_command`'s plain command line through a bare `subprocess.Popen`
    -- never Selenium -- and keeps the process, for a later `reset` to find (#278).

    **Test steps:**

    * stand in for `login_command` and `subprocess.Popen`
    * open for login
    * verify the command was built for the browser's persona folder and run through Popen
    """
    process = fake_process(mocker)
    popen = mocker.patch("rehuco_core.scraping.browser_fetcher.subprocess.Popen", return_value=process)
    login_command = mocker.patch(
        "rehuco_core.scraping.browser_drivers.login_command", return_value=["firefox", "-profile", "x"]
    )
    browser = PersonaBrowser()

    browser.open_for_login(Browser.FIREFOX, PROFILE)

    login_command.assert_called_once_with(Browser.FIREFOX, PROFILE, None)
    popen.assert_called_once_with(["firefox", "-profile", "x"])


def test_open_for_login_passes_a_url_through_to_login_command(mocker: MockerFixture) -> None:
    """A ``url`` passed to `open_for_login` reaches `login_command`, for it to append as a trailing
    argument -- what lets a scraper's own site link open as a new tab in an already-open persona window
    (#278).

    **Test steps:**

    * stand in for `login_command` and `subprocess.Popen`
    * open for login with a url
    * verify `login_command` was called with it
    """
    process = fake_process(mocker)
    mocker.patch("rehuco_core.scraping.browser_fetcher.subprocess.Popen", return_value=process)
    login_command = mocker.patch(
        "rehuco_core.scraping.browser_drivers.login_command", return_value=["firefox", "-profile", "x", "url"]
    )
    browser = PersonaBrowser()

    browser.open_for_login(Browser.FIREFOX, PROFILE, "https://example.com/page")

    login_command.assert_called_once_with(Browser.FIREFOX, PROFILE, "https://example.com/page")


def test_open_for_login_with_no_url_passes_none_through_to_login_command(mocker: MockerFixture) -> None:
    """With no ``url`` (the default), `login_command` still receives `None` explicitly, its own "open on
    nothing in particular" shape (#278)."""
    process = fake_process(mocker)
    mocker.patch("rehuco_core.scraping.browser_fetcher.subprocess.Popen", return_value=process)
    login_command = mocker.patch(
        "rehuco_core.scraping.browser_drivers.login_command", return_value=["firefox", "-profile", "x"]
    )
    browser = PersonaBrowser()

    browser.open_for_login(Browser.FIREFOX, PROFILE)

    login_command.assert_called_once_with(Browser.FIREFOX, PROFILE, None)


def test_open_for_login_with_a_live_process_launches_again_without_replacing_it(mocker: MockerFixture) -> None:
    """Calling Open for login a second time while the first is still alive launches the command again
    (the browser's own single-instance-per-profile remoting brings the window forward) but keeps
    tracking the *original* process, not the new short-lived one the OS remoting call itself is (#278).

    **Test steps:**

    * open for login, with a process that answers alive
    * open for login again, with a second Popen call answering a different process
    * reset, and verify the *first* process was the one asked to terminate
    """
    first = fake_process(mocker, alive=True)
    second = fake_process(mocker, alive=False)
    popen = mocker.patch("rehuco_core.scraping.browser_fetcher.subprocess.Popen", side_effect=[first, second])
    mocker.patch("rehuco_core.scraping.browser_drivers.login_command", return_value=["firefox"])
    mocker.patch("rehuco_core.scraping.browser_fetcher.shutil.rmtree")
    browser = PersonaBrowser()

    browser.open_for_login(Browser.FIREFOX, PROFILE)
    browser.open_for_login(Browser.FIREFOX, PROFILE)

    assert popen.call_count == 2
    browser.reset(Browser.FIREFOX, PROFILE)
    first.terminate.assert_called_once_with()
    second.terminate.assert_not_called()


def test_open_for_login_with_a_dead_tracked_process_launches_fresh(mocker: MockerFixture) -> None:
    """A previously-tracked process that has since exited is replaced by the new one (#278).

    **Test steps:**

    * open for login, with a process that has already exited
    * open for login again, with a second, alive process
    * reset, and verify the *second* process is the one tracked now
    """
    first = fake_process(mocker, alive=False)
    second = fake_process(mocker, alive=True)
    mocker.patch("rehuco_core.scraping.browser_fetcher.subprocess.Popen", side_effect=[first, second])
    mocker.patch("rehuco_core.scraping.browser_drivers.login_command", return_value=["firefox"])
    mocker.patch("rehuco_core.scraping.browser_fetcher.shutil.rmtree")
    browser = PersonaBrowser()

    browser.open_for_login(Browser.FIREFOX, PROFILE)
    browser.open_for_login(Browser.FIREFOX, PROFILE)

    browser.reset(Browser.FIREFOX, PROFILE)
    second.terminate.assert_called_once_with()


def test_open_for_login_reports_a_missing_browser(mocker: MockerFixture) -> None:
    """`login_command`'s `FileNotFoundError` becomes a `FetchError` naming the browser (#278)."""
    mocker.patch(
        "rehuco_core.scraping.browser_drivers.login_command",
        side_effect=FileNotFoundError("Firefox was not found on this machine."),
    )
    browser = PersonaBrowser()

    with raises(FetchError, match="Firefox"):
        browser.open_for_login(Browser.FIREFOX, PROFILE)


def test_open_for_login_reports_a_process_that_could_not_start(mocker: MockerFixture) -> None:
    """A `Popen` failure (e.g. permission denied) becomes a `FetchError` too (#278)."""
    mocker.patch("rehuco_core.scraping.browser_drivers.login_command", return_value=["firefox"])
    mocker.patch("rehuco_core.scraping.browser_fetcher.subprocess.Popen", side_effect=OSError("denied"))
    browser = PersonaBrowser()

    with raises(FetchError, match="Firefox"):
        browser.open_for_login(Browser.FIREFOX, PROFILE)


# endregion


# region fetch


def test_every_scrape_starts_and_quits_a_session_of_its_own(mocker: MockerFixture) -> None:
    """Every scrape starts its own short-lived Selenium session and quits it -- nothing is left live for the next,
    login and scraping being different processes entirely (#278).

    **Test steps:**

    * stand in for `start_driver`
    * fetch twice, on a lease each
    * verify a fresh driver was started, navigated and quit, both times
    """
    drivers = [fake_driver(mocker), fake_driver(mocker)]
    start_driver = mocker.patch("rehuco_core.scraping.browser_drivers.start_driver", side_effect=drivers)
    browser = PersonaBrowser()

    fetch_once(browser)
    fetch_once(browser)

    assert start_driver.call_count == 2
    for driver in drivers:
        driver.get.assert_called_once_with(URL)
        driver.quit.assert_called_once_with()


def test_fetch_quits_the_driver_even_when_not_headless(mocker: MockerFixture) -> None:
    """A visible fetch is quit just the same as a headless one -- unlike the old live-session design,
    nothing about `fetch` is left running for `open_for_login` to find, since the two no longer share
    anything but the profile folder (#278)."""
    driver = fake_driver(mocker)
    mocker.patch("rehuco_core.scraping.browser_drivers.start_driver", return_value=driver)
    browser = PersonaBrowser()

    fetch_once(browser, headless=False)

    driver.quit.assert_called_once_with()


def test_fetch_returns_the_fetched_page(mocker: MockerFixture) -> None:
    """A successful fetch returns the page the driver resolved (#278)."""
    driver = fake_driver(mocker, final_url="https://example.com/final", html="<p>hi</p>")
    mocker.patch("rehuco_core.scraping.browser_drivers.start_driver", return_value=driver)
    browser = PersonaBrowser()

    page = fetch_once(browser)

    assert page == Page(url=URL, final_url="https://example.com/final", html="<p>hi</p>")


@mark.parametrize("status", [param(200, id="200"), param(503, id="503"), param(429, id="429")])
def test_fetch_carries_the_status_the_browser_reports(mocker: MockerFixture, status: int) -> None:
    """The page's HTTP status comes from its Navigation Timing entry, so a scraper can read a refusal
    through the browser the same way it does over plain HTTP (#369)."""
    mocker.patch("rehuco_core.scraping.browser_drivers.start_driver", return_value=fake_driver(mocker, status=status))

    page = fetch_once(PersonaBrowser())

    assert page.status == status


@mark.parametrize(
    "reported",
    [param(None, id="no-entry"), param(0, id="zero"), param(True, id="bool"), param("503", id="string")],
)
def test_a_status_the_browser_cannot_give_is_unknown(mocker: MockerFixture, reported: object) -> None:
    """Anything but a positive integer -- no entry, the ``0`` a browser without the field reports, a
    stray bool or string -- reads as an unknown status rather than a made-up one (#369)."""
    mocker.patch("rehuco_core.scraping.browser_drivers.start_driver", return_value=fake_driver(mocker, status=reported))

    page = fetch_once(PersonaBrowser())

    assert page.status is None


def test_a_status_script_that_raises_does_not_fail_the_fetch(mocker: MockerFixture) -> None:
    """The status is extra information: a browser refusing the script still returns the loaded page,
    with an unknown status (#369)."""
    driver = fake_driver(mocker)

    def run(script: str) -> object:
        if script == RESPONSE_STATUS_SCRIPT:
            raise WebDriverException("no performance API")
        return "complete"

    driver.execute_script.side_effect = run
    mocker.patch("rehuco_core.scraping.browser_drivers.start_driver", return_value=driver)

    page = fetch_once(PersonaBrowser())

    assert page.status is None
    assert page.html == "<html></html>"


def test_a_driver_that_fails_to_quit_is_tolerated(mocker: MockerFixture) -> None:
    """A driver whose own `quit` raises -- the process was likely already gone -- does not fail the
    fetch that already succeeded (#278)."""
    driver = fake_driver(mocker)
    driver.quit.side_effect = OSError("already gone")
    mocker.patch("rehuco_core.scraping.browser_drivers.start_driver", return_value=driver)
    browser = PersonaBrowser()

    page = fetch_once(browser)  # must not raise

    assert page.url == URL


def test_a_webdriverexception_during_navigation_becomes_a_fetcherror(mocker: MockerFixture) -> None:
    """A `WebDriverException` while loading the page is wrapped as `FetchError`, and the driver is still
    quit (#278).

    **Test steps:**

    * stand in for a driver whose navigation raises
    * fetch
    * verify `FetchError` is raised, naming the URL, and the driver was quit anyway
    """
    driver = fake_driver(mocker)
    driver.get.side_effect = WebDriverException("boom")
    mocker.patch("rehuco_core.scraping.browser_drivers.start_driver", return_value=driver)
    browser = PersonaBrowser()

    with raises(FetchError, match=URL):
        fetch_once(browser)

    driver.quit.assert_called_once_with()


def test_a_failed_start_names_the_persona_being_possibly_open_for_login(mocker: MockerFixture) -> None:
    """A `WebDriverException` starting the driver -- the shape a locked profile fails with -- points at
    the login window as the likely cause, since that failure otherwise reads as an opaque driver error
    (#278)."""
    mocker.patch("rehuco_core.scraping.browser_drivers.start_driver", side_effect=WebDriverException("in use"))
    browser = PersonaBrowser()

    with raises(FetchError, match="persona browser is open for login"):
        fetch_once(browser)


# endregion


# region reset


def test_reset_with_no_login_process_only_deletes_the_folder(mocker: MockerFixture) -> None:
    """Reset with nothing open just deletes the folder (#278)."""
    rmtree = mocker.patch("rehuco_core.scraping.browser_fetcher.shutil.rmtree")
    browser = PersonaBrowser()

    browser.reset(Browser.CHROME, PROFILE)

    rmtree.assert_called_once_with(PROFILE, ignore_errors=False)


def test_reset_terminates_a_live_login_process_before_deleting(mocker: MockerFixture) -> None:
    """Reset asks a still-open login window to close, and waits for it, before deleting the profile it
    holds open (#278).

    **Test steps:**

    * open for login, with a process that reports alive until asked to terminate
    * reset
    * verify terminate was called and the folder was deleted only after
    """
    process = fake_process(mocker, alive=True)
    mocker.patch("rehuco_core.scraping.browser_fetcher.subprocess.Popen", return_value=process)
    mocker.patch("rehuco_core.scraping.browser_drivers.login_command", return_value=["firefox"])
    rmtree = mocker.patch("rehuco_core.scraping.browser_fetcher.shutil.rmtree")
    browser = PersonaBrowser()
    browser.open_for_login(Browser.FIREFOX, PROFILE)

    browser.reset(Browser.FIREFOX, PROFILE)

    process.terminate.assert_called_once_with()
    process.wait.assert_called_once()
    rmtree.assert_called_once_with(PROFILE, ignore_errors=False)


def test_reset_kills_a_login_process_that_does_not_terminate(mocker: MockerFixture) -> None:
    """A login window that ignores `terminate` is force-killed rather than left blocking the reset
    forever (#278)."""
    process = fake_process(mocker, alive=True)
    process.wait.side_effect = [subprocess.TimeoutExpired(cmd="firefox", timeout=10), None]
    mocker.patch("rehuco_core.scraping.browser_fetcher.subprocess.Popen", return_value=process)
    mocker.patch("rehuco_core.scraping.browser_drivers.login_command", return_value=["firefox"])
    mocker.patch("rehuco_core.scraping.browser_fetcher.shutil.rmtree")
    browser = PersonaBrowser()
    browser.open_for_login(Browser.FIREFOX, PROFILE)

    browser.reset(Browser.FIREFOX, PROFILE)

    process.kill.assert_called_once_with()


def test_reset_logs_a_warning_when_a_killed_process_still_does_not_exit(mocker: MockerFixture) -> None:
    """A login window that outlives even `kill` -- the last resort after `terminate` already failed --
    is logged and tolerated rather than raised, so a reset that cannot confirm the process is gone
    still goes on to try deleting the folder (#278)."""
    process = fake_process(mocker, alive=True)
    process.wait.side_effect = subprocess.TimeoutExpired(cmd="firefox", timeout=10)
    mocker.patch("rehuco_core.scraping.browser_fetcher.subprocess.Popen", return_value=process)
    mocker.patch("rehuco_core.scraping.browser_drivers.login_command", return_value=["firefox"])
    rmtree = mocker.patch("rehuco_core.scraping.browser_fetcher.shutil.rmtree")
    browser = PersonaBrowser()
    browser.open_for_login(Browser.FIREFOX, PROFILE)

    browser.reset(Browser.FIREFOX, PROFILE)  # must not raise

    process.kill.assert_called_once_with()
    rmtree.assert_called_once()


def test_reset_does_not_delete_twice_in_a_row_without_reopening(mocker: MockerFixture) -> None:
    """A second reset with no login reopened in between does not try to terminate a process again --
    the tracked one was already popped (#278)."""
    process = fake_process(mocker, alive=True)
    mocker.patch("rehuco_core.scraping.browser_fetcher.subprocess.Popen", return_value=process)
    mocker.patch("rehuco_core.scraping.browser_drivers.login_command", return_value=["firefox"])
    mocker.patch("rehuco_core.scraping.browser_fetcher.shutil.rmtree")
    browser = PersonaBrowser()
    browser.open_for_login(Browser.FIREFOX, PROFILE)
    browser.reset(Browser.FIREFOX, PROFILE)
    process.terminate.reset_mock()

    browser.reset(Browser.FIREFOX, PROFILE)

    process.terminate.assert_not_called()


def test_reset_propagates_a_delete_failure(mocker: MockerFixture) -> None:
    """A folder `shutil.rmtree` cannot delete (e.g. a file still locked) is not swallowed (#278)."""
    mocker.patch("rehuco_core.scraping.browser_fetcher.shutil.rmtree", side_effect=OSError("locked"))
    browser = PersonaBrowser()

    with raises(OSError, match="locked"):
        browser.reset(Browser.FIREFOX, PROFILE)


# endregion


def test_shared_persona_browser_is_a_singleton() -> None:
    """The shared accessor returns the same instance every call (#278)."""
    assert shared_persona_browser() is shared_persona_browser()


def test_browser_page_fetcher_loads_every_page_in_one_session(mocker: MockerFixture) -> None:
    """A scraper that asks for several pages gets them all from one browser window, with the browser and headless
    flag settings ask for; closing the fetcher quits it and frees the profile (#278, #701).

    **Test steps:**

    * stand in for `start_driver`, and for the shared persona browser by one of this test's own
    * build a `BrowserPageFetcher` with ``show_browser=True`` and verify no browser was started yet
    * fetch seven pages and verify one Chrome was started, with a window, and navigated to each
    * close the fetcher twice and verify it was quit once, and that a later scrape starts a session of its own
    """
    driver, later = fake_driver(mocker), fake_driver(mocker)
    start_driver = mocker.patch("rehuco_core.scraping.browser_drivers.start_driver", side_effect=[driver, later])
    browser = PersonaBrowser()
    mocker.patch("rehuco_core.scraping.browser_fetcher.shared_persona_browser", return_value=browser)
    fetcher = BrowserPageFetcher(ScrapersSettings(data_folder=DATA, browser=Browser.CHROME, show_browser=True))
    start_driver.assert_not_called()
    urls = [f"{URL}/{number}" for number in range(7)]

    pages = [fetcher.fetch(url) for url in urls]

    start_driver.assert_called_once_with(Browser.CHROME, headless=False, profile_folder=DATA / "persona" / "chrome")
    assert [page.url for page in pages] == urls
    assert [call.args for call in driver.get.call_args_list] == [(url,) for url in urls]
    driver.quit.assert_not_called()

    fetcher.close()
    fetcher.close()

    driver.quit.assert_called_once_with()
    fetch_once(browser)
    later.get.assert_called_once_with(URL)


def test_a_page_that_fails_to_load_leaves_the_next_one_a_fresh_session(mocker: MockerFixture) -> None:
    """A session that failed may be gone -- its window closed by hand -- so the rest of the scrape's pages are not
    failed by it.

    **Test steps:**

    * stand in for a driver whose navigation raises, then one that loads
    * fetch twice through one fetcher
    * verify the first fails as a fetch error with its driver quit, and the second is loaded by a new one
    """
    dead, fresh = fake_driver(mocker), fake_driver(mocker)
    dead.get.side_effect = WebDriverException("no such window")
    mocker.patch("rehuco_core.scraping.browser_drivers.start_driver", side_effect=[dead, fresh])
    mocker.patch("rehuco_core.scraping.browser_fetcher.shared_persona_browser", return_value=PersonaBrowser())
    fetcher = BrowserPageFetcher(ScrapersSettings(data_folder=DATA, browser=Browser.FIREFOX))

    with raises(FetchError, match="no such window"):
        fetcher.fetch(URL)
    page = fetcher.fetch(URL)

    dead.quit.assert_called_once_with()
    assert page.url == URL
    fetcher.close()
    fresh.quit.assert_called_once_with()
