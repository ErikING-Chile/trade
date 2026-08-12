from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import FakeKlinesTransport, make_klines_payload
from pydantic import ValidationError

from trade_bot.core.config import BINANCE_SPOT_TESTNET_BASE_URL, Settings
from trade_bot.operations.market_data_runtime import (
    LocalMarketDataAuditRepository,
    MarketDataAttemptStatus,
    MarketDataFetchResult,
    MarketDataRuntimeError,
    fetch_klines,
)

KLINES_ENDPOINT_PATH = "/api/v3/klines"
FAKE_KLINES_BASE_OPEN_MS = 1760000000000
FAKE_KLINES_INTERVAL_SECONDS = 3600


def _settings(**market_data_runtime: object) -> Settings:
    runtime: dict[str, object] = {
        "enabled": True,
        "timeout_seconds": 1.0,
        "minimum_interval_seconds": 300.0,
    }
    runtime.update(market_data_runtime)
    return Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        # Regression baseline: 1h setup / 4h context (TFS-09).
        trading={"setup_timeframe": "1h"},
        market_data_runtime=runtime,
    )


def _now_at(count: int, forming: bool) -> datetime:
    last_open_ms = FAKE_KLINES_BASE_OPEN_MS + ((count - 1) * FAKE_KLINES_INTERVAL_SECONDS * 1000)
    boundary_ms = last_open_ms + (FAKE_KLINES_INTERVAL_SECONDS * 1000) + (1 if forming else 0)
    return datetime.fromtimestamp(boundary_ms / 1000, tz=UTC)


async def test_fetch_klines_happy_path_returns_300_closed_klines_from_testnet(
    tmp_path: Path,
    fake_klines_transport: FakeKlinesTransport,
) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings()

    result: MarketDataFetchResult = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_4h",
        transport=fake_klines_transport,
        now=_now_at(300, forming=False),
    )

    assert result.status is MarketDataAttemptStatus.SUCCEEDED
    assert len(result.klines) >= 250
    assert len(result.klines) == 300
    opened_times = [kline.opened_at for kline in result.klines]
    assert opened_times == sorted(opened_times)
    assert result.interval == "4h"
    assert result.symbol == "BTCUSDT"
    assert fake_klines_transport.calls[0][0].startswith(
        BINANCE_SPOT_TESTNET_BASE_URL + KLINES_ENDPOINT_PATH
    )
    assert "symbol=BTCUSDT" in fake_klines_transport.calls[0][0]
    assert "interval=4h" in fake_klines_transport.calls[0][0]
    assert "limit=300" in fake_klines_transport.calls[0][0]
    assert fake_klines_transport.calls[0][1] == 1.0
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.SUCCEEDED
    assert latest.endpoint_path == KLINES_ENDPOINT_PATH
    assert latest.kline_count == 300


async def test_fetch_klines_1h_uses_one_hour_interval(tmp_path: Path) -> None:
    transport = FakeKlinesTransport()
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings()

    result = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_1h",
        transport=transport,
        now=_now_at(300, forming=False),
    )

    assert result.status is MarketDataAttemptStatus.SUCCEEDED
    assert result.interval == "1h"
    assert "interval=1h" in transport.calls[0][0]


# --- Timeframe selector: TFS-03 (T5/T6, D4/D8) ---


def _five_minute_settings() -> Settings:
    return Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        trading={"setup_timeframe": "5m"},
        market_data_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 1.0,
        },
    )


async def test_5m_mode_exposes_context_and_setup_kline_operations(
    tmp_path: Path,
    klines_fetch_now,
) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _five_minute_settings()
    assert settings.market_data_runtime.available_operations == (
        "klines_5m",
        "klines_1h",
    )

    context = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_1h",
        transport=FakeKlinesTransport(),
        now=klines_fetch_now(count=300, forming=False),
    )
    # Local rate limiter keys off the real clock; wait out the 1s window.
    time.sleep(1.1)
    setup = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_5m",
        transport=FakeKlinesTransport(
            payload=make_klines_payload(interval_seconds=300)
        ),
        # Past the local rate-limit window (300s) relative to the context fetch.
        now=klines_fetch_now(count=300, forming=False) + timedelta(seconds=301),
    )

    assert context.interval == "1h"
    assert setup.interval == "5m"
    assert setup.status is MarketDataAttemptStatus.SUCCEEDED


