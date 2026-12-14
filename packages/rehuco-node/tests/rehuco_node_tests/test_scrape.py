"""Tests for ``rehuco-scrape``: pages scraped into resource folders from a terminal, as the agent's profile scrapes them
(#762).

The profile, the registry, the scrape and the writer are patched: each is tested where it lives
(`rehuco_core`'s `test_profile_settings.py`, `test_registry.py`, `test_refetching.py`, `test_scraped_record_writer.py`);
these hold what the command makes of them.
"""

import io
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pytest import CaptureFixture, MonkeyPatch, fixture, mark, param, raises
from pytest_mock import MockerFixture
from rehuco_core import AppFolders, ReplacementRule
from rehuco_core.scraping.profile_settings import ProfileSettings
from rehuco_core.scraping.refetching import ScrapedPage
from rehuco_core.scraping.results import SCRAPE_RESULT_SCHEMA_TEXT, ScrapeResult
from rehuco_core.scraping.scrape_attempt import NoScraperError, ScrapeError
from rehuco_core.scraping.scraped_record_writer import RecordNotWrittenError
from rehuco_core.scraping.scrapers_settings import Browser, ScrapersSettings
from rehuco_node import scrape
from rehuco_node.scrape import DEFAULT_FORMAT, main

DATA: Final = Path(Path.cwd().anchor) / "profile"
"""The profile's folder; nothing is read there."""

RULES: Final = (ReplacementRule(" ", "_"),)
"""The profile's Location Replacements."""

FIRST: Final = "https://example.com/a"
SECOND: Final = "https://example.com/b"
THIRD: Final = "https://example.com/c"


@dataclass(frozen=True)
class Patched:
    """What a test reads of the command's collaborators.

    :param load: the profile's loader.
    :param registry: the registry class.
    :param scrape: the scrape run to its end.
    :param writer: the record writer class.
    """

    load: object
    registry: object
    scrape: object
    writer: object


def scraped(url: str) -> ScrapedPage:
    """A page read.

    :param url: its address.
    :returns: what a scrape of it answers.
    """
    return ScrapedPage(ScrapeResult({"title": f"Title of {url}"}, None, ()), "Example", url)


@fixture(name="patched")
def fixture_patched(mocker: MockerFixture) -> Patched:
    """A profile showing its browser in Chrome, each URL scraped to its own page, and each written to a folder named
    after its last letter.

    :param mocker: pytest-mock fixture.
    :returns: the patched collaborators.
    """
    profile = ProfileSettings(
        ScrapersSettings(data_folder=DATA, browser=Browser.CHROME, show_browser=True), RULES, "me"
    )
    writer = mocker.patch.object(scrape, "ScrapedRecordWriter")
    writer.return_value.write.side_effect = lambda page: DATA / "out" / page.page_url[-1]
    return Patched(
        load=mocker.patch.object(ProfileSettings, "load", return_value=profile),
        registry=mocker.patch.object(scrape, "ScraperRegistry"),
        scrape=mocker.patch.object(scrape, "scrape_with_refetches", side_effect=lambda url, *_, **__: scraped(url)),
        writer=writer,
    )


def test_each_url_is_written_and_the_run_ends_with_its_summary(patched: Patched, capsys: CaptureFixture[str]) -> None:
    """Each URL is scraped and written in turn, each folder printed as it lands, then one ``OK`` line per URL, the
    status padded to one column; every URL written is exit status 0.

    **Test steps:**

    * run the command on two URLs
    * verify both were scraped through the registry and written, and the output is their folders, then the summary
    """
    assert main([FIRST, SECOND]) == 0

    assert patched.writer.return_value.write.call_count == 2  # type: ignore[attr-defined]
    assert capsys.readouterr().out.splitlines() == [
        str(DATA / "out" / "a"),
        str(DATA / "out" / "b"),
        f"OK      {FIRST}",
        f"OK      {SECOND}",
    ]


def test_urls_pasted_as_one_argument_are_scraped_one_per_line(patched: Patched, capsys: CaptureFixture[str]) -> None:
    """One argument holding several URLs, one per line, is scraped as that many URLs, in order, beside the arguments
    that hold one: a list copied from a browser's tabs is pasted as it is.

    **Test steps:**

    * run the command on one argument of two lines, with a blank line and Windows line endings, and a plain URL
    * verify the three URLs are scraped in order and summarized
    """
    assert main([f"{FIRST}\r\n\r\n  {SECOND}\r\n", THIRD]) == 0

    calls = patched.scrape.call_args_list  # type: ignore[attr-defined]
    assert [call.args[0] for call in calls] == [FIRST, SECOND, THIRD]
    assert capsys.readouterr().out.splitlines()[3:] == [f"OK      {FIRST}", f"OK      {SECOND}", f"OK      {THIRD}"]


