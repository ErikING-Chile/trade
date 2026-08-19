from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import (
    BASELINE_SETUP_TIMEFRAME,
    FAKE_KLINES_BASE_OPEN_MS,
    FAKE_SERVER_TIME_EPOCH_MS,
    FakeAccountTransport,
    FakeKlinesTransport,
    FakeOrderStatusTransport,
    FakeOrderTransport,
    make_klines_payload,
)
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_operations import _seed_phase_39_repositories

from trade_bot.core.config import BINANCE_SPOT_TESTNET_BASE_URL, Settings
from trade_bot.operations.authenticated_read_only_runtime import (
    LocalAuthenticatedReadOnlyAuditRepository,
)
from trade_bot.operations.autopilot_runtime import (
    AUTOPILOT_ORDER_ALLOWED_OPERATIONS,
    AUTOPILOT_RUNTIME_PHASE,
    AutopilotAttemptStatus,
    AutopilotAuditRecord,
    AutopilotCycleResult,  # noqa: F401  (required public symbol surface)
    AutopilotOpenPosition,
    AutopilotPendingOrder,
    AutopilotRunStatus,
    AutopilotRuntime,
    AutopilotRuntimeError,
    AutopilotState,
    LocalAutopilotAuditRepository,
    LocalAutopilotStateRepository,
    _validate_autopilot_order,
    place_autopilot_order,
    size_autopilot_buy_quantity,
    size_autopilot_sell_quantity,
)
from trade_bot.operations.market_data_runtime import (
    LocalMarketDataAuditRepository,
    MarketDataAttemptStatus,
    MarketDataAuditRecord,
)
from trade_bot.operations.pause import LocalOperationalPauseRepository
from trade_bot.operations.run_records import WorkflowType
from trade_bot.operations.snapshot_builder import LocalSnapshotBuilderAuditRepository
from trade_bot.operations.strategy_signal_runtime import StrategySignalEvaluation

AUTOPILOT_ORDER_ENDPOINT_PATH = "/api/v3/order"
FAKE_KLINES_INTERVAL_SECONDS = 3600
KlinesTransport = Callable[[str, float], Awaitable[httpx.Response]]


def _settings(**autopilot: object) -> Settings:
    runtime: dict[str, object] = {
        "enabled": True,
        "max_consecutive_losses": 3,
        "max_placement_failures": 3,
    }
    runtime.update(autopilot)
    return Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        # Regression baseline: 1h setup / 4h context (TFS-09).
        trading={"setup_timeframe": "1h"},
        market_data_runtime={
            "enabled": True,
            "minimum_interval_seconds": 300.0,
            "timeout_seconds": 1.0,
        },
        authenticated_read_only_runtime={
            "enabled": True,
            "minimum_interval_seconds": 60.0,
            "timeout_seconds": 1.0,
        },
        autopilot=runtime,
    )


def _last_candle_close_time(*, count: int = 300) -> datetime:
    last_open_ms = FAKE_KLINES_BASE_OPEN_MS + ((count - 1) * FAKE_KLINES_INTERVAL_SECONDS * 1000)
    close_ms = last_open_ms + (FAKE_KLINES_INTERVAL_SECONDS * 1000) - 1
    return datetime.fromtimestamp(close_ms / 1000, tz=UTC)


def _now_after_last_candle(*, count: int = 300) -> datetime:
    return _last_candle_close_time(count=count) + timedelta(seconds=1)


def _evaluation(
    *,
    state: str = "preview_ready",
    price: str = "100000.00",
    stop: str = "99000.00000000",
    target: str = "105000.00000000",
) -> StrategySignalEvaluation:
    ready = state == "preview_ready"
    return StrategySignalEvaluation(
        evaluation_id="eval-1",
        state=state,
        summary="test evaluation",
        proposal_created=ready,
        snapshot_source="autopilot-test",
        evaluated_at=datetime.now(UTC),
        snapshot={},
        strategy={},
        risk={},
        explanation={},
        candidate_signal=None if not ready else {"entry": price, "stop": stop, "target": target},
        proposal_payload=None
        if not ready
        else {
            "signal": {"entry": price, "stop": stop, "target": target},
            "preview": {"order": {"price": price, "quantity": "0.00025000"}},
        },
    )


def _evaluate_fn(state: str = "preview_ready", **overrides: Any) -> Any:
    def evaluate(**kwargs: Any) -> StrategySignalEvaluation:
        del kwargs
        return _evaluation(state=state, **overrides)

    return evaluate


def _build_runtime(
    tmp_path: Path,
    *,
    settings: Settings | None = None,
    klines_transport: KlinesTransport | None = None,
    order_transport: FakeOrderTransport | None = None,
    order_status_transport: FakeOrderStatusTransport | None = None,
    account_transport: FakeAccountTransport | None = None,
    evaluate: Any = None,
) -> tuple[AutopilotRuntime, dict[str, Any]]:
    settings = settings or _settings()
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_39_repositories(tmp_path)
    audits = LocalAutopilotAuditRepository(tmp_path / "autopilot_audit.jsonl")
    state_repo = LocalAutopilotStateRepository(tmp_path / "autopilot_state.json")
    klines = klines_transport or FakeKlinesTransport()
    orders = order_transport or FakeOrderTransport()
    status_orders = order_status_transport or FakeOrderStatusTransport()
    account = account_transport or FakeAccountTransport()
    runtime = AutopilotRuntime(
        settings=settings,
        runs=runs,
        pause=pause,
        audits=audits,
        state_repo=state_repo,
        klines_audits_4h=LocalMarketDataAuditRepository(tmp_path / "market_data_4h.jsonl"),
        klines_audits_1h=LocalMarketDataAuditRepository(tmp_path / "market_data_1h.jsonl"),
        snapshot_audits=LocalSnapshotBuilderAuditRepository(tmp_path / "snapshot_builder.jsonl"),
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        account_audits=LocalAuthenticatedReadOnlyAuditRepository(tmp_path / "account_audit.jsonl"),
        klines_transport=klines,
        order_transport=orders,
        order_status_transport=status_orders,
        account_transport=account,
        evaluate=evaluate,
    )
    return runtime, {
        "runs": runs,
        "pause": pause,
        "audits": audits,
        "state_repo": state_repo,
        "klines_transport": klines,
        "order_transport": orders,
        "order_status_transport": status_orders,
        "account_transport": account,
    }


def _started_runtime(
    tmp_path: Path,
    **kwargs: Any,
) -> tuple[AutopilotRuntime, dict[str, Any]]:
    runtime, repos = _build_runtime(tmp_path, **kwargs)
    runtime.start()
    return runtime, repos


def _order_audits(repos: dict[str, Any]) -> list[Any]:
    return [
        record for record in repos["audits"].list_records() if record.operation == "order_place"
    ]


def _sell_order_audits(repos: dict[str, Any]) -> list[Any]:
    return [record for record in repos["audits"].list_records() if record.operation == "order_sell"]


def _klines_with_last_close(close: str = "1000.00") -> FakeKlinesTransport:
    rows = make_klines_payload(count=300)
    rows[-1][2] = "1005.00"  # high
    rows[-1][3] = "995.00"  # low
    rows[-1][4] = close
    return FakeKlinesTransport(payload=rows)


def _account_with_free_btc(free_btc: str) -> FakeAccountTransport:
    return FakeAccountTransport(
        payload={
            "accountType": "SPOT",
            "permissions": ["SPOT"],
            "balances": [
                {"asset": "BTC", "free": free_btc, "locked": "0.00000000"},
                {"asset": "USDT", "free": "0.00000000", "locked": "0.00000000"},
            ],
            "updateTime": FAKE_KLINES_BASE_OPEN_MS,
        }
    )


