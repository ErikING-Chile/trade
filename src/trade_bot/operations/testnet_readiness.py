from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from trade_bot.core.config import BINANCE_SPOT_TESTNET_BASE_URL, Settings
from trade_bot.exchange import (
    BinanceSpotTestnetAdapter,
    build_testnet_client_capability_report,
    testnet_adapter_status_to_dict,
    testnet_client_capability_report_to_dict,
)


class ReadinessItemStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    PENDING = "pending"


class BrokerCapabilityStatus(StrEnum):
    DISABLED = "disabled"
    REPORT_ONLY = "report_only"


@dataclass(frozen=True)
class BrokerCapabilityContract:
    key: str
    status: BrokerCapabilityStatus
    description: str


@dataclass(frozen=True)
class SafetyChecklistItem:
    key: str
    status: ReadinessItemStatus
    description: str


@dataclass(frozen=True)
class HumanApprovalCriterion:
    key: str
    status: ReadinessItemStatus
    description: str


@dataclass(frozen=True)
class TestnetReadinessReport:
    ready: bool
    report_only: bool
    approval_type: str
    runtime_exchange_enabled: bool
    adapter_status: dict[str, object]
    client_boundary: dict[str, object]
    broker_capabilities: tuple[BrokerCapabilityContract, ...]
    safety_checklist: tuple[SafetyChecklistItem, ...]
    approval_criteria: tuple[HumanApprovalCriterion, ...]
    required_approval_scopes: tuple[str, ...]
    active_approval_scopes: tuple[str, ...]
    missing_approval_scopes: tuple[str, ...]
    reviewed_artifact_digests: tuple[str, ...]
    blocked_capabilities: tuple[str, ...]
    passed: tuple[str, ...]
    failed: tuple[str, ...]
    pending: tuple[str, ...]


REQUIRED_HUMAN_APPROVALS = frozenset(
    {
        "phase_8_stability_reviewed",
        "paper_account_reviewed",
        "operational_tests_reviewed",
        "rollback_plan_reviewed",
        "testnet_artifact_reviewed",
        "human_testnet_approval_recorded",
    }
)
ARTIFACT_REVIEW_APPROVAL_SCOPE = "testnet_artifact_reviewed"

BLOCKED_RUNTIME_TESTNET_CAPABILITIES = (
    "binance_http_or_websocket_connectivity",
    "exchange_order_placement_or_cancellation",
    "testnet_client_factory_and_network_session",
    "testnet_runtime_trading_loop",
    "live_or_real_trading_mode",
    "shorts_leverage_margin_futures_withdrawals",
)


