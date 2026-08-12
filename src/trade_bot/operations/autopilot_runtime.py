from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

from trade_bot.core.config import BINANCE_SPOT_TESTNET_BASE_URL, Settings
from trade_bot.operations.approvals import LocalApprovalRepository
from trade_bot.operations.artifact_reviews import LocalArtifactReviewRepository
from trade_bot.operations.authenticated_read_only_runtime import (
    LocalAuthenticatedReadOnlyAuditRepository,
    run_authenticated_account_snapshot,
)
from trade_bot.operations.manual_testnet_order_runtime import (
    ManualTestnetOrderSigningError,
    _build_signed_request_url,
)
from trade_bot.operations.market_data_runtime import (
    LocalMarketDataAuditRepository,
    fetch_klines,
)
from trade_bot.operations.pause import LocalOperationalPauseRepository
from trade_bot.operations.run_records import LocalRunRecordRepository, WorkflowType
from trade_bot.operations.signed_request_time import ServerTimeTransport
from trade_bot.operations.snapshot_builder import (
    LocalSnapshotBuilderAuditRepository,
    build_snapshot,
)
from trade_bot.operations.strategy_signal_runtime import (
    StrategySignalEvaluation,
    StrategySignalEvaluationInput,
    evaluate_strategy_signal_preview,
)
from trade_bot.strategy.models import TimeframeSnapshot

AUTOPILOT_RUNTIME_PHASE = "phase_44_autopilot_runtime"
AUTOPILOT_AUDIT_KIND = "binance_spot_testnet_autopilot_runtime"
AUTOPILOT_ORDER_ENDPOINT_PATH = "/api/v3/order"
AUTOPILOT_ORDER_ALLOWED_OPERATIONS = ("autopilot_order_place", "autopilot_order_sell")
AUTOPILOT_ORDER_SYMBOL = "BTCUSDT"
AUTOPILOT_ORDER_TYPE = "LIMIT"
AUTOPILOT_ORDER_TIME_IN_FORCE = "GTC"
AUTOPILOT_ORDER_MAX_QUANTITY = Decimal("0.01000000")
AUTOPILOT_ORDER_MAX_PRICE = Decimal("1000000.00")
AUTOPILOT_ORDER_MAX_NOTIONAL = Decimal("25.00")
AUTOPILOT_ORDER_QUANTITY_SCALE = 8
AUTOPILOT_ORDER_PRICE_SCALE = 2
AUTOPILOT_SNAPSHOT_SOURCE = "autopilot"


class AutopilotRunStatus(StrEnum):
    RUNNING = "running"
    STOPPED = "stopped"


class AutopilotAttemptStatus(StrEnum):
    STARTED = "started"
    START_REJECTED = "start_rejected"
    CYCLE_SKIPPED = "cycle_skipped"
    CYCLE_COMPLETED = "cycle_completed"
    EXIT_SKIPPED = "exit_skipped"
    BUY_SKIPPED = "buy_skipped"
    INSUFFICIENT_FUNDS = "insufficient_funds"
    ORDER_FAILED = "order_failed"
    KILLED = "killed"
    SUCCEEDED = "succeeded"
    REJECTED = "rejected"
    BLOCKED = "blocked"
    HTTP_ERROR = "http_error"
    NETWORK_ERROR = "network_error"
    TIMEOUT = "timeout"
    SIGNING_ERROR = "signing_error"
    AUTH_FAILURE = "auth_failure"
    STOPPED = "stopped"
    ALREADY_STOPPED = "already_stopped"


@dataclass(frozen=True)
class AutopilotOpenPosition:
    entry: Decimal
    stop: Decimal
    target: Decimal


@dataclass(frozen=True)
class AutopilotPendingOrder:
    """RES-004: a placed BUY order that has not filled yet.

    Tracked between cycles and reconciled via order-status fetches: FILLED ->
    open_position, terminal (CANCELED/EXPIRED/REJECTED) -> dropped, anything else
    stays pending (no new BUY while it exists).
    """

    order_id: str
    entry: Decimal
    stop: Decimal
    target: Decimal


@dataclass(frozen=True)
class AutopilotState:
    run_id: str | None = None
    status: AutopilotRunStatus = AutopilotRunStatus.STOPPED
    last_candle_close_time: datetime | None = None
    consecutive_losses: int = 0
    placement_failures: int = 0
    open_position: AutopilotOpenPosition | None = None
    pending_order: AutopilotPendingOrder | None = None
    loop_error_count: int = 0
    stop_reason: str | None = None


@dataclass(frozen=True)
class AutopilotAuditRecord:
    audit_id: str
    phase: str
    record_kind: str
    operation: str
    execution_mode: str
    status: AutopilotAttemptStatus
    reason: str
    run_id: str | None
    automated_placement: bool
    started_at: datetime
    completed_at: datetime
    duration_ms: int
    http_status_code: int | None = None
    response_size_bytes: int | None = None
    response_metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class AutopilotOrderResult:
    operation: str
    status: AutopilotAttemptStatus
    audit_record: AutopilotAuditRecord
    audit_storage: dict[str, object] | None = None
    order_id: str | None = None
    exchange_status: str | None = None


@dataclass(frozen=True)
class AutopilotCycleResult:
    status: AutopilotAttemptStatus
    audit_record: AutopilotAuditRecord
    order_result: AutopilotOrderResult | None = None
    exit_placed: bool = False
    exit_skipped: bool = False


class AutopilotRuntimeError(RuntimeError):
    def __init__(
        self,
        *,
        message: str,
        audit_record: AutopilotAuditRecord,
        status_code: int,
        audit_storage: dict[str, object] | None = None,
    ) -> None:
        self.audit_record = audit_record
        self.audit_storage = audit_storage
        self.status_code = status_code
        super().__init__(message)


AutopilotOrderTransport = Callable[
    [str, Mapping[str, str], float], Awaitable[httpx.Response]
]


