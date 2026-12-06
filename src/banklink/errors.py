from __future__ import annotations


class BanklinkError(Exception):
    """Base exception for all Banklink API errors."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(status={self.status}, code={self.code!r}, message={self.message!r})"


class AuthenticationError(BanklinkError):
    """Raised when the API key is missing or invalid (HTTP 401)."""


class InsufficientCreditsError(BanklinkError):
    """Raised when the account has insufficient credits (HTTP 402)."""


class NotFoundError(BanklinkError):
    """Raised when the requested resource does not exist (HTTP 404)."""


class RateLimitError(BanklinkError):
    """Raised when the rate limit has been exceeded (HTTP 429)."""


class OrgNotVerifiedError(BanklinkError):
    """Raised when the organisation must verify its link profile before creating
    live link or access requests (HTTP 403, code ``org_not_verified``)."""


class WebhookSignatureError(BanklinkError):
    """Raised when a webhook's Banklink-Signature header doesn't match its body."""

    def __init__(self, message: str = "Webhook signature verification failed.") -> None:
        super().__init__(400, "webhook_signature_invalid", message)


class CeremonyError(BanklinkError):
    """Banklink v2 error with a stable code and, for rate limits, a retry delay."""

    def __init__(self, code: str, status: int = 0, retry_after: float | None = None) -> None:
        messages = {
            "node_required": "Banklink v2 requires Node.js 22 or later on PATH.",
            "bridge_missing": "The Banklink v2 runtime is missing. Install the published wheel or build it from source.",
            "bridge_disconnected": "The local Banklink v2 runtime disconnected.",
            "client_busy": "This client is already running an operation.",
            "client_closed": "This client is closed.",
        }
        super().__init__(status, code, messages.get(code, code))
        self.retry_after = retry_after


class KeyRequiredError(CeremonyError):
    """A saved operation needs a registered customer seed."""


class KeyMismatchError(CeremonyError):
    """The seed does not match the registered customer key."""


class TicketInvalidError(CeremonyError):
    """A job's worker proof, ticket or sealed result could not be verified."""


class OtpRequiredError(CeremonyError):
    """The job needed a one-time PIN and no callback was supplied."""


class BankLoginFailedError(CeremonyError):
    """The bank refused the sign-in."""


class OnlineBankingDisabledError(BankLoginFailedError):
    """Online Banking must be enabled for this Capitec profile."""


class ApprovalNotGivenError(CeremonyError):
    """The account holder did not approve the sign-in in time."""


class JobExpiredError(CeremonyError):
    """The bank job ran past its signed expiry."""


class SandboxLoginOnlyError(CeremonyError):
    """A test key was given a login that isn't a sandbox test username. Nothing was sent."""


class HostedUrlInvalidError(CeremonyError):
    """The API returned a hosted link this client won't hand out (wrong origin, token kind or
    mode for this API key). A link just created is revoked."""


def v2_error(event: dict) -> CeremonyError:
    code = event["code"]
    error_type = {
        "key_required": KeyRequiredError,
        "kid_mismatch": KeyMismatchError,
        "ticket_invalid": TicketInvalidError,
        "otp_required": OtpRequiredError,
        "bank_login_failed": BankLoginFailedError,
        "online_banking_disabled": OnlineBankingDisabledError,
        "approval_not_given": ApprovalNotGivenError,
        "job_expired": JobExpiredError,
        "sandbox_login_only": SandboxLoginOnlyError,
        "hosted_url_invalid": HostedUrlInvalidError,
    }.get(code, CeremonyError)
    delay = event.get("retryAfterMs")
    return error_type(code, event["status"], retry_after=None if delay is None else delay / 1000)
