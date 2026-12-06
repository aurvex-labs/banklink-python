"""Customer-held key operations for Banklink v2."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Any, Callable, Mapping, TypedDict

from ._v2_transport import Bridge


class Profile(TypedDict):
    id: str
    bankId: str
    data: Any


@dataclass(frozen=True)
class JobOptions:
    """Parameters sealed into a job and callbacks for interactive sign-in.

    Return True from on_status during qr_expired to request a new code.
    on_otp should collect and return the one-time PIN as a string.
    """

    from_date: str | None = None
    to_date: str | None = None
    accounts: list[str] | None = None
    timeout: float | None = None
    on_status: Callable[[dict[str, Any]], bool | None] | None = None
    on_otp: Callable[[], str] | None = None

    def _payload(self) -> dict[str, Any]:
        return _present(
            fromDate=self.from_date,
            toDate=self.to_date,
            accounts=self.accounts,
            timeoutMs=None if self.timeout is None else _milliseconds(self.timeout),
        )


def _present(**values: Any) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def _milliseconds(seconds: float) -> int:
    milliseconds = int(seconds * 1000)
    if not 0 < milliseconds <= 2_147_483_647:
        raise ValueError("Timeouts and poll intervals must be between 0.001 and 2147483 seconds")
    return milliseconds


class _Resources:
    def __init__(self, bridge: Bridge, group: str) -> None:
        self._bridge = bridge
        self._group = group

    def _call(self, operation: str, *args: Any) -> Any:
        return self._bridge.call(f"{self._group}.{operation}", *args)

    def _job(self, operation: str, *args: Any, options: JobOptions | None = None) -> Any:
        opts = options if options is not None else JobOptions()
        return self._bridge.call(
            f"{self._group}.{operation}", *args,
            job=True, on_status=opts.on_status, on_otp=opts.on_otp,
        )


class CustomerKeys(_Resources):
    @staticmethod
    def generate() -> str:
        """Generate a private seed locally. Back it up before registering."""
        return "blseed_v1_" + secrets.token_urlsafe(32)

    def public_key(self, org_id: str | None = None) -> str:
        """Export a signed public registration for Settings → Customer keys."""
        # The Node client treats omitted org_id as a request to look it up.
        return self._call("publicKey", org_id)

    def init(self, seed: str) -> str:
        """Register a seed's public half and load the seed in this client."""
        return self._call("init", seed)

    def current(self) -> dict[str, Any]:
        return self._call("current")

    def pending(self) -> dict[str, Any] | None:
        return self._call("pending")

    def rotate(
        self, new_seed: str, *, options: JobOptions | None = None, roll_data_keys: bool = False,
    ) -> dict[str, Any]:
        """Re-wrap saved connections. Retry with the same backed-up seed if interrupted."""
        payload = options._payload() if options is not None else {}
        payload["rollDataKeys"] = roll_data_keys
        return self._job("rotate", new_seed, payload, options=options)

    def upgrade_to_post_quantum(self, *, options: JobOptions | None = None) -> dict[str, Any]:
        """Re-wrap saved connections to the post-quantum suite using the existing seed."""
        return self._job(
            "upgradeToPostQuantum", options._payload() if options is not None else {}, options=options,
        )


class Banks(_Resources):
    def list(self) -> list[dict[str, Any]]:
        """List available banks and the login fields to collect."""
        return self._call("list")


class Profiles(_Resources):
    def list(self) -> list[dict[str, Any]]:
        return self._call("list")

    def delete(self, profile_id: str) -> None:
        self._call("delete", profile_id)

    def create(
        self, *, bank: str, fields: Mapping[str, str], nickname: str | None = None,
        options: JobOptions | None = None,
    ) -> Profile:
        """Link a profile with the registered key and decrypt its first result."""
        payload = _present(bank=bank, fields=dict(fields), nickname=nickname)
        if options is not None:
            payload.update(options._payload())
        return self._job("create", payload, options=options)

    def sync_once(
        self, *, bank: str, fields: Mapping[str, str], options: JobOptions | None = None,
    ) -> Any:
        """Fetch once with an ephemeral key. No saved login or customer seed is needed."""
        payload = {"bank": bank, "fields": dict(fields)}
        if options is not None:
            payload.update(options._payload())
        return self._job("syncOnce", payload, options=options)

    def sync(self, profile_id: str, *, options: JobOptions | None = None) -> Any:
        """Authorise and decrypt a fetch with the saved connection's customer key."""
        return self._job("sync", profile_id, options._payload() if options is not None else {}, options=options)

    def verify(self, profile_id: str, *, options: JobOptions | None = None) -> Any:
        """Sign in with a saved connection to verify the login."""
        return self._job("verify", profile_id, options._payload() if options is not None else {}, options=options)


class HostedRequests(_Resources):
    def create(
        self, *, reference: str, bank_id: str | None = None, customer_key_id: str | None = None,
        date_from: str | None = None, date_to: str | None = None, expires_at: str | None = None,
        redirect_url: str | None = None, webhook_url: str | None = None,
    ) -> dict[str, Any]:
        """Create a hosted request and return its URL and metadata.

        The URL ends in ``#protocol=v2&kid=ck_...``: the customer key the hosted page
        will lock the login to. Send it unchanged. Pass ``customer_key_id`` for the
        strongest binding.
        """
        return self._call("create", _present(
            reference=reference, bankId=bank_id, customerKeyId=customer_key_id,
            dateFrom=date_from, dateTo=date_to, expiresAt=expires_at,
            redirectUrl=redirect_url, webhookUrl=webhook_url,
        ))

    def get(self, request_id: str) -> dict[str, Any]:
        return self._call("get", request_id)

    def result(self, request_id: str) -> dict[str, Any]:
        """Collect and decrypt a completed request's result with its original key."""
        return self._call("result", request_id)

    def revoke(self, request_id: str) -> None:
        self._call("revoke", request_id)


class BanklinkV2:
    """Synchronous v2 client. Use a context manager to close its local runtime.

    Timeouts are in seconds. Use one client per concurrent operation.
    """

    def __init__(
        self, api_key: str, *, key: str | None = None,
        base_url: str = "https://api.banklink.co.za/v2", post_quantum: bool = True,
        timeout: float = 240, request_timeout: float = 10, poll_interval: float = 0.25,
        hosted_origin: str | None = None,
    ) -> None:
        # hosted_origin: the hosted page's origin (default https://link.banklink.co.za); hosted
        # request URLs on any other origin are refused. Change it only for a local stack.
        self._bridge = Bridge(_present(
            apiKey=api_key, key=key, baseUrl=base_url, postQuantum=post_quantum, hostedOrigin=hosted_origin,
            timeoutMs=_milliseconds(timeout), requestTimeoutMs=_milliseconds(request_timeout),
            pollIntervalMs=_milliseconds(poll_interval),
        ))
        self.keys = CustomerKeys(self._bridge, "keys")
        self.banks = Banks(self._bridge, "banks")
        self.profiles = Profiles(self._bridge, "profiles")
        self.link_requests = HostedRequests(self._bridge, "linkRequests")
        self.access_requests = HostedRequests(self._bridge, "accessRequests")

    def __enter__(self) -> BanklinkV2:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._bridge.close()