def _require_order_transport(repos: dict[str, Any]) -> FakeOrderTransport:
    transport = repos["order_transport"]
    assert isinstance(transport, FakeOrderTransport)
    return transport


def _require_storage_status(storage: Mapping[str, object] | None) -> Mapping[str, object]:
    assert storage is not None
    return storage


def _last_klines_close_value(klines_transport: FakeKlinesTransport) -> str:
    payload = klines_transport.payload
    assert isinstance(payload, list)
    assert payload
    last_row = payload[-1]
    assert isinstance(last_row, list)
    close = last_row[4]
    assert isinstance(close, str)
    return close


def _latest_autopilot_audit(audits: LocalAutopilotAuditRepository) -> AutopilotAuditRecord:
    latest = audits.latest_record()
    assert latest is not None
    return latest


def test_require_order_transport_returns_fake_transport() -> None:
    transport = FakeOrderTransport()

    assert _require_order_transport({"order_transport": transport}) is transport


def test_require_storage_status_preserves_mapping() -> None:
    status = {"degraded": True}

    assert _require_storage_status(status) is status


def test_last_klines_close_value_reads_close_string() -> None:
    transport = FakeKlinesTransport(payload=[[0, 0, 0, 0, "123.45", 0, 0, 0, 0, 0, 0, 0]])

    assert _last_klines_close_value(transport) == "123.45"


async def test_start_creates_unique_run_id_and_second_start_is_rejected(tmp_path: Path) -> None:
    runtime, repos = _build_runtime(tmp_path)

    state = runtime.start()

    assert state.status is AutopilotRunStatus.RUNNING
    assert state.run_id
    record = repos["runs"].get_record(state.run_id)
    assert record is not None
    assert record.workflow_type is WorkflowType.AUTOPILOT
    assert record.status.value == "running"
    assert repos["audits"].latest_record() is not None
    assert repos["audits"].latest_record().status is AutopilotAttemptStatus.STARTED

    with pytest.raises(AutopilotRuntimeError) as exc_info:
        runtime.start()

    assert exc_info.value.status_code == 409
    assert "already running" in str(exc_info.value)
    assert runtime.get_state().run_id == state.run_id
    assert repos["audits"].latest_record().status is AutopilotAttemptStatus.START_REJECTED


async def test_cycle_skips_without_a_new_closed_1h_candle(tmp_path: Path) -> None:
    runtime, repos = _started_runtime(tmp_path)
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            last_candle_close_time=_last_candle_close_time(),
        )
    )

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.CYCLE_SKIPPED
    latest = repos["audits"].latest_record()
    assert latest is not None
    assert latest.status is AutopilotAttemptStatus.CYCLE_SKIPPED
    assert f"no new closed {BASELINE_SETUP_TIMEFRAME} candle" in latest.reason
    assert repos["state_repo"].get_state().last_candle_close_time == _last_candle_close_time()


# --- Timeframe selector: TFS-06 cadence (T11/T12, D10) ---


def _four_hour_mode_settings() -> Settings:
    return Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        trading={"setup_timeframe": "4h"},
        market_data_runtime={
            "enabled": True,
            "minimum_interval_seconds": 1.0,
            "timeout_seconds": 1.0,
        },
        authenticated_read_only_runtime={
            "enabled": True,
            "minimum_interval_seconds": 1.0,
            "timeout_seconds": 1.0,
        },
        autopilot={"enabled": True},
    )


def _five_minute_mode_settings() -> Settings:
    return Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        trading={"setup_timeframe": "5m"},
        market_data_runtime={
            "enabled": True,
            "minimum_interval_seconds": 1.0,
            "timeout_seconds": 1.0,
        },
        authenticated_read_only_runtime={
            "enabled": True,
            "minimum_interval_seconds": 1.0,
            "timeout_seconds": 1.0,
        },
        autopilot={"enabled": True},
    )


class RoleAwareKlinesTransport:
    """Offline fake that serves the 4h setup op and the 1d context op from
    fixed windows, so the 1d close is always NEWER than the 4h close."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def __call__(self, url: str, timeout_seconds: float) -> httpx.Response:
        del timeout_seconds
        self.calls.append(url)
        if "interval=1d" in url:
            payload = make_klines_payload(interval_seconds=86400)
        else:
            payload = make_klines_payload(interval_seconds=14400)
        return httpx.Response(200, json=payload)


class AdvancingFiveMinuteKlinesTransport:
    """Offline fake that returns a NEW closed 5m candle on every call, so
    every autopilot cycle in 5m mode observes a fresh setup close (12/h)."""

    def __init__(self, *, count: int = 300) -> None:
        self.count = count
        self.calls: list[str] = []

    async def __call__(self, url: str, timeout_seconds: float) -> httpx.Response:
        del timeout_seconds
        self.calls.append(url)
        call_index = len(self.calls)
        anchor_ms = int(time.time() * 1000)
        base_open_ms = anchor_ms - ((self.count + 4) * 300 * 1000)
        base_open_ms += call_index * 300 * 1000
        return httpx.Response(
            200,
            json=make_klines_payload(
                count=self.count, interval_seconds=300, base_open_ms=base_open_ms
            ),
        )


async def test_cycle_skip_label_uses_setup_timeframe_in_4h_mode(tmp_path: Path) -> None:
    """TFS-06: the cadence label names the active setup TF ("no new closed 4h
    candle") in 4h mode."""
    runtime, repos = _started_runtime(
        tmp_path, settings=_four_hour_mode_settings(), klines_transport=FakeKlinesTransport()
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            last_candle_close_time=_last_candle_close_time(),
        )
    )

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.CYCLE_SKIPPED
    latest = repos["audits"].latest_record()
    assert latest is not None
    assert latest.status is AutopilotAttemptStatus.CYCLE_SKIPPED
    assert "no new closed 4h candle" in latest.reason


async def test_1d_context_close_never_gates_in_4h_mode(tmp_path: Path) -> None:
    """TFS-06: the cycle gate watches the SETUP (4h) close only; a much newer
    1d context close must not trigger an evaluation."""
    transport = RoleAwareKlinesTransport()
    runtime, repos = _started_runtime(
        tmp_path, settings=_four_hour_mode_settings(), klines_transport=transport
    )
    # Boundary after the last closed daily candle (base + 301 * 86400s).
    now = datetime.fromtimestamp((FAKE_KLINES_BASE_OPEN_MS + 301 * 86400 * 1000) / 1000, tz=UTC)

    first = await runtime.run_cycle(now=now)
    assert first.status is AutopilotAttemptStatus.CYCLE_COMPLETED

    time.sleep(1.1)  # local market-data rate limiter keys off the real clock
    second = await runtime.run_cycle(now=now)

    assert second.status is AutopilotAttemptStatus.CYCLE_SKIPPED
    latest = repos["audits"].latest_record()
    assert latest is not None
    assert latest.status is AutopilotAttemptStatus.CYCLE_SKIPPED
    assert "no new closed 4h candle" in latest.reason


