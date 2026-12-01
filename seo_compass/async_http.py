"""Non-blocking Async HTTP Client (`asyncio` + `aiohttp` with stdlib `to_thread` fallback).

Uses `aiohttp.ClientSession` with connection pooling when `aiohttp` is installed, and
transparently falls back to `asyncio.to_thread(urllib.request.urlopen, ...)` bounded by
an `asyncio.Semaphore` when running in zero-dependency environments.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Coroutine, TypeVar

try:
    import aiohttp  # type: ignore[import-not-found]

    HAS_AIOHTTP = True
except ImportError:
    aiohttp = None
    HAS_AIOHTTP = False

T = TypeVar("T")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class HttpResponseData:
    status: int
    text: str
    content_type: str
    headers: dict[str, str]

    def json(self) -> Any:
        return json.loads(self.text)


class AsyncHttpError(Exception):
    def __init__(self, message: str, status: int = 0, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


class AsyncHttpClient:
    """Bounded-concurrency async HTTP client supporting GET and POST JSON/text requests."""

    def __init__(self, concurrency: int = 8, default_timeout: float = 6.5) -> None:
        self.concurrency = max(1, concurrency)
        self.default_timeout = default_timeout
        self._sem: asyncio.Semaphore | None = None
        self._session: Any = None

    async def __aenter__(self) -> AsyncHttpClient:
        self._sem = asyncio.Semaphore(self.concurrency)
        if HAS_AIOHTTP and aiohttp is not None:
            timeout_cfg = aiohttp.ClientTimeout(total=self.default_timeout)
            connector = aiohttp.TCPConnector(limit=self.concurrency * 2, ssl=True)
            self._session = aiohttp.ClientSession(timeout=timeout_cfg, connector=connector)
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        timeout: float | None = None,
        max_bytes: int = 400_000,
    ) -> HttpResponseData:
        sem = self._sem or asyncio.Semaphore(self.concurrency)
        merged_headers = {"User-Agent": DEFAULT_USER_AGENT}
        if headers:
            merged_headers.update(headers)
        data_bytes: bytes | None = None
        if json_body is not None:
            data_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            merged_headers.setdefault("Content-Type", "application/json")

        req_timeout = timeout or self.default_timeout

        async with sem:
            if self._session is not None and aiohttp is not None:
                return await self._request_aiohttp(
                    method, url, merged_headers, data_bytes, req_timeout, max_bytes
                )
            return await asyncio.to_thread(
                self._request_urllib_sync,
                method,
                url,
                merged_headers,
                data_bytes,
                req_timeout,
                max_bytes,
            )

    async def get(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        max_bytes: int = 400_000,
    ) -> HttpResponseData:
        return await self.request("GET", url, headers=headers, timeout=timeout, max_bytes=max_bytes)

    async def post_json(
        self,
        url: str,
        json_body: dict[str, Any],
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> HttpResponseData:
        return await self.request("POST", url, headers=headers, json_body=json_body, timeout=timeout)

    async def _request_aiohttp(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        data_bytes: bytes | None,
        timeout: float,
        max_bytes: int,
    ) -> HttpResponseData:
        assert aiohttp is not None
        client_timeout = aiohttp.ClientTimeout(total=timeout)
        try:
            async with self._session.request(
                method, url, headers=headers, data=data_bytes, timeout=client_timeout
            ) as resp:
                raw = await resp.content.read(max_bytes)
                charset = resp.charset or "utf-8"
                text = raw.decode(charset, errors="replace")
                ctype = resp.headers.get("Content-Type", "")
                hdr_dict = {str(k): str(v) for k, v in resp.headers.items()}
                if resp.status >= 400:
                    raise AsyncHttpError(f"HTTP {resp.status} for {url}", status=resp.status, body=text)
                return HttpResponseData(
                    status=resp.status, text=text, content_type=ctype, headers=hdr_dict
                )
        except AsyncHttpError:
            raise
        except Exception as exc:
            raise AsyncHttpError(str(exc), status=0) from exc

    @staticmethod
    def _request_urllib_sync(
        method: str,
        url: str,
        headers: dict[str, str],
        data_bytes: bytes | None,
        timeout: float,
        max_bytes: int,
    ) -> HttpResponseData:
        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(max_bytes)
                charset = resp.headers.get_content_charset() or "utf-8"
                text = raw.decode(charset, errors="replace")
                ctype = resp.headers.get("Content-Type", "")
                hdr_dict = {str(k): str(v) for k, v in resp.headers.items()}
                return HttpResponseData(
                    status=int(resp.status), text=text, content_type=ctype, headers=hdr_dict
                )
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read(32_000).decode("utf-8", errors="replace")
            except Exception:
                pass
            raise AsyncHttpError(f"HTTP {exc.code} for {url}", status=int(exc.code), body=err_body) from exc
        except Exception as exc:
            raise AsyncHttpError(str(exc), status=0) from exc


def run_async(coro: Coroutine[Any, Any, T]) -> T:
    """Safely run an async coroutine from synchronous code (even if an event loop is active in parent)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(asyncio.run, coro)
        return fut.result()
