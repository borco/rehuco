"""Tests for what the license comparison remembers between runs (#722, [[assets#licenses]])."""

from rehuco_agent.settings.license_compare_dialog_settings import LicenseCompareDialogSettings

from rehuco_agent_tests.conftest import FakeSettings


def test_both_choices_round_trip_each_on_its_own() -> None:
    """**Test steps:**

    * save with *Two panes* checked and *Ignore whitespace* not, then the other way round
    * load each into a fresh instance from the same store
    * verify each comes back as it was saved
    """
    for two_panes, ignore_whitespace in [(True, False), (False, True)]:
        stored = FakeSettings()

        LicenseCompareDialogSettings(two_panes, ignore_whitespace).save(stored)  # type: ignore[arg-type]

        restored = LicenseCompareDialogSettings()
        restored.load(stored)  # type: ignore[arg-type]
        assert (restored.two_panes, restored.ignore_whitespace) == (two_panes, ignore_whitespace)


def test_both_choices_are_off_when_nothing_was_saved() -> None:
    """**Test steps:**

    * load into an instance with both checked, from an empty store
    * verify both are off
    """
    settings = LicenseCompareDialogSettings(two_panes=True, ignore_whitespace=True)

    settings.load(FakeSettings())  # type: ignore[arg-type]

    assert not settings.two_panes
    assert not settings.ignore_whitespace