async def test_5m_mode_evaluates_twelve_times_per_hour(tmp_path: Path) -> None:
    """TFS-06: with a 5m setup the cadence is 5m-granular; twelve consecutive
    cycles over one hour of candle time each see a new closed 5m candle and
    none of them skips."""
    runtime, repos = _started_runtime(
        tmp_path,
        settings=_five_minute_mode_settings(),
        klines_transport=AdvancingFiveMinuteKlinesTransport(),
        evaluate=_evaluate_fn(state="no_signal"),
    )

    evaluated = 0
    for _ in range(12):
        time.sleep(1.1)  # local market-data rate limiter keys off the real clock
        result = await runtime.run_cycle(now=datetime.now(UTC))
        assert result.status is not AutopilotAttemptStatus.CYCLE_SKIPPED
        evaluated += 1

    assert evaluated == 12
    setup_fetches = [call for call in repos["klines_transport"].calls if "interval=5m" in call]
    assert len(setup_fetches) == 12


async def test_cycle_completes_without_order_when_no_signal(tmp_path: Path) -> None:
    runtime, repos = _started_runtime(tmp_path, evaluate=_evaluate_fn(state="no_signal"))

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.CYCLE_COMPLETED
    assert result.order_result is None
    assert repos["state_repo"].get_state().last_candle_close_time == _last_candle_close_time()
    assert _order_audits(repos) == []


async def test_cycle_places_buy_order_sized_from_free_usdt(tmp_path: Path) -> None:
    runtime, repos = _started_runtime(tmp_path, evaluate=_evaluate_fn())
    order_transport = _require_order_transport(repos)

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.CYCLE_COMPLETED
    assert result.order_result is not None
    assert result.order_result.status is AutopilotAttemptStatus.SUCCEEDED
    assert order_transport.calls[0][0].startswith(
        BINANCE_SPOT_TESTNET_BASE_URL + AUTOPILOT_ORDER_ENDPOINT_PATH
    )
    assert "side=BUY" in order_transport.calls[0][0]
    assert "type=LIMIT" in order_transport.calls[0][0]
    assert "timeInForce=GTC" in order_transport.calls[0][0]
    assert "quantity=0.00025000" in order_transport.calls[0][0]
    assert "price=100000.00" in order_transport.calls[0][0]
    assert "signature=" in order_transport.calls[0][0]
    order_audits = _order_audits(repos)
    assert len(order_audits) == 1
    assert order_audits[0].status is AutopilotAttemptStatus.SUCCEEDED
    assert order_audits[0].automated_placement is True
    state = repos["state_repo"].get_state()
    assert state.open_position == AutopilotOpenPosition(
        entry=Decimal("100000.00"),
        stop=Decimal("99000.00000000"),
        target=Decimal("105000.00000000"),
    )
    assert state.last_candle_close_time == _last_candle_close_time()
    assert state.placement_failures == 0


async def test_cycle_audits_insufficient_funds_and_skips_placement(tmp_path: Path) -> None:
    account_transport = FakeAccountTransport(
        payload={
            "accountType": "SPOT",
            "permissions": ["SPOT"],
            "balances": [{"asset": "BTC", "free": "0.00000000", "locked": "0.00000000"}],
            "updateTime": 1760000000000,
        }
    )
    runtime, repos = _started_runtime(
        tmp_path,
        account_transport=account_transport,
        evaluate=_evaluate_fn(),
    )
    order_transport = _require_order_transport(repos)

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.INSUFFICIENT_FUNDS
    assert order_transport.calls == []
    assert repos["state_repo"].get_state().last_candle_close_time == _last_candle_close_time()


def test_size_autopilot_buy_quantity_respects_free_notional_and_qty_caps() -> None:
    assert size_autopilot_buy_quantity(Decimal("2500"), Decimal("100000.00")) == Decimal(
        "0.00025000"
    )
    assert size_autopilot_buy_quantity(Decimal("500000"), Decimal("1000.00")) == Decimal(
        "0.01000000"
    )
    assert size_autopilot_buy_quantity(Decimal("10"), Decimal("100000.00")) == Decimal("0.00010000")
    assert size_autopilot_buy_quantity(Decimal("0"), Decimal("100000.00")) == Decimal("0")


async def test_autopilot_state_persists_across_repository_reload(tmp_path: Path) -> None:
    runtime, repos = _started_runtime(tmp_path, evaluate=_evaluate_fn())

    await runtime.run_cycle(now=_now_after_last_candle())

    reloaded = LocalAutopilotStateRepository(tmp_path / "autopilot_state.json")
    state = reloaded.get_state()
    assert state.status is AutopilotRunStatus.RUNNING
    assert state.last_candle_close_time == _last_candle_close_time()
    assert state.open_position == AutopilotOpenPosition(
        entry=Decimal("100000.00"),
        stop=Decimal("99000.00000000"),
        target=Decimal("105000.00000000"),
    )


async def test_cycle_kills_itself_on_manual_pause(tmp_path: Path) -> None:
    runtime, repos = _started_runtime(tmp_path)
    repos["pause"].pause(reason="operator pause", operator_label="operator-a")

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.KILLED
    latest = repos["audits"].latest_record()
    assert latest is not None
    assert latest.status is AutopilotAttemptStatus.KILLED
    assert "manual_pause" in latest.reason
    state = runtime.get_state()
    assert state.status is AutopilotRunStatus.STOPPED
    assert state.stop_reason == "manual_pause"
    run_record = repos["runs"].get_record(state.run_id)
    assert run_record is not None
    assert run_record.status.value == "failed"


async def test_cycle_kills_itself_on_max_consecutive_losses(tmp_path: Path) -> None:
    runtime, repos = _started_runtime(tmp_path)
    state_repo = repos["state_repo"]
    state_repo.save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            consecutive_losses=3,
        )
    )

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.KILLED
    assert "max_consecutive_losses" in result.audit_record.reason
    assert runtime.get_state().status is AutopilotRunStatus.STOPPED
    assert runtime.get_state().stop_reason == "max_consecutive_losses"


async def test_cycle_does_not_kill_below_max_consecutive_losses(tmp_path: Path) -> None:
    runtime, repos = _started_runtime(tmp_path, evaluate=_evaluate_fn(state="no_signal"))
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            consecutive_losses=2,
        )
    )

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.CYCLE_COMPLETED
    assert runtime.get_state().status is AutopilotRunStatus.RUNNING


async def test_cycle_kills_after_single_loss_when_max_consecutive_losses_is_one(
    tmp_path: Path,
) -> None:
    """T23 CFG-1: a lower max_consecutive_losses threshold stops earlier."""
    runtime, repos = _started_runtime(
        tmp_path,
        settings=_settings(max_consecutive_losses=1),
        evaluate=_evaluate_fn(state="no_signal"),
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            consecutive_losses=1,
        )
    )

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.KILLED
    assert "max_consecutive_losses" in result.audit_record.reason
    state = runtime.get_state()
    assert state.status is AutopilotRunStatus.STOPPED
    assert state.stop_reason == "max_consecutive_losses"


async def test_cycle_kills_after_single_placement_failure_when_max_is_one(
    tmp_path: Path,
) -> None:
    """T23 CFG-1: a lower max_placement_failures threshold stops earlier."""
    failing_orders = FakeOrderTransport(status_code=500)
    runtime, repos = _started_runtime(
        tmp_path,
        settings=_settings(max_placement_failures=1),
        order_transport=failing_orders,
        evaluate=_evaluate_fn(),
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            placement_failures=0,
        )
    )

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.KILLED
    assert "max_placement_failures" in result.audit_record.reason
    assert len(failing_orders.calls) == 1
    state = runtime.get_state()
    assert state.status is AutopilotRunStatus.STOPPED
    assert state.stop_reason == "max_placement_failures"
    assert state.placement_failures == 1


