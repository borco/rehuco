"""The pages' templates and the files they link ([[nodes#web-pages]], #440).

Everything comes from this package, never from a CDN: the node may have no internet. ``static`` holds Pico CSS 2.1.1,
MIT, as published on npm, with its license beside it.
"""

from pathlib import Path
from typing import Any, Final, override

from fastapi import Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .media_files import media_type

STATIC_PATH: Final = "/static"

NOT_KEPT: Final = {"Cache-Control": "no-store"}
"""The header that keeps an answer out of the browser's cache: a login's, or a page of one user's."""

TEMPLATES: Final = Jinja2Templates(Path(__file__).parent / "templates")


class PageFiles(StaticFiles):
    """Serves the style sheets and the script, to anyone."""

    def __init__(self) -> None:
        super().__init__(directory=Path(__file__).parent / "static")

    @override
    def file_response(self, full_path: Any, *args: Any, **kwargs: Any) -> Response:
        """Serve a file under the type its name says, not the machine's: a browser drops a style sheet that a Windows
        registry calls a plain text.

        :param full_path: the file.
        :param args: the rest, as the base class takes it.
        :param kwargs: the same, by name.
        """
        response = super().file_response(full_path, *args, **kwargs)
        response.headers["Content-Type"] = f"{media_type(str(full_path))}; charset=utf-8"
        return response


def page(request: Request, template: str, status_code: int = 200, **values: Any) -> Response:
    """Render a page; the browser never keeps it.

    :param request: the request it answers, whose session names the user in the header.
    :param template: the template's file name.
    :param status_code: the HTTP status.
    :param values: what the template shows.
    """
    session = request.state.session
    username = "" if session is None else session.username
    context = {"username": username} | values
    return TEMPLATES.TemplateResponse(request, template, context, status_code=status_code, headers=NOT_KEPT)


def message_page(request: Request, text: str, status_code: int = 200) -> Response:
    """A page of one line.

    :param request: the request it answers.
    :param text: the line.
    :param status_code: the HTTP status.
    """
    return page(request, "message.html", status_code, text=text)
