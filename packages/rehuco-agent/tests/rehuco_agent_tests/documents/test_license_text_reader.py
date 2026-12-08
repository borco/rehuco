"""Tests for the reader of a license's text (#705, #722, [[assets#licenses]]): read off the GUI thread, handed back
with the license it was asked for, and a failure logged and announced.

Fab's readers are tested with them (:mod:`~rehuco_agent_tests.scraping.sites.test_fab_license_texts`); here the read
is patched.
"""

import datetime
import logging
import threading
from typing import Final

from PySide6.QtCore import QCoreApplication
from pytest import LogCaptureFixture, mark
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.license_text_reader import LicenseTextReader
from rehuco_agent.pool_relay import PoolRelay
from rehuco_agent.scraping.library_site import StoreLicenseText, StoreOfflineError
from rehuco_agent.scraping.protocols import FetchError
from rehuco_core import LicenseTerms
from shiboken6 import delete

URL: Final = "https://www.fab.com/eula"
TERMS: Final = StoreLicenseText(LicenseTerms("Standard License", URL, datetime.date(2026, 11, 26), "Terms."), "hash")
READ_URL: Final = "rehuco_agent.documents.license_text_reader.FabLicenseTexts.read_url"


def test_a_text_read_is_handed_back_with_its_license_off_the_gui_thread(qtbot: QtBot, mocker: MockerFixture) -> None:
    """**Test steps:**

    * have the read answer a text, and record the thread it ran on
    * read a license's text
    * verify the text arrived with the license and the address, and the read ran on another thread
    """
    threads: list[threading.Thread] = []

    def read(_self: object, url: str) -> StoreLicenseText:
        threads.append(threading.current_thread())
        assert url == URL
        return TERMS

    mocker.patch(READ_URL, read)
    reader = LicenseTextReader()

    with qtbot.waitSignal(reader.text_read) as arrived:
        reader.read("fab-standard", URL)

    assert arrived.args == ["fab-standard", URL, TERMS]
    assert threads and threads[0] is not threading.main_thread()


@mark.parametrize("error", [StoreOfflineError("offline"), FetchError("not JSON")])
def test_a_text_that_cannot_be_read_is_logged_and_announced_and_no_text_arrives(
    qtbot: QtBot, mocker: MockerFixture, caplog: LogCaptureFixture, error: Exception
) -> None:
    """A comparison says why the store's text is missing (#722); the License list does not listen.

    **Test steps:**

    * have the read fail as the store being offline, and as an answer that is no text
    * verify a warning names the license and the address, the failure arrived with them and the error's words, and no
      text arrived
    """
    mocker.patch(READ_URL, side_effect=error)
    reader = LicenseTextReader()

    with (
        caplog.at_level(logging.WARNING),
        qtbot.assertNotEmitted(reader.text_read, wait=50),
        qtbot.waitSignal(reader.read_failed) as failed,
    ):
        reader.read("fab-standard", URL)

    assert failed.args == ["fab-standard", URL, str(error)]
    assert "fab-standard" in caplog.messages[-1]
    assert URL in caplog.messages[-1]


def test_an_unexpected_error_is_logged_with_its_stack_and_still_announced(
    qtbot: QtBot, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """An error no reader expects is a bug, but a comparison waiting on the text must still hear the read ended (#722).

    **Test steps:**

    * have the read raise an error of no expected kind
    * verify the failure arrived naming the address and the error, and an error was logged with its traceback
    """
    mocker.patch(READ_URL, side_effect=ValueError("bad markup"))
    reader = LicenseTextReader()

    with caplog.at_level(logging.ERROR), qtbot.waitSignal(reader.read_failed) as failed:
        reader.read("fab-standard", URL)

    assert failed.args == ["fab-standard", URL, f"The text could not be read from {URL}: bad markup"]
    assert any(record.exc_info is not None for record in caplog.records)


@mark.usefixtures("qapp")
@mark.parametrize("answer", [TERMS, StoreOfflineError("offline")])
def test_an_answer_after_the_reader_is_gone_is_dropped(mocker: MockerFixture, answer: object) -> None:
    """A document or a comparison closed while its license's text is read must not be handed the text, or the failure:
    the read still answers, into the relay, which finds the reader gone and delivers nothing -- never an emit on the
    deleted reader (#733).

    **Test steps:**

    * hold a read, delete the reader, then let the read answer a text, and in a second run fail
    * wait for the read's thread to end, and let the GUI thread receive what it posted
    * verify the answer was posted, nothing was delivered, and the thread raised nothing
    """
    release = threading.Event()
    escaped = mocker.patch("threading.excepthook")

    def read(_self: object, _url: str) -> StoreLicenseText:
        release.wait(5)
        if isinstance(answer, Exception):
            raise answer
        return TERMS

    mocker.patch(READ_URL, read)
    posted = mocker.spy(PoolRelay, "post")
    deliver = mocker.patch.object(LicenseTextReader, "_LicenseTextReader__deliver", autospec=True)
    fail = mocker.patch.object(LicenseTextReader, "_LicenseTextReader__fail", autospec=True)
    reader = LicenseTextReader()
    reader.read("fab-standard", URL)
    reading = next(thread for thread in threading.enumerate() if thread.name == "license-text-reader")

    delete(reader)
    release.set()
    reading.join(5)
    QCoreApplication.sendPostedEvents()

    assert not reading.is_alive()
    assert posted.call_count == 1
    deliver.assert_not_called()
    fail.assert_not_called()
    escaped.assert_not_called()


def test_an_address_no_reader_knows_brings_no_text(
    qtbot: QtBot, mocker: MockerFixture, caplog: LogCaptureFixture
) -> None:
    """**Test steps:**

    * have the read know no text for the address
    * verify it is logged, the failure arrived saying so, and no text arrived
    """
    mocker.patch(READ_URL, return_value=None)
    reader = LicenseTextReader()

    with (
        caplog.at_level(logging.INFO),
        qtbot.assertNotEmitted(reader.text_read, wait=50),
        qtbot.waitSignal(reader.read_failed) as failed,
    ):
        reader.read("mine", "https://example.com/mine")

    assert failed.args == ["mine", "https://example.com/mine", "No text is known at https://example.com/mine."]
    assert "mine" in caplog.messages[-1]
