"""Tests for the answers that reach a listing's held images at an awkward moment (#805): after they were withdrawn or
closed, or for an image nothing can be done to.

The askers are stand-ins, so each answer is given by hand.
"""

from collections.abc import Callable
from typing import Final
from unittest.mock import MagicMock

from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_agent.documents.content_images.screen_analysis import ScreenAnalysis
from rehuco_agent.pool_relay import PoolRelay
from rehuco_core import (
    TAG_STEP,
    Analysis,
    AnalysisStep,
    AnalysisWish,
    Extraction,
    ScanKey,
    scan_key,
)

from rehuco_agent_tests.documents.content_images.conftest import PACK, entry

pytestmark = mark.usefixtures("qapp")

WISH: Final = AnalysisWish((AnalysisStep(TAG_STEP, 1),))
ENTRY: Final = entry(PACK, "a.png")
KEY: Final[ScanKey] = scan_key(ENTRY)


class Held:
    """A `ScreenAnalysis` over stand-ins, its answers given at once rather than through the event loop.

    :param mocker: pytest-mock fixture.
    """

    def __init__(self, mocker: MockerFixture) -> None:
        mocker.patch.object(PoolRelay, "post", autospec=True, side_effect=self.__post)
        self.store: Final = MagicMock()
        self.store.missing_steps.return_value = WISH.steps
        self.extraction: Final = MagicMock()
        self.analysis: Final = MagicMock()
        self.screen: Final = ScreenAnalysis(self.store, self.extraction, self.analysis, 60, WISH)
        self.released: Final = MagicMock()
        self.screen.released.connect(self.released)

    @staticmethod
    def __post(_relay: PoolRelay, _owner: object, deliver: Callable[..., None], *args: object) -> None:
        """Deliver at once.

        :param deliver: the delivery.
        :param args: what to hand it.
        """
        deliver(*args)

    def extracted(self, image: object) -> None:
        """Answer the extraction asked for.

        :param image: what became of the image.
        """
        on_done = self.extraction.ask.call_args.args[2]
        on_done(MagicMock(spec=Extraction, entry=ENTRY, image=image))

    def analyzed(self, failures: dict[str, str] | None = None) -> None:
        """Answer the analysis asked for.

        :param failures: what failed.
        """
        on_done = self.analysis.ask.call_args.args[2]
        on_done(Analysis(KEY, failures or {}))


@fixture(name="held")
def fixture_held(mocker: MockerFixture) -> Held:
    """A listing with every image lacking the step.

    :param mocker: pytest-mock fixture.
    :returns: it.
    """
    return Held(mocker)


def test_an_image_asked_about_twice_is_extracted_once(held: Held) -> None:
    """What is under way is not asked for again.

    **Test steps:**

    * ask twice whether an image is held
    * verify it is, and one extraction was asked for
    """
    assert held.screen.holds(ENTRY)
    assert held.screen.holds(ENTRY)

    held.extraction.ask.assert_called_once()


def test_an_image_that_cannot_be_extracted_is_shown(held: Held) -> None:
    """An image nothing can be read of is never kept hidden.

    **Test steps:**

    * answer the extraction with no image
    * verify the image is released and no steps were asked for
    """
    assert held.screen.holds(ENTRY)

    held.extracted(None)

    assert not held.screen.holds(ENTRY)
    held.released.assert_called_once()
    held.analysis.ask.assert_not_called()


def test_an_extracted_image_that_lacks_nothing_by_then_is_released(held: Held) -> None:
    """A scan may have run the steps meanwhile.

    **Test steps:**

    * have the analyzer ask for nothing, then answer the extraction
    * verify the release is announced
    """
    held.analysis.ask.return_value = False
    assert held.screen.holds(ENTRY)

    held.extracted(MagicMock(working=None))

    held.released.assert_called_once()


def test_an_extracted_image_already_analyzed_is_not_held(held: Held) -> None:
    """Nothing to extract and nothing to analyze leaves nothing to wait for.

    **Test steps:**

    * have both askers ask for nothing
    * verify the image is not held
    """
    held.extraction.ask.return_value = False
    held.analysis.ask.return_value = False

    assert not held.screen.holds(ENTRY)


def test_an_answer_for_a_withdrawn_extraction_is_dropped(held: Held) -> None:
    """What was taken back asks for no steps.

    **Test steps:**

    * ask, withdraw, then answer the extraction
    * verify no steps were asked for
    """
    assert held.screen.holds(ENTRY)
    held.screen.withdraw()

    held.extracted(MagicMock(working=None))

    held.analysis.ask.assert_not_called()


def test_a_closed_listing_holds_nothing_and_takes_no_answer(held: Held) -> None:
    """A viewer outliving its listing is told nothing more.

    **Test steps:**

    * ask for an extraction and for steps, then close
    * verify nothing is held, and neither answer is announced
    """
    held.extraction.ask.return_value = False
    assert held.screen.holds(ENTRY)
    held.screen.close()

    held.analyzed()
    held.extraction.ask.return_value = True

    assert not held.screen.holds(ENTRY)
    held.released.assert_not_called()


def test_a_failure_of_the_detector_before_does_not_show_the_image(held: Held) -> None:
    """The one chosen since is still to look at it, and only its own failure lets the image go (#324).

    **Test steps:**

    * ask for the steps, take another wish, and have the first ones fail
    * verify the image is held and the new steps were asked for
    * have those fail too, and verify the image is shown
    """
    held.extraction.ask.return_value = False
    assert held.screen.holds(ENTRY)
    newer = AnalysisWish((AnalysisStep(TAG_STEP, 2),))
    held.screen.set_wish(newer)

    held.analyzed({TAG_STEP: "the server is off"})
    assert held.screen.holds(ENTRY)
    assert held.analysis.ask.call_args.args[1] == newer

    held.analyzed({TAG_STEP: "no"})
    assert not held.screen.holds(ENTRY)


def test_the_same_wish_again_is_not_announced(held: Held) -> None:
    """A settings change that leaves the steps as they were moves nothing.

    **Test steps:**

    * hand over the wish in use
    * verify no release is announced
    """
    held.screen.set_wish(WISH)

    held.released.assert_not_called()
