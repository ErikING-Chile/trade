from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from trade_bot.core.config import Settings


class OperationGateStatus(StrEnum):
    ALLOWED = "allowed"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class OperationGateReport:
    operation: str
    status: OperationGateStatus
    reasons: tuple[str, ...] = ()

    @property
    def allowed(self) -> bool:
        return self.status is OperationGateStatus.ALLOWED


def evaluate_offline_import_gate(
    settings: Settings,
    *,
    input_path: str | Path,
) -> OperationGateReport:
    reasons: list[str] = []
    input_text = str(input_path)
    if settings.execution_mode == "testnet":
        reasons.append("Offline imports are blocked in testnet mode")
    if _looks_external(input_text):
        reasons.append("Offline imports require a local file path")
    return _report("offline_import", reasons)


def evaluate_offline_backtest_gate(settings: Settings) -> OperationGateReport:
    reasons: list[str] = []
    if settings.execution_mode != "backtest":
        reasons.append("Offline backtests require EXECUTION_MODE=backtest")
    return _report("offline_backtest", reasons)


def evaluate_paper_operation_gate(settings: Settings, *, operation: str) -> OperationGateReport:
    reasons: list[str] = []
    if settings.execution_mode != "paper":
        reasons.append("Paper operations require EXECUTION_MODE=paper")
    if settings.paper_trading.base_asset != "BTC" or settings.paper_trading.quote_asset != "USDT":
        reasons.append("Paper operations are limited to BTC/USDT spot simulation")
    if _looks_external(settings.paper_trading.state_file):
        reasons.append("Paper state must use a local file path")
    if settings.paper_trading.minimum_notional < 0:
        reasons.append("Paper minimum_notional must be non-negative")
    return _report(f"paper_{operation}", reasons)


def apply_operational_pause_gate(
    report: OperationGateReport,
    *,
    paused: bool,
) -> OperationGateReport:
    if not paused:
        return report
    return OperationGateReport(
        operation=report.operation,
        status=OperationGateStatus.BLOCKED,
        reasons=(*report.reasons, "Operational pause is active"),
    )


def _report(operation: str, reasons: list[str]) -> OperationGateReport:
    status = OperationGateStatus.BLOCKED if reasons else OperationGateStatus.ALLOWED
    return OperationGateReport(operation=operation, status=status, reasons=tuple(reasons))


def _looks_external(value: str) -> bool:
    normalized = value.lower()
    return normalized.startswith(("http://", "https://", "ws://", "wss://"))