class LocalAutopilotAuditRepository:
    """JSONL audit store for the autopilot runtime (SI-3: quarantine on corruption)."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._records: list[AutopilotAuditRecord] = []
        self._degraded = False
        self._degraded_reason: str | None = None
        self._recovery_required = False
        self._recovery_kind: str | None = None
        self._recovery_reason: str | None = None
        self._quarantine_path: str | None = None
        self._fallback_sink_path: str | None = None
        self._storage_blocked = False
        self._load_recovery_marker()
        if self.path is not None and self.path.exists():
            try:
                self._records = [
                    autopilot_audit_record_from_dict(json.loads(line))
                    for line in self.path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
            except (OSError, ValueError, TypeError, KeyError) as exc:
                self._quarantine_unreadable_store(exc)
        self._load_fallback_records()

    def append(self, record: AutopilotAuditRecord) -> AutopilotAuditRecord:
        self._records.append(record)
        try:
            self._persist(record)
        except (OSError, ValueError, TypeError) as exc:
            self._capture_persist_failure(record, exc)
        else:
            self._clear_persist_failure_artifacts()
            self._clear_degraded_state()
        return record

    def list_records(self) -> tuple[AutopilotAuditRecord, ...]:
        return tuple(self._records)

    def latest_record(self) -> AutopilotAuditRecord | None:
        if not self._records:
            return None
        return max(self._records, key=lambda record: record.completed_at)

    def storage_status(self) -> dict[str, object] | None:
        if self.path is None:
            return None
        return {
            "storage_path_configured": True,
            "storage_path": str(self.path),
            "degraded": self._degraded,
            "reason": self._degraded_reason,
            "recovery_required": self._recovery_required,
            "recovery_kind": self._recovery_kind,
            "recovery_reason": self._recovery_reason,
            "quarantine_path": self._quarantine_path,
            "fallback_sink_path": self._fallback_sink_path,
            "record_count": len(self._records),
        }

    def _persist(self, record: AutopilotAuditRecord) -> None:
        if self.path is None:
            return
        if self._storage_blocked:
            msg = (
                "autopilot audit store recovery is blocked until the quarantined corrupt "
                "file is reviewed"
            )
            raise OSError(msg)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        del record
        payload = "\n".join(
            json.dumps(autopilot_audit_record_to_dict(item), sort_keys=True)
            for item in self._records
        )
        self.path.write_text(f"{payload}\n", encoding="utf-8")

    def _load_recovery_marker(self) -> None:
        marker_path = self._recovery_marker_path()
        if marker_path is None or not marker_path.exists():
            return
        try:
            payload = json.loads(marker_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            self._mark_degraded(f"autopilot audit recovery metadata load failed: {exc}")
            return
        recovery_reason = payload.get("recovery_reason")
        if not isinstance(recovery_reason, str):
            self._mark_degraded("autopilot audit recovery metadata is invalid")
            return
        self._recovery_required = True
        recovery_kind = payload.get("recovery_kind")
        quarantine_path = payload.get("quarantine_path")
        fallback_sink_path = payload.get("fallback_sink_path")
        self._recovery_kind = recovery_kind if isinstance(recovery_kind, str) else None
        self._recovery_reason = recovery_reason
        self._quarantine_path = quarantine_path if isinstance(quarantine_path, str) else None
        self._fallback_sink_path = (
            fallback_sink_path if isinstance(fallback_sink_path, str) else None
        )
        self._mark_degraded(recovery_reason)

    def _persist_recovery_marker(self) -> None:
        marker_path = self._recovery_marker_path()
        if marker_path is None or self._recovery_reason is None:
            return
        marker_path.parent.mkdir(parents=True, exist_ok=True)
        marker_path.write_text(
            json.dumps(
                {
                    "recovery_required": self._recovery_required,
                    "recovery_kind": self._recovery_kind,
                    "recovery_reason": self._recovery_reason,
                    "quarantine_path": self._quarantine_path,
                    "fallback_sink_path": self._fallback_sink_path,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

    def _recovery_marker_path(self) -> Path | None:
        if self.path is None:
            return None
        return self.path.with_name(f"{self.path.name}.recovery.json")

    def _fallback_sink_file_path(self) -> Path | None:
        if self.path is None:
            return None
        return self.path.with_name(f"{self.path.name}.persist-failures.jsonl")

    def _mark_degraded(self, reason: str) -> None:
        self._degraded = True
        self._degraded_reason = reason

    def _clear_degraded_state(self) -> None:
        if self._recovery_required:
            self._degraded = True
            self._degraded_reason = self._recovery_reason
            return
        self._degraded = False
        self._degraded_reason = None

    def _capture_persist_failure(
        self,
        record: AutopilotAuditRecord,
        exc: OSError | ValueError | TypeError,
    ) -> None:
        reason = f"autopilot audit store persist failed: {exc}"
        self._recovery_required = True
        self._recovery_kind = "persist_failure"
        self._fallback_sink_path = None
        fallback_note = "fallback sink unavailable"
        fallback_path = self._fallback_sink_file_path()
        if fallback_path is not None:
            try:
                fallback_path.parent.mkdir(parents=True, exist_ok=True)
                with fallback_path.open("a", encoding="utf-8") as sink:
                    sink.write(json.dumps(autopilot_audit_record_to_dict(record), sort_keys=True))
                    sink.write("\n")
                self._fallback_sink_path = str(fallback_path)
                fallback_note = f"record captured in fallback sink {fallback_path}"
            except OSError as sink_exc:
                fallback_note = f"fallback sink write failed: {sink_exc}"
        self._recovery_reason = f"{reason}; {fallback_note}; operator review required"
        self._mark_degraded(reason)
        try:
            self._persist_recovery_marker()
        except OSError:
            pass

    def _clear_persist_failure_artifacts(self) -> None:
        if self._recovery_kind != "persist_failure":
            return
        marker_path = self._recovery_marker_path()
        sink_path = self._fallback_sink_file_path()
        for path in (marker_path, sink_path):
            if path is None or not path.exists():
                continue
            try:
                path.unlink()
            except OSError:
                continue
        self._recovery_required = False
        self._recovery_kind = None
        self._recovery_reason = None
        self._fallback_sink_path = None

    def _load_fallback_records(self) -> None:
        fallback_path = self._fallback_sink_file_path()
        if fallback_path is None or not fallback_path.exists():
            return
        try:
            fallback_records = [
                autopilot_audit_record_from_dict(json.loads(line))
                for line in fallback_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self._recovery_required = True
            self._recovery_kind = self._recovery_kind or "persist_failure"
            self._fallback_sink_path = str(fallback_path)
            self._recovery_reason = f"autopilot audit fallback sink load failed: {exc}"
            self._mark_degraded(self._recovery_reason)
            return
        known_ids = {record.audit_id for record in self._records}
        for record in fallback_records:
            if record.audit_id not in known_ids:
                self._records.append(record)
                known_ids.add(record.audit_id)
        if fallback_records:
            self._recovery_required = True
            self._recovery_kind = self._recovery_kind or "persist_failure"
            self._fallback_sink_path = str(fallback_path)
            if self._recovery_reason is None:
                self._recovery_reason = (
                    f"autopilot audit store persist failed previously; "
                    f"{len(fallback_records)} record(s) remain in fallback sink "
                    f"{fallback_path}; operator review required"
                )
            self._mark_degraded(self._recovery_reason)

    def _quarantine_unreadable_store(
        self, exc: OSError | ValueError | TypeError | KeyError
    ) -> None:
        if self.path is None:
            self._mark_degraded(f"autopilot audit store load failed: {exc}")
            return
        reason = f"autopilot audit store load failed: {exc}"
        quarantine_path = self.path.with_name(
            f"{self.path.name}.corrupt-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}.bak"
        )
        try:
            self.path.replace(quarantine_path)
        except OSError as quarantine_exc:
            self._storage_blocked = True
            self._recovery_required = True
            self._recovery_kind = "corrupt_store"
            self._recovery_reason = (
                f"{reason}; corrupt audit file could not be quarantined: {quarantine_exc}"
            )
            self._mark_degraded(self._recovery_reason)
            self._persist_recovery_marker()
            return
        self._recovery_required = True
        self._recovery_kind = "corrupt_store"
        self._quarantine_path = str(quarantine_path)
        self._recovery_reason = (
            f"{reason}; corrupt audit file quarantined to {quarantine_path}; "
            "operator review required"
        )
        self._mark_degraded(self._recovery_reason)
        self._persist_recovery_marker()


class LocalAutopilotStateRepository:
    """AP-9: JSON persistence of AutopilotState in the run repository directory."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._state = AutopilotState()
        self._degraded = False
        self._degraded_reason: str | None = None
        if self.path is not None and self.path.exists():
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("autopilot state payload is invalid")
                self._state = autopilot_state_from_dict(payload)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                self._degraded = True
                self._degraded_reason = f"autopilot state store load failed: {exc}"

    def get_state(self) -> AutopilotState:
        """Read-through: re-read the persisted state file on every call so state
        written by another instance (e.g., the operator endpoints) is observed by
        the loop within one poll cycle (RES-002). Falls back to the in-memory
        state when the file is absent or unreadable."""
        if self.path is None or not self.path.exists():
            return self._state
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("autopilot state payload is invalid")
            return autopilot_state_from_dict(payload)
        except (OSError, ValueError, TypeError, KeyError):
            return self._state

    def save(self, state: AutopilotState) -> AutopilotState:
        self._state = state
        if self.path is None:
            return state
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(autopilot_state_to_dict(state), indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            self._degraded = True
            self._degraded_reason = f"autopilot state store persist failed: {exc}"
        else:
            self._degraded = False
            self._degraded_reason = None
        return state

    def storage_status(self) -> dict[str, object] | None:
        if self.path is None:
            return None
        return {
            "storage_path_configured": True,
            "storage_path": str(self.path),
            "degraded": self._degraded,
            "reason": self._degraded_reason,
            "record_present": self._state.run_id is not None,
        }


def size_autopilot_buy_quantity(free_usdt: Decimal, price: Decimal) -> Decimal:
    """AP-3/SI-2 sizing: notional capped at 25 USDT, quantity floored to 8 decimals,
    then clamped to the 0.01 BTC canary maximum."""
    if free_usdt <= Decimal("0") or price <= Decimal("0"):
        return Decimal("0")
    capped_notional = min(free_usdt, AUTOPILOT_ORDER_MAX_NOTIONAL)
    raw_quantity = (capped_notional / price).quantize(
        Decimal("0.00000001"), rounding=ROUND_DOWN
    )
    return min(raw_quantity, AUTOPILOT_ORDER_MAX_QUANTITY)


def size_autopilot_sell_quantity(free_btc: Decimal, price: Decimal) -> Decimal:
    """AP-4/SI-2 SELL sizing: quantity from free BTC floored to 8 decimals, clamped
    to the 0.01 BTC canary maximum and the 25.00 USDT notional cap."""
    if free_btc <= Decimal("0") or price <= Decimal("0"):
        return Decimal("0")
    raw_quantity = free_btc.quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)
    notional_capped_quantity = (AUTOPILOT_ORDER_MAX_NOTIONAL / price).quantize(
        Decimal("0.00000001"), rounding=ROUND_DOWN
    )
    return min(raw_quantity, AUTOPILOT_ORDER_MAX_QUANTITY, notional_capped_quantity)


