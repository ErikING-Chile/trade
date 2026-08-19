from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path, PureWindowsPath
from typing import Annotated, Protocol, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from trade_bot.api.visualizer import build_visualizer_payload
from trade_bot.core.config import Settings, get_settings
from trade_bot.db.session import check_database_ready
from trade_bot.exchange import ContractValidationError, validate_binance_spot_testnet_contract
from trade_bot.operations.allowlist import (
    AllowlistEntry,
    LocalManualTestnetOrderAllowlistRepository,
    allowlist_entry_to_dict,
)
from trade_bot.operations.approvals import (
    LocalApprovalRepository,
    OperatorApproval,
    approval_to_dict,
)
from trade_bot.operations.artifact_reviews import (
    ArtifactReview,
    ArtifactReviewDecision,
    LocalArtifactReviewRepository,
    artifact_review_to_dict,
)
from trade_bot.operations.authenticated_account_shape import (
    authenticated_account_shape_report_to_dict,
    describe_authenticated_account_shape,
)
from trade_bot.operations.authenticated_read_only_fixtures import (
    authenticated_read_only_fixture_report_to_dict,
    describe_authenticated_read_only_fixtures,
)
from trade_bot.operations.authenticated_read_only_gate import (
    AUTHENTICATED_READ_ONLY_APPROVAL_TYPE,
    authenticated_read_only_gate_report_to_dict,
    evaluate_authenticated_read_only_gate,
)
from trade_bot.operations.authenticated_read_only_runtime import (
    AuthenticatedReadOnlyAuditRecord,
    AuthenticatedReadOnlyRuntimeError,
    AuthenticatedReadOnlyTransport,
    LocalAuthenticatedReadOnlyAuditRepository,
    authenticated_audit_record_to_dict,
    run_authenticated_account_snapshot,
)
from trade_bot.operations.authenticated_runtime_preflight import (
    AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
    authenticated_runtime_preflight_report_to_dict,
    evaluate_authenticated_runtime_preflight,
)
from trade_bot.operations.authenticated_transport_boundary import (
    AUTHENTICATED_TRANSPORT_APPROVAL_TYPE,
    authenticated_transport_boundary_report_to_dict,
    evaluate_authenticated_transport_boundary,
)
from trade_bot.operations.authenticated_transport_runtime_gate import (
    AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
    authenticated_transport_runtime_gate_report_to_dict,
    evaluate_authenticated_transport_runtime_gate,
)
from trade_bot.operations.autopilot_runtime import (
    AutopilotAuditRecord,
    AutopilotRuntime,
    AutopilotRuntimeError,
    AutopilotState,
    LocalAutopilotAuditRepository,
    autopilot_audit_record_to_dict,
    build_autopilot_runtime,
)
from trade_bot.operations.execution_planner import (
    dry_run_execution_plan_to_dict,
    plan_dry_run_execution,
)
from trade_bot.operations.gates import (
    OperationGateReport,
    apply_operational_pause_gate,
    evaluate_offline_backtest_gate,
    evaluate_offline_import_gate,
    evaluate_paper_operation_gate,
)
from trade_bot.operations.manual_testnet_order_runtime import (
    LocalManualTestnetOrderAuditRepository,
    LocalManualTestnetOrderProposalRepository,
    ManualLimitBuyOrderRequest,
    ManualLimitBuySignal,
    ManualTestnetOrderAuditRecord,
    ManualTestnetOrderLookup,
    ManualTestnetOrderRuntimeError,
    ManualTestnetOrderTransport,
    audit_manual_testnet_order_allowlist_mutation,
    audit_manual_testnet_order_auth_failure,
    cancel_manual_order,
    confirm_manual_limit_buy_signal_preview,
    fetch_manual_order_status,
    list_manual_open_orders,
    manual_testnet_order_audit_record_to_dict,
    place_manual_limit_buy_order,
    preview_manual_limit_buy_order,
    propose_manual_limit_buy_signal_preview,
)
from trade_bot.operations.market_data_runtime import (
    LocalMarketDataAuditRepository,
    MarketDataAuditRecord,
    market_data_audit_record_to_dict,
)
from trade_bot.operations.pause import (
    LocalOperationalPauseRepository,
    OperationalPauseState,
    pause_event_to_dict,
    pause_state_to_dict,
)
from trade_bot.operations.pre_testnet_readiness import (
    evaluate_pre_testnet_readiness_package,
    pre_testnet_readiness_package_to_dict,
)
from trade_bot.operations.read_only_connectivity_gate import (
    READ_ONLY_CONNECTIVITY_APPROVAL_TYPE,
    evaluate_read_only_connectivity_gate,
    read_only_connectivity_gate_report_to_dict,
)
from trade_bot.operations.read_only_connectivity_runtime import (
    ConnectivityTransport,
    LocalReadOnlyConnectivityAuditRepository,
    ReadOnlyConnectivityAuditRecord,
    ReadOnlyConnectivityRuntimeError,
    audit_record_to_dict,
    read_only_connectivity_attempt_result_to_dict,
    run_read_only_connectivity_exchange_info,
    run_read_only_connectivity_ping,
    run_read_only_connectivity_server_time,
)
from trade_bot.operations.rollback import evaluate_rollback_readiness, rollback_report_to_dict
from trade_bot.operations.run_records import LocalRunRecordRepository, RunRecord, WorkflowType
from trade_bot.operations.snapshot_builder import (
    LocalSnapshotBuilderAuditRepository,
    SnapshotBuilderAuditRecord,
    snapshot_builder_audit_record_to_dict,
)
from trade_bot.operations.strategy_signal_runtime import (
    STRATEGY_SIGNAL_STORED_SNAPSHOT_TTL,
    LocalStrategySignalRepository,
    StrategySignalAuditReasonCode,
    StrategySignalAuditRecord,
    StrategySignalEvaluationInput,
    StrategySignalPreviewError,
    build_strategy_signal_audit_record,
    evaluate_strategy_signal_preview,
    is_strategy_snapshot_stale,
    latest_snapshot_input_from_repository,
    strategy_signal_audit_record_to_dict,
    strategy_signal_evaluation_from_dict,
    strategy_signal_evaluation_to_dict,
)
from trade_bot.operations.testnet_readiness import (
    evaluate_testnet_readiness,
    testnet_readiness_report_to_dict,
)
from trade_bot.paper_trading.broker import Broker, PaperBroker
from trade_bot.paper_trading.models import PaperAccountState
from trade_bot.paper_trading.state_store import (
    JsonPaperStateStore,
    account_state_to_dict,
    order_to_dict,
)
from trade_bot.risk.limits import LimitState
from trade_bot.strategy.models import (
    StructureClassification,
    TimeframeSnapshot,
    TrendClassification,
)

router = APIRouter()
operator_bearer = HTTPBearer(auto_error=False)


class ReadinessChecker(Protocol):
    async def __call__(self) -> bool: ...


class CreateApprovalRequest(BaseModel):
    approval_type: str = Field(min_length=1, max_length=80)
    scope: str = Field(min_length=1, max_length=120)
    reason: str = Field(min_length=1, max_length=500)
    operator_label: str = Field(min_length=1, max_length=120)


class RevokeApprovalRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class CreateArtifactReviewRequest(BaseModel):
    artifact_digest: str = Field(min_length=64, max_length=64)
    reason: str = Field(min_length=1, max_length=500)
    operator_label: str = Field(min_length=1, max_length=120)


class RecordArtifactReviewDecisionRequest(BaseModel):
    decision: ArtifactReviewDecision
    reason: str = Field(min_length=1, max_length=500)
    reviewer_label: str = Field(min_length=1, max_length=120)


class PauseMutationRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    operator_label: str = Field(min_length=1, max_length=120)


class CreateRunEvidenceRequest(BaseModel):
    workflow_type: WorkflowType
    reason: str = Field(min_length=1, max_length=500)
    operator_label: str = Field(min_length=1, max_length=120)
    source: str = Field(min_length=1, max_length=120)


class ManualLimitBuyOrderRequestBody(BaseModel):
    strategy: str | None = Field(default=None, max_length=40)
    symbol: str = Field(min_length=7, max_length=20)
    side: str = Field(min_length=3, max_length=10)
    type: str = Field(min_length=5, max_length=20)
    quantity: str = Field(min_length=1, max_length=40)
    price: str = Field(min_length=1, max_length=40)
    client_order_id: str | None = Field(default=None, alias="clientOrderId", max_length=36)


class ManualLimitBuySignalProposalRequestBody(BaseModel):
    signal_type: str = Field(alias="signalType", min_length=1, max_length=40)
    entry: str = Field(min_length=1, max_length=40)
    stop: str = Field(min_length=1, max_length=40)
    target: str = Field(min_length=1, max_length=40)
    timeframe: str | None = Field(default=None, max_length=20)
    client_order_id: str | None = Field(default=None, alias="clientOrderId", max_length=36)


class ManualLimitBuyProposalConfirmRequestBody(BaseModel):
    proposal_id: str = Field(alias="proposalId", min_length=1, max_length=40)
    preview: ManualLimitBuyOrderRequestBody


class ManualTestnetOrderAllowlistApproveRequestBody(BaseModel):
    strategy: str = Field(min_length=1, max_length=40)
    symbol: str = Field(min_length=7, max_length=20)
    reason: str = Field(default="Manual operator approval", min_length=1, max_length=200)
    operator_label: str = Field(alias="operatorLabel", min_length=1, max_length=80)


class StrategyTimeframeSnapshotBody(BaseModel):
    timeframe: str = Field(min_length=2, max_length=4)
    current_index: int = Field(alias="currentIndex", ge=0)
    close: str = Field(min_length=1, max_length=40)
    high: str = Field(min_length=1, max_length=40)
    low: str = Field(min_length=1, max_length=40)
    ema_fast: str = Field(alias="emaFast", min_length=1, max_length=40)
    ema_mid: str = Field(alias="emaMid", min_length=1, max_length=40)
    ema_slow: str = Field(alias="emaSlow", min_length=1, max_length=40)
    atr: str = Field(min_length=1, max_length=40)
    adx: str = Field(min_length=1, max_length=40)
    plus_di: str = Field(alias="plusDi", min_length=1, max_length=40)
    minus_di: str = Field(alias="minusDi", min_length=1, max_length=40)
    structure: str = Field(min_length=1, max_length=20)
    trend: str = Field(min_length=1, max_length=20)
    break_of_structure: bool = Field(default=False, alias="breakOfStructure")
    change_of_character: bool = Field(default=False, alias="changeOfCharacter")
    squeeze_active: bool = Field(default=False, alias="squeezeActive")
    squeeze_released: bool = Field(default=False, alias="squeezeReleased")
    momentum: str = Field(default="0", max_length=40)
    previous_momentum: str = Field(default="0", alias="previousMomentum", max_length=40)
    nearest_support: str | None = Field(default=None, alias="nearestSupport", max_length=40)
    nearest_resistance: str | None = Field(default=None, alias="nearestResistance", max_length=40)
    last_swing_low: str | None = Field(default=None, alias="lastSwingLow", max_length=40)
    last_swing_high: str | None = Field(default=None, alias="lastSwingHigh", max_length=40)
    wyckoff: str = Field(default="neutral", max_length=40)
    closed: bool = True


class StrategyLimitStateBody(BaseModel):
    daily_loss_fraction: str = Field(default="0", alias="dailyLossFraction", max_length=20)
    weekly_loss_fraction: str = Field(default="0", alias="weeklyLossFraction", max_length=20)
    consecutive_losses: int = Field(default=0, alias="consecutiveLosses", ge=0)
    bars_since_last_loss: int | None = Field(default=None, alias="barsSinceLastLoss", ge=0)


class StrategyMarketSnapshotBody(BaseModel):
    label: str | None = Field(default=None, max_length=80)
    four_hour: StrategyTimeframeSnapshotBody = Field(alias="fourHour")
    one_hour: StrategyTimeframeSnapshotBody = Field(alias="oneHour")
    equity: str = Field(default="10000", max_length=40)
    current_open_positions: int = Field(default=0, alias="currentOpenPositions", ge=0)
    limit_state: StrategyLimitStateBody = Field(
        default_factory=StrategyLimitStateBody,
        alias="limitState",
    )


class StrategyProposalPreviewRequestBody(BaseModel):
    market_snapshot: StrategyMarketSnapshotBody | None = Field(default=None, alias="marketSnapshot")
    use_stored_snapshot: bool = Field(default=False, alias="useStoredSnapshot")


def get_readiness_checker() -> ReadinessChecker:
    return check_database_ready


def require_operator_auth(
    settings: Annotated[Settings, Depends(get_settings)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
) -> None:
    if not settings.operator_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operator token is not configured",
        )
    if credentials is None or not secrets.compare_digest(
        credentials.credentials,
        settings.operator_token,
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid operator token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def create_initial_paper_state(settings: Settings) -> PaperAccountState:
    return PaperAccountState(
        quote_asset=settings.paper_trading.quote_asset,
        base_asset=settings.paper_trading.base_asset,
        quote_balance=settings.paper_trading.initial_balance,
    )


def get_paper_broker(settings: Annotated[Settings, Depends(get_settings)]) -> Broker:
    pause = LocalOperationalPauseRepository(settings.operational_pause_file).get_state()
    gate = apply_operational_pause_gate(
        evaluate_paper_operation_gate(settings, operation="api"),
        paused=pause.paused,
    )
    if not gate.allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="; ".join(gate.reasons),
        )
    store = JsonPaperStateStore(
        settings.paper_trading.state_file,
        create_initial_paper_state(settings),
    )
    return PaperBroker(
        store,
        taker_fee=settings.paper_trading.taker_fee,
        slippage_percentage=settings.paper_trading.slippage_percentage,
        minimum_notional=settings.paper_trading.minimum_notional,
    )


