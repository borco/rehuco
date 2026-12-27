"""Tests for the node's records as its host shows them (#796)."""

import io
import logging

from pytest import LogCaptureFixture, mark
from rehuco_node.host_log import host_handler, relay


def test_a_record_reaches_the_host_as_it_was(caplog: LogCaptureFixture) -> None:
    """One line carries a record's name, level, time, message and traceback.

    **Test steps:**

    * send a failure's record through the handler, then relay the line written
    * verify one line, and a record with the same parts
    """
    stream = io.StringIO()
    failure = (OSError, OSError("disk gone"), None)
    sent = logging.LogRecord("rehuco_node.web_app", logging.ERROR, __file__, 7, "no %s", ("luck",), failure)
    host_handler(stream).handle(sent)
    lines = stream.getvalue().splitlines()
    caplog.set_level(logging.INFO)

    relay(lines[0])

    assert len(lines) == 1
    [record] = caplog.records
    assert (record.name, record.levelno, record.created) == ("rehuco_node.web_app", logging.ERROR, sent.created)
    assert record.getMessage() == "no luck"
    assert "OSError: disk gone" in (record.exc_text or "")


def test_a_record_below_the_hosts_level_is_dropped(caplog: LogCaptureFixture) -> None:
    """The host's own levels apply to the node's records.

    **Test steps:**

    * send an info record, and relay it with the logger set to warnings only
    """
    stream = io.StringIO()
    host_handler(stream).handle(logging.LogRecord("rehuco_node.quiet", logging.INFO, __file__, 1, "hi", (), None))
    caplog.set_level(logging.WARNING, logger="rehuco_node.quiet")

    relay(stream.getvalue().rstrip())

    assert not caplog.records


@mark.parametrize("line", ["Traceback (most recent call last):", "[1]", "{}"])
def test_any_other_line_is_a_warning(caplog: LogCaptureFixture, line: str) -> None:
    """What is no record is still shown, and an empty line is not.

    **Test steps:**

    * relay the line, then an empty one
    """
    relay(line)
    relay("")

    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
        (logging.WARNING, f"the local node wrote: {line}")
    ]