def _validate_autopilot_order(
    *,
    symbol: str,
    side: str,
    order_type: str,
    time_in_force: str,
    quantity: str,
    price: str,
) -> str | None:
    """SI-2 fail-closed caps: BUY|SELL, LIMIT, GTC, qty <= 0.01, notional <= 25 USDT.

    Parameterized for SELL (Slice S3) while placement remains BUY-only in this slice.
    """
    if symbol != AUTOPILOT_ORDER_SYMBOL:
        return "Autopilot order symbol must be BTCUSDT"
    if side not in ("BUY", "SELL"):
        return "Autopilot order side must be BUY or SELL"
    if order_type != AUTOPILOT_ORDER_TYPE:
        return "Autopilot order type must be LIMIT"
    if time_in_force != AUTOPILOT_ORDER_TIME_IN_FORCE:
        return "Autopilot order time_in_force must be GTC"
    quantity_error = _validate_decimal_string(
        quantity,
        maximum=AUTOPILOT_ORDER_MAX_QUANTITY,
        maximum_scale=AUTOPILOT_ORDER_QUANTITY_SCALE,
        field_name="quantity",
    )
    if quantity_error is not None:
        return quantity_error
    price_error = _validate_decimal_string(
        price,
        maximum=AUTOPILOT_ORDER_MAX_PRICE,
        maximum_scale=AUTOPILOT_ORDER_PRICE_SCALE,
        field_name="price",
    )
    if price_error is not None:
        return price_error
    if Decimal(quantity) * Decimal(price) > AUTOPILOT_ORDER_MAX_NOTIONAL:
        return "Autopilot order notional exceeds the 25.00 USDT canary maximum"
    return None


def _validate_decimal_string(
    value: str,
    *,
    maximum: Decimal,
    maximum_scale: int,
    field_name: str,
) -> str | None:
    if (
        not value
        or value.startswith(("+", "-"))
        or any(marker in value.lower() for marker in ("e", "inf", "nan"))
    ):
        return f"Autopilot order {field_name} must be a positive fixed-point decimal string"
    try:
        decimal_value = Decimal(value)
    except InvalidOperation:
        return f"Autopilot order {field_name} must be a positive fixed-point decimal string"
    if format(decimal_value, "f") != value or decimal_value <= Decimal("0"):
        return f"Autopilot order {field_name} must be a positive fixed-point decimal string"
    scale = len(value.split(".", 1)[1]) if "." in value else 0
    if scale > maximum_scale:
        return f"Autopilot order {field_name} has too many decimal places"
    if decimal_value > maximum:
        return f"Autopilot order {field_name} exceeds the canary maximum"
    return None


def _autopilot_blocked_reason(
    settings: Settings,
    pause: LocalOperationalPauseRepository,
) -> str | None:
    runtime_settings = settings.autopilot
    if runtime_settings.enabled is False:
        return "Autopilot runtime enablement is disabled"
    if runtime_settings.available_operations != AUTOPILOT_ORDER_ALLOWED_OPERATIONS:
        return "Autopilot runtime allowlist is invalid"
    if settings.execution_mode != "testnet":
        return "Autopilot order placement requires EXECUTION_MODE=testnet"
    if settings.binance_base_url != BINANCE_SPOT_TESTNET_BASE_URL:
        return (
            "Autopilot order placement requires the exact bounded Binance spot testnet "
            "base URL"
        )
    if pause.get_state().paused:
        return "Operational pause is active; autopilot order placement is blocked"
    return None


def _autopilot_order_params(
    settings: Settings,
    *,
    side: str,
    quantity: str,
    price: str,
) -> list[tuple[str, str]]:
    return [
        ("symbol", AUTOPILOT_ORDER_SYMBOL),
        ("side", side),
        ("type", AUTOPILOT_ORDER_TYPE),
        ("timeInForce", AUTOPILOT_ORDER_TIME_IN_FORCE),
        ("quantity", quantity),
        ("price", price),
        ("recvWindow", str(settings.autopilot.recv_window_ms)),
        ("timestamp", str(int(datetime.now(UTC).timestamp() * 1000))),
    ]


async def _default_autopilot_order_transport(
    url: str, params: Mapping[str, str], timeout_seconds: float
) -> httpx.Response:
    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        return await client.post(url, headers=dict(params))


async def _default_autopilot_order_status_transport(
    url: str, params: Mapping[str, str], timeout_seconds: float
) -> httpx.Response:
    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        return await client.get(url, headers=dict(params))


def _duration_ms(started_at: datetime, completed_at: datetime) -> int:
    return max(0, int((completed_at - started_at).total_seconds() * 1000))


def _build_audit_record(
    settings: Settings,
    *,
    operation: str,
    status: AutopilotAttemptStatus,
    reason: str,
    run_id: str | None,
    automated_placement: bool,
    started_at: datetime,
    completed_at: datetime,
    duration_ms: int,
    http_status_code: int | None = None,
    response_size_bytes: int | None = None,
    response_metadata: dict[str, Any] | None = None,
) -> AutopilotAuditRecord:
    return AutopilotAuditRecord(
        audit_id=f"autopilot-{started_at.timestamp():.6f}-{uuid4().hex[:8]}",
        phase=AUTOPILOT_RUNTIME_PHASE,
        record_kind=AUTOPILOT_AUDIT_KIND,
        operation=operation,
        execution_mode=settings.execution_mode,
        status=status,
        reason=reason,
        run_id=run_id,
        automated_placement=automated_placement,
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=duration_ms,
        http_status_code=http_status_code,
        response_size_bytes=response_size_bytes,
        response_metadata=response_metadata,
    )


def autopilot_state_to_dict(state: AutopilotState) -> dict[str, Any]:
    open_position: dict[str, str] | None = None
    if state.open_position is not None:
        open_position = {
            "entry": f"{state.open_position.entry}",
            "stop": f"{state.open_position.stop}",
            "target": f"{state.open_position.target}",
        }
    pending_order: dict[str, str] | None = None
    if state.pending_order is not None:
        pending_order = {
            "order_id": state.pending_order.order_id,
            "entry": f"{state.pending_order.entry}",
            "stop": f"{state.pending_order.stop}",
            "target": f"{state.pending_order.target}",
        }
    return {
        "run_id": state.run_id,
        "status": state.status.value,
        "last_candle_close_time": (
            state.last_candle_close_time.isoformat()
            if state.last_candle_close_time is not None
            else None
        ),
        "consecutive_losses": state.consecutive_losses,
        "placement_failures": state.placement_failures,
        "open_position": open_position,
        "pending_order": pending_order,
        "loop_error_count": state.loop_error_count,
        "stop_reason": state.stop_reason,
    }


def autopilot_state_from_dict(payload: Mapping[str, Any]) -> AutopilotState:
    last_candle_close_time = payload.get("last_candle_close_time")
    open_position = payload.get("open_position")
    pending_order = payload.get("pending_order")
    return AutopilotState(
        run_id=str(payload["run_id"]) if payload.get("run_id") else None,
        status=AutopilotRunStatus(str(payload["status"])),
        last_candle_close_time=(
            datetime.fromisoformat(str(last_candle_close_time))
            if last_candle_close_time
            else None
        ),
        consecutive_losses=int(payload.get("consecutive_losses", 0)),
        placement_failures=int(payload.get("placement_failures", 0)),
        open_position=(
            AutopilotOpenPosition(
                entry=Decimal(str(open_position["entry"])),
                stop=Decimal(str(open_position["stop"])),
                target=Decimal(str(open_position["target"])),
            )
            if isinstance(open_position, dict)
            else None
        ),
        pending_order=(
            AutopilotPendingOrder(
                order_id=str(pending_order["order_id"]),
                entry=Decimal(str(pending_order["entry"])),
                stop=Decimal(str(pending_order["stop"])),
                target=Decimal(str(pending_order["target"])),
            )
            if isinstance(pending_order, dict)
            else None
        ),
        loop_error_count=int(payload.get("loop_error_count", 0)),
        stop_reason=str(payload["stop_reason"]) if payload.get("stop_reason") else None,
    )


