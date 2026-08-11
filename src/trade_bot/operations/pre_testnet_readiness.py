from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from trade_bot.core.config import Settings
from trade_bot.operations.gates import (
    apply_operational_pause_gate,
    evaluate_offline_backtest_gate,
    evaluate_offline_import_gate,
    evaluate_paper_operation_gate,
)
from trade_bot.operations.pause import OperationalPauseState
from trade_bot.operations.rollback import evaluate_rollback_readiness
from trade_bot.operations.run_records import RunOutcome, RunRecord, WorkflowType
from trade_bot.operations.testnet_readiness import (
    evaluate_testnet_readiness,
    testnet_readiness_report_to_dict,
)


class PreTestnetSectionStatus(StrEnum):
    PASSED = "passed"
    BLOCKED = "blocked"
    PENDING = "pending"


@dataclass(frozen=True)
class PreTestnetSection:
    key: str
    status: PreTestnetSectionStatus
    summary: str
    evidence: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()


@dataclass(frozen=True)
class PreTestnetReadinessPackage:
    ready: bool
    pre_testnet_ready: bool
    runtime_testnet_ready: bool
    report_only: bool
    runtime_exchange_enabled: bool
    sections: tuple[PreTestnetSection, ...]
    required_approval_scopes: tuple[str, ...]
    active_approval_scopes: tuple[str, ...]
    missing_approval_scopes: tuple[str, ...]
    invalidation_conditions: tuple[str, ...]
    blocked_capabilities: tuple[str, ...]
    testnet_readiness: dict[str, object]


REQUIRED_PRE_TESTNET_APPROVALS = frozenset(
    {
        "ci_quality_evidence_reviewed",
        "operator_auth_posture_reviewed",
        "pause_rollback_plan_reviewed",
        "run_audit_trail_reviewed",
        "paper_backtest_import_readiness_reviewed",
        "explicit_human_pre_testnet_approval_recorded",
    }
)

BLOCKED_PRE_TESTNET_CAPABILITIES = (
    "binance_http_or_websocket_connectivity",
    "exchange_order_placement_or_cancellation",
    "testnet_runtime_trading_loop",
    "live_or_real_trading_mode",
    "shorts_leverage_margin_futures_withdrawals",
)


def evaluate_pre_testnet_readiness_package(
    settings: Settings,
    *,
    active_approval_scopes: set[str] | frozenset[str],
    runtime_testnet_approval_scopes: set[str] | frozenset[str] | None = None,
    runtime_testnet_artifact_digests: set[str] | frozenset[str] | None = None,
    pause_state: OperationalPauseState,
    run_records: tuple[RunRecord, ...],
) -> PreTestnetReadinessPackage:
    active_scopes = frozenset(active_approval_scopes)
    runtime_scopes = frozenset(runtime_testnet_approval_scopes or ())
    missing_approval_scopes = tuple(sorted(REQUIRED_PRE_TESTNET_APPROVALS - active_scopes))
    testnet_report = evaluate_testnet_readiness(
        settings,
        approved_criteria=runtime_scopes,
        approved_artifact_digests=frozenset(runtime_testnet_artifact_digests or ()),
    )
    sections = (
        _quality_section(run_records),
        _operator_auth_section(settings),
        _pause_rollback_section(pause_state),
        _run_audit_approval_section(run_records, active_scopes),
        _paper_backtest_import_section(settings, pause_state),
        _human_approval_section(missing_approval_scopes),
        _runtime_boundary_section(),
    )
    ready = all(section.status is PreTestnetSectionStatus.PASSED for section in sections)
    return PreTestnetReadinessPackage(
        ready=ready,
        pre_testnet_ready=ready,
        runtime_testnet_ready=testnet_report.ready,
        report_only=True,
        runtime_exchange_enabled=False,
        sections=sections,
        required_approval_scopes=tuple(sorted(REQUIRED_PRE_TESTNET_APPROVALS)),
        active_approval_scopes=tuple(sorted(active_scopes & REQUIRED_PRE_TESTNET_APPROVALS)),
        missing_approval_scopes=missing_approval_scopes,
        invalidation_conditions=(
            "Any failed focused or broad quality check",
            "Any revoked or superseded required approval",
            "Any active operational pause that has not been reviewed",
            "Any public output exposing secrets, authorization headers, or absolute paths",
            "Any added exchange connectivity, order placement, or runtime trading loop",
            "Any app_env production startup without strong operator auth",
        ),
        blocked_capabilities=BLOCKED_PRE_TESTNET_CAPABILITIES,
        testnet_readiness=testnet_readiness_report_to_dict(testnet_report),
    )


def pre_testnet_readiness_package_to_dict(
    package: PreTestnetReadinessPackage,
) -> dict[str, object]:
    return {
        "ready": package.ready,
        "pre_testnet_ready": package.pre_testnet_ready,
        "runtime_testnet_ready": package.runtime_testnet_ready,
        "report_only": package.report_only,
        "runtime_exchange_enabled": package.runtime_exchange_enabled,
        "sections": [
            {
                "key": section.key,
                "status": section.status.value,
                "summary": section.summary,
                "evidence": list(section.evidence),
                "blockers": list(section.blockers),
            }
            for section in package.sections
        ],
        "required_approval_scopes": list(package.required_approval_scopes),
        "active_approval_scopes": list(package.active_approval_scopes),
        "missing_approval_scopes": list(package.missing_approval_scopes),
        "invalidation_conditions": list(package.invalidation_conditions),
        "blocked_capabilities": list(package.blocked_capabilities),
        "testnet_readiness": package.testnet_readiness,
    }


