"""The node's FastAPI app (#515, #422, #433, #440, [[nodes#web-pages]]).

``/status``, ``/login`` and the pages' own files answer anyone. Everything else is refused without the machine-local
token the agent gave the node it started, or the session of a device that logged in
([[discovery-trust-access#user-auth]]); the one-time passwords are the agent's alone. No folder path is ever in an
answer.
"""

import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Final

from fastapi import APIRouter, Body, Depends, FastAPI, Form, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse

from . import __version__
from .client_presence import ClientPresence
from .logins import (
    DAY_SECONDS,
    LAST_REAUTHENTICATE_DAYS,
    DeviceSession,
    LoginStore,
    LoginStoreError,
    PasswordState,
    shown_code,
    typed_form,
)
from .media_files import media_routes
from .served_catalog import ServedCatalog
from .video_progress import progress_routes
from .web_pages import HOME_PATH, page_routes
from .web_templates import NOT_KEPT, STATIC_PATH, PageFiles, message_page, page

LOG: Final = logging.getLogger(__name__)

STATUS_PATH: Final = "/status"
LOGIN_PATH: Final = "/login"
PASSWORDS_PATH: Final = "/otp"

OPEN_PATHS: Final = frozenset({STATUS_PATH, LOGIN_PATH})
"""What answers anyone, beside the files under :data:`~rehuco_node.web_templates.STATIC_PATH`."""

BEARER: Final = "Bearer "

COOKIE_SECONDS: Final = LAST_REAUTHENTICATE_DAYS * DAY_SECONDS
"""How long a browser keeps the session's cookie: the longest the setting allows, since the node judges the age."""

REFUSED_TEXT: Final = "This code is wrong, was already used or has expired."
NOT_LOGGED_IN_TEXT: Final = "This device is not logged in."
UNUSABLE_TEXT: Final = "The node cannot log devices in now; its log has the reason."


def authorized(header: str, token: str | None) -> bool:
    """Whether a request's ``Authorization`` header carries the token.

    :param header: the header's value, empty when there is none.
    :param token: the node's token; ``None`` or empty refuses everything.
    """
    if not token or not header.startswith(BEARER):
        return False
    return secrets.compare_digest(header.removeprefix(BEARER).encode(), token.encode())


def session_cookie(port: int) -> str:
    """The name of the cookie holding a device's session. A browser keeps one set of cookies for all the ports of a
    host, so the name tells two users' nodes on one machine apart.

    :param port: the node's port.
    """
    return f"rehuco_session_{port}"


def require_agent(request: Request) -> None:
    """Let only the agent through: a device's session, an admin's too, issues no password.

    :param request: the request, already past the gate.
    :raises HTTPException: when it is a device's.
    """
    if not request.state.agent:
        raise HTTPException(status_code=403)


def password_routes(logins: LoginStore) -> APIRouter:
    """The agent's requests about one-time passwords: issue one, ask what became of it, withdraw it.

    :param logins: the passwords and sessions.
    """
    router = APIRouter(prefix=PASSWORDS_PATH, dependencies=[Depends(require_agent)])

    def answered(state: PasswordState | None) -> dict[str, Any]:
        """A password's state as an answer.

        :param state: the state.
        :raises HTTPException: when there is no such password.
        """
        if state is None:
            raise HTTPException(status_code=404)
        return {"state": state}

    @router.post("")
    def issue(username: Annotated[str, Body()], lifetime_seconds: Annotated[int, Body()]) -> dict[str, Any]:
        """Issue a login link's password, a plain user's.

        :param username: whom it logs in.
        :param lifetime_seconds: how long it is good for; 0 for until it is used or withdrawn.
        """
        try:
            password_id, code = logins.issue_link(username, lifetime_seconds)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {"id": password_id, "otp": code}

    @router.get("/{password_id}")
    def state(password_id: int) -> dict[str, Any]:
        """Say what became of a password.

        :param password_id: its id.
        """
        return answered(logins.password_state(password_id))

    @router.delete("/{password_id}")
    def withdraw(password_id: int) -> dict[str, Any]:
        """Withdraw a password, and say what it is now: one used a moment earlier stays used.

        :param password_id: its id.
        """
        return answered(logins.withdraw(password_id))

    return router


