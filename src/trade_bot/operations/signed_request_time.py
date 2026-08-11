from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from trade_bot.core.config import BINANCE_SPOT_TESTNET_BASE_URL

SIGNED_REQUEST_SERVER_TIME_ENDPOINT_PATH = "/api/v3/time"
SIGNED_REQUEST_SYNC_TIMEOUT_CAP_SECONDS = 1.0

ServerTimeTransport = Callable[[str, float], Awaitable[httpx.Response]]
ClockMs = Callable[[], int]


class SignedRequestTimeSyncError(ValueError):
    """Raised when a signed-request timestamp cannot be synchronized safely."""

    def __init__(
        self,
        message: str,
        *,
        sync_failure_kind: str,
        http_status_code: int | None = None,
    ) -> None:
        self.sync_failure_kind = sync_failure_kind
        self.http_status_code = http_status_code
        super().__init__(message)

    def audit_metadata(self) -> dict[str, object]:
        metadata: dict[str, object] = {
            "signing_failure_kind": "server_time_sync",
            "sync_failure_kind": self.sync_failure_kind,
        }
        if self.http_status_code is not None:
            metadata["sync_http_status_code"] = self.http_status_code
        return metadata


@dataclass(frozen=True)
class SignedRequestTimestamp:
    timestamp_ms: str
    server_time_offset_ms: int


async def _default_server_time_transport(url: str, timeout_seconds: float) -> httpx.Response:
    async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
        return await client.get(url)


def _utc_now_ms() -> int:
    return int(datetime.now(UTC).timestamp() * 1000)


async def resolve_signed_request_timestamp(
    *,
    timeout_seconds: float,
    known_offset_ms: int | None = None,
    transport: ServerTimeTransport | None = None,
    clock_ms: ClockMs = _utc_now_ms,
) -> SignedRequestTimestamp:
    if known_offset_ms is not None:
        return SignedRequestTimestamp(
            timestamp_ms=str(clock_ms() + known_offset_ms),
            server_time_offset_ms=known_offset_ms,
        )

    effective_timeout_seconds = min(timeout_seconds, SIGNED_REQUEST_SYNC_TIMEOUT_CAP_SECONDS)
    endpoint_url = BINANCE_SPOT_TESTNET_BASE_URL + SIGNED_REQUEST_SERVER_TIME_ENDPOINT_PATH
    selected_transport = transport or _default_server_time_transport
    started_ms = clock_ms()
    try:
        response = await selected_transport(endpoint_url, effective_timeout_seconds)
    except httpx.TimeoutException as exc:
        raise SignedRequestTimeSyncError(
            "Signed request server-time synchronization timed out and failed closed",
            sync_failure_kind="timeout",
        ) from exc
    except httpx.HTTPError as exc:
        raise SignedRequestTimeSyncError(
            "Signed request server-time synchronization failed with a network error",
            sync_failure_kind="network_error",
        ) from exc
    completed_ms = clock_ms()

    if response.status_code // 100 != 2:
        raise SignedRequestTimeSyncError(
            "Signed request server-time synchronization returned a non-success HTTP status",
            sync_failure_kind="http_error",
            http_status_code=response.status_code,
        )

    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise SignedRequestTimeSyncError(
            "Signed request server-time synchronization returned an invalid payload",
            sync_failure_kind="invalid_json",
        ) from exc

    server_time = payload.get("serverTime") if isinstance(payload, dict) else None
    if not isinstance(server_time, int) or server_time <= 0:
        raise SignedRequestTimeSyncError(
            "Signed request server-time synchronization returned an invalid serverTime value",
            sync_failure_kind="invalid_server_time",
        )

    midpoint_ms = started_ms + ((completed_ms - started_ms) // 2)
    offset_ms = server_time - midpoint_ms
    return SignedRequestTimestamp(
        timestamp_ms=str(clock_ms() + offset_ms),
        server_time_offset_ms=offset_ms,
    )