def test_a_failed_url_says_why_and_is_summarized_below_the_written_ones(
    patched: Patched, capsys: CaptureFixture[str]
) -> None:
    """A URL that fails says why on stderr and the run goes on; the summary lists every ``OK`` first, then every
    ``FAILED``, each in command-line order, and the exit status is 1.

    **Test steps:**

    * make the first URL match no scraper
    * run the command on three URLs
    * verify the reason on stderr, the two others written, and the summary with the failed one last
    """

    def scrape_all_but_the_first(url: str, *_: object, **__: object) -> ScrapedPage:
        """Answer each URL's page, but match no scraper for the first.

        :param url: the URL.
        :returns: its page.
        :raises NoScraperError: for the first URL.
        """
        if url == FIRST:
            raise NoScraperError(url)
        return scraped(url)

    patched.scrape.side_effect = scrape_all_but_the_first  # type: ignore[attr-defined]

    assert main([FIRST, SECOND, THIRD]) == 1

    output = capsys.readouterr()
    assert str(NoScraperError(FIRST)) in output.err
    assert output.out.splitlines()[-3:] == [f"OK      {SECOND}", f"OK      {THIRD}", f"FAILED  {FIRST}"]


@mark.parametrize(
    ("error", "said"),
    [
        param(ScrapeError("Could not fetch it"), "Could not fetch it", id="scrape"),
        param(RecordNotWrittenError("is already there"), f"{FIRST}: is already there", id="not written"),
        param(PermissionError("denied"), f"{FIRST} could not be written: denied", id="write"),
        param(KeyError("title"), f"{FIRST} failed: KeyError: 'title'", id="a script's own error"),
    ],
)
def test_whatever_ends_one_url_costs_that_url_only(
    patched: Patched, capsys: CaptureFixture[str], error: Exception, said: str
) -> None:
    """A failure of the scrape, a refused name or place, a failed write, or anything a scraper script raises fails its
    URL alone, said on stderr.

    **Test steps:**

    * make the first URL's write raise the error
    * run the command on two URLs
    * verify what stderr says, and that the second was written
    """
    writer = patched.writer.return_value  # type: ignore[attr-defined]
    writer.write.side_effect = [error, DATA / "out" / "b"]

    assert main([FIRST, SECOND]) == 1

    output = capsys.readouterr()
    assert said in output.err
    assert f"OK      {SECOND}" in output.out


def test_no_summary_leaves_out_the_summary(patched: Patched, capsys: CaptureFixture[str]) -> None:
    """``--no-summary`` prints the folders written and nothing after them.

    **Test steps:**

    * run the command on one URL with ``--no-summary``
    * verify the output is its folder alone
    """
    del patched

    assert main([FIRST, "--no-summary"]) == 0

    assert capsys.readouterr().out.splitlines() == [str(DATA / "out" / "a")]


@mark.parametrize(("flags", "summary"), [param([], [f"OK      {FIRST}"], id="summary"), param(["--no-summary"], [])])
def test_ctrl_c_summarizes_the_urls_it_finished(
    patched: Patched, capsys: CaptureFixture[str], flags: list[str], summary: list[str]
) -> None:
    """A run stopped by Ctrl+C says so, summarizes the URLs it finished, and exits 130.

    **Test steps:**

    * make the second URL's scrape be interrupted
    * run the command on three URLs
    * verify the exit status, *Interrupted.* on stderr, and a summary of the first URL alone unless left out
    """
    patched.scrape.side_effect = [scraped(FIRST), KeyboardInterrupt]  # type: ignore[attr-defined]

    assert main([FIRST, SECOND, THIRD, *flags]) == 130

    output = capsys.readouterr()
    assert "Interrupted." in output.err
    assert output.out.splitlines()[1:] == summary


