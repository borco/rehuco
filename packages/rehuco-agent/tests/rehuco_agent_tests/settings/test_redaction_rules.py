"""Tests for RedactionRules: which of the regions found in an image are redacted, and how (#325)."""

from typing import Any, Final

from pytest import fixture, mark, param
from rehuco_agent.fields.widgets.redaction_effect import Redaction, RedactionEffect
from rehuco_agent.settings.redaction_rules import RedactionRules, read_threshold
from rehuco_agent.settings.reference_images_settings import ReferenceImagesSettings
from rehuco_core import (
    DEFAULT_THRESHOLD,
    MAX_THRESHOLD,
    MIN_THRESHOLD,
    BlurBox,
    BlurClass,
    ImageMarks,
    PartRule,
    RedactionLayer,
    RedactionLayers,
    RedactionMode,
)

EDGES: Final = (0.1, 0.2, 0.3, 0.4)

OUTLINE: Final = ((0.1, 0.2), (0.3, 0.2), (0.3, 0.4), (0.1, 0.4))
"""A box with :data:`EDGES`, as it is drawn."""

UNTOUCHED: Final = ImageMarks()
"""The marks of an image nobody touched."""

DRAWN: Final = ((0.5, 0.5), (0.9, 0.5), (0.9, 0.9))
"""An outline drawn by hand."""

MANUAL: Final = ImageMarks(
    mode=RedactionMode.MANUAL,
    layers=RedactionLayers(
        female_nipples=RedactionLayer(True, (DRAWN,)), male_genitals=RedactionLayer(False, (DRAWN,))
    ),
)
"""An image with its nipples' layer ticked and its male genitals' one not."""


# region fixtures
# Mirrors every other settings test's FakeSettings exactly -- kept as a separate copy rather than a
# shared import, matching this codebase's settings-test convention.
# pylint: disable=duplicate-code
class FakeSettings:  # pylint: disable=invalid-name,missing-function-docstring,redefined-builtin
    """A minimal in-memory stand-in for the ``QSettings`` group/value API."""

    def __init__(self) -> None:
        self.__data: dict[str, Any] = {}
        self.__group = ""

    def beginGroup(self, name: str) -> None:  # noqa: N802
        self.__group = f"{name}/"

    def endGroup(self) -> None:  # noqa: N802
        self.__group = ""

    def setValue(self, key: str, value: Any) -> None:  # noqa: N802
        self.__data[self.__group + key] = value

    def value(self, key: str, default: Any = None, type: Any = None) -> Any:  # noqa: A002, N802
        del type
        return self.__data.get(self.__group + key, default)


# pylint: enable=duplicate-code


@fixture(name="settings")
def fixture_settings() -> Any:
    """An empty in-memory settings store.

    :returns: it.
    """
    return FakeSettings()


# endregion


def box(blur_class: BlurClass, probability: float = 0.9) -> BlurBox:
    """A region found.

    :param blur_class: what it shows.
    :param probability: how sure the detector is.
    :returns: it.
    """
    return BlurBox(blur_class, probability, *EDGES)


def test_every_part_is_redacted_by_default() -> None:
    """Turning redaction on is enough for all three parts to be hidden.

    **Test steps:**

    * ask for the redaction of an image with a region of each class, under a fresh choice
    * verify all three are drawn over, blurred
    """
    found = [box(one) for one in BlurClass]

    assert RedactionRules().redaction_of(found, UNTOUCHED) == Redaction(((OUTLINE,),) * 3, RedactionEffect.BLUR)


@mark.parametrize("off", list(BlurClass))
def test_a_part_switched_off_is_not_redacted(off: BlurClass) -> None:
    """Each class is switched on its own.

    **Test steps:**

    * switch one class off
    * verify a region of it is not drawn over, and one of each other class is
    """
    rules = RedactionRules().with_rule(off, PartRule(redacted=False))

    assert [rules.redaction_of([box(one)], UNTOUCHED) is None for one in BlurClass] == [one is off for one in BlurClass]


@mark.parametrize(
    ("threshold", "probability", "drawn"),
    [
        param(25, 0.25, True, id="at it"),
        param(29, 0.29, True, id="at one that is not exact in binary"),
        param(25, 0.249, False, id="under it"),
        param(100, 1.0, True, id="the surest"),
    ],
)
def test_a_region_is_redacted_from_its_classs_threshold_up(threshold: int, probability: float, drawn: bool) -> None:
    """A region under the threshold is not drawn over, and only its own class's counts.

    **Test steps:**

    * give one class a threshold, and the others the highest
    * verify whether a region of that probability is drawn over
    """
    strict = PartRule(threshold=MAX_THRESHOLD)
    rules = RedactionRules(strict, PartRule(threshold=threshold), strict)

    assert (rules.redaction_of([box(BlurClass.FEMALE_GENITALS, probability)], UNTOUCHED) is not None) is drawn