async def test_cycle_kills_itself_on_max_placement_failures(tmp_path: Path) -> None:
    failing_orders = FakeOrderTransport(status_code=500)
    runtime, repos = _started_runtime(
        tmp_path,
        order_transport=failing_orders,
        evaluate=_evaluate_fn(),
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            placement_failures=2,
        )
    )

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.KILLED
    assert "max_placement_failures" in result.audit_record.reason
    assert len(failing_orders.calls) == 1
    state = runtime.get_state()
    assert state.status is AutopilotRunStatus.STOPPED
    assert state.stop_reason == "max_placement_failures"
    assert state.placement_failures == 3


async def test_cycle_counts_placement_failure_without_kill_below_max(tmp_path: Path) -> None:
    failing_orders = FakeOrderTransport(status_code=500)
    runtime, repos = _started_runtime(
        tmp_path,
        order_transport=failing_orders,
        evaluate=_evaluate_fn(),
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            placement_failures=1,
        )
    )

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.ORDER_FAILED
    state = runtime.get_state()
    assert state.status is AutopilotRunStatus.RUNNING
    assert state.placement_failures == 2


async def test_stop_is_explicit_and_idempotent(tmp_path: Path) -> None:
    runtime, repos = _started_runtime(tmp_path)

    stopped = runtime.stop()

    assert stopped.status is AutopilotRunStatus.STOPPED
    assert stopped.stop_reason == "explicit"
    record = repos["runs"].get_record(stopped.run_id)
    assert record is not None
    assert record.status.value == "succeeded"
    assert repos["audits"].latest_record().status is AutopilotAttemptStatus.STOPPED

    again = runtime.stop()

    assert again.status is AutopilotRunStatus.STOPPED
    assert repos["audits"].latest_record().status is AutopilotAttemptStatus.ALREADY_STOPPED


async def test_cycle_is_blocked_when_not_running(tmp_path: Path) -> None:
    runtime, repos = _build_runtime(tmp_path)

    with pytest.raises(AutopilotRuntimeError) as exc_info:
        await runtime.run_cycle(now=_now_after_last_candle())

    assert exc_info.value.status_code == 403
    assert "not running" in str(exc_info.value)
    assert repos["audits"].latest_record().status is AutopilotAttemptStatus.BLOCKED


@pytest.mark.parametrize(
    ("kwargs", "expected_error"),
    [
        ({"side": "CANCEL"}, "side must be BUY or SELL"),
        ({"order_type": "MARKET"}, "type must be LIMIT"),
        ({"time_in_force": "IOC"}, "time_in_force must be GTC"),
        ({"quantity": "0.02000000"}, "exceeds the canary maximum"),
        ({"quantity": "0.010000000"}, "too many decimal places"),
        ({"quantity": "not-a-number"}, "fixed-point decimal"),
        ({"price": "2501.00", "quantity": "0.01000000"}, "notional exceeds"),
        ({"symbol": "ETHUSDT"}, "symbol must be BTCUSDT"),
    ],
)
def test_validate_autopilot_order_rejects_out_of_scope_orders(
    kwargs: dict[str, str], expected_error: str
) -> None:
    params: dict[str, str] = {
        "symbol": "BTCUSDT",
        "side": "BUY",
        "order_type": "LIMIT",
        "time_in_force": "GTC",
        "quantity": "0.00025000",
        "price": "100000.00",
    }
    params.update(kwargs)

    error = _validate_autopilot_order(**params)

    assert error is not None
    assert expected_error in error


def test_validate_autopilot_order_accepts_buy_and_sell_within_caps() -> None:
    base: dict[str, str] = {
        "symbol": "BTCUSDT",
        "order_type": "LIMIT",
        "time_in_force": "GTC",
        "quantity": "0.00025000",
        "price": "100000.00",
    }

    assert _validate_autopilot_order(side="BUY", **base) is None
    assert _validate_autopilot_order(side="SELL", **base) is None
    assert (
        _validate_autopilot_order(
            side="BUY",
            symbol="BTCUSDT",
            order_type="LIMIT",
            time_in_force="GTC",
            quantity="0.01000000",
            price="2500.00",
        )
        is None
    )


