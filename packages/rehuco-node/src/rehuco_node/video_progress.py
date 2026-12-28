"""Where a user stopped in a video, read and written by the page's player: ``/progress/<root_id>/<record>`` (#441,
[[discovery-trust-access#user-auth]], [[field-schema#watch-progress]]).

Whose progress it is comes from the device's session, never from the request, so the agent's token, which names no
user, is refused. The write is core's :func:`~rehuco_core.record_progress`, the agent's own, under the record's lock.
"""

import logging
import math
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Final
from uuid import UUID

from fastapi import APIRouter, Form, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from rehuco_core import (
    VIDEO_EXTENSIONS,
    RehuDocument,
    is_legacy_record_name,
    is_valid_content_key,
    read_progress,
    read_videos,
    record_progress,
)

from .served_catalog import CatalogState, ServedCatalog
from .tutorial_page import PROGRESS_PATH, is_named_as, watched_percent
from .user_catalog import UserCatalog
from .web_templates import NOT_KEPT

LOG: Final = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class WatchedVideo:
    """The video a request is about.

    :param record: its tutorial's record.
    :param key: its content key.
    :param username: whose progress.
    :param state: the catalog it was found in.
    """

    record: Path
    key: str
    username: str
    state: CatalogState

    @classmethod
    def requested(cls, state: CatalogState, request: Request, address: tuple[str, str], key: str) -> WatchedVideo:
        """Find what a request names. Whether the file is there is not asked.

        :param state: the open catalog.
        :param request: the request.
        :param address: the root's id and the record's path under it, as the request spells them.
        :param key: the video's content key.
        :raises HTTPException: when the request is no device's, or names no video of a tutorial that can be reached.
        """
        session = request.state.session
        if session is None:
            raise HTTPException(status_code=403)
        root_id, relative = address
        try:
            found = (
                UserCatalog(state, state.files, session.username).tutorial_at(UUID(root_id), relative)
                if state.files is not None
                else None
            )
        except ValueError:
            found = None
        except sqlite3.Error as error:
            LOG.warning("could not read the catalog: %s", error)
            raise HTTPException(status_code=503) from error
        if found is None:
            raise HTTPException(status_code=404)
        row, root = found
        if not root.reachable:
            # said at once: a share that is off holds a read for many seconds
            raise HTTPException(status_code=503)
        record = root.path / row.record.path
        if not is_valid_content_key(record, key) or not is_named_as(key, VIDEO_EXTENSIONS):
            raise HTTPException(status_code=422)
        if is_legacy_record_name(record.name):
            # nothing is written for one until it is converted
            raise HTTPException(status_code=409)
        return cls(record, key, session.username, state)

    def answer(self) -> Response:
        """What is stored now: the position, and the percentage the tree shows.

        :raises OSError: when the record cannot be read.
        :raises ValueError: when it is not one.
        """
        document = RehuDocument.load(self.record, username=self.username)
        entry = read_progress(document, self.username).get(self.key)
        percent = watched_percent(read_videos(document).get(self.key), entry)
        stored: dict[str, Any] = {"position": 0.0 if entry is None else entry.position, "percent": percent}
        return JSONResponse(stored, headers=NOT_KEPT)

    def record_position(self, position: float, duration: float | None) -> None:
        """Write where the user is.

        :param position: the position, in seconds.
        :param duration: the length the player saw.
        :raises OSError: when the record cannot be read or written now, its lock held too long included.
        :raises ValueError: when it is not a tutorial's, or may not be written.
        """
        record_progress(
            self.record,
            self.username,
            self.key,
            position,
            duration,
            rules=self.state.watch_rules,
            current_username=self.state.agent_username,
        )


def is_playback(position: float, duration: float | None) -> bool:
    """Whether a position and a length are ones a player can be at.

    :param position: the position.
    :param duration: the length, ``None`` when the player does not know it.
    """
    return 0 <= position < math.inf and (duration is None or 0 < duration < math.inf)


def progress_routes(catalog: ServedCatalog) -> APIRouter:
    """Where a page reads and writes a video's position.

    :param catalog: the open catalog.
    """
    router = APIRouter(prefix=PROGRESS_PATH)

    def refused(record: Path, error: Exception) -> HTTPException:
        """What a record that could not be read or written answers.

        :param record: the record.
        :param error: why.
        """
        LOG.warning("could not keep where a video of %s was left: %s", record, error)
        return HTTPException(status_code=503 if isinstance(error, OSError) else 409)

    @router.get("/{root_id}/{relative:path}")
    def stored(request: Request, root_id: str, relative: str, file: str = "") -> Response:
        """Say where the user is in a video, whichever device wrote it.

        :param request: the request.
        :param root_id: the root's id.
        :param relative: the record's path under it.
        :param file: the video's content key.
        """
        video = WatchedVideo.requested(catalog.state, request, (root_id, relative), file)
        try:
            return video.answer()
        except (OSError, ValueError) as error:
            raise refused(video.record, error) from error

    # each parameter is a part of the one request
    @router.post("/{root_id}/{relative:path}")
    def write(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        request: Request,
        root_id: str,
        relative: str,
        file: Annotated[str, Form()],
        position: Annotated[float, Form()],
        duration: Annotated[float | None, Form()] = None,
    ) -> Response:
        """Write where the user is in a video, and say what is stored now.

        :param request: the request.
        :param root_id: the root's id.
        :param relative: the record's path under it.
        :param file: the video's content key.
        :param position: where it is, in seconds.
        :param duration: its length, left out when the player does not know it.
        """
        video = WatchedVideo.requested(catalog.state, request, (root_id, relative), file)
        if not is_playback(position, duration):
            raise HTTPException(status_code=422)
        try:
            video.record_position(position, duration)
            return video.answer()
        except (OSError, ValueError) as error:
            raise refused(video.record, error) from error

    return router