@mark.parametrize("found", [None, ()])
def test_an_image_with_no_region_is_shown_as_it_is(found: tuple[BlurBox, ...] | None) -> None:
    """Neither one nobody has looked at, nor one with nothing found.

    **Test steps:**

    * ask for the redaction of each
    * verify there is none
    """
    assert RedactionRules().redaction_of(found, UNTOUCHED) is None


@mark.parametrize("found", [None, [box(BlurClass.FEMALE_GENITALS)]])
def test_a_manual_image_draws_its_ticked_layers_and_nothing_found(found: list[BlurBox] | None) -> None:
    """The stored finds and the thresholds play no part, and neither does a layer that is not ticked (#814).

    **Test steps:**

    * ask for the redaction of a *Manual* image, with and without finds, under the highest thresholds
    * verify only the ticked layer's outline is drawn
    """
    strict = PartRule(threshold=MAX_THRESHOLD)
    rules = RedactionRules(strict, strict, strict)

    assert rules.redaction_of(found, MANUAL) == Redaction(((DRAWN,),), RedactionEffect.BLUR)


def test_a_manual_layer_whose_part_is_switched_off_is_not_drawn() -> None:
    """The app's switch for a part counts on *Manual* too (#814).

    **Test steps:**

    * switch the nipples off, and ask for the redaction of an image whose only ticked layer is theirs
    * verify there is none
    """
    rules = RedactionRules().with_rule(BlurClass.FEMALE_NIPPLES, PartRule(redacted=False))

    assert rules.redaction_of(None, MANUAL) is None


@mark.parametrize("mode", list(RedactionMode))
def test_a_skipped_image_draws_nothing(mode: RedactionMode) -> None:
    """The flag outranks either mode (#814).

    **Test steps:**

    * ask for the redaction of a skipped image in each mode, with finds and with layers
    * verify there is none, and that it does not lack a look
    """
    marks = ImageMarks(skip=True, mode=mode, layers=MANUAL.layers)
    found = [box(one) for one in BlurClass]

    assert RedactionRules().redaction_of(found, marks) is None
    assert not RedactionRules().lacks_a_look(None, marks)


def test_only_an_auto_image_nobody_looked_at_lacks_a_look() -> None:
    """A *Manual* one was looked at by hand (#814).

    **Test steps:**

    * ask whether an untouched image and a *Manual* one lack a look, with no finds stored
    * verify only the untouched one does
    """
    assert RedactionRules().lacks_a_look(None, UNTOUCHED)
    assert not RedactionRules().lacks_a_look(None, MANUAL)


def test_the_choice_round_trips(settings: Any) -> None:
    """Every part of it is stored on its own, within the section's other settings.

    **Test steps:**

    * save a choice with every value its own
    * verify a fresh load has it
    """
    rules = RedactionRules(PartRule(False, 10), PartRule(True, 55), PartRule(False, 100), RedactionEffect.MOSAIC)
    section = ReferenceImagesSettings()
    section.analysis.rules = rules

    section.save(settings)
    restored = ReferenceImagesSettings()
    restored.load(settings)

    assert restored.analysis.rules == rules


def test_nothing_saved_and_an_unknown_effect_read_as_the_defaults(settings: Any) -> None:
    """A fresh install, and what another version stored.

    **Test steps:**

    * load from an empty store, and from one with an effect this version does not have
    * verify the default choice both times
    """
    assert RedactionRules.load(settings) == RedactionRules()

    settings.setValue("redaction_effect", "cover")
    assert RedactionRules.load(settings) == RedactionRules()


@mark.parametrize(
    ("stored", "read"),
    [
        param(None, DEFAULT_THRESHOLD, id="nothing"),
        param("a lot", DEFAULT_THRESHOLD, id="not a number"),
        param("40", 40, id="text, as an ini file has it"),
        param(0, MIN_THRESHOLD, id="too low"),
        param(400, MAX_THRESHOLD, id="too high"),
    ],
)
def test_a_threshold_is_read_into_the_range_the_page_offers(stored: object, read: int) -> None:
    """No region is kept under the lowest, so nothing lower could be meant.

    **Test steps:**

    * read a stored value
    * verify it
    """
    assert read_threshold(stored) == read