def get_run_record_repository(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LocalRunRecordRepository:
    return LocalRunRecordRepository(settings.run_records_file)


def get_approval_repository(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LocalApprovalRepository:
    return LocalApprovalRepository(settings.operator_approvals_file)


def get_artifact_review_repository(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LocalArtifactReviewRepository:
    return LocalArtifactReviewRepository(settings.artifact_reviews_file)


def get_pause_repository(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LocalOperationalPauseRepository:
    return LocalOperationalPauseRepository(settings.operational_pause_file)


def get_autopilot_runtime(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> AutopilotRuntime:
    """U1: return the lifespan-created shared runtime when present so operator
    endpoints and the background loop observe the same instance/state; otherwise
    lazily create one shared per-app runtime (no-lifespan contexts) so endpoints
    never observe divergent instances."""
    shared = getattr(request.app.state, "autopilot_runtime", None)
    if not isinstance(shared, AutopilotRuntime):
        shared = build_autopilot_runtime(settings)
        request.app.state.autopilot_runtime = shared
    return shared


def get_autopilot_audit_repository(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LocalAutopilotAuditRepository:
    return LocalAutopilotAuditRepository(settings.autopilot_audit_file)


def get_market_data_audit_repository(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LocalMarketDataAuditRepository:
    return LocalMarketDataAuditRepository(settings.market_data_audit_file)


def get_snapshot_builder_audit_repository(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LocalSnapshotBuilderAuditRepository:
    return LocalSnapshotBuilderAuditRepository(settings.snapshot_builder_audit_file)


def _autopilot_state_to_safe_dict(state: AutopilotState) -> dict[str, object]:
    return {
        "status": state.status.value,
        "run_id": state.run_id,
        "stop_reason": state.stop_reason,
        "consecutive_losses": state.consecutive_losses,
        "placement_failures": state.placement_failures,
        "loop_error_count": state.loop_error_count,
        "open_position": (
            None
            if state.open_position is None
            else {
                "entry": str(state.open_position.entry),
                "stop": str(state.open_position.stop),
                "target": str(state.open_position.target),
            }
        ),
        "pending_order": (
            None
            if state.pending_order is None
            else {
                "order_id": state.pending_order.order_id,
                "entry": str(state.pending_order.entry),
                "stop": str(state.pending_order.stop),
                "target": str(state.pending_order.target),
            }
        ),
    }


def get_read_only_connectivity_audit_repository(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LocalReadOnlyConnectivityAuditRepository:
    return LocalReadOnlyConnectivityAuditRepository(settings.read_only_connectivity_audit_file)


def get_authenticated_read_only_audit_repository(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LocalAuthenticatedReadOnlyAuditRepository:
    return LocalAuthenticatedReadOnlyAuditRepository(
        Path(settings.read_only_connectivity_audit_file).with_name(
            "authenticated_read_only_runtime_audit.jsonl"
        )
    )


def get_manual_testnet_order_audit_repository(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LocalManualTestnetOrderAuditRepository:
    return LocalManualTestnetOrderAuditRepository(
        Path(settings.read_only_connectivity_audit_file).with_name(
            "manual_testnet_order_runtime_audit.jsonl"
        )
    )


def get_manual_testnet_order_proposal_repository(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LocalManualTestnetOrderProposalRepository:
    return LocalManualTestnetOrderProposalRepository(
        Path(settings.read_only_connectivity_audit_file).with_name(
            "manual_testnet_order_proposals.json"
        )
    )


def get_manual_testnet_order_allowlist_repository(
    settings: Annotated[Settings, Depends(get_settings)],
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
) -> LocalManualTestnetOrderAllowlistRepository:

    def audit_sink(
        operation: str, entry: AllowlistEntry, operator_label: str
    ) -> None:
        metadata = allowlist_entry_to_dict(entry)
        metadata["operator_label"] = operator_label
        audit_manual_testnet_order_allowlist_mutation(
            settings,
            audits=audits,
            operation=f"manual_testnet_order_allowlist_{operation}",
            reason=f"Manual testnet order allowlist entry {operation}d",
            response_metadata=metadata,
        )

    return LocalManualTestnetOrderAllowlistRepository(
        Path(settings.read_only_connectivity_audit_file).with_name(
            "manual_testnet_order_allowlist.json"
        ),
        audit_sink=audit_sink,
    )


def get_strategy_signal_repository(
    settings: Annotated[Settings, Depends(get_settings)],
) -> LocalStrategySignalRepository:
    return LocalStrategySignalRepository(
        Path(settings.read_only_connectivity_audit_file).with_name("strategy_signal_runtime.json")
    )


def get_ping_transport() -> ConnectivityTransport | None:
    return None


def get_server_time_transport() -> ConnectivityTransport | None:
    return None


def get_exchange_info_transport() -> ConnectivityTransport | None:
    return None


def get_authenticated_account_snapshot_transport() -> AuthenticatedReadOnlyTransport | None:
    return None


def get_manual_limit_buy_place_transport() -> ManualTestnetOrderTransport | None:
    return None


def get_manual_order_status_transport() -> ManualTestnetOrderTransport | None:
    return None


def get_manual_open_orders_transport() -> ManualTestnetOrderTransport | None:
    return None


def get_manual_order_cancel_transport() -> ManualTestnetOrderTransport | None:
    return None


def _require_manual_testnet_order_operator_auth(
    *,
    settings: Settings,
    credentials: HTTPAuthorizationCredentials | None,
    audits: LocalManualTestnetOrderAuditRepository,
    operation: str,
) -> None:
    if not settings.operator_token:
        record = audit_manual_testnet_order_auth_failure(
            settings,
            audits=audits,
            operation=operation,
            reason="Operator token is not configured",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "message": "Operator token is not configured",
                "audit_record": cast(
                    "dict[str, object]",
                    _sanitize_public_value(manual_testnet_order_audit_record_to_dict(record)),
                ),
            },
        )
    if credentials is None or not secrets.compare_digest(
        credentials.credentials,
        settings.operator_token,
    ):
        record = audit_manual_testnet_order_auth_failure(
            settings,
            audits=audits,
            operation=operation,
            reason="Invalid operator token",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "message": "Invalid operator token",
                "audit_record": cast(
                    "dict[str, object]",
                    _sanitize_public_value(manual_testnet_order_audit_record_to_dict(record)),
                ),
            },
            headers={"WWW-Authenticate": "Bearer"},
        )


def _require_manual_testnet_execution_scope(*, settings: Settings) -> None:
    if settings.execution_mode != "testnet":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "message": (
                    "Manual testnet order allowlist management "
                    "requires EXECUTION_MODE=testnet"
                )
            },
        )
    if not settings.testnet_execution.enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"message": "Manual testnet order execution is disabled"},
        )


@router.get("/health")
async def health(settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, str]:
    return {
        "status": "ok",
        "app": settings.app_name,
        "environment": settings.app_env,
        "execution_mode": settings.execution_mode,
    }


@router.get("/ready")
async def ready(
    checker: Annotated[ReadinessChecker, Depends(get_readiness_checker)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
) -> dict[str, str]:
    if not await checker():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is not ready",
        )
    if pause.get_state().paused:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operations are paused",
        )
    return {"status": "ready"}


@router.get("/api/v1/operator/status")
async def get_operator_status(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    connectivity_audits: Annotated[
        LocalReadOnlyConnectivityAuditRepository,
        Depends(get_read_only_connectivity_audit_repository),
    ],
    authenticated_audits: Annotated[
        LocalAuthenticatedReadOnlyAuditRepository,
        Depends(get_authenticated_read_only_audit_repository),
    ],
    manual_order_audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    manual_order_proposals: Annotated[
        LocalManualTestnetOrderProposalRepository,
        Depends(get_manual_testnet_order_proposal_repository),
    ],
    strategy_signal_repository: Annotated[
        LocalStrategySignalRepository,
        Depends(get_strategy_signal_repository),
    ],
) -> dict[str, object]:
    pause_state = pause.get_state()
    paper_gate = apply_operational_pause_gate(
        evaluate_paper_operation_gate(settings, operation="query"),
        paused=pause_state.paused,
    )
    active_testnet_approvals = approvals.active_scopes("testnet_readiness")
    active_pre_testnet_approvals = approvals.active_scopes("pre_testnet_readiness")
    active_read_only_connectivity_approvals = approvals.active_scopes(
        READ_ONLY_CONNECTIVITY_APPROVAL_TYPE
    )
    active_authenticated_read_only_approvals = approvals.active_scopes(
        AUTHENTICATED_READ_ONLY_APPROVAL_TYPE
    )
    active_authenticated_transport_approvals = approvals.active_scopes(
        AUTHENTICATED_TRANSPORT_APPROVAL_TYPE
    )
    active_authenticated_transport_runtime_approvals = approvals.active_scopes(
        AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE
    )
    active_authenticated_runtime_preflight_approvals = approvals.active_scopes(
        AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE
    )
    testnet_report = evaluate_testnet_readiness(
        settings,
        approved_criteria=active_testnet_approvals,
        approved_artifact_digests=artifact_reviews.approved_digests(),
    )
    pre_testnet_package = evaluate_pre_testnet_readiness_package(
        settings,
        active_approval_scopes=active_pre_testnet_approvals,
        runtime_testnet_approval_scopes=active_testnet_approvals,
        runtime_testnet_artifact_digests=artifact_reviews.approved_digests(),
        pause_state=pause_state,
        run_records=runs.list_records(),
    )
    rollback = evaluate_rollback_readiness(pause_state)
    read_only_connectivity_gate = evaluate_read_only_connectivity_gate(
        active_approval_scopes=active_read_only_connectivity_approvals
    )
    authenticated_read_only_gate = evaluate_authenticated_read_only_gate(
        active_approval_scopes=active_authenticated_read_only_approvals
    )
    authenticated_transport_boundary = evaluate_authenticated_transport_boundary(
        active_approval_scopes=active_authenticated_transport_approvals
    )
    authenticated_transport_runtime_gate = evaluate_authenticated_transport_runtime_gate(
        active_approval_scopes=active_authenticated_transport_runtime_approvals,
        authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
        authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
    )
    authenticated_runtime_preflight = evaluate_authenticated_runtime_preflight(
        binance_base_url=settings.binance_base_url,
        active_approval_scopes=active_authenticated_runtime_preflight_approvals,
        approved_artifact_review_present=bool(artifact_reviews.approved_digests()),
        authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate.ready,
        authenticated_transport_runtime_gate_approved=(
            "explicit_human_authenticated_transport_runtime_gate_approval_recorded"
            in active_authenticated_transport_runtime_approvals
        ),
        authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
        authenticated_account_shape_approved=(
            "phase30_account_shape_reviewed" in active_authenticated_transport_runtime_approvals
        ),
    )
    authenticated_account_shape = describe_authenticated_account_shape()
    authenticated_read_only_fixtures = describe_authenticated_read_only_fixtures()
    latest_connectivity_audit = connectivity_audits.latest_record()
    latest_authenticated_audit = authenticated_audits.latest_record()
    latest_manual_order_audit = manual_order_audits.latest_record()
    latest_strategy_signal = strategy_signal_repository.get_latest()
    latest_strategy_signal_audit = strategy_signal_repository.latest_audit_record()
    return {
        "status": "ok",
        "mode": settings.execution_mode,
        "trading_mode": {
            "setup_timeframe": settings.trading_mode.setup_timeframe,
            "context_timeframe": settings.trading_mode.context_timeframe,
        },
        "safety_gates": {
            "offline_import": _gate_to_dict(
                evaluate_offline_import_gate(settings, input_path="local-candles.csv")
            ),
            "offline_backtest": _gate_to_dict(evaluate_offline_backtest_gate(settings)),
            "paper_query": _gate_to_dict(paper_gate),
        },
        "paper_account": {
            "available": paper_gate.allowed,
            "account_endpoint": "/api/v1/paper/account",
            "orders_endpoint": "/api/v1/paper/orders",
            "reset_endpoint": "/api/v1/paper/reset",
            "state_storage": "local_json_file",
        },
        "testnet_readiness": testnet_readiness_report_to_dict(testnet_report),
        "testnet_adapter": testnet_report.adapter_status,
        "testnet_client_boundary": testnet_report.client_boundary,
        "read_only_connectivity_gate": {
            "endpoint": "/api/v1/operator/read-only-connectivity-gate",
            **read_only_connectivity_gate_report_to_dict(read_only_connectivity_gate),
        },
        "authenticated_read_only_gate": {
            "endpoint": "/api/v1/operator/authenticated-read-only-gate",
            **authenticated_read_only_gate_report_to_dict(authenticated_read_only_gate),
        },
        "authenticated_transport_boundary": {
            "endpoint": "/api/v1/operator/authenticated-transport-boundary",
            **authenticated_transport_boundary_report_to_dict(authenticated_transport_boundary),
        },
        "authenticated_transport_runtime_gate": {
            "endpoint": "/api/v1/operator/authenticated-transport-runtime-gate",
            **authenticated_transport_runtime_gate_report_to_dict(
                authenticated_transport_runtime_gate
            ),
            "progress": {
                "required_scope_count": len(
                    authenticated_transport_runtime_gate.required_approval_scopes
                ),
                "active_scope_count": len(
                    authenticated_transport_runtime_gate.active_approval_scopes
                ),
                "missing_scope_count": len(
                    authenticated_transport_runtime_gate.missing_approval_scopes
                ),
                "prerequisite_gate_count": len(
                    authenticated_transport_runtime_gate.prerequisite_gates
                ),
                "passed_prerequisite_gate_count": sum(
                    1
                    for item in authenticated_transport_runtime_gate.prerequisite_gates
                    if item.status.value == "passed"
                ),
            },
        },
        "authenticated_runtime_preflight": {
            "endpoint": "/api/v1/operator/authenticated-runtime-preflight",
            **authenticated_runtime_preflight_report_to_dict(authenticated_runtime_preflight),
            "progress": {
                "checklist_item_count": len(authenticated_runtime_preflight.checklist),
                "passed_checklist_item_count": sum(
                    1
                    for item in authenticated_runtime_preflight.checklist
                    if item.status.value == "passed"
                ),
                "required_scope_count": len(
                    authenticated_runtime_preflight.required_approval_scopes
                ),
                "active_scope_count": len(authenticated_runtime_preflight.active_approval_scopes),
                "missing_scope_count": len(authenticated_runtime_preflight.missing_approval_scopes),
                "operator_checkpoint_count": len(
                    authenticated_runtime_preflight.operator_checkpoints
                ),
                "failure_example_count": len(authenticated_runtime_preflight.failure_examples),
            },
        },
        "authenticated_read_only_shape": {
            "endpoint": "/api/v1/operator/authenticated-read-only-shape",
            "endpoint_key": authenticated_account_shape.endpoint_key,
            "schema_version": authenticated_account_shape.schema_version,
            "report_only": authenticated_account_shape.report_only,
            "authenticated_read_only_enabled": (
                authenticated_account_shape.authenticated_read_only_enabled
            ),
            "runtime_exchange_enabled": authenticated_account_shape.runtime_exchange_enabled,
            "connectivity_enabled": authenticated_account_shape.connectivity_enabled,
            "credential_values_used": authenticated_account_shape.credential_values_used,
            "signing_used": authenticated_account_shape.signing_used,
            "raw_payload_exposed": authenticated_account_shape.raw_payload_exposed,
            "allowed_top_level_fields": list(authenticated_account_shape.allowed_top_level_fields),
            "allowed_balance_fields": list(authenticated_account_shape.allowed_balance_fields),
            "zero_balance_assets_included": False,
            "decimal_encoding": "fixed_point_string",
            "asset_scope": ["BTC", "USDT"],
        },
        "authenticated_read_only_fixtures": {
            "endpoint": "/api/v1/operator/authenticated-read-only-fixtures",
            "endpoint_key": authenticated_read_only_fixtures.endpoint_key,
            "fixture_version": authenticated_read_only_fixtures.fixture_version,
            "sanitized_shape_schema_version": (
                authenticated_read_only_fixtures.sanitized_shape_schema_version
            ),
            "report_only": authenticated_read_only_fixtures.report_only,
            "authenticated_read_only_enabled": (
                authenticated_read_only_fixtures.authenticated_read_only_enabled
            ),
            "connectivity_enabled": authenticated_read_only_fixtures.connectivity_enabled,
            "transport_implemented": authenticated_read_only_fixtures.transport_implemented,
            "signing_implemented": authenticated_read_only_fixtures.signing_implemented,
            "auth_headers_constructed": (
                authenticated_read_only_fixtures.auth_headers_constructed
            ),
            "runtime_exchange_enabled": authenticated_read_only_fixtures.runtime_exchange_enabled,
            "credential_values_used": authenticated_read_only_fixtures.credential_values_used,
            "settings_secrets_used": authenticated_read_only_fixtures.settings_secrets_used,
            "raw_fixture_fields": list(authenticated_read_only_fixtures.raw_fixture_fields),
            "raw_balance_fixture_fields": list(
                authenticated_read_only_fixtures.raw_balance_fixture_fields
            ),
            "sanitized_top_level_fields": list(
                authenticated_read_only_fixtures.sanitized_top_level_fields
            ),
            "sanitized_balance_fields": list(
                authenticated_read_only_fixtures.sanitized_balance_fields
            ),
            "mapping_rule_count": len(authenticated_read_only_fixtures.mapping_rules),
            "failure_policy_example_keys": [
                item.key for item in authenticated_read_only_fixtures.failure_policy_examples
            ],
            "failure_policy_handler_implemented": False,
        },
        "read_only_connectivity_runtime": {
            "operation_endpoints": {
                "ping": "/api/v1/operator/read-only-connectivity/ping",
                "server_time": "/api/v1/operator/read-only-connectivity/server-time",
                "exchange_info": "/api/v1/operator/read-only-connectivity/exchange-info",
            },
            "audit_endpoint": "/api/v1/operator/read-only-connectivity/audit",
            "available_operations": list(
                settings.read_only_connectivity_runtime.available_operations
            ),
            "read_only_runtime_enabled": settings.read_only_connectivity_runtime.enabled,
            "runtime_exchange_enabled": False,
            "credential_values_used": False,
            "timeout_seconds": settings.read_only_connectivity_runtime.timeout_seconds,
            "minimum_interval_seconds": (
                settings.read_only_connectivity_runtime.minimum_interval_seconds
            ),
            "mutation_auth_required": True,
            "audit_count": len(connectivity_audits.list_records()),
            "audit_storage": _sanitize_public_value(connectivity_audits.storage_status()),
            "last_audit": (
                _sanitize_public_value(audit_record_to_dict(latest_connectivity_audit))
                if latest_connectivity_audit is not None
                else None
            ),
            "non_goals": [
                "order_placement",
                "order_cancellation",
                "account_endpoints",
                "broad_exchange_metadata_catalog",
                "websocket_streaming",
                "runtime_trading_loop",
                "live_or_real_trading",
            ],
        },
        "authenticated_read_only_runtime": {
            "operation_endpoints": {
                "account_snapshot": "/api/v1/operator/authenticated-read-only/account-snapshot"
            },
            "audit_endpoint": "/api/v1/operator/authenticated-read-only/audit",
            "available_operations": list(
                settings.authenticated_read_only_runtime.available_operations
            ),
            "authenticated_read_only_runtime_enabled": (
                settings.authenticated_read_only_runtime.enabled
            ),
            "runtime_exchange_enabled": False,
            "credential_values_used": False,
            "signing_used": False,
            "timeout_seconds": settings.authenticated_read_only_runtime.timeout_seconds,
            "minimum_interval_seconds": (
                settings.authenticated_read_only_runtime.minimum_interval_seconds
            ),
            "recv_window_ms": settings.authenticated_read_only_runtime.recv_window_ms,
            "response_shape_endpoint": "/api/v1/operator/authenticated-read-only-shape",
            "mutation_auth_required": True,
            "audit_count": len(authenticated_audits.list_records()),
            "audit_storage": _sanitize_public_value(authenticated_audits.storage_status()),
            "last_audit": (
                _sanitize_public_value(authenticated_audit_record_to_dict(latest_authenticated_audit))
                if latest_authenticated_audit is not None
                else None
            ),
            "non_goals": [
                "order_placement",
                "order_cancellation",
                "open_orders",
                "trade_history",
                "websocket_streaming",
                "runtime_trading_loop",
                "live_or_real_trading",
            ],
        },
        "manual_testnet_order_runtime": {
            "operation_endpoints": {
                "manual_limit_buy_preview_proposal": (
                    "/api/v1/operator/manual-testnet-order/proposal-preview"
                ),
                "manual_limit_buy_preview": "/api/v1/operator/manual-testnet-order/preview",
                "manual_limit_buy_place_confirmation": (
                    "/api/v1/operator/manual-testnet-order/proposal-confirm"
                ),
                "manual_limit_buy_place": "/api/v1/operator/manual-testnet-order/place",
                "manual_order_status_fetch": "/api/v1/operator/manual-testnet-order/order",
                "manual_open_orders_list": "/api/v1/operator/manual-testnet-order/open-orders",
                "manual_order_cancel": "/api/v1/operator/manual-testnet-order/order",
            },
            "audit_endpoint": "/api/v1/operator/manual-testnet-order/audit",
            "available_operations": list(
                settings.manual_testnet_order_runtime.available_operations
            ),
            "manual_testnet_order_runtime_enabled": settings.manual_testnet_order_runtime.enabled,
            "runtime_exchange_enabled": False,
            "credential_values_used": False,
            "signing_used": False,
            "timeout_seconds": settings.manual_testnet_order_runtime.timeout_seconds,
            "minimum_interval_seconds": (
                settings.manual_testnet_order_runtime.minimum_interval_seconds
            ),
            "recv_window_ms": settings.manual_testnet_order_runtime.recv_window_ms,
            "fixed_order_constraints": {
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "time_in_force": "GTC",
                "quantity_max": "0.01000000",
                "price_decimal_places_max": 2,
            },
            "proposal_workflow": {
                "signal_preview_only": True,
                "preview_persists_short_lived_local_proposal": True,
                "explicit_confirmation_required": True,
                "proposal_ttl_seconds": 600,
                "automated_placement": False,
            },
            "mutation_auth_required": True,
            "audit_count": len(manual_order_audits.list_records()),
            "audit_storage": _sanitize_public_value(manual_order_audits.storage_status()),
            "proposal_storage": _sanitize_public_value(
                manual_order_proposals.storage_status()
            ),
            "last_audit": (
                _sanitize_public_value(manual_testnet_order_audit_record_to_dict(latest_manual_order_audit))
                if latest_manual_order_audit is not None
                else None
            ),
            "non_goals": [
                "sell_orders",
                "market_orders",
                "shorts",
                "leverage",
                "margin",
                "futures",
                "withdrawals",
                "websocket_streaming",
                "runtime_trading_loop",
                "live_or_real_trading",
                "autonomous_order_execution",
            ],
        },
        "strategy_signal_runtime": {
            "endpoint": "/api/v1/operator/strategy/proposal-preview",
            "report_only_until_confirm": True,
            "uses_existing_confirmation_boundary": True,
            "operator_snapshot_required_when_no_stored_snapshot": True,
            "stores_latest_operator_snapshot_locally": True,
            "stored_snapshot_ttl_seconds": int(
                STRATEGY_SIGNAL_STORED_SNAPSHOT_TTL.total_seconds()
            ),
            "automated_placement": False,
            "fixed_order_constraints": {
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "time_in_force": "GTC",
            },
            "snapshot_storage": cast(
                "dict[str, object] | None",
                _sanitize_public_value(strategy_signal_repository.storage_status()),
            ),
            "audit_count": len(strategy_signal_repository.list_audit_records()),
            "audit_storage": cast(
                "dict[str, object] | None",
                _sanitize_public_value(strategy_signal_repository.audit_storage_status()),
            ),
            "latest_evaluation": (
                cast(
                    "dict[str, object]",
                    _sanitize_public_value(
                        strategy_signal_evaluation_to_dict(latest_strategy_signal)
                    ),
                )
                if latest_strategy_signal is not None
                else None
            ),
            "last_audit": (
                cast(
                    "dict[str, object]",
                    _sanitize_public_value(
                        strategy_signal_audit_record_to_dict(latest_strategy_signal_audit)
                    ),
                )
                if latest_strategy_signal_audit is not None
                else None
            ),
        },
        "offline_request_artifacts": {
            "available": bool(
                testnet_report.adapter_status.get("request_artifact_review_available")
            ),
            "export_available": bool(
                testnet_report.adapter_status.get("request_artifact_export_available")
            ),
            "report_only": True,
            "runtime_exchange_enabled": False,
            "storage": "optional_local_json_file",
            "review_endpoint": "/api/v1/operator/artifact-reviews",
            "approved_review_count": len(artifact_reviews.approved_digests()),
            "public_output": "redacted_no_signatures_no_authorization_headers_no_credentials",
        },
        "dry_run_execution_planner": {
            "available": True,
            "endpoint": "/api/v1/operator/execution-plan/preview",
            "report_only": True,
            "executable": False,
            "runtime_exchange_enabled": False,
            "requires_approved_artifact_digest_when_referenced": True,
            "mutation_auth_required": False,
            "storage": "none",
        },
        "pre_testnet_package": {
            "endpoint": "/api/v1/operator/pre-testnet",
            "ready": pre_testnet_package.ready,
            "pre_testnet_ready": pre_testnet_package.pre_testnet_ready,
            "runtime_testnet_ready": pre_testnet_package.runtime_testnet_ready,
            "report_only": True,
            "runtime_exchange_enabled": False,
        },
        "run_records": {
            "storage": "local_json_repository",
            "workflows": ["offline_import", "offline_backtest", "paper_operation"],
            "count": len(runs.list_records()),
            "recent_endpoint": "/api/v1/operator/runs",
            "evidence_capture_endpoint": "/api/v1/operator/runs/evidence",
            "mutation_auth_required": True,
        },
        "approvals": {
            "storage": "local_json_repository",
            "count": len(approvals.list_approvals()),
            "active_pre_testnet_readiness_scopes": sorted(active_pre_testnet_approvals),
            "active_testnet_readiness_scopes": sorted(active_testnet_approvals),
            "active_read_only_connectivity_approval_scopes": sorted(
                active_read_only_connectivity_approvals
            ),
            "active_authenticated_read_only_design_approval_scopes": sorted(
                active_authenticated_read_only_approvals
            ),
            "active_authenticated_transport_design_approval_scopes": sorted(
                active_authenticated_transport_approvals
            ),
            "active_authenticated_transport_runtime_gate_approval_scopes": sorted(
                active_authenticated_transport_runtime_approvals
            ),
            "active_authenticated_runtime_preflight_approval_scopes": sorted(
                active_authenticated_runtime_preflight_approvals
            ),
            "endpoint": "/api/v1/operator/approvals",
            "mutation_auth_required": True,
        },
        "artifact_reviews": {
            "storage": "local_json_repository",
            "count": len(artifact_reviews.list_reviews()),
            "approved_count": len(artifact_reviews.approved_digests()),
            "endpoint": "/api/v1/operator/artifact-reviews",
            "mutation_auth_required": True,
            "binding": "approved_reviews_bind_to_artifact_digest",
        },
        "operational_pause": {
            "endpoint": "/api/v1/operator/pause",
            "mutation_auth_required": True,
            "state": _pause_state_to_safe_dict(pause_state),
        },
        "autopilot": (
            None
            if not settings.autopilot.enabled
            else {
                "storage": "local_json_repositories",
                "endpoint": "/api/v1/operator/autopilot",
                "mutation_auth_required": True,
                **_autopilot_state_to_safe_dict(
                    get_autopilot_runtime(request, settings).get_state()
                ),
                "audit_storage": _sanitize_public_value(
                    LocalAutopilotAuditRepository(
                        settings.autopilot_audit_file
                    ).storage_status()
                ),
            }
        ),
        "audit": {
            "endpoint": "/api/v1/operator/audit",
            "sources": [
                "run_records",
                "operator_approvals",
                "artifact_reviews",
                "operational_pause",
                "read_only_connectivity_audit",
                "authenticated_read_only_runtime_audit",
                "manual_testnet_order_runtime_audit",
                "strategy_signal_runtime_audit",
                "market_data_runtime_audit",
                "snapshot_builder_audit",
                "autopilot_runtime_audit",
            ],
        },
        "rollback": {
            "endpoint": "/api/v1/operator/rollback",
            "report_only": rollback.report_only,
            "automated_rollback_available": rollback.automated_rollback_available,
            "ready": rollback.ready,
        },
        "dashboard_areas": [
            "health_and_readiness",
            "safety_gates",
            "run_history",
            "paper_account",
            "imports_and_backtests",
            "testnet_readiness",
            "runtime_testnet_readiness_gate",
            "read_only_connectivity_gate",
            "authenticated_read_only_gate",
            "authenticated_transport_boundary",
            "authenticated_transport_runtime_gate",
            "authenticated_runtime_preflight",
            "authenticated_read_only_shape",
            "authenticated_read_only_fixtures",
            "read_only_connectivity_runtime",
            "authenticated_read_only_runtime",
            "manual_testnet_order_runtime",
            "offline_request_artifact_review",
            "dry_run_execution_planner",
            "pre_testnet_package",
            "manual_approvals",
            "strategy_signal_runtime",
            "logs_and_audit",
            "operational_pause",
            "autopilot",
            "rollback_procedure",
        ],
        "admin_controls": {
            "read_only_status": True,
            "operator_console": "/operator",
            "auth": {
                "scheme": "bearer_token",
                "configured_state": "not_disclosed",
                "strong_auth_required": True,
            },
            "deployment": {
                "environment": settings.app_env,
                "cors": "not_configured",
                "admin_network_guidance": "bind_admin_surface_to_local_or_private_networks",
                "production_requires_strong_operator_auth": True,
            },
            "mutations": [
                "paper_reset_only_when_execution_mode_is_paper",
                "run_evidence_capture_only",
                "operator_approval_create_revoke_only",
                "artifact_review_create_decide_only",
                "operational_pause_resume_only",
                "manual_testnet_limit_buy_signal_preview_confirm_place_fetch_list_cancel_only",
                "strategy_signal_preview_local_only_until_explicit_confirmation",
            ],
            "exchange_runtime_controls": [
                "manual_testnet_order_lifecycle_btcusdt_buy_limit_only",
                "proposal_preview_never_places_without_explicit_confirmation",
                "automatic_strategy_signal_stops_at_preview_only",
            ],
        },
    }


@router.get("/api/v1/operator/audit", dependencies=[Depends(require_operator_auth)])
async def list_operator_audit(
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    connectivity_audits: Annotated[
        LocalReadOnlyConnectivityAuditRepository,
        Depends(get_read_only_connectivity_audit_repository),
    ],
    authenticated_audits: Annotated[
        LocalAuthenticatedReadOnlyAuditRepository,
        Depends(get_authenticated_read_only_audit_repository),
    ],
    manual_order_audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    strategy_signal_repository: Annotated[
        LocalStrategySignalRepository,
        Depends(get_strategy_signal_repository),
    ],
    market_data_audits: Annotated[
        LocalMarketDataAuditRepository,
        Depends(get_market_data_audit_repository),
    ],
    snapshot_builder_audits: Annotated[
        LocalSnapshotBuilderAuditRepository,
        Depends(get_snapshot_builder_audit_repository),
    ],
    autopilot_audits: Annotated[
        LocalAutopilotAuditRepository,
        Depends(get_autopilot_audit_repository),
    ],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, object]:
    entries = [
        *_run_records_to_audit_entries(runs.list_records()),
        *_approvals_to_audit_entries(approvals.list_approvals()),
        *_artifact_reviews_to_audit_entries(artifact_reviews.list_reviews()),
        *_pause_events_to_audit_entries(pause.get_state()),
        *_read_only_connectivity_audit_entries(connectivity_audits.list_records()),
        *_authenticated_read_only_audit_entries(authenticated_audits.list_records()),
        *_manual_testnet_order_audit_entries(manual_order_audits.list_records()),
        *_strategy_signal_audit_entries(strategy_signal_repository.list_audit_records()),
        *_market_data_audit_entries(market_data_audits.list_records()),
        *_snapshot_builder_audit_entries(snapshot_builder_audits.list_records()),
        *_autopilot_runtime_audit_entries(autopilot_audits.list_records()),
    ]
    ordered = sorted(entries, key=lambda item: str(item["created_at"]), reverse=True)[:limit]
    return {
        "storage": "local_json_repositories",
        "read_only_connectivity_audit_storage": _sanitize_public_value(
            connectivity_audits.storage_status()
        ),
        "sources": [
            "run_records",
            "operator_approvals",
            "artifact_reviews",
            "operational_pause",
            "read_only_connectivity_audit",
            "authenticated_read_only_runtime_audit",
            "manual_testnet_order_runtime_audit",
            "strategy_signal_runtime_audit",
            "market_data_runtime_audit",
            "snapshot_builder_audit",
            "autopilot_runtime_audit",
        ],
        "count": len(ordered),
        "entries": [_sanitize_public_value(entry) for entry in ordered],
    }


@router.get("/api/v1/operator/pre-testnet")
async def get_pre_testnet_readiness_package(
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
) -> dict[str, object]:
    active_pre_testnet_scopes = approvals.active_scopes("pre_testnet_readiness")
    active_testnet_scopes = approvals.active_scopes("testnet_readiness")
    package = evaluate_pre_testnet_readiness_package(
        settings,
        active_approval_scopes=active_pre_testnet_scopes,
        runtime_testnet_approval_scopes=active_testnet_scopes,
        runtime_testnet_artifact_digests=artifact_reviews.approved_digests(),
        pause_state=pause.get_state(),
        run_records=runs.list_records(),
    )
    return cast(
        "dict[str, object]",
        _sanitize_public_value(pre_testnet_readiness_package_to_dict(package)),
    )


@router.get("/api/v1/operator/testnet-readiness")
async def get_runtime_testnet_readiness_gate(
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
) -> dict[str, object]:
    report = evaluate_testnet_readiness(
        settings,
        approved_criteria=approvals.active_scopes("testnet_readiness"),
        approved_artifact_digests=artifact_reviews.approved_digests(),
    )
    return cast(
        "dict[str, object]",
        _sanitize_public_value(testnet_readiness_report_to_dict(report)),
    )


@router.get("/api/v1/operator/read-only-connectivity-gate")
async def get_read_only_connectivity_gate(
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
) -> dict[str, object]:
    report = evaluate_read_only_connectivity_gate(
        active_approval_scopes=approvals.active_scopes(READ_ONLY_CONNECTIVITY_APPROVAL_TYPE)
    )
    return cast(
        "dict[str, object]",
        _sanitize_public_value(read_only_connectivity_gate_report_to_dict(report)),
    )


@router.get("/api/v1/operator/authenticated-read-only-gate")
async def get_authenticated_read_only_gate(
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
) -> dict[str, object]:
    report = evaluate_authenticated_read_only_gate(
        active_approval_scopes=approvals.active_scopes(AUTHENTICATED_READ_ONLY_APPROVAL_TYPE)
    )
    return cast(
        "dict[str, object]",
        _sanitize_public_value(authenticated_read_only_gate_report_to_dict(report)),
    )


@router.get("/api/v1/operator/authenticated-read-only-shape")
async def get_authenticated_read_only_shape() -> dict[str, object]:
    report = describe_authenticated_account_shape()
    return cast(
        "dict[str, object]",
        _sanitize_public_value(authenticated_account_shape_report_to_dict(report)),
    )


@router.get("/api/v1/operator/authenticated-read-only-fixtures")
async def get_authenticated_read_only_fixtures() -> dict[str, object]:
    report = describe_authenticated_read_only_fixtures()
    return cast(
        "dict[str, object]",
        _sanitize_public_value(authenticated_read_only_fixture_report_to_dict(report)),
    )


@router.get("/api/v1/operator/authenticated-transport-boundary")
async def get_authenticated_transport_boundary(
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
) -> dict[str, object]:
    report = evaluate_authenticated_transport_boundary(
        active_approval_scopes=approvals.active_scopes(AUTHENTICATED_TRANSPORT_APPROVAL_TYPE)
    )
    return cast(
        "dict[str, object]",
        _sanitize_public_value(authenticated_transport_boundary_report_to_dict(report)),
    )


@router.get("/api/v1/operator/authenticated-transport-runtime-gate")
async def get_authenticated_transport_runtime_gate(
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
) -> dict[str, object]:
    authenticated_read_only_gate = evaluate_authenticated_read_only_gate(
        active_approval_scopes=approvals.active_scopes(AUTHENTICATED_READ_ONLY_APPROVAL_TYPE)
    )
    authenticated_transport_boundary = evaluate_authenticated_transport_boundary(
        active_approval_scopes=approvals.active_scopes(AUTHENTICATED_TRANSPORT_APPROVAL_TYPE)
    )
    report = evaluate_authenticated_transport_runtime_gate(
        active_approval_scopes=approvals.active_scopes(
            AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE
        ),
        authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
        authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
    )
    return cast(
        "dict[str, object]",
        _sanitize_public_value(authenticated_transport_runtime_gate_report_to_dict(report)),
    )


@router.get("/api/v1/operator/authenticated-runtime-preflight")
async def get_authenticated_runtime_preflight(
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
) -> dict[str, object]:
    active_authenticated_read_only_scopes = approvals.active_scopes(
        AUTHENTICATED_READ_ONLY_APPROVAL_TYPE
    )
    active_authenticated_transport_scopes = approvals.active_scopes(
        AUTHENTICATED_TRANSPORT_APPROVAL_TYPE
    )
    active_authenticated_transport_runtime_scopes = approvals.active_scopes(
        AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE
    )
    transport_boundary = evaluate_authenticated_transport_boundary(
        active_approval_scopes=active_authenticated_transport_scopes
    )
    runtime_gate = evaluate_authenticated_transport_runtime_gate(
        active_approval_scopes=active_authenticated_transport_runtime_scopes,
        authenticated_read_only_gate_ready=evaluate_authenticated_read_only_gate(
            active_approval_scopes=active_authenticated_read_only_scopes
        ).ready,
        authenticated_transport_boundary_ready=transport_boundary.ready,
    )
    report = evaluate_authenticated_runtime_preflight(
        binance_base_url=settings.binance_base_url,
        active_approval_scopes=approvals.active_scopes(
            AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE
        ),
        approved_artifact_review_present=bool(artifact_reviews.approved_digests()),
        authenticated_transport_runtime_gate_ready=runtime_gate.ready,
        authenticated_transport_runtime_gate_approved=(
            "explicit_human_authenticated_transport_runtime_gate_approval_recorded"
            in active_authenticated_transport_runtime_scopes
        ),
        authenticated_transport_boundary_ready=transport_boundary.ready,
        authenticated_account_shape_approved=(
            "phase30_account_shape_reviewed" in active_authenticated_transport_runtime_scopes
        ),
    )
    return cast(
        "dict[str, object]",
        _sanitize_public_value(authenticated_runtime_preflight_report_to_dict(report)),
    )


@router.get(
    "/api/v1/operator/authenticated-read-only/audit",
    dependencies=[Depends(require_operator_auth)],
)
async def list_authenticated_read_only_audit(
    audits: Annotated[
        LocalAuthenticatedReadOnlyAuditRepository,
        Depends(get_authenticated_read_only_audit_repository),
    ],
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
) -> dict[str, object]:
    records = sorted(
        audits.list_records(),
        key=lambda record: record.completed_at,
        reverse=True,
    )[:limit]
    return {
        "available_operations": ["account_snapshot"],
        "storage": cast(
            "dict[str, object] | None",
            _sanitize_public_value(audits.storage_status()),
        ),
        "count": len(records),
        "records": [
            cast(
                "dict[str, object]",
                _sanitize_public_value(authenticated_audit_record_to_dict(record)),
            )
            for record in records
        ],
    }


@router.get(
    "/api/v1/operator/manual-testnet-order/audit",
    dependencies=[Depends(require_operator_auth)],
)
async def list_manual_testnet_order_audit(
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
) -> dict[str, object]:
    records = sorted(
        audits.list_records(),
        key=lambda record: record.completed_at,
        reverse=True,
    )[:limit]
    return {
        "available_operations": [
            "manual_limit_buy_preview_proposal",
            "manual_limit_buy_preview",
            "manual_limit_buy_place_confirmation",
            "manual_limit_buy_place",
            "manual_order_status_fetch",
            "manual_open_orders_list",
            "manual_order_cancel",
            "manual_testnet_order_allowlist_approve",
            "manual_testnet_order_allowlist_revoke",
        ],
        "storage": cast(
            "dict[str, object] | None",
            _sanitize_public_value(audits.storage_status()),
        ),
        "count": len(records),
        "records": [
            cast(
                "dict[str, object]",
                _sanitize_public_value(manual_testnet_order_audit_record_to_dict(record)),
            )
            for record in records
        ],
    }


@router.post("/api/v1/operator/strategy/proposal-preview")
async def preview_strategy_signal_proposal(
    request: StrategyProposalPreviewRequestBody,
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    proposals: Annotated[
        LocalManualTestnetOrderProposalRepository,
        Depends(get_manual_testnet_order_proposal_repository),
    ],
    allowlist: Annotated[
        LocalManualTestnetOrderAllowlistRepository,
        Depends(get_manual_testnet_order_allowlist_repository),
    ],
    strategy_signal_repository: Annotated[
        LocalStrategySignalRepository,
        Depends(get_strategy_signal_repository),
    ],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
    transport: Annotated[
        ManualTestnetOrderTransport | None,
        Depends(get_manual_limit_buy_place_transport),
    ],
) -> dict[str, object]:
    _require_manual_testnet_order_operator_auth(
        settings=settings,
        credentials=credentials,
        audits=audits,
        operation="strategy_signal_preview",
    )
    try:
        input_payload, snapshot_source = _resolve_strategy_signal_input(
            request,
            settings=settings,
            strategy_signal_repository=strategy_signal_repository,
        )
        evaluation = evaluate_strategy_signal_preview(
            settings=settings,
            input_payload=input_payload,
            snapshot_source=snapshot_source,
        )
        strategy_signal_repository.append_audit(
            build_strategy_signal_audit_record(
                evaluation=evaluation,
                state=evaluation.state,
                reason_code=(
                    StrategySignalAuditReasonCode.PROPOSAL_CREATED
                    if evaluation.proposal_created
                    else StrategySignalAuditReasonCode.NO_SIGNAL
                    if evaluation.state == "no_signal"
                    else StrategySignalAuditReasonCode.BLOCKED
                ),
                summary=evaluation.summary,
                snapshot_source=evaluation.snapshot_source,
                proposal_created=evaluation.proposal_created,
                created_at=evaluation.evaluated_at,
            )
        )
        evaluation_payload = strategy_signal_evaluation_to_dict(evaluation)
        response: dict[str, object] = {
            "evaluation_kind": "local_strategy_signal_preview",
            "evaluation": evaluation_payload,
            "metadata": {
                "execution_mode": "testnet",
                "runtime_exchange_enabled": False,
                "credential_values_used": False,
                "signing_used": False,
                "automated_placement": False,
                "confirmation_endpoint": "/api/v1/operator/manual-testnet-order/proposal-confirm",
            },
        }
        if evaluation.proposal_created:
            candidate_signal = evaluation.candidate_signal or {}
            proposal_payload = await propose_manual_limit_buy_signal_preview(
                settings,
                signal=ManualLimitBuySignal(
                    signal_type=str(candidate_signal.get("signal_type")),
                    entry=str(candidate_signal.get("entry")),
                    stop=str(candidate_signal.get("stop")),
                    target=str(candidate_signal.get("target")),
                    timeframe=cast("str | None", candidate_signal.get("timeframe")),
                ),
                approvals=approvals,
                artifact_reviews=artifact_reviews,
                runs=runs,
                pause=pause,
                audits=audits,
                proposals=proposals,
                allowlist=allowlist,
                transport=transport,
            )
            evaluation_payload["proposal_payload"] = {
                "proposal": proposal_payload.get("proposal"),
                "preview": proposal_payload.get("preview"),
                "signal": proposal_payload.get("signal"),
            }
            response["proposal"] = proposal_payload.get("proposal")
            response["preview"] = proposal_payload.get("preview")
            response["signal"] = proposal_payload.get("signal")
        strategy_signal_repository.store(strategy_signal_evaluation_from_dict(evaluation_payload))
        return cast("dict[str, object]", _sanitize_public_value(response))
    except (ManualTestnetOrderRuntimeError, StrategySignalPreviewError, ValueError) as exc:
        if isinstance(exc, StrategySignalPreviewError):
            strategy_signal_repository.append_audit(
                build_strategy_signal_audit_record(
                    evaluation=None,
                    state="blocked",
                    reason_code=exc.reason_code,
                    summary=str(exc),
                    snapshot_source=cast(
                        "str",
                        exc.audit_metadata.get("snapshot_source", "operator_provided_snapshot"),
                    ),
                    proposal_created=False,
                    created_at=datetime.now(UTC),
                    stored_snapshot_age_seconds=cast(
                        "int | None",
                        exc.audit_metadata.get("stored_snapshot_age_seconds"),
                    ),
                    metadata=exc.audit_metadata,
                )
            )
        status_code = (
            exc.status_code
            if isinstance(exc, (ManualTestnetOrderRuntimeError, StrategySignalPreviewError))
            else 422
        )
        detail: dict[str, object] = {"message": str(exc)}
        if isinstance(exc, ManualTestnetOrderRuntimeError):
            detail["audit_record"] = cast(
                "dict[str, object]",
                _sanitize_public_value(manual_testnet_order_audit_record_to_dict(exc.audit_record)),
            )
            detail["audit_storage"] = cast(
                "dict[str, object] | None",
                _sanitize_public_value(exc.audit_storage),
            )
            detail["proposal_storage"] = cast(
                "dict[str, object] | None",
                _sanitize_public_value(exc.proposal_storage),
            )
        if isinstance(exc, StrategySignalPreviewError):
            detail["reason_code"] = exc.reason_code.value
            detail["metadata"] = cast(
                "dict[str, object]",
                _sanitize_public_value(exc.audit_metadata),
            )
        raise HTTPException(status_code=status_code, detail=detail) from exc


@router.post("/api/v1/operator/manual-testnet-order/proposal-preview")
async def preview_manual_testnet_order_from_signal(
    request: ManualLimitBuySignalProposalRequestBody,
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    proposals: Annotated[
        LocalManualTestnetOrderProposalRepository,
        Depends(get_manual_testnet_order_proposal_repository),
    ],
    allowlist: Annotated[
        LocalManualTestnetOrderAllowlistRepository,
        Depends(get_manual_testnet_order_allowlist_repository),
    ],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
    transport: Annotated[
        ManualTestnetOrderTransport | None,
        Depends(get_manual_limit_buy_place_transport),
    ],
) -> dict[str, object]:
    _require_manual_testnet_order_operator_auth(
        settings=settings,
        credentials=credentials,
        audits=audits,
        operation="manual_limit_buy_preview_proposal",
    )
    try:
        return cast(
            "dict[str, object]",
            _sanitize_public_value(
                await propose_manual_limit_buy_signal_preview(
                    settings,
                    signal=ManualLimitBuySignal(
                        signal_type=request.signal_type,
                        entry=request.entry,
                        stop=request.stop,
                        target=request.target,
                        timeframe=request.timeframe,
                        client_order_id=request.client_order_id,
                    ),
                    approvals=approvals,
                    artifact_reviews=artifact_reviews,
                    runs=runs,
                    pause=pause,
                    audits=audits,
                    proposals=proposals,
                    allowlist=allowlist,
                    transport=transport,
                )
            ),
        )
    except (ManualTestnetOrderRuntimeError, ValueError) as exc:
        status_code = exc.status_code if isinstance(exc, ManualTestnetOrderRuntimeError) else 422
        detail: dict[str, object] = {"message": str(exc)}
        if isinstance(exc, ManualTestnetOrderRuntimeError):
            detail["exchange_diagnostic"] = cast(
                "dict[str, object] | None",
                _sanitize_public_value(exc.exchange_diagnostic),
            )
            detail["audit_record"] = cast(
                "dict[str, object]",
                _sanitize_public_value(manual_testnet_order_audit_record_to_dict(exc.audit_record)),
            )
            detail["audit_storage"] = cast(
                "dict[str, object] | None",
                _sanitize_public_value(exc.audit_storage),
            )
            detail["proposal_storage"] = cast(
                "dict[str, object] | None",
                _sanitize_public_value(exc.proposal_storage),
            )
        raise HTTPException(status_code=status_code, detail=detail) from exc


@router.post("/api/v1/operator/manual-testnet-order/preview")
async def preview_manual_testnet_order(
    request: ManualLimitBuyOrderRequestBody,
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
) -> dict[str, object]:
    _require_manual_testnet_order_operator_auth(
        settings=settings,
        credentials=credentials,
        audits=audits,
        operation="manual_limit_buy_preview",
    )
    try:
        result = await preview_manual_limit_buy_order(
            settings,
            request=ManualLimitBuyOrderRequest(
                symbol=request.symbol,
                side=request.side,
                order_type=request.type,
                quantity=request.quantity,
                price=request.price,
                client_order_id=request.client_order_id,
            ),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
        )
    except ManualTestnetOrderRuntimeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "message": str(exc),
                "exchange_diagnostic": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.exchange_diagnostic),
                ),
                "audit_record": cast(
                    "dict[str, object]",
                    _sanitize_public_value(manual_testnet_order_audit_record_to_dict(exc.audit_record)),
                ),
                "audit_storage": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.audit_storage),
                ),
                "proposal_storage": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.proposal_storage),
                ),
            },
        ) from exc
    return cast("dict[str, object]", _sanitize_public_value(result.payload))


