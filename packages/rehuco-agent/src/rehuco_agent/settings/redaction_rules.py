"""Which of the regions found in an image are redacted, and how ([[reference-images#redaction-scope]], #325).

A choice of what is drawn, never of what is looked for: every region is kept as it is found, so another choice needs no
scan.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Final, Self, cast

from PySide6.QtCore import QSettings
from rehuco_core import (
    DEFAULT_THRESHOLD,
    MAX_THRESHOLD,
    MIN_THRESHOLD,
    BlurBox,
    BlurClass,
    ImageMarks,
    PartRule,
    RedactionMode,
)

from ..fields.widgets.redaction_effect import Redaction, RedactionEffect

EFFECT_KEY: Final = "redaction_effect"
REDACTED_KEY: Final = "redact_{}"
THRESHOLD_KEY: Final = "redact_{}_from"
"""The settings' keys; a class's two take its value."""


@dataclass(frozen=True, slots=True)
class RedactionRules:
    """The whole choice, one rule for each class. Compared by value, so a setting that holds it changes at once.

    :param male_genitals: the rule for them.
    :param female_genitals: the rule for them.
    :param female_nipples: the rule for them.
    :param effect: what is drawn.
    """

    male_genitals: PartRule = field(default_factory=PartRule)
    female_genitals: PartRule = field(default_factory=PartRule)
    female_nipples: PartRule = field(default_factory=PartRule)
    effect: RedactionEffect = RedactionEffect.BLUR

    def rule(self, blur_class: BlurClass) -> PartRule:
        """One class's rule.

        :param blur_class: the class.
        :returns: its rule.
        """
        return {
            BlurClass.MALE_GENITALS: self.male_genitals,
            BlurClass.FEMALE_GENITALS: self.female_genitals,
            BlurClass.FEMALE_NIPPLES: self.female_nipples,
        }[blur_class]

    def with_rule(self, blur_class: BlurClass, rule: PartRule) -> Self:
        """The same choice but for one class.

        :param blur_class: the class.
        :param rule: its rule.
        :returns: the choice.
        """
        return replace(self, **{blur_class.value: rule})

    def redaction_of(self, boxes: Iterable[BlurBox] | None, marks: ImageMarks) -> Redaction | None:
        """What is to be drawn over an image, by its mode (#814).

        :param boxes: the regions found in it, or ``None`` when nobody has looked.
        :param marks: what was made by hand for it.
        :returns: it, or ``None`` for nothing.
        """
        areas = marks.redacted_areas(boxes, {one: self.rule(one) for one in BlurClass})
        return Redaction(areas, self.effect) if areas else None

    def lacks_a_look(self, boxes: Iterable[BlurBox] | None, marks: ImageMarks) -> bool:
        """Whether an image may show what is to be redacted, with nobody knowing (#817). A *Manual* or skipped one has
        been looked at by hand.

        :param boxes: the regions found in it, or ``None`` when nobody has looked.
        :param marks: what was made by hand for it.
        :returns: whether nobody has looked, while any class is redacted.
        """
        if marks.skip or marks.mode is RedactionMode.MANUAL:
            return False
        return boxes is None and any(self.rule(one).redacted for one in BlurClass)

    @classmethod
    def load(cls, settings: QSettings) -> Self:
        """Read the choice, inside the group the caller opened; what is unreadable is as on a fresh install.

        :param settings: the ``QSettings`` to read from.
        :returns: the choice.
        """
        effect = cast(str, settings.value(EFFECT_KEY, "", type=str))
        rules = cls(effect=RedactionEffect(effect) if effect in RedactionEffect else RedactionEffect.BLUR)
        for one in BlurClass:
            redacted = cast(bool, settings.value(REDACTED_KEY.format(one), True, type=bool))
            threshold = read_threshold(settings.value(THRESHOLD_KEY.format(one)))
            rules = rules.with_rule(one, PartRule(redacted, threshold))
        return rules

    def save(self, settings: QSettings) -> None:
        """Write the choice, inside the group the caller opened.

        :param settings: the ``QSettings`` to write to.
        """
        settings.setValue(EFFECT_KEY, self.effect.value)
        for one in BlurClass:
            settings.setValue(REDACTED_KEY.format(one), self.rule(one).redacted)
            settings.setValue(THRESHOLD_KEY.format(one), self.rule(one).threshold)


def read_threshold(value: object) -> int:
    """Coerce a stored threshold into the range the page offers.

    :param value: the raw stored value.
    :returns: it in percent, or the default when it is not a number at all.
    """
    try:
        threshold = int(cast(int, value))
    except TypeError, ValueError:
        return DEFAULT_THRESHOLD
    return max(MIN_THRESHOLD, min(MAX_THRESHOLD, threshold))