async def test_place_autopilot_order_rejects_caps_and_audits(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_39_repositories(tmp_path)
    audits = LocalAutopilotAuditRepository(tmp_path / "autopilot_audit.jsonl")
    transport = FakeOrderTransport()

    with pytest.raises(AutopilotRuntimeError) as exc_info:
        await place_autopilot_order(
            _settings(),
            side="BUY",
            quantity="0.02000000",
            price="100000.00",
            run_id="run-1",
            audits=audits,
            pause=pause,
            transport=transport,
        )

    assert exc_info.value.status_code == 422
    assert "exceeds the canary maximum" in str(exc_info.value)
    assert transport.calls == []
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is AutopilotAttemptStatus.REJECTED
    assert latest.automated_placement is True


async def test_place_autopilot_order_blocks_outside_testnet(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_39_repositories(tmp_path)
    audits = LocalAutopilotAuditRepository(tmp_path / "autopilot_audit.jsonl")
    settings = Settings(execution_mode="paper", autopilot={"enabled": True})

    with pytest.raises(AutopilotRuntimeError) as exc_info:
        await place_autopilot_order(
            settings,
            side="BUY",
            quantity="0.00025000",
            price="100000.00",
            run_id="run-1",
            audits=audits,
            pause=pause,
        )

    assert exc_info.value.status_code == 403
    assert "EXECUTION_MODE=testnet" in str(exc_info.value)
    assert _latest_autopilot_audit(audits).status is AutopilotAttemptStatus.BLOCKED


async def test_place_autopilot_order_blocks_backtest_mode(tmp_path: Path) -> None:
    """T25 CFG-3: backtest mode is not a placement mode — testnet only."""
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_39_repositories(tmp_path)
    audits = LocalAutopilotAuditRepository(tmp_path / "autopilot_audit.jsonl")
    transport = FakeOrderTransport()
    settings = Settings(execution_mode="backtest", autopilot={"enabled": True})

    with pytest.raises(AutopilotRuntimeError) as exc_info:
        await place_autopilot_order(
            settings,
            side="BUY",
            quantity="0.00025000",
            price="100000.00",
            run_id="run-1",
            audits=audits,
            pause=pause,
            transport=transport,
        )

    assert exc_info.value.status_code == 403
    assert "EXECUTION_MODE=testnet" in str(exc_info.value)
    assert transport.calls == []
    assert _latest_autopilot_audit(audits).status is AutopilotAttemptStatus.BLOCKED


async def test_place_autopilot_order_blocks_paper_mode_on_sell_path(tmp_path: Path) -> None:
    """T25 CFG-3 triangulation: the SELL path carries the same testnet-only gate."""
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_39_repositories(tmp_path)
    audits = LocalAutopilotAuditRepository(tmp_path / "autopilot_audit.jsonl")
    transport = FakeOrderTransport()
    settings = Settings(execution_mode="paper", autopilot={"enabled": True})

    with pytest.raises(AutopilotRuntimeError) as exc_info:
        await place_autopilot_order(
            settings,
            side="SELL",
            quantity="0.01000000",
            price="1100.00",
            run_id="run-2",
            audits=audits,
            pause=pause,
            transport=transport,
        )

    assert exc_info.value.status_code == 403
    assert "EXECUTION_MODE=testnet" in str(exc_info.value)
    assert transport.calls == []
    assert _latest_autopilot_audit(audits).status is AutopilotAttemptStatus.BLOCKED


async def test_place_autopilot_order_success_is_audited_and_sanitized(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_39_repositories(tmp_path)
    audits = LocalAutopilotAuditRepository(tmp_path / "autopilot_audit.jsonl")
    transport = FakeOrderTransport()

    result = await place_autopilot_order(
        _settings(),
        side="BUY",
        quantity="0.00025000",
        price="100000.00",
        run_id="run-1",
        audits=audits,
        pause=pause,
        transport=transport,
    )

    assert result.status is AutopilotAttemptStatus.SUCCEEDED
    assert "side=BUY" in transport.calls[0][0]
    assert "type=LIMIT" in transport.calls[0][0]
    assert "timeInForce=GTC" in transport.calls[0][0]
    latest = _latest_autopilot_audit(audits)
    assert latest.automated_placement is True
    audit_text = json.dumps(
        latest.__dict__,
        default=str,
    ).lower()
    assert "placeholder-key" not in audit_text
    assert "placeholder-secret" not in audit_text


def test_autopilot_audit_repository_degrades_gracefully_on_corrupt_store(tmp_path: Path) -> None:
    audit_path = tmp_path / "autopilot_audit.jsonl"
    audit_path.write_text("{not-jsonl\n", encoding="utf-8")

    repository = LocalAutopilotAuditRepository(audit_path)
    storage = _require_storage_status(repository.storage_status())

    assert repository.list_records() == ()
    assert storage["degraded"] is True
    assert storage["recovery_required"] is True
    assert storage["recovery_kind"] == "corrupt_store"
    assert not audit_path.exists()
    assert storage["quarantine_path"] is not None


def test_autopilot_settings_defaults_and_validation() -> None:
    defaults = Settings(execution_mode="testnet").autopilot
    assert defaults.enabled is False
    assert defaults.max_consecutive_losses == 3
    assert defaults.max_placement_failures == 3
    assert defaults.poll_interval_seconds == 60.0
    assert defaults.candle_interval == "5m"
    # D3: an explicit legacy candle_interval derives the mode instead of failing.
    derived = Settings(execution_mode="testnet", autopilot={"candle_interval": "4h"}).trading_mode
    assert derived.setup_timeframe == "4h"
    with pytest.raises(ValidationError):
        Settings(execution_mode="testnet", autopilot={"candle_interval": "15m"})
    with pytest.raises(ValidationError):
        Settings(execution_mode="testnet", autopilot={"max_consecutive_losses": 0})
    with pytest.raises(ValidationError):
        Settings(execution_mode="testnet", autopilot={"poll_interval_seconds": 0})


async def test_place_autopilot_order_http_error_is_audited_fail_closed(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_39_repositories(tmp_path)
    audits = LocalAutopilotAuditRepository(tmp_path / "autopilot_audit.jsonl")
    transport = FakeOrderTransport(status_code=500)

    with pytest.raises(AutopilotRuntimeError) as exc_info:
        await place_autopilot_order(
            _settings(),
            side="BUY",
            quantity="0.00025000",
            price="100000.00",
            run_id="run-1",
            audits=audits,
            pause=pause,
            transport=transport,
        )

    assert exc_info.value.status_code == 502
    latest = _latest_autopilot_audit(audits)
    assert latest.status is AutopilotAttemptStatus.HTTP_ERROR
    assert latest.automated_placement is True


# --- Slice S3: automated SELL (T18 AP-4, T19 AP-8) ---


def test_size_autopilot_sell_quantity_respects_btc_and_notional_caps() -> None:
    assert size_autopilot_sell_quantity(Decimal("0"), Decimal("1000.00")) == Decimal("0")
    assert size_autopilot_sell_quantity(Decimal("0.12500000"), Decimal("1000.00")) == Decimal(
        "0.01000000"
    )
    assert size_autopilot_sell_quantity(Decimal("0.00025000"), Decimal("100000.00")) == Decimal(
        "0.00025000"
    )
    assert size_autopilot_sell_quantity(Decimal("0.01000000"), Decimal("5000.00")) == Decimal(
        "0.00500000"
    )


async def test_cycle_places_sell_order_on_stop_hit_with_loss_accounting(
    tmp_path: Path,
) -> None:
    runtime, repos = _started_runtime(
        tmp_path,
        klines_transport=_klines_with_last_close("1000.00"),
        account_transport=_account_with_free_btc("0.01000000"),
        evaluate=_evaluate_fn(state="no_signal"),
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            consecutive_losses=0,
            open_position=AutopilotOpenPosition(
                entry=Decimal("1200.00"),
                stop=Decimal("1100.00"),
                target=Decimal("1300.00"),
            ),
        )
    )
    order_transport = _require_order_transport(repos)

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.CYCLE_COMPLETED
    assert result.exit_placed is True
    assert result.order_result is not None
    assert result.order_result.operation == "order_sell"
    assert result.order_result.status is AutopilotAttemptStatus.SUCCEEDED
    assert order_transport.calls[0][0].startswith(
        BINANCE_SPOT_TESTNET_BASE_URL + AUTOPILOT_ORDER_ENDPOINT_PATH
    )
    assert "side=SELL" in order_transport.calls[0][0]
    assert "type=LIMIT" in order_transport.calls[0][0]
    assert "timeInForce=GTC" in order_transport.calls[0][0]
    assert "quantity=0.01000000" in order_transport.calls[0][0]
    assert "price=1100.00" in order_transport.calls[0][0]
    assert "signature=" in order_transport.calls[0][0]
    sell_audits = _sell_order_audits(repos)
    assert len(sell_audits) == 1
    assert sell_audits[0].status is AutopilotAttemptStatus.SUCCEEDED
    assert sell_audits[0].automated_placement is True
    state = repos["state_repo"].get_state()
    assert state.open_position is None
    assert state.consecutive_losses == 1
    assert state.placement_failures == 0
    assert state.last_candle_close_time == _last_candle_close_time()


async def test_cycle_audits_sell_skip_when_free_btc_zero(tmp_path: Path) -> None:
    runtime, repos = _started_runtime(
        tmp_path,
        klines_transport=_klines_with_last_close("1000.00"),
        account_transport=_account_with_free_btc("0.00000000"),
        evaluate=_evaluate_fn(state="no_signal"),
    )
    position = AutopilotOpenPosition(
        entry=Decimal("1200.00"),
        stop=Decimal("1100.00"),
        target=Decimal("1300.00"),
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            consecutive_losses=2,
            open_position=position,
        )
    )
    order_transport = _require_order_transport(repos)

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.EXIT_SKIPPED
    assert result.exit_skipped is True
    assert result.order_result is None
    assert order_transport.calls == []
    latest = _latest_autopilot_audit(repos["audits"])
    assert latest.status is AutopilotAttemptStatus.EXIT_SKIPPED
    assert "free BTC" in latest.reason
    state = repos["state_repo"].get_state()
    assert state.open_position == position
    assert state.consecutive_losses == 2
    assert state.last_candle_close_time == _last_candle_close_time()


async def test_cycle_places_sell_order_on_target_hit_and_resets_losses(
    tmp_path: Path,
) -> None:
    runtime, repos = _started_runtime(
        tmp_path,
        klines_transport=_klines_with_last_close("1000.00"),
        account_transport=_account_with_free_btc("0.01000000"),
        evaluate=_evaluate_fn(state="no_signal"),
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            consecutive_losses=2,
            open_position=AutopilotOpenPosition(
                entry=Decimal("900.00"),
                stop=Decimal("800.00"),
                target=Decimal("950.00"),
            ),
        )
    )
    order_transport = _require_order_transport(repos)

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.CYCLE_COMPLETED
    assert result.exit_placed is True
    assert result.order_result is not None
    assert result.order_result.operation == "order_sell"
    assert "side=SELL" in order_transport.calls[0][0]
    assert "price=950.00" in order_transport.calls[0][0]
    state = repos["state_repo"].get_state()
    assert state.open_position is None
    assert state.consecutive_losses == 0


async def test_cycle_keeps_open_position_when_exit_not_triggered(tmp_path: Path) -> None:
    klines_transport = FakeKlinesTransport()
    last_close = Decimal(_last_klines_close_value(klines_transport))
    runtime, repos = _started_runtime(
        tmp_path,
        klines_transport=klines_transport,
        evaluate=_evaluate_fn(state="no_signal"),
    )
    position = AutopilotOpenPosition(
        entry=last_close - Decimal("2000"),
        stop=last_close - Decimal("5000"),
        target=last_close + Decimal("5000"),
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            open_position=position,
        )
    )
    order_transport = _require_order_transport(repos)

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.CYCLE_COMPLETED
    assert result.exit_placed is False
    assert result.order_result is None
    assert order_transport.calls == []
    state = repos["state_repo"].get_state()
    assert state.open_position == position
    assert state.last_candle_close_time == _last_candle_close_time()


