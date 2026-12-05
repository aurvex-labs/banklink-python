from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Dict, Optional

from ..types import LinkResult

if TYPE_CHECKING:
    from .._client import AsyncClient, SyncClient


def _parse_link_result(raw: dict) -> LinkResult:
    raw = raw.get("data", raw)
    return LinkResult(
        type=raw["type"],
        profile_id=raw.get("profile_id"),
        account_number=raw.get("account_number"),
        message=raw.get("message"),
    )


class LinkResource:
    """Synchronous link resource for connecting bank accounts."""

    def __init__(self, client: SyncClient) -> None:
        self._client = client

    def create(
        self,
        *,
        bank_id: str,
        credentials: Dict[str, str],
        nickname: Optional[str] = None,
        save_credentials: bool = True,
        sync_transactions: bool = False,
        on_progress: Optional[Callable] = None,
    ) -> LinkResult:
        """Initiate a bank account link flow."""
        body: Dict[str, object] = {
            "bankId": bank_id,
            "credentials": credentials,
            "saveCredentials": save_credentials,
            "syncTransactions": sync_transactions,
        }
        if nickname is not None:
            body["nickname"] = nickname
        raw = self._client.post("/link", body=body, on_progress=on_progress)
        return _parse_link_result(raw)

    def request_qr_retry(self, retry_id: str) -> None:
        """Request another code during the 15-second retry window."""
        self._client.post("/bank-progress/qr-retry", body={"retryId": retry_id})


class AsyncLinkResource:
    """Asynchronous link resource for connecting bank accounts."""

    def __init__(self, client: AsyncClient) -> None:
        self._client = client

    async def create(
        self,
        *,
        bank_id: str,
        credentials: Dict[str, str],
        nickname: Optional[str] = None,
        save_credentials: bool = True,
        sync_transactions: bool = False,
        on_progress: Optional[Callable] = None,
    ) -> LinkResult:
        """Initiate a bank account link flow."""
        body: Dict[str, object] = {
            "bankId": bank_id,
            "credentials": credentials,
            "saveCredentials": save_credentials,
            "syncTransactions": sync_transactions,
        }
        if nickname is not None:
            body["nickname"] = nickname
        raw = await self._client.post("/link", body=body, on_progress=on_progress)
        return _parse_link_result(raw)

    async def request_qr_retry(self, retry_id: str) -> None:
        """Request another code during the 15-second retry window."""
        await self._client.post("/bank-progress/qr-retry", body={"retryId": retry_id})
