"""Logging for any app, GUI or headless: what a record is about, carried ambiently, which parts are links, and which
notice it is pinned by."""

from .log_link import LOG_LINKS_ATTRIBUTE, LogLink
from .log_pin import LOG_PIN_ATTRIBUTE, LogPin
from .log_scope import LOG_SCOPE_ATTRIBUTE, LogScope
from .shared_rotating_file_handler import SharedRotatingFileHandler

__all__ = [
    "LOG_LINKS_ATTRIBUTE",
    "LOG_PIN_ATTRIBUTE",
    "LOG_SCOPE_ATTRIBUTE",
    "LogLink",
    "LogPin",
    "LogScope",
    "SharedRotatingFileHandler",
]
