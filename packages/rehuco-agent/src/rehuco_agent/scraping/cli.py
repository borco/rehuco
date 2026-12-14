"""The scraping half of the `rehuco_agent.__main__` CLI: ``--scrape URL`` and ``--scrape-schema PATH``
([[acquisition-tooling#scraper-registry]]).

A separate module rather than inline in ``__main__`` so that flag stays free of scrape/registry
imports until one of these two flags is actually used -- the same reason ``__main__`` imports
`rehuco_agent.app` lazily.
"""

import json
import sys
from pathlib import Path

from rehuco_core.scraping.refetching import scrape_with_refetches
from rehuco_core.scraping.registry import ScraperRegistry
from rehuco_core.scraping.results import SCRAPE_RESULT_SCHEMA_TEXT
from rehuco_core.scraping.scrape_attempt import ScrapeError

from ..settings.scrapers_settings import shared_scrapers_settings
from .shared_registry import AGENT_SCRAPERS, shared_scraper_registry


def write_scrape_schema(path: Path) -> int:
    """Write the bundled scrape-result schema to ``path``, as checked in, for a script author's editor to
    validate against -- the same file every scrape, this build's own scrapers included, is checked against.

    A file rather than stdout: the packaged Windows build prints nowhere, not even into a pipe or a
    redirect ([[appendices.release-runbook#windows-console]]). LF line endings on every platform, so the
    output does not depend on which OS the app happened to run on.

    :param path: where to write the schema.
    :returns: ``0``.
    """
    path.write_text(SCRAPE_RESULT_SCHEMA_TEXT, encoding="utf-8", newline="\n")
    return 0


def announce(line: str) -> None:
    """Say a re-fetch's wait on stderr, which stays free of the JSON stdout carries.

    :param line: the countdown line.
    """
    print(line, file=sys.stderr)


def scrape_url_to_json(url: str, *, scrapers_folder: Path | None, output: Path | None) -> int:
    """Scrape ``url`` and write the result as JSON, for developing and testing a script without opening
    the GUI ([[acquisition-tooling#scraper-registry]]).

    :param url: the page to scrape.
    :param scrapers_folder: build the registry over this folder for this call only, leaving the saved
        Scrapers setting untouched; `None` reads that setting instead, the shape every other caller wants.
    :param output: write the JSON here instead of stdout.
    :returns: ``0`` on success, ``1`` when no scraper matched, the fetch failed, the result failed the
        scrape-result schema, or the scraper was still asking for a re-fetch after
        `~rehuco_core.scraping.scrape_attempt.MAX_REFETCHES` of them -- the reason is printed to stderr.
    """
    registry = (
        ScraperRegistry(scrapers_folder, AGENT_SCRAPERS) if scrapers_folder is not None else shared_scraper_registry()
    )
    try:
        result = scrape_with_refetches(url, registry, shared_scrapers_settings(), announce=announce)
    except ScrapeError as error:
        print(str(error), file=sys.stderr)
        return 1
    text = json.dumps(result.to_json(), indent=2, ensure_ascii=False)
    if output is not None:
        output.write_text(text, encoding="utf-8")
    else:
        # UTF-8 bytes rather than `print`: a redirected stdout on Windows encodes as the ANSI code page
        # (cp1252 here), and a title in a script outside it would end the scrape in a
        # `UnicodeEncodeError` -- exactly on the `--scrape URL > out.json` call this exists for. A real
        # console decodes these bytes as UTF-8 too, so the two paths agree with `--output`.
        sys.stdout.flush()
        sys.stdout.buffer.write(f"{text}\n".encode())
        sys.stdout.buffer.flush()
    return 0
