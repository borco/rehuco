"""Tests for the license texts a scrape result may carry, each with the hash of the store's text (#703, #724,
[[acquisition-tooling#scraper-protocols]])."""

from typing import Any

from pytest import mark, param, raises
from rehuco_agent.scraping.results import InvalidScrapeResultError, ScrapedLicenseText, ScrapeResult

TEXT = ScrapedLicenseText("Standard License", "https://www.fab.com/eula", "The terms.", "eula-hash")


def test_a_result_with_texts_round_trips() -> None:
    """The texts survive `to_json`, `from_mapping` and `coerce`, a text with no address included.

    **Test steps:**

    * build a result carrying two texts, one with no ``url``
    * verify ``from_mapping`` of its JSON and ``coerce`` of it equal it
    """
    result = ScrapeResult(
        fields={},
        description=None,
        images=(),
        license_terms={"fab-standard": TEXT, "mine": ScrapedLicenseText("Mine", None, "Typed.", "mine-hash")},
    )

    assert ScrapeResult.from_mapping(result.to_json()) == result
    assert ScrapeResult.coerce(result) == result


def test_a_result_without_texts_has_no_key_for_them() -> None:
    """An old-shape result stays valid and prints as it did.

    **Test steps:**

    * read a mapping with no ``license_terms``
    * verify it is valid, carries none, and its JSON has no ``license_terms`` key
    """
    result = ScrapeResult.from_mapping({"fields": {"title": "T"}})

    assert not result.license_terms
    assert "license_terms" not in result.to_json()


@mark.parametrize(
    ("terms", "path_fragment"),
    [
        param({"fab-standard": {"title": "T", "source_hash": "h"}}, "license_terms", id="no text"),
        param({"fab-standard": {"title": "T", "text": "x"}}, "license_terms", id="no hash"),
        param({"fab-standard": {"title": "T", "text": "x", "source_hash": ""}}, "source_hash", id="an empty hash"),
        param(
            {"fab-standard": {"title": "T", "text": "x", "source_hash": "h", "read": "today"}},
            "license_terms",
            id="an extra key",
        ),
        param({"": {"title": "T", "text": "x", "source_hash": "h"}}, "license_terms", id="an empty id"),
        param({"fab-standard": {"title": "T", "text": 3, "source_hash": "h"}}, "text", id="a text that is no string"),
    ],
)
def test_a_malformed_text_is_refused_naming_its_path(terms: dict[str, Any], path_fragment: str) -> None:
    """Each malformed text is refused by the schema, whatever else the result holds.

    **Test steps:**

    * read a result whose ``license_terms`` holds each kind of malformed entry
    * verify it is refused, naming the path
    """
    with raises(InvalidScrapeResultError) as caught:
        ScrapeResult.from_mapping({"fields": {}, "license_terms": terms})

    assert path_fragment in caught.value.path