@router.post("/api/v1/operator/manual-testnet-order/proposal-confirm")
async def confirm_manual_testnet_order_proposal(
    request: ManualLimitBuyProposalConfirmRequestBody,
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    proposals: Annotated[
        LocalManualTestnetOrderProposalRepository,
        Depends(get_manual_testnet_order_proposal_repository),
    ],
    allowlist: Annotated[
        LocalManualTestnetOrderAllowlistRepository,
        Depends(get_manual_testnet_order_allowlist_repository),
    ],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
    transport: Annotated[
        ManualTestnetOrderTransport | None,
        Depends(get_manual_limit_buy_place_transport),
    ],
) -> dict[str, object]:
    _require_manual_testnet_order_operator_auth(
        settings=settings,
        credentials=credentials,
        audits=audits,
        operation="manual_limit_buy_place_confirmation",
    )
    try:
        result = await confirm_manual_limit_buy_signal_preview(
            settings,
            proposal_id=request.proposal_id,
            request=ManualLimitBuyOrderRequest(
                symbol=request.preview.symbol,
                side=request.preview.side,
                order_type=request.preview.type,
                quantity=request.preview.quantity,
                price=request.preview.price,
                client_order_id=request.preview.client_order_id,
            ),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            proposals=proposals,
            allowlist=allowlist,
            transport=transport,
        )
    except ManualTestnetOrderRuntimeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "message": str(exc),
                "exchange_diagnostic": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.exchange_diagnostic),
                ),
                "audit_record": cast(
                    "dict[str, object]",
                    _sanitize_public_value(manual_testnet_order_audit_record_to_dict(exc.audit_record)),
                ),
                "audit_storage": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.audit_storage),
                ),
                "proposal_storage": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.proposal_storage),
                ),
            },
        ) from exc
    return cast("dict[str, object]", _sanitize_public_value(result.payload))


@router.post("/api/v1/operator/manual-testnet-order/place")
async def place_manual_testnet_order(
    request: ManualLimitBuyOrderRequestBody,
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    allowlist: Annotated[
        LocalManualTestnetOrderAllowlistRepository,
        Depends(get_manual_testnet_order_allowlist_repository),
    ],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
    transport: Annotated[
        ManualTestnetOrderTransport | None,
        Depends(get_manual_limit_buy_place_transport),
    ],
) -> dict[str, object]:
    _require_manual_testnet_order_operator_auth(
        settings=settings,
        credentials=credentials,
        audits=audits,
        operation="manual_limit_buy_place",
    )
    try:
        result = await place_manual_limit_buy_order(
            settings,
            request=ManualLimitBuyOrderRequest(
                symbol=request.symbol,
                side=request.side,
                order_type=request.type,
                quantity=request.quantity,
                price=request.price,
                client_order_id=request.client_order_id,
            ),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            allowlist=allowlist,
            strategy=request.strategy,
            transport=transport,
        )
    except ManualTestnetOrderRuntimeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "message": str(exc),
                "exchange_diagnostic": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.exchange_diagnostic),
                ),
                "audit_record": cast(
                    "dict[str, object]",
                    _sanitize_public_value(manual_testnet_order_audit_record_to_dict(exc.audit_record)),
                ),
                "audit_storage": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.audit_storage),
                ),
            },
        ) from exc
    return cast("dict[str, object]", _sanitize_public_value(result.payload))


@router.get("/api/v1/operator/manual-testnet-order/order")
async def get_manual_testnet_order_status(
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
    transport: Annotated[
        ManualTestnetOrderTransport | None,
        Depends(get_manual_order_status_transport),
    ],
    order_id: Annotated[str | None, Query(alias="orderId", max_length=40)] = None,
    client_order_id: Annotated[
        str | None,
        Query(alias="clientOrderId", max_length=36),
    ] = None,
) -> dict[str, object]:
    _require_manual_testnet_order_operator_auth(
        settings=settings,
        credentials=credentials,
        audits=audits,
        operation="manual_order_status_fetch",
    )
    try:
        result = await fetch_manual_order_status(
            settings,
            lookup=ManualTestnetOrderLookup(
                order_id=order_id,
                client_order_id=client_order_id,
            ),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )
    except ManualTestnetOrderRuntimeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "message": str(exc),
                "exchange_diagnostic": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.exchange_diagnostic),
                ),
                "audit_record": cast(
                    "dict[str, object]",
                    _sanitize_public_value(manual_testnet_order_audit_record_to_dict(exc.audit_record)),
                ),
                "audit_storage": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.audit_storage),
                ),
            },
        ) from exc
    return cast("dict[str, object]", _sanitize_public_value(result.payload))


@router.get("/api/v1/operator/manual-testnet-order/open-orders")
async def get_manual_testnet_open_orders(
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
    transport: Annotated[
        ManualTestnetOrderTransport | None,
        Depends(get_manual_open_orders_transport),
    ],
) -> dict[str, object]:
    _require_manual_testnet_order_operator_auth(
        settings=settings,
        credentials=credentials,
        audits=audits,
        operation="manual_open_orders_list",
    )
    try:
        result = await list_manual_open_orders(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )
    except ManualTestnetOrderRuntimeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "message": str(exc),
                "exchange_diagnostic": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.exchange_diagnostic),
                ),
                "audit_record": cast(
                    "dict[str, object]",
                    _sanitize_public_value(manual_testnet_order_audit_record_to_dict(exc.audit_record)),
                ),
                "audit_storage": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.audit_storage),
                ),
            },
        ) from exc
    return cast("dict[str, object]", _sanitize_public_value(result.payload))


@router.delete("/api/v1/operator/manual-testnet-order/order")
async def cancel_manual_testnet_order(
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
    transport: Annotated[
        ManualTestnetOrderTransport | None,
        Depends(get_manual_order_cancel_transport),
    ],
    order_id: Annotated[str | None, Query(alias="orderId", max_length=40)] = None,
    client_order_id: Annotated[
        str | None,
        Query(alias="clientOrderId", max_length=36),
    ] = None,
) -> dict[str, object]:
    _require_manual_testnet_order_operator_auth(
        settings=settings,
        credentials=credentials,
        audits=audits,
        operation="manual_order_cancel",
    )
    try:
        result = await cancel_manual_order(
            settings,
            lookup=ManualTestnetOrderLookup(
                order_id=order_id,
                client_order_id=client_order_id,
            ),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )
    except ManualTestnetOrderRuntimeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "message": str(exc),
                "exchange_diagnostic": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.exchange_diagnostic),
                ),
                "audit_record": cast(
                    "dict[str, object]",
                    _sanitize_public_value(manual_testnet_order_audit_record_to_dict(exc.audit_record)),
                ),
                "audit_storage": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.audit_storage),
                ),
            },
        ) from exc
    return cast("dict[str, object]", _sanitize_public_value(result.payload))


@router.post("/api/v1/operator/manual-testnet-order/allowlist/approve")
async def approve_manual_testnet_order_allowlist_entry(
    request: ManualTestnetOrderAllowlistApproveRequestBody,
    settings: Annotated[Settings, Depends(get_settings)],
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    allowlist: Annotated[
        LocalManualTestnetOrderAllowlistRepository,
        Depends(get_manual_testnet_order_allowlist_repository),
    ],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
) -> dict[str, object]:
    _require_manual_testnet_order_operator_auth(
        settings=settings,
        credentials=credentials,
        audits=audits,
        operation="manual_testnet_order_allowlist_approve",
    )
    _require_manual_testnet_execution_scope(settings=settings)
    entry = allowlist.approve(
        strategy=request.strategy,
        symbol=request.symbol,
        operator_label=request.operator_label,
        reason=request.reason,
    )
    return cast(
        "dict[str, object]",
        _sanitize_public_value(
            {"status": "approved", "entry": allowlist_entry_to_dict(entry)}
        ),
    )


@router.delete("/api/v1/operator/manual-testnet-order/allowlist/{strategy}/{symbol}")
async def revoke_manual_testnet_order_allowlist_entry(
    strategy: str,
    symbol: str,
    settings: Annotated[Settings, Depends(get_settings)],
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    allowlist: Annotated[
        LocalManualTestnetOrderAllowlistRepository,
        Depends(get_manual_testnet_order_allowlist_repository),
    ],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
    reason: Annotated[str, Query(min_length=1, max_length=200)] = "Operator revoke",
    operator_label: Annotated[str, Query(alias="operatorLabel", min_length=1, max_length=80)] = (
        "operator"
    ),
) -> dict[str, object]:
    _require_manual_testnet_order_operator_auth(
        settings=settings,
        credentials=credentials,
        audits=audits,
        operation="manual_testnet_order_allowlist_revoke",
    )
    _require_manual_testnet_execution_scope(settings=settings)
    try:
        entry = allowlist.revoke(
            strategy=strategy,
            symbol=symbol,
            operator_label=operator_label,
            reason=reason,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"message": str(exc)},
        ) from exc
    return cast(
        "dict[str, object]",
        _sanitize_public_value(
            {"status": "revoked", "entry": allowlist_entry_to_dict(entry)}
        ),
    )


@router.get("/api/v1/operator/manual-testnet-order/allowlist/status")
async def manual_testnet_order_allowlist_status(
    settings: Annotated[Settings, Depends(get_settings)],
    audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    allowlist: Annotated[
        LocalManualTestnetOrderAllowlistRepository,
        Depends(get_manual_testnet_order_allowlist_repository),
    ],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(operator_bearer)],
) -> dict[str, object]:
    _require_manual_testnet_order_operator_auth(
        settings=settings,
        credentials=credentials,
        audits=audits,
        operation="manual_testnet_order_allowlist_status",
    )
    _require_manual_testnet_execution_scope(settings=settings)
    return cast(
        "dict[str, object]",
        _sanitize_public_value(
            {
                "entries": [
                    allowlist_entry_to_dict(entry) for entry in allowlist.list_entries()
                ],
                "storage": allowlist.storage_status(),
            }
        ),
    )


@router.post(
    "/api/v1/operator/authenticated-read-only/account-snapshot",
    dependencies=[Depends(require_operator_auth)],
)
async def trigger_authenticated_account_snapshot(
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    audits: Annotated[
        LocalAuthenticatedReadOnlyAuditRepository,
        Depends(get_authenticated_read_only_audit_repository),
    ],
    transport: Annotated[
        AuthenticatedReadOnlyTransport | None,
        Depends(get_authenticated_account_snapshot_transport),
    ],
) -> dict[str, object]:
    try:
        result = await run_authenticated_account_snapshot(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )
    except AuthenticatedReadOnlyRuntimeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "message": str(exc),
                "audit_record": cast(
                    "dict[str, object]",
                    _sanitize_public_value(authenticated_audit_record_to_dict(exc.audit_record)),
                ),
                "audit_storage": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.audit_storage),
                ),
            },
        ) from exc

    return cast("dict[str, object]", _sanitize_public_value(result.snapshot))


