"""What a tutorial's page shows: its details and description, or one of its files, beside the tree of them all
([[nodes#web-pages]], #797, #441).

Everything here blocks on the disk, and only reads. No folder path of this machine is in what it answers.
"""

import logging
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from urllib.parse import quote

from borco_core.shared_read import shared_read_open
from markupsafe import Markup
from rehuco_core import (
    VIDEO_EXTENSIONS,
    CatalogRow,
    ContentFile,
    ContentFolder,
    ProgressEntry,
    RehuDocument,
    VideoFacts,
    WatchTotals,
    author_name,
    clock_text,
    content_key,
    enumerate_content_files,
    is_directory_scoped,
    is_legacy_record_name,
    load_tc,
    natural_path_sort_key,
    read_last_video,
    read_progress,
    read_videos,
    resource_path,
    scan_rehu_screenshot_files,
    scan_unconverted_screenshots,
    shown_content_tree,
    start_position,
    watch_totals,
)
from rehuco_core.watch_progress import file_watch_totals

from .media_files import MEDIA_PATH, content_file
from .rendered_markdown import ContentAddresses, MarkdownRenderer, is_web_address
from .served_catalog import ServedRoot

LOG: Final = logging.getLogger(__name__)

TUTORIAL_PATH: Final = "/tutorial"
PROGRESS_PATH: Final = "/progress"
"""Where a page's player reads and writes a position, by the same root and record as the page's own address."""

