"""The license comparison's memory: its view, and whether it ignores whitespace ([[assets#licenses]], #722)."""

from dataclasses import dataclass, field
from typing import Final, cast

from PySide6.QtCore import QSettings

GROUP: Final = "license_compare_dialog"
TWO_PANES_KEY: Final = "two_panes"
IGNORE_WHITESPACE_KEY: Final = "ignore_whitespace"


@dataclass
class LicenseCompareDialogSettings:
    """The license comparison's *Two panes* and *Ignore whitespace*, as last toggled."""

    two_panes: bool = field(default=False)
    """Whether the texts are shown in two panes, else in one table pairing their lines."""

    ignore_whitespace: bool = field(default=False)
    """Whether lines differing in their blanks alone are taken as the same."""

    def load(self, settings: QSettings) -> None:
        """Replace the current values with what's in persistent storage.

        :param settings: the ``QSettings`` to read from.
        """
        settings.beginGroup(GROUP)
        self.two_panes = cast(bool, settings.value(TWO_PANES_KEY, False, type=bool))
        self.ignore_whitespace = cast(bool, settings.value(IGNORE_WHITESPACE_KEY, False, type=bool))
        settings.endGroup()

    def save(self, settings: QSettings) -> None:
        """Save the values to persistent storage.

        :param settings: the ``QSettings`` to write to.
        """
        settings.beginGroup(GROUP)
        settings.setValue(TWO_PANES_KEY, self.two_panes)
        settings.setValue(IGNORE_WHITESPACE_KEY, self.ignore_whitespace)
        settings.endGroup()
