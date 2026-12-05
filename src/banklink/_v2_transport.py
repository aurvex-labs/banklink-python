"""Private local transport for the bundled v2 ceremony runtime."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from threading import Lock
from typing import Any, Callable

from .errors import CeremonyError, v2_error

_BRIDGE = Path(__file__).with_name("_v2_bridge.cjs")


class Bridge:
    def __init__(self, options: dict[str, Any]) -> None:
        self._options = options
        self._process: subprocess.Popen[str] | None = None
        self._closed = False
        self._lock = Lock()

    def _start(self) -> subprocess.Popen[str]:
        node = shutil.which("node")
        if node is None:
            raise CeremonyError("node_required")
        try:
            version = subprocess.check_output(
                [node, "--version"], text=True, stderr=subprocess.DEVNULL, timeout=5,
            )
            major = int(version.strip().split(".")[0].removeprefix("v"))
        except (OSError, ValueError, subprocess.SubprocessError):
            raise CeremonyError("node_required") from None
        if major < 22:
            raise CeremonyError("node_required")
        if not _BRIDGE.is_file():
            raise CeremonyError("bridge_missing")
        try:
            return subprocess.Popen(
                [node, str(_BRIDGE)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                encoding="utf-8",
                start_new_session=True,
            )
        except OSError:
            raise CeremonyError("node_required") from None

    def call(
        self,
        operation: str,
        *args: Any,
        job: bool = False,
        on_status: Callable[[dict[str, Any]], bool | None] | None = None,
        on_otp: Callable[[], str] | None = None,
    ) -> Any:
        if not self._lock.acquire(blocking=False):
            raise CeremonyError("client_busy")
        try:
            if self._closed:
                raise CeremonyError("client_closed")
            message: dict[str, Any] = {"operation": operation, "args": args}
            if job:
                message["callbacks"] = {"status": on_status is not None, "otp": on_otp is not None}
            if self._process is None:
                self._process = self._start()
                message["options"] = self._options
            try:
                self._send(message)
                callback_error = None
                while True:
                    event = self._read()
                    kind = event["type"]
                    if kind in ("result", "error"):
                        break
                    if kind == "status" and on_status is not None:
                        status = event["event"]
                        try:
                            retry = on_status(status) is True
                        except Exception:
                            continue  # A display failure must not interrupt result collection.
                        if retry and status["stage"] == "qr_expired":
                            self._send({"type": "retry"})
                    elif kind == "otp" and on_otp is not None:
                        try:
                            otp = on_otp()
                            if not isinstance(otp, str):
                                raise TypeError("on_otp must return a string")
                        except Exception as exc:
                            callback_error = exc
                            self._send({"type": "abort"})
                        else:
                            self._send({"type": "otp", "value": otp})
            except BaseException:
                # EOF asks the runtime to cancel its job and clean up the server session.
                self._shutdown()
                raise

            if callback_error is not None:
                raise callback_error
            if kind == "error":
                raise v2_error(event)
            return event["value"]
        finally:
            self._lock.release()

    def _send(self, message: dict[str, Any]) -> None:
        assert self._process is not None and self._process.stdin is not None
        try:
            self._process.stdin.write(json.dumps(message, allow_nan=False) + "\n")
            self._process.stdin.flush()
        except OSError:
            raise CeremonyError("bridge_disconnected") from None

    def _read(self) -> dict[str, Any]:
        assert self._process is not None and self._process.stdout is not None
        try:
            event = json.loads(self._process.stdout.readline())
        except (OSError, ValueError):
            raise CeremonyError("bridge_disconnected") from None
        if not isinstance(event, dict) or event.get("type") not in {"status", "otp", "error", "result"}:
            raise CeremonyError("bridge_disconnected")
        return event

    def _shutdown(self) -> None:
        self._closed = True
        self._options.clear()
        process, self._process = self._process, None
        if process is None:
            return
        assert process.stdin is not None and process.stdout is not None
        try:
            process.stdin.close()
        except OSError:
            pass
        process.stdout.close()
        try:
            process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def close(self) -> None:
        if not self._lock.acquire(blocking=False):
            raise CeremonyError("client_busy")
        try:
            self._shutdown()
        finally:
            self._lock.release()