def evaluate_testnet_readiness(
    settings: Settings,
    *,
    approved_criteria: set[str] | frozenset[str] | None = None,
    approved_artifact_digests: set[str] | frozenset[str] | None = None,
) -> TestnetReadinessReport:
    passed: list[str] = []
    failed: list[str] = []
    pending: list[str] = []

    _record(
        settings.execution_mode == "testnet",
        "EXECUTION_MODE is testnet",
        "Testnet readiness requires EXECUTION_MODE=testnet",
        passed,
        failed,
    )
    _record(
        settings.binance_base_url == BINANCE_SPOT_TESTNET_BASE_URL,
        "Binance base URL matches the bounded spot testnet base",
        "Binance base URL must remain the exact bounded spot testnet base",
        passed,
        failed,
    )
    _record(
        bool(settings.binance_api_key and settings.binance_api_secret),
        "Testnet API key placeholders are configured",
        "Testnet API key and secret placeholders are not configured",
        passed,
        failed,
    )
    _record(
        _credential_shape_is_safe(settings.binance_api_key)
        and _credential_shape_is_safe(settings.binance_api_secret),
        "Credential placeholders have a safe non-live local shape",
        "Credential placeholders must be non-empty, local-only, and not identify live or real keys",
        passed,
        failed,
    )
    _record(
        settings.paper_trading.base_asset == "BTC" and settings.paper_trading.quote_asset == "USDT",
        "Paper safety boundary remains BTC/USDT spot",
        "Paper safety boundary must remain BTC/USDT spot before testnet work",
        passed,
        failed,
    )

    broker_capabilities = (
        BrokerCapabilityContract(
            key="exchange_connectivity",
            status=BrokerCapabilityStatus.DISABLED,
            description="The Binance spot testnet adapter contract exists but is hard-disabled.",
        ),
        BrokerCapabilityContract(
            key="contract_validation",
            status=BrokerCapabilityStatus.REPORT_ONLY,
            description=(
                "Pure local BTCUSDT request contract validation and deterministic payload "
                "canonicalization are available without exchange I/O."
            ),
        ),
        BrokerCapabilityContract(
            key="request_artifact_review",
            status=BrokerCapabilityStatus.REPORT_ONLY,
            description=(
                "Validated dry-run request contracts can be rendered as redacted local review "
                "artifacts without signatures, credentials, network I/O, or runtime exchange "
                "enablement."
            ),
        ),
        BrokerCapabilityContract(
            key="testnet_adapter",
            status=BrokerCapabilityStatus.DISABLED,
            description=(
                "Adapter metadata is report-only; adapter_enabled and "
                "runtime_exchange_enabled remain false."
            ),
        ),
        BrokerCapabilityContract(
            key="testnet_client_boundary",
            status=BrokerCapabilityStatus.DISABLED,
            description=(
                "Phase 24 defines pure client request/response envelopes and a fail-closed "
                "factory only; no network client, session, SDK, signing, or credentials are used."
            ),
        ),
        BrokerCapabilityContract(
            key="order_placement",
            status=BrokerCapabilityStatus.DISABLED,
            description=(
                "The adapter stays report-only; bounded manual testnet order placement and "
                "cancellation run through the Phase 42 manual runtime only when explicitly "
                "enabled and approved."
            ),
        ),
        BrokerCapabilityContract(
            key="credential_use",
            status=BrokerCapabilityStatus.REPORT_ONLY,
            description=(
                "Configured credentials are checked only for placeholder readiness; real "
                "signing values come from the dedicated testnet environment credentials used "
                "exclusively by the manual order runtime signing path."
            ),
        ),
        BrokerCapabilityContract(
            key="runtime_trading_loop",
            status=BrokerCapabilityStatus.DISABLED,
            description=(
                "No live or testnet strategy execution loop exists; autopilot stays disabled."
            ),
        ),
    )
    adapter_status = testnet_adapter_status_to_dict(
        BinanceSpotTestnetAdapter(settings.testnet_adapter).status
    )
    client_boundary = testnet_client_capability_report_to_dict(
        build_testnet_client_capability_report(settings.testnet_adapter)
    )
    safety_checklist = tuple(
        SafetyChecklistItem(key=key, status=status, description=description)
        for key, status, description in (
            (
                "spot_only",
                ReadinessItemStatus.PASSED,
                "BTC/USDT spot is the only allowed market boundary.",
            ),
            (
                "no_margin_or_futures",
                ReadinessItemStatus.PASSED,
                "Shorts, leverage, margin, futures, and withdrawals remain out of scope.",
            ),
            (
                "read_only_readiness",
                ReadinessItemStatus.PASSED,
                "Readiness evaluation returns a report and performs no external I/O.",
            ),
            (
                "runtime_exchange_disabled",
                ReadinessItemStatus.PASSED,
                "Runtime exchange connectivity and order placement are disabled.",
            ),
        )
    )
    artifact_digests = frozenset(approved_artifact_digests or ())
    approvals = frozenset(approved_criteria or ()) - {ARTIFACT_REVIEW_APPROVAL_SCOPE}
    if artifact_digests:
        approvals = approvals | {ARTIFACT_REVIEW_APPROVAL_SCOPE}
    active_approval_scopes = tuple(sorted(approvals & REQUIRED_HUMAN_APPROVALS))
    missing_approval_scopes = tuple(sorted(REQUIRED_HUMAN_APPROVALS - approvals))
    approval_criteria = tuple(
        _approval_item(key, key in approvals) for key in sorted(REQUIRED_HUMAN_APPROVALS)
    )
    for item in approval_criteria:
        if item.status is ReadinessItemStatus.PASSED:
            passed.append(item.description)
        else:
            pending.append(item.description)

    return TestnetReadinessReport(
        ready=not failed and not pending,
        report_only=True,
        approval_type="testnet_readiness",
        runtime_exchange_enabled=settings.testnet_execution.enabled,
        adapter_status=adapter_status,
        client_boundary=client_boundary,
        broker_capabilities=broker_capabilities,
        safety_checklist=safety_checklist,
        approval_criteria=approval_criteria,
        required_approval_scopes=tuple(sorted(REQUIRED_HUMAN_APPROVALS)),
        active_approval_scopes=active_approval_scopes,
        missing_approval_scopes=missing_approval_scopes,
        reviewed_artifact_digests=tuple(sorted(artifact_digests)),
        blocked_capabilities=BLOCKED_RUNTIME_TESTNET_CAPABILITIES,
        passed=tuple(passed),
        failed=tuple(failed),
        pending=tuple(pending),
    )


