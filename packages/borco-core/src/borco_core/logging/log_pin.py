"""Ties a log record to a notice on screen by an id the notice carries too -- so the record can be found again, and
kept, for as long as the notice stands."""

from itertools import count
from logging import LogRecord
from threading import Lock
from typing import Any, ClassVar, Final

LOG_PIN_ATTRIBUTE: Final = "log_pin"
"""Attribute name a record's pin is stamped under on a `logging.LogRecord`: set through ``logging``'s own ``extra=``
(``LOG.warning("%s", text, extra=LogPin.stamp(pin))``)."""


class LogPin:
    """The pin ids a notice and its record share.

    An id is made by the notice's owner (:meth:`new`), logged with the record (:meth:`stamp`) and handed to whatever
    shows the notice; a log surface finds the record by it (:meth:`of`) and keeps it while the id is pinned. An id is
    an ``int``, unique for the whole run and never reused, so a notice shown again later carries a new one.
    """

    __counter: ClassVar = count()
    __lock: ClassVar = Lock()

    @staticmethod
    def new() -> int:
        """Make a pin id no record has carried yet.

        :returns: the id.
        """
        with LogPin.__lock:
            return next(LogPin.__counter)

    @staticmethod
    def stamp(pin: int) -> dict[str, Any]:
        """The ``extra=`` that stamps ``pin`` on a record.

        :param pin: the pin id.
        :returns: the mapping to pass as a logging call's ``extra``.
        """
        return {LOG_PIN_ATTRIBUTE: pin}

    @staticmethod
    def of(record: LogRecord) -> int | None:
        """Say which pin ``record`` carries.

        :param record: the record to read.
        :returns: its pin id; ``None`` when it carries none, or carries something that is not an ``int`` -- an
            ``extra`` is outside input, and a surface showing a record must not fail on one.
        """
        pin = getattr(record, LOG_PIN_ATTRIBUTE, None)
        return pin if isinstance(pin, int) and not isinstance(pin, bool) else None
