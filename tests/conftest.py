from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

import httpx
import pytest

from trade_bot.operations import signed_request_time

FAKE_SERVER_TIME_EPOCH_MS = 1760000000000
FAKE_KLINES_BASE_OPEN_MS = 1760000000000
FAKE_KLINES_INTERVAL_SECONDS = 3600

# TFS-09 regression baseline: the legacy pairing the codebase shipped with.
# Mode-specific tests (5m/4h/1d) keep their own literals; baseline tests
# reference these constants so a future default-mode change is a one-point edit.
BASELINE_SETUP_TIMEFRAME = "1h"
BASELINE_CONTEXT_TIMEFRAME = "4h"


@pytest.fixture
def baseline_timeframe_pair() -> tuple[str, str]:
    return (BASELINE_SETUP_TIMEFRAME, BASELINE_CONTEXT_TIMEFRAME)


@pytest.fixture(autouse=True)
def stub_signed_request_server_time(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_server_time_transport(url: str, timeout_seconds: float) -> httpx.Response:
        del timeout_seconds
        assert url.endswith(signed_request_time.SIGNED_REQUEST_SERVER_TIME_ENDPOINT_PATH)
        return httpx.Response(200, json={"serverTime": FAKE_SERVER_TIME_EPOCH_MS})

    monkeypatch.setattr(
        signed_request_time,
        "_default_server_time_transport",
        fake_server_time_transport,
    )


def make_klines_payload(
    *,
    count: int = 300,
    forming: bool = False,
    interval_seconds: int = FAKE_KLINES_INTERVAL_SECONDS,
    base_open_ms: int = FAKE_KLINES_BASE_OPEN_MS,
) -> list[list[object]]:
    """Return synthetic Binance klines rows, oldest->newest, closed unless forming=True.

    Rows follow the Binance kline array shape (openTime, open, high, low, close,
    volume, closeTime, ...). Prices drift upward so indicator engines produce
    non-trivial values. A forming candle (closeTime in the future) is appended
    when requested.
    """
    rows: list[list[object]] = []
    base_price = 100000.0
    for index in range(count):
        open_time = base_open_ms + (index * interval_seconds * 1000)
        close_time = open_time + (interval_seconds * 1000) - 1
        drift = 1.0005**index
        rows.append(
            [
                open_time,
                f"{base_price * drift:.2f}",
                f"{base_price * drift * 1.001:.2f}",
                f"{base_price * drift * 0.999:.2f}",
                f"{base_price * drift * 1.0001:.2f}",
                "12.50000000",
                close_time,
                "0",
                "300",
                "0",
                "0",
                "0",
            ]
        )
    if forming:
        forming_open_ms = int(rows[-1][6]) + 1
        rows.append(
            [
                forming_open_ms,
                "100100.00",
                "100200.00",
                "100000.00",
                "100150.00",
                "12.50000000",
                forming_open_ms + (interval_seconds * 1000),
                "0",
                "300",
                "0",
                "0",
                "0",
            ]
        )
    return rows


class FakeKlinesTransport:
    """Offline-safe fake for the market-data klines transport."""

    def __init__(
        self,
        *,
        count: int = 300,
        forming: bool = False,
        interval_seconds: int = FAKE_KLINES_INTERVAL_SECONDS,
        status_code: int = 200,
        payload: object | None = None,
    ) -> None:
        self.payload = (
            payload
            if payload is not None
            else make_klines_payload(
                count=count, forming=forming, interval_seconds=interval_seconds
            )
        )
        self.status_code = status_code
        self.calls: list[tuple[str, float]] = []

    async def __call__(self, url: str, timeout_seconds: float) -> httpx.Response:
        self.calls.append((url, timeout_seconds))
        return httpx.Response(self.status_code, json=self.payload)


@pytest.fixture
def fake_klines_transport() -> FakeKlinesTransport:
    return FakeKlinesTransport()


class FakeOrderTransport:
    """Offline-safe fake for order placement transports (autopilot slices)."""

    def __init__(
        self,
        *,
        status_code: int = 200,
        payload: dict[str, object] | None = None,
    ) -> None:
        self.status_code = status_code
        self.payload = payload or {
            "symbol": "BTCUSDT",
            "orderId": 456789,
            "clientOrderId": "autopilot-fake-order",
            "side": "BUY",
            "type": "LIMIT",
            "timeInForce": "GTC",
            "price": "100000.00",
            "origQty": "0.01000000",
            "status": "FILLED",
            "transactTime": FAKE_SERVER_TIME_EPOCH_MS,
        }
        self.calls: list[tuple[str, Mapping[str, str], float]] = []

    async def __call__(
        self, url: str, params: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        self.calls.append((url, params, timeout_seconds))
        return httpx.Response(self.status_code, json=self.payload)


@pytest.fixture
def fake_order_transport() -> FakeOrderTransport:
    return FakeOrderTransport()


class FakeAccountTransport:
    """Offline-safe fake for account snapshot transports (autopilot slices)."""

    def __init__(
        self,
        *,
        status_code: int = 200,
        payload: dict[str, object] | None = None,
    ) -> None:
        self.status_code = status_code
        self.payload = payload or {
            "accountType": "SPOT",
            "permissions": ["SPOT"],
            "balances": [
                {"asset": "BTC", "free": "0.12500000", "locked": "0.00000000"},
                {"asset": "USDT", "free": "2500.00000000", "locked": "0.00000000"},
            ],
            "updateTime": FAKE_SERVER_TIME_EPOCH_MS,
        }
        self.calls: list[tuple[str, Mapping[str, str], float]] = []

    async def __call__(
        self, url: str, params: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        self.calls.append((url, params, timeout_seconds))
        return httpx.Response(self.status_code, json=self.payload)


@pytest.fixture
def fake_account_transport() -> FakeAccountTransport:
    return FakeAccountTransport()


class AdvancingKlinesTransport:
    """Offline-safe fake that returns a NEW closed candle on every call.

    Each call anchors the synthetic klines window to the real clock and advances
    the window by one candle interval, so every autopilot loop cycle observes a
    fresh closed 1h candle (AP-2 never skips).
    """

    def __init__(self, *, count: int = 300) -> None:
        self.count = count
        self.calls: list[str] = []

    async def __call__(self, url: str, timeout_seconds: float) -> httpx.Response:
        del timeout_seconds
        self.calls.append(url)
        call_index = len(self.calls)
        anchor_ms = int(time.time() * 1000)
        base_open_ms = anchor_ms - (
            (self.count + 4) * FAKE_KLINES_INTERVAL_SECONDS * 1000
        )
        base_open_ms += call_index * FAKE_KLINES_INTERVAL_SECONDS * 1000
        return httpx.Response(
            200,
            json=make_klines_payload(count=self.count, base_open_ms=base_open_ms),
        )


@pytest.fixture
def advancing_klines_transport() -> AdvancingKlinesTransport:
    return AdvancingKlinesTransport()


class FakeOrderStatusTransport:
    """Offline-safe fake for autopilot order status fetches (reconciliation)."""

    def __init__(
        self,
        *,
        status: str = "FILLED",
        status_code: int = 200,
    ) -> None:
        self.status = status
        self.status_code = status_code
        self.calls: list[tuple[str, Mapping[str, str], float]] = []

    async def __call__(
        self, url: str, params: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        self.calls.append((url, params, timeout_seconds))
        return httpx.Response(
            self.status_code,
            json={
                "symbol": "BTCUSDT",
                "orderId": 456789,
                "status": self.status,
                "price": "100000.00",
                "origQty": "0.00025000",
            },
        )


@pytest.fixture
def fake_order_status_transport() -> FakeOrderStatusTransport:
    return FakeOrderStatusTransport()


@pytest.fixture
def klines_fetch_now() -> Any:
    """Return a deterministic UTC boundary after the last closed fake candle."""
    from datetime import UTC, datetime

    def resolve(*, count: int, forming: bool) -> datetime:
        last_open_ms = FAKE_KLINES_BASE_OPEN_MS + (
            (count - 1) * FAKE_KLINES_INTERVAL_SECONDS * 1000
        )
        boundary_ms = last_open_ms + (FAKE_KLINES_INTERVAL_SECONDS * 1000) + (1 if forming else 0)
        return datetime.fromtimestamp(boundary_ms / 1000, tz=UTC)

    return resolve
