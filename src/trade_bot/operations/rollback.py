from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from trade_bot.operations.pause import OperationalPauseState


class RollbackStepStatus(StrEnum):
    READY = "ready"
    ATTENTION_REQUIRED = "attention_required"


@dataclass(frozen=True)
class RollbackStep:
    key: str
    status: RollbackStepStatus
    description: str


@dataclass(frozen=True)
class RollbackReadinessReport:
    report_only: bool
    automated_rollback_available: bool
    ready: bool
    steps: tuple[RollbackStep, ...]
    blocked_by: tuple[str, ...]


def evaluate_rollback_readiness(pause_state: OperationalPauseState) -> RollbackReadinessReport:
    steps = (
        RollbackStep(
            key="pause_operations",
            status=(
                RollbackStepStatus.READY
                if pause_state.paused
                else RollbackStepStatus.ATTENTION_REQUIRED
            ),
            description="Pause local operations before any manual rollback action.",
        ),
        RollbackStep(
            key="review_recent_runs",
            status=RollbackStepStatus.READY,
            description="Review sanitized run history and audit entries for the affected window.",
        ),
        RollbackStep(
            key="restore_known_good_configuration",
            status=RollbackStepStatus.READY,
            description="Manually restore the last reviewed local configuration and data files.",
        ),
        RollbackStep(
            key="verify_no_exchange_runtime",
            status=RollbackStepStatus.READY,
            description=(
                "Confirm no exchange connectivity, runtime loop, or order placement is available."
            ),
        ),
        RollbackStep(
            key="operator_review",
            status=RollbackStepStatus.READY,
            description="Record operator review before resuming local operations.",
        ),
    )
    blocked_by = tuple(
        step.description for step in steps if step.status is not RollbackStepStatus.READY
    )
    return RollbackReadinessReport(
        report_only=True,
        automated_rollback_available=False,
        ready=not blocked_by,
        steps=steps,
        blocked_by=blocked_by,
    )


def rollback_report_to_dict(report: RollbackReadinessReport) -> dict[str, object]:
    return {
        "report_only": report.report_only,
        "automated_rollback_available": report.automated_rollback_available,
        "ready": report.ready,
        "steps": [
            {"key": step.key, "status": step.status.value, "description": step.description}
            for step in report.steps
        ],
        "blocked_by": list(report.blocked_by),
        "manual_procedure": [
            "Pause local operations with OPERATOR_TOKEN-protected pause endpoint.",
            "Review /api/v1/operator/audit and /api/v1/operator/runs for the affected window.",
            "Restore reviewed local configuration or data artifacts manually.",
            "Run focused tests and inspect /api/v1/operator/status before resuming.",
            "Resume only after operator review is recorded.",
        ],
    }