@router.get("/api/v1/operator/read-only-connectivity/audit")
async def list_read_only_connectivity_audit(
    audits: Annotated[
        LocalReadOnlyConnectivityAuditRepository,
        Depends(get_read_only_connectivity_audit_repository),
    ],
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
) -> dict[str, object]:
    records = sorted(
        audits.list_records(),
        key=lambda record: record.completed_at,
        reverse=True,
    )[:limit]
    return {
        "available_operations": ["ping", "server_time", "exchange_info"],
        "storage": cast(
            "dict[str, object] | None",
            _sanitize_public_value(audits.storage_status()),
        ),
        "count": len(records),
        "records": [
            cast("dict[str, object]", _sanitize_public_value(audit_record_to_dict(record)))
            for record in records
        ],
    }


@router.post(
    "/api/v1/operator/read-only-connectivity/ping",
    dependencies=[Depends(require_operator_auth)],
)
async def trigger_read_only_connectivity_ping(
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    audits: Annotated[
        LocalReadOnlyConnectivityAuditRepository,
        Depends(get_read_only_connectivity_audit_repository),
    ],
    ping_transport: Annotated[ConnectivityTransport | None, Depends(get_ping_transport)],
) -> dict[str, object]:
    try:
        result = await run_read_only_connectivity_ping(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            ping_transport=ping_transport,
        )
    except ReadOnlyConnectivityRuntimeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "message": str(exc),
                "audit_record": cast(
                    "dict[str, object]",
                    _sanitize_public_value(audit_record_to_dict(exc.audit_record)),
                ),
                "audit_storage": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.audit_storage),
                ),
            },
        ) from exc

    return cast(
        "dict[str, object]",
        _sanitize_public_value(read_only_connectivity_attempt_result_to_dict(result)),
    )


@router.post(
    "/api/v1/operator/read-only-connectivity/server-time",
    dependencies=[Depends(require_operator_auth)],
)
async def trigger_read_only_connectivity_server_time(
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    audits: Annotated[
        LocalReadOnlyConnectivityAuditRepository,
        Depends(get_read_only_connectivity_audit_repository),
    ],
    server_time_transport: Annotated[
        ConnectivityTransport | None, Depends(get_server_time_transport)
    ],
) -> dict[str, object]:
    try:
        result = await run_read_only_connectivity_server_time(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            server_time_transport=server_time_transport,
        )
    except ReadOnlyConnectivityRuntimeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "message": str(exc),
                "audit_record": cast(
                    "dict[str, object]",
                    _sanitize_public_value(audit_record_to_dict(exc.audit_record)),
                ),
                "audit_storage": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.audit_storage),
                ),
            },
        ) from exc

    return cast(
        "dict[str, object]",
        _sanitize_public_value(read_only_connectivity_attempt_result_to_dict(result)),
    )


@router.post(
    "/api/v1/operator/read-only-connectivity/exchange-info",
    dependencies=[Depends(require_operator_auth)],
)
async def trigger_read_only_connectivity_exchange_info(
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    audits: Annotated[
        LocalReadOnlyConnectivityAuditRepository,
        Depends(get_read_only_connectivity_audit_repository),
    ],
    exchange_info_transport: Annotated[
        ConnectivityTransport | None, Depends(get_exchange_info_transport)
    ],
) -> dict[str, object]:
    try:
        result = await run_read_only_connectivity_exchange_info(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            exchange_info_transport=exchange_info_transport,
        )
    except ReadOnlyConnectivityRuntimeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "message": str(exc),
                "audit_record": cast(
                    "dict[str, object]",
                    _sanitize_public_value(audit_record_to_dict(exc.audit_record)),
                ),
                "audit_storage": cast(
                    "dict[str, object] | None",
                    _sanitize_public_value(exc.audit_storage),
                ),
            },
        ) from exc

    return cast(
        "dict[str, object]",
        _sanitize_public_value(read_only_connectivity_attempt_result_to_dict(result)),
    )


