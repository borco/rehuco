"""Running a PowerShell script elevated, for the few things that need it: crash-dump retention (#363) and the node's
firewall rule (#515).

A script is always handed over as readable text, never encoded, so whoever is asked for permission can read in the
command line what is about to run.

Windows-only.
"""

import logging
import subprocess  # nosec B404  # only ever runs an unelevated PowerShell that self-elevates via Start-Process
from typing import Final

LOG: Final = logging.getLogger(__name__)

CREATE_NO_WINDOW: Final = 0x08000000
"""Windows process-creation flag so an unelevated PowerShell never flashes a console."""

SINGLE_QUOTES: Final = "'\u2018\u2019\u201a\u201b"
"""Every character PowerShell takes for a single quote: any of them ends a literal string unless doubled."""


def quoted(text: str) -> str:
    """``text`` as a PowerShell literal string.

    :param text: the text.
    """
    return "'" + "".join(char * 2 if char in SINGLE_QUOTES else char for char in text) + "'"


def run_elevated(script: str) -> None:
    """Run ``script`` under one elevated PowerShell, prompting UAC once for the inner process only.

    The outer, unelevated PowerShell relaunches itself elevated through ``Start-Process -Verb RunAs
    -Wait``. ``Start-Process`` joins its arguments into one command line without quoting any, so the script is
    quoted here as that command line needs it (:func:`subprocess.list2cmdline`), and then as a literal of the
    outer script. Neither process shows a window: the outer gets ``CREATE_NO_WINDOW`` and the inner
    ``-WindowStyle Hidden``.

    Nothing is returned: a canceled prompt and a failed script are found by reading back what the script was to do.

    :param script: the PowerShell script to run elevated.
    """
    outer_script = (
        "Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden "
        f"-ArgumentList '-NoProfile','-WindowStyle','Hidden','-Command',{quoted(subprocess.list2cmdline([script]))}"
    )
    try:
        subprocess.run(  # nosec B603 B607  # "powershell" resolved off PATH, fixed arguments, never a shell
            ["powershell", "-NoProfile", "-Command", outer_script],
            check=False,
            creationflags=CREATE_NO_WINDOW,
        )
    except OSError:
        LOG.warning("Could not run elevated PowerShell", exc_info=True)