IMAGE_PAGE_EXTENSIONS: Final = (".avif", ".bmp", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp")
"""The images every browser shows; another, a HEIC say, is left to the browser as a file."""

MARKDOWN_PAGE_EXTENSIONS: Final = (".markdown", ".md")

LONGEST_MARKDOWN: Final = 1024 * 1024
"""The most bytes of a Markdown file that are rendered."""

UNREADABLE_RECORD_TEXT: Final = "The tutorial's record cannot be read now."
UNREADABLE_FOLDER_TEXT: Final = "Some of the tutorial's folders cannot be read now, so files may be missing here."
UNREADABLE_FILE_TEXT: Final = "The file cannot be read now."
LONG_FILE_TEXT: Final = "The file is too long to be shown here."


class NoSuchFileError(LookupError):
    """The tutorial's page shows no such file."""


@dataclass(frozen=True, slots=True)
class Link:
    """A text that may open a page.

    :param text: the text.
    :param address: what it opens; empty when it opens nothing.
    """

    text: str
    address: str = ""


@dataclass(frozen=True, slots=True)
class FileNode:  # pylint: disable=too-many-instance-attributes
    """One row of the tree of files.

    :param name: what it reads.
    :param address: what a click opens; empty for a folder.
    :param video: a video's content key, which the page's player tells its row by; empty for anything else.
    :param percent: how much of a video was watched; for a folder 100 once all its videos were; ``None`` when there is
        nothing to say.
    :param current: whether it is the file shown.
    :param folder: whether it is a folder.
    :param opened: whether a folder is open at first.
    :param children: a folder's rows.
    """

    name: str
    address: str = ""
    video: str = ""
    percent: int | None = None
    current: bool = False
    folder: bool = False
    opened: bool = False
    children: tuple[FileNode, ...] = ()


@dataclass(frozen=True, slots=True)
class ShownVideo:
    """What the page's player needs beside the file.

    :param key: the video's content key.
    :param progress: where its position is read and written.
    :param stored: the user's position as the sidecar has it, in seconds.
    :param start: where it starts, in seconds: there, or the beginning once it was watched to the end.
    :param previous: the page of the video before it, empty for the first.
    :param next: the page of the one after, empty for the last.
    """

    key: str
    progress: str
    stored: float
    start: float
    previous: str
    next: str


@dataclass(frozen=True, slots=True)
class ShownFile:
    """The file shown in place of the details.

    :param name: its name.
    :param media: the address of the file itself.
    :param video: what plays it; ``None`` when it is no video.
    :param image: whether it is an image.
    :param text: its text, rendered; ``None`` when it is no text or cannot be shown.
    :param problem: why it is not shown, else empty.
    """

    name: str
    media: str
    video: ShownVideo | None = None
    image: bool = False
    text: Markup | None = None
    problem: str = ""


@dataclass(frozen=True, slots=True)
class TutorialDetails:
    """What the record says.

    :param authors: the authors, each with their page if one is known.
    :param url: the tutorial's own page.
    :param level: whom it is for.
    :param duration: how long its videos run, empty when no length is known.
    :param watched: how much of that was watched, empty when no length is known.
    :param description: the description, rendered.
    :param screenshots: the record's screenshots, each by its name and address.
    """

    authors: tuple[Link, ...]
    url: Link | None
    level: str
    duration: str
    watched: str
    description: Markup
    screenshots: tuple[Link, ...]


@dataclass(frozen=True, slots=True)
class TutorialView:  # pylint: disable=too-many-instance-attributes
    """What a tutorial's page shows.

    :param title: its title.
    :param address: the page's own address, which shows the details.
    :param root: the name of its root.
    :param path: where it is under the root.
    :param offline: whether the root is offline, which leaves out everything below.
    :param problem: what could not be read, else empty.
    :param player: what the player's button reads and opens; ``None`` when there is no video.
    :param details: what the record says; ``None`` when it was not read.
    :param files: the tree of files.
    :param shown: the file shown, ``None`` for the details.
    """

    title: str
    address: str
    root: str
    path: str
    offline: bool = False
    problem: str = ""
    player: Link | None = None
    details: TutorialDetails | None = None
    files: tuple[FileNode, ...] = ()
    shown: ShownFile | None = None


@dataclass(frozen=True, slots=True)
class TutorialFiles:
    """A tutorial's files, as a walk of its folder found them.

    :param paths: each file's path under the record's folder, by content key: a standalone record's keys are no paths.
    :param addresses: where the files are.
    :param complete: whether every folder could be read.
    """

    paths: Mapping[str, str]
    addresses: ContentAddresses
    complete: bool

    @property
    def videos(self) -> list[str]:
        """The videos' content keys, in the order the agent's player plays them."""
        return sorted((key for key in self.paths if is_named_as(key, VIDEO_EXTENSIONS)), key=natural_path_sort_key)

    def page_of(self, key: str) -> str:
        """The page that shows a file.

        :param key: its content key.
        """
        return self.addresses.pages[self.paths[key]]


@dataclass(frozen=True, slots=True)
class Watching:
    """What a user watched of a tutorial.

    :param measured: the videos' recorded facts, by content key.
    :param progress: the user's progress on each, by content key.
    :param last_video: the content key of the one they watched last.
    """

    measured: Mapping[str, VideoFacts]
    progress: Mapping[str, ProgressEntry]
    last_video: str | None


def shown_title(row: CatalogRow) -> str:
    """A record's title, or its path when it has none.

    :param row: the record's row.
    """
    return row.record.title or row.record.path


def tutorial_address(row: CatalogRow) -> str:
    """The address of a tutorial's page.

    :param row: the tutorial's row.
    """
    return f"{TUTORIAL_PATH}/{row.root_id}/{quote(row.record.path)}"


def is_named_as(name: str, extensions: tuple[str, ...]) -> bool:
    """Whether a file is of a kind, by the end of its name: a standalone record's key is the extension alone.

    :param name: the file's name or content key.
    :param extensions: the kind's extensions.
    """
    return name.lower().endswith(extensions)


def watched_percent(facts: VideoFacts | None, entry: ProgressEntry | None) -> int | None:
    """How much of a video was watched.

    :param facts: its recorded facts.
    :param entry: the user's progress on it.
    :returns: the percentage; ``None`` when it was never played or its length is not known.
    """
    if entry is None:
        return None
    if entry.viewed:
        return 100
    totals = file_watch_totals(facts, entry)
    return min(100, int(100 * totals.watched / totals.length)) if totals.length > 0 else None


def video_percents(rows: Iterable[FileNode]) -> Iterator[int | None]:
    """How much of each video was watched, those in folders included.

    :param rows: the rows.
    """
    for row in rows:
        if row.video:
            yield row.percent
        yield from video_percents(row.children)


def encodable(text: str) -> str:
    """A text a page can hold: half of a surrogate pair, which a record's JSON may spell, becomes a question mark.

    :param text: the text.
    """
    return text.encode("utf-8", errors="replace").decode("utf-8")


def is_addressable(path: str) -> bool:
    """Whether an address can name a file: not one whose name on disk is no valid text.

    :param path: the file's path.
    """
    return encodable(path) == path


def seconds_text(seconds: float) -> str:
    """A time as a clock.

    :param seconds: the time.
    """
    return clock_text(round(seconds * 1000))


def duration_text(totals: WatchTotals, complete: bool) -> str:
    """How long a tutorial's videos run.

    :param totals: the sums over its videos.
    :param complete: whether every video is in them, each with a known length.
    :returns: the time, with a ``+`` when it is only a part; empty when no length is known.
    """
    return f"{seconds_text(totals.length)}{'' if complete else '+'}" if totals.length > 0 else ""


def watched_text(totals: WatchTotals, complete: bool) -> str:
    """How much of a tutorial was watched, and what is left of it.

    :param totals: the sums over its videos.
    :param complete: whether every video is in them; a share of a part would be a wrong number.
    :returns: the text, empty when no length is known.
    """
    if totals.length <= 0:
        return ""
    watched = seconds_text(totals.watched)
    if not complete:
        return watched
    percent = min(100, int(100 * totals.watched / totals.length))
    return f"{watched} ({percent}%), {seconds_text(totals.remaining)} left"


class TutorialPage:  # pylint: disable=too-few-public-methods
    """Reads one tutorial's page for one user.

    :param row: the tutorial's row in the catalog.
    :param root: its root.
    :param username: the user.
    """

    def __init__(self, row: CatalogRow, root: ServedRoot, username: str) -> None:
        self.__row: Final = row
        self.__root: Final = root
        self.__username: Final = username
        self.__record: Final = root.path / row.record.path
        self.__address: Final = tutorial_address(row)

    def view(self, key: str = "") -> TutorialView:
        """Read the page.

        :param key: the content key of the file to show; empty for the details.
        :returns: what it shows. An offline root's is told without a read, which a share that is off holds for long.
        :raises NoSuchFileError: when the tutorial has no such file, or not one its page shows.
        """
        path = resource_path(Path(self.__row.record.path)).as_posix()
        if path == ".":
            path = self.__row.record.path
        title = shown_title(self.__row)
        if not self.__root.reachable:
            return TutorialView(title, self.__address, self.__root.label, path, offline=True)
        try:
            document = self.__load()
        except (OSError, ValueError) as error:
            LOG.warning("could not read %s for its page: %s", self.__row.record.path, error)
            return TutorialView(title, self.__address, self.__root.label, path, problem=UNREADABLE_RECORD_TEXT)
        return self.__read(document, title, path, key)

    def __load(self) -> RehuDocument:
        """Read the record, of either format."""
        if is_legacy_record_name(self.__record.name):
            return load_tc(self.__record)
        return RehuDocument.load(self.__record, username=self.__username)

    def __read(self, document: RehuDocument, title: str, path: str, key: str) -> TutorialView:
        """The page of a tutorial whose record was read.

        :param document: the record.
        :param title: its title.
        :param path: where it is under its root.
        :param key: the file to show; empty for the details.
        :raises NoSuchFileError: when the page shows no such file.
        """
        files = self.__files()
        renderer = MarkdownRenderer(files.addresses)
        watching = Watching(
            read_videos(document), read_progress(document, self.__username), read_last_video(document, self.__username)
        )
        shown = None
        if key:
            if files.paths.get(key) not in files.addresses.pages:
                raise NoSuchFileError(key)
            if is_named_as(key, VIDEO_EXTENSIONS):
                shown = self.__video(key, files, watching)
            else:
                shown = self.__shown(key, files, renderer)
        # a video that is gone is not in the tree, so its time is not in the sums
        progress = {key: entry for key, entry in watching.progress.items() if key in files.paths}
        totals = watch_totals(files.videos, watching.measured, progress)[""]
        complete = files.complete and not totals.unknown_length
        return TutorialView(
            title,
            self.__address,
            self.__root.label,
            path,
            problem="" if files.complete else UNREADABLE_FOLDER_TEXT,
            player=self.__player(files, watching),
            details=TutorialDetails(
                tuple(self.__author(entry) for entry in document.authors),
                Link(url, url if is_web_address(url) else "") if (url := encodable(document.url)) else None,
                self.__level(document),
                duration_text(totals, complete),
                watched_text(totals, complete),
                Markup() if key else renderer.render(encodable(document.description)),
                () if key else self.__screenshots(document, files.addresses),
            ),
            files=FileTree(files, watching, key).rows(shown_content_tree(files.paths)),
            shown=shown,
        )

    def __files(self) -> TutorialFiles:
        """List the tutorial's files."""
        content = enumerate_content_files(self.__record)
        folder = self.__record.parent
        whole_folder = is_directory_scoped(self.__record)
        paths = {
            content_key(self.__record, file): path
            for file in content.files
            # a standalone record's file with no extension has no key
            if (whole_folder or file.suffix) and is_addressable(path := file.relative_to(folder).as_posix())
        }
        pages = {
            path: f"{self.__address}?file={quote(key)}"
            for key, path in paths.items()
            if is_named_as(key, IMAGE_PAGE_EXTENSIONS + MARKDOWN_PAGE_EXTENSIONS + VIDEO_EXTENSIONS)
        }
        media = f"{MEDIA_PATH}/{self.__root.root_id}"
        under_root = Path(self.__row.record.path).parent.as_posix()
        if under_root != ".":
            media = f"{media}/{quote(under_root)}"
        return TutorialFiles(paths, ContentAddresses(media, pages), content.complete)

    def __screenshots(self, document: RehuDocument, addresses: ContentAddresses) -> tuple[Link, ...]:
        """List the record's screenshots, in their order, without those its user hid from the app's viewer.

        :param document: the record.
        :param addresses: where the files are.
        """
        folder, stem = self.__record.parent, self.__record.stem
        found = scan_rehu_screenshot_files(folder, stem)
        if is_legacy_record_name(self.__record.name):
            # its screenshots get their numbers when it is converted
            found += scan_unconverted_screenshots(folder, stem)
        hidden = set(document.hidden_images)
        return tuple(
            Link(file.name, addresses.media_of(file.name))
            for file in found
            if file.name not in hidden and is_addressable(file.name)
        )

    @staticmethod
    def __author(entry: str | dict[str, str]) -> Link:
        """An author, with their page when the record has one a browser may open.

        :param entry: the record's entry.
        """
        url = "" if isinstance(entry, str) else encodable(str(entry.get("url") or ""))
        return Link(encodable(author_name(entry)), url if is_web_address(url) else "")

    @staticmethod
    def __level(document: RehuDocument) -> str:
        """Whom the tutorial is for, as text; another build's value that is no list says nothing.

        :param document: the record.
        """
        levels = document.active_field("level")
        if not isinstance(levels, list):
            return ""
        return encodable(", ".join(level for level in levels if isinstance(level, str)))

    @staticmethod
    def __player(files: TutorialFiles, watching: Watching) -> Link | None:
        """The button that opens the video watched last, or the first when there is none or it is gone.

        :param files: the tutorial's files.
        :param watching: what the user watched of them.
        :returns: it; ``None`` when there is no video.
        """
        videos = files.videos
        if not videos:
            return None
        opened = watching.last_video if watching.last_video in videos else videos[0]
        text = "Continue" if watching.progress or watching.last_video else "Start"
        return Link(text, files.page_of(opened))

    def __video(self, key: str, files: TutorialFiles, watching: Watching) -> ShownFile:
        """What the page's player shows.

        :param key: the video's content key.
        :param files: the tutorial's files.
        :param watching: what the user watched of them.
        """
        path = files.paths[key]
        entry, facts = watching.progress.get(key), watching.measured.get(key)
        videos = files.videos
        at = videos.index(key)
        return ShownFile(
            path.rpartition("/")[2],
            files.addresses.media_of(path),
            ShownVideo(
                key,
                f"{PROGRESS_PATH}{self.__address.removeprefix(TUTORIAL_PATH)}",
                0.0 if entry is None else entry.position,
                start_position(entry, None if facts is None else facts.duration),
                files.page_of(videos[at - 1]) if at > 0 else "",
                files.page_of(videos[at + 1]) if at + 1 < len(videos) else "",
            ),
        )

    def __shown(self, key: str, files: TutorialFiles, renderer: MarkdownRenderer) -> ShownFile:
        """Read the image or the text the page shows.

        :param key: its content key.
        :param files: the tutorial's files.
        :param renderer: what renders its text.
        """
        path = files.paths[key]
        folder, _, name = path.rpartition("/")
        media = files.addresses.media_of(path)
        if is_named_as(key, IMAGE_PAGE_EXTENSIONS):
            return ShownFile(name, media, image=True)
        # the rule every served file is held to: a link may lead out of the root
        under_root = (Path(self.__row.record.path).parent / path).as_posix()
        file = content_file(self.__root.path, under_root)
        if file is None:
            raise NoSuchFileError(key)
        try:
            with shared_read_open(file) as stream:
                read = stream.read(LONGEST_MARKDOWN + 1)
        except OSError as error:
            LOG.warning("could not read %s for its page: %s", under_root, error)
            return ShownFile(name, media, problem=UNREADABLE_FILE_TEXT)
        if len(read) > LONGEST_MARKDOWN:
            return ShownFile(name, media, problem=LONG_FILE_TEXT)
        return ShownFile(name, media, text=renderer.render(read.decode("utf-8-sig", errors="replace"), folder))


class FileTree:  # pylint: disable=too-few-public-methods
    """Turns a tutorial's files into the rows of its page.

    :param files: the files.
    :param watching: what the user watched of them.
    :param current: the content key of the file shown, empty for none.
    """

    def __init__(self, files: TutorialFiles, watching: Watching, current: str) -> None:
        self.__files: Final = files
        self.__watching: Final = watching
        self.__current: Final = current
        # the folders this one is in are open
        self.__reveal: Final = current or watching.last_video or ""

    def rows(self, folder: ContentFolder) -> tuple[FileNode, ...]:
        """A folder's rows.

        :param folder: the folder.
        """
        return tuple(
            self.__file(child) if isinstance(child, ContentFile) else self.__folder(child) for child in folder.children
        )

    def __folder(self, folder: ContentFolder) -> FileNode:
        """A folder's row.

        :param folder: the folder.
        """
        children = self.rows(folder)
        percents = list(video_percents(children))
        return FileNode(
            folder.name,
            percent=100 if percents and all(percent == 100 for percent in percents) else None,
            folder=True,
            opened=self.__reveal.startswith(f"{folder.key}/"),
            children=children,
        )

    def __file(self, file: ContentFile) -> FileNode:
        """A file's row.

        :param file: the file.
        """
        path = self.__files.paths[file.key]
        addresses, watching = self.__files.addresses, self.__watching
        return FileNode(
            path.rpartition("/")[2],
            addresses.pages.get(path) or addresses.media_of(path),
            video=file.key if is_named_as(file.key, VIDEO_EXTENSIONS) else "",
            # only a video has either
            percent=watched_percent(watching.measured.get(file.key), watching.progress.get(file.key)),
            current=file.key == self.__current,
        )