def autopilot_audit_record_to_dict(record: AutopilotAuditRecord) -> dict[str, Any]:
    return {
        "audit_id": record.audit_id,
        "phase": record.phase,
        "record_kind": record.record_kind,
        "operation": record.operation,
        "execution_mode": record.execution_mode,
        "status": record.status.value,
        "reason": record.reason,
        "run_id": record.run_id,
        "automated_placement": record.automated_placement,
        "started_at": record.started_at.isoformat(),
        "completed_at": record.completed_at.isoformat(),
        "duration_ms": record.duration_ms,
        "http_status_code": record.http_status_code,
        "response_size_bytes": record.response_size_bytes,
        "response_metadata": record.response_metadata,
    }


def autopilot_audit_record_from_dict(payload: Mapping[str, Any]) -> AutopilotAuditRecord:
    started_at = payload["started_at"]
    completed_at = payload["completed_at"]
    http_status_code = payload.get("http_status_code")
    response_size_bytes = payload.get("response_size_bytes")
    return AutopilotAuditRecord(
        audit_id=str(payload["audit_id"]),
        phase=str(payload["phase"]),
        record_kind=str(payload["record_kind"]),
        operation=str(payload["operation"]),
        execution_mode=str(payload["execution_mode"]),
        status=AutopilotAttemptStatus(str(payload["status"])),
        reason=str(payload["reason"]),
        run_id=str(payload["run_id"]) if payload.get("run_id") else None,
        automated_placement=bool(payload["automated_placement"]),
        started_at=datetime.fromisoformat(str(started_at)),
        completed_at=datetime.fromisoformat(str(completed_at)),
        duration_ms=int(payload["duration_ms"]),
        http_status_code=(
            int(http_status_code) if http_status_code is not None else None
        ),
        response_size_bytes=(
            int(response_size_bytes) if response_size_bytes is not None else None
        ),
        response_metadata=payload.get("response_metadata"),
    )


def _free_balance_from_snapshot(snapshot: dict[str, object], asset: str) -> Decimal:
    balances = snapshot.get("balances")
    if not isinstance(balances, list):
        return Decimal("0")
    for balance in balances:
        if not isinstance(balance, dict) or balance.get("asset") != asset:
            continue
        free = balance.get("free")
        if not isinstance(free, str):
            continue
        try:
            return Decimal(free)
        except InvalidOperation:
            return Decimal("0")
    return Decimal("0")


def _free_usdt_from_snapshot(snapshot: dict[str, object]) -> Decimal:
    return _free_balance_from_snapshot(snapshot, "USDT")


def _free_btc_from_snapshot(snapshot: dict[str, object]) -> Decimal:
    return _free_balance_from_snapshot(snapshot, "BTC")


def _default_autopilot_evaluate(
    *,
    settings: Settings,
    four_hour: TimeframeSnapshot,
    one_hour: TimeframeSnapshot,
    snapshot_source: str,
    evaluated_at: datetime,
) -> StrategySignalEvaluation:
    return evaluate_strategy_signal_preview(
        settings=settings,
        input_payload=StrategySignalEvaluationInput(four_hour=four_hour, one_hour=one_hour),
        snapshot_source=snapshot_source,
        evaluated_at=evaluated_at,
    )


