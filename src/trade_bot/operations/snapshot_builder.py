"""Build TimeframeSnapshot pairs from closed klines using the existing engines.

Conventions follow the phase-42 runtime family (see authenticated_read_only_runtime.py):
a typed status StrEnum, an audit-record dataclass, a JSONL audit repository with
quarantine and a durable fallback sink, typed failures carrying the audit record,
and fail-closed gates. The builder never accepts forming candles (SB-3) and
rejects either array below the closed-candle warmup with no partial snapshot
(SB-2); every attempt is audited, and any field an engine cannot compute for the
latest closed candle is reported as a warmup_shortfall record (SB-4).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4

from trade_bot.core.config import SnapshotBuilderSettings
from trade_bot.indicators.atr import atr as atr_series
from trade_bot.indicators.dmi_adx import dmi_adx
from trade_bot.indicators.moving_averages import ema as ema_series
from trade_bot.indicators.squeeze_momentum import squeeze_momentum
from trade_bot.market_structure.dow import analyze_dow_structure
from trade_bot.market_structure.pivots import (
    Pivot,
    available_pivots,
    confirmed_pivots,
)
from trade_bot.market_structure.support_resistance import (
    SupportResistanceLevel,
    levels_from_pivots,
)
from trade_bot.market_structure.wyckoff import classify_wyckoff
from trade_bot.operations.market_data_runtime import ClosedKline
from trade_bot.strategy.models import (
    MultiTimeframeSnapshot,
    StructureClassification,
    TimeframeSnapshot,
    TrendClassification,
)

EMA_FAST_PERIOD = 9
EMA_MID_PERIOD = 21
EMA_SLOW_PERIOD = 50
ATR_PERIOD = 14
DMI_DI_LENGTH = 14
DMI_ADX_SMOOTHING = 14
SQUEEZE_BB_LENGTH = 20
SQUEEZE_BB_MULTIPLIER = 2.0
SQUEEZE_KC_LENGTH = 20
SQUEEZE_KC_MULTIPLIER = 1.5
PIVOT_LEFT = 2
PIVOT_RIGHT = 2
PIVOT_MINIMUM_ATR_DISTANCE = 0.25

FOUR_HOUR_TIMEFRAME = "4h"
ONE_HOUR_TIMEFRAME = "1h"


class SnapshotBuilderAttemptStatus(StrEnum):
    BUILT = "built"
    REJECTED = "rejected"


@dataclass(frozen=True)
class SnapshotBuilderAuditRecord:
    audit_id: str
    created_at: datetime
    status: SnapshotBuilderAttemptStatus
    reason: str
    warmup_closed_candles: int
    four_hour_closed_candles: int
    one_hour_closed_candles: int
    warmup_shortfall: int
    field_shortfall_engines: tuple[str, ...] = ()


class SnapshotBuilderRuntimeError(ValueError):
    """Fail-closed snapshot build failure carrying the audit record."""

    def __init__(
        self,
        *,
        message: str,
        audit_record: SnapshotBuilderAuditRecord,
        audit_storage: dict[str, object] | None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.audit_record = audit_record
        self.audit_storage = audit_storage


def build_snapshot(
    settings: SnapshotBuilderSettings,
    klines_4h: list[ClosedKline],
    klines_1h: list[ClosedKline],
    *,
    audits: LocalSnapshotBuilderAuditRepository,
    now: datetime | None = None,
    warmup_closed_candles: int | None = None,
) -> MultiTimeframeSnapshot:
    """Build the 4h/1h snapshot pair from closed candles, oldest->newest.

    Raises SnapshotBuilderRuntimeError when forming candles are present (SB-3)
    or either array has fewer closed candles than the warmup (SB-2). Every
    attempt is audited (SB-4); the returned snapshots are always closed=True.
    """
    cutoff = now if now is not None else datetime.now(UTC)
    warmup = (
        warmup_closed_candles
        if warmup_closed_candles is not None
        else settings.warmup_closed_candles
    )
    four_hour_count = len(klines_4h)
    one_hour_count = len(klines_1h)

    forming = _forming_candles(klines_4h, klines_1h, cutoff)
    if forming is not None:
        timeframe, forming_time = forming
        record = _rejected_record(
            reason="forming_candle_rejected",
            message=f"{timeframe} klines contain a forming candle at {forming_time}",
            warmup=warmup,
            four_hour_count=four_hour_count,
            one_hour_count=one_hour_count,
        )
        audits.append(record)
        raise SnapshotBuilderRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
        )

    shortfall = max(0, warmup - four_hour_count) + max(0, warmup - one_hour_count)
    if shortfall > 0:
        record = _rejected_record(
            reason="warmup_shortfall",
            message=(
                f"snapshot warmup requires at least {warmup} closed candles per "
                f"timeframe; got {four_hour_count} (4h) and {one_hour_count} (1h)"
            ),
            warmup=warmup,
            four_hour_count=four_hour_count,
            one_hour_count=one_hour_count,
            shortfall=shortfall,
        )
        audits.append(record)
        raise SnapshotBuilderRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
        )

    four_hour, four_hour_engines = _build_timeframe_snapshot(
        FOUR_HOUR_TIMEFRAME, klines_4h, cutoff
    )
    one_hour, one_hour_engines = _build_timeframe_snapshot(
        ONE_HOUR_TIMEFRAME, klines_1h, cutoff
    )
    field_engines = (*four_hour_engines, *one_hour_engines)

    audits.append(
        SnapshotBuilderAuditRecord(
            audit_id=f"sb-{uuid4()}",
            created_at=datetime.now(UTC),
            status=SnapshotBuilderAttemptStatus.BUILT,
            reason="",
            warmup_closed_candles=warmup,
            four_hour_closed_candles=four_hour_count,
            one_hour_closed_candles=one_hour_count,
            warmup_shortfall=0,
            field_shortfall_engines=field_engines,
        )
    )

    return MultiTimeframeSnapshot(four_hour=four_hour, one_hour=one_hour)


def _forming_candles(
    klines_4h: list[ClosedKline], klines_1h: list[ClosedKline], cutoff: datetime
) -> tuple[str, datetime] | None:
    for timeframe, klines in (
        (FOUR_HOUR_TIMEFRAME, klines_4h),
        (ONE_HOUR_TIMEFRAME, klines_1h),
    ):
        for kline in klines:
            if kline.close_time > cutoff:
                return timeframe, kline.close_time
    return None


def _build_timeframe_snapshot(
    timeframe: str,
    klines: list[ClosedKline],
    cutoff: datetime,
) -> tuple[TimeframeSnapshot, tuple[str, ...]]:
    """Populate every TimeframeSnapshot field via the existing engines."""
    del cutoff
    highs = [float(kline.high) for kline in klines]
    lows = [float(kline.low) for kline in klines]
    closes = [float(kline.close) for kline in klines]
    volumes = [float(kline.volume) for kline in klines]
    last_index = len(klines) - 1
    shortfall_engines: list[str] = []

    fast_ema = ema_series(closes, EMA_FAST_PERIOD)
    mid_ema = ema_series(closes, EMA_MID_PERIOD)
    slow_ema = ema_series(closes, EMA_SLOW_PERIOD)
    atr_values = atr_series(highs, lows, closes, ATR_PERIOD)
    dmi = dmi_adx(highs, lows, closes, DMI_DI_LENGTH, DMI_ADX_SMOOTHING)
    squeeze = squeeze_momentum(
        highs,
        lows,
        closes,
        SQUEEZE_BB_LENGTH,
        SQUEEZE_BB_MULTIPLIER,
        SQUEEZE_KC_LENGTH,
        SQUEEZE_KC_MULTIPLIER,
        use_true_range=True,
    )

    pivots = confirmed_pivots(
        highs,
        lows,
        atr_values,
        pivot_left=PIVOT_LEFT,
        pivot_right=PIVOT_RIGHT,
        minimum_atr_distance=PIVOT_MINIMUM_ATR_DISTANCE,
    )
    dow = analyze_dow_structure(pivots, current_index=last_index)
    levels = levels_from_pivots(pivots)
    available = available_pivots(pivots, last_index)
    wyckoff = classify_wyckoff(highs, lows, closes, volumes)

    ema_fast = _engine_value(fast_ema, last_index, "ema_fast", shortfall_engines)
    ema_mid = _engine_value(mid_ema, last_index, "ema_mid", shortfall_engines)
    ema_slow = _engine_value(slow_ema, last_index, "ema_slow", shortfall_engines)
    atr = _engine_value(atr_values, last_index, "atr", shortfall_engines)
    adx = _engine_value(dmi.adx, last_index, "adx", shortfall_engines)
    plus_di = _engine_value(dmi.plus_di, last_index, "plus_di", shortfall_engines)
    minus_di = _engine_value(dmi.minus_di, last_index, "minus_di", shortfall_engines)
    momentum = _engine_value(
        squeeze.momentum, last_index, "momentum", shortfall_engines
    )
    previous_momentum = (
        _engine_value(squeeze.momentum, last_index - 1, "previous_momentum", shortfall_engines)
        if last_index >= 1
        else Decimal("0")
    )

    latest = klines[last_index]
    snapshot = TimeframeSnapshot(
        timeframe=timeframe,
        current_index=last_index,
        close=latest.close,
        high=latest.high,
        low=latest.low,
        ema_fast=ema_fast,
        ema_mid=ema_mid,
        ema_slow=ema_slow,
        atr=atr,
        adx=adx,
        plus_di=plus_di,
        minus_di=minus_di,
        structure=StructureClassification(dow.trend),
        trend=TrendClassification(dow.trend),
        break_of_structure=dow.break_of_structure,
        change_of_character=dow.change_of_character,
        squeeze_active=bool(squeeze.squeeze_active[last_index]),
        squeeze_released=bool(squeeze.squeeze_released[last_index]),
        momentum=momentum,
        previous_momentum=previous_momentum,
        nearest_support=_nearest_level(levels, latest.close, "support"),
        nearest_resistance=_nearest_level(levels, latest.close, "resistance"),
        last_swing_low=_last_swing(available, "low"),
        last_swing_high=_last_swing(available, "high"),
        wyckoff=wyckoff.classification,
        closed=True,
    )
    return snapshot, tuple(shortfall_engines)


def _engine_value(
    values: list[float | None],
    index: int,
    engine_name: str,
    shortfall_engines: list[str],
) -> Decimal:
    value = values[index]
    if value is None:
        shortfall_engines.append(engine_name)
        return Decimal("0")
    return Decimal(str(value))


def _nearest_level(
    levels: Sequence[SupportResistanceLevel], close: Decimal, kind: str
) -> Decimal | None:
    candidates = [Decimal(str(level.price)) for level in levels if level.kind == kind]
    if kind == "support":
        candidates = [price for price in candidates if price <= close]
        return max(candidates) if candidates else None
    candidates = [price for price in candidates if price >= close]
    return min(candidates) if candidates else None


def _last_swing(pivots: Sequence[Pivot], kind: str) -> Decimal | None:
    for pivot in reversed(pivots):
        if pivot.kind == kind:
            return Decimal(str(pivot.price))
    return None


def _rejected_record(
    *,
    reason: str,
    message: str,
    warmup: int,
    four_hour_count: int,
    one_hour_count: int,
    shortfall: int = 0,
) -> SnapshotBuilderAuditRecord:
    del message
    return SnapshotBuilderAuditRecord(
        audit_id=f"sb-{uuid4()}",
        created_at=datetime.now(UTC),
        status=SnapshotBuilderAttemptStatus.REJECTED,
        reason=reason,
        warmup_closed_candles=warmup,
        four_hour_closed_candles=four_hour_count,
        one_hour_closed_candles=one_hour_count,
        warmup_shortfall=shortfall,
    )


class LocalSnapshotBuilderAuditRepository:
    """JSONL audit store with quarantine and a durable fallback sink."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._records: list[SnapshotBuilderAuditRecord] = []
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
                    snapshot_builder_audit_record_from_dict(json.loads(line))
                    for line in self.path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
            except (OSError, ValueError, TypeError) as exc:
                self._quarantine_unreadable_store(exc)
        self._load_fallback_records()

    def append(self, record: SnapshotBuilderAuditRecord) -> SnapshotBuilderAuditRecord:
        self._records.append(record)
        try:
            self._persist(record)
        except (OSError, ValueError, TypeError) as exc:
            self._capture_persist_failure(record, exc)
        else:
            self._clear_persist_failure_artifacts()
            self._clear_degraded_state()
        return record

    def list_records(self) -> tuple[SnapshotBuilderAuditRecord, ...]:
        return tuple(self._records)

    def latest_record(self) -> SnapshotBuilderAuditRecord | None:
        if not self._records:
            return None
        return max(self._records, key=lambda record: record.created_at)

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

    def _persist(self, record: SnapshotBuilderAuditRecord) -> None:
        del record
        if self.path is None:
            return
        if self._storage_blocked:
            msg = (
                "audit store recovery is blocked until the quarantined corrupt "
                "file is reviewed"
            )
            raise OSError(msg)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(
            json.dumps(snapshot_builder_audit_record_to_dict(item), sort_keys=True)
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
        recovery_reason = payload.get("recovery_reason")
        quarantine_path = payload.get("quarantine_path")
        fallback_sink_path = payload.get("fallback_sink_path")
        if not isinstance(recovery_reason, str):
            self._mark_degraded("audit store recovery metadata is invalid")
            return
        self._recovery_required = True
        self._recovery_kind = (
            payload.get("recovery_kind") if isinstance(payload.get("recovery_kind"), str) else None
        )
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
            self._quarantine_path = None
            self._fallback_sink_path = None
            self._recovery_kind = None
            self._recovery_reason = None
            self._recovery_required = False
        self._degraded = False
        self._degraded_reason = None
        self._storage_blocked = False

    def _capture_persist_failure(
        self, record: SnapshotBuilderAuditRecord, exc: Exception
    ) -> None:
        self._mark_degraded(f"audit store persist failed: {exc}")
        fallback_path = self._fallback_sink_file_path()
        if fallback_path is None:
            self._storage_blocked = True
            return
        fallback_path.parent.mkdir(parents=True, exist_ok=True)
        fallback_path.write_text(
            json.dumps(snapshot_builder_audit_record_to_dict(record), sort_keys=True) + "\n",
            encoding="utf-8",
        )
        self._fallback_sink_path = str(fallback_path)
        self._recovery_required = True
        self._recovery_kind = "fallback_sink"
        self._recovery_reason = f"audit store persist failed: {exc}"
        self._persist_recovery_marker()

    def _quarantine_unreadable_store(self, exc: Exception) -> None:
        if self.path is None:
            return
        quarantine_path = self.path.with_name(
            f"{self.path.name}.quarantine-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.jsonl"
        )
        try:
            self.path.replace(quarantine_path)
        except OSError:
            self._mark_degraded(f"audit store corrupt and quarantine failed: {exc}")
            self._storage_blocked = True
            return
        self._quarantine_path = str(quarantine_path)
        self._recovery_required = True
        self._recovery_kind = "quarantine"
        self._recovery_reason = f"audit store corrupt: {exc}"
        self._persist_recovery_marker()
        self._mark_degraded(self._recovery_reason)

    def _load_fallback_records(self) -> None:
        fallback_path = self._fallback_sink_file_path()
        if fallback_path is None or not fallback_path.exists():
            return
        try:
            records = [
                snapshot_builder_audit_record_from_dict(json.loads(line))
                for line in fallback_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        except (OSError, ValueError, TypeError):
            return
        for record in records:
            if record not in self._records:
                self._records.append(record)

    def _clear_persist_failure_artifacts(self) -> None:
        fallback_path = self._fallback_sink_file_path()
        if fallback_path is not None and fallback_path.exists():
            try:
                fallback_path.unlink()
            except OSError:
                return
        marker_path = self._recovery_marker_path()
        if marker_path is not None and marker_path.exists():
            try:
                marker_path.unlink()
            except OSError:
                return


def snapshot_builder_audit_record_to_dict(
    record: SnapshotBuilderAuditRecord,
) -> dict[str, object]:
    return {
        "audit_id": record.audit_id,
        "created_at": record.created_at.isoformat(),
        "status": record.status.value,
        "reason": record.reason,
        "warmup_closed_candles": record.warmup_closed_candles,
        "four_hour_closed_candles": record.four_hour_closed_candles,
        "one_hour_closed_candles": record.one_hour_closed_candles,
        "warmup_shortfall": record.warmup_shortfall,
        "field_shortfall_engines": list(record.field_shortfall_engines),
    }


def snapshot_builder_audit_record_from_dict(
    payload: Mapping[str, Any],
) -> SnapshotBuilderAuditRecord:
    field_shortfall = payload.get("field_shortfall_engines", [])
    if not isinstance(field_shortfall, list):
        field_shortfall = []
    return SnapshotBuilderAuditRecord(
        audit_id=str(payload["audit_id"]),
        created_at=datetime.fromisoformat(str(payload["created_at"])),
        status=SnapshotBuilderAttemptStatus(str(payload["status"])),
        reason=str(payload.get("reason", "")),
        warmup_closed_candles=int(payload["warmup_closed_candles"]),
        four_hour_closed_candles=int(payload["four_hour_closed_candles"]),
        one_hour_closed_candles=int(payload["one_hour_closed_candles"]),
        warmup_shortfall=int(payload.get("warmup_shortfall", 0)),
        field_shortfall_engines=tuple(str(engine) for engine in field_shortfall),
    )
