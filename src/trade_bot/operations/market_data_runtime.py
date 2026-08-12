from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from trade_bot.core.config import BINANCE_SPOT_TESTNET_BASE_URL, Settings

MARKET_DATA_RUNTIME_PHASE = "phase_43_market_autopilot_market_data"
MARKET_DATA_RUNTIME_AUDIT_KIND = "binance_spot_testnet_market_data_klines"
MARKET_DATA_KLINES_ENDPOINT_PATH = "/api/v3/klines"
MARKET_DATA_OPERATIONS: dict[str, str] = {
    # Timeframe-selector modes (TFS-03/D4): setup+context pair per mode.
    "klines_5m": "5m",
    "klines_1h": "1h",
    "klines_4h": "4h",
    "klines_1d": "1d",
}


class MarketDataAttemptStatus(StrEnum):
    SUCCEEDED = "succeeded"
    BLOCKED = "blocked"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    NETWORK_ERROR = "network_error"
    HTTP_ERROR = "http_error"
    MAPPING_ERROR = "mapping_error"


@dataclass(frozen=True)
class ClosedKline:
    opened_at: datetime
    close_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


@dataclass(frozen=True)
class MarketDataAuditRecord:
    audit_id: str
    phase: str
    record_kind: str
    operation: str
    symbol: str
    interval: str
    endpoint_host: str
    endpoint_path: str
    execution_mode: str
    status: MarketDataAttemptStatus
    reason: str
    market_data_runtime_enabled: bool
    timeout_seconds: float
    minimum_interval_seconds: float
    started_at: datetime
    completed_at: datetime
    duration_ms: int
    http_status_code: int | None = None
    response_size_bytes: int | None = None
    kline_count: int | None = None
    response_metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class MarketDataFetchResult:
    operation: str
    symbol: str
    interval: str
    status: MarketDataAttemptStatus
    klines: tuple[ClosedKline, ...]
    audit_record: MarketDataAuditRecord
    audit_storage: dict[str, object] | None = None


class MarketDataRuntimeError(RuntimeError):
    def __init__(
        self,
        *,
        message: str,
        audit_record: MarketDataAuditRecord,
        status_code: int,
        audit_storage: dict[str, object] | None = None,
    ) -> None:
        self.audit_record = audit_record
        self.audit_storage = audit_storage
        self.status_code = status_code
        super().__init__(message)


KlinesTransport = Callable[[str, float], Awaitable[httpx.Response]]


class LocalMarketDataAuditRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._records: list[MarketDataAuditRecord] = []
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
                    market_data_audit_record_from_dict(json.loads(line))
                    for line in self.path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
            except (OSError, ValueError, TypeError) as exc:
                self._quarantine_unreadable_store(exc)
        self._load_fallback_records()

    def append(self, record: MarketDataAuditRecord) -> MarketDataAuditRecord:
        # RES-005: merge file records before appending so multiple repository
        # instances over the same file (the autopilot 4h/1h fetches) never clobber
        # each other's audit trail.
        self._merge_file_records()
        self._records.append(record)
        try:
            self._persist(record)
        except (OSError, ValueError, TypeError) as exc:
            self._capture_persist_failure(record, exc)
        else:
            self._clear_persist_failure_artifacts()
            self._clear_degraded_state()
        return record

    def _merge_file_records(self) -> None:
        """Re-read the audit file and adopt records this instance has not seen.

        Both the in-memory list and the file stay canonical: a record written by
        another instance is merged (deduped by audit_id) before the next persist,
        so the file never loses a previously written record.
        """
        if self.path is None or not self.path.exists():
            return
        known_ids = {item.audit_id for item in self._records}
        try:
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                parsed = market_data_audit_record_from_dict(json.loads(line))
                if parsed.audit_id not in known_ids:
                    self._records.append(parsed)
                    known_ids.add(parsed.audit_id)
        except (OSError, ValueError, TypeError, KeyError):
            # Corruption is already surfaced through the load/quarantine path in
            # __init__; a merge read failure must never break an append.
            return

    def list_records(self) -> tuple[MarketDataAuditRecord, ...]:
        return tuple(self._records)

    def latest_record(self) -> MarketDataAuditRecord | None:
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

    def _persist(self, record: MarketDataAuditRecord) -> None:
        del record
        if self.path is None:
            return
        if self._storage_blocked:
            msg = "audit store recovery is blocked until the quarantined corrupt file is reviewed"
            raise OSError(msg)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(
            json.dumps(market_data_audit_record_to_dict(item), sort_keys=True)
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
            self._mark_degraded(f"audit store recovery metadata load failed: {exc}")
            return
        recovery_kind = payload.get("recovery_kind")
        recovery_reason = payload.get("recovery_reason")
        quarantine_path = payload.get("quarantine_path")
        fallback_sink_path = payload.get("fallback_sink_path")
        if not isinstance(recovery_reason, str):
            self._mark_degraded("audit store recovery metadata is invalid")
            return
        self._recovery_required = True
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
        record: MarketDataAuditRecord,
        exc: OSError | ValueError | TypeError,
    ) -> None:
        reason = f"audit store persist failed: {exc}"
        self._recovery_required = True
        self._recovery_kind = "persist_failure"
        self._fallback_sink_path = None
        fallback_note = "fallback sink unavailable"
        fallback_path = self._fallback_sink_file_path()
        if fallback_path is not None:
            try:
                fallback_path.parent.mkdir(parents=True, exist_ok=True)
                with fallback_path.open("a", encoding="utf-8") as sink:
                    sink.write(json.dumps(market_data_audit_record_to_dict(record), sort_keys=True))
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
                market_data_audit_record_from_dict(json.loads(line))
                for line in fallback_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        except (OSError, ValueError, TypeError) as exc:
            self._recovery_required = True
            self._recovery_kind = self._recovery_kind or "persist_failure"
            self._fallback_sink_path = str(fallback_path)
            self._recovery_reason = f"audit store fallback sink load failed: {exc}"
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
                    f"audit store persist failed previously; {len(fallback_records)} record(s) "
                    f"remain in fallback sink {fallback_path}; operator review required"
                )
            self._mark_degraded(self._recovery_reason)

    def _quarantine_unreadable_store(self, exc: OSError | ValueError | TypeError) -> None:
        if self.path is None:
            self._mark_degraded(f"audit store load failed: {exc}")
            return
        reason = f"audit store load failed: {exc}"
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