class AutopilotRuntime:
    """AP-1..AP-10: 1h-close autopilot loop core (BUY placement only in this slice)."""

    def __init__(
        self,
        *,
        settings: Settings,
        runs: LocalRunRecordRepository,
        pause: LocalOperationalPauseRepository,
        audits: LocalAutopilotAuditRepository,
        state_repo: LocalAutopilotStateRepository,
        klines_audits_4h: LocalMarketDataAuditRepository,
        klines_audits_1h: LocalMarketDataAuditRepository,
        snapshot_audits: LocalSnapshotBuilderAuditRepository,
        approvals: LocalApprovalRepository,
        artifact_reviews: LocalArtifactReviewRepository,
        account_audits: LocalAuthenticatedReadOnlyAuditRepository,
        klines_transport: Callable[..., Awaitable[httpx.Response]] | None = None,
        order_transport: AutopilotOrderTransport | None = None,
        order_status_transport: AutopilotOrderTransport | None = None,
        account_transport: Callable[..., Awaitable[httpx.Response]] | None = None,
        evaluate: Callable[..., StrategySignalEvaluation] | None = None,
    ) -> None:
        self._settings = settings
        self._runs = runs
        self._pause = pause
        self._audits = audits
        self._state_repo = state_repo
        self._klines_audits_4h = klines_audits_4h
        self._klines_audits_1h = klines_audits_1h
        self._snapshot_audits = snapshot_audits
        self._approvals = approvals
        self._artifact_reviews = artifact_reviews
        self._account_audits = account_audits
        self._klines_transport = klines_transport
        self._order_transport = order_transport
        self._order_status_transport = (
            order_status_transport
            or order_transport
            or _default_autopilot_order_status_transport
        )
        self._account_transport = account_transport
        self._evaluate = evaluate or _default_autopilot_evaluate
        self._state = self._state_repo.get_state()

    def get_state(self) -> AutopilotState:
        return self._state

    def start(self) -> AutopilotState:
        """AP-1: unique run-id from the run record repository; second start rejected.

        REL-001: a disabled autopilot cannot be started (audited BLOCKED) so start
        never reports running without an executor behind it. RES-004: the open
        position / losses / placement failures from the persisted state are
        resumed instead of reset to fresh.
        """
        if self._settings.autopilot.enabled is False:
            now = datetime.now(UTC)
            record = self._audits.append(
                _build_audit_record(
                    settings=self._settings,
                    operation="start",
                    status=AutopilotAttemptStatus.BLOCKED,
                    reason="Autopilot runtime enablement is disabled",
                    run_id=self._state.run_id,
                    automated_placement=False,
                    started_at=now,
                    completed_at=now,
                    duration_ms=0,
                )
            )
            raise AutopilotRuntimeError(
                message="Autopilot runtime enablement is disabled",
                audit_record=record,
                audit_storage=self._audits.storage_status(),
                status_code=403,
            )
        state = self._state_repo.get_state()
        if state.status is AutopilotRunStatus.RUNNING:
            now = datetime.now(UTC)
            record = self._audits.append(
                _build_audit_record(
                    settings=self._settings,
                    operation="start",
                    status=AutopilotAttemptStatus.START_REJECTED,
                    reason=(
                        f"Autopilot runtime is already running (run_id={state.run_id})"
                    ),
                    run_id=state.run_id,
                    automated_placement=False,
                    started_at=now,
                    completed_at=now,
                    duration_ms=0,
                )
            )
            raise AutopilotRuntimeError(
                message=f"Autopilot runtime is already running (run_id={state.run_id})",
                audit_record=record,
                audit_storage=self._audits.storage_status(),
                status_code=409,
            )
        run_record = self._runs.start_run(
            workflow_type=WorkflowType.AUTOPILOT,
            config_payload={
                "execution_mode": self._settings.execution_mode,
                "candle_interval": self._settings.autopilot.candle_interval,
                "max_consecutive_losses": self._settings.autopilot.max_consecutive_losses,
                "max_placement_failures": self._settings.autopilot.max_placement_failures,
            },
            input_payload={"symbol": AUTOPILOT_ORDER_SYMBOL},
            provenance={"operator": "autopilot-runtime", "phase": AUTOPILOT_RUNTIME_PHASE},
        )
        self._state = AutopilotState(
            run_id=run_record.run_id,
            status=AutopilotRunStatus.RUNNING,
            last_candle_close_time=state.last_candle_close_time,
            consecutive_losses=state.consecutive_losses,
            placement_failures=state.placement_failures,
            open_position=state.open_position,
            pending_order=state.pending_order,
            loop_error_count=0,
            stop_reason=None,
        )
        self._state_repo.save(self._state)
        now = datetime.now(UTC)
        self._audits.append(
            _build_audit_record(
                settings=self._settings,
                operation="start",
                status=AutopilotAttemptStatus.STARTED,
                reason="Autopilot runtime started",
                run_id=self._state.run_id,
                automated_placement=False,
                started_at=now,
                completed_at=now,
                duration_ms=0,
            )
        )
        return self._state

    def recover_crashed_state(self) -> bool:
        """RES-003: deterministic crash recovery for a stale RUNNING state.

        Called at app startup before start(): marks the state stopped/failed with
        a crash-recovery audit record, fails the dangling run record, and lets the
        operator start cleanly. Never raises, so a stale state file cannot prevent
        the app from booting.
        """
        state = self._state_repo.get_state()
        if state.status is not AutopilotRunStatus.RUNNING:
            return False
        run_id = state.run_id
        if run_id is not None:
            try:
                self._runs.fail_run(run_id, error="crash_recovery")
            except ValueError:
                pass
        recovered = AutopilotState(
            run_id=run_id,
            status=AutopilotRunStatus.STOPPED,
            last_candle_close_time=state.last_candle_close_time,
            consecutive_losses=state.consecutive_losses,
            placement_failures=state.placement_failures,
            open_position=state.open_position,
            pending_order=state.pending_order,
            stop_reason="crash_recovery",
        )
        self._state = recovered
        self._state_repo.save(recovered)
        started_at = datetime.now(UTC)
        self._audits.append(
            _build_audit_record(
                settings=self._settings,
                operation="start",
                status=AutopilotAttemptStatus.KILLED,
                reason=f"crash_recovery: previous run left state running (run_id={run_id})",
                run_id=run_id,
                automated_placement=False,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
            )
        )
        return True

    def record_loop_error(self, exc: Exception) -> AutopilotState:
        """RES-006: record a loop cycle failure visibly: consecutive-error counter
        in the persisted state plus an audit record. The supervisor logs the
        exception and keeps looping with backoff."""
        state = self._state_repo.get_state()
        updated = replace(state, loop_error_count=state.loop_error_count + 1)
        self._state = updated
        self._state_repo.save(updated)
        started_at = datetime.now(UTC)
        status = (
            AutopilotAttemptStatus.HTTP_ERROR
            if isinstance(exc, AutopilotRuntimeError)
            else AutopilotAttemptStatus.NETWORK_ERROR
        )
        self._audits.append(
            _build_audit_record(
                settings=self._settings,
                operation="cycle",
                status=status,
                reason=f"loop cycle failed: {exc}",
                run_id=state.run_id,
                automated_placement=False,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
            )
        )
        return updated

    def reset_loop_error_count(self) -> AutopilotState:
        """RES-006: clear the consecutive loop error counter after a successful cycle."""
        state = self._state_repo.get_state()
        if state.loop_error_count == 0:
            return state
        updated = replace(state, loop_error_count=0)
        self._state = updated
        self._state_repo.save(updated)
        return updated

    def stop(self) -> AutopilotState:
        """AP-10: explicit stop -> succeeded run + audit; idempotent afterwards.

        Reads the PERSISTED state (read-through) so a stop issued against a shared
        runtime always preserves the latest position/losses/failures/pending order
        (RES-002/RES-004) instead of discarding fields from a stale in-memory view.
        """
        state = self._state_repo.get_state()
        if state.status is not AutopilotRunStatus.RUNNING:
            now = datetime.now(UTC)
            self._audits.append(
                _build_audit_record(
                    settings=self._settings,
                    operation="stop",
                    status=AutopilotAttemptStatus.ALREADY_STOPPED,
                    reason="Autopilot runtime is already stopped",
                    run_id=state.run_id,
                    automated_placement=False,
                    started_at=now,
                    completed_at=now,
                    duration_ms=0,
                )
            )
            self._state = state
            return state
        # A RUNNING state always carries a run id (set in start()); fail closed
        # instead of letting a None leak into the run record repository.
        run_id = state.run_id
        if run_id is None:
            raise RuntimeError(
                "Autopilot runtime is running without a run id; "
                "cannot complete the run record"
            )
        self._runs.complete_run(run_id)
        self._state = AutopilotState(
            run_id=run_id,
            status=AutopilotRunStatus.STOPPED,
            last_candle_close_time=state.last_candle_close_time,
            consecutive_losses=state.consecutive_losses,
            placement_failures=state.placement_failures,
            open_position=state.open_position,
            pending_order=state.pending_order,
            loop_error_count=state.loop_error_count,
            stop_reason="explicit",
        )
        self._state_repo.save(self._state)
        now = datetime.now(UTC)
        self._audits.append(
            _build_audit_record(
                settings=self._settings,
                operation="stop",
                status=AutopilotAttemptStatus.STOPPED,
                reason="Autopilot runtime stopped explicitly",
                run_id=self._state.run_id,
                automated_placement=False,
                started_at=now,
                completed_at=now,
                duration_ms=0,
            )
        )
        return self._state

    async def run_cycle(self, *, now: datetime | None = None) -> AutopilotCycleResult:
        """AP-2..AP-8: one 1h-close evaluation pass.

        Order: running gate -> kill kit (AP-5..AP-7) -> closed 1h candle check (AP-2)
        -> open-position exit check (AP-8) -> snapshot + evaluate -> BUY sizing from
        free USDT (AP-3) -> placement.
        """
        now = now or datetime.now(UTC)
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        # Read-through (U1): the loop always evaluates the PERSISTED state so an
        # endpoint stop/start (or pause kill) is observed within one poll cycle.
        state = self._state_repo.get_state()
        if state.status is not AutopilotRunStatus.RUNNING:
            started_at = datetime.now(UTC)
            record = self._audits.append(
                _build_audit_record(
                    settings=self._settings,
                    operation="cycle",
                    status=AutopilotAttemptStatus.BLOCKED,
                    reason="Autopilot runtime is not running; start it before running cycles",
                    run_id=state.run_id,
                    automated_placement=False,
                    started_at=started_at,
                    completed_at=started_at,
                    duration_ms=0,
                )
            )
            raise AutopilotRuntimeError(
                message="Autopilot runtime is not running; start it before running cycles",
                audit_record=record,
                audit_storage=self._audits.storage_status(),
                status_code=403,
            )
        self._state = state
        run_id = state.run_id
        if run_id is None:
            raise RuntimeError(
                "Autopilot runtime is running without a run id; "
                "cannot run a cycle"
            )
        kill_result = self._kill_if_required(state)
        if kill_result is not None:
            return kill_result
        pending_result = await self._reconcile_pending_order(state, run_id=run_id)
        if pending_result is not None:
            return pending_result
        # Reconciliation may have transitioned the state (pending -> position);
        # re-read so the rest of the cycle works on the persisted truth.
        state = self._state_repo.get_state()
        mode = self._settings.trading_mode
        setup_result = await fetch_klines(
            self._settings,
            audits=self._klines_audits_1h,
            operation=mode.setup_operation,
            transport=self._klines_transport,
            now=now,
        )
        context_result = await fetch_klines(
            self._settings,
            audits=self._klines_audits_4h,
            operation=mode.context_operation,
            transport=self._klines_transport,
            now=now,
        )
        # The cadence gate watches the SETUP close only (TFS-06/D10): a new
        # macro-context close (e.g. 1d in 4h mode) never triggers a cycle.
        latest_close = setup_result.klines[-1].close_time if setup_result.klines else None
        if (
            latest_close is not None
            and state.last_candle_close_time is not None
            and latest_close <= state.last_candle_close_time
        ):
            started_at = datetime.now(UTC)
            record = self._audits.append(
                _build_audit_record(
                    settings=self._settings,
                    operation="cycle",
                    status=AutopilotAttemptStatus.CYCLE_SKIPPED,
                    reason=(
                        f"no new closed {mode.setup_timeframe} candle since "
                        f"{state.last_candle_close_time.isoformat()}"
                    ),
                    run_id=run_id,
                    automated_placement=False,
                    started_at=started_at,
                    completed_at=started_at,
                    duration_ms=0,
                )
            )
            return AutopilotCycleResult(
                status=AutopilotAttemptStatus.CYCLE_SKIPPED, audit_record=record
            )
        if state.open_position is not None and setup_result.klines:
            exit_result = await self._evaluate_exit(
                state,
                run_id=run_id,
                latest_close=latest_close,
                latest_price=setup_result.klines[-1].close,
            )
            if exit_result is not None:
                return exit_result
        if state.open_position is not None:
            # RES-004: never overwrite an open position with a second BUY; the
            # position is either exited this candle or tracked until it is.
            return self._complete_cycle(
                state,
                run_id=run_id,
                latest_close=latest_close,
                cycle_started_at=datetime.now(UTC),
                reason="cycle completed without a BUY signal (open position already tracked)",
            )
        snapshot = build_snapshot(
            self._settings.snapshot_builder,
            list(context_result.klines),
            list(setup_result.klines),
            audits=self._snapshot_audits,
            now=now,
            mode=mode,
        )
        evaluation = self._evaluate(
            settings=self._settings,
            four_hour=snapshot.four_hour,
            one_hour=snapshot.one_hour,
            snapshot_source=AUTOPILOT_SNAPSHOT_SOURCE,
            evaluated_at=now,
        )
        cycle_started_at = datetime.now(UTC)
        if evaluation.state != "preview_ready" or not isinstance(
            evaluation.candidate_signal, dict
        ):
            return self._complete_cycle(
                state,
                run_id=run_id,
                latest_close=latest_close,
                cycle_started_at=cycle_started_at,
                reason=(
                    "cycle completed without a BUY signal "
                    f"(evaluation state={evaluation.state})"
                ),
            )
        candidate = evaluation.candidate_signal
        entry = str(candidate["entry"])
        stop = str(candidate["stop"])
        target = str(candidate["target"])
        try:
            entry_price = Decimal(entry)
        except InvalidOperation:
            entry_price = Decimal("0")
        if entry_price <= Decimal("0"):
            return self._complete_cycle(
                state,
                run_id=run_id,
                latest_close=latest_close,
                cycle_started_at=cycle_started_at,
                reason="cycle completed without a valid BUY entry price",
            )
        account_result = await run_authenticated_account_snapshot(
            self._settings,
            approvals=self._approvals,
            artifact_reviews=self._artifact_reviews,
            runs=self._runs,
            pause=self._pause,
            audits=self._account_audits,
            transport=self._account_transport,
        )
        free_usdt = _free_usdt_from_snapshot(account_result.snapshot)
        quantity = size_autopilot_buy_quantity(free_usdt, entry_price)
        if quantity <= Decimal("0"):
            updated = replace(state, last_candle_close_time=latest_close)
            self._state = updated
            self._state_repo.save(updated)
            record = self._audits.append(
                _build_audit_record(
                    settings=self._settings,
                    operation="cycle",
                    status=AutopilotAttemptStatus.INSUFFICIENT_FUNDS,
                    reason=(
                        f"insufficient free USDT ({free_usdt}) for autopilot BUY placement"
                    ),
                    run_id=run_id,
                    automated_placement=False,
                    started_at=cycle_started_at,
                    completed_at=datetime.now(UTC),
                    duration_ms=_duration_ms(cycle_started_at, datetime.now(UTC)),
                )
            )
            return AutopilotCycleResult(
                status=AutopilotAttemptStatus.INSUFFICIENT_FUNDS, audit_record=record
            )
        price_text = f"{entry_price.quantize(Decimal('0.01'), rounding=ROUND_DOWN):.2f}"
        try:
            order_result = await place_autopilot_order(
                self._settings,
                side="BUY",
                quantity=f"{quantity:.8f}",
                price=price_text,
                run_id=run_id,
                audits=self._audits,
                pause=self._pause,
                transport=self._order_transport,
            )
        except AutopilotRuntimeError as exc:
            return self._handle_placement_failure(
                state, run_id=run_id, latest_close=latest_close, error=exc
            )
        filled = order_result.exchange_status == "FILLED"
        updated = replace(
            state,
            last_candle_close_time=latest_close,
            placement_failures=0,
            open_position=(
                AutopilotOpenPosition(
                    entry=Decimal(entry),
                    stop=Decimal(stop),
                    target=Decimal(target),
                )
                if filled
                else None
            ),
            pending_order=(
                None
                if filled
                else AutopilotPendingOrder(
                    order_id=order_result.order_id or "",
                    entry=Decimal(entry),
                    stop=Decimal(stop),
                    target=Decimal(target),
                )
            ),
        )
        self._state = updated
        self._state_repo.save(updated)
        record = self._audits.append(
            _build_audit_record(
                settings=self._settings,
                operation="cycle",
                status=AutopilotAttemptStatus.CYCLE_COMPLETED,
                reason=(
                    "cycle completed after BUY placement"
                    if filled
                    else "cycle completed after BUY placement (pending fill)"
                ),
                run_id=run_id,
                automated_placement=False,
                started_at=cycle_started_at,
                completed_at=datetime.now(UTC),
                duration_ms=_duration_ms(cycle_started_at, datetime.now(UTC)),
            )
        )
        return AutopilotCycleResult(
            status=AutopilotAttemptStatus.CYCLE_COMPLETED,
            order_result=order_result,
            audit_record=record,
        )

    async def _evaluate_exit(
        self,
        state: AutopilotState,
        *,
        run_id: str,
        latest_close: datetime | None,
        latest_price: Decimal,
    ) -> AutopilotCycleResult | None:
        """AP-4/AP-8: exit evaluation for an open position (entry/stop/target).

        Stop hit -> SELL at stop price; target hit -> SELL at target price. The
        realized loss rule is "SELL price < entry": a stop exit below entry counts a
        consecutive loss, any exit at or above entry resets the loss streak. SELL is
        placed only when free BTC > 0 (AP-4), otherwise the cycle is audited as an
        exit skip. Returns None when no exit is triggered this candle.
        """
        open_position = state.open_position
        if open_position is None:
            return None
        if latest_price <= open_position.stop:
            exit_price = open_position.stop
        elif latest_price >= open_position.target:
            exit_price = open_position.target
        else:
            return None
        return await self._perform_exit(
            state,
            run_id=run_id,
            latest_close=latest_close,
            exit_price=exit_price,
        )

    async def _perform_exit(
        self,
        state: AutopilotState,
        *,
        run_id: str,
        latest_close: datetime | None,
        exit_price: Decimal,
    ) -> AutopilotCycleResult:
        started_at = datetime.now(UTC)
        account_result = await run_authenticated_account_snapshot(
            self._settings,
            approvals=self._approvals,
            artifact_reviews=self._artifact_reviews,
            runs=self._runs,
            pause=self._pause,
            audits=self._account_audits,
            transport=self._account_transport,
        )
        free_btc = _free_btc_from_snapshot(account_result.snapshot)
        quantity = size_autopilot_sell_quantity(free_btc, exit_price)
        if quantity <= Decimal("0"):
            updated = replace(state, last_candle_close_time=latest_close)
            self._state = updated
            self._state_repo.save(updated)
            record = self._audits.append(
                _build_audit_record(
                    settings=self._settings,
                    operation="cycle",
                    status=AutopilotAttemptStatus.EXIT_SKIPPED,
                    reason=(
                        f"SELL exit skipped: free BTC ({free_btc}) is below the sellable "
                        "minimum"
                    ),
                    run_id=run_id,
                    automated_placement=False,
                    started_at=started_at,
                    completed_at=datetime.now(UTC),
                    duration_ms=_duration_ms(started_at, datetime.now(UTC)),
                )
            )
            return AutopilotCycleResult(
                status=AutopilotAttemptStatus.EXIT_SKIPPED,
                audit_record=record,
                exit_skipped=True,
            )
        price_text = f"{exit_price.quantize(Decimal('0.01'), rounding=ROUND_DOWN):.2f}"
        try:
            order_result = await place_autopilot_order(
                self._settings,
                side="SELL",
                quantity=f"{quantity:.8f}",
                price=price_text,
                run_id=run_id,
                audits=self._audits,
                pause=self._pause,
                transport=self._order_transport,
            )
        except AutopilotRuntimeError as exc:
            return self._handle_placement_failure(
                state, run_id=run_id, latest_close=latest_close, error=exc
            )
        is_loss = exit_price < state.open_position.entry if state.open_position else False
        updated = replace(
            state,
            last_candle_close_time=latest_close,
            placement_failures=0,
            consecutive_losses=(
                state.consecutive_losses + 1 if is_loss else 0
            ),
            open_position=None,
        )
        self._state = updated
        self._state_repo.save(updated)
        record = self._audits.append(
            _build_audit_record(
                settings=self._settings,
                operation="cycle",
                status=AutopilotAttemptStatus.CYCLE_COMPLETED,
                reason=(
                    "cycle completed after SELL exit placement (realized loss)"
                    if is_loss
                    else "cycle completed after SELL exit placement (realized profit)"
                ),
                run_id=run_id,
                automated_placement=False,
                started_at=started_at,
                completed_at=datetime.now(UTC),
                duration_ms=_duration_ms(started_at, datetime.now(UTC)),
            )
        )
        return AutopilotCycleResult(
            status=AutopilotAttemptStatus.CYCLE_COMPLETED,
            order_result=order_result,
            audit_record=record,
            exit_placed=True,
        )

    def _complete_cycle(
        self,
        state: AutopilotState,
        *,
        run_id: str | None,
        latest_close: datetime | None,
        cycle_started_at: datetime,
        reason: str,
    ) -> AutopilotCycleResult:
        updated = replace(state, last_candle_close_time=latest_close)
        self._state = updated
        self._state_repo.save(updated)
        record = self._audits.append(
            _build_audit_record(
                settings=self._settings,
                operation="cycle",
                status=AutopilotAttemptStatus.CYCLE_COMPLETED,
                reason=reason,
                run_id=run_id,
                automated_placement=False,
                started_at=cycle_started_at,
                completed_at=datetime.now(UTC),
                duration_ms=_duration_ms(cycle_started_at, datetime.now(UTC)),
            )
        )
        return AutopilotCycleResult(
            status=AutopilotAttemptStatus.CYCLE_COMPLETED, audit_record=record
        )

    async def _reconcile_pending_order(
        self,
        state: AutopilotState,
        *,
        run_id: str,
    ) -> AutopilotCycleResult | None:
        """RES-004: order-status reconciliation for a pending BUY.

        Fetches the exchange status of the tracked pending order each cycle:
        FILLED -> the position opens (entry/stop/target from the order), terminal
        statuses (CANCELED/EXPIRED/REJECTED) drop the pending order so a fresh BUY
        can be placed, and anything else keeps the pending order and blocks a new
        BUY (BUY_SKIPPED). A fetch failure (signing/network/HTTP) is audited with
        the specific status and the pending order stays blocked-open for the next
        cycle (fail closed).
        """
        pending_order = state.pending_order
        if pending_order is None:
            return None
        started_at = datetime.now(UTC)
        try:
            request_url, headers = await _build_signed_request_url(
                self._settings,
                endpoint_path=AUTOPILOT_ORDER_ENDPOINT_PATH,
                params=[
                    ("symbol", AUTOPILOT_ORDER_SYMBOL),
                    ("orderId", pending_order.order_id),
                    ("recvWindow", str(self._settings.autopilot.recv_window_ms)),
                    ("timestamp", str(int(datetime.now(UTC).timestamp() * 1000))),
                ],
            )
            response = await self._order_status_transport(
                request_url, headers, self._settings.autopilot.timeout_seconds
            )
        except ManualTestnetOrderSigningError as exc:
            return self._pending_reconciliation_failure(
                state,
                run_id=run_id,
                status=AutopilotAttemptStatus.SIGNING_ERROR,
                reason=str(exc),
                started_at=started_at,
            )
        except httpx.TimeoutException as exc:
            return self._pending_reconciliation_failure(
                state,
                run_id=run_id,
                status=AutopilotAttemptStatus.TIMEOUT,
                reason=f"pending order status fetch timed out: {exc}",
                started_at=started_at,
            )
        except httpx.HTTPError as exc:
            return self._pending_reconciliation_failure(
                state,
                run_id=run_id,
                status=AutopilotAttemptStatus.NETWORK_ERROR,
                reason=f"pending order status fetch failed with a network error: {exc}",
                started_at=started_at,
            )
        if response.status_code // 100 != 2:
            return self._pending_reconciliation_failure(
                state,
                run_id=run_id,
                status=AutopilotAttemptStatus.HTTP_ERROR,
                reason=(
                    "pending order status fetch returned a non-success HTTP status "
                    f"({response.status_code})"
                ),
                started_at=started_at,
            )
        try:
            payload = response.json()
        except (ValueError, TypeError):
            payload = None
        exchange_status = payload.get("status") if isinstance(payload, dict) else None
        if exchange_status == "FILLED":
            updated = replace(
                state,
                pending_order=None,
                open_position=AutopilotOpenPosition(
                    entry=pending_order.entry,
                    stop=pending_order.stop,
                    target=pending_order.target,
                ),
            )
            self._state = updated
            self._state_repo.save(updated)
            completed_at = datetime.now(UTC)
            record = self._audits.append(
                _build_audit_record(
                    settings=self._settings,
                    operation="cycle",
                    status=AutopilotAttemptStatus.CYCLE_COMPLETED,
                    reason=f"pending BUY {pending_order.order_id} filled; position opened",
                    run_id=run_id,
                    automated_placement=False,
                    started_at=started_at,
                    completed_at=completed_at,
                    duration_ms=_duration_ms(started_at, completed_at),
                )
            )
            return None
        if exchange_status in {"CANCELED", "EXPIRED", "REJECTED"}:
            updated = replace(state, pending_order=None)
            self._state = updated
            self._state_repo.save(updated)
            completed_at = datetime.now(UTC)
            record = self._audits.append(
                _build_audit_record(
                    settings=self._settings,
                    operation="cycle",
                    status=AutopilotAttemptStatus.CYCLE_COMPLETED,
                    reason=(
                        f"pending BUY {pending_order.order_id} reached terminal status "
                        f"{exchange_status}; dropped"
                    ),
                    run_id=run_id,
                    automated_placement=False,
                    started_at=started_at,
                    completed_at=completed_at,
                    duration_ms=_duration_ms(started_at, completed_at),
                )
            )
            return None
        completed_at = datetime.now(UTC)
        record = self._audits.append(
            _build_audit_record(
                settings=self._settings,
                operation="cycle",
                status=AutopilotAttemptStatus.BUY_SKIPPED,
                reason=(
                    f"pending BUY {pending_order.order_id} not filled yet "
                    f"(status={exchange_status}); no new BUY placed"
                ),
                run_id=run_id,
                automated_placement=False,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
            )
        )
        return AutopilotCycleResult(
            status=AutopilotAttemptStatus.BUY_SKIPPED, audit_record=record
        )

    def _pending_reconciliation_failure(
        self,
        state: AutopilotState,
        *,
        run_id: str,
        status: AutopilotAttemptStatus,
        reason: str,
        started_at: datetime,
    ) -> AutopilotCycleResult:
        """Fail closed: a pending order whose status cannot be determined blocks a
        new BUY this cycle; the pending order is kept for the next cycle."""
        record = self._audits.append(
            _build_audit_record(
                settings=self._settings,
                operation="cycle",
                status=status,
                reason=reason,
                run_id=run_id,
                automated_placement=False,
                started_at=started_at,
                completed_at=datetime.now(UTC),
                duration_ms=_duration_ms(started_at, datetime.now(UTC)),
            )
        )
        return AutopilotCycleResult(status=status, audit_record=record)

    def _kill_if_required(self, state: AutopilotState) -> AutopilotCycleResult | None:
        pause_state = self._pause.get_state()
        if pause_state.paused:
            return self._kill(
                state,
                stop_reason="manual_pause",
                reason_detail=pause_state.reason or "operator pause",
            )
        if state.consecutive_losses >= self._settings.autopilot.max_consecutive_losses:
            return self._kill(
                state,
                stop_reason="max_consecutive_losses",
                reason_detail=f"{state.consecutive_losses} consecutive losses reached",
            )
        if state.placement_failures >= self._settings.autopilot.max_placement_failures:
            return self._kill(
                state,
                stop_reason="max_placement_failures",
                reason_detail=f"{state.placement_failures} placement failures reached",
            )
        return None

    def _kill(
        self,
        state: AutopilotState,
        *,
        stop_reason: str,
        reason_detail: str,
    ) -> AutopilotCycleResult:
        """AP-5..AP-7: self-stop + failed run record + KILLED audit."""
        run_id = state.run_id or self._state.run_id
        if run_id is not None:
            try:
                self._runs.fail_run(run_id, error=stop_reason)
            except ValueError:
                pass
        stopped = AutopilotState(
            run_id=run_id,
            status=AutopilotRunStatus.STOPPED,
            last_candle_close_time=state.last_candle_close_time,
            consecutive_losses=state.consecutive_losses,
            placement_failures=state.placement_failures,
            open_position=state.open_position,
            pending_order=state.pending_order,
            loop_error_count=state.loop_error_count,
            stop_reason=stop_reason,
        )
        self._state = stopped
        self._state_repo.save(stopped)
        started_at = datetime.now(UTC)
        record = self._audits.append(
            _build_audit_record(
                settings=self._settings,
                operation="cycle",
                status=AutopilotAttemptStatus.KILLED,
                reason=f"{stop_reason} kill: {reason_detail}",
                run_id=run_id,
                automated_placement=False,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
            )
        )
        return AutopilotCycleResult(status=AutopilotAttemptStatus.KILLED, audit_record=record)

    def _handle_placement_failure(
        self,
        state: AutopilotState,
        *,
        run_id: str | None,
        latest_close: datetime | None,
        error: AutopilotRuntimeError,
    ) -> AutopilotCycleResult:
        placement_failures = state.placement_failures + 1
        if placement_failures >= self._settings.autopilot.max_placement_failures:
            return self._kill(
                replace(state, placement_failures=placement_failures),
                stop_reason="max_placement_failures",
                reason_detail=(
                    f"{placement_failures} placement failures reached; last error: {error}"
                ),
            )
        updated = replace(
            state,
            placement_failures=placement_failures,
            last_candle_close_time=latest_close,
        )
        self._state = updated
        self._state_repo.save(updated)
        started_at = datetime.now(UTC)
        record = self._audits.append(
            _build_audit_record(
                settings=self._settings,
                operation="cycle",
                status=AutopilotAttemptStatus.ORDER_FAILED,
                reason=(
                    f"order placement failed ({placement_failures}/"
                    f"{self._settings.autopilot.max_placement_failures}): {error}"
                ),
                run_id=run_id,
                automated_placement=False,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
            )
        )
        return AutopilotCycleResult(status=AutopilotAttemptStatus.ORDER_FAILED, audit_record=record)


