"""A scraped page written as a new resource folder (#762): what ``rehuco-scrape`` makes of each URL.

The record is built as a drop on a new document would fill it (`~.document_scrape_target.DocumentScrapeTarget`), named
by a Locations pattern rendered from its fields, and written whole (`~.record_staging.write_record_whole`): the folder
holds ``info.rehu``, its screenshots and the texts of the licenses it holds, or nothing at all.
"""

import datetime
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from .. import (
    DEFAULT_PLUGIN_REGISTRY,
    INFO_REHU_FILENAME,
    LicenseTerms,
    LicenseTermsSet,
    LocationPattern,
    PluginRegistry,
    RecordNaming,
    RehuDocument,
    ReplacementRule,
    apply_location_replacements,
    location_name_problem,
    render_location_pattern,
    sanitize_name,
    unfilled_naming_placeholder,
)
from .document_scrape_target import DocumentScrapeTarget
from .record_staging import write_record_whole
from .refetching import ScrapedPage

STAGING_PREFIX: Final = ".rehuscrape-"
"""What a record being written is staged under, beside its place: ``.rehuscrape-<its folder's name>``."""


class RecordNotWrittenError(Exception):
    """Why a scraped page was not written: its name, or its place, is refused."""


class ScrapedRecordWriter:
    """Writes each scraped page as a new record folder under one folder.

    :param out: where the folders are made; made itself when it is not there.
    :param pattern: the folder's name, in the Locations grammar, checked already against the type's placeholders.
    :param resource_type: the record's type, a plugin key; only the fields it declares are written.
    :param rules: the Location Replacements, applied to the rendered name before it is sanitized.
    :param username: who the record is written as.
    :param plugins: the plugins, which say what the type declares.
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        out: Path,
        pattern: str,
        resource_type: str,
        *,
        rules: Iterable[ReplacementRule],
        username: str,
        plugins: PluginRegistry = DEFAULT_PLUGIN_REGISTRY,
    ) -> None:
        self.__out: Final = out
        self.__pattern: Final = pattern
        self.__type: Final = resource_type
        self.__rules: Final = tuple(rules)
        self.__username: Final = username
        self.__plugins: Final = plugins

    def write(self, scraped: ScrapedPage) -> Path:
        """Write one scraped page as a new record folder.

        :param scraped: the page's validated result, with the scraper's publisher and the page read.
        :returns: the folder written.
        :raises RecordNotWrittenError: the page leaves empty what the pattern names it by (:meth:`folder_name`), the
            name renders to nothing or to a name a location refuses, or the folder is there already; nothing is written.
        :raises OSError: a write failed; nothing is left behind.
        """
        document = RehuDocument.new(Path(INFO_REHU_FILENAME), plugins=self.__plugins, username=self.__username)
        document.set_active_type(self.__type)
        images = DocumentScrapeTarget(document).apply(
            scraped.result, publisher=scraped.publisher, page_url=scraped.page_url
        )
        terms = self.__held_terms(document, scraped)
        name = self.folder_name(document)
        final = self.__out / name
        if final.exists() or final.is_symlink():
            raise RecordNotWrittenError(f"{final} is already there, so nothing was written over it.")
        self.__out.mkdir(parents=True, exist_ok=True)
        write_record_whole(
            final,
            self.__out / f"{STAGING_PREFIX}{name}",
            document,
            images,
            terms,
            username=self.__username,
            page_url=scraped.page_url,
            checkpoint=lambda: None,
        )
        return final

    def folder_name(self, document: RehuDocument) -> str:
        """The folder's name for a record: the pattern rendered from its fields, the Location Replacements applied,
        sanitized.

        :param document: the record, its fields written.
        :returns: the name.
        :raises RecordNotWrittenError: the record leaves empty the ``{title}`` the pattern names, else its
            ``{site_id}`` (#746), whatever its other fields would render; nothing is left of the name; or a location
            refuses it.
        """
        naming = RecordNaming.of(document, "")
        placeholders = LocationPattern(self.__pattern, naming.placeholders).placeholders
        if missing := unfilled_naming_placeholder(placeholders, naming.values):
            raise RecordNotWrittenError(f"The page has no {{{missing}}}, which {self.__pattern!r} names it by.")
        rendered = render_location_pattern(self.__pattern, naming.values, naming.placeholders)
        name = sanitize_name(apply_location_replacements(rendered, self.__rules))
        if not name:
            raise RecordNotWrittenError(f"{self.__pattern!r} names {document.title or 'the page'} with nothing.")
        problem = location_name_problem(name)
        if problem:
            raise RecordNotWrittenError(f"{name!r}: {problem}")
        return name

    @staticmethod
    def __held_terms(document: RehuDocument, scraped: ScrapedPage) -> LicenseTermsSet:
        """The text of each license the record holds that the scrape read, as a drop holds it on a record with none:
        the store's text, read today, each license keeping the hash of the store's text as its original's (#724,
        [[assets#licenses]]).

        :param document: the record, its licenses written; their entries take the hashes.
        :param scraped: the scrape, whose ``license_terms`` hold the texts.
        :returns: the texts, by license id; none for a type that holds no licenses.
        """
        read = scraped.result.license_terms
        held = {entry.license for entry in document.licenses}
        if not held & read.keys():
            return LicenseTermsSet()
        today = datetime.date.today()
        document.licenses = [
            entry.with_original(read[entry.license].source_hash) if entry.license in read else entry
            for entry in document.licenses
        ]
        return LicenseTermsSet(
            {
                license_id: LicenseTerms(text.title, text.url, today, text.text)
                for license_id, text in read.items()
                if license_id in held
            }
        )
