"""The one extractor of content images, for a viewer and a scan alike ([[reference-images#extraction]], #802).

Whoever wants images takes an :class:`ImageAsker` for the record and asks for them one by one. A pool of threads reads
them through the server gates (:mod:`~rehuco_core.server_gate`), so a share is asked for one image at a time and a
viewer's image goes before a scan's, and puts every result into the record's :class:`~rehuco_core.PreviewStore`.

**One image's course**: its turn at the gate; its bytes, read inside the rename barrier for this image alone; the slot
given back; decoded, its pixels handed to whoever wants them early; its working image encoded; the result stored; the
askers told. The slot is free from the read's end, so one reader feeds several decoders.

**An image asked for twice is extracted once** while the first request is still in work, and every asker gets the
result. One the store already has is not extracted at all: the question is asked under the same lock a finished image
leaves the work by, so it is found in one place or the other. The exception is an image shown at its full size, whose
bytes are read whatever the store has (#804).

**The threads are daemons, started when there is something to read and ending when there is not**: nothing idles, and a
read stuck on a share that went away never holds up quitting ([[appendices.code-conventions#worker-threads]]).

**No caller's code and no store runs under the extractor's lock**, but for the store's look-up, which reads memory.
"""

import io
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from types import TracebackType
from typing import Final, Self

from PIL import Image

from .archive_cache import HEADER_BYTES, ArchiveCache, ContentUnreadableError
from .image_scanning import decode_error_text, read_image_size, scan_image
from .preview_store import PreviewStore
from .rehu_content_images import ContentImageEntry
from .rename_coordination import RenameCoordinator
from .scan_sidecar import ScannedImage, scan_key
from .server_gate import DEFAULT_SERVER_GATES, GateTurn, ReadRank, ServerGate, ServerGates

LOG: Final = logging.getLogger(__name__)

