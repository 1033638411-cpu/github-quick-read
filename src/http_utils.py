"""Minimal stdlib HTTP utilities with retries and timeouts."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any


class HttpRequestError(RuntimeError):
    """Raised when an HTTP request fails after retries."""

    def __init__(self, url: str, status: int | None, detail: str) -> None:
        super().__init__(f"HTTP error {status or 'network'} for {url}: {detail}")
        self.url = url
        self.status = status
        self.detail = detail


def _perform_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: int = 20,
    retries: int = 2,
) -> bytes:
    req_headers = {"User-Agent": "github-quick-read/1.0"}
    if headers:
        req_headers.update(headers)

    last_exc: HttpRequestError | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
            last_exc = HttpRequestError(url, exc.code, err_body)
            # Retry only transient rate-limit or server errors
            if exc.code not in {429, 500, 502, 503, 504} or attempt >= retries:
                raise last_exc from exc
        except urllib.error.URLError as exc:
            last_exc = HttpRequestError(url, None, str(exc.reason))
            if attempt >= retries:
                raise last_exc from exc

        time.sleep(1.5 * (attempt + 1))

    assert last_exc is not None
    raise last_exc


def request_text(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: int = 20,
    retries: int = 2,
) -> str:
    """Perform a GET request and decode response body as UTF-8 text."""
    raw = _perform_request(url, headers=headers, timeout=timeout, retries=retries)
    return raw.decode("utf-8", errors="replace")


def request_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: int = 25,
    retries: int = 2,
) -> Any:
    """Perform an HTTP request and parse the JSON response."""
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)

    body: bytes | None = None
    if payload is not None:
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    raw = _perform_request(
        url,
        method=method,
        headers=req_headers,
        body=body,
        timeout=timeout,
        retries=retries,
    )
    text = raw.decode("utf-8", errors="replace").strip()
    return json.loads(text) if text else {}
