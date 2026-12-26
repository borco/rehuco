"""The node's FastAPI app (#515, [[nodes#web-pages]]).

``GET /status`` answers anyone. Everything else is refused without the machine-local token the agent gave the node it
started ([[discovery-trust-access#user-auth]]); device logins join it with #422. No folder path is ever in an answer.
"""

import secrets
import time
from collections.abc import Awaitable, Callable
from typing import Any, Final

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from . import __version__
from .client_presence import ClientPresence
from .served_catalog import ServedCatalog

STATUS_PATH: Final = "/status"
BEARER: Final = "Bearer "


def authorized(header: str, token: str | None) -> bool:
    """Whether a request's ``Authorization`` header carries the token.

    :param header: the header's value, empty when there is none.
    :param token: the node's token; ``None`` or empty refuses everything.
    """
    if not token or not header.startswith(BEARER):
        return False
    return secrets.compare_digest(header.removeprefix(BEARER).encode(), token.encode())


def create_app(catalog: ServedCatalog, clients: ClientPresence, token: str | None) -> FastAPI:
    """Build the app.

    :param catalog: what there is to serve.
    :param clients: the devices using the pages.
    :param token: the agent's token, or ``None`` when the node was started without one.
    :returns: the app.
    """
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    started = time.monotonic()

    @app.middleware("http")
    async def require_token(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        """Refuse every request but a status one unless it carries the token.

        :param request: the request.
        :param call_next: what answers it.
        """
        if request.url.path != STATUS_PATH and not authorized(request.headers.get("authorization", ""), token):
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        return await call_next(request)

    @app.get(STATUS_PATH)
    def status() -> dict[str, Any]:
        """What the node is: its version and uptime, the open catalog's roots and the devices using it."""
        state = catalog.state
        return {
            "version": __version__,
            "uptime_seconds": int(time.monotonic() - started),
            "catalog_open": state.open,
            "roots": [{"label": root.label, "reachable": root.reachable} for root in state.roots],
            "clients": clients.count(),
        }

    return app
