"""The second stage of the image pipeline: run the steps that look at an image on its working image
([[reference-images#analysis-on-read]], #803).

Whoever has working images takes an :class:`AnalysisAsker` for the record and asks for the steps it wants of each. A
pool of threads of its own runs them, so an image is there to be shown before it is analyzed, and says in the record's
:class:`~rehuco_core.PreviewStore` which ran and which failed. The order is the extractor's
(:class:`~rehuco_core.ReadRank`): the active viewer's images, other viewers', then a scan's. There is no gate, since
nothing is read from the archives.

**A step runs once per image**: :meth:`~rehuco_core.PreviewStore.missing_steps` is asked before an image is taken, and
again before it is run. An image asked for twice for the same steps while in work is analyzed once, and every asker
told; one asked for with other steps waits for the first to end.

**A step that raises is a result with its reason**, and the image's other steps still run. So is a working image that
cannot be had, for all of them: nobody is left waiting. That one is not told to the store as a failure (#805), a share
being away for a moment: whoever asks again has the steps tried again. Neither is a step whose model cannot be used now
(:class:`~rehuco_core.StepUnavailableError`, #324), which is logged once and not for every image.

The threads are daemons, started when there is an image to look at and ending when there is not, and no caller's code
runs under the lock, as in :mod:`~rehuco_core.image_extractor`.
"""

import io
import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import TracebackType
from typing import Final, Self

from PIL import Image

from .analysis_steps import (
    DEFAULT_ANALYSIS_STEPS,
    AnalysisStep,
    AnalysisSteps,
    AnalysisWish,
    StepRecord,
    StepUnavailableError,
)
from .image_scanning import decode_error_text
from .preview_store import PreviewStore
from .scan_sidecar import ScanKey
from .server_gate import GateTurn, ReadRank, next_turn

LOG: Final = logging.getLogger(__name__)

ANALYSIS_WORKERS: Final = 2
"""How many images are analyzed at once. Measured on 12 logical processors with the two detectors that can be downloaded
(#324): the small one takes 13 ms an image on one thread and 7 ms on two; the large one keeps every processor busy by
itself, 184 ms either way."""


@dataclass(frozen=True, slots=True)
class Analysis:
    """What became of one image's steps.

    :param key: the image.
    :param failures: why each step the image still lacks did not run, by its name; empty when it lacks none.
    """

    key: ScanKey
    failures: Mapping[str, str] = field(default_factory=dict)


type AnalyzedListener = Callable[[Analysis], None]


type AnalysisKey = tuple[PreviewStore, ScanKey, tuple[AnalysisStep, ...], bool]


@dataclass(eq=False, slots=True)
class AnalysisWork:
    """One image waiting for its steps or having them run, for everyone who asked for them.

    :param key: its record's store, the image, the steps, and whether one that failed on it is tried again.
    :param turn: its place in line.
    :param working: its working image as handed over, or ``None`` to have the store read it.
    :param requests: who asked, and whom to tell.
    :param started: whether a thread has taken it, after which it is finished whoever withdraws.
    """

    key: AnalysisKey
    turn: GateTurn
    working: bytes | None
    requests: list[tuple[AnalysisAsker, AnalyzedListener]] = field(default_factory=list)
    started: bool = False


@dataclass(slots=True)
class StepsOutcome:
    """What became of the steps run on one image.

    :param records: what is to be kept of each step that ran, by its name.
    :param failures: why each of the others did not, by its name.
    :param failed: those of them that failed on the image itself, and are not tried on it again for now.
    """

    records: dict[str, StepRecord] = field(default_factory=dict)
    failures: dict[str, str] = field(default_factory=dict)
    failed: list[AnalysisStep] = field(default_factory=list)


class AnalysisAsker:
    """One viewer of a record, or one scan of it, asking for its images' steps. Made by :meth:`ImageAnalyzer.asker`; a
    context manager, closed on the way out.

    :param analyzer: who does the work.
    :param store: the record's store.
    :param rank: whose images these are.
    """

    def __init__(self, analyzer: ImageAnalyzer, store: PreviewStore, rank: ReadRank) -> None:
        self.__analyzer: Final = analyzer
        self.closed = False
        """Whether it was closed, after which it is asked for nothing; the analyzer's to set, under its lock."""
        self.store: Final = store
        self.rank = rank
        """Whose images these are; its owner's to change, for what it asks from then on."""

    def ask(self, key: ScanKey, wish: AnalysisWish, on_done: AnalyzedListener, working: bytes | None = None) -> bool:
        """Have the steps an image lacks run on it.

        :param key: the image, extracted already.
        :param wish: the steps wanted.
        :param on_done: told once what became of them, on a thread of the analyzer; not told when it is withdrawn.
        :param working: the image's working image, as WebP, from whoever has just made it: there may be no file to read
            it back from. ``None`` to have it read from the store.
        :returns: whether it was asked for; ``False`` when the image lacks none, or this asker is closed, and nobody is
            told anything.
        """
        return self.__analyzer.ask(self, key, wish, on_done, working)

    def withdraw(self, key: ScanKey | None = None) -> int:
        """Take back what still waits; an image whose steps are running is finished, and its asker told.

        :param key: the image, or ``None`` for all.
        :returns: how many requests were taken back.
        """
        return self.__analyzer.withdraw(self, key)

    def close(self) -> None:
        """Withdraw what waits, and ask for nothing more."""
        self.__analyzer.let_go(self)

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


