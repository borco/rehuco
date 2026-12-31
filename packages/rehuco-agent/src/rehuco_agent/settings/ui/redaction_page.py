"""Images / Redaction settings page: whether images are redacted, which parts and how, and what finds them (#325)."""

from typing import Any, Final

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QSpinBox, QWidget
from rehuco_core import BlurClass

from ...fields.widgets.redaction_effect import RedactionEffect
from ..persistent_settings import persistent_settings
from ..redaction_rules import MAX_THRESHOLD, MIN_THRESHOLD, PartRule, RedactionRules
from ..reference_images_settings import AnalysisSettings, shared_reference_images_settings
from .redaction_page_ui import Ui_RedactionPage

EFFECT_TEXTS: Final = {
    RedactionEffect.BLUR: "Blur",
    RedactionEffect.MOSAIC: "Mosaic",
    RedactionEffect.SOLID: "Solid color",
}
"""The effects, in the order they are offered."""


class RedactionPage(QWidget):
    """The settings of redaction ([[reference-images#redaction-scope]]), all of them `AnalysisSettings`'.

    Staged in the widget until :meth:`save_changes` writes it and persists it. A detector that cannot be used is not
    saved. **Redact images can also be turned on and off behind the page's back**, from the *View* menu: the page says
    so (:attr:`saved_changed`) and the dialog rebases it.

    :param parent: optional Qt parent.
    """

    saved_changed = Signal()
    """Emitted whenever the saved *Redact images* changes, by this page's Apply or by the menu."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.__ui: Final = Ui_RedactionPage()
        self.__ui.setupUi(self)
        ui = self.__ui
        self.__parts: Final[dict[BlurClass, tuple[QCheckBox, QSpinBox]]] = {
            BlurClass.MALE_GENITALS: (ui.male_genitals_check_box, ui.male_genitals_spin_box),
            BlurClass.FEMALE_GENITALS: (ui.female_genitals_check_box, ui.female_genitals_spin_box),
            BlurClass.FEMALE_NIPPLES: (ui.female_nipples_check_box, ui.female_nipples_spin_box),
        }
        for _, spin_box in self.__parts.values():
            # the one range, so the page never offers what loading would clamp
            spin_box.setRange(MIN_THRESHOLD, MAX_THRESHOLD)
        for effect, text in EFFECT_TEXTS.items():
            ui.effect_combo_box.addItem(text, effect)
        ui.redaction_check_box.toggled.connect(ui.parts_widget.setEnabled)
        ui.redaction_check_box.toggled.connect(ui.redact_exports_check_box.setEnabled)
        ui.redaction_check_box.toggled.connect(ui.detection_markers_check_box.setEnabled)
        self.drop_changes()
        ui.parts_widget.setEnabled(ui.redaction_check_box.isChecked())
        ui.redact_exports_check_box.setEnabled(ui.redaction_check_box.isChecked())
        ui.detection_markers_check_box.setEnabled(ui.redaction_check_box.isChecked())
        # the signal is what `SimpleProperty` synthesizes; the checker cannot see it
        analysis: Any = shared_reference_images_settings().analysis
        analysis.redaction_enabled_changed.connect(lambda _value: self.saved_changed.emit())

    def __staged_rules(self) -> RedactionRules:
        """The parts and the effect on screen."""
        # the combo box hands an enum of text back as plain text
        rules = RedactionRules(effect=RedactionEffect(self.__ui.effect_combo_box.currentData()))
        for one, (check_box, spin_box) in self.__parts.items():
            rules = rules.with_rule(one, PartRule(check_box.isChecked(), spin_box.value()))
        return rules

    def is_dirty(self) -> bool:
        """Whether anything staged differs from what the shared settings currently hold."""
        analysis = shared_reference_images_settings().analysis
        return (
            self.__ui.redaction_check_box.isChecked() != analysis.redaction_enabled
            or self.__ui.redact_exports_check_box.isChecked() != analysis.redact_exports
            or self.__ui.detection_markers_check_box.isChecked() != analysis.show_detection_markers
            or self.__ui.analyze_on_read_check_box.isChecked() != analysis.analyze_on_read
            or self.__ui.redo_outdated_check_box.isChecked() != analysis.redo_outdated_on_read
            or self.__staged_rules() != analysis.rules
            or self.__ui.detector_editor.settings_value() != analysis.detector
        )

    def can_save(self) -> bool:
        """Whether the staged detector can be used."""
        return not self.__ui.detector_editor.problem

    def can_auto_apply(self) -> bool:
        """Whether changes applied as they are made may be applied now: not while a server's address is typed, each
        letter of which would be another server."""
        return not self.__ui.detector_editor.is_typing

    def save_changes(self) -> None:
        """Push what is staged into the shared settings object and persist it; a detector that cannot be used is left as
        saved."""
        reference_images = shared_reference_images_settings()
        analysis = reference_images.analysis
        # all read before any is set: setting one has the dialog fill the page again with what is saved
        enabled = self.__ui.redaction_check_box.isChecked()
        exports = self.__ui.redact_exports_check_box.isChecked()
        markers = self.__ui.detection_markers_check_box.isChecked()
        analyze = self.__ui.analyze_on_read_check_box.isChecked()
        redo = self.__ui.redo_outdated_check_box.isChecked()
        rules = self.__staged_rules()
        detector = self.__ui.detector_editor.settings_value() if self.can_save() else analysis.detector
        analysis.rules = rules
        analysis.redo_outdated_on_read = redo
        analysis.redact_exports = exports
        analysis.show_detection_markers = markers
        analysis.analyze_on_read = analyze
        analysis.detector = detector
        analysis.redaction_enabled = enabled
        reference_images.save(persistent_settings())

    def drop_changes(self) -> None:
        """Discard what is staged, re-seeding the page from the shared settings object."""
        self.__show(shared_reference_images_settings().analysis)

    def seed_defaults(self) -> None:
        """Stage the factory values: what an unloaded `AnalysisSettings` holds (#342)."""
        self.__show(AnalysisSettings())

    def __show(self, analysis: AnalysisSettings) -> None:
        """Fill the page.

        :param analysis: the values to show.
        """
        self.__ui.redaction_check_box.setChecked(analysis.redaction_enabled)
        self.__ui.redact_exports_check_box.setChecked(analysis.redact_exports)
        self.__ui.detection_markers_check_box.setChecked(analysis.show_detection_markers)
        self.__ui.analyze_on_read_check_box.setChecked(analysis.analyze_on_read)
        self.__ui.redo_outdated_check_box.setChecked(analysis.redo_outdated_on_read)
        for one, (check_box, spin_box) in self.__parts.items():
            rule = analysis.rules.rule(one)
            check_box.setChecked(rule.redacted)
            spin_box.setValue(rule.threshold)
        self.__ui.effect_combo_box.setCurrentIndex(list(EFFECT_TEXTS).index(analysis.rules.effect))
        self.__ui.detector_editor.set_settings_value(analysis.detector)