async def test_cycle_sell_failure_keeps_position_and_counts_placement_failure(
    tmp_path: Path,
) -> None:
    failing_orders = FakeOrderTransport(status_code=500)
    runtime, repos = _started_runtime(
        tmp_path,
        klines_transport=_klines_with_last_close("1000.00"),
        order_transport=failing_orders,
        account_transport=_account_with_free_btc("0.01000000"),
        evaluate=_evaluate_fn(state="no_signal"),
    )
    position = AutopilotOpenPosition(
        entry=Decimal("1200.00"),
        stop=Decimal("1100.00"),
        target=Decimal("1300.00"),
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            open_position=position,
        )
    )

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.ORDER_FAILED
    assert result.exit_placed is False
    assert len(failing_orders.calls) == 1
    state = repos["state_repo"].get_state()
    assert state.status is AutopilotRunStatus.RUNNING
    assert state.placement_failures == 1
    assert state.open_position == position


async def test_sell_exit_state_persists_across_repository_reload(tmp_path: Path) -> None:
    runtime, repos = _started_runtime(
        tmp_path,
        klines_transport=_klines_with_last_close("1000.00"),
        account_transport=_account_with_free_btc("0.01000000"),
        evaluate=_evaluate_fn(state="no_signal"),
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            consecutive_losses=0,
            open_position=AutopilotOpenPosition(
                entry=Decimal("1200.00"),
                stop=Decimal("1100.00"),
                target=Decimal("1300.00"),
            ),
        )
    )

    await runtime.run_cycle(now=_now_after_last_candle())

    reloaded = LocalAutopilotStateRepository(tmp_path / "autopilot_state.json")
    state = reloaded.get_state()
    assert state.open_position is None
    assert state.consecutive_losses == 1
    assert state.last_candle_close_time == _last_candle_close_time()


