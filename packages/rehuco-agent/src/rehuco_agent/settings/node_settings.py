"""Whether the local node runs beside the agent, and where it serves its web pages (#506, #515,
[[nodes#two-roles]])."""

from functools import lru_cache
from typing import Final, cast

from borco_pyside.core import SimpleProperty
from PySide6.QtCore import QObject, QSettings
from rehuco_node.listening import DEFAULT_PORT, ListenChoice

from .persistent_settings import persistent_settings

GROUP: Final = "node"
ENABLED_KEY: Final = "enabled"
SERVE_WEB_KEY: Final = "serve_web"
PORT_KEY: Final = "port"
LISTEN_ON_KEY: Final = "listen_on"

LAST_PORT: Final = 65535
"""The highest port there is."""


class NodeSettings(QObject):
    """Whether the agent starts the local node and keeps it running for as long as it runs itself, and what the node
    serves.

    A reactive ``QObject`` (``SimpleProperty``), like `TraySettings`: turning this off on the settings page
    stops the node the agent already hosts, and turning it on starts it, rather than only changing what the
    next launch does. :func:`shared_node_settings` is the single, process-wide instance the Local Node page's
    `NodeBlock` writes and `NodeHost` follows.

    :param parent: optional Qt parent.
    """

    enabled = SimpleProperty(True)
    """On by default: the node is what will serve the web pages and run the long jobs, and it costs the
    window nothing, since it starts a little after the window is up."""

    serve_web = SimpleProperty(True)
    """Whether the node serves web pages; off, it opens no port."""

    port = SimpleProperty(DEFAULT_PORT)
    """The port the web pages are served on."""

    listen_on = SimpleProperty(ListenChoice().text)
    """Where they are served, as :class:`~rehuco_node.listening.ListenChoice` writes it."""

    def load(self, settings: QSettings) -> None:
        """Replace the current values with what's in persistent storage; a value that cannot be one reads as its
        default.

        :param settings: the ``QSettings`` to read from.
        """
        settings.beginGroup(GROUP)
        self.enabled = cast(bool, settings.value(ENABLED_KEY, True, type=bool))
        self.serve_web = cast(bool, settings.value(SERVE_WEB_KEY, True, type=bool))
        port = str(settings.value(PORT_KEY, DEFAULT_PORT))
        self.port = int(port) if port.isdecimal() and 0 < int(port) <= LAST_PORT else DEFAULT_PORT
        try:
            self.listen_on = ListenChoice.parse(str(settings.value(LISTEN_ON_KEY, ListenChoice().text))).text
        except ValueError:
            self.listen_on = ListenChoice().text
        settings.endGroup()

    def save(self, settings: QSettings) -> None:
        """Save the current values to persistent storage.

        :param settings: the ``QSettings`` to write to.
        """
        settings.beginGroup(GROUP)
        settings.setValue(ENABLED_KEY, self.enabled)
        settings.setValue(SERVE_WEB_KEY, self.serve_web)
        settings.setValue(PORT_KEY, self.port)
        settings.setValue(LISTEN_ON_KEY, self.listen_on)
        settings.endGroup()


@lru_cache(maxsize=1)
def shared_node_settings() -> NodeSettings:
    """The single, process-wide `NodeSettings` instance, loaded from persistent storage on first call.

    :returns: the shared instance.
    """
    settings = NodeSettings()
    settings.load(persistent_settings())
    return settings
