"""Tests for LogPin: the id a notice on screen and its log record share (#709)."""

import logging

from borco_core.logging.log_pin import LOG_PIN_ATTRIBUTE, LogPin


def make_record(**extra: object) -> logging.LogRecord:
    """Build a record the way ``logging`` does, optionally carrying extras.

    :param extra: attributes to stamp on the record, as ``logging``'s own ``extra=`` would.
    :returns: the record.
    """
    record = logging.LogRecord("test", logging.WARNING, __file__, 1, "message", None, None)
    for name, value in extra.items():
        setattr(record, name, value)
    return record


def test_new_pins_are_never_reused() -> None:
    """Every pin made is one no record carried before.

    **Test steps:**

    * make a hundred pins
    * verify they are all different
    """
    pins = [LogPin.new() for _ in range(100)]

    assert len(set(pins)) == len(pins)


def test_a_pin_logged_through_its_extra_is_read_back() -> None:
    """A record logged with a pin's ``extra=`` says which pin it carries.

    **Test steps:**

    * log a record with a pin's extra into a capturing handler
    * verify the record reads back that pin, under the attribute the extra names
    """
    pin = LogPin.new()
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[method-assign]
    logger = logging.getLogger("borco_core.tests.log_pin")
    logger.propagate = False
    logger.addHandler(handler)
    try:
        logger.warning("%s", "a notice", extra=LogPin.stamp(pin))
    finally:
        logger.removeHandler(handler)

    assert LogPin.stamp(pin) == {LOG_PIN_ATTRIBUTE: pin}
    assert LogPin.of(records[0]) == pin


def test_a_record_without_a_pin_carries_none() -> None:
    """A record logged with no pin carries none.

    **Test steps:**

    * read the pin of a plain record
    * verify it is ``None``
    """
    assert LogPin.of(make_record()) is None


def test_something_other_than_an_int_is_no_pin() -> None:
    """An ``extra`` is outside input: a value that is not an ``int`` -- a bool included -- is no pin.

    **Test steps:**

    * read the pin of records carrying a string, a bool and a float under the attribute
    * verify each carries none
    """
    for value in ("7", True, 7.0):
        assert LogPin.of(make_record(**{LOG_PIN_ATTRIBUTE: value})) is None
