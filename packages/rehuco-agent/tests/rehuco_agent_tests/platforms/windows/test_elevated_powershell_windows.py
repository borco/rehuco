"""Tests for elevated_powershell_windows: one script run under one elevated PowerShell (#363, #515)."""

import subprocess

import pytest
from pytest import mark
from pytest_mock import MockerFixture
from rehuco_agent import elevated_powershell_windows


@mark.parametrize("quote", list(elevated_powershell_windows.SINGLE_QUOTES))
def test_a_literal_doubles_everything_powershell_reads_as_a_quote(quote: str) -> None:
    """A curly apostrophe in a path cannot end the string it is in.

    **Test steps:**

    * quote a path holding the character
    * verify it is doubled
    """
    assert elevated_powershell_windows.quoted(f"Ann{quote}s") == f"'Ann{quote}{quote}s'"


@mark.windows
def test_run_elevated_hands_the_script_over_as_readable_text(mocker: MockerFixture) -> None:
    """The elevated command line carries the script itself, nothing encoded.

    **Test steps:**

    * mock ``subprocess.run`` and run a script
    * verify it is in the outer script, quoted for the inner command line
    """
    run = mocker.patch(f"{elevated_powershell_windows.__name__}.subprocess.run")
    script = "Get-Item 'C:\\Program Files'"

    elevated_powershell_windows.run_elevated(script)

    outer = run.call_args[0][0][-1]
    assert "-Verb RunAs" in outer
    assert "Encoded" not in outer
    literal = elevated_powershell_windows.quoted(subprocess.list2cmdline([script]))
    assert outer.endswith(f"'-Command',{literal}")


@mark.windows
def test_run_elevated_logs_but_does_not_raise_when_powershell_cannot_be_launched(
    mocker: MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    """``run_elevated`` logs a warning rather than propagating when the outer, unelevated
    ``subprocess.run`` itself fails to launch (e.g. PowerShell missing from ``PATH``).

    **Test steps:**

    * mock ``subprocess.run`` to raise ``OSError``
    * run a script elevated
    * verify no exception propagates and a warning was logged
    """
    mocker.patch(f"{elevated_powershell_windows.__name__}.subprocess.run", side_effect=OSError("not found"))

    elevated_powershell_windows.run_elevated("exit 0")  # must not raise

    assert "Could not run elevated PowerShell" in caplog.text