async def test_place_autopilot_order_sell_operation_and_caps(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_39_repositories(tmp_path)
    audits = LocalAutopilotAuditRepository(tmp_path / "autopilot_audit.jsonl")
    transport = FakeOrderTransport()

    result = await place_autopilot_order(
        _settings(),
        side="SELL",
        quantity="0.01000000",
        price="1100.00",
        run_id="run-1",
        audits=audits,
        pause=pause,
        transport=transport,
    )

    assert result.status is AutopilotAttemptStatus.SUCCEEDED
    assert result.operation == "order_sell"
    assert "side=SELL" in transport.calls[0][0]
    assert "type=LIMIT" in transport.calls[0][0]
    assert "timeInForce=GTC" in transport.calls[0][0]
    latest = _latest_autopilot_audit(audits)
    assert latest.operation == "order_sell"
    assert latest.automated_placement is True

    with pytest.raises(AutopilotRuntimeError) as exc_info:
        await place_autopilot_order(
            _settings(),
            side="SELL",
            quantity="0.02000000",
            price="1000.00",
            run_id="run-2",
            audits=audits,
            pause=pause,
            transport=transport,
        )

    assert exc_info.value.status_code == 422
    assert "exceeds the canary maximum" in str(exc_info.value)
    latest = _latest_autopilot_audit(audits)
    assert latest.operation == "order_sell"
    assert latest.status is AutopilotAttemptStatus.REJECTED
    assert len(transport.calls) == 1


def test_app_boots_with_autopilot_lifespan_disabled() -> None:
    from trade_bot.main import create_app

    app = create_app()

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200


def test_autopilot_lifespan_starts_loop_and_stops_on_shutdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from trade_bot import main as main_module
    from trade_bot.main import create_app

    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        autopilot={"enabled": True},
        run_records_file=str(tmp_path / "runs.json"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        autopilot_audit_file=str(tmp_path / "autopilot_audit.jsonl"),
        autopilot_state_file=str(tmp_path / "autopilot_state.json"),
        market_data_audit_file=str(tmp_path / "market_data_audit.jsonl"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
    )
    runtime, _ = _build_runtime(
        tmp_path,
        settings=settings,
        evaluate=_evaluate_fn(state="no_signal"),
    )
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "_build_autopilot_runtime", lambda s: runtime)

    app = create_app()

    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200

    state_payload = json.loads((tmp_path / "autopilot_state.json").read_text(encoding="utf-8"))
    assert state_payload["status"] == "stopped"
    audit_payload = (tmp_path / "autopilot_audit.jsonl").read_text(encoding="utf-8")
    assert '"status": "started"' in audit_payload


# --- Slice S4: hardening (T20 SI-2 allowlist, T21 SI-1 gate, T22 SI-3 quarantine) ---


def test_autopilot_order_allowlist_covers_buy_and_sell_operations() -> None:
    """T20 SI-2: SELL must audit inside the allowlist, not outside it."""

    assert AUTOPILOT_ORDER_ALLOWED_OPERATIONS == (
        "autopilot_order_place",
        "autopilot_order_sell",
    )


def test_autopilot_settings_allowlist_accepts_buy_and_sell_operations() -> None:
    """T20 SI-2: the settings validator must accept the full fixed allowlist."""

    settings = Settings(
        execution_mode="testnet",
        autopilot={"available_operations": ("autopilot_order_place", "autopilot_order_sell")},
    )

    assert settings.autopilot.available_operations == (
        "autopilot_order_place",
        "autopilot_order_sell",
    )


async def test_place_autopilot_order_blocks_non_testnet_base_url(tmp_path: Path) -> None:
    """T21 SI-1: the exact bounded testnet base URL is enforced on every placement path."""
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_39_repositories(tmp_path)
    audits = LocalAutopilotAuditRepository(tmp_path / "autopilot_audit.jsonl")
    transport = FakeOrderTransport()
    settings = _settings().model_copy(update={"binance_base_url": "https://api.binance.com"})

    with pytest.raises(AutopilotRuntimeError) as exc_info:
        await place_autopilot_order(
            settings,
            side="BUY",
            quantity="0.00025000",
            price="100000.00",
            run_id="run-1",
            audits=audits,
            pause=pause,
            transport=transport,
        )

    assert exc_info.value.status_code == 403
    assert "exact bounded Binance spot testnet base URL" in str(exc_info.value)
    assert transport.calls == []
    latest = _latest_autopilot_audit(audits)
    assert latest.status is AutopilotAttemptStatus.BLOCKED
    assert latest.automated_placement is True


async def test_place_autopilot_order_blocks_seed_live_base_url_on_sell_path(
    tmp_path: Path,
) -> None:
    """T21 SI-1 triangulation: the SELL path is gated by the same exact URL check."""
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_39_repositories(tmp_path)
    audits = LocalAutopilotAuditRepository(tmp_path / "autopilot_audit.jsonl")
    transport = FakeOrderTransport()
    settings = _settings().model_copy(update={"binance_base_url": "https://api.binance.com"})

    with pytest.raises(AutopilotRuntimeError) as exc_info:
        await place_autopilot_order(
            settings,
            side="SELL",
            quantity="0.01000000",
            price="1100.00",
            run_id="run-2",
            audits=audits,
            pause=pause,
            transport=transport,
        )

    assert exc_info.value.status_code == 403
    assert "exact bounded Binance spot testnet base URL" in str(exc_info.value)
    assert transport.calls == []
    assert _latest_autopilot_audit(audits).status is AutopilotAttemptStatus.BLOCKED


def _test_audit_record(*, audit_id: str) -> AutopilotAuditRecord:
    return AutopilotAuditRecord(
        audit_id=audit_id,
        phase="phase_44_autopilot_runtime",
        record_kind="binance_spot_testnet_autopilot_runtime",
        operation="cycle",
        execution_mode="testnet",
        status=AutopilotAttemptStatus.CYCLE_COMPLETED,
        reason="test cycle",
        run_id="run-1",
        automated_placement=False,
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
        duration_ms=0,
    )


def test_autopilot_audit_store_fails_closed_when_quarantine_is_blocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T22 SI-3: when the corrupt audit file cannot be quarantined, appends fail
    closed into the fallback sink and never silently lose a record."""
    audit_path = tmp_path / "autopilot_audit.jsonl"
    audit_path.write_text("{not-jsonl\n", encoding="utf-8")

    def _deny_quarantine(*args: object, **kwargs: object) -> None:
        raise OSError("quarantine move denied")

    monkeypatch.setattr(Path, "replace", _deny_quarantine)

    repository = LocalAutopilotAuditRepository(audit_path)
    storage = _require_storage_status(repository.storage_status())
    assert storage["degraded"] is True
    assert storage["recovery_required"] is True
    assert "could not be quarantined" in str(storage["reason"])

    returned = repository.append(_test_audit_record(audit_id="audit-blocked-1"))
    returned = repository.append(_test_audit_record(audit_id="audit-blocked-2"))

    assert returned.audit_id == "audit-blocked-2"
    ids = {record.audit_id for record in repository.list_records()}
    assert {"audit-blocked-1", "audit-blocked-2"} <= ids
    storage = _require_storage_status(repository.storage_status())
    assert storage["degraded"] is True
    assert storage["recovery_required"] is True
    assert storage["fallback_sink_path"] is not None
    fallback_text = Path(str(storage["fallback_sink_path"])).read_text(encoding="utf-8")
    assert "audit-blocked-1" in fallback_text
    assert "audit-blocked-2" in fallback_text


def test_autopilot_audit_fallback_sink_recovers_records_across_reload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T22 SI-3 triangulation: records captured in the fallback sink survive a
    repository reload even while the main store stays blocked."""
    audit_path = tmp_path / "autopilot_audit.jsonl"
    audit_path.write_text("{not-jsonl\n", encoding="utf-8")

    def _deny_quarantine(*args: object, **kwargs: object) -> None:
        raise OSError("quarantine move denied")

    monkeypatch.setattr(Path, "replace", _deny_quarantine)

    repository = LocalAutopilotAuditRepository(audit_path)
    repository.append(_test_audit_record(audit_id="audit-recovered-1"))

    reloaded = LocalAutopilotAuditRepository(audit_path)
    ids = {record.audit_id for record in reloaded.list_records()}

    assert "audit-recovered-1" in ids
    assert _require_storage_status(reloaded.storage_status())["recovery_required"] is True


# --- Correction U1: shared control plane + loop state (RES-001, RES-002, REL-001) ---


def test_start_is_rejected_when_autopilot_enablement_is_disabled(tmp_path: Path) -> None:
    """REL-001: start must never report running without an executor; a disabled
    autopilot cannot be started (audited BLOCKED)."""
    runtime, repos = _build_runtime(tmp_path, settings=_settings(enabled=False))

    with pytest.raises(AutopilotRuntimeError) as exc_info:
        runtime.start()

    assert exc_info.value.status_code == 403
    assert "enablement is disabled" in str(exc_info.value)
    latest = _latest_autopilot_audit(repos["audits"])
    assert latest.status is AutopilotAttemptStatus.BLOCKED
    assert latest.operation == "start"


async def test_start_after_stop_resumes_position_losses_and_failures(tmp_path: Path) -> None:
    """RES-004: start() restores open_position/consecutive_losses/placement_failures
    from the persisted state instead of resetting to fresh (resume after restart)."""
    runtime, repos = _started_runtime(tmp_path, evaluate=_evaluate_fn(state="no_signal"))
    position = AutopilotOpenPosition(
        entry=Decimal("100000.00"),
        stop=Decimal("99000.00000000"),
        target=Decimal("105000.00000000"),
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            consecutive_losses=2,
            placement_failures=1,
            open_position=position,
        )
    )
    stopped = runtime.stop()
    assert stopped.status is AutopilotRunStatus.STOPPED

    restarted = runtime.start()

    assert restarted.status is AutopilotRunStatus.RUNNING
    assert restarted.consecutive_losses == 2
    assert restarted.placement_failures == 1
    assert restarted.open_position == position
    persisted = repos["state_repo"].get_state()
    assert persisted.open_position == position
    assert persisted.consecutive_losses == 2


def test_pause_repository_get_state_observes_external_file_changes(tmp_path: Path) -> None:
    """RES-001: the loop's pause repository re-reads the pause file so an operator
    endpoint pause (written by another repository instance) is observed."""
    path = tmp_path / "pause.json"
    loop_repo = LocalOperationalPauseRepository(path)
    operator_repo = LocalOperationalPauseRepository(path)

    operator_repo.pause(reason="operator pause", operator_label="operator-a")

    assert loop_repo.get_state().paused is True
    assert loop_repo.get_state().reason == "operator pause"

    operator_repo.resume(reason="resumed", operator_label="operator-a")

    assert loop_repo.get_state().paused is False


def test_autopilot_state_repository_get_state_re_reads_the_state_file(tmp_path: Path) -> None:
    """RES-002: the loop re-reads the persisted state each cycle so an endpoint
    stop/start (written by another instance) is observed."""
    path = tmp_path / "autopilot_state.json"
    loop_repo = LocalAutopilotStateRepository(path)
    endpoint_repo = LocalAutopilotStateRepository(path)

    endpoint_repo.save(AutopilotState(run_id="run-ext", status=AutopilotRunStatus.RUNNING))

    observed = loop_repo.get_state()
    assert observed.status is AutopilotRunStatus.RUNNING
    assert observed.run_id == "run-ext"


# --- Correction U2: crash recovery on startup (RES-003) ---