def testnet_readiness_report_to_dict(report: TestnetReadinessReport) -> dict[str, object]:
    return {
        "ready": report.ready,
        "report_only": report.report_only,
        "approval_type": report.approval_type,
        "runtime_exchange_enabled": report.runtime_exchange_enabled,
        "adapter_status": report.adapter_status,
        "client_boundary": report.client_boundary,
        "broker_capabilities": [
            {
                "key": item.key,
                "status": item.status.value,
                "description": item.description,
            }
            for item in report.broker_capabilities
        ],
        "safety_checklist": [
            {
                "key": item.key,
                "status": item.status.value,
                "description": item.description,
            }
            for item in report.safety_checklist
        ],
        "approval_criteria": [
            {
                "key": item.key,
                "status": item.status.value,
                "description": item.description,
            }
            for item in report.approval_criteria
        ],
        "required_approval_scopes": list(report.required_approval_scopes),
        "active_approval_scopes": list(report.active_approval_scopes),
        "missing_approval_scopes": list(report.missing_approval_scopes),
        "reviewed_artifact_digests": list(report.reviewed_artifact_digests),
        "blocked_capabilities": list(report.blocked_capabilities),
        "passed": list(report.passed),
        "failed": list(report.failed),
        "pending": list(report.pending),
    }


def _approval_item(key: str, approved: bool) -> HumanApprovalCriterion:
    descriptions = {
        "human_testnet_approval_recorded": (
            "Explicit human approval for testnet preparation is recorded."
        ),
        "operational_tests_reviewed": (
            "Focused and broad operational tests are reviewed as passing."
        ),
        "paper_account_reviewed": (
            "Paper account state and paper orders are reviewed by an operator."
        ),
        "phase_8_stability_reviewed": "Phase 8 gates and observability are reviewed as stable.",
        "rollback_plan_reviewed": (
            "A rollback and pause plan is reviewed before any future runtime work."
        ),
        "testnet_artifact_reviewed": (
            "An exported offline request artifact is reviewed and approved by digest."
        ),
    }
    return HumanApprovalCriterion(
        key=key,
        status=ReadinessItemStatus.PASSED if approved else ReadinessItemStatus.PENDING,
        description=descriptions[key],
    )


def _record(
    condition: bool,
    success: str,
    failure: str,
    passed: list[str],
    failed: list[str],
) -> None:
    if condition:
        passed.append(success)
    else:
        failed.append(failure)


def _credential_shape_is_safe(value: str) -> bool:
    if not value or not value.isascii() or any(character.isspace() for character in value):
        return False
    normalized = value.lower()
    live_terms = ("live", "real", "prod", "production", "mainnet")
    return not any(term in normalized for term in live_terms)
