"""What `Tools ▸ Manage Caches…` remembers between runs: the dialog's own geometry (#731)."""

from dataclasses import dataclass, field
from typing import Final, cast

from PySide6.QtCore import QByteArray, QSettings

GROUP: Final = "catalog_caches_dialog"
GEOMETRY_KEY: Final = "geometry"


@dataclass
class CatalogCachesDialogSettings:
    """The dialog's saved geometry.

    Owned by the dialog itself, loaded and saved directly rather than through a process-wide shared instance, as
    :class:`~rehuco_agent.settings.conversion_backups_dialog_settings.ConversionBackupsDialogSettings` is: nothing else
    reads or writes it while the dialog is open.
    """

    geometry: bytes = field(default=b"")
    """The dialog's ``saveGeometry()`` blob, or empty before any session has been saved."""

    def load(self, settings: QSettings) -> None:
        """Replace the current values with what's in persistent storage.

        :param settings: the ``QSettings`` to read from.
        """
        settings.beginGroup(GROUP)
        state = cast(QByteArray, settings.value(GEOMETRY_KEY, QByteArray(), type=QByteArray))
        self.geometry = bytes(state.data())
        settings.endGroup()

    def save(self, settings: QSettings) -> None:
        """Save the current values to persistent storage.

        :param settings: the ``QSettings`` to write to.
        """
        settings.beginGroup(GROUP)
        settings.setValue(GEOMETRY_KEY, QByteArray(self.geometry))
        settings.endGroup()
