from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from trade_bot.exchange import TESTNET_ADAPTER_BLOCKED_OPERATIONS, BinanceTestnetRequestContract
from trade_bot.operations.artifact_reviews import (
    ArtifactReview,
    ArtifactReviewDecision,
    ArtifactReviewStatus,
)

PLANNER_PHASE = "phase_23_dry_run_execution_planner"
PLANNER_BLOCKED_CAPABILITIES = (
    "binance_http_or_websocket_connectivity",
    "exchange_order_placement_or_cancellation",
    "live_or_real_trading_mode",
    "testnet_runtime_trading_loop",
    "strategy_execution_loop",
    "shorts_leverage_margin_futures_withdrawals",
    *TESTNET_ADAPTER_BLOCKED_OPERATIONS,
)


@dataclass(frozen=True)
class PlannerSafetyCheck:
    key: str
    passed: bool
    description: str


@dataclass(frozen=True)
class PlannerApprovalEvidence:
    artifact_digest: str
    review_id: str
    decision: str
    reviewed_at: datetime | None


@dataclass(frozen=True)
class DryRunExecutionPlan:
    phase: str
    operation: str
    symbol: str | None
    side: str | None
    order_type: str | None
    quantity: str | None
    canonical_payload_digest: str
    canonical_payload_reference: str
    artifact_digest: str | None
    risk_safety_checks: tuple[PlannerSafetyCheck, ...]
    approval_evidence: PlannerApprovalEvidence | None
    created_at: datetime
    blockers: tuple[str, ...]
    executable: bool
    runtime_exchange_enabled: bool
    blocked_capabilities: tuple[str, ...]


def plan_dry_run_execution(
    contract: BinanceTestnetRequestContract,
    *,
    artifact_digest: str | None = None,
    artifact_reviews: tuple[ArtifactReview, ...] = (),
    created_at: datetime | None = None,
) -> DryRunExecutionPlan:
    created = created_at or datetime.now(UTC)
    if created.tzinfo is None:
        msg = "created_at must be timezone-aware"
        raise ValueError(msg)

    normalized_digest = _normalize_optional_digest(artifact_digest)
    approval_evidence = _find_approved_review(normalized_digest, artifact_reviews)
    blockers = ["Plan is non-executable and cannot authorize exchange actions"]
    if normalized_digest is not None and approval_evidence is None:
        blockers.append("Referenced artifact digest is not reviewed and approved")

    params = dict(contract.params)
    safety_checks = (
        PlannerSafetyCheck(
            key="contract_validated",
            passed=True,
            description="Request contract was validated before planning.",
        ),
        PlannerSafetyCheck(
            key="btc_usdt_spot_only",
            passed=params.get("symbol") in {None, "BTCUSDT"},
            description="Planner is limited to BTCUSDT spot request contracts.",
        ),
        PlannerSafetyCheck(
            key="artifact_digest_approved",
            passed=normalized_digest is None or approval_evidence is not None,
            description="Referenced artifacts must have an approved digest-bound review.",
        ),
        PlannerSafetyCheck(
            key="runtime_exchange_disabled",
            passed=True,
            description="Runtime exchange connectivity remains disabled.",
        ),
        PlannerSafetyCheck(
            key="public_output_sanitized",
            passed=True,
            description="Plan output contains only metadata, references, and digests.",
        ),
    )
    if not all(check.passed for check in safety_checks):
        blockers.append("One or more planner safety checks failed")

    return DryRunExecutionPlan(
        phase=PLANNER_PHASE,
        operation=contract.operation,
        symbol=params.get("symbol"),
        side=params.get("side"),
        order_type=params.get("type"),
        quantity=params.get("quantity"),
        canonical_payload_digest=sha256(contract.canonical_payload.encode("utf-8")).hexdigest(),
        canonical_payload_reference="sha256:canonical_payload",
        artifact_digest=normalized_digest,
        risk_safety_checks=safety_checks,
        approval_evidence=approval_evidence,
        created_at=created.astimezone(UTC),
        blockers=tuple(blockers),
        executable=False,
        runtime_exchange_enabled=False,
        blocked_capabilities=PLANNER_BLOCKED_CAPABILITIES,
    )


def dry_run_execution_plan_to_dict(plan: DryRunExecutionPlan) -> dict[str, Any]:
    return {
        "phase": plan.phase,
        "operation": plan.operation,
        "symbol": plan.symbol,
        "side": plan.side,
        "type": plan.order_type,
        "quantity": plan.quantity,
        "canonical_payload_digest": plan.canonical_payload_digest,
        "canonical_payload_reference": plan.canonical_payload_reference,
        "artifact_digest": plan.artifact_digest,
        "risk_safety_checks": [
            {
                "key": check.key,
                "passed": check.passed,
                "description": check.description,
            }
            for check in plan.risk_safety_checks
        ],
        "approval_evidence": _approval_evidence_to_dict(plan.approval_evidence),
        "created_at": plan.created_at.isoformat(),
        "blockers": list(plan.blockers),
        "executable": plan.executable,
        "runtime_exchange_enabled": plan.runtime_exchange_enabled,
        "blocked_capabilities": list(plan.blocked_capabilities),
    }


def _approval_evidence_to_dict(
    evidence: PlannerApprovalEvidence | None,
) -> dict[str, object] | None:
    if evidence is None:
        return None
    return {
        "artifact_digest": evidence.artifact_digest,
        "review_id": evidence.review_id,
        "decision": evidence.decision,
        "reviewed_at": evidence.reviewed_at.isoformat() if evidence.reviewed_at else None,
    }


def _find_approved_review(
    artifact_digest: str | None,
    artifact_reviews: tuple[ArtifactReview, ...],
) -> PlannerApprovalEvidence | None:
    if artifact_digest is None:
        return None
    for review in artifact_reviews:
        if (
            review.artifact_digest == artifact_digest
            and review.status is ArtifactReviewStatus.REVIEWED
            and review.decision is ArtifactReviewDecision.APPROVED
        ):
            return PlannerApprovalEvidence(
                artifact_digest=review.artifact_digest,
                review_id=review.review_id,
                decision=review.decision.value,
                reviewed_at=review.reviewed_at,
            )
    return None


def _normalize_optional_digest(value: str | None) -> str | None:
    if value is None:
        return None
    digest = value.strip().lower()
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        msg = "artifact_digest must be a SHA-256 hex digest"
        raise ValueError(msg)
    return digest
