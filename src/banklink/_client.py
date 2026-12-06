from __future__ import annotations

import inspect
import json
from typing import Any, Callable, Dict, Optional
from datetime import datetime
import re

import httpx

from .errors import (
    OrgNotVerifiedError,
    AuthenticationError,
    BanklinkError,
    InsufficientCreditsError,
    NotFoundError,
    RateLimitError,
)

_DEFAULT_BASE_URL = "https://api.banklink.co.za/v1"
_USER_AGENT = "banklink-python/0.4.0"

_ERROR_MAP = {
    401: AuthenticationError,
    402: InsufficientCreditsError,
    404: NotFoundError,
    429: RateLimitError,
}


def _raise_for_status(response: httpx.Response) -> None:
    if response.is_success:
        return
    status = response.status_code
    try:
        payload = response.json()
        # v1 errors are {"error": {"code", "message"}}; tolerate {"error": "..."} too.
        error = payload.get("error")
        if isinstance(error, dict):
            code = error.get("code", "unknown_error")
            message = error.get("message", response.text)
        else:
            code = payload.get("code", "unknown_error")
            message = error if isinstance(error, str) else payload.get("message", response.text)
    except Exception:
        code = "unknown_error"
        message = response.text

    if code == "org_not_verified":
        raise OrgNotVerifiedError(status, code, message)
    exc_class = _ERROR_MAP.get(status, BanklinkError)
    raise exc_class(status, code, message)


def _progress_record(line: str) -> dict:
    event = json.loads(line)
    if not isinstance(event, dict) or event.get("type") not in {"heartbeat", "progress", "result", "error"}:
        raise BanklinkError(0, "invalid_response", "Invalid bank progress record")
    if event["type"] == "error":
        raise BanklinkError(0, "bank_error", event.get("message", "Bank connection failed"))
    if event["type"] == "progress":
        stage = event.get("stage")
        if stage not in {"connecting", "waiting_for_mfa", "fetching", "awaiting_qr_scan", "qr_expired"}:
            raise BanklinkError(0, "invalid_response", "Invalid bank progress stage")
        try:
            if stage == "awaiting_qr_scan":
                qr = event["qr"]
                if not isinstance(qr["image"], str) or len(qr["image"]) > 200_000: raise ValueError()
                if not re.fullmatch(r"data:image/(jpeg|png);base64,[A-Za-z0-9+/]+=*", qr["image"]): raise ValueError()
                if type(qr["attempt"]) is not int or qr["attempt"] < 1: raise ValueError()
                datetime.fromisoformat(qr["expiresAt"].replace("Z", "+00:00"))
            elif stage == "qr_expired":
                if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", event["retryId"]): raise ValueError()
                datetime.fromisoformat(event["retryUntil"].replace("Z", "+00:00"))
        except (KeyError, ValueError, TypeError, AttributeError):
            raise BanklinkError(0, "invalid_response", "Invalid bank QR progress") from None
    return event


def _stream_result(result: Any, finished: bool) -> Any:
    if not finished:
        raise BanklinkError(0, "incomplete_response", "Bank connection ended before completion")
    return result


class SyncClient:
    """Synchronous HTTP client for the Banklink API."""

    def __init__(
        self,
        api_key: str,
        base_url: str = _DEFAULT_BASE_URL,
        timeout: float = 30.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._http = httpx.Client(
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": _USER_AGENT,
            },
            timeout=timeout,
        )

    def request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        on_progress: Optional[Callable] = None,
    ) -> Any:
        url = f"{self._base_url}{path}"
        if on_progress is None:
            response = self._http.request(method, url, json=body)
            _raise_for_status(response)
            return response.json()
        with self._http.stream(method, url, json=body, headers={"Accept": "application/x-ndjson"}) as response:
            if not response.is_success:
                response.read()
            _raise_for_status(response)
            if "application/x-ndjson" not in response.headers.get("content-type", ""):
                return json.loads(response.read())
            result, finished, buffer = None, False, ""
            for chunk in response.iter_text():
                buffer += chunk
                lines = buffer.split("\n")
                buffer = lines.pop()
                for line in lines:
                    if not line.strip():
                        continue
                    if finished:
                        raise BanklinkError(0, "invalid_response", "Event after bank result")
                    event = _progress_record(line)
                    if event["type"] == "progress":
                        on_progress({k: v for k, v in event.items() if k != "type"})
                    elif event["type"] == "result":
                        result, finished = event.get("data"), True
            return _stream_result(result, finished and not buffer.strip())

    def get(self, path: str) -> Any:
        return self.request("GET", path)

    def post(self, path: str, body: Optional[Dict[str, Any]] = None, on_progress: Optional[Callable] = None) -> Any:
        return self.request("POST", path, body=body, on_progress=on_progress)

    def close(self) -> None:
        self._http.close()


class AsyncClient:
    """Asynchronous HTTP client for the Banklink API."""

    def __init__(
        self,
        api_key: str,
        base_url: str = _DEFAULT_BASE_URL,
        timeout: float = 30.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._http = httpx.AsyncClient(
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": _USER_AGENT,
            },
            timeout=timeout,
        )

    async def request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        on_progress: Optional[Callable] = None,
    ) -> Any:
        url = f"{self._base_url}{path}"
        if on_progress is None:
            response = await self._http.request(method, url, json=body)
            _raise_for_status(response)
            return response.json()
        async with self._http.stream(method, url, json=body, headers={"Accept": "application/x-ndjson"}) as response:
            if not response.is_success:
                await response.aread()
            _raise_for_status(response)
            if "application/x-ndjson" not in response.headers.get("content-type", ""):
                return json.loads(await response.aread())
            result, finished, buffer = None, False, ""
            async for chunk in response.aiter_text():
                buffer += chunk
                lines = buffer.split("\n")
                buffer = lines.pop()
                for line in lines:
                    if not line.strip():
                        continue
                    if finished:
                        raise BanklinkError(0, "invalid_response", "Event after bank result")
                    event = _progress_record(line)
                    if event["type"] == "progress":
                        callback = on_progress({k: v for k, v in event.items() if k != "type"})
                        if inspect.isawaitable(callback):
                            await callback
                    elif event["type"] == "result":
                        result, finished = event.get("data"), True
            return _stream_result(result, finished and not buffer.strip())

    async def get(self, path: str) -> Any:
        return await self.request("GET", path)

    async def post(self, path: str, body: Optional[Dict[str, Any]] = None, on_progress: Optional[Callable] = None) -> Any:
        return await self.request("POST", path, body=body, on_progress=on_progress)

    async def close(self) -> None:
        await self._http.aclose()