def test_the_writer_and_the_registry_are_the_profiles(patched: Patched) -> None:
    """With no flag the folders go under the working folder, named by the default format, as tutorials, with the
    profile's replacements and username; the registry is over the profile's scripts folder; and the profile is the
    agent's own.

    **Test steps:**

    * run the command on one URL with no flag
    * verify the profile was loaded from the agent's folders, and how the writer and the registry were built
    """
    assert main([FIRST]) == 0

    patched.load.assert_called_once_with(scrape.folders_for(None))  # type: ignore[attr-defined]
    patched.writer.assert_called_once_with(  # type: ignore[attr-defined]
        Path(".").resolve(), DEFAULT_FORMAT, "tutorial", rules=RULES, username="me"
    )
    patched.registry.assert_called_once_with(DATA / "scrapers")  # type: ignore[attr-defined]


def test_the_flags_choose_the_folder_the_name_the_type_and_the_profile(patched: Patched, tmp_path: Path) -> None:
    """``--out``, ``--format``, ``--type``, ``--settings-dir`` and ``--scrapers-folder`` are what the writer, the
    profile and the registry are built with.

    **Test steps:**

    * run the command on one URL with each flag
    * verify the profile's folders, and how the writer and the registry were built
    """
    assert (
        main(
            [
                FIRST,
                "--out",
                str(tmp_path / "out"),
                "--format",
                "{publisher} - {title}",
                "--type",
                "asset",
                "--settings-dir",
                str(tmp_path / "profile"),
                "--scrapers-folder",
                str(tmp_path),
            ]
        )
        == 0
    )

    patched.load.assert_called_once_with(AppFolders.single(tmp_path / "profile"))  # type: ignore[attr-defined]
    patched.writer.assert_called_once_with(  # type: ignore[attr-defined]
        tmp_path / "out", "{publisher} - {title}", "asset", rules=RULES, username="me"
    )
    patched.registry.assert_called_once_with(tmp_path)  # type: ignore[attr-defined]


@mark.parametrize(
    ("flags", "shown", "browser", "persona"),
    [
        param([], False, Browser.CHROME, DATA / "persona" / "chrome", id="headless"),
        param(["--no-headless"], True, Browser.CHROME, DATA / "persona" / "chrome", id="shown"),
        param(["--persona", "fox"], False, Browser.FIREFOX, Path("fox").resolve(), id="persona"),
    ],
)
def test_the_browser_is_headless_unless_asked_and_drives_the_persona_given(
    patched: Patched, flags: list[str], shown: bool, browser: Browser, persona: Path
) -> None:
    """The browser runs headless whatever the profile's **Show browser** says, shown only on ``--no-headless``;
    ``--persona`` drives Firefox on that profile whatever browser the profile names.

    **Test steps:**

    * run the command on one URL, the profile showing its browser in Chrome
    * verify the settings the scrape was given: shown or not, the browser, and its persona's folder
    """
    assert main([FIRST, *flags]) == 0

    settings: ScrapersSettings = patched.scrape.call_args.args[2]  # type: ignore[attr-defined]
    assert (settings.show_browser, settings.browser, settings.persona_folder(settings.browser)) == (
        shown,
        browser,
        persona,
    )


def test_json_prints_the_result_and_writes_nothing(patched: Patched, capsysbinary: CaptureFixture[bytes]) -> None:
    """``--json`` prints the validated result as UTF-8 JSON, as the agent's ``--scrape`` did, writes no folder and
    prints no summary.

    **Test steps:**

    * run the command on one URL with ``--json``, its title outside ASCII
    * verify stdout is the result's JSON, and no writer was built
    """
    page = ScrapedPage(ScrapeResult({"title": "日本"}, None, ()), "Example", FIRST)
    patched.scrape.side_effect = None  # type: ignore[attr-defined]
    patched.scrape.return_value = page  # type: ignore[attr-defined]

    assert main([FIRST, "--json"]) == 0

    out = capsysbinary.readouterr().out
    assert out == (json.dumps(page.result.to_json(), indent=2, ensure_ascii=False) + "\n").encode()
    patched.writer.assert_not_called()  # type: ignore[attr-defined]


def test_json_says_why_a_scrape_failed(patched: Patched, capsys: CaptureFixture[str]) -> None:
    """A ``--json`` scrape that fails, an invalid result among the reasons, says why on stderr and exits 1.

    **Test steps:**

    * make the scrape fail the way a result failing the schema does
    * run the command with ``--json``
    * verify the exit status, the reason on stderr and nothing on stdout
    """
    reason = f"Mine returned an invalid result for {FIRST}: data.fields.title: must be string"
    patched.scrape.side_effect = ScrapeError(reason)  # type: ignore[attr-defined]

    assert main([FIRST, "--json"]) == 1

    output = capsys.readouterr()
    assert (output.out, output.err.strip()) == ("", reason)


