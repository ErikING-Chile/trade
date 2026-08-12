from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

from trade_bot.core.config import Settings
from trade_bot.core.timeframes import resolve_snapshot_roles
from trade_bot.operations.manual_testnet_order_runtime import (
    MANUAL_TESTNET_ORDER_MAX_QUANTITY,
    MANUAL_TESTNET_SIGNAL_PREVIEW_MAX_NOTIONAL,
    ManualLimitBuySignal,
    plan_manual_limit_buy_signal_preview,
)
from trade_bot.risk.limits import LimitState, TradingLimits
from trade_bot.risk.position_sizing import ExchangeFilters
from trade_bot.risk.risk_manager import evaluate_signal_risk
from trade_bot.risk.stop_loss import calculate_swing_atr_stop
from trade_bot.strategy.context import evaluate_long_context
from trade_bot.strategy.entry_rules import evaluate_long_entry, evaluate_long_setup
from trade_bot.strategy.models import (
    Signal,
    SignalRejection,
    StructureClassification,
    TimeframeSnapshot,
    TrendClassification,
)

LOCAL_SIGNAL_FILTERS = ExchangeFilters(
    step_size=Decimal("0.00000001"),
    min_qty=Decimal("0.00001000"),
    max_qty=MANUAL_TESTNET_ORDER_MAX_QUANTITY,
    min_notional=Decimal("5.00"),
)
STRATEGY_SIGNAL_STORED_SNAPSHOT_TTL = timedelta(minutes=15)


class StrategySignalAuditReasonCode(StrEnum):
    PROPOSAL_CREATED = "proposal_created"
    NO_SIGNAL = "no_signal"
    BLOCKED = "blocked"
    STORED_SNAPSHOT_STALE = "stored_snapshot_stale"
    STORED_SNAPSHOT_UNAVAILABLE = "stored_snapshot_unavailable"
    TESTNET_ONLY = "testnet_only"


class StrategySignalPreviewError(ValueError):
    def __init__(
        self,
        message: str,
        *,
        reason_code: StrategySignalAuditReasonCode,
        status_code: int,
        audit_metadata: dict[str, object] | None = None,
    ) -> None:
        self.reason_code = reason_code
        self.status_code = status_code
        self.audit_metadata = audit_metadata or {}
        super().__init__(message)


@dataclass(frozen=True)
class StrategySignalEvaluationInput:
    four_hour: TimeframeSnapshot
    one_hour: TimeframeSnapshot
    equity: Decimal = Decimal("10000")
    current_open_positions: int = 0
    limit_state: LimitState = LimitState()
    snapshot_label: str | None = None


@dataclass(frozen=True)
class StrategySignalEvaluation:
    evaluation_id: str
    state: str
    summary: str
    proposal_created: bool
    snapshot_source: str
    evaluated_at: datetime
    snapshot: dict[str, object]
    strategy: dict[str, object]
    risk: dict[str, object]
    explanation: dict[str, object]
    candidate_signal: dict[str, object] | None = None
    proposal_payload: dict[str, object] | None = None


@dataclass(frozen=True)
class StrategySignalAuditRecord:
    audit_id: str
    evaluation_id: str
    state: str
    reason_code: StrategySignalAuditReasonCode
    summary: str
    snapshot_source: str
    proposal_created: bool
    created_at: datetime
    stored_snapshot_age_seconds: int | None = None
    metadata: dict[str, object] | None = None


class LocalStrategySignalRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self.audit_path = (
            self.path.with_name("strategy_signal_runtime_audit.jsonl")
            if self.path is not None
            else None
        )
        self._record: StrategySignalEvaluation | None = None
        self._degraded = False
        self._degraded_reason: str | None = None
        self._audit_records: list[StrategySignalAuditRecord] = []
        self._audit_degraded = False
        self._audit_degraded_reason: str | None = None
        if self.path is not None and self.path.exists():
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
                if payload is not None:
                    if not isinstance(payload, dict):
                        raise ValueError("strategy signal repository payload is invalid")
                    self._record = strategy_signal_evaluation_from_dict(payload)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                self._degraded = True
                self._degraded_reason = f"strategy signal repository load failed: {exc}"
        self._load_audit_records()

    def get_latest(self) -> StrategySignalEvaluation | None:
        return self._record

    def store(self, evaluation: StrategySignalEvaluation) -> StrategySignalEvaluation:
        self._record = evaluation
        if self.path is None:
            self._degraded = False
            self._degraded_reason = None
            return evaluation
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(strategy_signal_evaluation_to_dict(evaluation), indent=2, sort_keys=True)
                + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            self._degraded = True
            self._degraded_reason = f"strategy signal repository persist failed: {exc}"
        else:
            self._degraded = False
            self._degraded_reason = None
        return evaluation

    def storage_status(self) -> dict[str, object] | None:
        if self.path is None:
            return None
        return {
            "storage_path_configured": True,
            "storage_path": str(self.path),
            "degraded": self._degraded,
            "reason": self._degraded_reason,
            "record_present": self._record is not None,
        }

    def append_audit(self, record: StrategySignalAuditRecord) -> StrategySignalAuditRecord:
        self._audit_records.append(record)
        if self.audit_path is None:
            self._audit_degraded = False
            self._audit_degraded_reason = None
            return record
        try:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            payload = "\n".join(
                json.dumps(strategy_signal_audit_record_to_dict(item), sort_keys=True)
                for item in self._audit_records
            )
            self.audit_path.write_text(f"{payload}\n", encoding="utf-8")
        except OSError as exc:
            self._audit_degraded = True
            self._audit_degraded_reason = f"strategy signal audit persist failed: {exc}"
        else:
            self._audit_degraded = False
            self._audit_degraded_reason = None
        return record

    def list_audit_records(self) -> tuple[StrategySignalAuditRecord, ...]:
        return tuple(self._audit_records)

    def latest_audit_record(self) -> StrategySignalAuditRecord | None:
        if not self._audit_records:
            return None
        return max(self._audit_records, key=lambda record: record.created_at)

    def audit_storage_status(self) -> dict[str, object] | None:
        if self.audit_path is None:
            return None
        return {
            "storage_path_configured": True,
            "storage_path": str(self.audit_path),
            "degraded": self._audit_degraded,
            "reason": self._audit_degraded_reason,
            "record_count": len(self._audit_records),
        }

    def _load_audit_records(self) -> None:
        if self.audit_path is None or not self.audit_path.exists():
            return
        try:
            self._audit_records = [
                strategy_signal_audit_record_from_dict(json.loads(line))
                for line in self.audit_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self._audit_degraded = True
            self._audit_degraded_reason = f"strategy signal audit load failed: {exc}"


def evaluate_strategy_signal_preview(
    *,
    settings: Settings,
    input_payload: StrategySignalEvaluationInput,
    snapshot_source: str,
    evaluated_at: datetime | None = None,
) -> StrategySignalEvaluation:
    if settings.execution_mode != "testnet":
        raise StrategySignalPreviewError(
            "Local strategy signal preview requires EXECUTION_MODE=testnet",
            reason_code=StrategySignalAuditReasonCode.TESTNET_ONLY,
            status_code=403,
        )
    evaluated = evaluated_at or datetime.now(UTC)
    if evaluated.tzinfo is None:
        raise ValueError("evaluated_at must be timezone-aware")

    # Slots keep storage names; roles resolve by snapshot timeframe against the
    # active mode (D5). In 5m mode the context 1h lives in the one_hour slot.
    mode = settings.trading_mode
    context_snapshot, setup_snapshot = resolve_snapshot_roles(
        input_payload.four_hour, input_payload.one_hour, mode
    )
    context_checks = evaluate_long_context(
        context_snapshot, expected_timeframe=mode.context_timeframe
    )
    setup_checks = evaluate_long_setup(
        setup_snapshot, expected_timeframe=mode.setup_timeframe
    )
    strategy_checks_passed = [
        *context_checks.conditions_passed,
        *setup_checks.conditions_passed,
    ]
    strategy_checks_blocked = [
        *context_checks.conditions_failed,
        *setup_checks.conditions_failed,
    ]

    candidate_signal: Signal | SignalRejection | None = None
    candidate_payload: dict[str, object] | None = None
    proposal_payload: dict[str, object] | None = None
    risk_payload: dict[str, object] = {
        "accepted": False,
        "reason": "strategy context not ready",
        "passed_checks": [],
        "blocked_checks": [],
        "position_size": None,
    }
    explanation_price_basis = {
        "entry_source": f"{setup_snapshot.timeframe}.close",
        "entry_value": _decimal_text(setup_snapshot.close, places="0.00000001"),
        "limit_rounding": "round_down_to_2_decimals",
        "stop_method": "swing_atr",
        "stop_buffer": _decimal_text(settings.stop_loss.atr_buffer, places="0.00"),
    }

    if context_checks.passed and setup_checks.passed:
        stop = calculate_swing_atr_stop(
            setup_snapshot,
            atr_buffer=settings.stop_loss.atr_buffer,
        )
        decision = evaluate_long_entry(
            setup_snapshot,
            stop=stop,
            minimum_risk_reward=settings.risk.minimum_risk_reward,
        )
        candidate_payload = _strategy_decision_to_dict(decision)
        candidate_signal = decision
        explanation_price_basis["stop_value"] = _decimal_text(stop, places="0.00000001")

        if isinstance(decision, Signal):
            risk_decision = evaluate_signal_risk(
                decision,
                equity=input_payload.equity,
                risk_per_trade=settings.risk.risk_per_trade,
                current_open_positions=input_payload.current_open_positions,
                maximum_open_positions=settings.risk.maximum_open_positions,
                minimum_risk_reward=settings.risk.minimum_risk_reward,
                filters=LOCAL_SIGNAL_FILTERS,
                limit_state=input_payload.limit_state,
                limits=TradingLimits(
                    maximum_daily_loss=settings.risk.maximum_daily_loss,
                    maximum_weekly_loss=settings.risk.maximum_weekly_loss,
                    maximum_consecutive_losses=settings.risk.maximum_consecutive_losses,
                    cooldown_bars_after_loss=settings.risk.cooldown_bars_after_loss,
                ),
            )
            risk_payload = {
                "accepted": risk_decision.accepted,
                "reason": risk_decision.reason,
                "passed_checks": list(risk_decision.conditions_passed),
                "blocked_checks": list(risk_decision.conditions_failed),
                "position_size": _position_size_to_dict(risk_decision.position_size),
            }
            if risk_decision.accepted:
                manual_signal = ManualLimitBuySignal(
                    signal_type=decision.signal_type.value,
                    entry=_decimal_text(decision.entry, places="0.00000001"),
                    stop=_decimal_text(decision.stop, places="0.00000001"),
                    target=_decimal_text(decision.target, places="0.00000001"),
                    timeframe=decision.timeframe,
                )
                preview_request, preview_signal = plan_manual_limit_buy_signal_preview(
                    manual_signal,
                    created_at=evaluated,
                )
                proposal_payload = {
                    "signal": preview_signal,
                    "preview": {
                        "order": {
                            "symbol": preview_request.symbol,
                            "side": preview_request.side,
                            "type": preview_request.order_type,
                            "time_in_force": "GTC",
                            "quantity": preview_request.quantity,
                            "price": preview_request.price,
                            "client_order_id": preview_request.client_order_id,
                        },
                        "preview_only": True,
                        "report_only": True,
                        "runtime_exchange_enabled": False,
                        "automated_placement": False,
                    },
                }

    state = "analyzing"
    summary = "Strategy evaluation finished without a proposal."
    proposal_created = False
    blocked_checks = list(strategy_checks_blocked)
    if candidate_signal is None:
        state = "blocked"
        summary = "Higher-timeframe context or setup checks blocked local signal generation."
    elif isinstance(candidate_signal, SignalRejection):
        state = "no_signal"
        summary = f"No bounded long trigger passed: {candidate_signal.reason}."
        blocked_checks.extend(candidate_signal.conditions_failed)
    elif not risk_payload["accepted"]:
        state = "blocked"
        summary = f"Signal was found but risk filters blocked a proposal: {risk_payload['reason']}."
        blocked_checks.extend(cast("list[str]", risk_payload["blocked_checks"]))
    else:
        state = "preview_ready"
        summary = "Signal passed strategy and risk checks, so a local preview proposal is ready."
        proposal_created = True

    position_size = cast("dict[str, object] | None", risk_payload["position_size"])
    quantity_basis: dict[str, object] = {
        "max_preview_notional": f"{MANUAL_TESTNET_SIGNAL_PREVIEW_MAX_NOTIONAL:.2f}",
        "exchange_filters": {
            "min_qty": _decimal_text(LOCAL_SIGNAL_FILTERS.min_qty, places="0.00000001"),
            "max_qty": _decimal_text(LOCAL_SIGNAL_FILTERS.max_qty, places="0.00000001"),
            "min_notional": _decimal_text(LOCAL_SIGNAL_FILTERS.min_notional, places="0.00"),
            "step_size": _decimal_text(LOCAL_SIGNAL_FILTERS.step_size, places="0.00000001"),
        },
        "risk_equity": _decimal_text(input_payload.equity, places="0.00"),
        "risk_per_trade": _decimal_text(settings.risk.risk_per_trade, places="0.0000"),
        "risk_quantity": None if position_size is None else position_size.get("quantity"),
        "preview_quantity": None,
    }
    if proposal_payload is not None:
        preview_payload = _mapping_dict(proposal_payload["preview"])
        order_payload = _mapping_dict(preview_payload["order"])
        quantity_basis["preview_quantity"] = order_payload.get("quantity")

    snapshot_payload: dict[str, object] = {
        "label": input_payload.snapshot_label,
        "equity": _decimal_text(input_payload.equity, places="0.00"),
        "current_open_positions": input_payload.current_open_positions,
        "limit_state": _limit_state_to_dict(input_payload.limit_state),
        "four_hour": _snapshot_to_dict(input_payload.four_hour),
        "one_hour": _snapshot_to_dict(input_payload.one_hour),
    }
    strategy_payload: dict[str, object] = {
        "context_ready": context_checks.passed,
        "setup_ready": setup_checks.passed,
        "passed_checks": strategy_checks_passed,
        "blocked_checks": strategy_checks_blocked,
        "candidate_signal": candidate_payload,
    }
    explanation: dict[str, object] = {
        "passed_checks": _truncate_strings(
            [
                *strategy_checks_passed,
                *cast("list[str]", risk_payload["passed_checks"]),
            ],
            limit=20,
        ),
        "blocked_checks": _truncate_strings(blocked_checks, limit=20),
        "price_basis": explanation_price_basis,
        "quantity_basis": quantity_basis,
        "why": summary,
    }
    return StrategySignalEvaluation(
        evaluation_id=_evaluation_id(evaluated),
        state=state,
        summary=summary,
        proposal_created=proposal_created,
        snapshot_source=snapshot_source,
        evaluated_at=evaluated.astimezone(UTC),
        snapshot=snapshot_payload,
        strategy=strategy_payload,
        risk=risk_payload,
        explanation=explanation,
        candidate_signal=candidate_payload,
        proposal_payload=proposal_payload,
    )


def strategy_signal_evaluation_to_dict(evaluation: StrategySignalEvaluation) -> dict[str, object]:
    return {
        "evaluation_id": evaluation.evaluation_id,
        "state": evaluation.state,
        "summary": evaluation.summary,
        "proposal_created": evaluation.proposal_created,
        "snapshot_source": evaluation.snapshot_source,
        "evaluated_at": evaluation.evaluated_at.isoformat(),
        "snapshot": evaluation.snapshot,
        "strategy": evaluation.strategy,
        "risk": evaluation.risk,
        "explanation": evaluation.explanation,
        "candidate_signal": evaluation.candidate_signal,
        "proposal_payload": evaluation.proposal_payload,
    }


def strategy_signal_evaluation_from_dict(payload: Mapping[str, object]) -> StrategySignalEvaluation:
    evaluated_at = datetime.fromisoformat(str(payload["evaluated_at"]))
    if evaluated_at.tzinfo is None:
        raise ValueError("strategy signal evaluation timestamp must be timezone-aware")
    return StrategySignalEvaluation(
        evaluation_id=str(payload["evaluation_id"]),
        state=str(payload["state"]),
        summary=str(payload["summary"]),
        proposal_created=bool(payload["proposal_created"]),
        snapshot_source=str(payload["snapshot_source"]),
        evaluated_at=evaluated_at,
        snapshot=_mapping_dict(payload.get("snapshot")),
        strategy=_mapping_dict(payload.get("strategy")),
        risk=_mapping_dict(payload.get("risk")),
        explanation=_mapping_dict(payload.get("explanation")),
        candidate_signal=_optional_mapping_dict(payload.get("candidate_signal")),
        proposal_payload=_optional_mapping_dict(payload.get("proposal_payload")),
    )


def strategy_signal_audit_record_to_dict(record: StrategySignalAuditRecord) -> dict[str, object]:
    return {
        "audit_id": record.audit_id,
        "evaluation_id": record.evaluation_id,
        "state": record.state,
        "reason_code": record.reason_code.value,
        "summary": record.summary,
        "snapshot_source": record.snapshot_source,
        "proposal_created": record.proposal_created,
        "created_at": record.created_at.isoformat(),
        "stored_snapshot_age_seconds": record.stored_snapshot_age_seconds,
        "metadata": record.metadata,
    }


def strategy_signal_audit_record_from_dict(
    payload: Mapping[str, object],
) -> StrategySignalAuditRecord:
    created_at = datetime.fromisoformat(str(payload["created_at"]))
    if created_at.tzinfo is None:
        raise ValueError("strategy signal audit timestamp must be timezone-aware")
    metadata = payload.get("metadata")
    return StrategySignalAuditRecord(
        audit_id=str(payload["audit_id"]),
        evaluation_id=str(payload["evaluation_id"]),
        state=str(payload["state"]),
        reason_code=StrategySignalAuditReasonCode(str(payload["reason_code"])),
        summary=str(payload["summary"]),
        snapshot_source=str(payload["snapshot_source"]),
        proposal_created=bool(payload["proposal_created"]),
        created_at=created_at,
        stored_snapshot_age_seconds=(
            None
            if payload.get("stored_snapshot_age_seconds") is None
            else int(str(payload["stored_snapshot_age_seconds"]))
        ),
        metadata=(
            dict(cast("Mapping[str, object]", metadata))
            if isinstance(metadata, Mapping)
            else None
        ),
    )


def latest_snapshot_input_from_repository(
    repository: LocalStrategySignalRepository,
) -> StrategySignalEvaluationInput | None:
    latest = repository.get_latest()
    if latest is None:
        return None
    snapshot = latest.snapshot
    try:
        return StrategySignalEvaluationInput(
            four_hour=_snapshot_from_dict(_mapping_dict(snapshot.get("four_hour"))),
            one_hour=_snapshot_from_dict(_mapping_dict(snapshot.get("one_hour"))),
            equity=Decimal(str(snapshot.get("equity", "10000"))),
            current_open_positions=int(str(snapshot.get("current_open_positions", 0))),
            limit_state=_limit_state_from_dict(_mapping_dict(snapshot.get("limit_state"))),
            snapshot_label=cast("str | None", snapshot.get("label")),
        )
    except (ArithmeticError, TypeError, ValueError, KeyError):
        return None


def is_strategy_snapshot_stale(
    evaluation: StrategySignalEvaluation,
    *,
    now: datetime,
) -> tuple[bool, int]:
    age_seconds = max(
        0,
        int((now.astimezone(UTC) - evaluation.evaluated_at.astimezone(UTC)).total_seconds()),
    )
    return age_seconds > int(STRATEGY_SIGNAL_STORED_SNAPSHOT_TTL.total_seconds()), age_seconds


def build_strategy_signal_audit_record(
    *,
    evaluation: StrategySignalEvaluation | None,
    state: str,
    reason_code: StrategySignalAuditReasonCode,
    summary: str,
    snapshot_source: str,
    proposal_created: bool,
    created_at: datetime,
    stored_snapshot_age_seconds: int | None = None,
    metadata: Mapping[str, object] | None = None,
) -> StrategySignalAuditRecord:
    return StrategySignalAuditRecord(
        audit_id=_audit_id(created_at),
        evaluation_id=(
            evaluation.evaluation_id
            if evaluation is not None
            else _evaluation_id(created_at)
        ),
        state=state,
        reason_code=reason_code,
        summary=summary,
        snapshot_source=snapshot_source,
        proposal_created=proposal_created,
        created_at=created_at.astimezone(UTC),
        stored_snapshot_age_seconds=stored_snapshot_age_seconds,
        metadata=dict(metadata) if metadata is not None else None,
    )


def _strategy_decision_to_dict(decision: Signal | SignalRejection) -> dict[str, object]:
    if isinstance(decision, Signal):
        return {
            "kind": "signal",
            "signal_type": decision.signal_type.value,
            "timeframe": decision.timeframe,
            "entry": _decimal_text(decision.entry, places="0.00000001"),
            "stop": _decimal_text(decision.stop, places="0.00000001"),
            "target": _decimal_text(decision.target, places="0.00000001"),
            "conditions_passed": list(decision.conditions_passed),
            "conditions_failed": list(decision.conditions_failed),
        }
    return {
        "kind": "rejection",
        "reason": decision.reason,
        "conditions_passed": list(decision.conditions_passed),
        "conditions_failed": list(decision.conditions_failed),
    }


def _position_size_to_dict(position_size: object) -> dict[str, object] | None:
    if position_size is None:
        return None
    size = cast("Any", position_size)
    return {
        "accepted": bool(size.accepted),
        "quantity": _decimal_text(size.quantity, places="0.00000001"),
        "notional": _decimal_text(size.notional, places="0.00"),
        "risk_amount": _decimal_text(size.risk_amount, places="0.00"),
        "reason": str(size.reason),
    }


def _snapshot_to_dict(snapshot: TimeframeSnapshot) -> dict[str, object]:
    return {
        "timeframe": snapshot.timeframe,
        "current_index": snapshot.current_index,
        "close": _decimal_text(snapshot.close, places="0.00000001"),
        "high": _decimal_text(snapshot.high, places="0.00000001"),
        "low": _decimal_text(snapshot.low, places="0.00000001"),
        "ema_fast": _decimal_text(snapshot.ema_fast, places="0.00000001"),
        "ema_mid": _decimal_text(snapshot.ema_mid, places="0.00000001"),
        "ema_slow": _decimal_text(snapshot.ema_slow, places="0.00000001"),
        "atr": _decimal_text(snapshot.atr, places="0.00000001"),
        "adx": _decimal_text(snapshot.adx, places="0.00000001"),
        "plus_di": _decimal_text(snapshot.plus_di, places="0.00000001"),
        "minus_di": _decimal_text(snapshot.minus_di, places="0.00000001"),
        "structure": snapshot.structure.value,
        "trend": snapshot.trend.value,
        "break_of_structure": snapshot.break_of_structure,
        "change_of_character": snapshot.change_of_character,
        "squeeze_active": snapshot.squeeze_active,
        "squeeze_released": snapshot.squeeze_released,
        "momentum": _decimal_text(snapshot.momentum, places="0.00000001"),
        "previous_momentum": _decimal_text(snapshot.previous_momentum, places="0.00000001"),
        "nearest_support": _optional_decimal_text(snapshot.nearest_support),
        "nearest_resistance": _optional_decimal_text(snapshot.nearest_resistance),
        "last_swing_low": _optional_decimal_text(snapshot.last_swing_low),
        "last_swing_high": _optional_decimal_text(snapshot.last_swing_high),
        "wyckoff": snapshot.wyckoff,
        "closed": snapshot.closed,
    }


def _snapshot_from_dict(payload: Mapping[str, object]) -> TimeframeSnapshot:
    return TimeframeSnapshot(
        timeframe=str(payload["timeframe"]),
        current_index=int(str(payload["current_index"])),
        close=Decimal(str(payload["close"])),
        high=Decimal(str(payload["high"])),
        low=Decimal(str(payload["low"])),
        ema_fast=Decimal(str(payload["ema_fast"])),
        ema_mid=Decimal(str(payload["ema_mid"])),
        ema_slow=Decimal(str(payload["ema_slow"])),
        atr=Decimal(str(payload["atr"])),
        adx=Decimal(str(payload["adx"])),
        plus_di=Decimal(str(payload["plus_di"])),
        minus_di=Decimal(str(payload["minus_di"])),
        structure=StructureClassification(str(payload["structure"])),
        trend=TrendClassification(str(payload["trend"])),
        break_of_structure=bool(payload.get("break_of_structure", False)),
        change_of_character=bool(payload.get("change_of_character", False)),
        squeeze_active=bool(payload.get("squeeze_active", False)),
        squeeze_released=bool(payload.get("squeeze_released", False)),
        momentum=Decimal(str(payload.get("momentum", "0"))),
        previous_momentum=Decimal(str(payload.get("previous_momentum", "0"))),
        nearest_support=_optional_decimal(payload.get("nearest_support")),
        nearest_resistance=_optional_decimal(payload.get("nearest_resistance")),
        last_swing_low=_optional_decimal(payload.get("last_swing_low")),
        last_swing_high=_optional_decimal(payload.get("last_swing_high")),
        wyckoff=str(payload.get("wyckoff", "neutral")),
        closed=bool(payload.get("closed", True)),
    )


def _limit_state_to_dict(limit_state: LimitState) -> dict[str, object]:
    return {
        "daily_loss_fraction": _decimal_text(limit_state.daily_loss_fraction, places="0.0000"),
        "weekly_loss_fraction": _decimal_text(limit_state.weekly_loss_fraction, places="0.0000"),
        "consecutive_losses": limit_state.consecutive_losses,
        "bars_since_last_loss": limit_state.bars_since_last_loss,
    }


def _limit_state_from_dict(payload: Mapping[str, object]) -> LimitState:
    return LimitState(
        daily_loss_fraction=Decimal(str(payload.get("daily_loss_fraction", "0"))),
        weekly_loss_fraction=Decimal(str(payload.get("weekly_loss_fraction", "0"))),
        consecutive_losses=int(str(payload.get("consecutive_losses", 0))),
        bars_since_last_loss=(
            None
            if payload.get("bars_since_last_loss") is None
            else int(str(payload.get("bars_since_last_loss", 0)))
        ),
    )


def _optional_decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def _decimal_text(value: Decimal, *, places: str) -> str:
    return f"{value.quantize(Decimal(places), rounding=ROUND_DOWN)}"


def _optional_decimal_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return _decimal_text(value, places="0.00000001")


def _truncate_strings(values: list[str], *, limit: int) -> list[str]:
    return [value[:200] for value in values[:limit]]


def _mapping_dict(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError("mapping payload is invalid")
    return {str(key): cast("object", item) for key, item in value.items()}


def _optional_mapping_dict(value: object) -> dict[str, object] | None:
    if value is None:
        return None
    return _mapping_dict(value)


def _evaluation_id(evaluated_at: datetime) -> str:
    return f"strategy-signal-{evaluated_at.astimezone(UTC).strftime('%Y%m%dT%H%M%S%fZ')}"


def _audit_id(created_at: datetime) -> str:
    return f"strategy-signal-audit-{created_at.astimezone(UTC).strftime('%Y%m%dT%H%M%S%fZ')}"