EXTRACTOR_WORKERS: Final = max(2, min(8, (os.process_cpu_count() or 2) // 2))
"""How many images are in work at once: half the logical processors, so a scan leaves the other half to the app."""


@dataclass(frozen=True, slots=True)
class Extraction:
    """What became of one image asked for.

    :param entry: the image.
    :param image: what was found, already in the store: its size, or everything a scan keeps, or why the image is
        broken. ``None`` when its archive or file could not be read, or when only the size was asked for and the
        header does not say.
    :param unreadable: why its archive or file could not be read, which says nothing about the image; else ``None``.
    """

    entry: ContentImageEntry
    image: ScannedImage | None = None
    unreadable: ContentUnreadableError | None = None


type DoneListener = Callable[[Extraction], None]
type DecodedListener = Callable[[Image.Image], None]
type ReadListener = Callable[[bytes], None]


@dataclass(eq=False, slots=True)
class RecordReads:
    """The open archives of one record, shared by everyone reading it.

    Closed after the last of them, and never kept for the process: a cache remembers every path it has followed, and
    would answer for a folder another one has taken the name of.

    :param cache: the open archives.
    :param users: how many askers and images in work are using it.
    """

    cache: ArchiveCache
    users: int = 0


@dataclass(frozen=True, eq=False, slots=True)
class ImageRequest:
    """One asker's request for an image.

    :param asker: who asked.
    :param on_done: told what became of it.
    :param on_decoded: handed the pixels as soon as there are any, or ``None``.
    :param on_read: handed the image's bytes as soon as they are read, or ``None``.
    :param reread: whether the bytes are wanted though the store has the image.
    """

    asker: ImageAsker
    on_done: DoneListener
    on_decoded: DecodedListener | None = None
    on_read: ReadListener | None = None
    reread: bool = False


type WorkKey = tuple[PreviewStore, ContentImageEntry, int | None]


@dataclass(eq=False, slots=True)
class ImageWork:
    """One image waiting to be read or being extracted, for everyone who asked for it.

    :param key: its record's store, the image, and the working image size, or ``None`` for its size alone.
    :param reads: its record's open archives.
    :param gate: what it is read through.
    :param turn: its place there.
    :param requests: who asked.
    :param started: whether a thread has taken it, after which it is finished whoever withdraws.
    :param data: the image's bytes, from when they are read until the work is over.
    """

    key: WorkKey
    reads: RecordReads
    gate: ServerGate
    turn: GateTurn
    requests: list[ImageRequest] = field(default_factory=list)
    started: bool = False
    data: bytes | None = None


class ImageAsker:  # pylint: disable=too-many-instance-attributes
    """One viewer of a record, or one scan of it, asking for its images. Made by :meth:`ImageExtractor.asker`; a
    context manager, closed on the way out.

    :param extractor: who does the work.
    :param store: the record's store.
    :param reads: the record's open archives.
    :param gate: what the record is read through: found once, since a record moved to another server is listed anew.
    :param rank: whose images these are.
    :param keeps_other_sizes: whether an image with a working image of another size than the one asked for has all this
        asker wants.
    :param keeps_archives_open: whether the archives stay open while nothing is read.
    """

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        extractor: ImageExtractor,
        store: PreviewStore,
        reads: RecordReads,
        gate: ServerGate,
        rank: ReadRank,
        keeps_other_sizes: bool,
        keeps_archives_open: bool,
    ) -> None:
        self.__extractor: Final = extractor
        self.closed = False
        """Whether it was closed, after which it is asked for nothing; the extractor's to set, under its lock."""
        self.store: Final = store
        self.reads: Final = reads
        self.gate: Final = gate
        self.keeps_other_sizes: Final = keeps_other_sizes
        self.keeps_archives_open: Final = keeps_archives_open
        self.rank = rank
        """Whose images these are, read as each is asked for: a viewer's changes as its document becomes the active one,
        or stops being it. What waits already keeps its place."""

    def ask(  # pylint: disable=too-many-arguments
        self,
        entry: ContentImageEntry,
        working_size: int | None,
        on_done: DoneListener,
        on_decoded: DecodedListener | None = None,
        *,
        on_read: ReadListener | None = None,
        reread: bool = False,
    ) -> bool:
        """Have an image extracted, unless the record's store has it.

        :param entry: the image.
        :param working_size: how long its working image's long edge may be; ``None`` for the image's size alone, read
            off its header.
        :param on_done: told once what became of it, on a thread of the extractor; not told when it is withdrawn.
        :param on_decoded: handed the working image's pixels before they are encoded, on that thread, to be read and
            not changed. Not called for a broken image, nor when someone else's request had it decoded already.
        :param on_read: handed the image's bytes once they are read, before ``on_done``, on that thread, or on this one
            when someone else's request had them read already. Not called when they could not be read, nor for a size.
        :param reread: have the bytes read though the store has the image, for its full size. It is not decoded again
            then, and ``on_done`` is told of no image.
        :returns: whether it was asked for; ``False`` when the store has it, or this asker is closed, and nobody is
            told anything.
        """
        return self.__extractor.ask(
            ImageRequest(self, on_done, on_decoded, on_read, reread and working_size is not None), entry, working_size
        )

    def withdraw(self, entry: ContentImageEntry | None = None) -> int:
        """Take back what still waits; an image being read is finished and stored, and its asker told.

        :param entry: the image, or ``None`` for all.
        :returns: how many requests were taken back.
        """
        return self.__extractor.withdraw(self, entry)

    def close_idle_archives(self) -> None:
        """Close the archives nobody is reading right now, so none is kept open over a pause between reads."""
        self.reads.cache.close_idle_handles()

    def close(self) -> None:
        """Withdraw what waits, and let go of the record's archives; nothing the second time."""
        self.__extractor.let_go(self)

    def __enter__(self) -> Self:
        """See :meth:`close`.

        :returns: this asker.
        """
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, traceback: TracebackType | None
    ) -> None:
        """Close, whatever the block did.

        :param kind: the exception's type, if the block raised.
        :param error: the exception.
        :param traceback: its traceback.
        """
        self.close()


