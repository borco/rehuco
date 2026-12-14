"""Scrape pages into resource folders from a terminal, as the agent's profile scrapes them (#762).

::

    uvx --from rehuco-node rehuco-scrape URL [URL ...] [--out PATH] [--format FORMAT] [--type TYPE]
    uv run rehuco-scrape URL [URL ...]
    rehuco-scrape --schema

The first line runs the published package on any box with Python 3.14, the second the working tree's code from a
checkout of the repository.

Each URL becomes one folder under ``--out``, holding ``info.rehu`` and its screenshots, named by ``--format`` in the
Locations grammar and run through the profile's Location Replacements. The scrapers, their scripts folder, the browser,
its persona and the **Use browser** picks are those of the agent's profile (``--settings-dir``, else the agent's own
folders), which is only read. URLs run one after another; one that fails says why on stderr and the run goes on. Each
folder written is printed on stdout, and the run ends with one line per URL, the ``OK`` ones first. One argument may
hold several URLs, one per line, so a list copied from a browser's tabs is pasted as it is, in quotes.

A script author tests a scraper with the same command: ``--scrapers-folder DIR`` builds the registry over DIR,
``--json`` prints the result instead of writing it, and ``--schema`` prints the JSON schema every result is checked
against -- a result that fails it is that URL's failure, naming where.

Exit status: 0 every URL written (or printed), 1 a URL failed or the profile could not be read, 2 a bad command line,
130 stopped by Ctrl+C.
"""

import argparse
import io
import json
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Final

from rehuco_core import DEFAULT_PLUGIN_REGISTRY, TUTORIAL_PLUGIN, known_placeholders_for, location_pattern_problem
from rehuco_core.scraping.profile_settings import ProfileSettings
from rehuco_core.scraping.refetching import scrape_with_refetches
from rehuco_core.scraping.registry import ScraperRegistry
from rehuco_core.scraping.results import SCRAPE_RESULT_SCHEMA_TEXT
from rehuco_core.scraping.scrape_attempt import ScrapeError
from rehuco_core.scraping.scraped_record_writer import RecordNotWrittenError, ScrapedRecordWriter
from rehuco_core.scraping.scrapers_settings import Browser, ScrapersSettings

from .__main__ import folders_for

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_INTERRUPTED: Final = 130

DEFAULT_FORMAT: Final = "{authors} - {title}"
"""What a folder is named by when ``--format`` is not given."""

OK_STATUS: Final = "OK"
FAILED_STATUS: Final = "FAILED"
STATUS_WIDTH: Final = len(FAILED_STATUS) + 2
"""The summary's status column: the longer status and two spaces."""


class ScrapeRun:
    """Scrapes each URL in turn and writes it, keeping which ones were written for the summary.

    :param registry: where each URL's scraper is found.
    :param settings: the browser, its persona and the **Use browser** picks.
    :param writer: what writes each result.
    """

    def __init__(self, registry: ScraperRegistry, settings: ScrapersSettings, writer: ScrapedRecordWriter) -> None:
        self.__registry: Final = registry
        self.__settings: Final = settings
        self.__writer: Final = writer
        self.__outcomes: Final[list[tuple[str, bool]]] = []

    def run(self, urls: Sequence[str]) -> None:
        """Scrape and write every URL, each folder written printed as it lands.

        :param urls: the pages, in command-line order.
        """
        for url in urls:
            written = self.scrape(url)
            if written is not None:
                print(written, flush=True)
            self.__outcomes.append((url, written is not None))

    def scrape(self, url: str) -> Path | None:
        """Scrape and write one URL, its failure said on stderr.

        :param url: the page.
        :returns: the folder written, or ``None`` when the URL failed.
        """
        try:
            scraped = scrape_with_refetches(url, self.__registry, self.__settings, announce=say_error)
            return self.__writer.write(scraped)
        except ScrapeError as error:
            say_error(str(error))
        except RecordNotWrittenError as error:
            say_error(f"{url}: {error}")
        except OSError as error:
            say_error(f"{url} could not be written: {error}")
        except Exception as error:  # pylint: disable=broad-exception-caught
            # a scraper is user code: whatever one raises costs its URL, never the rest of the run
            say_error(f"{url} failed: {type(error).__name__}: {error}")
        return None

    @property
    def failed(self) -> bool:
        """Whether a URL failed."""
        return not all(ok for _, ok in self.__outcomes)

    def summary(self) -> list[str]:
        """One line per URL finished: every written one first, then every failed one, each in command-line order.

        :returns: the lines.
        """
        ordered = [url for url, ok in self.__outcomes if ok], [url for url, ok in self.__outcomes if not ok]
        return [
            *(f"{OK_STATUS.ljust(STATUS_WIDTH)}{url}" for url in ordered[0]),
            *(f"{FAILED_STATUS.ljust(STATUS_WIDTH)}{url}" for url in ordered[1]),
        ]


def say_error(line: str) -> None:
    """Print a line on stderr: a failure, or a re-fetch's wait.

    :param line: the line.
    """
    print(line, file=sys.stderr, flush=True)


def write_stdout_bytes(text: str) -> None:
    """Write text to stdout as UTF-8 bytes, its line endings as given, whatever the console's code page.

    :param text: the text.
    """
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode())
    sys.stdout.buffer.flush()