async def fetch_klines(
    settings: Settings,
    *,
    audits: LocalMarketDataAuditRepository,
    operation: str = "klines_4h",
    transport: KlinesTransport | None = None,
    now: datetime | None = None,
) -> MarketDataFetchResult:
    runtime_settings = settings.market_data_runtime
    interval = MARKET_DATA_OPERATIONS.get(operation)
    endpoint_path = MARKET_DATA_KLINES_ENDPOINT_PATH
    host = urlparse(BINANCE_SPOT_TESTNET_BASE_URL).netloc.lower()
    symbol = runtime_settings.symbol
    fetched_at = now if now is not None else datetime.now(UTC)
    if fetched_at.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if interval is None:
        interval = "unknown"

    blocked_reason = _blocked_reason(settings=settings, operation=operation, host=host)
    if blocked_reason is not None:
        blocked_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                symbol=symbol,
                interval=interval,
                host=host,
                endpoint_path=endpoint_path,
                status=MarketDataAttemptStatus.BLOCKED,
                reason=blocked_reason,
                started_at=blocked_at,
                completed_at=blocked_at,
                duration_ms=0,
            )
        )
        raise MarketDataRuntimeError(
            message=blocked_reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=403,
        )

    if _is_rate_limited(
        audits.latest_record(),
        runtime_settings.minimum_interval_seconds,
        datetime.now(UTC),
    ):
        rate_limited_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                symbol=symbol,
                interval=interval,
                host=host,
                endpoint_path=endpoint_path,
                status=MarketDataAttemptStatus.RATE_LIMITED,
                reason=(
                    f"Market data {operation} is locally rate-limited; wait for the "
                    "minimum interval before retrying"
                ),
                started_at=rate_limited_at,
                completed_at=rate_limited_at,
                duration_ms=0,
            )
        )
        raise MarketDataRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=429,
        )

    query = urlencode(
        {
            "symbol": symbol,
            "interval": interval,
            "limit": runtime_settings.kline_limit,
        }
    )
    endpoint_url = f"{BINANCE_SPOT_TESTNET_BASE_URL}{endpoint_path}?{query}"
    started_at = datetime.now(UTC)
    transport_fn = transport or _default_klines_transport
    try:
        response = await transport_fn(endpoint_url, runtime_settings.timeout_seconds)
    except httpx.TimeoutException as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                symbol=symbol,
                interval=interval,
                host=host,
                endpoint_path=endpoint_path,
                status=MarketDataAttemptStatus.TIMEOUT,
                reason=f"Market data {operation} timed out and failed closed",
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
            )
        )
        raise MarketDataRuntimeError(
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
                symbol=symbol,
                interval=interval,
                host=host,
                endpoint_path=endpoint_path,
                status=MarketDataAttemptStatus.NETWORK_ERROR,
                reason=f"Market data {operation} failed with a network error",
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
            )
        )
        raise MarketDataRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        ) from exc

    completed_at = datetime.now(UTC)
    duration_ms = _duration_ms(started_at, completed_at)
    if response.status_code // 100 != 2:
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                symbol=symbol,
                interval=interval,
                host=host,
                endpoint_path=endpoint_path,
                status=MarketDataAttemptStatus.HTTP_ERROR,
                reason=f"Market data {operation} returned a non-success HTTP status",
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                http_status_code=response.status_code,
                response_size_bytes=len(response.content),
            )
        )
        raise MarketDataRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        )

    try:
        closed_klines = _closed_klines_from_response(
            response,
            cutoff=fetched_at,
            minimum_klines=_minimum_klines_for(settings=settings, operation=operation),
        )
    except ValueError as exc:
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                symbol=symbol,
                interval=interval,
                host=host,
                endpoint_path=endpoint_path,
                status=MarketDataAttemptStatus.MAPPING_ERROR,
                reason=str(exc),
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                http_status_code=response.status_code,
                response_size_bytes=len(response.content),
                kline_count=_response_row_count(response),
            )
        )
        raise MarketDataRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        ) from exc

    record = audits.append(
        _build_audit_record(
            settings=settings,
            operation=operation,
            symbol=symbol,
            interval=interval,
            host=host,
            endpoint_path=endpoint_path,
            status=MarketDataAttemptStatus.SUCCEEDED,
            reason=f"Market data {operation} succeeded with closed candles only",
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            http_status_code=response.status_code,
            response_size_bytes=len(response.content),
            kline_count=len(closed_klines),
            response_metadata=(
                {
                    "first_open_time": closed_klines[0].opened_at.isoformat(),
                    "last_close_time": closed_klines[-1].close_time.isoformat(),
                }
                if closed_klines
                else None
            ),
        )
    )
    return MarketDataFetchResult(
        operation=operation,
        symbol=symbol,
        interval=interval,
        status=MarketDataAttemptStatus.SUCCEEDED,
        klines=tuple(closed_klines),
        audit_record=record,
        audit_storage=audits.storage_status(),
    )


