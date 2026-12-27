"""A record's files over HTTP with Range: ``/media/<root_id>/<relative>`` (#433, [[nodes#web-pages]]).

Only a file under a root of the open catalog is served, and never one of the app's own. The path is a request's, so it
is compared with the root before the disk is touched, and judged by the name the disk gives it: on Windows
``INFO~1.REH``, ``info.rehu.`` and ``info.rehu::$DATA`` all open ``info.rehu``.
"""

import mimetypes
import os
import sys
from pathlib import Path
from typing import Final

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from rehuco_core import is_app_file_name

from .served_catalog import ServedCatalog

MEDIA_PATH: Final = "/media"

UNKNOWN_MEDIA_TYPE: Final = "application/octet-stream"

STANDARD_MEDIA_TYPES: Final = mimetypes.MimeTypes()
"""Python's own table. The module's functions add the machine's, and a Windows registry may call a ``.ts`` text."""

EXTRA_MEDIA_TYPES: Final = {
    ".asf": "video/x-ms-asf",
    ".cbz": "application/vnd.comicbook+zip",
    ".flv": "video/x-flv",
    ".m4v": "video/mp4",
    ".ts": "video/mp2t",
    ".vob": "video/mpeg",
    ".xhtml": "application/xhtml+xml",
}
"""What Python's table lacks, or names in a way browsers do not know."""

MEDIA_HEADERS: Final = {"X-Content-Type-Options": "nosniff"}
"""The headers of every file: a browser takes it for what it is said to be, so a text is never run as a page."""

SANDBOX_HEADERS: Final = MEDIA_HEADERS | {"Content-Security-Policy": "sandbox"}
"""The headers of a file that can hold scripts: they do not run, since here they would act as the logged-in user."""


def media_type(filename: str) -> str:
    """The media type a file is served under.

    :param filename: its name.
    """
    suffix = os.path.splitext(filename)[1].lower()
    if suffix in EXTRA_MEDIA_TYPES:
        return EXTRA_MEDIA_TYPES[suffix]
    guessed, encoding = STANDARD_MEDIA_TYPES.guess_file_type(filename)
    # a compressed file's type is the one inside it
    return guessed if guessed is not None and encoding is None else UNKNOWN_MEDIA_TYPE


def media_headers(served_type: str) -> dict[str, str]:
    """The headers a file is served with, beside those of its content.

    :param served_type: its media type.
    """
    scripted = served_type == "text/html" or served_type.endswith(("/xml", "+xml"))
    return SANDBOX_HEADERS if scripted else MEDIA_HEADERS


def content_file(root: Path, relative: str) -> Path | None:
    """The file a request names; blocks on the disk.

    :param root: the root's folder.
    :param relative: the path under it, as the request spells it.
    :returns: the file as the disk names it, links followed; ``None`` when there is none there to serve.
    """
    if sys.platform == "win32" and ":" in relative:
        # a drive, or a named stream of a file, a record's too: nothing a folder lists
        return None
    # before any disk access: an absolute path here could name another server, which the machine would then log in to
    joined = Path(os.path.normpath(root / relative))
    if not joined.is_relative_to(os.path.normpath(root)):
        return None
    try:
        found = Path(os.path.realpath(joined, strict=True))
        inside = found.is_relative_to(os.path.realpath(root, strict=True))
    except OSError, ValueError:
        # not there, or a name the system does not take
        return None
    return found if inside and not is_app_file_name(found.name) and found.is_file() else None


def media_routes(catalog: ServedCatalog) -> APIRouter:
    """Where a record's files are read.

    :param catalog: the open catalog.
    """
    router = APIRouter()

    @router.api_route(MEDIA_PATH + "/{root_id}/{relative:path}", methods=["GET", "HEAD"])
    def media(root_id: str, relative: str) -> FileResponse:
        """Serve one file, or the ranges of it the request asks for.

        :param root_id: the root's id.
        :param relative: the file's path under the root.
        :raises HTTPException: when there is no such file to serve, or its root is offline.
        """
        root = next((root for root in catalog.state.roots if str(root.root_id) == root_id.lower()), None)
        if root is None:
            raise HTTPException(status_code=404)
        if not root.reachable:
            # said at once: a share that is off holds a read for many seconds
            raise HTTPException(status_code=503)
        path = content_file(root.path, relative)
        if path is None:
            raise HTTPException(status_code=404)
        served_type = media_type(path.name)
        return FileResponse(path, media_type=served_type, headers=media_headers(served_type))

    return router