async def place_autopilot_order(
    settings: Settings,
    *,
    side: str,
    quantity: str,
    price: str,
    run_id: str,
    audits: LocalAutopilotAuditRepository,
    pause: LocalOperationalPauseRepository,
    transport: AutopilotOrderTransport | None = None,
    server_time_transport: ServerTimeTransport | None = None,
) -> AutopilotOrderResult:
    """AP-3/SI-1/SI-2: fail-closed automated BUY placement with full audit trail.

    SI-2 caps are validated before any signed request is built; the testnet-only
    gate (SI-1) blocks any other execution mode before validation.
    """
    operation = "order_sell" if side == "SELL" else "order_place"
    started_at = datetime.now(UTC)
    blocked_reason = _autopilot_blocked_reason(settings, pause)
    validation_error = _validate_autopilot_order(
        symbol=AUTOPILOT_ORDER_SYMBOL,
        side=side,
        order_type=AUTOPILOT_ORDER_TYPE,
        time_in_force=AUTOPILOT_ORDER_TIME_IN_FORCE,
        quantity=quantity,
        price=price,
    )
    if blocked_reason is None:
        blocked_reason = validation_error
    if blocked_reason is not None:
        rejected = validation_error is not None and blocked_reason == validation_error
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=(
                    AutopilotAttemptStatus.REJECTED
                    if rejected
                    else AutopilotAttemptStatus.BLOCKED
                ),
                reason=blocked_reason,
                run_id=run_id,
                automated_placement=True,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
            )
        )
        raise AutopilotRuntimeError(
            message=blocked_reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=422 if rejected else 403,
        )
    try:
        request_url, headers = await _build_signed_request_url(
            settings,
            endpoint_path=AUTOPILOT_ORDER_ENDPOINT_PATH,
            params=_autopilot_order_params(
                settings, side=side, quantity=quantity, price=price
            ),
            server_time_transport=server_time_transport,
        )
    except ManualTestnetOrderSigningError as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=AutopilotAttemptStatus.SIGNING_ERROR,
                reason=str(exc),
                run_id=run_id,
                automated_placement=True,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
            )
        )
        raise AutopilotRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=422,
        ) from exc
    transport_fn = transport or _default_autopilot_order_transport
    try:
        response = await transport_fn(request_url, headers, settings.autopilot.timeout_seconds)
    except httpx.TimeoutException as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=AutopilotAttemptStatus.TIMEOUT,
                reason="Autopilot order placement timed out and failed closed",
                run_id=run_id,
                automated_placement=True,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
            )
        )
        raise AutopilotRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=504,
        ) from exc
    except httpx.HTTPError as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=AutopilotAttemptStatus.NETWORK_ERROR,
                reason="Autopilot order placement failed with a network error",
                run_id=run_id,
                automated_placement=True,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
            )
        )
        raise AutopilotRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        ) from exc
    completed_at = datetime.now(UTC)
    duration_ms = _duration_ms(started_at, completed_at)
    response_size_bytes = len(response.content)
    if response.status_code in {401, 403}:
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=AutopilotAttemptStatus.AUTH_FAILURE,
                reason="Autopilot order placement returned an authentication or signature failure",
                run_id=run_id,
                automated_placement=True,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                http_status_code=response.status_code,
                response_size_bytes=response_size_bytes,
            )
        )
        raise AutopilotRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        )
    if response.status_code // 100 != 2:
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=AutopilotAttemptStatus.HTTP_ERROR,
                reason="Autopilot order placement returned a non-success HTTP status",
                run_id=run_id,
                automated_placement=True,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                http_status_code=response.status_code,
                response_size_bytes=response_size_bytes,
            )
        )
        raise AutopilotRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        )
    order_id, exchange_status = _extract_order_identity(response)
    record = audits.append(
        _build_audit_record(
            settings=settings,
            operation=operation,
            status=AutopilotAttemptStatus.SUCCEEDED,
            reason="Autopilot order placement succeeded",
            run_id=run_id,
            automated_placement=True,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            http_status_code=response.status_code,
            response_size_bytes=response_size_bytes,
            response_metadata={
                "symbol": AUTOPILOT_ORDER_SYMBOL,
                "side": side,
                "type": AUTOPILOT_ORDER_TYPE,
                "exchange_status": exchange_status,
                "order_id": order_id,
            },
        )
    )
    return AutopilotOrderResult(
        operation=operation,
        status=AutopilotAttemptStatus.SUCCEEDED,
        audit_record=record,
        audit_storage=audits.storage_status(),
        order_id=order_id,
        exchange_status=exchange_status,
    )