def market_data_audit_record_to_dict(record: MarketDataAuditRecord) -> dict[str, Any]:
    return {
        "audit_id": record.audit_id,
        "phase": record.phase,
        "record_kind": record.record_kind,
        "operation": record.operation,
        "symbol": record.symbol,
        "interval": record.interval,
        "endpoint_host": record.endpoint_host,
        "endpoint_path": record.endpoint_path,
        "execution_mode": record.execution_mode,
        "status": record.status.value,
        "reason": record.reason,
        "market_data_runtime_enabled": record.market_data_runtime_enabled,
        "timeout_seconds": record.timeout_seconds,
        "minimum_interval_seconds": record.minimum_interval_seconds,
        "started_at": record.started_at.isoformat(),
        "completed_at": record.completed_at.isoformat(),
        "duration_ms": record.duration_ms,
        "http_status_code": record.http_status_code,
        "response_size_bytes": record.response_size_bytes,
        "kline_count": record.kline_count,
        "response_metadata": record.response_metadata,
    }


def market_data_audit_record_from_dict(payload: dict[str, Any]) -> MarketDataAuditRecord:
    return MarketDataAuditRecord(
        audit_id=str(payload["audit_id"]),
        phase=str(payload["phase"]),
        record_kind=str(payload["record_kind"]),
        operation=str(payload["operation"]),
        symbol=str(payload["symbol"]),
        interval=str(payload["interval"]),
        endpoint_host=str(payload["endpoint_host"]),
        endpoint_path=str(payload["endpoint_path"]),
        execution_mode=str(payload["execution_mode"]),
        status=MarketDataAttemptStatus(str(payload["status"])),
        reason=str(payload["reason"]),
        market_data_runtime_enabled=bool(payload["market_data_runtime_enabled"]),
        timeout_seconds=float(payload["timeout_seconds"]),
        minimum_interval_seconds=float(payload["minimum_interval_seconds"]),
        started_at=datetime.fromisoformat(str(payload["started_at"])),
        completed_at=datetime.fromisoformat(str(payload["completed_at"])),
        duration_ms=int(payload["duration_ms"]),
        http_status_code=(
            int(payload["http_status_code"])
            if payload.get("http_status_code") is not None
            else None
        ),
        response_size_bytes=(
            int(payload["response_size_bytes"])
            if payload.get("response_size_bytes") is not None
            else None
        ),
        kline_count=(
            int(payload["kline_count"]) if payload.get("kline_count") is not None else None
        ),
        response_metadata=(
            dict(payload["response_metadata"])
            if isinstance(payload.get("response_metadata"), dict)
            else None
        ),
    )


async def _default_klines_transport(url: str, timeout_seconds: float) -> httpx.Response:
    async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
        return await client.get(url)


