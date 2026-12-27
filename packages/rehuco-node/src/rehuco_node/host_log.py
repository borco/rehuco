"""The node's log records as its host shows them (#796, [[nodes#two-roles]]).

A node started by the agent writes each record to its stderr too, one JSON object per line, and the agent logs each as
a record of its own, with the node's logger name, level and time. A line keeps a traceback with its message.
"""

import json
import logging
from typing import Final, TextIO, override

LOG: Final = logging.getLogger(__name__)

RECORD_FIELDS: Final = (
    "name",
    "levelno",
    "levelname",
    "created",
    "msecs",
    "process",
    "processName",
    "threadName",
    "pathname",
    "module",
    "funcName",
    "lineno",
)
"""The parts of a record sent as they are; the message and the traceback are sent as text."""


class HostFormatter(logging.Formatter):
    """A record as one line of JSON."""

    @override
    def format(self, record: logging.LogRecord) -> str:
        fields = {name: getattr(record, name) for name in RECORD_FIELDS}
        fields["msg"] = record.getMessage()
        if record.exc_info:
            fields["exc_text"] = self.formatException(record.exc_info)
        return json.dumps(fields)


def host_handler(stream: TextIO) -> logging.Handler:
    """A handler writing each record as the host reads it.

    :param stream: what the host reads; the process's stderr.
    """
    handler = logging.StreamHandler(stream)
    handler.setFormatter(HostFormatter())
    return handler


def relay(line: str) -> None:
    """Log one line a hosted node wrote to its stderr, as the record it was.

    A line that is no record, such as what the interpreter prints when it cannot start, is logged as a warning.

    :param line: the line, without its end.
    """
    try:
        fields = json.loads(line)
        record = logging.makeLogRecord({name: fields[name] for name in (*RECORD_FIELDS, "msg")})
        record.exc_text = fields.get("exc_text")
        logger = logging.getLogger(record.name)
        enabled = logger.isEnabledFor(record.levelno)
    except ValueError, KeyError, TypeError:
        if line:
            LOG.warning("the local node wrote: %s", line)
        return
    if enabled:
        logger.handle(record)