class ImageExtractor:
    """The threads that extract images, and what waits for them. Safe to use from any thread.

    Its public methods but :meth:`asker` are :class:`ImageAsker`'s to call.

    :param gates: the gates to read through.
    :param workers: how many images may be in work at once.
    """

    def __init__(self, gates: ServerGates = DEFAULT_SERVER_GATES, workers: int = EXTRACTOR_WORKERS) -> None:
        self.__gates: Final = gates
        self.__workers: Final = workers
        self.__lock: Final = threading.Lock()
        # all of it under the lock
        self.__running = 0
        self.__works: Final[dict[WorkKey, ImageWork]] = {}
        self.__reads: Final[dict[PreviewStore, RecordReads]] = {}

    @property
    def workers(self) -> int:
        """How many images may be in work at once."""
        return self.__workers

    def asker(
        self,
        store: PreviewStore,
        coordinator: RenameCoordinator,
        rank: ReadRank,
        *,
        keeps_other_sizes: bool = False,
        keeps_archives_open: bool = False,
    ) -> ImageAsker:
        """Start asking for a record's images.

        :param store: the record's store, which takes the results.
        :param coordinator: the rename barrier to read inside: the store's own.
        :param rank: whose images they are.
        :param keeps_other_sizes: whether a working image made at another size than the one asked for will do: for a
            viewer, and for a scan nobody asked for (#804).
        :param keeps_archives_open: whether the record's archives stay open while the asker waits for its turn, until
            it is closed (:meth:`~rehuco_core.ArchiveCache.keep_open`).
        :returns: the asker, to be closed.
        """
        gate = self.__gates.of(store.record)
        with self.__lock:
            reads = self.__reads.get(store)
            if reads is None:
                reads = self.__reads[store] = RecordReads(ArchiveCache(coordinator))
            reads.users += 1
        if keeps_archives_open:
            reads.cache.keep_open()
        return ImageAsker(self, store, reads, gate, rank, keeps_other_sizes, keeps_archives_open)

    # region What an asker calls

    def ask(self, request: ImageRequest, entry: ContentImageEntry, working_size: int | None) -> bool:
        """See :meth:`ImageAsker.ask`.

        :param request: the request.
        :param entry: the image.
        :param working_size: the working image size, or ``None`` for the image's size alone.
        :returns: whether it was asked for.
        """
        asker = request.asker
        key = (asker.store, entry, working_size)
        with self.__lock:
            if asker.closed:
                # its archives may be closed by now, and nobody is there to be told
                return False
            if not self.__needs(request, key):
                return False
            work = self.__works.get(key)
            if work is None:
                work = ImageWork(key, asker.reads, asker.gate, asker.gate.line_up(asker.rank))
                asker.reads.users += 1
                self.__works[key] = work
            elif not work.started and asker.rank <= work.turn.rank:
                # as urgent as this request is, and as new
                self.__line_up_again(work, asker.rank)
            work.requests.append(request)
            data = work.data
            self.__start_worker()
        if data is not None and request.on_read is not None:
            # read before this request came: whoever read it told only those there then
            self.__tell(request.on_read, data)
        return True

    def withdraw(self, asker: ImageAsker, entry: ContentImageEntry | None) -> int:
        """See :meth:`ImageAsker.withdraw`.

        :param asker: who asked.
        :param entry: the image, or ``None`` for all.
        :returns: how many requests were taken back.
        """
        withdrawn = 0
        with self.__lock:
            for key, work in list(self.__works.items()):
                if work.started or key[0] is not asker.store or entry not in (None, key[1]):
                    continue
                kept = [request for request in work.requests if request.asker is not asker]
                if len(kept) == len(work.requests):
                    continue
                withdrawn += len(work.requests) - len(kept)
                work.requests = kept
                if not kept:
                    work.gate.leave(work.turn)
                    del self.__works[key]
                    # never the last user: the asker is one until it is closed
                    work.reads.users -= 1
                elif (rank := min(request.asker.rank for request in kept)) != work.turn.rank:
                    self.__line_up_again(work, rank)
        return withdrawn

    def let_go(self, asker: ImageAsker) -> None:
        """Close an asker: withdraw what it waits for, and stop using its record's open archives; nothing the second
        time.

        :param asker: the asker.
        """
        with self.__lock:
            if asker.closed:
                return
            asker.closed = True
        self.withdraw(asker, None)
        if asker.keeps_archives_open:
            asker.reads.cache.let_idle()
        self.__let_go(asker.store, asker.reads)

    # endregion

    # region Under the lock

    @staticmethod
    def __lacks(asker: ImageAsker, key: WorkKey) -> bool:
        """Whether an image's store lacks what is asked for.

        :param asker: who asks.
        :param key: the image, its store and what is wanted of it.
        :returns: whether there is something to extract.
        """
        store, entry, working_size = key
        scan = store.scan(scan_key(entry))
        if scan is None:
            return True
        if working_size is None:
            return scan.width is None and scan.error is None
        return not (scan.is_extracted if asker.keeps_other_sizes else scan.is_finished(working_size))

    @classmethod
    def __needs(cls, request: ImageRequest, key: WorkKey) -> bool:
        """Whether a request has anything to be read for.

        :param request: the request.
        :param key: the image, its store and what is wanted of it.
        :returns: whether the store lacks it, or its bytes are wanted all the same.
        """
        return request.reread or cls.__lacks(request.asker, key)

    @staticmethod
    def __line_up_again(work: ImageWork, rank: ReadRank) -> None:
        """Give waiting work another place.

        :param work: the work.
        :param rank: whose it is now.
        """
        work.gate.leave(work.turn)
        work.turn = work.gate.line_up(rank)

    def __leave_work(self, work: ImageWork) -> None:
        """Have nobody join work that is over; nothing the second time, whoever has asked for the image again since.

        :param work: the work.
        """
        if self.__works.get(work.key) is work:
            del self.__works[work.key]

    def __start_worker(self) -> None:
        """Start one more thread if it would find something to read."""
        if self.__running < self.__workers and any(
            not work.started and work.gate.has_free_slot for work in self.__works.values()
        ):
            self.__running += 1
            threading.Thread(target=self.__work, name="image-extractor", daemon=True).start()

    def __next(self) -> ImageWork | None:
        """Take the best waiting work whose gate lets it read.

        :returns: it, its slot taken; ``None`` when nothing can be read now.
        """
        shut: set[ServerGate] = set()
        waiting = [work for work in self.__works.values() if not work.started]
        for work in sorted(waiting, key=lambda work: work.turn):
            if work.gate in shut:
                continue
            if work.gate.start(work.turn):
                work.started = True
                return work
            shut.add(work.gate)
        return None

    # endregion

    # region On the extractor's threads

    def __work(self) -> None:
        """One thread: extract images until none can be read now. Whoever frees a slot starts the next thread."""
        while True:
            with self.__lock:
                work = self.__next()
                if work is None:
                    self.__running -= 1
                    return
            self.__extract(work)

    def __extract(self, work: ImageWork) -> None:
        """Extract one image, store it and tell its askers. Nothing here ends the thread, or leaves an asker waiting.

        :param work: the image.
        """
        store, _, working_size = work.key
        if working_size is None:
            extraction = self.__measured(work)
        else:
            extraction = self.__scanned(work, working_size)
        if extraction.image is not None:
            try:
                store.put([extraction.image])
            # a store that cannot write keeps quiet by itself; an asker left waiting for good would be worse than
            # whatever else went wrong there
            except Exception:  # pylint: disable=broad-exception-caught
                LOG.exception("What was found of %s could not be stored.", work.key[1].name)
        with self.__lock:
            # stored first, so whoever asks from here on finds it there
            self.__leave_work(work)
        # before the askers are told: one that is done with the record then closes its archives itself
        self.__let_go(store, work.reads)
        for request in work.requests:
            self.__tell(request.on_done, extraction)

    def __measured(self, work: ImageWork) -> Extraction:
        """Read one image's size off its header.

        :param work: the image.
        :returns: what became of it; with no image when the header does not say, which extracting it explains.
        """
        entry, cache = work.key[1], work.reads.cache
        try:
            head = cache.fetch(entry, HEADER_BYTES)
            size = read_image_size(io.BytesIO(head))
            if size is None and len(head) == HEADER_BYTES:
                # a header past a large EXIF preview, or a format that keeps its own at the end
                size = read_image_size(io.BytesIO(cache.fetch(entry)))
        except ContentUnreadableError as error:
            return Extraction(entry, unreadable=error)
        # a member that is encrypted, or packed in a way zipfile does not know
        except Exception:  # pylint: disable=broad-exception-caught
            return Extraction(entry)
        finally:
            work.gate.leave(work.turn)
        return Extraction(entry, None if size is None else ScannedImage(scan_key(entry), *size))

    def __scanned(self, work: ImageWork, working_size: int) -> Extraction:
        """Read one image, then decode it and make its working image with the slot given back.

        :param work: the image.
        :param working_size: the working image size.
        :returns: what became of it.
        """
        entry = work.key[1]
        key = scan_key(entry)
        try:
            data = work.reads.cache.fetch(entry)
        except ContentUnreadableError as error:
            return Extraction(entry, unreadable=error)
        # a member whose bytes are damaged, encrypted, or packed in a way zipfile does not know
        except Exception as error:  # pylint: disable=broad-exception-caught
            return Extraction(entry, ScannedImage(key, error=decode_error_text(error)))
        finally:
            work.gate.leave(work.turn)
        with self.__lock:
            self.__start_worker()
            work.data = data
            readers = [request.on_read for request in work.requests if request.on_read is not None]
            wanted = any(self.__lacks(request.asker, work.key) for request in work.requests)
            if not wanted:
                # read for its bytes alone; whoever lacks it from here on has it read again
                self.__leave_work(work)
        for reader in readers:
            self.__tell(reader, data)
        if not wanted:
            return Extraction(entry)

        def decoded(pixels: Image.Image) -> None:
            """Hand the pixels to whoever wants them, those who asked during the read among them."""
            with self.__lock:
                requests = tuple(work.requests)
            for request in requests:
                if request.on_decoded is not None:
                    self.__tell(request.on_decoded, pixels)

        return Extraction(entry, scan_image(key, data, working_size, decoded))

    @staticmethod
    def __tell[T](listener: Callable[[T], None], what: T) -> None:
        """Call an asker's listener; one that raises costs nobody else.

        :param listener: the listener.
        :param what: what it is told.
        """
        try:
            listener(what)
        except Exception:  # pylint: disable=broad-exception-caught
            LOG.exception("Whoever asked for an image failed to take it.")

    def __let_go(self, store: PreviewStore, reads: RecordReads) -> None:
        """Stop using a record's open archives, closing them after the last user.

        :param store: the record's store.
        :param reads: its open archives.
        """
        with self.__lock:
            reads.users -= 1
            if reads.users:
                return
            del self.__reads[store]
        reads.cache.close()

    # endregion


DEFAULT_IMAGE_EXTRACTOR: Final = ImageExtractor()
"""The process-wide extractor: what makes an image asked for by a viewer and by a scan one extraction."""