def login_routes(logins: LoginStore, clients: ClientPresence, cookie: str) -> APIRouter:
    """Where a device logs in: by the link it scanned, or by the code typed on the page.

    :param logins: the passwords and sessions.
    :param clients: the devices seen lately.
    :param cookie: the session cookie's name.
    """
    router = APIRouter()

    def end_replaced(session_id: int) -> None:
        """End the session a browser had before logging in again, so that browser counts once.

        :param session_id: the old session's id.
        """
        try:
            logins.revoke(session_id)
        except LoginStoreError as error:
            # the password is spent by now, so the browser still gets its new session
            LOG.warning("could not end session %d, replaced by a new login: %s", session_id, error)
        clients.forget(str(session_id))

    def login(request: Request, otp: str) -> Response:
        """Exchange a password for a session, kept by the browser as a cookie; with none, or a refused one, show the
        login page.

        :param request: the request.
        :param otp: the password, empty for none.
        """
        redeemed = logins.redeem(otp) if otp else None
        if redeemed is None and request.state.session is None:
            if otp:
                return page(request, "login.html", 403, text=REFUSED_TEXT)
            return page(request, "login.html", text=NOT_LOGGED_IN_TEXT)
        # a redirect, so the address left in the browser holds no password
        response = RedirectResponse(HOME_PATH, status_code=303, headers=NOT_KEPT)
        if redeemed is not None:
            session, session_token = redeemed
            if request.state.session is not None:
                end_replaced(request.state.session.id)
            # the password is named now that it is spent; a refused one is never logged, as it may still be good
            used = shown_code(typed_form(otp))
            LOG.info("a device logged in as %s with password %s, session %d", session.username, used, session.id)
            response.set_cookie(
                cookie, session_token, max_age=COOKIE_SECONDS, path="/", secure=True, httponly=True, samesite="lax"
            )
        return response

    @router.get(LOGIN_PATH)
    def login_link(request: Request, otp: str = "") -> Response:
        """Log in by the link's password, or show the page.

        :param request: the request.
        :param otp: the password.
        """
        return login(request, otp)

    @router.post(LOGIN_PATH)
    def login_form(request: Request, otp: Annotated[str, Form()] = "") -> Response:
        """Log in by the password typed on the page.

        :param request: the request.
        :param otp: the password.
        """
        return login(request, otp)

    return router


def create_app(
    catalog: ServedCatalog, clients: ClientPresence, logins: LoginStore, token: str | None, port: int
) -> FastAPI:
    """Build the app.

    :param catalog: what there is to serve.
    :param clients: the devices using the pages.
    :param logins: the passwords and sessions.
    :param token: the agent's token, or ``None`` when the node was started without one.
    :param port: the port it is served on.
    :returns: the app.
    """
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    started = time.monotonic()
    cookie = session_cookie(port)

    def session_of(request: Request) -> DeviceSession | None:
        """The session a request's cookie stands for; blocks on the logins' file.

        :param request: the request.
        :returns: the session; ``None`` too when the logins cannot be read, which lets no device in.
        """
        session_token = request.cookies.get(cookie, "")
        if not session_token:
            return None
        try:
            return logins.session(session_token)
        except LoginStoreError:
            LOG.warning("could not check a device's session", exc_info=True)
            return None

    @app.middleware("http")
    async def gate(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        """Refuse every request but a status, a login or a page's own files' unless it is the agent's or a logged-in
        device's; a browser's page is sent to the login page instead.

        What it leaves in ``request.state`` is the only word on who asks: ``agent``, and ``session`` for a device,
        whose username is never read from the request itself.

        :param request: the request.
        :param call_next: what answers it.
        """
        agent = authorized(request.headers.get("authorization", ""), token)
        session = None if agent else await run_in_threadpool(session_of, request)
        request.state.agent = agent
        request.state.session = session
        if session is not None:
            clients.seen(str(session.id))
        elif not (agent or request.url.path in OPEN_PATHS or request.url.path.startswith(f"{STATIC_PATH}/")):
            if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
                # a browser opening a page: a session that ended, or never was, lands on the login page
                return RedirectResponse(LOGIN_PATH, status_code=303, headers=NOT_KEPT)
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        return await call_next(request)

    @app.exception_handler(LoginStoreError)
    async def logins_unusable(request: Request, error: LoginStoreError) -> Response:
        """Say that nobody can log in now.

        :param request: the request.
        :param error: why.
        """
        LOG.warning("the logins could not be used", exc_info=error)
        return message_page(request, UNUSABLE_TEXT, 503)

    @app.exception_handler(OSError)
    async def file_unreadable(request: Request, error: OSError) -> Response:
        """Say that a file could not be read: held by another program, or gone since it was looked up.

        :param request: the request.
        :param error: why.
        """
        LOG.warning("could not serve %s: %s", request.url.path, error)
        return JSONResponse({"detail": "The file could not be read."}, status_code=503)

    app.include_router(password_routes(logins))
    app.include_router(login_routes(logins, clients, cookie))
    app.include_router(page_routes(catalog))
    app.include_router(progress_routes(catalog))
    app.include_router(media_routes(catalog))
    app.mount(STATIC_PATH, PageFiles())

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