def _quality_section(run_records: tuple[RunRecord, ...]) -> PreTestnetSection:
    successful_workflows = _successful_workflows(run_records)
    required = {
        WorkflowType.OFFLINE_IMPORT,
        WorkflowType.OFFLINE_BACKTEST,
        WorkflowType.PAPER_OPERATION,
    }
    missing = tuple(sorted(workflow.value for workflow in required - successful_workflows))
    if missing:
        return PreTestnetSection(
            key="tests_quality_evidence",
            status=PreTestnetSectionStatus.PENDING,
            summary="Local run evidence is incomplete.",
            evidence=tuple(sorted(workflow.value for workflow in successful_workflows)),
            blockers=tuple(f"Missing successful {workflow} run record" for workflow in missing),
        )
    return PreTestnetSection(
        key="tests_quality_evidence",
        status=PreTestnetSectionStatus.PASSED,
        summary="Import, backtest, and paper-operation run evidence is present.",
        evidence=tuple(sorted(workflow.value for workflow in successful_workflows)),
    )


def _operator_auth_section(settings: Settings) -> PreTestnetSection:
    evidence = ["Admin mutations require bearer-token auth"]
    if settings.app_env.lower() in {"prod", "production"}:
        evidence.append("Production startup enforces strong operator auth")
    else:
        evidence.append("Local unset auth keeps admin mutations locked")
    return PreTestnetSection(
        key="operator_auth_posture",
        status=PreTestnetSectionStatus.PASSED,
        summary="Operator auth posture is enforced without disclosing configured secret state.",
        evidence=tuple(evidence),
    )


def _pause_rollback_section(pause_state: OperationalPauseState) -> PreTestnetSection:
    rollback = evaluate_rollback_readiness(pause_state)
    if pause_state.paused:
        return PreTestnetSection(
            key="pause_rollback_availability",
            status=PreTestnetSectionStatus.BLOCKED,
            summary="Operational pause is active and must be resolved before readiness can pass.",
            evidence=("Pause state and rollback report are available",),
            blockers=("Operational pause is active",),
        )
    return PreTestnetSection(
        key="pause_rollback_availability",
        status=PreTestnetSectionStatus.PASSED,
        summary="Pause controls and manual rollback reporting are available.",
        evidence=(
            "Operational pause state is readable",
            "Rollback is report-only" if rollback.report_only else "Rollback report unavailable",
        ),
    )


def _run_audit_approval_section(
    run_records: tuple[RunRecord, ...],
    active_scopes: frozenset[str],
) -> PreTestnetSection:
    if not run_records:
        return PreTestnetSection(
            key="run_audit_approval_state",
            status=PreTestnetSectionStatus.PENDING,
            summary="Run and audit state is readable, but no run records exist yet.",
            blockers=("No local run records available for review",),
        )
    return PreTestnetSection(
        key="run_audit_approval_state",
        status=PreTestnetSectionStatus.PASSED,
        summary="Run records and active approval scopes are available for review.",
        evidence=(
            f"{len(run_records)} run records available",
            f"{len(active_scopes & REQUIRED_PRE_TESTNET_APPROVALS)} "
            "Phase 14 approval scopes active",
        ),
    )


def _paper_backtest_import_section(
    settings: Settings,
    pause_state: OperationalPauseState,
) -> PreTestnetSection:
    safe_import_settings = Settings(execution_mode="backtest")
    safe_paper_settings = Settings(
        execution_mode="paper",
        paper_trading=settings.paper_trading.model_dump(),
    )
    import_gate = evaluate_offline_import_gate(safe_import_settings, input_path="local-candles.csv")
    backtest_gate = evaluate_offline_backtest_gate(Settings(execution_mode="backtest"))
    paper_gate = apply_operational_pause_gate(
        evaluate_paper_operation_gate(safe_paper_settings, operation="query"),
        paused=pause_state.paused,
    )
    blockers = (*import_gate.reasons, *backtest_gate.reasons, *paper_gate.reasons)
    if blockers:
        return PreTestnetSection(
            key="paper_backtest_import_readiness",
            status=PreTestnetSectionStatus.BLOCKED,
            summary="One or more offline/paper gates are blocked.",
            blockers=blockers,
        )
    return PreTestnetSection(
        key="paper_backtest_import_readiness",
        status=PreTestnetSectionStatus.PASSED,
        summary=(
            "Offline import, offline backtest, and paper-query gates are available "
            "in safe modes."
        ),
        evidence=("Local import gate", "Offline backtest gate", "Paper query gate"),
    )


def _human_approval_section(missing_approval_scopes: tuple[str, ...]) -> PreTestnetSection:
    if missing_approval_scopes:
        return PreTestnetSection(
            key="explicit_human_approval",
            status=PreTestnetSectionStatus.PENDING,
            summary="Explicit human approval scopes are incomplete.",
            blockers=missing_approval_scopes,
        )
    return PreTestnetSection(
        key="explicit_human_approval",
        status=PreTestnetSectionStatus.PASSED,
        summary="All required Phase 14 human approval scopes are active.",
    )


def _runtime_boundary_section() -> PreTestnetSection:
    return PreTestnetSection(
        key="runtime_boundary",
        status=PreTestnetSectionStatus.PASSED,
        summary=(
            "Exchange runtime remains disabled; runtime testnet readiness is a separate "
            "future gate."
        ),
        evidence=(
            "No exchange runtime capability is enabled",
            "Nested testnet_readiness is report-only and does not authorize connectivity",
        ),
    )


def _successful_workflows(run_records: tuple[RunRecord, ...]) -> set[WorkflowType]:
    return {
        record.workflow_type
        for record in run_records
        if record.outcome is RunOutcome.SUCCESS
    }