async def test_out_of_mode_kline_operation_is_blocked_in_1h_setup_mode(
    tmp_path: Path,
) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings()  # 1h setup -> allowlist (klines_1h, klines_4h)

    with pytest.raises(MarketDataRuntimeError) as exc_info:
        await fetch_klines(
            settings,
            audits=audits,
            operation="klines_5m",
            transport=FakeKlinesTransport(),
            now=_now_at(300, forming=False),
        )

    assert exc_info.value.status_code == 403
    assert "not in the approved Phase 43 allowlist" in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.BLOCKED


async def test_1d_context_fetch_uses_1d_interval_in_4h_mode(
    tmp_path: Path,
) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        trading={"setup_timeframe": "4h"},
        market_data_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 1.0,
        },
    )

    result = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_1d",
        transport=FakeKlinesTransport(
            payload=make_klines_payload(interval_seconds=86400)
        ),
        # Boundary after the last closed daily candle (base + 300 * 86400s).
        now=datetime.fromtimestamp(
            (1760000000000 + 300 * 86400 * 1000) / 1000, tz=UTC
        ),
    )

    assert result.status is MarketDataAttemptStatus.SUCCEEDED
    assert result.interval == "1d"


async def test_1d_context_empty_payload_degrades_without_crash_in_4h_mode(
    tmp_path: Path,
) -> None:
    """REL-001: the 1d context op has no minimum floor (TFS-02); an empty
    transport payload must not crash the SUCCEEDED audit path with an
    IndexError — it degrades to an empty closed-candle window instead."""
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        trading={"setup_timeframe": "4h"},
        market_data_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 1.0,
        },
    )

    result = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_1d",
        transport=FakeKlinesTransport(payload=[]),
        now=datetime.fromtimestamp(FAKE_KLINES_BASE_OPEN_MS / 1000, tz=UTC),
    )

    assert result.status is MarketDataAttemptStatus.SUCCEEDED
    assert result.klines == ()
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.SUCCEEDED
    assert latest.kline_count == 0
    assert latest.response_metadata is None


async def test_1d_context_forming_only_payload_degrades_without_crash_in_4h_mode(
    tmp_path: Path,
) -> None:
    """REL-001: a 1d context payload whose only candles are still forming is a
    zero-closed-candle window when the floor is None; the SUCCEEDED audit path
    must not index into the empty list."""
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        trading={"setup_timeframe": "4h"},
        market_data_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 1.0,
        },
    )
    transport = FakeKlinesTransport(
        payload=make_klines_payload(count=1, forming=True, interval_seconds=86400)
    )
    # now sits before every close_time, so both rows are dropped as forming.
    now = datetime.fromtimestamp(FAKE_KLINES_BASE_OPEN_MS / 1000, tz=UTC)

    result = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_1d",
        transport=transport,
        now=now,
    )

    assert len(transport.payload) == 2
    assert result.status is MarketDataAttemptStatus.SUCCEEDED
    assert result.klines == ()
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.SUCCEEDED
    assert latest.kline_count == 0
    assert latest.response_metadata is None


async def test_fetch_klines_fails_closed_when_runtime_disabled(
    tmp_path: Path,
    fake_klines_transport: FakeKlinesTransport,
) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = Settings(execution_mode="testnet")

    with pytest.raises(MarketDataRuntimeError) as exc_info:
        await fetch_klines(
            settings,
            audits=audits,
            operation="klines_4h",
            transport=fake_klines_transport,
            now=_now_at(300, forming=False),
        )

    assert exc_info.value.status_code == 403
    assert "runtime enablement is disabled" in str(exc_info.value)
    assert fake_klines_transport.calls == []
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.BLOCKED
    assert latest.market_data_runtime_enabled is False


async def test_fetch_klines_requires_testnet_execution_mode(tmp_path: Path) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = Settings(
        execution_mode="paper",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        trading={"setup_timeframe": "1h"},
        market_data_runtime={"enabled": True},
    )

    with pytest.raises(MarketDataRuntimeError) as exc_info:
        await fetch_klines(
            settings,
            audits=audits,
            operation="klines_4h",
            transport=FakeKlinesTransport(),
            now=_now_at(300, forming=False),
        )

    assert exc_info.value.status_code == 403
    assert "EXECUTION_MODE=testnet" in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.BLOCKED


