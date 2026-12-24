"""The deleminAPI clients: Delemin (sync) and AsyncDelemin (asyncio), on httpx."""

from __future__ import annotations

import asyncio
import email.utils
import json
import os
import random
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Mapping, Optional, Tuple, Union
from urllib.parse import quote

import httpx

from ._operations import OPERATIONS, RENAMED, _AsyncOperations, _SyncOperations
from ._version import __version__

DEFAULT_BASE_URL = "https://delemin.com/api/v1"
TokenSource = Union[str, Callable[[], str]]
AsyncTokenSource = Union[str, Callable[[], Union[str, Awaitable[str]]]]
#: an answer to ``ask`` is written while you wait – an analysis of a whole group takes minutes
ASK_TIMEOUT = 300.0


class DeleminError(Exception):
    """An error answer from deleminAPI, or a network failure after the last retry (status 0)."""

    def __init__(self, status: int, code: str, message: str, body: Any = None, headers: Optional[httpx.Headers] = None):
        super().__init__(f"{status} {code}: {message}" if status else f"{code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.body = body
        self.headers = headers


@dataclass(frozen=True)
class ResponseInfo:
    """What the response headers say about the call: its cost and the key's quota."""

    status: int
    credits: Optional[float]
    limit: Optional[int]
    remaining: Optional[int]
    daily_limit: Optional[int]
    daily_remaining: Optional[int]
    headers: httpx.Headers

    @classmethod
    def from_response(cls, r: httpx.Response) -> ResponseInfo:
        def num(name: str, kind: type = int) -> Any:
            v = r.headers.get(name)
            try:
                return kind(v) if v not in (None, "") else None
            except ValueError:
                return None

        return cls(r.status_code, num("x-delemin-credits", float), num("x-ratelimit-limit"), num("x-ratelimit-remaining"),
                   num("x-ratelimit-daily-limit"), num("x-ratelimit-daily-remaining"), r.headers)


def retry_after_seconds(value: Optional[str], now: Optional[float] = None) -> Optional[float]:
    """Retry-After as seconds or an HTTP date → seconds to wait, or None."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value).timestamp()
    except (TypeError, ValueError):
        return None
    return max(0.0, when - (time.time() if now is None else now))


def _build(operation: str, params: Mapping[str, Any]) -> Tuple[str, str, Dict[str, str], Optional[Dict[str, Any]]]:
    info = OPERATIONS.get(operation)
    if info is None:
        raise DeleminError(0, "invalid_argument", f"Unknown operation: {operation}")
    args = {RENAMED.get(k, k): v for k, v in params.items() if v is not None}
    path = info["path"]
    for name in info["path_params"]:
        v = args.pop(name, None)
        if v in (None, ""):
            raise DeleminError(0, "invalid_argument", f"{operation}: {name} is required")
        path = path.replace("{" + name + "}", quote(str(v), safe=""))
    query: Dict[str, str] = {}
    for name in info["query_params"]:
        if name not in args:
            continue
        v = args.pop(name)
        if isinstance(v, bool):
            query[name] = "true" if v else "false"
        elif isinstance(v, (list, tuple)):
            query[name] = ",".join(str(x) for x in v)
        elif isinstance(v, dict):
            query[name] = json.dumps(v)
        else:
            query[name] = str(v)
    body = args if info["body"] else None
    if not info["body"] and args:
        raise DeleminError(0, "invalid_argument", f"{operation}: unknown parameter(s) {', '.join(sorted(args))}")
    return info["method"], path, query, body


def _decode(r: httpx.Response) -> Any:
    if not r.content:
        return None
    try:
        return r.json()
    except ValueError:
        return r.text


def _error(r: httpx.Response, data: Any) -> DeleminError:
    e: Dict[str, Any] = data["error"] if isinstance(data, dict) and isinstance(data.get("error"), dict) else {}
    return DeleminError(r.status_code, e.get("code") or f"http_{r.status_code}", e.get("message") or f"HTTP {r.status_code}", data, r.headers)


def _retryable(status: int, method: str) -> bool:
    return status in (429, 503) or (method in ("GET", "DELETE") and status in (502, 504))


class _Base:
    def __init__(self, api_key: Optional[str], access_token: Any, base_url: str, max_retries: int, max_retry_delay: float,
                 user_agent: Optional[str], timeout: Optional[float] = None):
        token = access_token if access_token is not None else (api_key or os.environ.get("DELEMIN_API_KEY"))
        if not token:
            raise DeleminError(0, "missing_key", "Pass api_key or access_token (or set DELEMIN_API_KEY).")
        self._token = token
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self.max_retry_delay = max_retry_delay
        self.timeout = timeout
        self._user_agent = f"delemin-python/{__version__}" + (f" {user_agent}" if user_agent else "")

    def _timeout_of(self, operation: str) -> Optional[float]:
        """``ask`` waits at least five minutes; the other operations as long as the client was told to."""
        return max(self.timeout, ASK_TIMEOUT) if operation == "ask" and self.timeout is not None else None

    def _headers(self, token: str, body: bool) -> Dict[str, str]:
        h = {"Authorization": f"Bearer {token}", "Accept": "application/json", "User-Agent": self._user_agent}
        if body:
            h["Content-Type"] = "application/json"
        return h

    def _wait(self, r: Optional[httpx.Response], attempt: int) -> Optional[float]:
        """Seconds to wait before the next attempt, or None when no retry should be made."""
        if attempt >= self.max_retries:
            return None
        ra = retry_after_seconds(r.headers.get("retry-after")) if r is not None else None
        wait = ra if ra is not None else min(self.max_retry_delay, 2.0 ** attempt + random.random() / 4)
        return wait if wait <= self.max_retry_delay else None


class Delemin(_Base, _SyncOperations):
    """Client for deleminAPI. Every operation has its own typed method (``get_company``, ``search_companies`` …);
    ``call(operation_id, **params)`` reaches any operation by its operationId in the OpenAPI document.

    >>> delemin = Delemin()                      # reads DELEMIN_API_KEY
    >>> delemin.get_company("59388517")["data"]["name"]
    """

    def __init__(self, api_key: Optional[str] = None, *, access_token: Optional[TokenSource] = None,
                 base_url: str = DEFAULT_BASE_URL, timeout: float = 60.0, max_retries: int = 3, max_retry_delay: float = 60.0,
                 user_agent: Optional[str] = None, http_client: Optional[httpx.Client] = None):
        super().__init__(api_key, access_token, base_url, max_retries, max_retry_delay, user_agent, timeout if http_client is None else None)
        self._http = http_client or httpx.Client(timeout=timeout)
        self._owns_http = http_client is None
        self.last_response: Optional[ResponseInfo] = None

    def __enter__(self) -> Delemin:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def call(self, operation: str, **params: Any) -> Any:
        """Call any operation by its operationId; path, query and body fields as keyword arguments."""
        return self._call_op(operation, params)

    def call_with_response(self, operation: str, **params: Any) -> Tuple[Any, ResponseInfo]:
        """As call(), plus the credits the call cost and the key's remaining quota."""
        data = self._call_op(operation, params)
        assert self.last_response is not None
        return data, self.last_response

    def _call_op(self, operation: str, params: Dict[str, Any]) -> Any:
        method, path, query, body = _build(operation, params)
        return self.request(method, path, query=query, json_body=body, timeout=self._timeout_of(operation))

    def request(self, method: str, path: str, *, query: Optional[Mapping[str, str]] = None, json_body: Any = None,
                timeout: Optional[float] = None) -> Any:
        """Send one request to a path under the base URL, with retries; returns the decoded JSON."""
        url = self.base_url + (path if path.startswith("/") else "/" + path)
        attempt = 0
        while True:
            token = self._token() if callable(self._token) else self._token
            try:
                r = self._http.request(method, url, params=query or None, headers=self._headers(token, json_body is not None),
                                       content=None if json_body is None else json.dumps(json_body),
                                       timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT)
            except httpx.TransportError as e:
                wait = self._wait(None, attempt) if method in ("GET", "DELETE") else None
                if wait is None:
                    raise DeleminError(0, "network_error", f"Request failed: {e}") from e
                time.sleep(wait)
                attempt += 1
                continue
            if _retryable(r.status_code, method):
                wait = self._wait(r, attempt)
                if wait is not None:
                    time.sleep(wait)
                    attempt += 1
                    continue
            data = _decode(r)
            if r.is_error:
                raise _error(r, data)
            self.last_response = ResponseInfo.from_response(r)
            return data


class AsyncDelemin(_Base, _AsyncOperations):
    """The asyncio client – the same methods as :class:`Delemin`, awaited."""

    def __init__(self, api_key: Optional[str] = None, *, access_token: Optional[AsyncTokenSource] = None,
                 base_url: str = DEFAULT_BASE_URL, timeout: float = 60.0, max_retries: int = 3, max_retry_delay: float = 60.0,
                 user_agent: Optional[str] = None, http_client: Optional[httpx.AsyncClient] = None):
        super().__init__(api_key, access_token, base_url, max_retries, max_retry_delay, user_agent, timeout if http_client is None else None)
        self._http = http_client or httpx.AsyncClient(timeout=timeout)
        self._owns_http = http_client is None
        self.last_response: Optional[ResponseInfo] = None

    async def __aenter__(self) -> AsyncDelemin:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def call(self, operation: str, **params: Any) -> Any:
        return await self._call_op(operation, params)

    async def call_with_response(self, operation: str, **params: Any) -> Tuple[Any, ResponseInfo]:
        data = await self._call_op(operation, params)
        assert self.last_response is not None
        return data, self.last_response

    async def _call_op(self, operation: str, params: Dict[str, Any]) -> Any:
        method, path, query, body = _build(operation, params)
        return await self.request(method, path, query=query, json_body=body, timeout=self._timeout_of(operation))

    async def request(self, method: str, path: str, *, query: Optional[Mapping[str, str]] = None, json_body: Any = None,
                      timeout: Optional[float] = None) -> Any:
        url = self.base_url + (path if path.startswith("/") else "/" + path)
        attempt = 0
        while True:
            token = self._token() if callable(self._token) else self._token
            if asyncio.iscoroutine(token) or isinstance(token, Awaitable):
                token = await token
            try:
                r = await self._http.request(method, url, params=query or None,
                                             headers=self._headers(token, json_body is not None),
                                             content=None if json_body is None else json.dumps(json_body),
                                             timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT)
            except httpx.TransportError as e:
                wait = self._wait(None, attempt) if method in ("GET", "DELETE") else None
                if wait is None:
                    raise DeleminError(0, "network_error", f"Request failed: {e}") from e
                await asyncio.sleep(wait)
                attempt += 1
                continue
            if _retryable(r.status_code, method):
                wait = self._wait(r, attempt)
                if wait is not None:
                    await asyncio.sleep(wait)
                    attempt += 1
                    continue
            data = _decode(r)
            if r.is_error:
                raise _error(r, data)
            self.last_response = ResponseInfo.from_response(r)
            return data
