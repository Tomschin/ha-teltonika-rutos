"""Minimal async client for the Teltonika RutOS Web API (RutOS >= 7.06).

The API lives under ``<scheme>://<host>/api``. Authentication is done with
``POST /api/login`` which returns a short-lived bearer token. Every response is
wrapped as ``{"success": bool, "data": ..., "errors": [...]}``.

Response layouts differ between models and firmware versions, so this client
only handles transport and auth; parsing is done defensively in ``parse.py``.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import aiohttp

from .const import EP_LOGIN, EP_LOGOUT, LOGGER

REQUEST_TIMEOUT = 20
# The router's web server answers slowly under load (1-3 s per request on a
# RUTC50); more parallel requests than this end in timeouts.
MAX_PARALLEL = 4
# Refresh the token a bit before the router expires it.
TOKEN_SAFETY_MARGIN = 30
DEFAULT_TOKEN_LIFETIME = 300

# RutOS API error codes seen in the wild.
ERR_UNAUTHORIZED = {120, 121}
ERR_NOT_IMPLEMENTED = {122}


class RutosError(Exception):
    """Generic RutOS API error."""


class RutosConnectionError(RutosError):
    """Router not reachable."""


class RutosAuthError(RutosError):
    """Credentials rejected or permission missing."""


class RutosPermissionError(RutosError):
    """Logged in fine, but the user may not access this endpoint."""


class RutosNotSupported(RutosError):
    """Endpoint is not available on this device/firmware (or package missing)."""


class RutosNoData(RutosError):
    """Endpoint exists but has nothing to report now (HTTP 422, e.g. no Starlink dish)."""


class RutosApi:
    """Talk to a single RutOS device."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        username: str,
        password: str,
        *,
        scheme: str = "https",
        verify_ssl: bool = False,
    ) -> None:
        self._session = session
        self._host = host.strip().rstrip("/")
        self._username = username
        self._password = password
        self.scheme = scheme
        self._verify_ssl = verify_ssl
        self._token: str | None = None
        self._token_valid_until = 0.0
        self._login_lock = asyncio.Lock()
        # Shared by everything using this router: polls, probes, scans, buttons.
        self._slots = asyncio.Semaphore(MAX_PARALLEL)

    @property
    def base_url(self) -> str:
        """Return the API base URL."""
        return f"{self.scheme}://{self._host}/api"

    async def async_detect_scheme(self) -> str:
        """Try HTTPS first, then HTTP; log in with whichever answers."""
        last_err: Exception | None = None
        for scheme in ("https", "http"):
            self.scheme = scheme
            try:
                await self.async_login()
            except RutosConnectionError as err:
                last_err = err
                continue
            return scheme
        raise last_err or RutosConnectionError("No usable scheme")

    async def async_login(self) -> None:
        """Obtain a fresh bearer token."""
        data = await self._raw_request(
            "POST",
            EP_LOGIN,
            json={"username": self._username, "password": self._password},
            auth=False,
        )
        token = data.get("token") if isinstance(data, dict) else None
        if not token:
            raise RutosAuthError("Login response did not contain a token")
        lifetime = DEFAULT_TOKEN_LIFETIME
        if isinstance(data, dict):
            try:
                lifetime = int(data.get("expires", lifetime))
            except (TypeError, ValueError):
                pass
        self._token = token
        self._token_valid_until = time.monotonic() + max(
            lifetime - TOKEN_SAFETY_MARGIN, 30
        )

    async def async_logout(self) -> None:
        """Invalidate the token (best effort)."""
        if not self._token:
            return
        try:
            await self._raw_request("POST", EP_LOGOUT)
        except RutosError:
            pass
        self._token = None

    async def get(self, path: str) -> Any:
        """GET an endpoint and return its ``data`` payload."""
        return await self.request("GET", path)

    async def post(self, path: str, payload: Any | None = None) -> Any:
        """POST to an action endpoint."""
        return await self.request("POST", path, json=payload if payload is not None else {})

    async def request(self, method: str, path: str, json: Any | None = None) -> Any:
        """Authenticated request with one transparent re-login."""
        await self._ensure_token()
        try:
            return await self._raw_request(method, path, json=json)
        except RutosAuthError:
            # Token may have been invalidated (router reboot, other session).
            async with self._login_lock:
                await self.async_login()
            try:
                return await self._raw_request(method, path, json=json)
            except RutosAuthError as err:
                # Fresh token still rejected -> user lacks rights for this endpoint.
                raise RutosPermissionError(str(err)) from err

    async def _ensure_token(self) -> None:
        if self._token and time.monotonic() < self._token_valid_until:
            return
        async with self._login_lock:
            if self._token and time.monotonic() < self._token_valid_until:
                return
            await self.async_login()

    async def _raw_request(
        self,
        method: str,
        path: str,
        *,
        json: Any | None = None,
        auth: bool = True,
    ) -> Any:
        async with self._slots:
            return await self._send(method, path, json=json, auth=auth)

    async def _send(
        self,
        method: str,
        path: str,
        *,
        json: Any | None = None,
        auth: bool = True,
    ) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {"Accept": "application/json"}
        if auth and self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                resp = await self._session.request(
                    method,
                    url,
                    json=json,
                    headers=headers,
                    ssl=None if self._verify_ssl else False,
                )
                status = resp.status
                try:
                    body = await resp.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError):
                    body = None
        except (TimeoutError, aiohttp.ClientError, OSError) as err:
            raise RutosConnectionError(f"{method} {url}: {err}") from err

        if status == 401 or status == 403:
            raise RutosAuthError(f"{method} {path}: HTTP {status} {_errors(body)}")
        if status == 404:
            raise RutosNotSupported(f"{method} {path}: HTTP 404")
        if status == 422:
            raise RutosNoData(f"{method} {path}: HTTP 422 {_errors(body)}")
        if not isinstance(body, dict):
            raise RutosError(f"{method} {path}: HTTP {status}, unexpected body")

        if body.get("success") is False:
            codes = {e.get("code") for e in body.get("errors") or [] if isinstance(e, dict)}
            if codes & ERR_NOT_IMPLEMENTED:
                raise RutosNotSupported(f"{method} {path}: {_errors(body)}")
            if codes & ERR_UNAUTHORIZED:
                raise RutosAuthError(f"{method} {path}: {_errors(body)}")
            raise RutosError(f"{method} {path}: {_errors(body)}")
        if status >= 400:
            raise RutosError(f"{method} {path}: HTTP {status} {_errors(body)}")

        LOGGER.debug("%s %s -> %s", method, path, status)
        return body.get("data")


def _errors(body: Any) -> str:
    if isinstance(body, dict) and body.get("errors"):
        return "; ".join(
            f"[{e.get('code')}] {e.get('error')} ({e.get('source', '')})"
            if isinstance(e, dict)
            else str(e)
            for e in body["errors"]
        )
    return ""