async def test_fetch_klines_context_floor_is_sixty_closed_klines_in_1h_mode(
    tmp_path: Path,
) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings()  # 1h setup -> context (klines_4h) floor 60 (TFS-03/D8)

    result = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_4h",
        transport=FakeKlinesTransport(count=200),
        now=_now_at(200, forming=False),
    )

    assert result.status is MarketDataAttemptStatus.SUCCEEDED
    assert len(result.klines) == 200


async def test_fetch_klines_rejects_fewer_than_250_closed_setup_klines(
    tmp_path: Path,
) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings()

    with pytest.raises(MarketDataRuntimeError) as exc_info:
        await fetch_klines(
            settings,
            audits=audits,
            operation="klines_1h",  # setup op: 250-candle warmup floor (TFS-03/D8)
            transport=FakeKlinesTransport(count=200),
            now=_now_at(200, forming=False),
        )

    assert exc_info.value.status_code == 502
    assert "insufficient" in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.MAPPING_ERROR
    assert latest.kline_count == 200


async def test_fetch_klines_excludes_the_forming_candle(tmp_path: Path) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings()
    transport = FakeKlinesTransport(count=300, forming=True)
    now = _now_at(300, forming=True)

    result = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_4h",
        transport=transport,
        now=now,
    )

    assert len(transport.payload) == 301
    assert len(result.klines) == 300
    for kline in result.klines:
        assert kline.close_time <= now
    forming_open_ms = int(transport.payload[-1][0])
    assert all(kline.opened_at.timestamp() * 1000 != forming_open_ms for kline in result.klines)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.SUCCEEDED
    assert latest.kline_count == 300


async def test_fetch_klines_keeps_every_closed_candle_and_orders_oldest_first(
    tmp_path: Path,
) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings()
    payload = make_klines_payload(count=300)
    payload.reverse()
    transport = FakeKlinesTransport(payload=payload)

    result = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_4h",
        transport=transport,
        now=_now_at(300, forming=False),
    )

    assert len(result.klines) == 300
    opened_times = [kline.opened_at for kline in result.klines]
    assert opened_times == sorted(opened_times)
    assert result.klines[0].opened_at.timestamp() * 1000 == int(payload[-1][0])
    assert result.klines[-1].opened_at.timestamp() * 1000 == int(payload[0][0])


async def test_fetch_klines_rate_limit_guard_blocks_second_attempt_within_interval(
    tmp_path: Path,
) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings(minimum_interval_seconds=300.0)
    transport = FakeKlinesTransport()
    now = _now_at(300, forming=False)

    first = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_4h",
        transport=transport,
        now=now,
    )

    assert first.status is MarketDataAttemptStatus.SUCCEEDED
    assert len(transport.calls) == 1

    with pytest.raises(MarketDataRuntimeError) as exc_info:
        await fetch_klines(
            settings,
            audits=audits,
            operation="klines_4h",
            transport=transport,
            now=now + timedelta(seconds=1),
        )

    assert exc_info.value.status_code == 429
    assert len(transport.calls) == 1
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.RATE_LIMITED
    assert latest.minimum_interval_seconds == 300.0


async def test_fetch_klines_allows_next_attempt_after_minimum_interval(tmp_path: Path) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings(minimum_interval_seconds=1.0)
    transport = FakeKlinesTransport()
    now = _now_at(300, forming=False)

    first = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_4h",
        transport=transport,
        now=now,
    )
    assert first.status is MarketDataAttemptStatus.SUCCEEDED

    time.sleep(1.1)

    second = await fetch_klines(
        settings,
        audits=audits,
        operation="klines_4h",
        transport=transport,
        now=now + timedelta(hours=1),
    )

    assert second.status is MarketDataAttemptStatus.SUCCEEDED
    assert len(transport.calls) == 2


async def test_fetch_klines_network_error_is_audited_and_fails_closed(tmp_path: Path) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings()

    async def network_error_transport(url: str, timeout_seconds: float) -> httpx.Response:
        del timeout_seconds
        raise httpx.ConnectError("simulated network error", request=httpx.Request("GET", url))

    with pytest.raises(MarketDataRuntimeError) as exc_info:
        await fetch_klines(
            settings,
            audits=audits,
            operation="klines_4h",
            transport=network_error_transport,
            now=_now_at(300, forming=False),
        )

    assert exc_info.value.status_code == 502
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.NETWORK_ERROR
    assert latest.kline_count is None


