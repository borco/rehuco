"""Tests for the detector's settings value (#324)."""

from pytest import mark, param
from rehuco_agent.settings.detector_choice import DetectorChoice, DetectorKind


@mark.parametrize(
    ("choice", "text"),
    [
        param(DetectorChoice(), "", id="none"),
        param(DetectorChoice(DetectorKind.MODEL, "small"), "model:small", id="a model"),
        param(DetectorChoice(DetectorKind.FILE, "C:/models/a:b.onnx", "aa"), "file:aa:C:/models/a:b.onnx", id="a file"),
        param(DetectorChoice(DetectorKind.FILE, "/a.onnx"), "file::/a.onnx", id="a file not read yet"),
        param(DetectorChoice(DetectorKind.SERVER, "http://[::1]:80"), "server:http://[::1]:80", id="a server"),
    ],
)
def test_a_choice_reads_back_as_it_was_written(choice: DetectorChoice, text: str) -> None:
    """Colons in a path or an address are part of it.

    **Test steps:**

    * write a choice and read it
    * verify the text and the choice
    """
    assert choice.text == text
    assert DetectorChoice.parse(text) == choice


@mark.parametrize("text", ["model", "model:", "server:", "file:aa", "file:aa:", "cloud:http://example.com", ":x", "x"])
def test_anything_else_is_no_detector(text: str) -> None:
    """A value edited by hand, or another version's, chooses nothing.

    **Test steps:**

    * read a value no choice writes
    * verify it is none
    """
    assert DetectorChoice.parse(text) == DetectorChoice()