class ImageAnalyzer:
    """The threads that run the steps, and what waits for them. Safe to use from any thread.

    Its public methods but :meth:`asker` are :class:`AnalysisAsker`'s to call.

    :param steps: the steps there are, for whoever makes a wish of them.
    :param workers: how many images may be in work at once.
    """

    def __init__(self, steps: AnalysisSteps = DEFAULT_ANALYSIS_STEPS, workers: int = ANALYSIS_WORKERS) -> None:
        self.__steps: Final = steps
        self.__workers: Final = workers
        self.__lock: Final = threading.Lock()
        # all of it under the lock
        self.__running = 0
        self.__works: Final[dict[AnalysisKey, AnalysisWork]] = {}
        self.__unavailable: Final[dict[str, tuple[AnalysisStep, str]]] = {}
        """The steps that could not run when last tried, by name, and the reason logged."""

    @property
    def steps(self) -> AnalysisSteps:
        """The steps there are."""
        return self.__steps

    def asker(self, store: PreviewStore, rank: ReadRank) -> AnalysisAsker:
        """Start asking for the steps of a record's images.

        :param store: the record's store, which is told what ran.
        :param rank: whose images they are.
        :returns: the asker, to be closed.
        """
        return AnalysisAsker(self, store, rank)

    # region What an asker calls

    def ask(
        self,
        asker: AnalysisAsker,
        key: ScanKey,
        wish: AnalysisWish,
        on_done: AnalyzedListener,
        working: bytes | None,
    ) -> bool:
        """See :meth:`AnalysisAsker.ask`.

        :param asker: who asks.
        :param key: the image.
        :param wish: the steps wanted.
        :param on_done: whom to tell.
        :param working: the working image, or ``None``.
        :returns: whether it was asked for.
        """
        with self.__lock:
            # the store has what a finished work found before that work is let go of, so one or the other is seen here
            steps = asker.store.missing_steps(key, wish)
            if asker.closed or not steps:
                return False
            work_key = (asker.store, key, steps, wish.retry_failed)
            work = self.__works.get(work_key)
            if work is None:
                work = self.__works[work_key] = AnalysisWork(work_key, next_turn(asker.rank), working)
            elif not work.started:
                if asker.rank <= work.turn.rank:
                    # as urgent as this request is, and as new
                    work.turn = next_turn(asker.rank)
                if work.working is None:
                    # there may be no file for the store to read it from
                    work.working = working
            work.requests.append((asker, on_done))
            if self.__running < self.__workers and not work.started:
                self.__running += 1
                threading.Thread(target=self.__work, name="image-analyzer", daemon=True).start()
        return True

    def withdraw(self, asker: AnalysisAsker, key: ScanKey | None) -> int:
        """See :meth:`AnalysisAsker.withdraw`.

        :param asker: who asked.
        :param key: the image, or ``None`` for all.
        :returns: how many requests were taken back.
        """
        withdrawn = 0
        with self.__lock:
            for work_key, work in list(self.__works.items()):
                if work.started or key not in (None, work_key[1]):
                    continue
                kept = [request for request in work.requests if request[0] is not asker]
                if len(kept) == len(work.requests):
                    continue
                withdrawn += len(work.requests) - len(kept)
                work.requests = kept
                if not kept:
                    del self.__works[work_key]
                elif (rank := min(other.rank for other, _ in kept)) != work.turn.rank:
                    work.turn = next_turn(rank)
        return withdrawn

    def let_go(self, asker: AnalysisAsker) -> None:
        """Close an asker; nothing the second time.

        :param asker: the asker.
        """
        with self.__lock:
            asker.closed = True
        self.withdraw(asker, None)

    # endregion

    # region On the analyzer's threads

    def __work(self) -> None:
        """One thread: take the best waiting image until there is none. One that another thread is at, for other
        steps, is not waiting: that thread takes it next, and finds which of them ran."""
        while True:
            with self.__lock:
                busy = {work.key[:2] for work in self.__works.values() if work.started}
                waiting = [work for work in self.__works.values() if not work.started and work.key[:2] not in busy]
                if not waiting:
                    self.__running -= 1
                    return
                work = min(waiting, key=lambda work: work.turn)
                work.started = True
            self.__analyze(work)

    def __analyze(self, work: AnalysisWork) -> None:
        """Run one image's steps, tell the store and then the askers. Nothing here ends the thread, or leaves an asker
        waiting.

        :param work: the image.
        """
        store, key, steps, retry_failed = work.key
        try:
            # one that ran since it was asked for, as part of another request, is not run again, nor is one that failed
            lacking = store.missing_steps(key, AnalysisWish(steps, redo_outdated=True, retry_failed=True))
            to_run = store.missing_steps(key, AnalysisWish(steps, redo_outdated=True, retry_failed=retry_failed))
            outcome = self.__run_steps(work, to_run)
            if outcome.records:
                store.stamp(key, outcome.records)
            if outcome.failed:
                store.fail(key, outcome.failed)
            failures = outcome.failures
            failures |= {step.name: "it failed on this image before" for step in lacking if step not in to_run}
        # whatever else goes wrong here, an asker left waiting for good would be worse
        except Exception as error:  # pylint: disable=broad-exception-caught
            LOG.exception("What was found of %s could not be kept.", key[0])
            failures = {step.name: decode_error_text(error) for step in steps}
        with self.__lock:
            # the store was told first, so whoever asks from here on finds it there
            del self.__works[work.key]
        analysis = Analysis(key, failures)
        for _, on_done in work.requests:
            try:
                on_done(analysis)
            except Exception:  # pylint: disable=broad-exception-caught
                LOG.exception("Whoever asked for an image's analysis failed to take it.")

    def __run_steps(self, work: AnalysisWork, steps: tuple[AnalysisStep, ...]) -> StepsOutcome:
        """Decode an image's working image once, and run on it the steps that can run now.

        :param work: the image.
        :param steps: the steps.
        :returns: what became of them.
        """
        outcome = StepsOutcome()
        steps = self.__available(steps, outcome)
        if not steps:
            return outcome
        store, key, *_ = work.key
        try:
            webp = work.working if work.working is not None else store.working_image(key)
            if webp is None:
                raise LookupError("its working image could not be read")
            with Image.open(io.BytesIO(webp)) as image:
                # the pixels alone, with no decoder behind them for a step to trip over
                pixels = image.copy()
        except Exception as error:  # pylint: disable=broad-exception-caught
            LOG.warning("%s could not be analyzed: %s", key[0], error)
            outcome.failures |= {step.name: decode_error_text(error) for step in steps}
            return outcome
        for step in steps:
            try:
                findings = step.run(pixels)
            except StepUnavailableError as error:
                self.__log_unavailable(step, str(error))
                outcome.failures[step.name] = str(error)
            # a step is a model somebody else wrote: whatever it raises costs this step on this image and nothing else
            except Exception as error:  # pylint: disable=broad-exception-caught
                LOG.warning("%s: the step %r failed.", key[0], step.name, exc_info=True)
                outcome.failures[step.name] = decode_error_text(error)
                outcome.failed.append(step)
            else:
                outcome.records[step.name] = StepRecord(step.version, step.model, findings)
                with self.__lock:
                    self.__unavailable.pop(step.name, None)
        return outcome

    def __available(self, steps: tuple[AnalysisStep, ...], outcome: StepsOutcome) -> tuple[AnalysisStep, ...]:
        """Ask each step whether it can run now, so no image is read and decoded for one that cannot.

        :param steps: the steps.
        :param outcome: told why each of those that cannot does not.
        :returns: those that can.
        """
        available: list[AnalysisStep] = []
        for step in steps:
            try:
                step.check()
            except StepUnavailableError as error:
                self.__log_unavailable(step, str(error))
                outcome.failures[step.name] = str(error)
            else:
                available.append(step)
        return tuple(available)

    def __log_unavailable(self, step: AnalysisStep, reason: str) -> None:
        """Say once why a step cannot run, not once for every image of a pack.

        :param step: the step.
        :param reason: why.
        """
        said = (step, reason)
        with self.__lock:
            if self.__unavailable.get(step.name) == said:
                return
            self.__unavailable[step.name] = said
        LOG.warning("The step %r cannot run now: %s", step.name, reason)

    # endregion


DEFAULT_IMAGE_ANALYZER: Final = ImageAnalyzer()
"""The process-wide analyzer."""