async def test_fetch_klines_timeout_is_audited_and_fails_closed(tmp_path: Path) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings()

    async def timeout_transport(url: str, timeout_seconds: float) -> httpx.Response:
        del timeout_seconds
        raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("GET", url))

    with pytest.raises(MarketDataRuntimeError) as exc_info:
        await fetch_klines(
            settings,
            audits=audits,
            operation="klines_4h",
            transport=timeout_transport,
            now=_now_at(300, forming=False),
        )

    assert exc_info.value.status_code == 504
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.TIMEOUT


async def test_fetch_klines_http_error_is_audited_and_fails_closed(tmp_path: Path) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings()
    transport = FakeKlinesTransport(status_code=500)

    with pytest.raises(MarketDataRuntimeError) as exc_info:
        await fetch_klines(
            settings,
            audits=audits,
            operation="klines_4h",
            transport=transport,
            now=_now_at(300, forming=False),
        )

    assert exc_info.value.status_code == 502
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.HTTP_ERROR
    assert latest.http_status_code == 500


async def test_fetch_klines_non_list_payload_is_audited_and_fails_closed(tmp_path: Path) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings()
    transport = FakeKlinesTransport(payload={"not": "klines"})

    with pytest.raises(MarketDataRuntimeError) as exc_info:
        await fetch_klines(
            settings,
            audits=audits,
            operation="klines_4h",
            transport=transport,
            now=_now_at(300, forming=False),
        )

    assert exc_info.value.status_code == 502
    assert "non-list" in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.MAPPING_ERROR


async def test_fetch_klines_malformed_row_is_audited_and_fails_closed(tmp_path: Path) -> None:
    audits = LocalMarketDataAuditRepository(tmp_path / "market_data_audit.jsonl")
    settings = _settings()
    payload = make_klines_payload(count=300)
    payload[5] = [
        payload[5][0],
        "not-a-number",
        payload[5][2],
        payload[5][3],
        payload[5][4],
        payload[5][5],
        payload[5][6],
    ]
    transport = FakeKlinesTransport(payload=payload)

    with pytest.raises(MarketDataRuntimeError) as exc_info:
        await fetch_klines(
            settings,
            audits=audits,
            operation="klines_4h",
            transport=transport,
            now=_now_at(300, forming=False),
        )

    assert exc_info.value.status_code == 502
    assert "malformed" in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is MarketDataAttemptStatus.MAPPING_ERROR


def test_market_data_audit_repository_degrades_gracefully_on_corrupt_store(
    tmp_path: Path,
) -> None:
    audit_path = tmp_path / "market_data_audit.jsonl"
    audit_path.write_text("{not-jsonl\n", encoding="utf-8")

    repository = LocalMarketDataAuditRepository(audit_path)
    storage = repository.storage_status()

    assert repository.list_records() == ()
    assert storage is not None
    assert storage["degraded"] is True
    assert storage["recovery_required"] is True
    assert storage["recovery_kind"] == "corrupt_store"
    assert not audit_path.exists()
    assert storage["quarantine_path"] is not None


def test_market_data_audit_repository_appends_jsonl_lines(tmp_path: Path) -> None:
    audit_path = tmp_path / "market_data_audit.jsonl"
    repository = LocalMarketDataAuditRepository(audit_path)

    assert len(repository.list_records()) == 0
    storage = repository.storage_status()
    assert storage is not None
    assert storage["degraded"] is False


def test_market_data_runtime_settings_fix_operations_and_bounds() -> None:
    with pytest.raises(ValidationError):
        Settings(
            execution_mode="testnet",
            market_data_runtime={"available_operations": ("klines_4h",)},
        )
    with pytest.raises(ValidationError):
        Settings(execution_mode="testnet", market_data_runtime={"kline_limit": 100})
    with pytest.raises(ValidationError):
        Settings(execution_mode="testnet", market_data_runtime={"minimum_klines": 10})
    with pytest.raises(ValidationError):
        Settings(execution_mode="testnet", market_data_runtime={"symbol": "ETHUSDT"})

    defaults = Settings(execution_mode="testnet").market_data_runtime
    assert defaults.enabled is False
    # D4: default allowlist is the active-mode pair (5m default -> 5m/1h ops).
    assert defaults.available_operations == ("klines_5m", "klines_1h")
    assert defaults.symbol == "BTCUSDT"
    assert defaults.minimum_klines == 250
    assert defaults.kline_limit == 300