def _blocked_reason(
    *,
    settings: Settings,
    operation: str,
    host: str,
) -> str | None:
    if settings.market_data_runtime.enabled is False:
        return "Market data runtime enablement is disabled"
    available_operations = settings.market_data_runtime.available_operations or ()
    if operation not in available_operations:
        return f"Market data {operation} is not in the approved Phase 43 allowlist"
    if settings.execution_mode != "testnet":
        return f"Market data {operation} requires EXECUTION_MODE=testnet"
    if (
        host != "testnet.binance.vision"
        or settings.binance_base_url != BINANCE_SPOT_TESTNET_BASE_URL
    ):
        return (
            f"Market data {operation} requires the exact bounded Binance spot "
            "testnet base URL"
        )
    return None


def _is_rate_limited(
    latest_record: MarketDataAuditRecord | None,
    minimum_interval_seconds: float,
    now: datetime,
) -> bool:
    if latest_record is None:
        return False
    threshold = latest_record.completed_at + timedelta(seconds=minimum_interval_seconds)
    return now < threshold


def _build_audit_record(
    *,
    settings: Settings,
    operation: str,
    symbol: str,
    interval: str,
    host: str,
    endpoint_path: str,
    status: MarketDataAttemptStatus,
    reason: str,
    started_at: datetime,
    completed_at: datetime,
    duration_ms: int,
    http_status_code: int | None = None,
    response_size_bytes: int | None = None,
    kline_count: int | None = None,
    response_metadata: dict[str, Any] | None = None,
) -> MarketDataAuditRecord:
    return MarketDataAuditRecord(
        audit_id=f"market-data-{started_at.timestamp():.6f}",
        phase=MARKET_DATA_RUNTIME_PHASE,
        record_kind=MARKET_DATA_RUNTIME_AUDIT_KIND,
        operation=operation,
        symbol=symbol,
        interval=interval,
        endpoint_host=host,
        endpoint_path=endpoint_path,
        execution_mode=settings.execution_mode,
        status=status,
        reason=reason,
        market_data_runtime_enabled=settings.market_data_runtime.enabled,
        timeout_seconds=settings.market_data_runtime.timeout_seconds,
        minimum_interval_seconds=settings.market_data_runtime.minimum_interval_seconds,
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=duration_ms,
        http_status_code=http_status_code,
        response_size_bytes=response_size_bytes,
        kline_count=kline_count,
        response_metadata=response_metadata,
    )


def _duration_ms(started_at: datetime, completed_at: datetime) -> int:
    return max(0, int((completed_at - started_at).total_seconds() * 1000))


def _response_row_count(response: httpx.Response) -> int | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    return len(payload) if isinstance(payload, list) else None


def _minimum_klines_for(*, settings: Settings, operation: str) -> int | None:
    """Per-operation warmup floor from the active trading mode (TFS-03/D8).

    The setup operation requires the setup warmup floor; the context
    operation requires the context floor when the mode defines one (the
    4h mode has no context floor). The bounded runtime setting remains
    the fallback for any other operation.
    """
    mode = settings.trading_mode
    if operation == mode.setup_operation:
        return mode.setup_warmup_floor
    if operation == mode.context_operation:
        return mode.context_minimum_klines
    return settings.market_data_runtime.minimum_klines


def _closed_klines_from_response(
    response: httpx.Response,
    *,
    cutoff: datetime,
    minimum_klines: int | None,
) -> list[ClosedKline]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError("Market data klines returned an invalid JSON payload") from exc
    if not isinstance(payload, list):
        raise ValueError("Market data klines returned a non-list payload")

    parsed: list[ClosedKline] = []
    for row in payload:
        if not isinstance(row, list) or len(row) < 6:
            raise ValueError("Market data klines returned an invalid kline row")
        try:
            opened_at = _epoch_ms_to_utc(row[0])
            close_time = _epoch_ms_to_utc(row[6])
            kline = ClosedKline(
                opened_at=opened_at,
                close_time=close_time,
                open=_decimal_from_row(row[1]),
                high=_decimal_from_row(row[2]),
                low=_decimal_from_row(row[3]),
                close=_decimal_from_row(row[4]),
                volume=_decimal_from_row(row[5]),
            )
        except (IndexError, InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError("Market data klines returned a malformed kline row") from exc
        if kline.high < kline.low:
            raise ValueError("Market data klines returned a kline with high below low")
        if close_time <= cutoff:
            parsed.append(kline)

    if minimum_klines is not None and len(parsed) < minimum_klines:
        raise ValueError(
            f"Market data klines returned insufficient closed candles ({len(parsed)}); "
            f"at least {minimum_klines} are required"
        )
    return sorted(parsed, key=lambda kline: kline.opened_at)


def _epoch_ms_to_utc(epoch_ms: object) -> datetime:
    if not isinstance(epoch_ms, int):
        raise TypeError("epoch milliseconds must be an integer")
    return datetime.fromtimestamp(epoch_ms / 1000, tz=UTC)


def _decimal_from_row(value: object) -> Decimal:
    return Decimal(str(value))