@router.get("/api/v1/operator/execution-plan/preview")
async def preview_dry_run_execution_plan(
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    operation: Annotated[str, Query(min_length=1, max_length=80)] = "place_order",
    timestamp: Annotated[str, Query(min_length=13, max_length=13)] = "1760000000000",
    symbol: Annotated[str | None, Query(max_length=20)] = "BTCUSDT",
    side: Annotated[str | None, Query(max_length=10)] = "BUY",
    order_type: Annotated[str | None, Query(alias="type", max_length=20)] = "MARKET",
    quantity: Annotated[str | None, Query(max_length=40)] = "0.0100",
    recv_window: Annotated[str | None, Query(alias="recvWindow", max_length=5)] = "5000",
    order_id: Annotated[str | None, Query(alias="orderId", max_length=80)] = None,
    orig_client_order_id: Annotated[
        str | None,
        Query(alias="origClientOrderId", max_length=120),
    ] = None,
    artifact_digest: Annotated[str | None, Query(min_length=64, max_length=64)] = None,
) -> dict[str, object]:
    params = _planner_query_params(
        operation=operation,
        timestamp=timestamp,
        symbol=symbol,
        side=side,
        order_type=order_type,
        quantity=quantity,
        recv_window=recv_window,
        order_id=order_id,
        orig_client_order_id=orig_client_order_id,
    )
    try:
        contract = validate_binance_spot_testnet_contract(operation, params)
        plan = plan_dry_run_execution(
            contract,
            artifact_digest=artifact_digest,
            artifact_reviews=artifact_reviews.list_reviews(),
        )
    except (ContractValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return cast("dict[str, object]", _sanitize_public_value(dry_run_execution_plan_to_dict(plan)))


@router.get("/api/v1/operator/pause")
async def get_operational_pause(
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
) -> dict[str, object]:
    return _pause_state_to_safe_dict(pause.get_state())


@router.post("/api/v1/operator/pause")
async def pause_operations(
    request: PauseMutationRequest,
    _operator_auth: Annotated[None, Depends(require_operator_auth)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
) -> dict[str, object]:
    return _pause_state_to_safe_dict(
        pause.pause(reason=request.reason, operator_label=request.operator_label)
    )


@router.post("/api/v1/operator/pause/resume")
async def resume_operations(
    request: PauseMutationRequest,
    _operator_auth: Annotated[None, Depends(require_operator_auth)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
) -> dict[str, object]:
    return _pause_state_to_safe_dict(
        pause.resume(reason=request.reason, operator_label=request.operator_label)
    )


@router.get("/api/v1/operator/autopilot")
async def get_autopilot_state(
    runtime: Annotated[AutopilotRuntime, Depends(get_autopilot_runtime)],
) -> dict[str, object]:
    return _autopilot_state_to_safe_dict(runtime.get_state())


@router.post("/api/v1/operator/autopilot/start")
async def start_autopilot(
    _operator_auth: Annotated[None, Depends(require_operator_auth)],
    runtime: Annotated[AutopilotRuntime, Depends(get_autopilot_runtime)],
) -> dict[str, object]:
    try:
        state = runtime.start()
    except AutopilotRuntimeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return _autopilot_state_to_safe_dict(state)


@router.post("/api/v1/operator/autopilot/stop")
async def stop_autopilot(
    _operator_auth: Annotated[None, Depends(require_operator_auth)],
    runtime: Annotated[AutopilotRuntime, Depends(get_autopilot_runtime)],
) -> dict[str, object]:
    return _autopilot_state_to_safe_dict(runtime.stop())


@router.get("/api/v1/operator/rollback")
async def get_rollback_procedure(
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
) -> dict[str, object]:
    return cast(
        "dict[str, object]",
        _sanitize_public_value(rollback_report_to_dict(evaluate_rollback_readiness(pause.get_state()))),
    )


@router.get("/api/v1/operator/runs")
async def list_operator_runs(
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, object]:
    records = runs.list_recent(limit)
    return {
        "storage": "local_json_repository",
        "count": len(records),
        "runs": [_run_record_to_safe_dict(record) for record in records],
    }


@router.post("/api/v1/operator/runs/evidence", status_code=status.HTTP_201_CREATED)
async def create_operator_run_evidence(
    request: CreateRunEvidenceRequest,
    _operator_auth: Annotated[None, Depends(require_operator_auth)],
    settings: Annotated[Settings, Depends(get_settings)],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
) -> dict[str, object]:
    record = _create_local_evidence_record(
        request,
        settings=settings,
        runs=runs,
        pause=pause,
    )
    return _run_record_to_safe_dict(record)


@router.get("/api/v1/operator/runs/{run_id}")
async def get_operator_run(
    run_id: str,
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
) -> dict[str, object]:
    record = runs.get_record(run_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run record not found")
    return _run_record_to_safe_dict(record)


@router.get("/api/v1/operator/approvals")
async def list_operator_approvals(
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
) -> dict[str, object]:
    records = approvals.list_approvals()
    return {
        "storage": "local_json_repository",
        "count": len(records),
        "approvals": [_approval_to_safe_dict(approval) for approval in records],
    }


@router.post("/api/v1/operator/approvals", status_code=status.HTTP_201_CREATED)
async def create_operator_approval(
    request: CreateApprovalRequest,
    _operator_auth: Annotated[None, Depends(require_operator_auth)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
) -> dict[str, object]:
    approval = approvals.create_approval(
        approval_type=request.approval_type,
        scope=request.scope,
        reason=request.reason,
        operator_label=request.operator_label,
    )
    return _approval_to_safe_dict(approval)


@router.post("/api/v1/operator/approvals/{approval_id}/revoke")
async def revoke_operator_approval(
    approval_id: str,
    request: RevokeApprovalRequest,
    _operator_auth: Annotated[None, Depends(require_operator_auth)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
) -> dict[str, object]:
    try:
        approval = approvals.revoke_approval(approval_id, reason=request.reason)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval record not found",
        ) from exc
    return _approval_to_safe_dict(approval)


@router.get("/api/v1/operator/artifact-reviews")
async def list_artifact_reviews(
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
) -> dict[str, object]:
    records = artifact_reviews.list_reviews()
    return {
        "storage": "local_json_repository",
        "count": len(records),
        "approved_count": len(artifact_reviews.approved_digests()),
        "reviews": [_artifact_review_to_safe_dict(review) for review in records],
    }


@router.post("/api/v1/operator/artifact-reviews", status_code=status.HTTP_201_CREATED)
async def create_artifact_review(
    request: CreateArtifactReviewRequest,
    _operator_auth: Annotated[None, Depends(require_operator_auth)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
) -> dict[str, object]:
    try:
        review = artifact_reviews.create_review(
            artifact_digest=request.artifact_digest,
            reason=str(_sanitize_public_value(request.reason)),
            operator_label=str(_sanitize_public_value(request.operator_label)),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return _artifact_review_to_safe_dict(review)


@router.get("/api/v1/operator/artifact-reviews/{review_id}")
async def get_artifact_review(
    review_id: str,
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
) -> dict[str, object]:
    review = artifact_reviews.get_review(review_id)
    if review is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artifact review not found",
        )
    return _artifact_review_to_safe_dict(review)


@router.post("/api/v1/operator/artifact-reviews/{review_id}/decision")
async def decide_artifact_review(
    review_id: str,
    request: RecordArtifactReviewDecisionRequest,
    _operator_auth: Annotated[None, Depends(require_operator_auth)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
) -> dict[str, object]:
    try:
        review = artifact_reviews.record_decision(
            review_id,
            decision=request.decision,
            reason=str(_sanitize_public_value(request.reason)),
            reviewer_label=str(_sanitize_public_value(request.reviewer_label)),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artifact review not found",
        ) from exc
    return _artifact_review_to_safe_dict(review)


@router.get("/api/v1/operator/visualizer-state")
async def get_operator_visualizer_state(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    approvals: Annotated[LocalApprovalRepository, Depends(get_approval_repository)],
    artifact_reviews: Annotated[
        LocalArtifactReviewRepository,
        Depends(get_artifact_review_repository),
    ],
    runs: Annotated[LocalRunRecordRepository, Depends(get_run_record_repository)],
    pause: Annotated[LocalOperationalPauseRepository, Depends(get_pause_repository)],
    connectivity_audits: Annotated[
        LocalReadOnlyConnectivityAuditRepository,
        Depends(get_read_only_connectivity_audit_repository),
    ],
    authenticated_audits: Annotated[
        LocalAuthenticatedReadOnlyAuditRepository,
        Depends(get_authenticated_read_only_audit_repository),
    ],
    manual_order_audits: Annotated[
        LocalManualTestnetOrderAuditRepository,
        Depends(get_manual_testnet_order_audit_repository),
    ],
    manual_order_proposals: Annotated[
        LocalManualTestnetOrderProposalRepository,
        Depends(get_manual_testnet_order_proposal_repository),
    ],
    strategy_signal_repository: Annotated[
        LocalStrategySignalRepository,
        Depends(get_strategy_signal_repository),
    ],
    market_data_audits: Annotated[
        LocalMarketDataAuditRepository,
        Depends(get_market_data_audit_repository),
    ],
    snapshot_builder_audits: Annotated[
        LocalSnapshotBuilderAuditRepository,
        Depends(get_snapshot_builder_audit_repository),
    ],
    autopilot_audits: Annotated[
        LocalAutopilotAuditRepository,
        Depends(get_autopilot_audit_repository),
    ],
) -> dict[str, object]:
    status_payload = await get_operator_status(
        request=request,
        settings=settings,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        connectivity_audits=connectivity_audits,
        authenticated_audits=authenticated_audits,
        manual_order_audits=manual_order_audits,
        manual_order_proposals=manual_order_proposals,
        strategy_signal_repository=strategy_signal_repository,
    )
    audit_payload = await list_operator_audit(
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        connectivity_audits=connectivity_audits,
        authenticated_audits=authenticated_audits,
        manual_order_audits=manual_order_audits,
        strategy_signal_repository=strategy_signal_repository,
        market_data_audits=market_data_audits,
        snapshot_builder_audits=snapshot_builder_audits,
        autopilot_audits=autopilot_audits,
        limit=12,
    )
    return cast(
        "dict[str, object]",
        _sanitize_public_value(
            build_visualizer_payload(
                bot_identifier=settings.app_name,
                status_payload=status_payload,
                audit_payload=audit_payload,
            )
        ),
    )


@router.get("/visualizer", response_class=HTMLResponse)
async def get_visualizer_console() -> str:
    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Trade Bot Visualizer</title>
  <style>
    :root {
      color-scheme: dark;
      font-family: "Trebuchet MS", "Segoe UI", sans-serif;
      --bg-0: #04070d;
      --bg-1: #0a1120;
      --panel: rgba(11, 18, 31, 0.92);
      --panel-strong: rgba(19, 30, 54, 0.97);
      --line: #35507f;
      --line-soft: rgba(111, 146, 219, 0.28);
      --text: #eef4ff;
      --muted: #98aed6;
      --mint: #74f0c1;
      --sky: #83b8ff;
      --amber: #ffd575;
      --violet: #ac8cff;
      --red: #ff7f99;
      --slate: #b3bfd9;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      color: var(--text);
      background:
        radial-gradient(circle at top, #1e2b59 0%, #091120 32%, #05070d 100%);
    }
    a { color: #add9ff; }
    h1, h2, h3, p { margin: 0; }
    code {
      display: inline-block;
      padding: 2px 6px;
      border: 1px solid #29426c;
      background: #0a1325;
    }
    main {
      width: min(1680px, calc(100% - 16px));
      margin: 0 auto;
      padding: 10px 0 28px;
      display: grid;
      gap: 12px;
    }
    header, section {
      border: 3px solid var(--line);
      background: var(--panel);
      box-shadow: 0 0 0 3px rgba(3, 7, 15, 0.9), inset 0 0 0 1px rgba(255, 255, 255, 0.03);
      padding: 14px;
      overflow: hidden;
    }
    .header-grid,
    .monitor-grid,
    .stats-grid,
    .cards-grid,
    .footer-grid,
    .ticker-grid,
    .gate-strip-grid {
      display: grid;
      gap: 12px;
    }
    .header-grid {
      grid-template-columns: minmax(0, 1.7fr) minmax(320px, 0.95fr);
      align-items: start;
    }
    .badge, .state-pill, .legend-pill, .ticker-pill {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      width: fit-content;
      padding: 6px 10px;
      border: 2px solid var(--line);
      background: var(--panel-strong);
      text-transform: uppercase;
      letter-spacing: 0.08em;
      font-size: 12px;
    }
    .header-copy {
      display: grid;
      gap: 10px;
    }
    .header-copy h1 {
      font-size: clamp(32px, 4vw, 58px);
      line-height: 0.96;
    }
    .muted { color: var(--muted); }
    .panel-stack { display: grid; gap: 12px; }
    .panel,
    .stat-card,
    .mapping-card,
    .log-card,
    .event-card,
    .zone-card,
    .gate-strip,
    .ticker-card {
      border: 2px solid var(--line);
      background: var(--panel-strong);
    }
    .panel,
    .stat-card,
    .mapping-card,
    .event-card,
    .zone-card,
    .gate-strip,
    .ticker-card { padding: 12px; }
    .panel strong, .zone-card strong, .event-card strong, .stat-card strong { display: block; }
    .monitor-grid {
      grid-template-columns: minmax(0, 2.45fr) minmax(360px, 0.95fr);
      align-items: start;
    }
    .world-stage {
      position: relative;
      border: 3px solid var(--line);
      min-height: 780px;
      background: linear-gradient(180deg, #132758 0%, #102443 34%, #0b1322 100%);
      overflow: hidden;
    }
    #world-canvas {
      display: block;
      width: 100%;
      min-height: 780px;
      image-rendering: pixelated;
      background: transparent;
    }
    .scan-overlay {
      position: absolute;
      inset: 0;
      background: linear-gradient(
        180deg,
        rgba(255, 255, 255, 0.05) 0%,
        rgba(255, 255, 255, 0.0) 8%,
        rgba(255, 255, 255, 0.05) 16%
      );
      background-size: 100% 18px;
      opacity: 0.16;
      pointer-events: none;
    }
    .scene-overlay {
      position: absolute;
      inset: 0;
      pointer-events: none;
      display: grid;
      grid-template-rows: auto 1fr auto;
      gap: 16px;
      padding: 18px;
    }
    .scene-top, .scene-bottom {
      display: flex;
      justify-content: space-between;
      gap: 14px;
    }
    .scene-copy, .scene-hud, .scene-footer-card {
      display: grid;
      gap: 8px;
      padding: 12px;
      border: 2px solid rgba(111, 146, 219, 0.35);
      background: rgba(7, 12, 24, 0.72);
      backdrop-filter: blur(4px);
      max-width: min(400px, 46%);
    }
    .scene-copy strong {
      font-size: clamp(28px, 3vw, 48px);
      line-height: 0.96;
    }
    .scene-hud {
      justify-items: end;
      text-align: right;
    }
    .scene-footer {
      display: flex;
      justify-content: space-between;
      align-items: end;
      gap: 12px;
    }
    .scene-footer-card {
      max-width: min(430px, 52%);
    }
    .visualizer-sidebar {
      display: grid;
      gap: 12px;
    }
    .zone-identity-grid, .stats-grid, .cards-grid, .ticker-grid {
      grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
    }
    .zone-identity-grid {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .zone-card.active {
      box-shadow: 0 0 0 2px rgba(131, 184, 255, 0.3), inset 0 0 0 1px rgba(255, 255, 255, 0.08);
      transform: translateY(-2px);
    }
    .zone-key {
      font-size: 11px;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--muted);
    }
    .ticker-card {
      min-height: 72px;
      display: grid;
      align-content: center;
      gap: 4px;
    }
    .ticker-card p,
    .ticker-card span,
    .event-card p,
    .event-card span,
    .panel p,
    .zone-card p,
    .zone-card span {
      color: var(--muted);
    }
    .gate-strip-grid {
      grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
    }
    .gate-bar {
      margin-top: 10px;
      height: 12px;
      border: 1px solid var(--line-soft);
      background: #0a1322;
      overflow: hidden;
    }
    .gate-fill {
      height: 100%;
      background: linear-gradient(90deg, #2f537d 0%, #83b8ff 100%);
    }
    .cards-grid {
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    }
    .event-card.good { border-color: rgba(116, 240, 193, 0.45); }
    .event-card.bad { border-color: rgba(255, 127, 153, 0.45); }
    .event-card.info { border-color: rgba(131, 184, 255, 0.45); }
    .event-card.neutral { border-color: rgba(179, 191, 217, 0.4); }
    .state-pill { width: fit-content; }
    .status-good { color: var(--mint); }
    .status-info { color: var(--sky); }
    .status-warn { color: var(--amber); }
    .status-bad { color: var(--red); }
    .status-neutral { color: var(--slate); }
    .footer-grid {
      grid-template-columns: minmax(0, 1.4fr) minmax(320px, 0.8fr);
    }
    .log-card { padding: 0; overflow: hidden; }
    .log-card h3, .mapping-card h3 { padding: 12px; border-bottom: 2px solid var(--line); }
    #heartbeat-list {
      list-style: none;
      margin: 0;
      padding: 0;
      max-height: 420px;
      overflow: auto;
    }
    #heartbeat-list li {
      display: grid;
      gap: 4px;
      padding: 10px 12px;
      border-top: 1px solid rgba(91, 120, 173, 0.25);
    }
    #mapping-rules { display: grid; gap: 10px; }
    @media (max-width: 1180px) {
      .monitor-grid, .header-grid, .footer-grid { grid-template-columns: 1fr; }
      .scene-overlay {
        position: static;
        pointer-events: auto;
        padding: 14px;
      }
      .scene-top, .scene-bottom, .scene-footer { display: grid; }
      .scene-copy,
      .scene-hud,
      .scene-footer-card {
        max-width: none;
        text-align: left;
        justify-items: start;
      }
      .world-stage, #world-canvas { min-height: 620px; }
    }
    @media (max-width: 760px) {
      main { width: min(100%, calc(100% - 8px)); }
      header, section { padding: 10px; }
      .zone-identity-grid,
      .gate-strip-grid,
      .ticker-grid,
      .stats-grid,
      .cards-grid { grid-template-columns: 1fr; }
      .world-stage, #world-canvas { min-height: 520px; }
    }
  </style>
</head>
<body>
  <main id="visualizer-shell" class="visualizer-shell-page">
    <header>
      <div class="header-grid">
        <div class="header-copy">
          <span class="badge">Read-only pixel monitor</span>
          <h1>Trade Bot Visualizer</h1>
          <p class="muted">
            Immersive monitoring surface for sanitized operator telemetry only. No token fields,
            no approvals, no mutation controls, no browser persistence,
            and no unsafe HTML rendering.
          </p>
          <div class="ticker-grid" id="scene-ticker"></div>
        </div>
        <div class="panel-stack">
          <div class="panel">
            <strong>Safe Links</strong>
            <p><a href="/visualizer">Reload visualizer shell</a></p>
            <p><a href="/api/v1/operator/visualizer-state">Open visualizer JSON</a></p>
            <p><a href="/api/v1/operator/status">Open operator status</a></p>
            <p><a href="/operator">Open operator console</a></p>
          </div>
          <div class="panel">
            <strong>Polling</strong>
            <p class="muted">
              Refreshes every 15 seconds from <code>/api/v1/operator/visualizer-state</code>.
            </p>
            <p id="fetch-status">Starting visual telemetry poll...</p>
          </div>
        </div>
      </div>
    </header>

    <section>
      <div class="gate-strip-grid" id="gate-strip-grid"></div>
    </section>

    <section>
      <div class="monitor-grid">
        <div class="world-stage" id="world-stage">
          <canvas
            id="world-canvas"
            width="1280"
            height="780"
            aria-label="Visualizer world canvas"
          ></canvas>
          <div class="scan-overlay"></div>
          <div class="scene-overlay">
            <div class="scene-top">
              <div class="scene-copy">
                <span class="badge" id="bot-id">trade-bot</span>
                <strong id="visual-room">Harbor Sleep Quarter</strong>
                <span class="muted" id="visual-room-subtitle">Quiet harbor skyline</span>
                <span id="visual-state" class="state-pill status-neutral">idle</span>
                <p id="visual-headline">Loading scene state...</p>
                <p class="muted" id="visual-reason">Waiting for visualizer payload...</p>
              </div>
              <div class="scene-hud">
                <span class="legend-pill" id="signal-source">signal: none</span>
                <p id="signal-time">time: unknown</p>
                <p id="room-summary">Waiting for backend state...</p>
                <p class="muted" id="motion-profile">motion: low drift</p>
              </div>
            </div>
            <div></div>
            <div class="scene-footer">
              <div class="scene-footer-card">
                <strong>Order Cue</strong>
                <p id="order-cue-headline">No recent manual-order cue is active.</p>
                <p class="muted" id="order-cue-detail">Waiting for manual-order telemetry.</p>
              </div>
              <div class="scene-footer-card">
                <strong>Stale-State Policy</strong>
                <p class="muted" id="stale-state-policy">
                  Latest relevant outcome wins while order and preview cues stay visible.
                </p>
              </div>
            </div>
          </div>
        </div>

        <aside id="visualizer-sidebar" class="visualizer-sidebar">
          <div class="panel">
            <strong>World Zones</strong>
            <div class="zone-identity-grid" id="zone-identity-grid"></div>
          </div>

          <div class="panel">
            <strong>Manual Order Lifecycle</strong>
            <p><span id="manual-lifecycle-state" class="state-pill status-neutral">idle</span></p>
            <p id="manual-lifecycle-label">Awaiting manual order telemetry...</p>
            <p class="muted" id="manual-lifecycle-detail">No lifecycle detail yet.</p>
            <p id="manual-lifecycle-operation">operation: none</p>
            <p id="manual-lifecycle-status">status: unknown</p>
            <p class="muted" id="manual-lifecycle-reason">
              No manual testnet order audit recorded yet.
            </p>
          </div>

          <div class="panel">
            <strong>Read-Only Contract</strong>
            <p class="muted">
              This surface is monitoring-only. It never renders token fields, approvals,
              order placement, order cancellation, or protected mutation forms.
            </p>
          </div>
        </aside>
      </div>
    </section>

    <section>
      <h2>Control Deck Summary</h2>
      <div class="stats-grid" id="summary-grid"></div>
    </section>

    <section>
      <h2>Event Cards</h2>
      <div class="cards-grid" id="event-card-grid"></div>
    </section>

    <section>
      <h2>Scene Telemetry</h2>
      <div class="cards-grid" id="scene-telemetry-cards"></div>
    </section>

    <section class="footer-grid">
      <div class="log-card">
        <h3>Pulse Stream</h3>
        <ul id="heartbeat-list"></ul>
      </div>
      <div class="mapping-card">
        <h3>State Mapping Precedence</h3>
        <div id="mapping-rules"></div>
      </div>
    </section>
  </main>

  <script>
    const POLL_INTERVAL_MS = 15000;
    const sceneCanvas = document.getElementById("world-canvas");
    const sceneContext = sceneCanvas.getContext("2d");
    const botId = document.getElementById("bot-id");
    const visualRoom = document.getElementById("visual-room");
    const visualRoomSubtitle = document.getElementById("visual-room-subtitle");
    const visualState = document.getElementById("visual-state");
    const visualHeadline = document.getElementById("visual-headline");
    const visualReason = document.getElementById("visual-reason");
    const signalSource = document.getElementById("signal-source");
    const signalTime = document.getElementById("signal-time");
    const roomSummary = document.getElementById("room-summary");
    const motionProfile = document.getElementById("motion-profile");
    const staleStatePolicy = document.getElementById("stale-state-policy");
    const orderCueHeadline = document.getElementById("order-cue-headline");
    const orderCueDetail = document.getElementById("order-cue-detail");
    const fetchStatus = document.getElementById("fetch-status");
    const heartbeatList = document.getElementById("heartbeat-list");
    const summaryGrid = document.getElementById("summary-grid");
    const mappingRules = document.getElementById("mapping-rules");
    const sceneTelemetryCards = document.getElementById("scene-telemetry-cards");
    const manualLifecycleState = document.getElementById("manual-lifecycle-state");
    const manualLifecycleLabel = document.getElementById("manual-lifecycle-label");
    const manualLifecycleDetail = document.getElementById("manual-lifecycle-detail");
    const manualLifecycleOperation = document.getElementById("manual-lifecycle-operation");
    const manualLifecycleStatus = document.getElementById("manual-lifecycle-status");
    const manualLifecycleReason = document.getElementById("manual-lifecycle-reason");
    const zoneIdentityGrid = document.getElementById("zone-identity-grid");
    const gateStripGrid = document.getElementById("gate-strip-grid");
    const sceneTicker = document.getElementById("scene-ticker");
    const eventCardGrid = document.getElementById("event-card-grid");

    const zonePositions = {
      idle: { x: 160, y: 520, room: "Harbor Sleep Quarter" },
      scanning: { x: 340, y: 420, room: "Relay Garden" },
      analyzing: { x: 560, y: 300, room: "Signal Workshop" },
      preview_ready: { x: 770, y: 210, room: "Blueprint Loft" },
      working_order: { x: 1010, y: 360, room: "Order Bridge" },
      canceled: { x: 780, y: 560, room: "Resolve Arcade" },
      error: { x: 1110, y: 580, room: "Red Beacon Alley" },
      autopilot_scanning: { x: 340, y: 420, room: "Relay Garden" },
      autopilot_working_order: { x: 1010, y: 360, room: "Order Bridge" },
      autopilot_stopped: { x: 160, y: 520, room: "Harbor Sleep Quarter" },
      autopilot_killed: { x: 1110, y: 580, room: "Red Beacon Alley" }
    };

    const statePalette = {
      idle: {
        skyTop: "#25345f",
        skyBottom: "#111a33",
        accent: "#b3bfd9",
        glow: "rgba(179, 191, 217, 0.24)",
        fill: "#30446e",
        statusClass: "status-neutral"
      },
      scanning: {
        skyTop: "#12395d",
        skyBottom: "#0f1d35",
        accent: "#74f0c1",
        glow: "rgba(116, 240, 193, 0.28)",
        fill: "#1d7d73",
        statusClass: "status-good"
      },
      analyzing: {
        skyTop: "#103c74",
        skyBottom: "#0d1730",
        accent: "#83b8ff",
        glow: "rgba(131, 184, 255, 0.28)",
        fill: "#245399",
        statusClass: "status-info"
      },
      preview_ready: {
        skyTop: "#55356f",
        skyBottom: "#19152d",
        accent: "#ffd575",
        glow: "rgba(255, 213, 117, 0.3)",
        fill: "#7f5a32",
        statusClass: "status-warn"
      },
      working_order: {
        skyTop: "#2f2c7a",
        skyBottom: "#13162f",
        accent: "#ac8cff",
        glow: "rgba(172, 140, 255, 0.3)",
        fill: "#53459d",
        statusClass: "status-info"
      },
      canceled: {
        skyTop: "#30415a",
        skyBottom: "#121927",
        accent: "#b3bfd9",
        glow: "rgba(179, 191, 217, 0.22)",
        fill: "#4b596d",
        statusClass: "status-neutral"
      },
      error: {
        skyTop: "#5b182f",
        skyBottom: "#180c18",
        accent: "#ff7f99",
        glow: "rgba(255, 127, 153, 0.34)",
        fill: "#8d3046",
        statusClass: "status-bad"
      },
      autopilot_scanning: {
        skyTop: "#12395d",
        skyBottom: "#0f1d35",
        accent: "#74f0c1",
        glow: "rgba(116, 240, 193, 0.28)",
        fill: "#1d7d73",
        statusClass: "status-good"
      },
      autopilot_working_order: {
        skyTop: "#2f2c7a",
        skyBottom: "#13162f",
        accent: "#ac8cff",
        glow: "rgba(172, 140, 255, 0.3)",
        fill: "#53459d",
        statusClass: "status-info"
      },
      autopilot_stopped: {
        skyTop: "#25345f",
        skyBottom: "#111a33",
        accent: "#b3bfd9",
        glow: "rgba(179, 191, 217, 0.24)",
        fill: "#30446e",
        statusClass: "status-neutral"
      },
      autopilot_killed: {
        skyTop: "#5b182f",
        skyBottom: "#180c18",
        accent: "#ff7f99",
        glow: "rgba(255, 127, 153, 0.34)",
        fill: "#8d3046",
        statusClass: "status-bad"
      }
    };

    const sceneModel = {
      state: "idle",
      room: zonePositions.idle.room,
      reason: "Loading visual state...",
      headline: "Loading scene state...",
      subtitle: "Quiet harbor skyline",
      motionProfile: "low drift",
      signalSource: "none",
      signalTime: "unknown",
      staleStatePolicy: "Latest relevant outcome wins while order and preview cues stay visible.",
      orderCueHeadline: "No recent manual-order cue is active.",
      orderCueDetail: "Waiting for manual-order telemetry.",
      botLabel: "trade-bot",
      targetX: zonePositions.idle.x,
      targetY: zonePositions.idle.y,
      botX: zonePositions.idle.x,
      botY: zonePositions.idle.y,
      heartbeat: [],
      lifecycleState: "idle"
    };

    function setText(node, value) {
      node.textContent = String(value);
    }

    function stateClassName(stateName) {
      const palette = statePalette[stateName] || statePalette.idle;
      return "state-pill " + palette.statusClass;
    }

    function resizeCanvas() {
      const bounds = sceneCanvas.getBoundingClientRect();
      const width = Math.max(320, Math.floor(bounds.width));
      const height = Math.max(520, Math.floor(bounds.height || 780));
      if (sceneCanvas.width !== width || sceneCanvas.height !== height) {
        sceneCanvas.width = width;
        sceneCanvas.height = height;
      }
    }

    function drawPixelRect(x, y, w, h, fillStyle) {
      sceneContext.fillStyle = fillStyle;
      sceneContext.fillRect(Math.round(x), Math.round(y), Math.round(w), Math.round(h));
    }

    function renderSummary(summary) {
      summaryGrid.replaceChildren();
      const items = [
        ["Mode", summary.mode],
        ["Paused", String(summary.paused)],
        ["Pre-testnet", String(summary.pre_testnet_ready)],
        ["Runtime testnet", String(summary.runtime_testnet_ready)],
        ["Read-only gate", String(summary.read_only_connectivity_gate_ready)],
        ["Auth gate", String(summary.authenticated_read_only_gate_ready)],
        ["Auth preflight", String(summary.authenticated_runtime_preflight_ready)],
        ["Read-only audits", String(summary.read_only_audit_count)],
        ["Authenticated audits", String(summary.authenticated_audit_count)],
        ["Manual order audits", String(summary.manual_order_audit_count)],
        ["Latest read-only", summary.latest_read_only_status],
        ["Latest authenticated", summary.latest_authenticated_status],
        ["Latest manual", summary.latest_manual_order_status]
      ];
      items.forEach(([label, value]) => {
        const card = document.createElement("div");
        const title = document.createElement("span");
        const body = document.createElement("strong");
        card.className = "stat-card";
        title.textContent = label;
        title.className = "muted";
        body.textContent = String(value);
        card.append(title, document.createElement("br"), body);
        summaryGrid.append(card);
      });
    }

    function renderTicker(items) {
      sceneTicker.replaceChildren();
      const list = Array.isArray(items) ? items : [];
      list.forEach((item) => {
        const card = document.createElement("div");
        const label = document.createElement("span");
        const value = document.createElement("strong");
        card.className = "ticker-card";
        label.textContent = item.label || "signal";
        label.className = "ticker-pill";
        value.textContent = item.value || "unknown";
        card.append(label, value);
        sceneTicker.append(card);
      });
    }

    function renderGateStrips(items) {
      gateStripGrid.replaceChildren();
      const list = Array.isArray(items) ? items : [];
      list.forEach((item) => {
        const card = document.createElement("div");
        const heading = document.createElement("strong");
        const detail = document.createElement("p");
        const bar = document.createElement("div");
        const fill = document.createElement("div");
        card.className = "gate-strip";
        heading.textContent = item.label + " | " + (item.ready ? "ready" : "watching");
        detail.textContent = item.detail || "";
        detail.className = "muted";
        bar.className = "gate-bar";
        fill.className = "gate-fill";
        fill.style.width = String(item.percent || 0) + "%";
        bar.append(fill);
        card.append(heading, detail, bar);
        gateStripGrid.append(card);
      });
    }

    function renderZones(items) {
      zoneIdentityGrid.replaceChildren();
      const list = Array.isArray(items) ? items : [];
      list.forEach((item) => {
        const card = document.createElement("div");
        const key = document.createElement("span");
        const room = document.createElement("strong");
        const title = document.createElement("p");
        const detail = document.createElement("p");
        card.className = item.active ? "zone-card active" : "zone-card";
        key.className = "zone-key";
        key.textContent = item.key || "idle";
        room.textContent = item.room || "Unknown room";
        title.textContent = item.title || "";
        detail.textContent = item.detail || "";
        detail.className = "muted";
        card.append(key, room, title, detail);
        zoneIdentityGrid.append(card);
      });
    }

    function renderTelemetryCards(payload) {
      sceneTelemetryCards.replaceChildren();
      const items = [
        ["Visualizer state", payload.visual.state],
        ["Mapped room", payload.visual.room],
        ["Signal source", payload.visual.signal_source || "none"],
        ["Signal time", payload.visual.signal_time || "unknown"],
        ["Lifecycle state", payload.manual_order_lifecycle.state || "idle"],
        ["Latest lifecycle op", payload.manual_order_lifecycle.latest_operation || "none"],
        ["Motion profile", payload.visual.motion_profile || "low drift"],
        ["Scene intensity", payload.visual.intensity || "low"]
      ];
      items.forEach(([label, value]) => {
        const card = document.createElement("div");
        const heading = document.createElement("strong");
        const body = document.createElement("p");
        card.className = "panel";
        heading.textContent = label;
        body.textContent = String(value);
        body.className = "muted";
        card.append(heading, body);
        sceneTelemetryCards.append(card);
      });
    }

    function renderEventCards(items) {
      eventCardGrid.replaceChildren();
      const list = Array.isArray(items) ? items : [];
      list.forEach((item) => {
        const card = document.createElement("div");
        const title = document.createElement("strong");
        const time = document.createElement("span");
        const message = document.createElement("p");
        card.className = "event-card " + (item.tone || "neutral");
        title.textContent = item.title || "event";
        time.textContent = item.time || "unknown";
        time.className = "muted";
        message.textContent = item.message || "No detail available.";
        card.append(title, time, message);
        eventCardGrid.append(card);
      });
    }

    function renderHeartbeat(entries) {
      heartbeatList.replaceChildren();
      if (!entries.length) {
        const empty = document.createElement("li");
        empty.textContent = "No heartbeat entries yet. The backend is readable but quiet.";
        heartbeatList.append(empty);
        return;
      }
      entries.forEach((entry) => {
        const item = document.createElement("li");
        const label = document.createElement("strong");
        const time = document.createElement("span");
        const message = document.createElement("span");
        label.textContent = entry.label;
        time.textContent = entry.time;
        time.className = "muted";
        message.textContent = entry.message;
        item.append(label, time, message);
        heartbeatList.append(item);
      });
    }

    function renderMapping(rules) {
      mappingRules.replaceChildren();
      const list = Array.isArray(rules) ? rules : [];
      list.forEach((rule) => {
        const wrapper = document.createElement("div");
        const title = document.createElement("p");
        const detail = document.createElement("p");
        wrapper.className = "panel";
        title.textContent = rule.state + " -> " + rule.room;
        detail.textContent = rule.when;
        detail.className = "muted";
        wrapper.append(title, detail);
        mappingRules.append(wrapper);
      });
    }

    function renderManualOrderLifecycle(lifecycle) {
      const stateName = lifecycle.state || "idle";
      setText(manualLifecycleState, stateName);
      manualLifecycleState.className = stateClassName(stateName);
      setText(manualLifecycleLabel, lifecycle.label || "Awaiting operator preview");
      setText(manualLifecycleDetail, lifecycle.detail || "No lifecycle detail yet.");
      setText(manualLifecycleOperation, "operation: " + (lifecycle.latest_operation || "none"));
      setText(manualLifecycleStatus, "status: " + (lifecycle.latest_status || "unknown"));
      setText(
        manualLifecycleReason,
        lifecycle.latest_reason || "No manual testnet order audit recorded yet."
      );
      sceneModel.lifecycleState = stateName;
    }

    function applyPayload(payload) {
      const visual = payload.visual || {};
      const scene = payload.scene || {};
      const orderCues = payload.order_cues || {};
      const zone = zonePositions[visual.state] || zonePositions.idle;
      const normalizedRoom = visual.room || zone.room;
      sceneModel.state = visual.state || "idle";
      sceneModel.room = normalizedRoom;
      sceneModel.reason = visual.reason || "No reason available.";
      sceneModel.headline = scene.headline || "Live telemetry updated.";
      sceneModel.subtitle = visual.room_subtitle || "Quiet harbor skyline";
      sceneModel.motionProfile = visual.motion_profile || scene.motion_profile || "low drift";
      sceneModel.signalSource = visual.signal_source || "none";
      sceneModel.signalTime = visual.signal_time || "unknown";
      sceneModel.staleStatePolicy = scene.stale_state_policy || sceneModel.staleStatePolicy;
      sceneModel.orderCueHeadline = orderCues.headline || "No recent manual-order cue is active.";
      sceneModel.orderCueDetail = orderCues.detail || "Waiting for manual-order telemetry.";
      sceneModel.botLabel = payload.bot.identifier || "trade-bot";
      sceneModel.targetX = zone.x;
      sceneModel.targetY = zone.y;
      sceneModel.heartbeat = Array.isArray(payload.heartbeat.entries)
        ? payload.heartbeat.entries.slice(0, 12)
        : [];

      setText(botId, sceneModel.botLabel);
      setText(visualRoom, normalizedRoom);
      setText(visualRoomSubtitle, sceneModel.subtitle);
      setText(visualState, sceneModel.state);
      visualState.className = stateClassName(sceneModel.state);
      setText(visualHeadline, sceneModel.headline);
      setText(visualReason, sceneModel.reason);
      setText(signalSource, "signal: " + sceneModel.signalSource);
      setText(signalTime, "time: " + sceneModel.signalTime);
      setText(
        roomSummary,
        scene.subheadline ||
          (sceneModel.state + " mapped from the latest relevant runtime outcome.")
      );
      setText(motionProfile, "motion: " + sceneModel.motionProfile);
      setText(staleStatePolicy, sceneModel.staleStatePolicy);
      setText(orderCueHeadline, sceneModel.orderCueHeadline);
      setText(orderCueDetail, sceneModel.orderCueDetail);

      renderTicker(payload.ticker && payload.ticker.items);
      renderGateStrips(payload.gate_progress && payload.gate_progress.items);
      renderZones(payload.zones && payload.zones.items);
      renderSummary(payload.summary || {});
      renderEventCards(payload.event_cards && payload.event_cards.items);
      renderTelemetryCards(payload);
      renderHeartbeat(sceneModel.heartbeat);
      renderMapping(visual.mapping_rules || []);
      renderManualOrderLifecycle(payload.manual_order_lifecycle || {});
      setText(fetchStatus, "Live read-only telemetry OK.");
    }

    function drawScene(timeMs) {
      resizeCanvas();
      const width = sceneCanvas.width;
      const height = sceneCanvas.height;
      const palette = statePalette[sceneModel.state] || statePalette.idle;
      const floorTop = Math.floor(height * 0.72);
      const bob = Math.sin(timeMs / 320) * 8;
      const sweep = Math.sin(timeMs / 1300) * 0.5 + 0.5;
      const drift = Math.cos(timeMs / 900) * 6;
      sceneModel.botX += (sceneModel.targetX - sceneModel.botX) * 0.045;
      sceneModel.botY += (sceneModel.targetY - sceneModel.botY) * 0.045;

      const sky = sceneContext.createLinearGradient(0, 0, 0, height);
      sky.addColorStop(0, palette.skyTop);
      sky.addColorStop(0.45, palette.skyBottom);
      sky.addColorStop(1, "#060a12");
      sceneContext.fillStyle = sky;
      sceneContext.fillRect(0, 0, width, height);

      for (let i = 0; i < 54; i += 1) {
        const x = (i * 97 + Math.sin(timeMs / 700 + i) * 24) % width;
        const y = ((i * 43) % Math.floor(height * 0.46)) + Math.cos(timeMs / 1000 + i) * 5;
        drawPixelRect(
          x,
          y,
          3 + (i % 2),
          3 + (i % 2),
          i % 4 === 0 ? palette.accent : "rgba(255,255,255,0.72)"
        );
      }

      for (let x = 0; x < width; x += 64) {
        const buildingHeight = 80 + ((x / 64) % 5) * 26;
        drawPixelRect(x, floorTop - buildingHeight, 44, buildingHeight, "rgba(11,18,34,0.9)");
        for (let wy = floorTop - buildingHeight + 12; wy < floorTop - 12; wy += 16) {
          for (let wx = x + 8; wx < x + 34; wx += 10) {
            drawPixelRect(
              wx,
              wy,
              4,
              6,
              (wx + wy) % 3 === 0 ? palette.accent : "rgba(255,255,255,0.18)"
            );
          }
        }
      }

      drawPixelRect(0, floorTop, width, height - floorTop, "#101728");
      for (let x = 0; x < width; x += 34) {
        drawPixelRect(
          x,
          floorTop + 24,
          20,
          height - floorTop - 24,
          x % 68 === 0 ? "#1b263d" : "#142033"
        );
      }

      for (let i = 0; i < 14; i += 1) {
        const laneY = floorTop - 18 - (i % 3) * 20;
        const laneX =
          (timeMs / (sceneModel.state === "working_order" ? 1.3 : 2.1) + i * 88) %
            (width + 120) -
          60;
        drawPixelRect(
          laneX,
          laneY,
          24,
          6,
          i % 2 === 0 ? palette.accent : "rgba(255,255,255,0.45)"
        );
      }

      const zoneList = [
        { key: "idle", x: width * 0.08, y: floorTop - 90, w: 150, h: 110 },
        { key: "scanning", x: width * 0.22, y: floorTop - 180, w: 170, h: 132 },
        { key: "analyzing", x: width * 0.40, y: floorTop - 300, w: 170, h: 168 },
        { key: "preview_ready", x: width * 0.58, y: floorTop - 356, w: 150, h: 148 },
        { key: "working_order", x: width * 0.78, y: floorTop - 200, w: 158, h: 120 },
        { key: "canceled", x: width * 0.59, y: floorTop - 72, w: 170, h: 52 },
        { key: "error", x: width * 0.87, y: floorTop - 48, w: 104, h: 42 }
      ];

      zoneList.forEach((zone) => {
        const zonePalette = statePalette[zone.key] || palette;
        const active = sceneModel.state === zone.key;
        const glow = active ? zonePalette.glow : "rgba(255,255,255,0.03)";
        drawPixelRect(zone.x - 10, zone.y - 10, zone.w + 20, zone.h + 20, glow);
        drawPixelRect(zone.x, zone.y, zone.w, zone.h, zonePalette.fill);
        drawPixelRect(zone.x + 12, zone.y + 14, zone.w - 24, 14, "rgba(255,255,255,0.16)");
        drawPixelRect(
          zone.x + 18,
          zone.y + zone.h - 16,
          zone.w - 36,
          6,
          active ? palette.accent : "rgba(255,255,255,0.12)"
        );
      });

      if (sceneModel.state === "scanning" || sceneModel.state === "analyzing") {
        const beamX = width * (0.18 + sweep * 0.58);
        sceneContext.fillStyle = "rgba(131, 184, 255, 0.08)";
        sceneContext.beginPath();
        sceneContext.moveTo(beamX, 110);
        sceneContext.lineTo(beamX - 100, floorTop + 30);
        sceneContext.lineTo(beamX + 100, floorTop + 30);
        sceneContext.closePath();
        sceneContext.fill();
      }

      const botX = Math.max(36, Math.min(width - 36, sceneModel.botX * width / 1280));
      const botY = Math.max(120, Math.min(height - 110, sceneModel.botY * height / 780));
      const botBaseY = botY + bob;
      drawPixelRect(botX - 28, botBaseY - 64, 56, 62, "#d7e4ff");
      drawPixelRect(botX - 18, botBaseY - 46, 36, 18, palette.accent);
      drawPixelRect(botX - 30, botBaseY - 8, 16, 34, "#101727");
      drawPixelRect(botX + 14, botBaseY - 8, 16, 34, "#101727");
      drawPixelRect(botX - 16, botBaseY - 52, 6, 6, "#09101d");
      drawPixelRect(botX + 10, botBaseY - 52, 6, 6, "#09101d");
      drawPixelRect(botX - 10, botBaseY - 22, 20, 8, "rgba(255,255,255,0.2)");

      const trailCount = sceneModel.state === "error"
        ? 12
        : sceneModel.state === "working_order"
          ? 10
          : 7;
      for (let i = 0; i < trailCount; i += 1) {
        const size = (i % 3) + 2;
        const px = botX - 34 - i * 12;
        const py = botBaseY - 18 + Math.sin(timeMs / 220 + i) * 12;
        drawPixelRect(
          px,
          py,
          size * 2,
          size * 2,
          i % 2 === 0 ? palette.accent : "rgba(255,255,255,0.36)"
        );
      }

      if (
        sceneModel.state === "preview_ready" ||
        sceneModel.state === "working_order" ||
        sceneModel.state === "error"
      ) {
        for (let ring = 0; ring < 3; ring += 1) {
          const radius = 40 + ring * 18 + Math.sin(timeMs / 240 + ring) * 3;
          sceneContext.strokeStyle = ring === 0 ? palette.accent : "rgba(255,255,255,0.15)";
          sceneContext.lineWidth = 2;
          sceneContext.beginPath();
          sceneContext.arc(botX, botBaseY - 18, radius, 0, Math.PI * 2);
          sceneContext.stroke();
        }
      }

      sceneContext.font = "bold 15px 'Trebuchet MS', sans-serif";
      sceneContext.fillStyle = "rgba(255,255,255,0.82)";
      sceneContext.fillText(sceneModel.room, 24, height - 28);
      sceneContext.font = "12px 'Trebuchet MS', sans-serif";
      sceneContext.fillStyle = palette.accent;
      sceneContext.fillText(sceneModel.motionProfile, 24, height - 10);
      window.requestAnimationFrame(drawScene);
    }

    async function refreshVisualizer() {
      try {
        const response = await fetch("/api/v1/operator/visualizer-state", {
          headers: { "Accept": "application/json" }
        });
        if (!response.ok) {
          throw new Error("Visualizer state request failed with " + response.status);
        }
        const payload = await response.json();
        applyPayload(payload);
      } catch (error) {
        sceneModel.state = "error";
        sceneModel.room = "Red Beacon Alley";
        sceneModel.reason = "Read-only visualizer data is currently unavailable.";
        sceneModel.headline = "Monitor link degraded";
        sceneModel.subtitle = "Beacon warning district";
        sceneModel.motionProfile = "alert strobe";
        sceneModel.signalSource = "fetch";
        sceneModel.signalTime = "unknown";
        sceneModel.targetX = zonePositions.error.x;
        sceneModel.targetY = zonePositions.error.y;
        setText(fetchStatus, error.message);
        setText(visualState, "error");
        visualState.className = stateClassName("error");
        setText(visualRoom, sceneModel.room);
        setText(visualRoomSubtitle, sceneModel.subtitle);
        setText(visualHeadline, sceneModel.headline);
        setText(visualReason, sceneModel.reason);
        setText(signalSource, "signal: fetch");
        setText(signalTime, "time: unknown");
        setText(motionProfile, "motion: alert strobe");
        setText(
          roomSummary,
          "The page stays readable and monitoring-only even when the backend cannot answer."
        );
      }
    }

    resizeCanvas();
    window.addEventListener("resize", resizeCanvas);
    window.requestAnimationFrame(drawScene);
    refreshVisualizer();
    window.setInterval(refreshVisualizer, POLL_INTERVAL_MS);
  </script>
</body>
</html>"""


@router.get("/operator", response_class=HTMLResponse)
async def get_operator_console() -> str:
    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>BTC/USDT Operator Console</title>
  <style>
    :root {
      color-scheme: dark;
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }
    body { margin: 0; background: #08111f; color: #e8eefc; }
    main { width: min(960px, calc(100% - 32px)); margin: 0 auto; padding: 40px 0; }
    section {
      border: 1px solid #243247;
      border-radius: 16px;
      background: #101b2d;
      padding: 20px;
      margin: 16px 0;
    }
    a { color: #8fc7ff; }
    code { background: #17243a; padding: 2px 6px; border-radius: 6px; }
    label { display: grid; gap: 6px; margin: 10px 0; }
    input, select, textarea, button {
      border: 1px solid #314765;
      border-radius: 8px;
      background: #091426;
      color: #e8eefc;
      padding: 10px;
      font: inherit;
    }
    button { cursor: pointer; background: #17375d; }
    button:hover { background: #214b7a; }
    .notice { color: #b8c7dc; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
    .card { border: 1px solid #263853; border-radius: 12px; padding: 14px; background: #0c1728; }
    .stack { display: grid; gap: 12px; }
    .pill {
      display: inline-block;
      padding: 6px 10px;
      border: 1px solid #355074;
      border-radius: 999px;
      background: #132238;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      font-size: 12px;
    }
    .split {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
      gap: 12px;
    }
    .action-row { display: flex; flex-wrap: wrap; gap: 8px; }
    .status-good { color: #8ee6a0; }
    .status-warn { color: #ffd36e; }
    .status-bad { color: #ff8f9d; }
    pre { white-space: pre-wrap; word-break: break-word; }
  </style>
</head>
<body>
  <main>
    <h1>BTC/USDT Operator Console</h1>
    <p>
      This foundation is read-only by default and shows the safe administration surface
      available before exchange connectivity exists.
    </p>
    <section>
      <h2>Current Status</h2>
      <div class="grid">
        <div class="card"><strong>Health</strong><br><a href="/health">/health</a></div>
        <div class="card"><strong>Readiness</strong><br><a href="/ready">/ready</a></div>
        <div class="card">
          <strong>Operator Status</strong><br>
          <a href="/api/v1/operator/status">/api/v1/operator/status</a>
        </div>
        <div class="card">
          <strong>Pre-Testnet Package</strong><br>
          <a href="/api/v1/operator/pre-testnet">/api/v1/operator/pre-testnet</a>
        </div>
        <div class="card">
          <strong>Runtime Testnet Gate</strong><br>
          <a href="/api/v1/operator/testnet-readiness">/api/v1/operator/testnet-readiness</a>
        </div>
        <div class="card">
          <strong>Read-Only Connectivity Gate</strong><br>
          <a href="/api/v1/operator/read-only-connectivity-gate">
            /api/v1/operator/read-only-connectivity-gate
          </a>
        </div>
        <div class="card">
          <strong>Authenticated Read-Only Gate</strong><br>
          <a href="/api/v1/operator/authenticated-read-only-gate">
            /api/v1/operator/authenticated-read-only-gate
          </a>
        </div>
        <div class="card">
          <strong>Authenticated Read-Only Shape</strong><br>
          <a href="/api/v1/operator/authenticated-read-only-shape">
            /api/v1/operator/authenticated-read-only-shape
          </a>
        </div>
        <div class="card">
          <strong>Authenticated Read-Only Fixtures</strong><br>
          <a href="/api/v1/operator/authenticated-read-only-fixtures">
            /api/v1/operator/authenticated-read-only-fixtures
          </a>
        </div>
        <div class="card">
          <strong>Authenticated Transport Boundary</strong><br>
          <a href="/api/v1/operator/authenticated-transport-boundary">
            /api/v1/operator/authenticated-transport-boundary
          </a>
        </div>
        <div class="card">
          <strong>Authenticated Transport Runtime Gate</strong><br>
          <a href="/api/v1/operator/authenticated-transport-runtime-gate">
            /api/v1/operator/authenticated-transport-runtime-gate
          </a>
        </div>
        <div class="card">
          <strong>Authenticated Runtime Preflight</strong><br>
          <a href="/api/v1/operator/authenticated-runtime-preflight">
            /api/v1/operator/authenticated-runtime-preflight
          </a>
        </div>
        <div class="card">
          <strong>Artifact Reviews</strong><br>
          <a href="/api/v1/operator/artifact-reviews">/api/v1/operator/artifact-reviews</a>
        </div>
        <div class="card">
          <strong>Dry-Run Execution Planner</strong><br>
          <a href="/api/v1/operator/execution-plan/preview">
            /api/v1/operator/execution-plan/preview
          </a>
        </div>
        <div class="card">
          <strong>Read-Only Visualizer</strong><br>
          <a href="/visualizer">/visualizer</a>
        </div>
      </div>
    </section>
    <section>
      <h2>Admin Boundary</h2>
      <p>
        Mutations require a strong operator bearer secret. Public status never
        reports whether the secret is configured. Without valid configured auth,
        admin mutations stay locked.
      </p>
        <p>
          Current mutations are <code>POST /api/v1/paper/reset</code>, approval
          create/revoke endpoints, artifact review create/decision endpoints, and
          operational pause/resume. They remain local, audited, and do not enable
          exchange or testnet runtime behavior.
        </p>
        <p>
          Keep this console bound to localhost or a private operator network. Do not
          expose it directly on the public internet.
        </p>
    </section>
    <section>
      <h2>Manual Testnet Order Workbench</h2>
      <p>
        Protected operator workflow for the bounded <code>BTCUSDT</code> <code>BUY</code>
        <code>LIMIT</code> <code>GTC</code> family only. Proposal preview is local planning
        only and never places automatically. Explicit confirm still requires a bearer token and
        the exact preview match.
      </p>
      <p class="notice">
        Type the operator bearer token into the field below only when you need a protected action.
        The page keeps it in memory only for the current tab and does not persist it in browser
        storage, HTTP persistence, or local files.
      </p>
      <div class="split">
        <div class="card stack">
          <h3>Protected Action Token</h3>
          <label>
            Operator bearer token
            <input id="manual-operator-token" type="password" autocomplete="off">
          </label>
          <div class="action-row">
            <button type="button" id="manual-clear-token">Clear token field</button>
            <button type="button" id="manual-refresh-open-orders">Refresh open orders</button>
            <button type="button" id="manual-refresh-telemetry">Refresh lifecycle telemetry</button>
          </div>
          <p class="notice" id="manual-order-action-status">
            No manual testnet order action submitted.
          </p>
        </div>
        <form id="manual-order-proposal-preview" class="card stack">
          <h3>Create Proposal Preview</h3>
          <p class="notice">
            Local strategy evaluation only. It can reuse the latest stored operator snapshot
            or accept an explicit 4h/1h snapshot payload, but it never places automatically.
          </p>
          <label>
            Snapshot label
            <input name="label" autocomplete="off" value="operator-btc-scan">
          </label>
          <label>
            Reuse latest stored snapshot
            <input name="useStoredSnapshot" type="checkbox">
          </label>
          <div class="grid">
            <div class="card stack">
              <h4>4h Snapshot</h4>
              <label>Close<input name="fourHourClose" autocomplete="off" value="102000.00"></label>
              <label>High<input name="fourHourHigh" autocomplete="off" value="102500.00"></label>
              <label>Low<input name="fourHourLow" autocomplete="off" value="100800.00"></label>
              <label>EMA Fast
                <input name="fourHourEmaFast" autocomplete="off" value="101200.00">
              </label>
              <label>EMA Mid
                <input name="fourHourEmaMid" autocomplete="off" value="100500.00">
              </label>
              <label>EMA Slow
                <input name="fourHourEmaSlow" autocomplete="off" value="99200.00">
              </label>
              <label>ATR<input name="fourHourAtr" autocomplete="off" value="900.00"></label>
              <label>ADX<input name="fourHourAdx" autocomplete="off" value="28.00"></label>
              <label>Plus DI<input name="fourHourPlusDi" autocomplete="off" value="31.00"></label>
              <label>Minus DI<input name="fourHourMinusDi" autocomplete="off" value="14.00"></label>
              <label>Structure
                <input name="fourHourStructure" autocomplete="off" value="bullish">
              </label>
              <label>Trend<input name="fourHourTrend" autocomplete="off" value="bullish"></label>
            </div>
            <div class="card stack">
              <h4>1h Snapshot</h4>
              <label>Close<input name="oneHourClose" autocomplete="off" value="102050.00"></label>
              <label>High<input name="oneHourHigh" autocomplete="off" value="102120.00"></label>
              <label>Low<input name="oneHourLow" autocomplete="off" value="101900.00"></label>
              <label>EMA Fast
                <input name="oneHourEmaFast" autocomplete="off" value="101980.00">
              </label>
              <label>EMA Mid
                <input name="oneHourEmaMid" autocomplete="off" value="101600.00">
              </label>
              <label>EMA Slow
                <input name="oneHourEmaSlow" autocomplete="off" value="101100.00">
              </label>
              <label>ATR<input name="oneHourAtr" autocomplete="off" value="180.00"></label>
              <label>ADX<input name="oneHourAdx" autocomplete="off" value="25.00"></label>
              <label>Plus DI<input name="oneHourPlusDi" autocomplete="off" value="29.00"></label>
              <label>Minus DI<input name="oneHourMinusDi" autocomplete="off" value="13.00"></label>
              <label>Momentum<input name="oneHourMomentum" autocomplete="off" value="2.00"></label>
              <label>Previous Momentum
                <input name="oneHourPreviousMomentum" autocomplete="off" value="1.00">
              </label>
              <label>Nearest Support
                <input name="oneHourNearestSupport" autocomplete="off" value="101900.00">
              </label>
              <label>Nearest Resistance
                <input name="oneHourNearestResistance" autocomplete="off" value="101980.00">
              </label>
              <label>Last Swing Low
                <input name="oneHourLastSwingLow" autocomplete="off" value="101600.00">
              </label>
              <label>Structure
                <input name="oneHourStructure" autocomplete="off" value="bullish">
              </label>
              <label>Trend<input name="oneHourTrend" autocomplete="off" value="bullish"></label>
            </div>
          </div>
          <button type="submit">Create proposal preview</button>
          <button type="button" id="manual-order-confirm-proposal">Confirm current proposal</button>
        </form>
        <form id="manual-order-lookup" class="card stack">
          <h3>Inspect Or Cancel Order</h3>
          <label>
            Order ID
            <input name="orderId" autocomplete="off">
          </label>
          <label>
            Client order ID
            <input name="clientOrderId" autocomplete="off" maxlength="36">
          </label>
          <div class="action-row">
            <button type="submit">Fetch order status</button>
            <button type="button" id="manual-order-cancel">Cancel matching order</button>
          </div>
          <p class="notice">
            Provide exactly one lookup key: <code>orderId</code> or <code>clientOrderId</code>.
          </p>
        </form>
      </div>
      <div class="grid">
        <div class="card stack">
          <h3>Lifecycle Mirror</h3>
          <p><span id="manual-order-lifecycle-state" class="pill">idle</span></p>
          <p id="manual-order-lifecycle-label">Awaiting operator preview.</p>
          <p class="notice" id="manual-order-lifecycle-detail">
            Read-only lifecycle telemetry loads from <code>/api/v1/operator/visualizer-state</code>.
          </p>
        </div>
        <div class="card stack">
          <h3>Signal Evaluation</h3>
          <pre id="strategy-signal-state">No local strategy evaluation yet.</pre>
        </div>
        <div class="card stack">
          <h3>Current Proposal</h3>
          <p class="notice">
            The current proposal stays in page memory only. Refreshing the page clears it and does
            not confirm anything.
          </p>
          <pre id="manual-order-proposal-state">No proposal preview created in this tab.</pre>
        </div>
        <div class="card stack">
          <h3>Open Orders</h3>
          <pre id="manual-order-open-orders">Open orders not loaded yet.</pre>
        </div>
        <div class="card stack">
          <h3>Order Status</h3>
          <pre id="manual-order-status">Order status not loaded yet.</pre>
        </div>
      </div>
      <p>
        Automatic preview endpoint:
        <a href="/api/v1/operator/strategy/proposal-preview">
          /api/v1/operator/strategy/proposal-preview
        </a>
      </p>
      <p>
        Manual signal proposal fallback remains available at
        <code>/api/v1/operator/manual-testnet-order/proposal-preview</code>.
      </p>
      <p>
        Public audit source:
        <a href="/api/v1/operator/manual-testnet-order/audit">
          /api/v1/operator/manual-testnet-order/audit
        </a>
      </p>
      <pre id="manual-order-audit">Loading manual testnet order audit...</pre>
    </section>
    <section>
      <h2>Run History</h2>
      <p>
        Recent local run records are available from
        <a href="/api/v1/operator/runs">/api/v1/operator/runs</a>.
      </p>
      <pre id="runs">Loading run history...</pre>
    </section>
    <section>
      <h2>Logs And Audit</h2>
      <p>
        Sanitized operational audit entries combine local run records, operator approvals,
        artifact reviews, and pause lifecycle events.
      </p>
      <p><a href="/api/v1/operator/audit">/api/v1/operator/audit</a></p>
      <pre id="audit">Loading audit log...</pre>
    </section>
    <section>
      <h2>Operational Pause</h2>
      <p>
        Pause state is local and gate-enforced for future risky operations. Mutations require
          operator auth; read-only endpoints remain readable.
      </p>
      <p><a href="/api/v1/operator/pause">/api/v1/operator/pause</a></p>
      <pre id="pause">Loading pause state...</pre>
    </section>
    <section>
      <h2>Rollback Procedure</h2>
      <p>
        Rollback is report-only. The checklist documents manual steps and never performs
        destructive rollback automatically.
      </p>
      <p><a href="/api/v1/operator/rollback">/api/v1/operator/rollback</a></p>
      <pre id="rollback">Loading rollback procedure...</pre>
    </section>
    <section>
      <h2>Dry-Run Execution Planner</h2>
      <p>
        Phase 23 previews intended future exchange actions from validated dry-run request
        contracts only. A plan is not authorization to execute: <code>executable</code> and
        <code>runtime_exchange_enabled</code> remain false, and blocked capabilities are listed
        in every response.
      </p>
      <p>
        When a plan references an artifact digest, that digest must have an approved local
        artifact review. Pending or rejected artifact reviews block the preview.
      </p>
      <p>
        <a href="/api/v1/operator/execution-plan/preview">
          /api/v1/operator/execution-plan/preview
        </a>
      </p>
      <pre id="execution-plan">Loading dry-run execution plan preview...</pre>
    </section>
    <section>
      <h2>Pre-Testnet Package</h2>
      <p>
        The final readiness package aggregates quality evidence, auth posture, pause and
        rollback availability, run/audit/approval state, paper/backtest/import readiness,
        and explicit human approval requirements. It is report-only and cannot enable
        exchange connectivity or a testnet trading loop.
      </p>
      <p>
        <code>ready</code> and <code>pre_testnet_ready</code> mean the pre-testnet package
        gate passed. <code>runtime_testnet_ready</code> is the separate future runtime gate
        and may remain false until testnet mode and safe placeholder credentials are
        configured.
      </p>
      <p><a href="/api/v1/operator/pre-testnet">/api/v1/operator/pre-testnet</a></p>
      <pre id="pre-testnet">Loading pre-testnet package...</pre>
    </section>
    <section>
      <h2>Runtime Testnet Readiness Gate</h2>
      <p>
          This Phase 17 gate is report-only. <code>runtime_testnet_ready</code> can become
        true only when <code>EXECUTION_MODE=testnet</code>, safe non-live local credential
        placeholders, and active <code>testnet_readiness</code> approvals are present.
        It never enables Binance connectivity, credential use, orders, or a runtime loop.
      </p>
        <p>
        Phase 18 adds only a Binance spot testnet adapter skeleton. It remains hard-disabled:
        <code>adapter_enabled</code> and <code>runtime_exchange_enabled</code> are false, no
        network client is constructed, and all adapter operations fail closed.
      </p>
      <p>
        Phase 20 adds offline request artifact review/export for validated dry-run contracts only.
        Artifacts are redacted local JSON payloads for human review and contain no signatures,
        authorization headers, credential values, executable URLs, or runtime exchange controls.
      </p>
      <p>
        Phase 21 records human artifact reviews locally. A runtime readiness report can satisfy
        <code>testnet_artifact_reviewed</code> only from an approved review bound to an artifact
        digest, never from a free-text approval claim.
      </p>
      <p>
        Phase 24 adds only a pure testnet client boundary. Request and response envelope models
        and capability metadata exist, but the factory fails closed and no network session,
        Binance SDK, websocket, credential use, or exchange runtime is enabled.
      </p>
      <p><a href="/api/v1/operator/testnet-readiness">/api/v1/operator/testnet-readiness</a></p>
      <pre id="testnet-readiness">Loading runtime testnet gate...</pre>
    </section>
    <section>
      <h2>Read-Only Testnet Connectivity Design Gate</h2>
      <p>
        Phase 28 keeps the design gate and now allows exactly three bounded runtime operations:
        unauthenticated Binance spot testnet <code>ping</code> and
        <code>server_time</code>, plus BTCUSDT-only <code>exchange_info</code>. All remain
        credential-free, operator-triggered, and fail closed.
      </p>
      <p>
        Ping is the safer first proof because it needs no credentials and returns no trading,
        account, or clock data. Server time is the next smallest step and returns only exchange
        clock metadata. Exchange info is strictly bounded to BTCUSDT symbol planning metadata,
        not the full exchange catalog.
      </p>
      <p>
        Approval records must use <code>read_only_connectivity_approval</code>. A ready
        design gate is still insufficient on its own: the new
        <code>read_only_connectivity_runtime.enabled</code> flag must also be set, while
        <code>runtime_exchange_enabled</code> remains false and orders, cancellations, and
        trading loops stay blocked.
      </p>
      <p>
        <a href="/api/v1/operator/read-only-connectivity-gate">
          /api/v1/operator/read-only-connectivity-gate
        </a>
      </p>
      <pre id="read-only-connectivity-gate">Loading read-only connectivity gate...</pre>
      <p>
        Protected runtime proof endpoints:
        <code>POST /api/v1/operator/read-only-connectivity/ping</code> and
        <code>POST /api/v1/operator/read-only-connectivity/server-time</code> and
        <code>POST /api/v1/operator/read-only-connectivity/exchange-info</code>
      </p>
      <p>
        Audit trail endpoint:
        <a href="/api/v1/operator/read-only-connectivity/audit">
          /api/v1/operator/read-only-connectivity/audit
        </a>
      </p>
      <pre id="read-only-connectivity-audit">Loading read-only connectivity audit...</pre>
    </section>
    <section>
      <h2>Authenticated Transport Runtime Gate</h2>
      <p>
        Phase 33 adds the final pure local approval gate before any future authenticated runtime
        step could even be proposed. This is still design metadata only, not runtime enablement.
      </p>
      <p>
        It requires separate <code>authenticated_transport_runtime_gate_approval</code> scopes,
        prior review of the Phase 29 gate, Phase 30 account shape, Phase 31 transport boundary,
        and Phase 32 fixtures, plus reviewed credential custody, signing/time-sync,
        timeout/rate-limit, audit, and kill-switch plans.
      </p>
      <p>
        Even when this gate reports <code>design_ready</code>,
        <code>runtime_enabled</code>, <code>authenticated_transport_enabled</code>,
        <code>authenticated_connectivity_enabled</code>, <code>transport_implemented</code>,
        <code>signing_implemented</code>, <code>auth_headers_constructed</code>, and
        <code>runtime_exchange_enabled</code> remain false. No credentials are consumed and no
        authenticated Binance request path exists.
      </p>
      <p>
        <a href="/api/v1/operator/authenticated-transport-runtime-gate">
          /api/v1/operator/authenticated-transport-runtime-gate
        </a>
      </p>
      <p>
        Phase 34 adds an operator-driven approval checklist for this gate. Use the existing
        protected approval endpoints to record or revoke
        <code>authenticated_transport_runtime_gate_approval</code> scopes after reviewing the
        evidence each scope represents.
      </p>
      <ul id="authenticated-transport-runtime-checklist"></ul>
      <p id="authenticated-transport-runtime-summary" class="notice">
        Loading authenticated transport runtime approval workflow...
      </p>
      <pre id="authenticated-transport-runtime-gate">
Loading authenticated transport runtime gate...</pre>
    </section>
    <section>
      <h2>Authenticated Transport Runtime Approval Workflow</h2>
      <p>
        This checklist is still report-only. Recording approvals updates the gate report only and
        never enables authenticated transport, signing, auth headers, or exchange runtime.
      </p>
      <p class="notice">
        The forms below reuse <code>POST /api/v1/operator/approvals</code> and
        <code>POST /api/v1/operator/approvals/{approval_id}/revoke</code>. The operator bearer
        token is used only for the request and is not persisted by this page.
      </p>
      <div class="grid">
        <form id="create-authenticated-transport-runtime-approval" class="card stack">
          <h3>Record Approval</h3>
          <label>
            Approval type
            <input name="approval_type" autocomplete="off" readonly
              value="authenticated_transport_runtime_gate_approval">
          </label>
          <label>
            Scope
            <select name="scope" required></select>
          </label>
          <label>
            Reason
            <textarea name="reason" maxlength="500" required>
Reviewed report-only authenticated transport runtime gate evidence</textarea>
          </label>
          <label>
            Operator label
            <input name="operator_label" autocomplete="off" maxlength="120" required
              value="local-operator">
          </label>
          <label>
            Operator bearer token
            <input name="operator_token" type="password" autocomplete="off" required>
          </label>
          <button type="submit">Record approval</button>
        </form>
        <form id="revoke-authenticated-transport-runtime-approval" class="card stack">
          <h3>Revoke Approval</h3>
          <label>
            Approval ID
            <input name="approval_id" autocomplete="off" required>
          </label>
          <label>
            Reason
            <textarea name="reason" maxlength="500" required>
Superseded authenticated transport runtime gate review</textarea>
          </label>
          <label>
            Operator bearer token
            <input name="operator_token" type="password" autocomplete="off" required>
          </label>
          <button type="submit">Revoke approval</button>
        </form>
      </div>
      <p id="authenticated-transport-runtime-approval-action-status" class="notice">
        No authenticated transport runtime approval action submitted.
      </p>
      <h3>Active Approval Records</h3>
      <ul id="authenticated-transport-runtime-approval-records"></ul>
      <p>
        Read-only approval audit source:
        <a href="/api/v1/operator/approvals">/api/v1/operator/approvals</a>
      </p>
    </section>
    <section>
      <h2>Authenticated Runtime Preflight</h2>
      <p>
        Phase 35 is the last conservative design-only stop before any first authenticated
        read-only runtime step could be proposed. It adds a pure local preflight checklist and
        auth-material handling rehearsal metadata only.
      </p>
      <p>
        The checklist confirms the Phase 34 gate state, approved artifact review presence,
        sanitized account-shape approval, transport-boundary approval, runtime-gate approval,
        canonical testnet base confirmation, operator auth posture, timeout/rate-limit/audit
        readiness, and kill-switch readiness.
      </p>
      <p>
        The rehearsal documents how future auth material must be provided and redacted without
        implementing signing, auth headers, secret consumption, or authenticated network calls.
        This phase stops here. The next step would require fresh explicit human approval because it
        would approach a first authenticated read-only runtime path.
      </p>
      <p>
        <a href="/api/v1/operator/authenticated-runtime-preflight">
          /api/v1/operator/authenticated-runtime-preflight
        </a>
      </p>
      <pre id="authenticated-runtime-preflight">Loading authenticated runtime preflight...</pre>
    </section>
    <section>
      <h2>Authenticated Read-Only Runtime</h2>
      <p>
        Phase 36 adds exactly one protected authenticated read-only runtime step:
        <code>POST /api/v1/operator/authenticated-read-only/account-snapshot</code>.
        It calls only <code>GET /api/v3/account</code> on the bounded Binance spot testnet base,
        requires the prior gates plus a separate runtime enable flag, and returns only the
        Phase 30 sanitized account snapshot shape.
      </p>
      <p>
        The public audit view for this step is
        <a href="/api/v1/operator/authenticated-read-only/audit">
          /api/v1/operator/authenticated-read-only/audit
        </a>.
        No orders, cancellations, open orders, websocket, or trading loop are added.
      </p>
    </section>
    <section>
      <h2>Authenticated Transport And Signing Boundary</h2>
      <p>
        Phase 31 adds only a pure local design boundary for future authenticated transport and
        request signing inputs. It still does not add authenticated connectivity.
      </p>
      <p>
        The boundary documents request-signing inputs, canonical signing-string policy, header
        construction policy, recvWindow and timestamp policy, secret-material handling, error
        classes, and explicit fail-closed constraints under separate
        <code>authenticated_transport_design_approval</code> scopes.
      </p>
      <p>
        Even when this boundary reports ready, <code>authenticated_connectivity_enabled</code>,
        <code>transport_implemented</code>, <code>signing_implemented</code>,
        <code>auth_headers_constructed</code>, <code>runtime_exchange_enabled</code>, and
        <code>credential_values_used</code> remain false. No auth headers are constructed and no
        secret values are consumed.
      </p>
      <p>
        <a href="/api/v1/operator/authenticated-transport-boundary">
          /api/v1/operator/authenticated-transport-boundary
        </a>
      </p>
      <pre id="authenticated-transport-boundary">Loading authenticated transport boundary...</pre>
    </section>
    <section>
      <h2>Authenticated Read-Only Account Design Gate</h2>
      <p>
        Phase 29 adds only a pure local design gate for a future authenticated read-only
        account snapshot or account info path. It is not an authenticated connectivity feature.
      </p>
      <p>
        Design-ready means the intended first endpoint scope, credential handling policy,
        signing policy, timeout and rate-limit policy, audit and redaction policy, allowed
        fields policy, and fail-closed auth-failure policy are documented and separately
        approved under <code>authenticated_read_only_design_approval</code>.
      </p>
      <p>
        Even when this design gate reports ready, <code>authenticated_read_only_enabled</code>,
        <code>runtime_exchange_enabled</code>, <code>connectivity_enabled</code>, and
        <code>credential_values_used</code> remain false. No authenticated request, signing,
        auth header construction, order capability, or trading loop is added here.
      </p>
      <p>
        <a href="/api/v1/operator/authenticated-read-only-gate">
          /api/v1/operator/authenticated-read-only-gate
        </a>
      </p>
      <pre id="authenticated-read-only-gate">Loading authenticated read-only gate...</pre>
    </section>
    <section>
      <h2>Authenticated Read-Only Account Response Shape</h2>
      <p>
        Phase 30 still does not fetch authenticated account data. It defines the exact
        sanitized public shape for a future <code>account_snapshot</code> response.
      </p>
      <p>
        The shape is bounded to <code>snapshot_kind</code>, <code>account_type</code>,
        <code>permissions</code>, tracked <code>balances</code>, a redacted
        <code>as_of</code> timestamp field, and metadata/audit references. Decimal values stay
        as fixed-point strings, BTC/USDT is the only asset scope, and zero-total assets are
        omitted.
      </p>
      <p>
        The endpoint below returns only schema metadata plus safe placeholder examples. No raw
        exchange payload, auth headers, credential values, signatures, or authenticated transport
        details are exposed.
      </p>
      <p>
        <a href="/api/v1/operator/authenticated-read-only-shape">
          /api/v1/operator/authenticated-read-only-shape
        </a>
      </p>
      <pre id="authenticated-read-only-shape">Loading authenticated read-only shape...</pre>
    </section>
    <section>
      <h2>Authenticated Read-Only Request/Response Fixtures</h2>
      <p>
        Phase 32 adds pure local request/response mapping fixtures for the future authenticated
        <code>account_snapshot</code> endpoint only. The request fixture documents a future
        <code>GET /api/v3/account</code> shape, but transport, signing, auth headers, and secret
        use all remain disabled.
      </p>
      <p>
        The response fixture uses bounded safe placeholders only. It shows how a future raw account
        payload would map into the Phase 30 sanitized public shape, including BTC/USDT filtering,
        zero-total omission, and timestamp redaction.
      </p>
      <p>
        Phase 32 also adds structured failure-policy examples for invalid signature, timestamp
        drift, recvWindow expiry, permission denial, rate limiting, and service unavailability.
        These are design metadata only: every example remains non-executable and no runtime failure
        handler is introduced.
      </p>
      <p>
        <a href="/api/v1/operator/authenticated-read-only-fixtures">
          /api/v1/operator/authenticated-read-only-fixtures
        </a>
      </p>
      <pre id="authenticated-read-only-fixtures">Loading authenticated read-only fixtures...</pre>
    </section>
    <section>
      <h2>Readiness And Approvals</h2>
      <p>
        Approval records are audit-only. Active <code>testnet_readiness</code> approval
        scopes belong to the future runtime testnet readiness report. Active
        <code>pre_testnet_readiness</code> scopes belong to the pre-testnet package.
        Active <code>read_only_connectivity_approval</code> scopes belong only to the
        Phase 25 design gate. Active <code>authenticated_read_only_design_approval</code>
        scopes belong only to the Phase 29 authenticated read-only account design gate. Active
        <code>authenticated_transport_design_approval</code> scopes belong only to the Phase 31
        authenticated transport/signing boundary. Active
        <code>authenticated_transport_runtime_gate_approval</code> scopes belong only to the
        Phase 33 final authenticated runtime design gate. Phase 32 authenticated fixtures are
        report-only examples and require no additional runtime approval surface. None of these
        gates starts exchange connectivity or trading loops.
      </p>
      <p><a href="/api/v1/operator/approvals">/api/v1/operator/approvals</a></p>
      <pre id="approvals">Loading approvals...</pre>
    </section>
    <section>
      <h2>Artifact Review Workflow</h2>
      <p>
        Review exported offline artifacts by digest, then record an approved or rejected local
        decision. Create/review mutations require operator auth and store only digest-bound audit
        metadata, never raw artifact files, signatures, credentials, or request headers.
      </p>
      <p class="notice">
        Type the operator bearer token only when submitting a protected action. This page does not
        persist the token in browser storage; refresh the page to clear field values.
      </p>
      <p><a href="/api/v1/operator/artifact-reviews">/api/v1/operator/artifact-reviews</a></p>
      <div class="grid">
        <form id="create-artifact-review" class="card stack">
          <h3>Create Review</h3>
          <label>
            Artifact SHA-256 digest
            <input name="artifact_digest" autocomplete="off" minlength="64" maxlength="64" required>
          </label>
          <label>
            Reason
            <textarea name="reason" maxlength="500" required>
Review exported offline artifact digest</textarea>
          </label>
          <label>
            Operator label
            <input name="operator_label" autocomplete="off" maxlength="120" required
              value="local-operator">
          </label>
          <label>
            Operator bearer token
            <input name="operator_token" type="password" autocomplete="off" required>
          </label>
          <button type="submit">Create artifact review</button>
        </form>
        <form id="decide-artifact-review" class="card stack">
          <h3>Record Decision</h3>
          <label>
            Review ID
            <input name="review_id" autocomplete="off" required>
          </label>
          <label>
            Decision
            <select name="decision" required>
              <option value="approved">Approve</option>
              <option value="rejected">Reject</option>
            </select>
          </label>
          <label>
            Reason
            <textarea name="reason" maxlength="500" required>
Digest matches exported artifact</textarea>
          </label>
          <label>
            Reviewer label
            <input name="reviewer_label" autocomplete="off" maxlength="120" required
              value="local-reviewer">
          </label>
          <label>
            Operator bearer token
            <input name="operator_token" type="password" autocomplete="off" required>
          </label>
          <button type="submit">Record artifact decision</button>
        </form>
      </div>
      <p id="artifact-review-action-status" class="notice">No artifact review action submitted.</p>
      <h3>Review List And Status</h3>
      <ul id="artifact-review-list"></ul>
      <pre id="artifact-reviews">Loading artifact reviews...</pre>
    </section>
    <section>
      <h2>Complete Readiness Evidence</h2>
      <p>
        Pre-testnet readiness requires successful local run evidence for
        <code>offline_import</code>, <code>offline_backtest</code>, and
        <code>paper_operation</code>, plus the six explicit pre-testnet approval scopes.
        Evidence capture is token-protected, local-only, audit-only, and never performs
        exchange behavior.
      </p>
      <p>
        Protected endpoint: <code>POST /api/v1/operator/runs/evidence</code> with
        <code>workflow_type</code>, <code>reason</code>, <code>operator_label</code>, and
        <code>source</code>.
      </p>
      <p>
        Required approval scopes: <code>ci_quality_evidence_reviewed</code>,
        <code>operator_auth_posture_reviewed</code>, <code>pause_rollback_plan_reviewed</code>,
        <code>run_audit_trail_reviewed</code>,
        <code>paper_backtest_import_readiness_reviewed</code>, and
        <code>explicit_human_pre_testnet_approval_recorded</code>.
      </p>
    </section>
    <section>
      <h2>Still Excluded</h2>
      <p>
        No authenticated Binance endpoints, exchange info expansion, live trading, testnet runtime
        trading loop, order placement, leverage, margin, futures, withdrawals, or strategy
        execution loop are available beyond the protected read-only <code>ping</code>,
        <code>server_time</code>, and bounded <code>exchange_info</code> proofs. No Binance calls
        go beyond those three protected read-only proofs, Phase 29 adds no authenticated request
        path, Phase 30 adds no authenticated fetch, raw account payload exposure, or signing
        path, Phase 31 adds no real signing, auth-header construction, or authenticated
        transport implementation, Phase 32 adds only local fixture examples plus non-executable
        failure-policy metadata, and Phase 33 adds only a final report-only authenticated runtime
        design gate with kill-switch and approval metadata.
      </p>
    </section>
  </main>
  <script>
    async function loadJson(target, url) {
      const element = document.getElementById(target);
      try {
        const response = await fetch(url);
        const payload = await response.json();
        element.textContent = JSON.stringify(payload, null, 2);
        return payload;
      } catch (error) {
        element.textContent = "Unable to load " + url;
        return null;
      }
    }

    function renderArtifactReviewList(payload) {
      const list = document.getElementById("artifact-review-list");
      list.textContent = "";
      const reviews = payload && Array.isArray(payload.reviews) ? payload.reviews : [];
      if (reviews.length === 0) {
        const empty = document.createElement("li");
        empty.textContent = "No artifact reviews recorded.";
        list.appendChild(empty);
        return;
      }
      for (const review of reviews) {
        const item = document.createElement("li");
        const decision = review.decision === null ? "no decision" : review.decision;
        item.textContent = review.review_id + " | " + review.status + " | " + decision +
          " | digest " + review.artifact_digest;
        list.appendChild(item);
      }
    }

    async function refreshArtifactReviews() {
      const payload = await loadJson("artifact-reviews", "/api/v1/operator/artifact-reviews");
      renderArtifactReviewList(payload);
    }

    function setChecklistActionStatus(message) {
      const element = document.getElementById(
        "authenticated-transport-runtime-approval-action-status"
      );
      element.textContent = message;
    }

    function renderAuthenticatedTransportRuntimeWorkflow(payload) {
      const summary = document.getElementById("authenticated-transport-runtime-summary");
      const list = document.getElementById("authenticated-transport-runtime-checklist");
      const scopeSelect = document.querySelector(
        '#create-authenticated-transport-runtime-approval select[name="scope"]'
      );
      list.textContent = "";
      scopeSelect.textContent = "";
      if (!payload || !payload.approval_workflow) {
        summary.textContent = "Authenticated transport runtime approval workflow unavailable.";
        return;
      }
      const workflow = payload.approval_workflow;
      summary.textContent = workflow.active_scope_count + " / " + workflow.total_scope_count +
        " required approvals are active. Missing: " + workflow.missing_scope_count + ". " +
        workflow.report_only_runtime_effect;
      for (const step of workflow.steps) {
        const item = document.createElement("li");
        item.textContent = step.status.toUpperCase() + " | " + step.key + " | Why: " +
          step.why_it_matters + " | Evidence: " + step.evidence_expected;
        list.appendChild(item);

        const option = document.createElement("option");
        option.value = step.key;
        option.textContent = step.key + " (" + step.status + ")";
        if (step.status === "pending") {
          option.selected = scopeSelect.options.length === 0;
        }
        scopeSelect.appendChild(option);
      }
    }

    function renderAuthenticatedTransportRuntimeApprovalRecords(payload) {
      const list = document.getElementById("authenticated-transport-runtime-approval-records");
      list.textContent = "";
      const records = payload && Array.isArray(payload.approvals) ? payload.approvals : [];
      const filtered = records.filter((approval) =>
        approval.approval_type === "authenticated_transport_runtime_gate_approval"
      );
      if (filtered.length === 0) {
        const empty = document.createElement("li");
        empty.textContent = "No authenticated transport runtime gate approval records.";
        list.appendChild(empty);
        return;
      }
      for (const approval of filtered) {
        const item = document.createElement("li");
        item.textContent = approval.approval_id + " | " + approval.status + " | " +
          approval.scope + " | operator " + approval.operator_label;
        list.appendChild(item);
      }
    }

    async function refreshApprovals() {
      const payload = await loadJson("approvals", "/api/v1/operator/approvals");
      renderAuthenticatedTransportRuntimeApprovalRecords(payload);
      return payload;
    }

    async function refreshAuthenticatedTransportRuntimeWorkflow() {
      const payload = await loadJson(
        "authenticated-transport-runtime-gate",
        "/api/v1/operator/authenticated-transport-runtime-gate"
      );
      renderAuthenticatedTransportRuntimeWorkflow(payload);
      return payload;
    }

    async function postJsonWithOperatorToken(url, token, payload) {
      const response = await fetch(url, {
        method: "POST",
        headers: {
          "Authorization": "Bearer " + token,
          "Content-Type": "application/json"
        },
        body: JSON.stringify(payload)
      });
      const body = await response.json();
      if (!response.ok) {
        const detail = typeof body.detail === "string" ? body.detail : "Protected action failed";
        throw new Error(detail);
      }
      return body;
    }

    function formValue(form, name) {
      return new FormData(form).get(name).toString().trim();
    }

    function setActionStatus(message) {
      document.getElementById("artifact-review-action-status").textContent = message;
    }

    function stringifyPayload(payload) {
      return JSON.stringify(payload, null, 2);
    }

    function setManualOrderActionStatus(message) {
      document.getElementById("manual-order-action-status").textContent = message;
    }

    function manualOrderToken() {
      return document.getElementById("manual-operator-token").value.trim();
    }

    function manualOrderLookupParams(form) {
      const orderId = formValue(form, "orderId");
      const clientOrderId = formValue(form, "clientOrderId");
      if (!!orderId === !!clientOrderId) {
        throw new Error("Provide exactly one lookup key: orderId or clientOrderId.");
      }
      const params = new URLSearchParams();
      if (orderId) {
        params.set("orderId", orderId);
      }
      if (clientOrderId) {
        params.set("clientOrderId", clientOrderId);
      }
      return params;
    }

    async function requestProtectedJson(url, method, payload) {
      const token = manualOrderToken();
      if (!token) {
        throw new Error("Operator bearer token is required for protected manual testnet actions.");
      }
      const headers = { "Authorization": "Bearer " + token, "Accept": "application/json" };
      const init = { method: method, headers: headers };
      if (payload !== undefined) {
        headers["Content-Type"] = "application/json";
        init.body = JSON.stringify(payload);
      }
      const response = await fetch(url, init);
      const body = await response.json();
      if (!response.ok) {
        const detail = body && typeof body.detail === "object" && body.detail !== null
          ? body.detail.message || stringifyPayload(body.detail)
          : body.detail || "Protected action failed";
        throw new Error(String(detail));
      }
      return body;
    }

    function setManualLifecycleStateClass(state) {
      const element = document.getElementById("manual-order-lifecycle-state");
      element.className = "pill";
      if (state === "error") {
        element.classList.add("status-bad");
      } else if (state === "pending_preview" || state === "placed_open") {
        element.classList.add("status-good");
      } else if (state === "canceled") {
        element.classList.add("status-warn");
      }
    }

    function renderManualOrderLifecycle(payload) {
      const lifecycle = payload && payload.manual_order_lifecycle
        ? payload.manual_order_lifecycle
        : {};
      const state = lifecycle.state || "idle";
      document.getElementById("manual-order-lifecycle-state").textContent = state;
      setManualLifecycleStateClass(state);
      document.getElementById("manual-order-lifecycle-label").textContent =
        lifecycle.label || "Awaiting operator preview.";
      document.getElementById("manual-order-lifecycle-detail").textContent =
        lifecycle.detail || "No lifecycle detail yet.";
    }

    function renderManualProposalState(payload) {
      const pre = document.getElementById("manual-order-proposal-state");
      const confirmButton = document.getElementById("manual-order-confirm-proposal");
      if (!payload) {
        pre.textContent = "No proposal preview created in this tab.";
        confirmButton.disabled = true;
        return;
      }
      pre.textContent = stringifyPayload(payload);
      confirmButton.disabled = !(payload.proposal && payload.preview);
    }

    async function refreshManualOrderAudit() {
      return await loadJson(
        "manual-order-audit",
        "/api/v1/operator/manual-testnet-order/audit?limit=6"
      );
    }

    async function refreshManualOrderTelemetry() {
      try {
        const [visualizerResponse, statusResponse] = await Promise.all([
          fetch("/api/v1/operator/visualizer-state", {
            headers: { "Accept": "application/json" }
          }),
          fetch("/api/v1/operator/status", {
            headers: { "Accept": "application/json" }
          })
        ]);
        const payload = await visualizerResponse.json();
        const statusPayload = await statusResponse.json();
        if (!visualizerResponse.ok || !statusResponse.ok) {
          throw new Error("Unable to load lifecycle telemetry");
        }
        if (statusPayload.trading_mode) {
          currentTradingMode = statusPayload.trading_mode;
        }
        renderManualOrderLifecycle(payload);
        document.getElementById("strategy-signal-state").textContent = stringifyPayload(
          statusPayload.strategy_signal_runtime
            && statusPayload.strategy_signal_runtime.latest_evaluation
            ? statusPayload.strategy_signal_runtime.latest_evaluation
            : { state: "idle", detail: "No local strategy evaluation stored yet." }
        );
      } catch (error) {
        setManualOrderActionStatus(error.message);
      }
      await refreshManualOrderAudit();
    }

    let currentManualOrderProposal = null;
    let currentTradingMode = { "setup_timeframe": "1h", "context_timeframe": "4h" };

    document.getElementById("create-artifact-review").addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      try {
        const review = await postJsonWithOperatorToken(
          "/api/v1/operator/artifact-reviews",
          formValue(form, "operator_token"),
          {
            artifact_digest: formValue(form, "artifact_digest"),
            reason: formValue(form, "reason"),
            operator_label: formValue(form, "operator_label")
          }
        );
        setActionStatus("Created artifact review " + review.review_id + ".");
        await refreshArtifactReviews();
      } catch (error) {
        setActionStatus(error.message);
      }
    });

    document.getElementById("decide-artifact-review").addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      try {
        const reviewId = formValue(form, "review_id");
        const review = await postJsonWithOperatorToken(
          "/api/v1/operator/artifact-reviews/" + encodeURIComponent(reviewId) + "/decision",
          formValue(form, "operator_token"),
          {
            decision: formValue(form, "decision"),
            reason: formValue(form, "reason"),
            reviewer_label: formValue(form, "reviewer_label")
          }
        );
        setActionStatus("Recorded " + review.decision + " decision for " + review.review_id + ".");
        await refreshArtifactReviews();
      } catch (error) {
        setActionStatus(error.message);
      }
    });

    document.getElementById("create-authenticated-transport-runtime-approval").addEventListener(
      "submit",
      async (event) => {
        event.preventDefault();
        const form = event.currentTarget;
        try {
          const approval = await postJsonWithOperatorToken(
            "/api/v1/operator/approvals",
            formValue(form, "operator_token"),
            {
              approval_type: formValue(form, "approval_type"),
              scope: formValue(form, "scope"),
              reason: formValue(form, "reason"),
              operator_label: formValue(form, "operator_label")
            }
          );
          setChecklistActionStatus("Recorded approval " + approval.approval_id + ".");
          await refreshApprovals();
          await refreshAuthenticatedTransportRuntimeWorkflow();
        } catch (error) {
          setChecklistActionStatus(error.message);
        }
      }
    );

    document.getElementById("revoke-authenticated-transport-runtime-approval").addEventListener(
      "submit",
      async (event) => {
        event.preventDefault();
        const form = event.currentTarget;
        try {
          const approvalId = formValue(form, "approval_id");
          const approval = await postJsonWithOperatorToken(
            "/api/v1/operator/approvals/" + encodeURIComponent(approvalId) + "/revoke",
            formValue(form, "operator_token"),
            { reason: formValue(form, "reason") }
          );
          setChecklistActionStatus("Revoked approval " + approval.approval_id + ".");
          await refreshApprovals();
          await refreshAuthenticatedTransportRuntimeWorkflow();
        } catch (error) {
          setChecklistActionStatus(error.message);
        }
      }
    );

    document.getElementById("manual-clear-token").addEventListener("click", () => {
      document.getElementById("manual-operator-token").value = "";
      setManualOrderActionStatus("Cleared operator bearer token field.");
    });

    document.getElementById("manual-refresh-open-orders").addEventListener("click", async () => {
      try {
        const payload = await requestProtectedJson(
          "/api/v1/operator/manual-testnet-order/open-orders",
          "GET"
        );
        document.getElementById("manual-order-open-orders").textContent = stringifyPayload(payload);
        setManualOrderActionStatus("Loaded protected open manual testnet orders.");
      } catch (error) {
        setManualOrderActionStatus(error.message);
      } finally {
        await refreshManualOrderTelemetry();
      }
    });

    document.getElementById("manual-refresh-telemetry").addEventListener("click", async () => {
      await refreshManualOrderTelemetry();
      setManualOrderActionStatus("Refreshed read-only manual order lifecycle telemetry.");
    });

    document.getElementById("manual-order-proposal-preview").addEventListener(
      "submit",
      async (event) => {
        event.preventDefault();
        const form = event.currentTarget;
        try {
          setManualOrderActionStatus("Scanning and evaluating local strategy snapshot...");
          const fourHourTimeframe = currentTradingMode.context_timeframe === "4h"
            ? "4h"
            : currentTradingMode.setup_timeframe;
          const oneHourTimeframe = currentTradingMode.context_timeframe === "4h"
            ? currentTradingMode.setup_timeframe
            : currentTradingMode.context_timeframe;
          const payload = await requestProtectedJson(
            "/api/v1/operator/strategy/proposal-preview",
            "POST",
            {
              useStoredSnapshot: form.querySelector('[name="useStoredSnapshot"]').checked,
              marketSnapshot: form.querySelector('[name="useStoredSnapshot"]').checked ? null : {
                label: formValue(form, "label") || null,
                equity: "10000",
                currentOpenPositions: 0,
                limitState: {
                  dailyLossFraction: "0",
                  weeklyLossFraction: "0",
                  consecutiveLosses: 0,
                  barsSinceLastLoss: null
                },
                fourHour: {
                  timeframe: fourHourTimeframe,
                  currentIndex: 400,
                  close: formValue(form, "fourHourClose"),
                  high: formValue(form, "fourHourHigh"),
                  low: formValue(form, "fourHourLow"),
                  emaFast: formValue(form, "fourHourEmaFast"),
                  emaMid: formValue(form, "fourHourEmaMid"),
                  emaSlow: formValue(form, "fourHourEmaSlow"),
                  atr: formValue(form, "fourHourAtr"),
                  adx: formValue(form, "fourHourAdx"),
                  plusDi: formValue(form, "fourHourPlusDi"),
                  minusDi: formValue(form, "fourHourMinusDi"),
                  structure: formValue(form, "fourHourStructure"),
                  trend: formValue(form, "fourHourTrend"),
                  closed: true
                },
                oneHour: {
                  timeframe: oneHourTimeframe,
                  currentIndex: 100,
                  close: formValue(form, "oneHourClose"),
                  high: formValue(form, "oneHourHigh"),
                  low: formValue(form, "oneHourLow"),
                  emaFast: formValue(form, "oneHourEmaFast"),
                  emaMid: formValue(form, "oneHourEmaMid"),
                  emaSlow: formValue(form, "oneHourEmaSlow"),
                  atr: formValue(form, "oneHourAtr"),
                  adx: formValue(form, "oneHourAdx"),
                  plusDi: formValue(form, "oneHourPlusDi"),
                  minusDi: formValue(form, "oneHourMinusDi"),
                  structure: formValue(form, "oneHourStructure"),
                  trend: formValue(form, "oneHourTrend"),
                  momentum: formValue(form, "oneHourMomentum"),
                  previousMomentum: formValue(form, "oneHourPreviousMomentum"),
                  nearestSupport: formValue(form, "oneHourNearestSupport") || null,
                  nearestResistance: formValue(form, "oneHourNearestResistance") || null,
                  lastSwingLow: formValue(form, "oneHourLastSwingLow") || null,
                  breakOfStructure: true,
                  closed: true
                }
              }
            }
          );
          document.getElementById("strategy-signal-state").textContent = stringifyPayload(payload);
          currentManualOrderProposal = payload;
          renderManualProposalState(currentManualOrderProposal);
          if (payload.proposal && payload.proposal.proposal_id) {
            setManualOrderActionStatus(
              "Created proposal preview " + payload.proposal.proposal_id +
              ". Preview still requires explicit confirmation."
            );
          } else {
            setManualOrderActionStatus(
              "Signal evaluation completed without a placeable preview. Review the reasoning block."
            );
          }
        } catch (error) {
          setManualOrderActionStatus(error.message);
        } finally {
          await refreshManualOrderTelemetry();
        }
      }
    );

    document.getElementById("manual-order-confirm-proposal").addEventListener(
      "click",
      async () => {
        if (
          !currentManualOrderProposal ||
          !currentManualOrderProposal.proposal ||
          !currentManualOrderProposal.preview
        ) {
          setManualOrderActionStatus("Create a proposal preview in this tab before confirming it.");
          return;
        }
        const previewOrder = currentManualOrderProposal.preview.order;
        try {
          const payload = await requestProtectedJson(
            "/api/v1/operator/manual-testnet-order/proposal-confirm",
            "POST",
            {
              proposalId: currentManualOrderProposal.proposal.proposal_id,
              preview: {
                symbol: previewOrder.symbol,
                side: previewOrder.side,
                type: previewOrder.type,
                quantity: previewOrder.quantity,
                price: previewOrder.price,
                clientOrderId: previewOrder.client_order_id
              }
            }
          );
          document.getElementById("manual-order-status").textContent = stringifyPayload(payload);
          setManualOrderActionStatus(
            "Confirmed proposal and entered the existing protected place path."
          );
        } catch (error) {
          setManualOrderActionStatus(error.message);
        } finally {
          currentManualOrderProposal = null;
          renderManualProposalState(currentManualOrderProposal);
          await refreshManualOrderTelemetry();
        }
      }
    );

    document.getElementById("manual-order-lookup").addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      try {
        const params = manualOrderLookupParams(form);
        const payload = await requestProtectedJson(
          "/api/v1/operator/manual-testnet-order/order?" + params.toString(),
          "GET"
        );
        document.getElementById("manual-order-status").textContent = stringifyPayload(payload);
        setManualOrderActionStatus("Loaded protected manual order status.");
      } catch (error) {
        setManualOrderActionStatus(error.message);
      } finally {
        await refreshManualOrderTelemetry();
      }
    });

    document.getElementById("manual-order-cancel").addEventListener("click", async () => {
      const form = document.getElementById("manual-order-lookup");
      try {
        const params = manualOrderLookupParams(form);
        const payload = await requestProtectedJson(
          "/api/v1/operator/manual-testnet-order/order?" + params.toString(),
          "DELETE"
        );
        document.getElementById("manual-order-status").textContent = stringifyPayload(payload);
        setManualOrderActionStatus("Submitted protected cancel request for the selected order.");
      } catch (error) {
        setManualOrderActionStatus(error.message);
      } finally {
        await refreshManualOrderTelemetry();
      }
    });

    loadJson("runs", "/api/v1/operator/runs?limit=5");
    refreshApprovals();
    refreshArtifactReviews();
    renderManualProposalState(currentManualOrderProposal);
    loadJson("audit", "/api/v1/operator/audit?limit=10");
    loadJson("pause", "/api/v1/operator/pause");
    loadJson("rollback", "/api/v1/operator/rollback");
    loadJson("execution-plan", "/api/v1/operator/execution-plan/preview");
    loadJson("pre-testnet", "/api/v1/operator/pre-testnet");
    loadJson("testnet-readiness", "/api/v1/operator/testnet-readiness");
    loadJson("read-only-connectivity-gate", "/api/v1/operator/read-only-connectivity-gate");
    loadJson("authenticated-read-only-gate", "/api/v1/operator/authenticated-read-only-gate");
    loadJson("authenticated-read-only-shape", "/api/v1/operator/authenticated-read-only-shape");
    loadJson(
      "authenticated-read-only-fixtures",
      "/api/v1/operator/authenticated-read-only-fixtures"
    );
    loadJson(
      "authenticated-transport-boundary",
      "/api/v1/operator/authenticated-transport-boundary"
    );
    refreshAuthenticatedTransportRuntimeWorkflow();
    loadJson(
      "authenticated-runtime-preflight",
      "/api/v1/operator/authenticated-runtime-preflight"
    );
    loadJson("read-only-connectivity-audit", "/api/v1/operator/read-only-connectivity/audit");
    refreshManualOrderTelemetry();
  </script>
</body>
</html>"""


@router.get("/api/v1/paper/account")
async def get_paper_account(
    broker: Annotated[Broker, Depends(get_paper_broker)],
) -> dict[str, object]:
    return account_state_to_dict(await broker.get_balance())


def _resolve_strategy_signal_input(
    request: StrategyProposalPreviewRequestBody,
    *,
    settings: Settings,
    strategy_signal_repository: LocalStrategySignalRepository,
) -> tuple[StrategySignalEvaluationInput, str]:
    if settings.execution_mode != "testnet":
        raise StrategySignalPreviewError(
            "Local strategy signal preview requires EXECUTION_MODE=testnet",
            reason_code=StrategySignalAuditReasonCode.TESTNET_ONLY,
            status_code=403,
            audit_metadata={"snapshot_source": "operator_provided_snapshot"},
        )
    if request.market_snapshot is not None:
        return (
            _strategy_signal_input_from_body(request.market_snapshot),
            "operator_provided_snapshot",
        )
    if request.use_stored_snapshot:
        latest_evaluation = strategy_signal_repository.get_latest()
        if latest_evaluation is None:
            raise StrategySignalPreviewError(
                "No stored operator snapshot is available yet; provide marketSnapshot explicitly",
                reason_code=StrategySignalAuditReasonCode.STORED_SNAPSHOT_UNAVAILABLE,
                status_code=409,
                audit_metadata={"snapshot_source": "stored_operator_snapshot"},
            )
        is_stale, age_seconds = is_strategy_snapshot_stale(
            latest_evaluation,
            now=datetime.now(UTC),
        )
        if is_stale:
            raise StrategySignalPreviewError(
                "Stored operator snapshot is stale and cannot be reused",
                reason_code=StrategySignalAuditReasonCode.STORED_SNAPSHOT_STALE,
                status_code=409,
                audit_metadata={
                    "snapshot_source": "stored_operator_snapshot",
                    "stored_snapshot_age_seconds": age_seconds,
                    "stored_snapshot_ttl_seconds": int(
                        STRATEGY_SIGNAL_STORED_SNAPSHOT_TTL.total_seconds()
                    ),
                },
            )
        latest = latest_snapshot_input_from_repository(strategy_signal_repository)
        if latest is None:
            raise StrategySignalPreviewError(
                "No stored operator snapshot is available yet; provide marketSnapshot explicitly",
                reason_code=StrategySignalAuditReasonCode.STORED_SNAPSHOT_UNAVAILABLE,
                status_code=409,
                audit_metadata={"snapshot_source": "stored_operator_snapshot"},
            )
        return latest, "stored_operator_snapshot"
    raise ValueError(
        "Provide marketSnapshot or set useStoredSnapshot=true for a local strategy preview"
    )


def _strategy_signal_input_from_body(
    snapshot: StrategyMarketSnapshotBody,
) -> StrategySignalEvaluationInput:
    return StrategySignalEvaluationInput(
        four_hour=_timeframe_snapshot_from_body(snapshot.four_hour),
        one_hour=_timeframe_snapshot_from_body(snapshot.one_hour),
        equity=Decimal(snapshot.equity),
        current_open_positions=snapshot.current_open_positions,
        limit_state=LimitState(
            daily_loss_fraction=Decimal(snapshot.limit_state.daily_loss_fraction),
            weekly_loss_fraction=Decimal(snapshot.limit_state.weekly_loss_fraction),
            consecutive_losses=snapshot.limit_state.consecutive_losses,
            bars_since_last_loss=snapshot.limit_state.bars_since_last_loss,
        ),
        snapshot_label=snapshot.label,
    )


def _timeframe_snapshot_from_body(snapshot: StrategyTimeframeSnapshotBody) -> TimeframeSnapshot:
    return TimeframeSnapshot(
        timeframe=snapshot.timeframe,
        current_index=snapshot.current_index,
        close=Decimal(snapshot.close),
        high=Decimal(snapshot.high),
        low=Decimal(snapshot.low),
        ema_fast=Decimal(snapshot.ema_fast),
        ema_mid=Decimal(snapshot.ema_mid),
        ema_slow=Decimal(snapshot.ema_slow),
        atr=Decimal(snapshot.atr),
        adx=Decimal(snapshot.adx),
        plus_di=Decimal(snapshot.plus_di),
        minus_di=Decimal(snapshot.minus_di),
        structure=StructureClassification(snapshot.structure),
        trend=TrendClassification(snapshot.trend),
        break_of_structure=snapshot.break_of_structure,
        change_of_character=snapshot.change_of_character,
        squeeze_active=snapshot.squeeze_active,
        squeeze_released=snapshot.squeeze_released,
        momentum=Decimal(snapshot.momentum),
        previous_momentum=Decimal(snapshot.previous_momentum),
        nearest_support=(
            None if snapshot.nearest_support is None else Decimal(snapshot.nearest_support)
        ),
        nearest_resistance=(
            None if snapshot.nearest_resistance is None else Decimal(snapshot.nearest_resistance)
        ),
        last_swing_low=(
            None if snapshot.last_swing_low is None else Decimal(snapshot.last_swing_low)
        ),
        last_swing_high=(
            None if snapshot.last_swing_high is None else Decimal(snapshot.last_swing_high)
        ),
        wyckoff=snapshot.wyckoff,
        closed=snapshot.closed,
    )


def _gate_to_dict(report: OperationGateReport) -> dict[str, object]:
    return {
        "operation": report.operation,
        "status": report.status.value,
        "allowed": report.allowed,
        "reasons": list(report.reasons),
    }


def _run_record_to_safe_dict(record: RunRecord) -> dict[str, object]:
    return {
        "run_id": record.run_id,
        "workflow_type": record.workflow_type.value,
        "status": record.status.value,
        "config_fingerprint": record.config_fingerprint,
        "input_fingerprint": record.input_fingerprint,
        "provenance": _sanitize_public_value(record.provenance),
        "started_at": record.started_at.isoformat(),
        "ended_at": record.ended_at.isoformat() if record.ended_at else None,
        "outcome": record.outcome.value if record.outcome else None,
        "summary": _sanitize_public_value(record.summary),
        "error": _sanitize_public_value(record.error),
    }


def _create_local_evidence_record(
    request: CreateRunEvidenceRequest,
    *,
    settings: Settings,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
) -> RunRecord:
    gate = _evaluate_evidence_gate(request.workflow_type, settings, pause)
    if not gate.allowed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="; ".join(gate.reasons),
        )

    reason = str(_sanitize_public_value(request.reason))
    operator_label = str(_sanitize_public_value(request.operator_label))
    source = str(_sanitize_public_value(request.source))
    workflow = request.workflow_type.value
    config_payload = {
        "evidence_kind": "phase15_local_marker",
        "workflow_type": workflow,
        "gate_operation": gate.operation,
        "gate_status": gate.status.value,
        "runtime_exchange_enabled": False,
    }
    input_payload = {
        "source": source,
        "operator_label": operator_label,
        "reason": reason,
    }
    started = runs.start_run(
        workflow_type=request.workflow_type,
        config_payload=config_payload,
        input_payload=input_payload,
        provenance={
            "capture": "phase15_local_evidence_marker",
            "source": source,
            "operator_label": operator_label,
        },
    )
    return runs.complete_run(
        started.run_id,
        summary={
            "evidence_kind": "phase15_local_marker",
            "workflow_type": workflow,
            "reason": reason,
            "source": source,
            "operator_label": operator_label,
            "gate_allowed": True,
            "exchange_runtime_enabled": False,
        },
    )


def _planner_query_params(
    *,
    operation: str,
    timestamp: str,
    symbol: str | None,
    side: str | None,
    order_type: str | None,
    quantity: str | None,
    recv_window: str | None,
    order_id: str | None,
    orig_client_order_id: str | None,
) -> dict[str, object]:
    params: dict[str, object] = {"timestamp": timestamp}
    if recv_window is not None:
        params["recvWindow"] = recv_window
    if operation != "fetch_account" and symbol is not None:
        params["symbol"] = symbol
    if operation == "place_order":
        if side is not None:
            params["side"] = side
        if order_type is not None:
            params["type"] = order_type
        if quantity is not None:
            params["quantity"] = quantity
    if order_id is not None:
        params["orderId"] = order_id
    if orig_client_order_id is not None:
        params["origClientOrderId"] = orig_client_order_id
    return params


def _evaluate_evidence_gate(
    workflow_type: WorkflowType,
    settings: Settings,
    pause: LocalOperationalPauseRepository,
) -> OperationGateReport:
    if workflow_type is WorkflowType.OFFLINE_IMPORT:
        return evaluate_offline_import_gate(
            Settings(execution_mode="backtest"),
            input_path="phase15-local-evidence-marker.csv",
        )
    if workflow_type is WorkflowType.OFFLINE_BACKTEST:
        return evaluate_offline_backtest_gate(Settings(execution_mode="backtest"))
    return apply_operational_pause_gate(
        evaluate_paper_operation_gate(
            Settings(execution_mode="paper", paper_trading=settings.paper_trading.model_dump()),
            operation="evidence",
        ),
        paused=pause.get_state().paused,
    )


def _approval_to_safe_dict(approval: OperatorApproval) -> dict[str, object]:
    return cast("dict[str, object]", _sanitize_public_value(approval_to_dict(approval)))


def _artifact_review_to_safe_dict(review: ArtifactReview) -> dict[str, object]:
    return cast("dict[str, object]", _sanitize_public_value(artifact_review_to_dict(review)))


def _pause_state_to_safe_dict(state: OperationalPauseState) -> dict[str, object]:
    return cast("dict[str, object]", _sanitize_public_value(pause_state_to_dict(state)))


def _run_records_to_audit_entries(records: tuple[RunRecord, ...]) -> list[dict[str, object]]:
    return [
        {
            "entry_type": "run_record",
            "entry_id": record.run_id,
            "action": record.status.value,
            "created_at": record.started_at.isoformat(),
            "details": _run_record_to_safe_dict(record),
        }
        for record in records
    ]


def _approvals_to_audit_entries(records: tuple[OperatorApproval, ...]) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for approval in records:
        entries.append(
            {
                "entry_type": "operator_approval",
                "entry_id": approval.approval_id,
                "action": approval.status.value,
                "created_at": approval.created_at.isoformat(),
                "details": _approval_to_safe_dict(approval),
            }
        )
        if approval.revoked_at is not None:
            entries.append(
                {
                    "entry_type": "operator_approval",
                    "entry_id": approval.approval_id,
                    "action": "revoked",
                    "created_at": approval.revoked_at.isoformat(),
                    "details": _approval_to_safe_dict(approval),
                }
            )
    return entries


def _artifact_reviews_to_audit_entries(
    records: tuple[ArtifactReview, ...],
) -> list[dict[str, object]]:
    return [
        {
            "entry_type": "artifact_review",
            "entry_id": review.review_id,
            "action": review.decision.value if review.decision else review.status.value,
            "created_at": (review.reviewed_at or review.created_at).isoformat(),
            "details": _artifact_review_to_safe_dict(review),
        }
        for review in records
    ]


def _pause_events_to_audit_entries(state: OperationalPauseState) -> list[dict[str, object]]:
    return [
        {
            "entry_type": "operational_pause",
            "entry_id": event.event_id,
            "action": event.event_type.value,
            "created_at": event.created_at.isoformat(),
            "details": pause_event_to_dict(event),
        }
        for event in state.history
    ]


def _read_only_connectivity_audit_entries(
    records: tuple[ReadOnlyConnectivityAuditRecord, ...],
) -> list[dict[str, object]]:
    return [
        {
            "entry_type": "read_only_connectivity_audit",
            "entry_id": record.audit_id,
            "action": record.status.value,
            "created_at": record.completed_at.isoformat(),
            "details": cast(
                "dict[str, object]",
                _sanitize_public_value(audit_record_to_dict(record)),
            ),
        }
        for record in records
    ]


def _authenticated_read_only_audit_entries(
    records: tuple[AuthenticatedReadOnlyAuditRecord, ...],
) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for record in records:
        payload = authenticated_audit_record_to_dict(record)
        entries.append(
            {
                "entry_type": "authenticated_read_only_runtime_audit",
                "entry_id": payload["audit_id"],
                "action": payload["status"],
                "created_at": payload["completed_at"],
                "details": cast("dict[str, object]", _sanitize_public_value(payload)),
            }
        )
    return entries


def _manual_testnet_order_audit_entries(
    records: tuple[ManualTestnetOrderAuditRecord, ...],
) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for record in records:
        payload = manual_testnet_order_audit_record_to_dict(record)
        entries.append(
            {
                "entry_type": "manual_testnet_order_runtime_audit",
                "entry_id": payload["audit_id"],
                "action": payload["status"],
                "created_at": payload["completed_at"],
                "details": cast("dict[str, object]", _sanitize_public_value(payload)),
            }
        )
    return entries


def _strategy_signal_audit_entries(
    records: tuple[StrategySignalAuditRecord, ...],
) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for record in records:
        payload = strategy_signal_audit_record_to_dict(record)
        entries.append(
            {
                "entry_type": "strategy_signal_runtime_audit",
                "entry_id": payload["audit_id"],
                "action": payload["reason_code"],
                "created_at": payload["created_at"],
                "details": cast("dict[str, object]", _sanitize_public_value(payload)),
            }
        )
    return entries


def _market_data_audit_entries(
    records: tuple[MarketDataAuditRecord, ...],
) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for record in records:
        payload = market_data_audit_record_to_dict(record)
        entries.append(
            {
                "entry_type": "market_data_runtime_audit",
                "entry_id": payload["audit_id"],
                "action": payload["status"],
                "created_at": payload["completed_at"],
                "details": cast("dict[str, object]", _sanitize_public_value(payload)),
            }
        )
    return entries


def _snapshot_builder_audit_entries(
    records: tuple[SnapshotBuilderAuditRecord, ...],
) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for record in records:
        payload = snapshot_builder_audit_record_to_dict(record)
        entries.append(
            {
                "entry_type": "snapshot_builder_audit",
                "entry_id": payload["audit_id"],
                "action": payload["status"],
                "created_at": payload["created_at"],
                "details": cast("dict[str, object]", _sanitize_public_value(payload)),
            }
        )
    return entries


def _autopilot_runtime_audit_entries(
    records: tuple[AutopilotAuditRecord, ...],
) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for record in records:
        payload = autopilot_audit_record_to_dict(record)
        entries.append(
            {
                "entry_type": "autopilot_runtime_audit",
                "entry_id": payload["audit_id"],
                "action": payload["status"],
                "created_at": payload["completed_at"],
                "details": cast("dict[str, object]", _sanitize_public_value(payload)),
            }
        )
    return entries


def _sanitize_public_value(value: object) -> object:
    if isinstance(value, dict):
        sanitized: dict[str, object] = {}
        for key, item in value.items():
            safe_key = str(key)
            if _is_sensitive_key(safe_key):
                sanitized[safe_key] = "[redacted]"
            else:
                sanitized[safe_key] = _sanitize_public_value(item)
        return sanitized
    if isinstance(value, list | tuple):
        return [_sanitize_public_value(item) for item in value]
    if isinstance(value, str):
        without_credentials = _SENSITIVE_TEXT_PATTERN.sub("[redacted]", value)
        without_paths = _LOCAL_PATH_PATTERN.sub("<local_path>", without_credentials)
        if PureWindowsPath(without_paths).is_absolute() or (
            without_paths.startswith("/") and not _is_public_api_path(without_paths)
        ):
            return "<local_path>"
        return without_paths
    return value


def _is_public_api_path(value: str) -> bool:
    return value.startswith(("/api/", "/health", "/ready", "/operator", "/visualizer"))


def _is_sensitive_key(key: str) -> bool:
    normalized = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key).lower()
    if normalized in {"credential_values_used"}:
        return False
    parts = set(re.split(r"[^a-z0-9]+", normalized))
    if parts & {"authorization", "bearer", "credential", "password", "secret", "token"}:
        return True
    if "api_key" in normalized or "apikey" in normalized:
        return True
    return False


_SENSITIVE_TEXT_PATTERN = re.compile(
    r"(?i)\b(?:authorization\s*[:=]\s*(?:bearer\s+)?|bearer\s+)[^\s,;}]+"
    r"|['\"]?\b(?:api[_-]?key|authorization|bearer|credential|key|password|secret|token)"
    r"['\"]?\s*[:=]\s*['\"]?[^\s,;}]+['\"]?"
)
_LOCAL_PATH_PATTERN = re.compile(
    r"[A-Za-z]:\\[^\s,;]+"
    r"|(?<![:\w])/(?:Users|home|tmp|var|private|etc|opt|mnt|media|Volumes|workspace|root)"
    r"/[^\s,;:'\")\]}]+"
)


@router.get("/api/v1/paper/orders")
async def get_paper_orders(
    broker: Annotated[Broker, Depends(get_paper_broker)],
) -> list[dict[str, object]]:
    account = await broker.get_balance()
    return [order_to_dict(order) for order in account.orders]


@router.post("/api/v1/paper/reset")
async def reset_paper_account(
    _operator_auth: Annotated[None, Depends(require_operator_auth)],
    settings: Annotated[Settings, Depends(get_settings)],
    broker: Annotated[Broker, Depends(get_paper_broker)],
) -> dict[str, object]:
    if not isinstance(broker, PaperBroker):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported paper broker",
        )
    state = await broker.reset()
    if state.quote_balance != settings.paper_trading.initial_balance:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Reset failed",
        )
    return account_state_to_dict(state)