def test_schema_prints_the_schema_as_checked_in(capsysbinary: CaptureFixture[bytes]) -> None:
    """``--schema`` prints the bundled schema as UTF-8 bytes with LF line endings, so a redirect gives the file as
    checked in, and reads no profile.

    **Test steps:**

    * run the command with ``--schema``
    * verify stdout is the schema's text, with no carriage return
    """
    assert main(["--schema"]) == 0

    out = capsysbinary.readouterr().out
    assert out == SCRAPE_RESULT_SCHEMA_TEXT.encode()
    assert b"\r" not in out


@mark.parametrize(
    ("argv", "message"),
    [
        param(["--schema", FIRST], "--schema takes no URL", id="schema with a URL"),
        param([], "give at least one URL", id="no URL"),
        param(["\n \n"], "give at least one URL", id="blank lines only"),
        param(["--json", f"{FIRST}\n{SECOND}"], "--json takes exactly one URL", id="json with two lines"),
        param(["--json", FIRST, SECOND], "--json takes exactly one URL", id="json with two"),
        param(["--json", FIRST, "--type", "asset"], "do not apply with --json", id="json with a type"),
        param([FIRST, "--format", "{nope}"], "{nope} is not a placeholder", id="bad format"),
        param([FIRST, "--type", "asset", "--format", "{count}"], "{count} is not a placeholder", id="not the type's"),
        param([FIRST, "--scrapers-folder", "missing"], "not a folder", id="no scripts folder"),
        param([FIRST, "--type", "nope"], "invalid choice", id="unknown type"),
    ],
)
def test_a_command_line_that_cannot_run_is_refused_before_any_fetch(
    patched: Patched, capsys: CaptureFixture[str], argv: list[str], message: str
) -> None:
    """Flags that do not go together, a format the type cannot render, a scripts folder that is not one, or a type no
    plugin claims are refused with the usage (exit 2), before the profile is read or anything is fetched.

    **Test steps:**

    * run the command line
    * verify exit status 2, the message on stderr, and nothing loaded or scraped
    """
    with raises(SystemExit) as refused:
        main(argv)

    assert refused.value.code == 2
    assert message in capsys.readouterr().err
    patched.load.assert_not_called()  # type: ignore[attr-defined]
    patched.scrape.assert_not_called()  # type: ignore[attr-defined]


def test_a_profile_that_cannot_be_read_says_so(patched: Patched, capsys: CaptureFixture[str]) -> None:
    """A settings file that is there but cannot be read ends the run before any fetch, exit status 1.

    **Test steps:**

    * make the profile's load fail
    * run the command on one URL
    * verify the exit status, the reason on stderr, and nothing scraped
    """
    patched.load.side_effect = PermissionError("denied")  # type: ignore[attr-defined]

    assert main([FIRST]) == 1

    assert "The profile's settings could not be read: denied" in capsys.readouterr().err
    patched.scrape.assert_not_called()  # type: ignore[attr-defined]


def test_a_piped_run_names_a_folder_the_code_page_cannot_spell(patched: Patched, monkeypatch: MonkeyPatch) -> None:
    """A piped stream on Windows is the ANSI code page's; the run writes UTF-8 instead of failing on a folder's name.

    **Test steps:**

    * write the URL to a folder whose name is outside cp1252
    * run the command with the output a cp1252 pipe
    * verify the output, read as UTF-8, names the folder
    """
    patched.writer.return_value.write.side_effect = None  # type: ignore[attr-defined]
    patched.writer.return_value.write.return_value = DATA / "日本"  # type: ignore[attr-defined]
    piped = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(piped, encoding="cp1252"))

    assert main([FIRST]) == 0
    sys.stdout.flush()

    assert str(DATA / "日本") in piped.getvalue().decode("utf-8")


def test_a_terminal_keeps_its_own_encoding(patched: Patched, mocker: MockerFixture) -> None:
    """A stream that is a terminal is left as it is.

    **Test steps:**

    * make stdout and stderr say they are terminals
    * run the command on one URL
    * verify neither was reconfigured
    """
    del patched
    for stream in (sys.stdout, sys.stderr):
        mocker.patch.object(stream, "isatty", return_value=True, create=True)
    reconfigure = [mocker.patch.object(stream, "reconfigure", create=True) for stream in (sys.stdout, sys.stderr)]

    assert main([FIRST, "--no-summary"]) == 0

    assert not any(mock.called for mock in reconfigure)