async def test_recover_crashed_state_marks_stale_running_run_as_failed(tmp_path: Path) -> None:
    """RES-003: a stale RUNNING state file (crash residue) is recovered
    deterministically: state stopped, dangling run failed, audit written, and the
    operator can start cleanly afterwards."""
    runtime, repos = _build_runtime(tmp_path, evaluate=_evaluate_fn(state="no_signal"))
    dangling = repos["runs"].start_run(
        workflow_type=WorkflowType.AUTOPILOT,
        config_payload={"execution_mode": "testnet"},
        input_payload={"symbol": "BTCUSDT"},
        provenance={"operator": "autopilot-runtime", "phase": AUTOPILOT_RUNTIME_PHASE},
    )
    repos["state_repo"].save(
        AutopilotState(run_id=dangling.run_id, status=AutopilotRunStatus.RUNNING)
    )

    recovered = runtime.recover_crashed_state()

    assert recovered is True
    state = runtime.get_state()
    assert state.status is AutopilotRunStatus.STOPPED
    assert state.stop_reason == "crash_recovery"
    run_record = repos["runs"].get_record(dangling.run_id)
    assert run_record is not None
    assert run_record.status.value == "failed"
    assert run_record.error == "crash_recovery"
    latest = repos["audits"].latest_record()
    assert latest is not None
    assert "crash_recovery" in latest.reason

    started = runtime.start()
    assert started.status is AutopilotRunStatus.RUNNING
    assert started.run_id != dangling.run_id


async def test_recover_crashed_state_is_a_noop_when_already_stopped(tmp_path: Path) -> None:
    runtime, repos = _build_runtime(tmp_path)

    assert runtime.recover_crashed_state() is False
    assert runtime.get_state().status is AutopilotRunStatus.STOPPED
    assert repos["audits"].list_records() == ()


# --- Correction U3: order reconciliation (RES-004) ---


def _pending_order() -> AutopilotPendingOrder:
    return AutopilotPendingOrder(
        order_id="456789",
        entry=Decimal("100000.00"),
        stop=Decimal("99000.00000000"),
        target=Decimal("105000.00000000"),
    )


def _expected_position() -> AutopilotOpenPosition:
    return AutopilotOpenPosition(
        entry=Decimal("100000.00"),
        stop=Decimal("99000.00000000"),
        target=Decimal("105000.00000000"),
    )


def _unfilled_order_transport() -> FakeOrderTransport:
    return FakeOrderTransport(
        payload={
            "symbol": "BTCUSDT",
            "orderId": 456789,
            "clientOrderId": "autopilot-fake-order",
            "side": "BUY",
            "type": "LIMIT",
            "timeInForce": "GTC",
            "price": "100000.00",
            "origQty": "0.00025000",
            "status": "NEW",
            "transactTime": FAKE_SERVER_TIME_EPOCH_MS,
        }
    )


async def test_unfilled_buy_is_tracked_as_pending_order_not_open_position(
    tmp_path: Path,
) -> None:
    """RES-004: a placed LIMIT that has not filled must NOT be recorded as an open
    position; it is tracked as a pending order and reconciled on later cycles."""
    runtime, repos = _started_runtime(
        tmp_path,
        evaluate=_evaluate_fn(),
        order_transport=_unfilled_order_transport(),
    )

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.CYCLE_COMPLETED
    state = repos["state_repo"].get_state()
    assert state.open_position is None
    assert state.pending_order is not None
    assert state.pending_order.order_id == "456789"
    assert state.pending_order.entry == Decimal("100000.00")


async def test_pending_order_reconciliation_opens_position_when_filled(
    tmp_path: Path,
) -> None:
    """RES-004: a pending BUY that fills transitions into the open position on the
    next cycle and no duplicate BUY is placed."""
    status_transport = FakeOrderStatusTransport(status="FILLED")
    runtime, repos = _started_runtime(
        tmp_path,
        evaluate=_evaluate_fn(state="no_signal"),
        order_status_transport=status_transport,
    )
    # stop/target bracket the fake klines close so the freshly opened position
    # does not trigger an exit inside the same cycle.
    position_pending = AutopilotPendingOrder(
        order_id="456789",
        entry=Decimal("100000.00"),
        stop=Decimal("90000.00000000"),
        target=Decimal("130000.00000000"),
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            pending_order=position_pending,
        )
    )
    order_transport = _require_order_transport(repos)

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.CYCLE_COMPLETED
    assert "orderId=456789" in status_transport.calls[0][0]
    assert order_transport.calls == []
    state = repos["state_repo"].get_state()
    assert state.pending_order is None
    assert state.open_position == AutopilotOpenPosition(
        entry=Decimal("100000.00"),
        stop=Decimal("90000.00000000"),
        target=Decimal("130000.00000000"),
    )


async def test_pending_order_blocks_new_buy_until_filled_or_canceled(
    tmp_path: Path,
) -> None:
    """RES-004: while a pending order is still unfilled (non-terminal), no new BUY
    is placed and the cycle audits BUY_SKIPPED."""
    status_transport = FakeOrderStatusTransport(status="NEW")
    runtime, repos = _started_runtime(
        tmp_path,
        evaluate=_evaluate_fn(),
        order_status_transport=status_transport,
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            pending_order=_pending_order(),
        )
    )
    order_transport = _require_order_transport(repos)

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.BUY_SKIPPED
    assert order_transport.calls == []
    state = repos["state_repo"].get_state()
    assert state.pending_order is not None
    assert state.open_position is None


async def test_terminal_pending_order_is_dropped_and_buy_is_retried(
    tmp_path: Path,
) -> None:
    """RES-004: a pending order in a terminal state (CANCELED) is dropped so a
    fresh BUY can be placed in the same cycle."""
    status_transport = FakeOrderStatusTransport(status="CANCELED")
    runtime, repos = _started_runtime(
        tmp_path,
        evaluate=_evaluate_fn(),
        order_status_transport=status_transport,
    )
    repos["state_repo"].save(
        AutopilotState(
            run_id=runtime.get_state().run_id,
            status=AutopilotRunStatus.RUNNING,
            pending_order=_pending_order(),
        )
    )
    order_transport = _require_order_transport(repos)

    result = await runtime.run_cycle(now=_now_after_last_candle())

    assert result.status is AutopilotAttemptStatus.CYCLE_COMPLETED
    assert "orderId=456789" in status_transport.calls[0][0]
    assert len(order_transport.calls) == 1
    state = repos["state_repo"].get_state()
    assert state.pending_order is None
    assert state.open_position == _expected_position()


# --- Correction U4: market-data audit clobber (RES-005) ---


def _market_data_audit_record(*, audit_id: str, interval: str) -> MarketDataAuditRecord:
    return MarketDataAuditRecord(
        audit_id=audit_id,
        phase="phase_43_market_autopilot_market_data",
        record_kind="binance_spot_testnet_market_data_klines",
        operation=f"klines_{interval}",
        symbol="BTCUSDT",
        interval=interval,
        endpoint_host="api.binance.com",
        endpoint_path="/api/v3/klines",
        execution_mode="testnet",
        status=MarketDataAttemptStatus.SUCCEEDED,
        reason="test record",
        market_data_runtime_enabled=True,
        timeout_seconds=1.0,
        minimum_interval_seconds=300.0,
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
        duration_ms=0,
    )


def test_two_market_data_audit_repositories_over_one_file_do_not_clobber(
    tmp_path: Path,
) -> None:
    """RES-005: two LocalMarketDataAuditRepository instances over the same file
    (the 4h/1h autopilot fetches) must both persist: appending through either
    instance re-reads the file first so no record is lost."""
    path = tmp_path / "market_data_audit.jsonl"
    repo_4h = LocalMarketDataAuditRepository(path)
    repo_1h = LocalMarketDataAuditRepository(path)

    repo_4h.append(_market_data_audit_record(audit_id="audit-4h", interval="4h"))
    repo_1h.append(_market_data_audit_record(audit_id="audit-1h", interval="1h"))

    reloaded = LocalMarketDataAuditRepository(path)
    assert {record.audit_id for record in reloaded.list_records()} == {
        "audit-4h",
        "audit-1h",
    }