def build_parser() -> argparse.ArgumentParser:
    """The command line.

    :returns: the parser.
    """
    parser = argparse.ArgumentParser(
        prog="rehuco-scrape",
        description="Scrape pages into resource folders, with the scrapers and the browser of the agent's profile.",
    )
    parser.add_argument(
        "urls", nargs="*", metavar="URL", help="the pages to scrape; one argument may hold several, one per line"
    )
    parser.add_argument("--out", metavar="PATH", type=Path, help="where to make one folder per URL (default: .)")
    parser.add_argument(
        "--format",
        metavar="FORMAT",
        help=f"a folder's name, in the Locations grammar (default: {DEFAULT_FORMAT!r})",
    )
    parser.add_argument(
        "--type",
        choices=DEFAULT_PLUGIN_REGISTRY.main_keys,
        help=f"the record's type (default: {TUTORIAL_PLUGIN.key})",
    )
    parser.add_argument(
        "--settings-dir",
        metavar="DIR",
        type=Path,
        help="scrape as the profile kept in DIR, as the agent started with the same flag (default: the agent's own)",
    )
    parser.add_argument(
        "--persona",
        metavar="PATH",
        type=Path,
        help="drive Firefox with the profile in PATH, whatever browser the settings name",
    )
    parser.add_argument(
        "--scrapers-folder",
        metavar="DIR",
        type=Path,
        help="load scraper scripts from DIR instead of the profile's scripts folder",
    )
    parser.add_argument("--json", action="store_true", help="print one URL's result as JSON instead of writing it")
    parser.add_argument("--schema", action="store_true", help="print the scrape-result JSON schema and exit")
    parser.add_argument("--no-headless", action="store_true", help="show the browser's window when one is used")
    parser.add_argument("--no-summary", action="store_true", help="leave out the summary at the end")
    return parser


def checked(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Refuse a command line whose flags do not go together, or whose ``--format`` the type cannot render.

    :param parser: the parser, which exits with its usage on a refusal.
    :param args: what it parsed.
    """
    if args.schema:
        if args.urls or args.json:
            parser.error("--schema takes no URL")
        return
    if not args.urls:
        parser.error("give at least one URL, or --schema")
    if args.scrapers_folder is not None and not args.scrapers_folder.is_dir():
        parser.error(f"--scrapers-folder {args.scrapers_folder}: not a folder")
    if args.json:
        if len(args.urls) != 1:
            parser.error("--json takes exactly one URL")
        if args.out is not None or args.format is not None or args.type is not None:
            parser.error("--out, --format and --type do not apply with --json")
        return
    resource_type = args.type or TUTORIAL_PLUGIN.key
    pattern = DEFAULT_FORMAT if args.format is None else args.format
    problem = location_pattern_problem(
        pattern, known_placeholders_for(DEFAULT_PLUGIN_REGISTRY.field_names(resource_type))
    )
    if problem:
        parser.error(f"--format {pattern!r}: {problem}")


def scrapers_settings(profile: ProfileSettings, args: argparse.Namespace) -> ScrapersSettings:
    """The profile's scrapers' settings, as the command line changes them.

    :param profile: what the profile says.
    :param args: the command line.
    :returns: the settings: headless unless ``--no-headless``, whatever the profile's **Show browser**; Firefox on
        ``--persona``'s profile when given.
    """
    settings = replace(profile.scrapers, show_browser=args.no_headless)
    if args.persona is not None:
        settings = replace(settings, browser=Browser.FIREFOX, persona_override=args.persona.resolve())
    return settings


def print_json(url: str, registry: ScraperRegistry, settings: ScrapersSettings) -> int:
    """Scrape one URL and print its result as JSON, writing nothing.

    :param url: the page.
    :param registry: where its scraper is found.
    :param settings: the browser and the **Use browser** picks.
    :returns: the exit status.
    """
    try:
        scraped = scrape_with_refetches(url, registry, settings, announce=say_error)
    except ScrapeError as error:
        say_error(str(error))
        return EXIT_FAILED
    write_stdout_bytes(json.dumps(scraped.result.to_json(), indent=2, ensure_ascii=False) + "\n")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """Scrape the pages the command line names.

    :param argv: command-line arguments; ``None`` reads them from ``sys.argv``.
    :returns: the exit status, see the module's docstring.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    # one argument may hold many URLs, one per line: a list copied from a browser's tabs and pasted in quotes
    args.urls = [url for pasted in args.urls for url in pasted.split()]
    checked(parser, args)
    if args.schema:
        # bytes, so a redirect on Windows gives the file as checked in, LF line endings and all
        write_stdout_bytes(SCRAPE_RESULT_SCHEMA_TEXT)
        return EXIT_OK
    for stream in (sys.stdout, sys.stderr):
        # a piped stream on Windows is the ANSI code page's, which refuses most titles and folder names
        if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    folders = folders_for(args.settings_dir)
    try:
        profile = ProfileSettings.load(folders)
    except OSError as error:
        say_error(f"The profile's settings could not be read: {error}")
        return EXIT_FAILED
    settings = scrapers_settings(profile, args)
    folder = settings.effective_scripts_folder if args.scrapers_folder is None else args.scrapers_folder.resolve()
    registry = ScraperRegistry(folder)
    if args.json:
        return print_json(args.urls[0], registry, settings)
    writer = ScrapedRecordWriter(
        (Path(".") if args.out is None else args.out).resolve(),
        DEFAULT_FORMAT if args.format is None else args.format,
        args.type or TUTORIAL_PLUGIN.key,
        rules=profile.replacement_rules,
        username=profile.username,
    )
    run = ScrapeRun(registry, settings, writer)
    try:
        run.run(args.urls)
    except KeyboardInterrupt:
        say_error("Interrupted.")
        if not args.no_summary:
            print("\n".join(run.summary()), flush=True)
        return EXIT_INTERRUPTED
    if not args.no_summary:
        print("\n".join(run.summary()), flush=True)
    return EXIT_FAILED if run.failed else EXIT_OK


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
