"""The pages of a logged-in device: the home page, and a tutorial's ([[nodes#web-pages]], #440, #797)."""

import logging
import sqlite3
from typing import Final
from uuid import UUID

from fastapi import APIRouter, Request, Response

from .served_catalog import ServedCatalog
from .tutorial_page import TUTORIAL_PATH, NoSuchFileError
from .user_catalog import UserCatalog
from .web_templates import message_page, page

LOG: Final = logging.getLogger(__name__)

HOME_PATH: Final = "/"

NO_DEVICE_TEXT: Final = "No device is logged in."
NO_CATALOG_TEXT: Final = "No catalog is open in rehuco."
NO_TUTORIAL_TEXT: Final = "The open catalog has no such tutorial."
NO_FILE_TEXT: Final = "The tutorial has no such file to show."
UNREADABLE_TEXT: Final = "The catalog cannot be read now."


def page_routes(catalog: ServedCatalog) -> APIRouter:
    """Where a device browses the catalog.

    :param catalog: the open catalog.
    """
    router = APIRouter()

    def user_catalog(request: Request) -> UserCatalog | Response:
        """The open catalog as the request's user sees it.

        :param request: the request.
        :returns: it, or the page saying why there is none.
        """
        session = request.state.session
        if session is None:
            # the agent, which is no user
            return message_page(request, NO_DEVICE_TEXT)
        state = catalog.state
        if state.files is None:
            return message_page(request, NO_CATALOG_TEXT)
        return UserCatalog(state, state.files, session.username)

    @router.get(HOME_PATH)
    def home(request: Request) -> Response:
        """Show the user's bookmarks and the tutorials they viewed last.

        :param request: the request.
        """
        user = user_catalog(request)
        return user if isinstance(user, Response) else page(request, "home.html", home=user.home())

    @router.get(TUTORIAL_PATH + "/{root_id}/{relative:path}")
    def tutorial(request: Request, root_id: str, relative: str, file: str = "") -> Response:
        """Show one tutorial, or one of its files.

        :param request: the request.
        :param root_id: its root's id.
        :param relative: its record's path under the root.
        :param file: the content key of the file to show; empty for the tutorial's details.
        """
        user = user_catalog(request)
        if isinstance(user, Response):
            return user
        try:
            root = UUID(root_id)
        except ValueError:
            return message_page(request, NO_TUTORIAL_TEXT, 404)
        try:
            view = user.tutorial(root, relative, file)
        except NoSuchFileError:
            return message_page(request, NO_FILE_TEXT, 404)
        except sqlite3.Error as error:
            LOG.warning("could not read the catalog: %s", error)
            return message_page(request, UNREADABLE_TEXT, 503)
        if view is None:
            return message_page(request, NO_TUTORIAL_TEXT, 404)
        return page(request, "tutorial.html", tutorial=view)

    return router
