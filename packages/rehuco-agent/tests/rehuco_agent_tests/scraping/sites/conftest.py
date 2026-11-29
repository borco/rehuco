"""Fixtures of the site scrapers' tests."""

from unittest.mock import Mock

from pytest import fixture
from pytest_mock import MockerFixture
from rehuco_agent.scraping.sites.fab_license_texts import FabLicenseTexts


@fixture(name="fab_license_texts", autouse=True)
def fixture_fab_license_texts(mocker: MockerFixture) -> Mock:
    """The reader of Fab's license texts as `Fab` builds it, so a drop's scrape never reads the network (#703): it
    states no text for any license until a test says what ``read`` answers; the address-to-path lookup is the real one.

    :param mocker: pytest-mock fixture.
    :returns: the mocked class; its ``return_value.read`` is what a drop's scrape reads a text with.
    """
    reader = mocker.patch("rehuco_agent.scraping.sites.fab.FabLicenseTexts", autospec=True)
    reader.path_of_url.side_effect = FabLicenseTexts.path_of_url
    reader.return_value.read.return_value = None
    return reader