def _extract_order_identity(response: httpx.Response) -> tuple[str | None, str | None]:
    try:
        payload = response.json()
    except (ValueError, TypeError):
        return None, None
    if not isinstance(payload, dict):
        return None, None
    order_id = payload.get("orderId")
    exchange_status = payload.get("status")
    return (
        str(order_id) if order_id is not None else None,
        str(exchange_status) if exchange_status is not None else None,
    )


def build_autopilot_runtime(settings: Settings) -> AutopilotRuntime:
    """UI-1/T26: construct the autopilot runtime from settings-owned repository paths.

    Shared by the app lifespan (D2 background loop) and the operator control
    endpoints so both observe the same persisted state.
    """
    return AutopilotRuntime(
        settings=settings,
        runs=LocalRunRecordRepository(settings.run_records_file),
        pause=LocalOperationalPauseRepository(settings.operational_pause_file),
        audits=LocalAutopilotAuditRepository(settings.autopilot_audit_file),
        state_repo=LocalAutopilotStateRepository(settings.autopilot_state_file),
        klines_audits_4h=LocalMarketDataAuditRepository(settings.market_data_audit_file),
        klines_audits_1h=LocalMarketDataAuditRepository(settings.market_data_audit_file),
        snapshot_audits=LocalSnapshotBuilderAuditRepository(
            settings.snapshot_builder_audit_file
        ),
        approvals=LocalApprovalRepository(settings.operator_approvals_file),
        artifact_reviews=LocalArtifactReviewRepository(settings.artifact_reviews_file),
        account_audits=LocalAuthenticatedReadOnlyAuditRepository(
            settings.authenticated_read_only_audit_file
        ),
    )
