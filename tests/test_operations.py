from __future__ import annotations

import inspect
import json
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from conftest import BASELINE_CONTEXT_TIMEFRAME, BASELINE_SETUP_TIMEFRAME

from trade_bot.core.config import Settings
from trade_bot.exchange import validate_binance_spot_testnet_contract
from trade_bot.operations.allowlist import (
    AllowlistEntry,
    AllowlistStatus,
    LocalManualTestnetOrderAllowlistRepository,
)
from trade_bot.operations.approvals import ApprovalStatus, LocalApprovalRepository
from trade_bot.operations.artifact_reviews import (
    ArtifactReviewDecision,
    ArtifactReviewStatus,
    LocalArtifactReviewRepository,
)
from trade_bot.operations.authenticated_account_shape import (
    ALLOWED_ACCOUNT_BALANCE_FIELDS,
    ALLOWED_ACCOUNT_SNAPSHOT_FIELDS,
    AUTHENTICATED_ACCOUNT_SHAPE_SCHEMA_VERSION,
    authenticated_account_shape_report_to_dict,
    describe_authenticated_account_shape,
)
from trade_bot.operations.authenticated_read_only_fixtures import (
    AUTHENTICATED_READ_ONLY_FIXTURE_SCHEMA_VERSION,
    RAW_ACCOUNT_BALANCE_FIXTURE_FIELDS,
    RAW_ACCOUNT_FIXTURE_FIELDS,
    authenticated_read_only_fixture_report_to_dict,
    describe_authenticated_read_only_fixtures,
)
from trade_bot.operations.authenticated_read_only_gate import (
    AUTHENTICATED_READ_ONLY_APPROVAL_TYPE,
    REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS,
    authenticated_read_only_gate_report_to_dict,
    evaluate_authenticated_read_only_gate,
)
from trade_bot.operations.authenticated_read_only_runtime import (
    AuthenticatedReadOnlyAttemptStatus,
    AuthenticatedReadOnlyAuditRecord,
    AuthenticatedReadOnlyRuntimeError,
    LocalAuthenticatedReadOnlyAuditRepository,
    authenticated_audit_record_to_dict,
    map_account_snapshot_response,
    run_authenticated_account_snapshot,
)
from trade_bot.operations.authenticated_runtime_preflight import (
    AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
    REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS,
    authenticated_runtime_preflight_report_to_dict,
    evaluate_authenticated_runtime_preflight,
)
from trade_bot.operations.authenticated_transport_boundary import (
    AUTHENTICATED_TRANSPORT_APPROVAL_TYPE,
    REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS,
    authenticated_transport_boundary_report_to_dict,
    evaluate_authenticated_transport_boundary,
)
from trade_bot.operations.authenticated_transport_runtime_gate import (
    AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
    REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS,
    authenticated_transport_runtime_gate_report_to_dict,
    evaluate_authenticated_transport_runtime_gate,
)
from trade_bot.operations.execution_planner import (
    dry_run_execution_plan_to_dict,
    plan_dry_run_execution,
)
from trade_bot.operations.gates import (
    OperationGateStatus,
    apply_operational_pause_gate,
    evaluate_offline_backtest_gate,
    evaluate_offline_import_gate,
    evaluate_paper_operation_gate,
)
from trade_bot.operations.manual_testnet_order_runtime import (
    CLIENT_ORDER_ID_PATTERN,
    MANUAL_TESTNET_ORDER_ALLOWED_OPERATIONS,
    MANUAL_TESTNET_SIGNAL_PREVIEW_MAX_NOTIONAL,
    LocalManualTestnetOrderAuditRepository,
    LocalManualTestnetOrderProposalRepository,
    ManualLimitBuyOrderRequest,
    ManualLimitBuyProposal,
    ManualLimitBuySignal,
    ManualTestnetOrderAttemptResult,
    ManualTestnetOrderAttemptStatus,
    ManualTestnetOrderAuditRecord,
    ManualTestnetOrderLookup,
    ManualTestnetOrderRuntimeError,
    cancel_manual_order,
    confirm_manual_limit_buy_signal_preview,
    fetch_manual_order_status,
    list_manual_open_orders,
    manual_testnet_order_audit_record_to_dict,
    place_manual_limit_buy_order,
    plan_manual_limit_buy_signal_preview,
    preview_manual_limit_buy_order,
    propose_manual_limit_buy_signal_preview,
)
from trade_bot.operations.pause import LocalOperationalPauseRepository
from trade_bot.operations.pre_testnet_readiness import (
    REQUIRED_PRE_TESTNET_APPROVALS,
    PreTestnetSectionStatus,
    evaluate_pre_testnet_readiness_package,
)
from trade_bot.operations.read_only_connectivity_gate import (
    READ_ONLY_CONNECTIVITY_APPROVAL_TYPE,
    REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS,
    evaluate_read_only_connectivity_gate,
    read_only_connectivity_gate_report_to_dict,
)
from trade_bot.operations.read_only_connectivity_runtime import (
    LocalReadOnlyConnectivityAuditRepository,
    ReadOnlyConnectivityAttemptStatus,
    ReadOnlyConnectivityAuditRecord,
    ReadOnlyConnectivityRuntimeError,
    audit_record_to_dict,
    run_read_only_connectivity_exchange_info,
    run_read_only_connectivity_ping,
    run_read_only_connectivity_server_time,
)
from trade_bot.operations.rollback import evaluate_rollback_readiness, rollback_report_to_dict
from trade_bot.operations.run_records import (
    LocalRunRecordRepository,
    RunOutcome,
    RunStatus,
    WorkflowType,
    fingerprint_payload,
)
from trade_bot.operations.signed_request_time import (
    SIGNED_REQUEST_SERVER_TIME_ENDPOINT_PATH,
    SignedRequestTimestamp,
    SignedRequestTimeSyncError,
    resolve_signed_request_timestamp,
)
from trade_bot.operations.strategy_signal_runtime import (
    LocalStrategySignalRepository,
    StrategySignalEvaluationInput,
    StrategySignalPreviewError,
    evaluate_strategy_signal_preview,
    latest_snapshot_input_from_repository,
)
from trade_bot.operations.testnet_readiness import (
    REQUIRED_HUMAN_APPROVALS,
    BrokerCapabilityStatus,
    ReadinessItemStatus,
    evaluate_testnet_readiness,
)
from trade_bot.strategy.models import (
    StructureClassification,
    TimeframeSnapshot,
    TrendClassification,
)


def test_offline_import_gate_allows_local_files_outside_testnet() -> None:
    report = evaluate_offline_import_gate(
        Settings(execution_mode="backtest"),
        input_path="data.csv",
    )

    assert report.allowed is True
    assert report.status is OperationGateStatus.ALLOWED


def test_offline_import_gate_blocks_testnet_and_external_paths() -> None:
    report = evaluate_offline_import_gate(
        Settings(execution_mode="testnet"), input_path="https://example.test/candles.csv"
    )

    assert report.allowed is False
    assert "testnet mode" in report.reasons[0]
    assert "local file" in report.reasons[1]


def test_offline_backtest_gate_requires_backtest_mode() -> None:
    allowed = evaluate_offline_backtest_gate(Settings(execution_mode="backtest"))
    blocked = evaluate_offline_backtest_gate(Settings(execution_mode="paper"))

    assert allowed.allowed is True
    assert blocked.allowed is False
    assert blocked.reasons == ("Offline backtests require EXECUTION_MODE=backtest",)


def test_paper_gate_requires_paper_mode_local_state_and_btc_usdt() -> None:
    allowed = evaluate_paper_operation_gate(Settings(execution_mode="paper"), operation="query")
    blocked = evaluate_paper_operation_gate(
        Settings(
            execution_mode="backtest",
            paper_trading={"base_asset": "ETH", "state_file": "https://example.test/state.json"},
        ),
        operation="reset",
    )

    assert allowed.allowed is True
    assert blocked.allowed is False
    assert blocked.reasons == (
        "Paper operations require EXECUTION_MODE=paper",
        "Paper operations are limited to BTC/USDT spot simulation",
        "Paper state must use a local file path",
    )


def test_operational_pause_blocks_existing_gate_report() -> None:
    report = evaluate_paper_operation_gate(Settings(execution_mode="paper"), operation="query")

    paused = apply_operational_pause_gate(report, paused=True)

    assert report.allowed is True
    assert paused.allowed is False
    assert paused.reasons == ("Operational pause is active",)


def test_operational_pause_repository_persists_lifecycle(tmp_path: Path) -> None:
    repository = LocalOperationalPauseRepository(tmp_path / "pause.json")
    paused = repository.pause(reason="Investigate local state", operator_label="operator-a")
    resumed = repository.resume(reason="Reviewed local state", operator_label="operator-a")
    reloaded = LocalOperationalPauseRepository(tmp_path / "pause.json").get_state()

    assert paused.paused is True
    assert paused.reason == "Investigate local state"
    assert resumed.paused is False
    assert len(reloaded.history) == 2
    assert [event.event_type.value for event in reloaded.history] == ["paused", "resumed"]


def test_rollback_readiness_is_report_only_and_manual(tmp_path: Path) -> None:
    repository = LocalOperationalPauseRepository(tmp_path / "pause.json")
    unpaused = rollback_report_to_dict(evaluate_rollback_readiness(repository.get_state()))
    paused = rollback_report_to_dict(
        evaluate_rollback_readiness(
            repository.pause(reason="Prepare rollback review", operator_label="operator-a")
        )
    )

    assert unpaused["report_only"] is True
    assert unpaused["automated_rollback_available"] is False
    assert unpaused["ready"] is False
    assert paused["ready"] is True
    assert "manual_procedure" in paused


def test_operation_modules_have_no_exchange_connectivity_or_credentials_path() -> None:
    import trade_bot.operations.approvals as approvals
    import trade_bot.operations.artifact_reviews as artifact_reviews
    import trade_bot.operations.authenticated_account_shape as authenticated_account_shape
    import trade_bot.operations.authenticated_read_only_fixtures as authenticated_read_only_fixtures
    import trade_bot.operations.authenticated_read_only_gate as authenticated_read_only_gate
    import trade_bot.operations.authenticated_runtime_preflight as authenticated_runtime_preflight
    import trade_bot.operations.authenticated_transport_boundary as authenticated_transport_boundary
    import trade_bot.operations.execution_planner as execution_planner
    import trade_bot.operations.gates as gates
    import trade_bot.operations.pause as pause
    import trade_bot.operations.pre_testnet_readiness as pre_testnet_readiness
    import trade_bot.operations.read_only_connectivity_gate as read_only_connectivity_gate
    import trade_bot.operations.read_only_connectivity_runtime as read_only_connectivity_runtime
    import trade_bot.operations.rollback as rollback
    import trade_bot.operations.run_records as run_records
    import trade_bot.operations.testnet_readiness as testnet_readiness
    from trade_bot.operations import authenticated_transport_runtime_gate

    source = "\n".join(
        inspect.getsource(module)
        for module in (
            approvals,
            authenticated_account_shape,
            authenticated_read_only_fixtures,
            artifact_reviews,
            authenticated_read_only_gate,
            authenticated_runtime_preflight,
            authenticated_transport_boundary,
            authenticated_transport_runtime_gate,
            execution_planner,
            gates,
            pause,
            pre_testnet_readiness,
            read_only_connectivity_gate,
            rollback,
            run_records,
            testnet_readiness,
        )
    ).lower()
    connectivity_source = inspect.getsource(read_only_connectivity_runtime).lower()

    assert "import httpx" not in source
    assert "requests." not in source
    assert "websockets" not in source
    assert "hmac" not in source
    assert "place_order(" not in source
    assert "websocket" not in connectivity_source
    assert "place_order(" not in connectivity_source
    assert "cancel_order(" not in connectivity_source
    assert "api_key" not in connectivity_source


def test_authenticated_read_only_gate_requires_separate_approvals() -> None:
    missing = evaluate_authenticated_read_only_gate(active_approval_scopes=frozenset())
    wrong_type_like_scopes = evaluate_authenticated_read_only_gate(
        active_approval_scopes=(
            REQUIRED_HUMAN_APPROVALS
            | REQUIRED_PRE_TESTNET_APPROVALS
            | REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS
        )
    )
    approved = evaluate_authenticated_read_only_gate(
        active_approval_scopes=REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS
    )

    assert missing.ready is False
    assert set(missing.missing_approval_scopes) == REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS
    assert wrong_type_like_scopes.ready is False
    assert wrong_type_like_scopes.active_approval_scopes == ()
    assert approved.ready is True
    assert approved.approval_type == AUTHENTICATED_READ_ONLY_APPROVAL_TYPE
    assert approved.authenticated_read_only_enabled is False
    assert approved.runtime_exchange_enabled is False
    assert approved.connectivity_enabled is False
    assert approved.credential_values_used is False
    assert approved.signing_used is False


def test_authenticated_read_only_gate_is_report_only_and_sanitized() -> None:
    report = evaluate_authenticated_read_only_gate(
        active_approval_scopes=REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS
    )
    payload = authenticated_read_only_gate_report_to_dict(report)
    payload_text = str(payload).lower()
    non_goals = {
        item["key"]: item["status"]
        for item in cast(list[dict[str, object]], payload["non_goals"])
    }

    assert payload["report_only"] is True
    assert cast(dict[str, object], payload["intended_first_endpoint"])["key"] == "account_snapshot"
    assert payload["authenticated_read_only_enabled"] is False
    assert payload["runtime_exchange_enabled"] is False
    assert payload["connectivity_enabled"] is False
    assert payload["credential_values_used"] is False
    assert payload["signing_used"] is False
    assert non_goals["place_order"] == "forbidden"
    assert non_goals["cancel_order"] == "forbidden"
    assert non_goals["runtime_trading_loop"] == "forbidden"
    assert "authorization" not in payload_text
    assert "api_key" not in payload_text
    assert "api_secret" not in payload_text
    assert "x-mbx-apikey" not in payload_text
    assert "c:\\users" not in payload_text


def test_authenticated_account_shape_is_bounded_and_report_only() -> None:
    report = describe_authenticated_account_shape()
    payload = authenticated_account_shape_report_to_dict(report)
    payload_text = str(payload).lower()
    sample_response = cast(dict[str, object], payload["sample_response"])
    metadata = cast(dict[str, object], sample_response["metadata"])
    audit_reference = cast(dict[str, object], metadata["audit_reference"])
    balances = cast(list[dict[str, object]], sample_response["balances"])

    assert payload["report_only"] is True
    assert payload["authenticated_read_only_enabled"] is False
    assert payload["runtime_exchange_enabled"] is False
    assert payload["connectivity_enabled"] is False
    assert payload["credential_values_used"] is False
    assert payload["signing_used"] is False
    assert payload["raw_payload_exposed"] is False
    assert (
        tuple(cast(list[str], payload["allowed_top_level_fields"]))
        == ALLOWED_ACCOUNT_SNAPSHOT_FIELDS
    )
    assert (
        tuple(cast(list[str], payload["allowed_balance_fields"]))
        == ALLOWED_ACCOUNT_BALANCE_FIELDS
    )
    assert set(sample_response) == set(ALLOWED_ACCOUNT_SNAPSHOT_FIELDS)
    assert all(set(balance) == set(ALLOWED_ACCOUNT_BALANCE_FIELDS) for balance in balances)
    assert "makerCommission" in cast(list[str], payload["excluded_raw_fields"])
    assert "updateTime" in cast(list[str], payload["excluded_raw_fields"])
    assert metadata["decimal_encoding"] == "fixed_point_string"
    assert metadata["zero_balance_assets_included"] is False
    assert audit_reference["transport_enabled"] is False
    assert "authorization" not in payload_text
    assert "api_key" not in payload_text
    assert "api_secret" not in payload_text
    assert "signature" not in payload_text
    assert "rawpayload" not in payload_text
    assert "c:\\users" not in payload_text


def test_authenticated_transport_boundary_requires_separate_approvals() -> None:
    missing = evaluate_authenticated_transport_boundary(active_approval_scopes=frozenset())
    wrong_type_like_scopes = evaluate_authenticated_transport_boundary(
        active_approval_scopes=(
            REQUIRED_HUMAN_APPROVALS
            | REQUIRED_PRE_TESTNET_APPROVALS
            | REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS
            | REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS
        )
    )
    approved = evaluate_authenticated_transport_boundary(
        active_approval_scopes=REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS
    )

    assert missing.ready is False
    assert set(missing.missing_approval_scopes) == REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS
    assert wrong_type_like_scopes.ready is False
    assert wrong_type_like_scopes.active_approval_scopes == ()
    assert approved.ready is True
    assert approved.approval_type == AUTHENTICATED_TRANSPORT_APPROVAL_TYPE
    assert approved.authenticated_connectivity_enabled is False
    assert approved.transport_implemented is False
    assert approved.signing_implemented is False
    assert approved.auth_headers_constructed is False
    assert approved.runtime_exchange_enabled is False
    assert approved.credential_values_used is False
    assert approved.settings_secrets_used is False


def test_authenticated_transport_boundary_is_report_only_and_sanitized() -> None:
    report = evaluate_authenticated_transport_boundary(
        active_approval_scopes=REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS
    )
    payload = authenticated_transport_boundary_report_to_dict(report)
    payload_text = str(payload).lower()
    non_goals = {
        item["key"]: item["decision"]
        for item in cast(list[dict[str, object]], payload["non_goals"])
    }
    error_classes = cast(list[dict[str, object]], payload["error_classes"])

    assert payload["report_only"] is True
    assert payload["authenticated_transport_boundary_ready"] is True
    assert payload["authenticated_connectivity_enabled"] is False
    assert payload["transport_implemented"] is False
    assert payload["signing_implemented"] is False
    assert payload["auth_headers_constructed"] is False
    assert payload["runtime_exchange_enabled"] is False
    assert payload["credential_values_used"] is False
    assert payload["settings_secrets_used"] is False
    assert non_goals["authenticated_connectivity"] == "forbidden"
    assert non_goals["real_signing_generation"] == "forbidden"
    assert non_goals["auth_header_construction"] == "forbidden"
    assert all(item["fail_closed"] is True for item in error_classes)
    assert {item["error_class"] for item in error_classes} == {
        "AuthenticatedTransportCredentialsMissingError",
        "AuthenticatedTransportSigningInputError",
        "AuthenticatedTransportTimingPolicyError",
        "AuthenticatedTransportScopeError",
    }
    assert "authorization" not in payload_text
    assert "x-mbx-apikey" not in payload_text
    assert "api_key" not in payload_text
    assert "api_secret" not in payload_text
    assert "signature" not in payload_text
    assert "c:\\users" not in payload_text


def test_authenticated_read_only_fixtures_are_bounded_and_non_executable() -> None:
    report = describe_authenticated_read_only_fixtures()
    payload = authenticated_read_only_fixture_report_to_dict(report)
    payload_text = str(payload).lower()
    request_fixture = cast(dict[str, object], payload["request_fixture"])
    request_scope = cast(dict[str, object], request_fixture["request_scope"])
    raw_response_fixture = cast(dict[str, object], payload["raw_response_fixture"])
    sanitized_response_fixture = cast(dict[str, object], payload["sanitized_response_fixture"])
    mapping_rules = cast(list[dict[str, object]], payload["mapping_rules"])
    failure_examples = cast(list[dict[str, object]], payload["failure_policy_examples"])
    excluded_sources = {
        item["source_path"]
        for item in mapping_rules
        if item["included_in_public_response"] is False
    }

    assert payload["fixture_version"] == AUTHENTICATED_READ_ONLY_FIXTURE_SCHEMA_VERSION
    assert payload["report_only"] is True
    assert payload["authenticated_read_only_enabled"] is False
    assert payload["connectivity_enabled"] is False
    assert payload["transport_implemented"] is False
    assert payload["signing_implemented"] is False
    assert payload["auth_headers_constructed"] is False
    assert payload["runtime_exchange_enabled"] is False
    assert payload["credential_values_used"] is False
    assert payload["settings_secrets_used"] is False
    assert tuple(cast(list[str], payload["raw_fixture_fields"])) == RAW_ACCOUNT_FIXTURE_FIELDS
    assert (
        tuple(cast(list[str], payload["raw_balance_fixture_fields"]))
        == RAW_ACCOUNT_BALANCE_FIXTURE_FIELDS
    )
    assert set(raw_response_fixture) == set(RAW_ACCOUNT_FIXTURE_FIELDS)
    assert (
        tuple(cast(list[str], payload["sanitized_top_level_fields"]))
        == ALLOWED_ACCOUNT_SNAPSHOT_FIELDS
    )
    assert (
        tuple(cast(list[str], payload["sanitized_balance_fields"]))
        == ALLOWED_ACCOUNT_BALANCE_FIELDS
    )
    assert set(sanitized_response_fixture) == set(ALLOWED_ACCOUNT_SNAPSHOT_FIELDS)
    assert request_fixture["http_method"] == "GET"
    assert request_fixture["endpoint_path"] == "/api/v3/account"
    assert request_scope["transport_enabled"] is False
    assert request_scope["signing_implemented"] is False
    assert request_scope["auth_headers_constructed"] is False
    assert request_scope["signature_attached"] is False
    assert excluded_sources == {"makerCommission", "accountAlias", "uid"}
    assert {item["key"] for item in failure_examples} == {
        "invalid_signature",
        "timestamp_drift",
        "recv_window_expired",
        "permission_denied",
        "rate_limited",
        "service_unavailable",
    }
    assert all(item["transport_invoked"] is False for item in failure_examples)
    assert all(item["runtime_handler_implemented"] is False for item in failure_examples)
    assert all(item["non_executable"] is True for item in failure_examples)
    assert "authorization:" not in payload_text
    assert "bearer " not in payload_text
    assert "x-mbx-apikey" not in payload_text
    assert '"signature":' not in payload_text
    assert "api_secret" not in payload_text
    assert "c:\\users" not in payload_text


def test_authenticated_transport_runtime_gate_requires_separate_approvals_and_prerequisites(
) -> None:
    missing = evaluate_authenticated_transport_runtime_gate(
        active_approval_scopes=frozenset(),
        authenticated_read_only_gate_ready=False,
        authenticated_transport_boundary_ready=False,
    )
    wrong_type_like_scopes = evaluate_authenticated_transport_runtime_gate(
        active_approval_scopes=(
            REQUIRED_HUMAN_APPROVALS
            | REQUIRED_PRE_TESTNET_APPROVALS
            | REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS
            | REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS
            | REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS
        ),
        authenticated_read_only_gate_ready=True,
        authenticated_transport_boundary_ready=True,
    )
    approved = evaluate_authenticated_transport_runtime_gate(
        active_approval_scopes=REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS,
        authenticated_read_only_gate_ready=True,
        authenticated_transport_boundary_ready=True,
    )

    assert missing.ready is False
    assert missing.design_ready is False
    assert (
        set(missing.missing_approval_scopes)
        == REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS
    )
    assert wrong_type_like_scopes.ready is False
    assert wrong_type_like_scopes.active_approval_scopes == ()
    assert approved.ready is True
    assert approved.design_ready is True
    assert approved.approval_type == AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE
    assert approved.runtime_enabled is False
    assert approved.authenticated_transport_enabled is False
    assert approved.authenticated_connectivity_enabled is False
    assert approved.transport_implemented is False
    assert approved.signing_implemented is False
    assert approved.auth_headers_constructed is False
    assert approved.runtime_exchange_enabled is False
    assert approved.credential_values_used is False
    assert approved.settings_secrets_used is False


def test_authenticated_transport_runtime_gate_is_report_only_and_sanitized() -> None:
    report = evaluate_authenticated_transport_runtime_gate(
        active_approval_scopes=REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS,
        authenticated_read_only_gate_ready=True,
        authenticated_transport_boundary_ready=True,
    )
    payload = authenticated_transport_runtime_gate_report_to_dict(report)
    payload_text = str(payload).lower()
    non_goals = {
        item["key"]: item["decision"]
        for item in cast(list[dict[str, object]], payload["non_goals"])
    }
    kill_switches = {
        item["key"]: item["decision"]
        for item in cast(list[dict[str, object]], payload["kill_switch_conditions"])
    }

    assert payload["report_only"] is True
    assert payload["design_ready"] is True
    assert payload["runtime_enabled"] is False
    assert payload["authenticated_transport_enabled"] is False
    assert payload["authenticated_connectivity_enabled"] is False
    assert payload["transport_implemented"] is False
    assert payload["signing_implemented"] is False
    assert payload["auth_headers_constructed"] is False
    assert payload["runtime_exchange_enabled"] is False
    assert payload["credential_values_used"] is False
    assert payload["settings_secrets_used"] is False
    assert payload["artifact_review_required"] is True
    assert non_goals["authenticated_transport_implementation"] == "forbidden"
    assert non_goals["real_signing_with_configured_secrets"] == "forbidden"
    assert non_goals["auth_headers_on_the_wire"] == "forbidden"
    assert kill_switches["timestamp_drift_or_time_sync_loss"] == "required"
    assert kill_switches["credential_custody_uncertainty"] == "required"
    assert kill_switches["audit_redaction_failure"] == "required"
    workflow = cast(dict[str, object], payload["approval_workflow"])
    steps = cast(list[dict[str, str]], workflow["steps"])
    assert workflow["approval_type"] == AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE
    assert workflow["create_endpoint"] == "/api/v1/operator/approvals"
    assert workflow["revoke_endpoint_template"] == "/api/v1/operator/approvals/{approval_id}/revoke"
    assert workflow["operator_console_path"] == "/operator"
    assert workflow["mutation_auth_required"] is True
    assert workflow["total_scope_count"] == len(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS)
    assert workflow["active_scope_count"] == len(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS)
    assert workflow["missing_scope_count"] == 0
    assert workflow["next_missing_scope"] is None
    assert "never enables authenticated transport" in str(workflow["report_only_runtime_effect"])
    assert "authenticated_transport_runtime_gate_approval" in str(workflow["separation_rule"])
    assert all(step["why_it_matters"] for step in steps)
    assert all(step["evidence_expected"] for step in steps)
    assert "authorization" not in payload_text
    assert "x-mbx-apikey" not in payload_text
    assert "api_key" not in payload_text
    assert "api_secret" not in payload_text
    assert '"signature":' not in payload_text
    assert "c:\\users" not in payload_text


def test_authenticated_runtime_preflight_requires_separate_approvals_and_prior_reviews() -> None:
    missing = evaluate_authenticated_runtime_preflight(
        binance_base_url="https://testnet.binance.vision",
        active_approval_scopes=frozenset(),
        approved_artifact_review_present=False,
        authenticated_transport_runtime_gate_ready=False,
        authenticated_transport_runtime_gate_approved=False,
        authenticated_transport_boundary_ready=False,
        authenticated_account_shape_approved=False,
    )
    wrong_type_like_scopes = evaluate_authenticated_runtime_preflight(
        binance_base_url="https://testnet.binance.vision",
        active_approval_scopes=(
            REQUIRED_HUMAN_APPROVALS
            | REQUIRED_PRE_TESTNET_APPROVALS
            | REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS
            | REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS
            | REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS
            | REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS
        )
        - REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS,
        approved_artifact_review_present=True,
        authenticated_transport_runtime_gate_ready=True,
        authenticated_transport_runtime_gate_approved=True,
        authenticated_transport_boundary_ready=True,
        authenticated_account_shape_approved=True,
    )
    approved = evaluate_authenticated_runtime_preflight(
        binance_base_url="https://testnet.binance.vision",
        active_approval_scopes=REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS,
        approved_artifact_review_present=True,
        authenticated_transport_runtime_gate_ready=True,
        authenticated_transport_runtime_gate_approved=True,
        authenticated_transport_boundary_ready=True,
        authenticated_account_shape_approved=True,
    )

    assert missing.ready is False
    assert (
        set(missing.missing_approval_scopes)
        == REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS
    )
    assert wrong_type_like_scopes.ready is False
    assert wrong_type_like_scopes.active_approval_scopes == ()
    assert approved.ready is True
    assert approved.approval_type == AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE
    assert approved.authenticated_read_only_enabled is False
    assert approved.authenticated_connectivity_enabled is False
    assert approved.transport_implemented is False
    assert approved.signing_implemented is False
    assert approved.auth_headers_constructed is False
    assert approved.runtime_exchange_enabled is False
    assert approved.credential_values_used is False
    assert approved.settings_secrets_used is False


def test_authenticated_runtime_preflight_is_bounded_report_only_and_secret_free() -> None:
    report = evaluate_authenticated_runtime_preflight(
        binance_base_url="https://testnet.binance.vision",
        active_approval_scopes=REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS,
        approved_artifact_review_present=True,
        authenticated_transport_runtime_gate_ready=True,
        authenticated_transport_runtime_gate_approved=True,
        authenticated_transport_boundary_ready=True,
        authenticated_account_shape_approved=True,
    )
    payload = authenticated_runtime_preflight_report_to_dict(report)
    payload_text = str(payload).lower()
    checklist = cast(list[dict[str, str]], payload["checklist"])
    failure_examples = cast(list[dict[str, object]], payload["failure_examples"])
    operator_checkpoints = cast(list[dict[str, str]], payload["operator_checkpoints"])

    assert payload["report_only"] is True
    assert payload["ready"] is True
    assert payload["approved_artifact_review_present"] is True
    assert payload["authenticated_read_only_enabled"] is False
    assert payload["authenticated_connectivity_enabled"] is False
    assert payload["transport_implemented"] is False
    assert payload["signing_implemented"] is False
    assert payload["auth_headers_constructed"] is False
    assert payload["runtime_exchange_enabled"] is False
    assert payload["credential_values_used"] is False
    assert payload["settings_secrets_used"] is False
    assert [item["key"] for item in checklist] == [
        "gate_approvals_complete",
        "approved_artifact_review_present",
        "sanitized_account_shape_approved",
        "transport_boundary_approved",
        "runtime_gate_approved",
        "canonical_base_confirmed",
        "operator_auth_posture_reviewed",
        "timeout_rate_limit_audit_readiness_reviewed",
        "kill_switch_readiness_reviewed",
    ]
    assert all(item["status"] == "passed" for item in checklist)
    assert len(operator_checkpoints) == 3
    assert {item["key"] for item in failure_examples} == {
        "missing_material",
        "weak_placeholder_like_material",
        "malformed_material",
    }
    assert all(item["values_persisted"] is False for item in failure_examples)
    assert all(item["values_logged"] is False for item in failure_examples)
    assert all(item["transport_implemented"] is False for item in failure_examples)
    assert all(item["signing_implemented"] is False for item in failure_examples)
    assert all(item["auth_headers_constructed"] is False for item in failure_examples)
    assert "authorization:" not in payload_text
    assert "bearer " not in payload_text
    assert "x-mbx-apikey" not in payload_text
    assert '"signature":' not in payload_text
    assert "api_secret=" not in payload_text
    assert "c:\\users" not in payload_text


def test_read_only_connectivity_gate_requires_separate_approvals() -> None:
    missing = evaluate_read_only_connectivity_gate(active_approval_scopes=frozenset())
    wrong_type_like_scopes = evaluate_read_only_connectivity_gate(
        active_approval_scopes=REQUIRED_HUMAN_APPROVALS | REQUIRED_PRE_TESTNET_APPROVALS
    )
    approved = evaluate_read_only_connectivity_gate(
        active_approval_scopes=REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS
    )

    assert missing.ready is False
    assert missing.read_only_connectivity_gate_ready is False
    assert set(missing.missing_approval_scopes) == REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS
    assert wrong_type_like_scopes.ready is False
    assert wrong_type_like_scopes.active_approval_scopes == ()
    assert approved.ready is True
    assert approved.read_only_connectivity_gate_ready is True
    assert approved.approval_type == READ_ONLY_CONNECTIVITY_APPROVAL_TYPE
    assert approved.read_only_connectivity_enabled is False
    assert approved.runtime_exchange_enabled is False
    assert approved.network_calls_enabled is False
    assert approved.credential_values_used is False


def test_read_only_connectivity_gate_models_boundaries_and_sanitized_output() -> None:
    report = evaluate_read_only_connectivity_gate(
        active_approval_scopes=REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS
    )
    payload = read_only_connectivity_gate_report_to_dict(report)
    future_operations = cast(list[dict[str, object]], payload["future_read_only_operations"])
    forbidden_items = cast(list[dict[str, object]], payload["forbidden_operations"])
    blocked_capabilities = cast(list[str], payload["blocked_capabilities"])
    assert isinstance(future_operations, list)
    assert isinstance(forbidden_items, list)
    assert isinstance(blocked_capabilities, list)
    read_only_operations = {item["key"]: item["status"] for item in future_operations}
    forbidden_operations = {item["key"]: item["status"] for item in forbidden_items}
    payload_text = str(payload).lower()

    assert read_only_operations["ping"] == "allowed_design"
    assert read_only_operations["server_time"] == "allowed_design"
    assert read_only_operations["exchange_info"] == "allowed_design"
    assert read_only_operations["account_snapshot"] == "pending_design"
    assert forbidden_operations["place_order"] == "forbidden"
    assert forbidden_operations["cancel_order"] == "forbidden"
    assert "binance_http_or_websocket_connectivity" in blocked_capabilities
    assert "authorization" not in payload_text
    assert "api_key" not in payload_text
    assert "signature" not in payload_text
    assert "c:\\users" not in payload_text


def _seed_phase_26_repositories(
    tmp_path: Path,
) -> tuple[
    LocalApprovalRepository,
    LocalArtifactReviewRepository,
    LocalRunRecordRepository,
    LocalOperationalPauseRepository,
    LocalReadOnlyConnectivityAuditRepository,
]:
    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for scope in sorted(REQUIRED_PRE_TESTNET_APPROVALS):
        approvals.create_approval(
            approval_type="pre_testnet_readiness",
            scope=scope,
            reason="Approved for phase 26 test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_HUMAN_APPROVALS - {"testnet_artifact_reviewed"}):
        approvals.create_approval(
            approval_type="testnet_readiness",
            scope=scope,
            reason="Approved for phase 26 test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS):
        approvals.create_approval(
            approval_type=READ_ONLY_CONNECTIVITY_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 26 test",
            operator_label="operator-a",
        )

    artifact_reviews = LocalArtifactReviewRepository(tmp_path / "artifact_reviews.json")
    review = artifact_reviews.create_review(
        artifact_digest="f" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    artifact_reviews.record_decision(
        review.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )

    runs = LocalRunRecordRepository(tmp_path / "runs.json")
    for workflow_type in (
        WorkflowType.OFFLINE_IMPORT,
        WorkflowType.OFFLINE_BACKTEST,
        WorkflowType.PAPER_OPERATION,
    ):
        started = runs.start_run(
            workflow_type=workflow_type,
            config_payload={"mode": workflow_type.value},
            input_payload={"source": "phase-26-test"},
            provenance={"source": "phase-26-test"},
        )
        runs.complete_run(started.run_id, summary={"workflow": workflow_type.value})

    return (
        approvals,
        artifact_reviews,
        runs,
        LocalOperationalPauseRepository(tmp_path / "pause.json"),
        LocalReadOnlyConnectivityAuditRepository(tmp_path / "connectivity_audit.json"),
    )


async def test_read_only_connectivity_ping_fails_closed_until_explicit_runtime_enablement(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
    )

    with pytest.raises(ReadOnlyConnectivityRuntimeError) as exc_info:
        await run_read_only_connectivity_ping(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
        )

    assert exc_info.value.status_code == 403
    assert "runtime enablement is disabled" in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ReadOnlyConnectivityAttemptStatus.BLOCKED
    assert latest.read_only_runtime_enabled is False
    assert latest.runtime_exchange_enabled is False


async def test_read_only_connectivity_ping_timeout_is_audited_and_fails_closed(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 30.0,
        },
    )

    async def timeout_transport(url: str, timeout_seconds: float) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("GET", url))

    with pytest.raises(ReadOnlyConnectivityRuntimeError) as exc_info:
        await run_read_only_connectivity_ping(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            ping_transport=timeout_transport,
        )

    assert exc_info.value.status_code == 504
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ReadOnlyConnectivityAttemptStatus.TIMEOUT
    assert latest.timeout_seconds == 1.0
    assert latest.credential_values_used is False


async def test_read_only_connectivity_server_time_fails_closed_until_explicit_runtime_enablement(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
    )

    with pytest.raises(ReadOnlyConnectivityRuntimeError) as exc_info:
        await run_read_only_connectivity_server_time(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
        )

    assert exc_info.value.status_code == 403
    assert "runtime enablement is disabled" in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.operation == "server_time"
    assert latest.status is ReadOnlyConnectivityAttemptStatus.BLOCKED


async def test_read_only_connectivity_server_time_success_audits_metadata(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 30.0,
        },
    )

    async def success_transport(url: str, timeout_seconds: float) -> httpx.Response:
        assert url.endswith("/api/v3/time")
        assert timeout_seconds == 1.0
        return httpx.Response(200, json={"serverTime": 1760000000000})

    result = await run_read_only_connectivity_server_time(
        settings,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        server_time_transport=success_transport,
    )

    assert result.operation == "server_time"
    assert result.status is ReadOnlyConnectivityAttemptStatus.SUCCEEDED
    assert result.audit_record.response_metadata == {"server_time_epoch_ms": 1760000000000}
    latest = audits.latest_record()
    assert latest is not None
    assert latest.endpoint_path == "/api/v3/time"
    assert latest.response_metadata == {"server_time_epoch_ms": 1760000000000}


async def test_read_only_connectivity_server_time_network_error_is_audited_and_fails_closed(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def network_error_transport(url: str, timeout_seconds: float) -> httpx.Response:
        raise httpx.ConnectError("simulated network error", request=httpx.Request("GET", url))

    with pytest.raises(ReadOnlyConnectivityRuntimeError) as exc_info:
        await run_read_only_connectivity_server_time(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            server_time_transport=network_error_transport,
        )

    assert exc_info.value.status_code == 502
    latest = audits.latest_record()
    assert latest is not None
    assert latest.operation == "server_time"
    assert latest.status is ReadOnlyConnectivityAttemptStatus.NETWORK_ERROR


async def test_read_only_connectivity_server_time_http_error_is_audited_and_fails_closed(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def http_error_transport(url: str, timeout_seconds: float) -> httpx.Response:
        return httpx.Response(503, json={"code": -1000})

    with pytest.raises(ReadOnlyConnectivityRuntimeError) as exc_info:
        await run_read_only_connectivity_server_time(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            server_time_transport=http_error_transport,
        )

    assert exc_info.value.status_code == 502
    latest = audits.latest_record()
    assert latest is not None
    assert latest.operation == "server_time"
    assert latest.status is ReadOnlyConnectivityAttemptStatus.HTTP_ERROR


async def test_read_only_connectivity_exchange_info_fails_closed_until_explicit_runtime_enablement(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
    )

    with pytest.raises(ReadOnlyConnectivityRuntimeError) as exc_info:
        await run_read_only_connectivity_exchange_info(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
        )

    assert exc_info.value.status_code == 403
    assert "runtime enablement is disabled" in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.operation == "exchange_info"
    assert latest.status is ReadOnlyConnectivityAttemptStatus.BLOCKED


async def test_read_only_connectivity_exchange_info_success_audits_bounded_metadata(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 30.0,
        },
    )

    async def success_transport(url: str, timeout_seconds: float) -> httpx.Response:
        assert url == "https://testnet.binance.vision/api/v3/exchangeInfo?symbol=BTCUSDT"
        assert timeout_seconds == 1.0
        return httpx.Response(
            200,
            json={
                "timezone": "UTC",
                "serverTime": 1760000000000,
                "rateLimits": [{"rateLimitType": "REQUEST_WEIGHT", "limit": 6000}],
                "symbols": [
                    {
                        "symbol": "BTCUSDT",
                        "status": "TRADING",
                        "baseAsset": "BTC",
                        "quoteAsset": "USDT",
                        "baseAssetPrecision": 8,
                        "quoteAssetPrecision": 8,
                        "permissions": ["SPOT"],
                        "filters": [
                            {
                                "filterType": "PRICE_FILTER",
                                "minPrice": "0.01000000",
                                "maxPrice": "1000000.00000000",
                                "tickSize": "0.01000000",
                            },
                            {
                                "filterType": "LOT_SIZE",
                                "minQty": "0.00001000",
                                "maxQty": "9000.00000000",
                                "stepSize": "0.00001000",
                            },
                            {
                                "filterType": "MIN_NOTIONAL",
                                "minNotional": "5.00000000",
                                "applyToMarket": True,
                            },
                        ],
                    }
                ],
            },
        )

    result = await run_read_only_connectivity_exchange_info(
        settings,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        exchange_info_transport=success_transport,
    )

    assert result.operation == "exchange_info"
    assert result.status is ReadOnlyConnectivityAttemptStatus.SUCCEEDED
    assert result.audit_record.endpoint_path == "/api/v3/exchangeInfo?symbol=BTCUSDT"
    assert result.audit_record.response_metadata == {
        "symbol": "BTCUSDT",
        "status": "TRADING",
        "base_asset": "BTC",
        "quote_asset": "USDT",
        "base_asset_precision": 8,
        "quote_asset_precision": 8,
        "price_filter": {
            "min_price": "0.01000000",
            "max_price": "1000000.00000000",
            "tick_size": "0.01000000",
        },
        "lot_size_filter": {
            "min_qty": "0.00001000",
            "max_qty": "9000.00000000",
            "step_size": "0.00001000",
        },
        "min_notional_filter": {
            "min_notional": "5.00000000",
            "apply_to_market": True,
        },
    }


async def test_read_only_connectivity_exchange_info_network_error_is_audited_and_fails_closed(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def network_error_transport(url: str, timeout_seconds: float) -> httpx.Response:
        raise httpx.ConnectError("simulated network error", request=httpx.Request("GET", url))

    with pytest.raises(ReadOnlyConnectivityRuntimeError) as exc_info:
        await run_read_only_connectivity_exchange_info(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            exchange_info_transport=network_error_transport,
        )

    assert exc_info.value.status_code == 502
    latest = audits.latest_record()
    assert latest is not None
    assert latest.operation == "exchange_info"
    assert latest.status is ReadOnlyConnectivityAttemptStatus.NETWORK_ERROR


async def test_read_only_connectivity_exchange_info_http_error_is_audited_and_fails_closed(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def http_error_transport(url: str, timeout_seconds: float) -> httpx.Response:
        return httpx.Response(503, json={"code": -1000})

    with pytest.raises(ReadOnlyConnectivityRuntimeError) as exc_info:
        await run_read_only_connectivity_exchange_info(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            exchange_info_transport=http_error_transport,
        )

    assert exc_info.value.status_code == 502
    latest = audits.latest_record()
    assert latest is not None
    assert latest.operation == "exchange_info"
    assert latest.status is ReadOnlyConnectivityAttemptStatus.HTTP_ERROR


async def test_read_only_connectivity_exchange_info_rejects_broad_or_invalid_payloads(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def invalid_payload_transport(url: str, timeout_seconds: float) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "symbols": [
                    {"symbol": "BTCUSDT", "status": "TRADING", "baseAsset": "BTC"},
                    {"symbol": "ETHUSDT", "status": "TRADING", "baseAsset": "ETH"},
                ]
            },
        )

    with pytest.raises(ReadOnlyConnectivityRuntimeError) as exc_info:
        await run_read_only_connectivity_exchange_info(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            exchange_info_transport=invalid_payload_transport,
        )

    assert exc_info.value.status_code == 502
    assert "invalid bounded symbols payload" in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.operation == "exchange_info"
    assert latest.status is ReadOnlyConnectivityAttemptStatus.HTTP_ERROR


async def test_read_only_connectivity_ping_rate_limit_guard_blocks_second_attempt(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 300.0,
        },
    )
    calls: list[tuple[str, float]] = []

    async def success_transport(url: str, timeout_seconds: float) -> httpx.Response:
        calls.append((url, timeout_seconds))
        return httpx.Response(200, json={})

    first = await run_read_only_connectivity_ping(
        settings,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        ping_transport=success_transport,
    )

    assert first.reachable is True
    assert first.status is ReadOnlyConnectivityAttemptStatus.SUCCEEDED
    assert len(calls) == 1

    with pytest.raises(ReadOnlyConnectivityRuntimeError) as exc_info:
        await run_read_only_connectivity_ping(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            ping_transport=success_transport,
        )

    assert exc_info.value.status_code == 429
    assert len(calls) == 1
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ReadOnlyConnectivityAttemptStatus.RATE_LIMITED
    assert latest.minimum_interval_seconds == 300.0


def test_read_only_connectivity_audit_repository_degrades_gracefully_on_corrupt_json(
    tmp_path: Path,
) -> None:
    audit_path = tmp_path / "connectivity_audit.json"
    audit_path.write_text("{not-json", encoding="utf-8")

    repository = LocalReadOnlyConnectivityAuditRepository(audit_path)
    storage = repository.storage_status()

    assert repository.list_records() == ()
    assert storage is not None
    assert storage == {
        "storage_path_configured": True,
        "storage_path": str(audit_path),
        "degraded": True,
        "reason": cast(str, storage["reason"]),
        "recovery_required": True,
        "recovery_kind": "corrupt_store",
        "recovery_reason": cast(str, storage["recovery_reason"]),
        "quarantine_path": cast(str, storage["quarantine_path"]),
        "fallback_sink_path": None,
        "record_count": 0,
    }
    assert "audit store load failed" in cast(str, storage["reason"])
    assert "operator review required" in cast(str, storage["recovery_reason"])
    assert Path(cast(str, storage["quarantine_path"])).exists()
    assert audit_path.exists() is False


def test_read_only_connectivity_audit_repository_keeps_recovery_visible_after_quarantine(
    tmp_path: Path,
) -> None:
    audit_path = tmp_path / "connectivity_audit.json"
    audit_path.write_text("{not-json", encoding="utf-8")
    repository = LocalReadOnlyConnectivityAuditRepository(audit_path)

    record = repository.append(
        ReadOnlyConnectivityAuditRecord(
            audit_id="readonly-1",
            phase="phase_28_read_only_testnet_connectivity",
            record_kind="binance_spot_testnet_read_only_connectivity",
            operation="ping",
            endpoint_host="testnet.binance.vision",
            endpoint_path="/api/v3/ping",
            execution_mode="testnet",
            status=ReadOnlyConnectivityAttemptStatus.BLOCKED,
            reason="blocked for test",
            read_only_runtime_enabled=False,
            read_only_connectivity_gate_ready=False,
            pre_testnet_ready=False,
            runtime_testnet_ready=False,
            operational_pause_active=False,
            runtime_exchange_enabled=False,
            credential_values_used=False,
            timeout_seconds=2.0,
            minimum_interval_seconds=30.0,
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
            duration_ms=0,
        )
    )

    storage = repository.storage_status()

    assert record.operation == "ping"
    assert audit_path.exists() is True
    assert repository.latest_record() is not None
    assert storage is not None
    assert storage["degraded"] is True
    assert storage["recovery_required"] is True
    assert storage["recovery_kind"] == "corrupt_store"
    assert "operator review required" in cast(str, storage["recovery_reason"])
    assert Path(cast(str, storage["quarantine_path"])).read_text(encoding="utf-8") == "{not-json"
    assert '"operation": "ping"' in audit_path.read_text(encoding="utf-8")

    reloaded_repository = LocalReadOnlyConnectivityAuditRepository(audit_path)
    reloaded_storage = reloaded_repository.storage_status()

    assert reloaded_storage is not None
    assert reloaded_storage["degraded"] is True
    assert reloaded_storage["recovery_required"] is True
    assert reloaded_storage["recovery_kind"] == "corrupt_store"


def _seed_phase_36_repositories(
    tmp_path: Path,
) -> tuple[
    LocalApprovalRepository,
    LocalArtifactReviewRepository,
    LocalRunRecordRepository,
    LocalOperationalPauseRepository,
    LocalAuthenticatedReadOnlyAuditRepository,
]:
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_26_repositories(tmp_path)
    for scope in sorted(REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_READ_ONLY_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 36 test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_TRANSPORT_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 36 test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 36 test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 36 test",
            operator_label="operator-a",
        )
    review = artifact_reviews.create_review(
        artifact_digest="f" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    artifact_reviews.record_decision(
        review.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )
    return (
        approvals,
        artifact_reviews,
        runs,
        pause,
        LocalAuthenticatedReadOnlyAuditRepository(tmp_path / "authenticated_read_only_audit.jsonl"),
    )


def _seed_phase_39_repositories(
    tmp_path: Path,
) -> tuple[
    LocalApprovalRepository,
    LocalArtifactReviewRepository,
    LocalRunRecordRepository,
    LocalOperationalPauseRepository,
    LocalManualTestnetOrderAuditRepository,
]:
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_36_repositories(tmp_path)
    return (
        approvals,
        artifact_reviews,
        runs,
        pause,
        LocalManualTestnetOrderAuditRepository(tmp_path / "manual_testnet_order_audit.jsonl"),
    )


def test_manual_testnet_order_audit_repository_degrades_gracefully_on_corrupt_json(
    tmp_path: Path,
) -> None:
    audit_path = tmp_path / "manual_testnet_order_audit.jsonl"
    audit_path.write_text("{not-json", encoding="utf-8")

    repository = LocalManualTestnetOrderAuditRepository(audit_path)
    storage = repository.storage_status()

    assert repository.list_records() == ()
    assert storage is not None
    assert storage == {
        "storage_path_configured": True,
        "storage_path": str(audit_path),
        "degraded": True,
        "reason": cast(str, storage["reason"]),
        "recovery_required": True,
        "recovery_kind": "corrupt_store",
        "recovery_reason": cast(str, storage["recovery_reason"]),
        "quarantine_path": cast(str, storage["quarantine_path"]),
        "fallback_sink_path": None,
        "record_count": 0,
    }
    assert "audit store load failed" in cast(str, storage["reason"])
    assert "operator review required" in cast(str, storage["recovery_reason"])
    assert Path(cast(str, storage["quarantine_path"])).exists()
    assert audit_path.exists() is False


def test_manual_testnet_order_audit_repository_keeps_recovery_visible_after_quarantine(
    tmp_path: Path,
) -> None:
    audit_path = tmp_path / "manual_testnet_order_audit.jsonl"
    audit_path.write_text("{not-json", encoding="utf-8")
    repository = LocalManualTestnetOrderAuditRepository(audit_path)

    record = repository.append(
        ManualTestnetOrderAuditRecord(
            audit_id="manual-order-1",
            phase="phase_40_manual_testnet_order_lifecycle_mvp",
            record_kind="binance_spot_testnet_manual_order_lifecycle",
            operation="manual_limit_buy_preview",
            endpoint_host="testnet.binance.vision",
            endpoint_path="/api/v3/order",
            execution_mode="testnet",
            status=ManualTestnetOrderAttemptStatus.BLOCKED,
            reason="blocked for test",
            manual_testnet_order_runtime_enabled=False,
            authenticated_read_only_gate_ready=False,
            authenticated_transport_boundary_ready=False,
            authenticated_transport_runtime_gate_ready=False,
            authenticated_runtime_preflight_ready=False,
            pre_testnet_ready=False,
            runtime_testnet_ready=False,
            operational_pause_active=False,
            runtime_exchange_enabled=False,
            credential_values_used=False,
            signing_used=False,
            timeout_seconds=1.0,
            minimum_interval_seconds=120.0,
            recv_window_ms=3000,
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
            duration_ms=0,
        )
    )

    storage = repository.storage_status()

    assert record.operation == "manual_limit_buy_preview"
    assert audit_path.exists() is True
    assert repository.latest_record() is not None
    assert storage is not None
    assert storage["degraded"] is True
    assert storage["recovery_required"] is True
    assert storage["recovery_kind"] == "corrupt_store"
    assert "operator review required" in cast(str, storage["recovery_reason"])
    assert Path(cast(str, storage["quarantine_path"])).read_text(encoding="utf-8") == "{not-json"
    assert '"operation": "manual_limit_buy_preview"' in audit_path.read_text(encoding="utf-8")

    reloaded_repository = LocalManualTestnetOrderAuditRepository(audit_path)
    reloaded_storage = reloaded_repository.storage_status()

    assert reloaded_storage is not None
    assert reloaded_storage["degraded"] is True
    assert reloaded_storage["recovery_required"] is True
    assert reloaded_storage["recovery_kind"] == "corrupt_store"


@pytest.mark.parametrize(
    "binance_base_url",
    [
        "https://testnet.binance.vision/api",
        "https://testnet.binance.vision?scope=expanded",
        "https://testnet.binance.vision#fragment",
    ],
)
async def test_read_only_connectivity_runtime_rejects_path_prefixed_or_expanded_base_urls(
    tmp_path: Path,
    binance_base_url: str,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={"enabled": True},
    )
    settings = settings.model_copy(update={"binance_base_url": binance_base_url})

    with pytest.raises(ReadOnlyConnectivityRuntimeError) as exc_info:
        await run_read_only_connectivity_ping(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
        )

    assert exc_info.value.status_code == 403
    assert exc_info.value.audit_record.status is ReadOnlyConnectivityAttemptStatus.BLOCKED
    assert "exact bounded Binance spot testnet base URL" in str(exc_info.value)


async def test_read_only_connectivity_runtime_uses_the_exact_bounded_testnet_base(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def transport(url: str, timeout_seconds: float) -> httpx.Response:
        assert url == "https://testnet.binance.vision/api/v3/ping"
        return httpx.Response(200, json={})

    result = await run_read_only_connectivity_ping(
        settings,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        ping_transport=transport,
    )

    assert result.status is ReadOnlyConnectivityAttemptStatus.SUCCEEDED


@pytest.mark.parametrize(
    ("scenario", "expected_status", "expected_http_status"),
    [
        ("blocked", ReadOnlyConnectivityAttemptStatus.BLOCKED, 403),
        ("timeout", ReadOnlyConnectivityAttemptStatus.TIMEOUT, 504),
        ("http_error", ReadOnlyConnectivityAttemptStatus.HTTP_ERROR, 502),
    ],
)
async def test_read_only_connectivity_ping_preserves_typed_failures_when_audit_persist_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    expected_status: ReadOnlyConnectivityAttemptStatus,
    expected_http_status: int,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={
            "enabled": scenario != "blocked",
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 30.0,
        },
    )

    def fail_persist() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(audits, "_persist", fail_persist)

    async def transport(url: str, timeout_seconds: float) -> httpx.Response:
        if scenario == "timeout":
            raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("GET", url))
        return httpx.Response(503, json={})

    with pytest.raises(ReadOnlyConnectivityRuntimeError) as exc_info:
        await run_read_only_connectivity_ping(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            ping_transport=transport,
        )

    assert exc_info.value.status_code == expected_http_status
    assert exc_info.value.audit_record.status is expected_status
    assert exc_info.value.audit_storage is not None
    assert exc_info.value.audit_storage["degraded"] is True
    assert "audit store persist failed" in cast(str, exc_info.value.audit_storage["reason"])
    latest_record = audits.latest_record()
    assert latest_record is not None
    assert latest_record.status is expected_status


async def test_read_only_connectivity_success_reports_degraded_audit_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 30.0,
        },
    )

    def fail_persist() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(audits, "_persist", fail_persist)

    async def success_transport(url: str, timeout_seconds: float) -> httpx.Response:
        return httpx.Response(200, json={})

    result = await run_read_only_connectivity_ping(
        settings,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        ping_transport=success_transport,
    )

    assert result.status is ReadOnlyConnectivityAttemptStatus.SUCCEEDED
    assert result.audit_storage is not None
    assert result.audit_storage["degraded"] is True
    assert "audit store persist failed" in cast(str, result.audit_storage["reason"])
    latest_record = audits.latest_record()
    assert latest_record is not None
    assert latest_record.status is ReadOnlyConnectivityAttemptStatus.SUCCEEDED


async def test_read_only_connectivity_persist_failure_writes_durable_fallback_and_marker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_26_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 30.0,
        },
    )

    def fail_persist() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(audits, "_persist", fail_persist)

    async def success_transport(url: str, timeout_seconds: float) -> httpx.Response:
        return httpx.Response(200, json={})

    result = await run_read_only_connectivity_ping(
        settings,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        ping_transport=success_transport,
    )

    storage = result.audit_storage
    assert storage is not None
    assert storage["degraded"] is True
    assert storage["recovery_required"] is True
    assert storage["recovery_kind"] == "persist_failure"
    assert "audit store persist failed" in cast(str, storage["reason"])
    assert "record captured in fallback sink" in cast(str, storage["recovery_reason"])
    fallback_sink_path = Path(cast(str, storage["fallback_sink_path"]))
    assert fallback_sink_path.exists() is True
    assert '"audit_id": "' in fallback_sink_path.read_text(encoding="utf-8")

    reloaded_repository = LocalReadOnlyConnectivityAuditRepository(
        tmp_path / "connectivity_audit.json"
    )
    reloaded_storage = reloaded_repository.storage_status()
    reloaded_latest = reloaded_repository.latest_record()

    assert reloaded_storage is not None
    assert reloaded_storage["degraded"] is True
    assert reloaded_storage["recovery_required"] is True
    assert reloaded_storage["recovery_kind"] == "persist_failure"
    assert reloaded_storage["fallback_sink_path"] == str(fallback_sink_path)
    assert reloaded_storage["record_count"] == 1
    assert reloaded_latest is not None
    assert reloaded_latest.audit_id == result.audit_record.audit_id
    assert reloaded_latest.status is ReadOnlyConnectivityAttemptStatus.SUCCEEDED


def test_read_only_connectivity_persist_failure_artifacts_clear_after_successful_recovery(
    tmp_path: Path,
) -> None:
    audit_path = tmp_path / "connectivity_audit.json"
    fallback_path = audit_path.with_name(f"{audit_path.name}.persist-failures.jsonl")
    marker_path = audit_path.with_name(f"{audit_path.name}.recovery.json")
    record = ReadOnlyConnectivityAuditRecord(
        audit_id="readonly-recovered-1",
        phase="phase_28_read_only_testnet_connectivity",
        record_kind="binance_spot_testnet_read_only_connectivity",
        operation="ping",
        endpoint_host="testnet.binance.vision",
        endpoint_path="/api/v3/ping",
        execution_mode="testnet",
        status=ReadOnlyConnectivityAttemptStatus.SUCCEEDED,
        reason="success",
        read_only_runtime_enabled=True,
        read_only_connectivity_gate_ready=True,
        pre_testnet_ready=True,
        runtime_testnet_ready=True,
        operational_pause_active=False,
        runtime_exchange_enabled=False,
        credential_values_used=False,
        timeout_seconds=1.0,
        minimum_interval_seconds=30.0,
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
        duration_ms=1,
    )
    fallback_path.write_text(
        json.dumps(audit_record_to_dict(record), sort_keys=True) + "\n",
        encoding="utf-8",
    )
    recovery_reason = (
        "audit store persist failed previously; "
        f"1 record(s) remain in fallback sink {fallback_path}; "
        "operator review required"
    )
    marker_path.write_text(
        json.dumps(
            {
                "recovery_required": True,
                "recovery_kind": "persist_failure",
                "recovery_reason": recovery_reason,
                "quarantine_path": None,
                "fallback_sink_path": str(fallback_path),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    repository = LocalReadOnlyConnectivityAuditRepository(audit_path)

    appended = repository.append(
        ReadOnlyConnectivityAuditRecord(
            audit_id="readonly-recovered-2",
            phase="phase_28_read_only_testnet_connectivity",
            record_kind="binance_spot_testnet_read_only_connectivity",
            operation="server_time",
            endpoint_host="testnet.binance.vision",
            endpoint_path="/api/v3/time",
            execution_mode="testnet",
            status=ReadOnlyConnectivityAttemptStatus.SUCCEEDED,
            reason="success",
            read_only_runtime_enabled=True,
            read_only_connectivity_gate_ready=True,
            pre_testnet_ready=True,
            runtime_testnet_ready=True,
            operational_pause_active=False,
            runtime_exchange_enabled=False,
            credential_values_used=False,
            timeout_seconds=1.0,
            minimum_interval_seconds=30.0,
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
            duration_ms=1,
        )
    )

    storage = repository.storage_status()
    persisted = LocalReadOnlyConnectivityAuditRepository(audit_path)

    assert appended.audit_id == "readonly-recovered-2"
    assert storage is not None
    assert storage["degraded"] is False
    assert storage["recovery_required"] is False
    assert storage["recovery_kind"] is None
    assert storage["fallback_sink_path"] is None
    assert marker_path.exists() is False
    assert fallback_path.exists() is False
    assert len(persisted.list_records()) == 2


def test_authenticated_read_only_audit_repository_degrades_gracefully_on_corrupt_json(
    tmp_path: Path,
) -> None:
    audit_path = tmp_path / "authenticated_read_only_audit.jsonl"
    audit_path.write_text("{not-json", encoding="utf-8")

    repository = LocalAuthenticatedReadOnlyAuditRepository(audit_path)
    storage = repository.storage_status()

    assert repository.list_records() == ()
    assert storage is not None
    assert storage == {
        "storage_path_configured": True,
        "storage_path": str(audit_path),
        "degraded": True,
        "reason": cast(str, storage["reason"]),
        "recovery_required": True,
        "recovery_kind": "corrupt_store",
        "recovery_reason": cast(str, storage["recovery_reason"]),
        "quarantine_path": cast(str, storage["quarantine_path"]),
        "fallback_sink_path": None,
        "record_count": 0,
    }
    assert "audit store load failed" in cast(str, storage["reason"])
    assert "operator review required" in cast(str, storage["recovery_reason"])
    assert Path(cast(str, storage["quarantine_path"])).exists()
    assert audit_path.exists() is False


def test_authenticated_read_only_audit_repository_keeps_recovery_visible_after_quarantine(
    tmp_path: Path,
) -> None:
    audit_path = tmp_path / "authenticated_read_only_audit.jsonl"
    audit_path.write_text("{not-json", encoding="utf-8")
    repository = LocalAuthenticatedReadOnlyAuditRepository(audit_path)

    record = repository.append(
        AuthenticatedReadOnlyAuditRecord(
            audit_id="auth-readonly-1",
            phase="phase_37_authenticated_account_snapshot_hardening",
            record_kind="binance_spot_testnet_authenticated_read_only",
            operation="account_snapshot",
            endpoint_host="testnet.binance.vision",
            endpoint_path="/api/v3/account",
            execution_mode="testnet",
            status=AuthenticatedReadOnlyAttemptStatus.BLOCKED,
            reason="blocked for test",
            authenticated_read_only_runtime_enabled=False,
            authenticated_read_only_gate_ready=False,
            authenticated_transport_boundary_ready=False,
            authenticated_transport_runtime_gate_ready=False,
            authenticated_runtime_preflight_ready=False,
            pre_testnet_ready=False,
            runtime_testnet_ready=False,
            operational_pause_active=False,
            runtime_exchange_enabled=False,
            credential_values_used=False,
            signing_used=False,
            timeout_seconds=1.0,
            minimum_interval_seconds=30.0,
            recv_window_ms=5000,
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
            duration_ms=0,
        )
    )

    storage = repository.storage_status()

    assert record.operation == "account_snapshot"
    assert audit_path.exists() is True
    assert repository.latest_record() is not None
    assert storage is not None
    assert storage["degraded"] is True
    assert storage["recovery_required"] is True
    assert storage["recovery_kind"] == "corrupt_store"
    assert "operator review required" in cast(str, storage["recovery_reason"])
    assert Path(cast(str, storage["quarantine_path"])).read_text(encoding="utf-8") == "{not-json"
    assert '"operation": "account_snapshot"' in audit_path.read_text(encoding="utf-8")

    reloaded_repository = LocalAuthenticatedReadOnlyAuditRepository(audit_path)
    reloaded_storage = reloaded_repository.storage_status()

    assert reloaded_storage is not None
    assert reloaded_storage["degraded"] is True
    assert reloaded_storage["recovery_required"] is True
    assert reloaded_storage["recovery_kind"] == "corrupt_store"


async def test_authenticated_account_snapshot_persist_failure_writes_durable_fallback_and_marker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_36_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        authenticated_read_only_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 30.0,
        },
    )

    def fail_persist(record: AuthenticatedReadOnlyAuditRecord) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(audits, "_persist", fail_persist)

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [{"asset": "BTC", "free": "0.10000000", "locked": "0.00000000"}],
                "updateTime": 1760000000000,
            },
        )

    result = await run_authenticated_account_snapshot(
        settings,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        transport=success_transport,
    )

    storage = result.audit_storage
    assert storage is not None
    assert storage["degraded"] is True
    assert storage["recovery_required"] is True
    assert storage["recovery_kind"] == "persist_failure"
    assert "audit store persist failed" in cast(str, storage["reason"])
    assert "record captured in fallback sink" in cast(str, storage["recovery_reason"])
    fallback_sink_path = Path(cast(str, storage["fallback_sink_path"]))
    assert fallback_sink_path.exists() is True
    assert '"audit_id": "' in fallback_sink_path.read_text(encoding="utf-8")

    reloaded_repository = LocalAuthenticatedReadOnlyAuditRepository(
        tmp_path / "authenticated_read_only_audit.jsonl"
    )
    reloaded_storage = reloaded_repository.storage_status()
    reloaded_latest = reloaded_repository.latest_record()

    assert reloaded_storage is not None
    assert reloaded_storage["degraded"] is True
    assert reloaded_storage["recovery_required"] is True
    assert reloaded_storage["recovery_kind"] == "persist_failure"
    assert reloaded_storage["fallback_sink_path"] == str(fallback_sink_path)
    assert reloaded_storage["record_count"] == 1
    assert reloaded_latest is not None
    assert reloaded_latest.audit_id == result.audit_record.audit_id
    assert reloaded_latest.status is AuthenticatedReadOnlyAttemptStatus.SUCCEEDED


def test_authenticated_read_only_persist_failure_artifacts_clear_after_successful_recovery(
    tmp_path: Path,
) -> None:
    audit_path = tmp_path / "authenticated_read_only_audit.jsonl"
    fallback_path = audit_path.with_name(f"{audit_path.name}.persist-failures.jsonl")
    marker_path = audit_path.with_name(f"{audit_path.name}.recovery.json")
    record = AuthenticatedReadOnlyAuditRecord(
        audit_id="auth-readonly-recovered-1",
        phase="phase_37_authenticated_account_snapshot_hardening",
        record_kind="binance_spot_testnet_authenticated_read_only",
        operation="account_snapshot",
        endpoint_host="testnet.binance.vision",
        endpoint_path="/api/v3/account",
        execution_mode="testnet",
        status=AuthenticatedReadOnlyAttemptStatus.SUCCEEDED,
        reason="success",
        authenticated_read_only_runtime_enabled=True,
        authenticated_read_only_gate_ready=True,
        authenticated_transport_boundary_ready=True,
        authenticated_transport_runtime_gate_ready=True,
        authenticated_runtime_preflight_ready=True,
        pre_testnet_ready=True,
        runtime_testnet_ready=True,
        operational_pause_active=False,
        runtime_exchange_enabled=False,
        credential_values_used=True,
        signing_used=True,
        timeout_seconds=1.0,
        minimum_interval_seconds=30.0,
        recv_window_ms=5000,
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
        duration_ms=1,
    )
    fallback_path.write_text(
        json.dumps(authenticated_audit_record_to_dict(record), sort_keys=True) + "\n",
        encoding="utf-8",
    )
    recovery_reason = (
        "audit store persist failed previously; "
        f"1 record(s) remain in fallback sink {fallback_path}; "
        "operator review required"
    )
    marker_path.write_text(
        json.dumps(
            {
                "recovery_required": True,
                "recovery_kind": "persist_failure",
                "recovery_reason": recovery_reason,
                "quarantine_path": None,
                "fallback_sink_path": str(fallback_path),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    repository = LocalAuthenticatedReadOnlyAuditRepository(audit_path)

    appended = repository.append(
        AuthenticatedReadOnlyAuditRecord(
            audit_id="auth-readonly-recovered-2",
            phase="phase_37_authenticated_account_snapshot_hardening",
            record_kind="binance_spot_testnet_authenticated_read_only",
            operation="account_snapshot",
            endpoint_host="testnet.binance.vision",
            endpoint_path="/api/v3/account",
            execution_mode="testnet",
            status=AuthenticatedReadOnlyAttemptStatus.SUCCEEDED,
            reason="success",
            authenticated_read_only_runtime_enabled=True,
            authenticated_read_only_gate_ready=True,
            authenticated_transport_boundary_ready=True,
            authenticated_transport_runtime_gate_ready=True,
            authenticated_runtime_preflight_ready=True,
            pre_testnet_ready=True,
            runtime_testnet_ready=True,
            operational_pause_active=False,
            runtime_exchange_enabled=False,
            credential_values_used=True,
            signing_used=True,
            timeout_seconds=1.0,
            minimum_interval_seconds=30.0,
            recv_window_ms=5000,
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
            duration_ms=1,
        )
    )

    storage = repository.storage_status()
    persisted = LocalAuthenticatedReadOnlyAuditRepository(audit_path)

    assert appended.audit_id == "auth-readonly-recovered-2"
    assert storage is not None
    assert storage["degraded"] is False
    assert storage["recovery_required"] is False
    assert storage["recovery_kind"] is None
    assert storage["fallback_sink_path"] is None
    assert marker_path.exists() is False
    assert fallback_path.exists() is False
    assert len(persisted.list_records()) == 2


def test_authenticated_account_snapshot_mapper_uses_phase_30_shape_only() -> None:
    snapshot = map_account_snapshot_response(
        {
            "accountType": "SPOT",
            "permissions": ["SPOT", "SPOT"],
            "balances": [
                {"asset": "BTC", "free": "0.12500000", "locked": "0.00000000"},
                {"asset": "USDT", "free": "2500.00000000", "locked": "0.50000000"},
                {"asset": "ETH", "free": "10.00000000", "locked": "0.00000000"},
                {"asset": "BNB", "free": "0.00000000", "locked": "0.00000000"},
            ],
            "updateTime": 1760000000000,
            "uid": "must-be-ignored",
            "accountAlias": "must-be-ignored",
            "makerCommission": 15,
        },
        completed_at=datetime.now(UTC),
        audit_id="auth-readonly-1",
        response_digest="a" * 64,
    )

    assert tuple(snapshot) == ALLOWED_ACCOUNT_SNAPSHOT_FIELDS
    assert snapshot["snapshot_kind"] == "sanitized_account_snapshot"
    assert snapshot["account_type"] == "SPOT"
    assert snapshot["permissions"] == ["SPOT"]
    assert snapshot["balances"] == [
        {
            "asset": "BTC",
            "free": "0.12500000",
            "locked": "0.00000000",
            "total": "0.12500000",
        },
        {
            "asset": "USDT",
            "free": "2500.00000000",
            "locked": "0.50000000",
            "total": "2500.50000000",
        },
    ]
    metadata = cast(dict[str, object], snapshot["metadata"])
    assert metadata["schema_version"] == AUTHENTICATED_ACCOUNT_SHAPE_SCHEMA_VERSION
    assert metadata["report_only"] is False
    assert metadata["asset_scope"] == ["BTC", "USDT"]
    assert metadata["zero_balance_assets_included"] is False
    assert cast(dict[str, object], metadata["audit_reference"]) == {
        "request_audit_id": "auth-readonly-1",
        "response_digest": "a" * 64,
        "transport_enabled": True,
    }


@pytest.mark.parametrize(
    ("payload", "expected_message", "expected_metadata"),
    [
        (
            {
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [{"asset": "BTC", "free": "0.10000000", "locked": "0.00000000"}],
                "updateTime": 1760000000000,
                "unexpected": True,
            },
            "unexpected top-level fields",
            {
                "mapping_policy": "top_level_field_allowlist",
                "unexpected_top_level_fields": ["unexpected"],
            },
        ),
        (
            {
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [{"asset": "BTC", "free": "0.10000000", "locked": "0.00000000"}],
            },
            "omitted required top-level fields",
            {
                "mapping_policy": "required_top_level_fields",
                "missing_top_level_fields": ["updateTime"],
            },
        ),
        (
            {
                "accountType": "SPOT",
                "permissions": ["SPOT", "MARGIN"],
                "balances": [{"asset": "BTC", "free": "0.10000000", "locked": "0.00000000"}],
                "updateTime": 1760000000000,
            },
            "unsupported permissions",
            {"mapping_policy": "permission_allowlist", "unexpected_permissions": ["MARGIN"]},
        ),
        (
            {
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [
                    {"asset": "BTC", "free": "0.10000000", "locked": "0.00000000"},
                    {"asset": "BTC", "free": "0.01000000", "locked": "0.00000000"},
                ],
                "updateTime": 1760000000000,
            },
            "duplicate balance assets",
            {"mapping_policy": "unique_balance_assets_required", "duplicate_asset": "BTC"},
        ),
        (
            {
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [{"asset": "BTC", "free": "1e-8", "locked": "0.00000000"}],
                "updateTime": 1760000000000,
            },
            "invalid balance fields",
            {
                "mapping_policy": "fixed_point_decimal_strings_required",
                "asset": "BTC",
                "balance_field": "free",
            },
        ),
        (
            {
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [
                    {
                        "asset": "BTC",
                        "free": "0.10000000",
                        "locked": "0.00000000",
                        "borrowed": "0",
                    }
                ],
                "updateTime": 1760000000000,
            },
            "unexpected balance fields",
            {
                "mapping_policy": "balance_field_allowlist",
                "balance_index": 0,
                "unexpected_balance_fields": ["borrowed"],
            },
        ),
        (
            {
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [{"asset": "BTC", "free": "0.10000000", "locked": "0.00000000"}],
                "updateTime": "1760000000000",
            },
            "invalid updateTime",
            {"mapping_policy": "update_time_non_negative_int_required"},
        ),
        (
            {
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [{"asset": "BTC", "free": "0.10000000", "locked": "0.00000000"}],
                "updateTime": -1,
            },
            "invalid updateTime",
            {"mapping_policy": "update_time_non_negative_int_required"},
        ),
        (
            {
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [{"asset": "BTC", "free": "0.10000000", "locked": "0.00000000"}],
                "updateTime": 1760000701000,
            },
            "out-of-range updateTime",
            {
                "mapping_policy": "update_time_not_far_future",
                "future_tolerance_seconds": 300,
            },
        ),
    ],
)
def test_authenticated_account_snapshot_mapper_rejects_payload_drift_and_malformed_fields(
    payload: dict[str, object], expected_message: str, expected_metadata: dict[str, object]
) -> None:
    completed_at = datetime(2025, 10, 9, 8, 55, tzinfo=UTC)

    with pytest.raises(ValueError) as exc_info:
        map_account_snapshot_response(
            payload,
            completed_at=completed_at,
            audit_id="auth-readonly-1",
            response_digest="b" * 64,
        )

    assert expected_message in str(exc_info.value)
    for key, value in expected_metadata.items():
        assert getattr(exc_info.value, "metadata", {}).get(key) == value


def test_authenticated_account_snapshot_mapper_omits_zero_balances_and_normalizes_update_time(
) -> None:
    snapshot = map_account_snapshot_response(
        {
            "accountType": "SPOT",
            "permissions": ["SPOT", "SPOT"],
            "balances": [
                {"asset": "BTC", "free": "0.00000000", "locked": "0.00000000"},
                {"asset": "USDT", "free": "25.00000000", "locked": "0.50000000"},
                {"asset": "ETH", "free": "10.00000000", "locked": "0.00000000"},
            ],
            "updateTime": 1760000000000,
        },
        completed_at=datetime(2026, 7, 29, 0, 0, tzinfo=UTC),
        audit_id="auth-readonly-2",
        response_digest="c" * 64,
    )

    assert snapshot["permissions"] == ["SPOT"]
    assert snapshot["balances"] == [
        {
            "asset": "USDT",
            "free": "25.00000000",
            "locked": "0.50000000",
            "total": "25.50000000",
        }
    ]
    assert snapshot["as_of"] == "2025-10-09T08:53:20Z"


async def test_authenticated_account_snapshot_fails_closed_until_explicit_runtime_enablement(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_36_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
    )

    with pytest.raises(AuthenticatedReadOnlyRuntimeError) as exc_info:
        await run_authenticated_account_snapshot(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
        )

    assert exc_info.value.status_code == 403
    assert "runtime enablement is disabled" in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is AuthenticatedReadOnlyAttemptStatus.BLOCKED
    assert latest.credential_values_used is False
    assert latest.signing_used is False


@pytest.mark.parametrize(
    ("api_key", "api_secret", "expected_message"),
    [
        ("", "placeholder-secret", "requires both API key and secret"),
        ("placeholder-key", "secrét", "credentials must be ASCII-only"),
        ("placeholder-key", "bad secret", "credentials must not contain whitespace"),
    ],
)
async def test_authenticated_account_snapshot_rejects_invalid_signing_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    api_key: str,
    api_secret: str,
    expected_message: str,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_36_repositories(tmp_path)
    from trade_bot.operations import authenticated_read_only_runtime as runtime_module

    settings = Settings(
        execution_mode="testnet",
        binance_api_key=api_key,
        binance_api_secret=api_secret,
        authenticated_read_only_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    safe_settings = settings.model_copy(
        update={"binance_api_key": "placeholder-key", "binance_api_secret": "placeholder-secret"}
    )

    monkeypatch.setattr(
        runtime_module,
        "evaluate_testnet_readiness",
        lambda *args, **kwargs: evaluate_testnet_readiness(safe_settings, **kwargs),
    )
    transport_called = False

    async def transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        nonlocal transport_called
        transport_called = True
        return httpx.Response(200, json={})

    with pytest.raises(AuthenticatedReadOnlyRuntimeError) as exc_info:
        await run_authenticated_account_snapshot(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )

    assert exc_info.value.status_code == 422
    assert expected_message in str(exc_info.value)
    assert transport_called is False
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is AuthenticatedReadOnlyAttemptStatus.SIGNING_ERROR
    assert latest.credential_values_used is True
    assert latest.signing_used is False


@pytest.mark.parametrize(
    ("scenario", "settings_update", "prepare", "expected_message"),
    [
        (
            "wrong_execution_mode",
            {"execution_mode": "paper"},
            None,
            "requires EXECUTION_MODE=testnet",
        ),
        (
            "wrong_base_url",
            {"binance_base_url": "https://testnet.binance.vision/api"},
            None,
            "exact bounded Binance spot testnet base URL",
        ),
        (
            "operational_pause",
            {},
            "pause",
            "Operational pause is active",
        ),
        (
            "missing_authenticated_gate",
            {},
            "revoke_authenticated_gate",
            "Authenticated read-only approval gate is not satisfied",
        ),
        (
            "missing_runtime_preflight",
            {},
            "revoke_preflight_gate",
            "Authenticated runtime preflight gate is not satisfied",
        ),
    ],
)
async def test_authenticated_account_snapshot_blocks_gate_and_runtime_prerequisite_failures(
    tmp_path: Path,
    scenario: str,
    settings_update: dict[str, object],
    prepare: str | None,
    expected_message: str,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_36_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        authenticated_read_only_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    if settings_update:
        settings = settings.model_copy(update=settings_update)
    if prepare == "pause":
        pause.pause(reason="pause for gate blocking test", operator_label="operator-a")
    if prepare == "revoke_authenticated_gate":
        approval = next(
            item
            for item in approvals.list_approvals()
            if item.approval_type == AUTHENTICATED_READ_ONLY_APPROVAL_TYPE
            and item.scope == "authenticated_endpoint_scope_reviewed"
        )
        approvals.revoke_approval(approval.approval_id, reason="Revoke gate for blocking test")
    if prepare == "revoke_preflight_gate":
        approval = next(
            item
            for item in approvals.list_approvals()
            if item.approval_type == AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE
            and item.scope == "operator_auth_posture_reviewed"
        )
        approvals.revoke_approval(
            approval.approval_id,
            reason="Revoke preflight gate for blocking test",
        )
    transport_called = False

    async def transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        nonlocal transport_called
        transport_called = True
        return httpx.Response(200, json={})

    with pytest.raises(AuthenticatedReadOnlyRuntimeError) as exc_info:
        await run_authenticated_account_snapshot(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )

    assert scenario
    assert exc_info.value.status_code == 403
    assert expected_message in str(exc_info.value)
    assert transport_called is False
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is AuthenticatedReadOnlyAttemptStatus.BLOCKED


async def test_authenticated_account_snapshot_success_maps_and_audits_safely(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_36_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        authenticated_read_only_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 60.0,
            "recv_window_ms": 5000,
        },
    )

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        assert url.startswith("https://testnet.binance.vision/api/v3/account?")
        assert "signature=" in url
        assert headers == {"X-MBX-APIKEY": "placeholder-key"}
        assert timeout_seconds == 1.0
        return httpx.Response(
            200,
            json={
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [
                    {"asset": "BTC", "free": "0.12500000", "locked": "0.00000000"},
                    {"asset": "USDT", "free": "2500.00000000", "locked": "0.00000000"},
                    {"asset": "ETH", "free": "10.00000000", "locked": "0.00000000"},
                ],
                "updateTime": 1760000000000,
                "uid": "12345",
                "accountAlias": "alias",
                "makerCommission": 15,
            },
        )

    async def server_time_transport(url: str, timeout_seconds: float) -> httpx.Response:
        assert url.endswith(SIGNED_REQUEST_SERVER_TIME_ENDPOINT_PATH)
        assert timeout_seconds == 1.0
        return httpx.Response(200, json={"serverTime": 1760000000000})

    result = await run_authenticated_account_snapshot(
        settings,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        transport=success_transport,
        server_time_transport=server_time_transport,
    )

    assert result.status is AuthenticatedReadOnlyAttemptStatus.SUCCEEDED
    assert tuple(result.snapshot) == ALLOWED_ACCOUNT_SNAPSHOT_FIELDS
    assert result.snapshot["account_type"] == "SPOT"
    assert result.snapshot["permissions"] == ["SPOT"]
    assert result.snapshot["balances"] == [
        {
            "asset": "BTC",
            "free": "0.12500000",
            "locked": "0.00000000",
            "total": "0.12500000",
        },
        {
            "asset": "USDT",
            "free": "2500.00000000",
            "locked": "0.00000000",
            "total": "2500.00000000",
        },
    ]
    assert result.audit_record.status is AuthenticatedReadOnlyAttemptStatus.SUCCEEDED
    assert result.audit_record.credential_values_used is True
    assert result.audit_record.signing_used is True
    audit_payload = authenticated_audit_record_to_dict(result.audit_record)
    audit_text = json.dumps(audit_payload).lower()
    snapshot_text = json.dumps(result.snapshot).lower()
    assert "placeholder-key" not in audit_text
    assert "placeholder-secret" not in audit_text
    assert "signature" not in audit_text
    assert "x-mbx-apikey" not in audit_text
    assert "uid" not in snapshot_text
    assert "accountalias" not in snapshot_text
    assert "makercommission" not in snapshot_text
    assert "eth" not in snapshot_text


async def test_authenticated_account_snapshot_auth_failure_is_audited_and_redacted(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_36_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        authenticated_read_only_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def auth_failure_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        return httpx.Response(
            401,
            json={"code": -1022, "msg": "Signature for this request is not valid."},
        )

    with pytest.raises(AuthenticatedReadOnlyRuntimeError) as exc_info:
        await run_authenticated_account_snapshot(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=auth_failure_transport,
        )

    assert exc_info.value.status_code == 502
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is AuthenticatedReadOnlyAttemptStatus.AUTH_FAILURE
    assert latest.http_status_code == 401
    text = json.dumps(authenticated_audit_record_to_dict(latest)).lower()
    assert "signature for this request is not valid" not in text
    assert "placeholder-key" not in text
    assert "placeholder-secret" not in text


async def test_authenticated_account_snapshot_timeout_and_rate_limit_fail_closed(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_36_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        authenticated_read_only_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 300.0,
        },
    )

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [{"asset": "BTC", "free": "0.10000000", "locked": "0.00000000"}],
                "updateTime": 1760000000000,
            },
        )

    first = await run_authenticated_account_snapshot(
        settings,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        transport=success_transport,
    )
    assert first.status is AuthenticatedReadOnlyAttemptStatus.SUCCEEDED

    with pytest.raises(AuthenticatedReadOnlyRuntimeError) as rate_limit_exc:
        await run_authenticated_account_snapshot(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=success_transport,
        )

    assert rate_limit_exc.value.status_code == 429
    latest_rate_limited = audits.latest_record()
    assert latest_rate_limited is not None
    assert latest_rate_limited.status is AuthenticatedReadOnlyAttemptStatus.RATE_LIMITED

    timeout_audits = LocalAuthenticatedReadOnlyAuditRepository(
        tmp_path / "authenticated_timeout_audit.jsonl"
    )

    async def timeout_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("GET", url))

    with pytest.raises(AuthenticatedReadOnlyRuntimeError) as timeout_exc:
        await run_authenticated_account_snapshot(
        settings.model_copy(
            update={
                "authenticated_read_only_runtime": (
                    settings.authenticated_read_only_runtime.model_copy(
                        update={"minimum_interval_seconds": 1.0}
                    )
                )
            }
        ),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=timeout_audits,
            transport=timeout_transport,
        )

    assert timeout_exc.value.status_code == 504
    latest_timeout = timeout_audits.latest_record()
    assert latest_timeout is not None
    assert latest_timeout.status is AuthenticatedReadOnlyAttemptStatus.TIMEOUT


async def test_authenticated_account_snapshot_fail_closed_rate_limit_on_corrupt_audit_store(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_36_repositories(tmp_path)
    audit_path = tmp_path / "authenticated_read_only_audit.jsonl"
    audit_path.write_text("{not-json", encoding="utf-8")
    audits = LocalAuthenticatedReadOnlyAuditRepository(audit_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        authenticated_read_only_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 300.0,
        },
    )
    transport_called = False

    async def transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        nonlocal transport_called
        transport_called = True
        return httpx.Response(200, json={})

    with pytest.raises(AuthenticatedReadOnlyRuntimeError) as exc_info:
        await run_authenticated_account_snapshot(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )

    assert exc_info.value.status_code == 429
    assert transport_called is False
    assert exc_info.value.audit_storage is not None
    assert exc_info.value.audit_storage["degraded"] is True
    assert exc_info.value.audit_storage["recovery_kind"] == "corrupt_store"
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is AuthenticatedReadOnlyAttemptStatus.RATE_LIMITED


async def test_authenticated_account_snapshot_mapping_failure_and_signing_failure_are_audited(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_36_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        authenticated_read_only_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def invalid_payload_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        return httpx.Response(200, json={"accountType": "SPOT", "permissions": ["SPOT"]})

    with pytest.raises(AuthenticatedReadOnlyRuntimeError) as mapping_exc:
        await run_authenticated_account_snapshot(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=invalid_payload_transport,
        )

    assert mapping_exc.value.status_code == 502
    latest_mapping = audits.latest_record()
    assert latest_mapping is not None
    assert latest_mapping.status is AuthenticatedReadOnlyAttemptStatus.MAPPING_ERROR
    assert latest_mapping.response_metadata is not None
    assert latest_mapping.response_metadata["mapping_policy"] == "required_top_level_fields"
    assert latest_mapping.response_metadata["missing_top_level_fields"] == [
        "balances",
        "updateTime",
    ]
    assert len(cast(str, latest_mapping.response_metadata["response_digest"])) == 64

    from trade_bot.operations import authenticated_read_only_runtime as runtime_module

    async def fail_signing(
        settings: Settings,
        *,
        server_time_transport: object | None = None,
    ) -> tuple[str, dict[str, str]]:
        del settings, server_time_transport
        raise runtime_module.AuthenticatedReadOnlySigningError("simulated signing failure")

    monkeypatch.setattr(runtime_module, "_build_signed_request", fail_signing)
    signing_audits = LocalAuthenticatedReadOnlyAuditRepository(
        tmp_path / "authenticated_signing_audit.jsonl"
    )

    with pytest.raises(AuthenticatedReadOnlyRuntimeError) as signing_exc:
        await run_authenticated_account_snapshot(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=signing_audits,
        )

    assert signing_exc.value.status_code == 422
    latest_signing = signing_audits.latest_record()
    assert latest_signing is not None
    assert latest_signing.status is AuthenticatedReadOnlyAttemptStatus.SIGNING_ERROR


async def test_authenticated_account_snapshot_mapping_failure_audit_metadata_stays_bounded(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_36_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        authenticated_read_only_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    leaked_value = (
        "raw-body SECRET=placeholder-secret Authorization=Bearer abc123 "
        "C:\\Users\\USUARIO\\Documents\\private.json"
    )

    async def invalid_payload_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [{"asset": "BTC", "free": "0.10000000", "locked": "0.00000000"}],
                "updateTime": leaked_value,
            },
        )

    with pytest.raises(AuthenticatedReadOnlyRuntimeError) as exc_info:
        await run_authenticated_account_snapshot(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=invalid_payload_transport,
        )

    assert exc_info.value.status_code == 502
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is AuthenticatedReadOnlyAttemptStatus.MAPPING_ERROR
    metadata = latest.response_metadata
    assert metadata is not None
    assert metadata == {
        "response_digest": cast(str, metadata["response_digest"]),
        "mapping_policy": "update_time_non_negative_int_required",
    }
    bounded_text = json.dumps(authenticated_audit_record_to_dict(latest)).lower()
    assert "raw-body" not in bounded_text
    assert "placeholder-secret" not in bounded_text
    assert "authorization=bearer" not in bounded_text
    assert "private.json" not in bounded_text


@pytest.mark.parametrize(
    ("order_request", "expected_message"),
    [
        (
            ManualLimitBuyOrderRequest(
                symbol="ETHUSDT",
                side="BUY",
                order_type="LIMIT",
                quantity="0.00100000",
                price="25000.00",
            ),
            "symbol must be BTCUSDT",
        ),
        (
            ManualLimitBuyOrderRequest(
                symbol="BTCUSDT",
                side="SELL",
                order_type="LIMIT",
                quantity="0.00100000",
                price="25000.00",
            ),
            "side must be BUY",
        ),
        (
            ManualLimitBuyOrderRequest(
                symbol="BTCUSDT",
                side="BUY",
                order_type="MARKET",
                quantity="0.00100000",
                price="25000.00",
            ),
            "type must be LIMIT",
        ),
        (
            ManualLimitBuyOrderRequest(
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                quantity="0.010000001",
                price="25000.00",
            ),
            "quantity has too many decimal places",
        ),
        (
            ManualLimitBuyOrderRequest(
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                quantity="0.02000000",
                price="25000.00",
            ),
            "quantity exceeds the canary maximum",
        ),
        (
            ManualLimitBuyOrderRequest(
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                quantity="0.00100000",
                price="25000.001",
            ),
            "price has too many decimal places",
        ),
        (
            ManualLimitBuyOrderRequest(
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                quantity="0.00100000",
                price="0",
            ),
            "price must be a positive fixed-point decimal string",
        ),
        (
            ManualLimitBuyOrderRequest(
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                quantity="0.00100000",
                price="25000.00",
                client_order_id="bad spaces",
            ),
            "client_order_id is invalid",
        ),
    ],
)
async def test_manual_testnet_order_rejects_invalid_payloads(
    tmp_path: Path,
    order_request: ManualLimitBuyOrderRequest,
    expected_message: str,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await preview_manual_limit_buy_order(
            settings,
            request=order_request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
        )

    assert exc_info.value.status_code == 422
    assert expected_message in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.BLOCKED


async def test_manual_testnet_order_blocks_all_prior_runtime_gates(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    approval = next(
        item
        for item in approvals.list_approvals()
        if item.approval_type == AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE
        and item.scope == "operator_auth_posture_reviewed"
    )
    approvals.revoke_approval(approval.approval_id, reason="Block phase 39 runtime")
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    request = ManualLimitBuyOrderRequest(
        symbol="BTCUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity="0.00100000",
        price="25000.00",
    )

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await preview_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
        )

    assert exc_info.value.status_code == 403
    assert "Authenticated runtime preflight gate is not satisfied" in str(exc_info.value)


async def test_manual_testnet_order_place_blocked_when_execution_flag_disabled(
    tmp_path: Path,
) -> None:
    """RES-001: testnet_execution.enabled is a NECESSARY gate for placement.

    The flag defaults to False and must block placement even when the manual
    testnet order runtime is enabled and every other gate passes. The blocked
    reason must be explicit and audited, and no transport call may happen.
    """
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport_called = False

    async def transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        nonlocal transport_called
        transport_called = True
        return httpx.Response(200, json={})

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await place_manual_limit_buy_order(
            settings,
            request=ManualLimitBuyOrderRequest(
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                quantity="0.00100000",
                price="25000.00",
                client_order_id="disabled-flag-canary-1",
            ),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )

    assert exc_info.value.status_code == 403
    assert "testnet_execution.enabled" in str(exc_info.value)
    assert transport_called is False
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.BLOCKED
    assert "testnet_execution.enabled" in latest.reason


async def test_manual_testnet_order_cancel_blocked_when_execution_flag_disabled(
    tmp_path: Path,
) -> None:
    """RES-001: testnet_execution.enabled is a NECESSARY gate for cancellation.

    Cancellation must fail closed with an explicit audited reason when the
    flag is off, before any transport call is attempted.
    """
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport_called = False

    async def transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        nonlocal transport_called
        transport_called = True
        return httpx.Response(200, json={})

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await cancel_manual_order(
            settings,
            lookup=ManualTestnetOrderLookup(client_order_id="cancel-disabled-canary-1"),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )

    assert exc_info.value.status_code == 403
    assert "testnet_execution.enabled" in str(exc_info.value)
    assert transport_called is False
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.BLOCKED
    assert "testnet_execution.enabled" in latest.reason


async def test_manual_testnet_order_preview_returns_sanitized_shape(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    result = await preview_manual_limit_buy_order(
        settings,
        request=ManualLimitBuyOrderRequest(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity="0.00100000",
            price="25000.00",
            client_order_id="preview-canary-1",
        ),
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
    )

    assert result.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    assert result.payload["preview_kind"] == "manual_testnet_limit_buy_preview"
    order = cast(dict[str, object], result.payload["order"])
    assert order == {
        "symbol": "BTCUSDT",
        "side": "BUY",
        "type": "LIMIT",
        "time_in_force": "GTC",
        "quantity": "0.00100000",
        "price": "25000.00",
        "notional": "25.00",
        "client_order_id": "preview-canary-1",
    }


async def test_manual_testnet_order_place_success_returns_sanitized_shape(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="binance-key-must-not-be-used",
        binance_api_secret="binance-secret-must-not-be-used",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 120.0,
            "recv_window_ms": 3000,
        },
    )

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        assert url.startswith("https://testnet.binance.vision/api/v3/order?")
        assert "signature=" in url
        assert headers == {"X-MBX-APIKEY": "placeholder-key"}
        assert timeout_seconds == 1.0
        return httpx.Response(
            200,
            json={
                "symbol": "BTCUSDT",
                "orderId": 987654321,
                "clientOrderId": "place-canary-1",
                "transactTime": 1760000000000,
                "price": "25000.00",
                "origQty": "0.00100000",
                "status": "NEW",
                "type": "LIMIT",
                "side": "BUY",
            },
        )

    result = await place_manual_limit_buy_order(
        settings,
        request=ManualLimitBuyOrderRequest(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity="0.00100000",
            price="25000.00",
            client_order_id="place-canary-1",
        ),
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        transport=success_transport,
    )

    assert result.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    order = cast(dict[str, object], result.payload["order"])
    assert order["symbol"] == "BTCUSDT"
    assert order["side"] == "BUY"
    assert order["type"] == "LIMIT"
    assert order["time_in_force"] == "GTC"
    assert order["exchange_order_id"] == 987654321
    assert order["exchange_status"] == "NEW"
    text = json.dumps(manual_testnet_order_audit_record_to_dict(result.audit_record)).lower()
    assert "placeholder-key" not in text
    assert "placeholder-secret" not in text
    assert "signature" not in text
    assert "x-mbx-apikey" not in text


@pytest.mark.parametrize(
    ("scenario", "transport_factory", "expected_status", "expected_code"),
    [
        (
            "auth_failure",
            lambda: (
                lambda url, headers, timeout_seconds: httpx.Response(
                    401,
                    json={"code": -1022, "msg": "bad"},
                )
            ),
            ManualTestnetOrderAttemptStatus.AUTH_FAILURE,
            502,
        ),
        (
            "http_error",
            lambda: (
                lambda url, headers, timeout_seconds: httpx.Response(
                    503,
                    json={"code": -1000},
                )
            ),
            ManualTestnetOrderAttemptStatus.HTTP_ERROR,
            502,
        ),
    ],
)
async def test_manual_testnet_order_place_fail_closed_http_and_auth(
    tmp_path: Path,
    scenario: str,
    transport_factory: Callable[[], Callable[[str, Mapping[str, str], float], httpx.Response]],
    expected_status: ManualTestnetOrderAttemptStatus,
    expected_code: int,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    request = ManualLimitBuyOrderRequest(
        symbol="BTCUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity="0.00100000",
        price="25000.00",
    )

    response_callable = transport_factory()

    async def transport(
        url: str,
        headers: Mapping[str, str],
        timeout_seconds: float,
    ) -> httpx.Response:
        return response_callable(url, headers, timeout_seconds)

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await place_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )

    assert scenario
    assert exc_info.value.status_code == expected_code
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is expected_status
    if scenario == "auth_failure":
        assert latest.response_metadata == {
            "exchange_code": -1022,
            "category": "auth_or_signing_failure",
            "bounded_exchange_message": "bad",
        }
        assert exc_info.value.exchange_diagnostic == latest.response_metadata
    else:
        assert latest.response_metadata == {
            "exchange_code": -1000,
            "category": "exchange_error",
        }
        assert exc_info.value.exchange_diagnostic == latest.response_metadata


async def test_manual_testnet_order_place_surfaces_bounded_filter_failure_diagnostic(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    request = ManualLimitBuyOrderRequest(
        symbol="BTCUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity="0.00100000",
        price="25000.00",
    )

    async def filter_failure_transport(
        url: str,
        headers: Mapping[str, str],
        timeout_seconds: float,
    ) -> httpx.Response:
        del url, headers, timeout_seconds
        return httpx.Response(
            400,
            json={"code": -1013, "msg": "Filter failure: LOT_SIZE"},
        )

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await place_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=filter_failure_transport,
        )

    assert exc_info.value.status_code == 502
    assert str(exc_info.value) == (
        "Manual testnet LIMIT BUY rejected by Binance filter rules (LOT_SIZE)"
    )
    assert exc_info.value.exchange_diagnostic == {
        "exchange_code": -1013,
        "category": "filter_failure",
        "bounded_exchange_message": "Filter failure: LOT_SIZE",
        "filter_hint": "LOT_SIZE",
    }
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.HTTP_ERROR
    assert latest.reason == "Manual testnet LIMIT BUY rejected by Binance filter rules (LOT_SIZE)"
    assert latest.response_metadata == exc_info.value.exchange_diagnostic


async def test_manual_testnet_order_place_rejects_notional_over_bound_before_signing(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    request = ManualLimitBuyOrderRequest(
        symbol="BTCUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity="0.00100000",
        price="30000.00",
    )

    async def should_never_be_called(
        url: str,
        headers: Mapping[str, str],
        timeout_seconds: float,
    ) -> httpx.Response:
        del url, headers, timeout_seconds
        raise AssertionError("transport must not be reached for over-bound notional")

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await place_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=should_never_be_called,
        )

    assert exc_info.value.status_code == 422
    assert str(exc_info.value) == (
        "Manual testnet order notional (quantity x price) must not exceed 25.00 USDT"
    )
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.BLOCKED
    assert latest.reason == (
        "Manual testnet order notional (quantity x price) must not exceed 25.00 USDT"
    )
    assert latest.credential_values_used is False
    assert latest.signing_used is False
    assert latest.response_metadata is None


async def test_manual_testnet_order_place_fail_closed_network_timeout_and_signing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    request = ManualLimitBuyOrderRequest(
        symbol="BTCUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity="0.00100000",
        price="25000.00",
    )

    async def network_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        raise httpx.ConnectError("simulated network error", request=httpx.Request("POST", url))

    with pytest.raises(ManualTestnetOrderRuntimeError) as network_exc:
        await place_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=network_transport,
        )

    assert network_exc.value.status_code == 502
    latest_network = audits.latest_record()
    assert latest_network is not None
    assert latest_network.status is ManualTestnetOrderAttemptStatus.NETWORK_ERROR

    timeout_audits = LocalManualTestnetOrderAuditRepository(tmp_path / "manual_timeout_audit.jsonl")

    async def timeout_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("POST", url))

    with pytest.raises(ManualTestnetOrderRuntimeError) as timeout_exc:
        await place_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=timeout_audits,
            transport=timeout_transport,
        )

    assert timeout_exc.value.status_code == 504
    latest_timeout = timeout_audits.latest_record()
    assert latest_timeout is not None
    assert latest_timeout.status is ManualTestnetOrderAttemptStatus.TIMEOUT

    from trade_bot.operations import manual_testnet_order_runtime as runtime_module

    async def fail_signing(
        settings: Settings,
        request: ManualLimitBuyOrderRequest,
        *,
        server_time_transport: object | None = None,
    ) -> tuple[str, dict[str, str]]:
        del settings, request, server_time_transport
        raise runtime_module.ManualTestnetOrderSigningError("simulated signing failure")

    monkeypatch.setattr(runtime_module, "_build_signed_order_request", fail_signing)
    signing_audits = LocalManualTestnetOrderAuditRepository(tmp_path / "manual_signing_audit.jsonl")

    with pytest.raises(ManualTestnetOrderRuntimeError) as signing_exc:
        await place_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=signing_audits,
        )

    assert signing_exc.value.status_code == 422
    latest_signing = signing_audits.latest_record()
    assert latest_signing is not None
    assert latest_signing.status is ManualTestnetOrderAttemptStatus.SIGNING_ERROR


async def test_manual_testnet_order_place_fails_closed_without_testnet_credentials(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    request = ManualLimitBuyOrderRequest(
        symbol="BTCUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity="0.00100000",
        price="25000.00",
    )
    transport_called = False

    async def transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del url, headers, timeout_seconds
        nonlocal transport_called
        transport_called = True
        raise AssertionError("transport must never be called without credentials")

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await place_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )

    assert exc_info.value.status_code == 422
    assert transport_called is False
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.SIGNING_ERROR
    assert latest.credential_values_used is False
    assert latest.signing_used is False
    audit_text = json.dumps(manual_testnet_order_audit_record_to_dict(latest)).lower()
    assert "signature=" not in audit_text


async def test_manual_testnet_order_place_fails_closed_on_malformed_testnet_credentials(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="key-with whitespace",
        testnet_api_secret="secret-with whitespace",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    request = ManualLimitBuyOrderRequest(
        symbol="BTCUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity="0.00100000",
        price="25000.00",
    )
    transport_called = False

    async def transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del url, headers, timeout_seconds
        nonlocal transport_called
        transport_called = True
        raise AssertionError("transport must never be called with malformed credentials")

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await place_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )

    assert exc_info.value.status_code == 422
    assert transport_called is False
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.SIGNING_ERROR
    assert latest.credential_values_used is False
    audit_text = json.dumps(manual_testnet_order_audit_record_to_dict(latest)).lower()
    assert "key-with whitespace" not in audit_text
    assert "secret-with whitespace" not in audit_text


async def test_manual_testnet_order_audit_metadata_stays_bounded(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    request = ManualLimitBuyOrderRequest(
        symbol="BTCUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity="0.00100000",
        price="25000.00",
        client_order_id="bounded-check-1",
    )

    async def auth_failure_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del headers, timeout_seconds
        assert "signature=" in url
        return httpx.Response(
            401,
            json={
                "code": -1022,
                "msg": "SECRET=placeholder-secret Authorization=Bearer abc123 raw-body",
            },
        )

    with pytest.raises(ManualTestnetOrderRuntimeError):
        await place_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=auth_failure_transport,
        )

    latest = audits.latest_record()
    assert latest is not None
    bounded_text = json.dumps(manual_testnet_order_audit_record_to_dict(latest)).lower()
    assert "placeholder-secret" not in bounded_text
    assert "authorization=bearer" not in bounded_text
    assert "raw-body" not in bounded_text
    assert latest.response_metadata == {
        "exchange_code": -1022,
        "category": "auth_or_signing_failure",
    }
    assert CLIENT_ORDER_ID_PATTERN.fullmatch("bounded-check-1") is not None


@pytest.mark.parametrize(
    ("clock_points", "server_time_ms", "expected_timestamp", "expected_offset"),
    [
        ([1000, 1010, 1020], 500000, "500015", 498995),
        ([5000, 5010, 5020], 1000, "1015", -4005),
    ],
)
async def test_signed_request_timestamp_compensates_positive_and_negative_clock_skew(
    clock_points: list[int],
    server_time_ms: int,
    expected_timestamp: str,
    expected_offset: int,
) -> None:
    clock_iter = iter(clock_points)
    calls: list[tuple[str, float]] = []

    def fake_clock_ms() -> int:
        return next(clock_iter)

    async def server_time_transport(url: str, timeout_seconds: float) -> httpx.Response:
        calls.append((url, timeout_seconds))
        return httpx.Response(200, json={"serverTime": server_time_ms})

    result = await resolve_signed_request_timestamp(
        timeout_seconds=4.0,
        transport=server_time_transport,
        clock_ms=fake_clock_ms,
    )

    assert result.timestamp_ms == expected_timestamp
    assert result.server_time_offset_ms == expected_offset
    assert calls == [
        (
            "https://testnet.binance.vision/api/v3/time",
            1.0,
        )
    ]


async def test_signed_request_timestamp_skips_sync_when_known_offset_is_available() -> None:
    transport_called = False

    async def server_time_transport(url: str, timeout_seconds: float) -> httpx.Response:
        del url, timeout_seconds
        nonlocal transport_called
        transport_called = True
        return httpx.Response(200, json={"serverTime": 1760000000000})

    result = await resolve_signed_request_timestamp(
        timeout_seconds=2.0,
        known_offset_ms=250,
        transport=server_time_transport,
        clock_ms=lambda: 1000,
    )

    assert result.timestamp_ms == "1250"
    assert result.server_time_offset_ms == 250
    assert transport_called is False


async def test_signed_request_timestamp_makes_recv_window_safe_under_mocked_skew() -> None:
    local_clock_ms = 1760000007000
    recv_window_ms = 5000

    assert local_clock_ms - 1760000000000 > recv_window_ms

    result = await resolve_signed_request_timestamp(
        timeout_seconds=1.0,
        transport=lambda url, timeout_seconds: _server_time_response(
            url, timeout_seconds, server_time_ms=1760000000000
        ),
        clock_ms=lambda: local_clock_ms,
    )

    assert 1760000000000 - int(result.timestamp_ms) <= recv_window_ms
    assert int(result.timestamp_ms) < 1760000000000 + 1000


@pytest.mark.parametrize(
    ("transport", "expected_message", "expected_metadata"),
    [
        (
            lambda url, timeout_seconds: _http_response(url, timeout_seconds, status_code=503),
            "non-success http status",
            {
                "signing_failure_kind": "server_time_sync",
                "sync_failure_kind": "http_error",
                "sync_http_status_code": 503,
            },
        ),
        (
            lambda url, timeout_seconds: _invalid_json_response(url, timeout_seconds),
            "invalid payload",
            {
                "signing_failure_kind": "server_time_sync",
                "sync_failure_kind": "invalid_json",
            },
        ),
        (
            lambda url, timeout_seconds: _server_time_response(
                url,
                timeout_seconds,
                server_time_ms=0,
            ),
            "invalid servertime value",
            {
                "signing_failure_kind": "server_time_sync",
                "sync_failure_kind": "invalid_server_time",
            },
        ),
    ],
)
async def test_signed_request_timestamp_fails_closed_for_non_success_and_invalid_payloads(
    transport: Any,
    expected_message: str,
    expected_metadata: dict[str, object],
) -> None:
    with pytest.raises(SignedRequestTimeSyncError) as exc_info:
        await resolve_signed_request_timestamp(
            timeout_seconds=1.0,
            transport=transport,
        )

    error = exc_info.value
    assert expected_message in str(error).lower()
    assert error.audit_metadata() == expected_metadata


async def test_authenticated_account_snapshot_fails_closed_when_time_sync_fails(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_36_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        authenticated_read_only_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport_called = False

    async def account_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del url, headers, timeout_seconds
        nonlocal transport_called
        transport_called = True
        return httpx.Response(200, json={})

    async def failing_server_time_transport(url: str, timeout_seconds: float) -> httpx.Response:
        del timeout_seconds
        raise httpx.ReadTimeout("simulated sync timeout", request=httpx.Request("GET", url))

    with pytest.raises(AuthenticatedReadOnlyRuntimeError) as exc_info:
        await run_authenticated_account_snapshot(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=account_transport,
            server_time_transport=failing_server_time_transport,
        )

    assert exc_info.value.status_code == 422
    assert "server-time synchronization timed out" in str(exc_info.value).lower()
    assert transport_called is False
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is AuthenticatedReadOnlyAttemptStatus.SIGNING_ERROR
    assert latest.response_metadata == {
        "signing_failure_kind": "server_time_sync",
        "sync_failure_kind": "timeout",
    }


async def test_manual_open_orders_fails_closed_when_time_sync_fails(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport_called = False

    async def open_orders_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del url, headers, timeout_seconds
        nonlocal transport_called
        transport_called = True
        return httpx.Response(200, json=[])

    async def failing_server_time_transport(url: str, timeout_seconds: float) -> httpx.Response:
        del timeout_seconds
        raise httpx.ConnectError("simulated sync failure", request=httpx.Request("GET", url))

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await list_manual_open_orders(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=open_orders_transport,
            server_time_transport=failing_server_time_transport,
        )

    assert exc_info.value.status_code == 422
    assert "server-time synchronization failed with a network error" in str(exc_info.value).lower()
    assert transport_called is False
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.SIGNING_ERROR
    assert latest.response_metadata == {
        "signing_failure_kind": "server_time_sync",
        "sync_failure_kind": "network_error",
    }


async def test_manual_order_status_fails_closed_when_time_sync_fails(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport_called = False

    async def status_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del url, headers, timeout_seconds
        nonlocal transport_called
        transport_called = True
        return httpx.Response(200, json={})

    async def failing_server_time_transport(url: str, timeout_seconds: float) -> httpx.Response:
        del timeout_seconds
        raise httpx.ReadTimeout("simulated sync timeout", request=httpx.Request("GET", url))

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await fetch_manual_order_status(
            settings,
            lookup=ManualTestnetOrderLookup(order_id="123456789"),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=status_transport,
            server_time_transport=failing_server_time_transport,
        )

    assert exc_info.value.status_code == 422
    assert "server-time synchronization timed out" in str(exc_info.value).lower()
    assert transport_called is False
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.SIGNING_ERROR
    assert latest.response_metadata == {
        "signing_failure_kind": "server_time_sync",
        "sync_failure_kind": "timeout",
    }


async def test_manual_order_cancel_fails_closed_when_time_sync_fails(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport_called = False

    async def cancel_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del url, headers, timeout_seconds
        nonlocal transport_called
        transport_called = True
        return httpx.Response(200, json={})

    async def failing_server_time_transport(url: str, timeout_seconds: float) -> httpx.Response:
        del timeout_seconds
        raise httpx.ConnectError("simulated sync failure", request=httpx.Request("GET", url))

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await cancel_manual_order(
            settings,
            lookup=ManualTestnetOrderLookup(client_order_id="cancel-canary-1"),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=cancel_transport,
            server_time_transport=failing_server_time_transport,
        )

    assert exc_info.value.status_code == 422
    assert "server-time synchronization failed with a network error" in str(exc_info.value).lower()
    assert transport_called is False
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.SIGNING_ERROR
    assert latest.response_metadata == {
        "signing_failure_kind": "server_time_sync",
        "sync_failure_kind": "network_error",
    }


async def test_authenticated_account_snapshot_uses_resolved_timestamp_in_signed_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_36_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        authenticated_read_only_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    from trade_bot.operations import authenticated_read_only_runtime as runtime_module

    async def fixed_timestamp(*, timeout_seconds: float, transport: object | None = None) -> Any:
        del timeout_seconds, transport
        return SignedRequestTimestamp(
            timestamp_ms="1760000000456",
            server_time_offset_ms=123,
        )

    monkeypatch.setattr(runtime_module, "resolve_signed_request_timestamp", fixed_timestamp)
    request_urls: list[str] = []

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del headers, timeout_seconds
        request_urls.append(url)
        return httpx.Response(
            200,
            json={
                "accountType": "SPOT",
                "permissions": ["SPOT"],
                "balances": [{"asset": "BTC", "free": "0.10000000", "locked": "0.00000000"}],
                "updateTime": 1760000000000,
            },
        )

    result = await run_authenticated_account_snapshot(
        settings,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        transport=success_transport,
    )

    assert result.status is AuthenticatedReadOnlyAttemptStatus.SUCCEEDED
    query = parse_qs(urlsplit(request_urls[0]).query)
    assert query["timestamp"] == ["1760000000456"]


@pytest.mark.parametrize(
    ("operation", "runner", "expected_path", "expected_query"),
    [
        (
            "manual_limit_buy_place",
            lambda settings, approvals, artifact_reviews, runs, pause, audits, transport: (
                place_manual_limit_buy_order(
                    settings,
                    request=ManualLimitBuyOrderRequest(
                        symbol="BTCUSDT",
                        side="BUY",
                        order_type="LIMIT",
                        quantity="0.00100000",
                        price="25000.00",
                        client_order_id="place-canary-1",
                    ),
                    approvals=approvals,
                    artifact_reviews=artifact_reviews,
                    runs=runs,
                    pause=pause,
                    audits=audits,
                    transport=transport,
                )
            ),
            "/api/v3/order",
            {
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "timeInForce": "GTC",
                "quantity": "0.00100000",
                "price": "25000.00",
                "recvWindow": "3000",
                "timestamp": "1760000000789",
                "newClientOrderId": "place-canary-1",
            },
        ),
        (
            "manual_order_status_fetch",
            lambda settings, approvals, artifact_reviews, runs, pause, audits, transport: (
                fetch_manual_order_status(
                    settings,
                    lookup=ManualTestnetOrderLookup(order_id="123456789"),
                    approvals=approvals,
                    artifact_reviews=artifact_reviews,
                    runs=runs,
                    pause=pause,
                    audits=audits,
                    transport=transport,
                )
            ),
            "/api/v3/order",
            {
                "symbol": "BTCUSDT",
                "recvWindow": "3000",
                "timestamp": "1760000000789",
                "orderId": "123456789",
            },
        ),
        (
            "manual_open_orders_list",
            lambda settings, approvals, artifact_reviews, runs, pause, audits, transport: (
                list_manual_open_orders(
                    settings,
                    approvals=approvals,
                    artifact_reviews=artifact_reviews,
                    runs=runs,
                    pause=pause,
                    audits=audits,
                    transport=transport,
                )
            ),
            "/api/v3/openOrders",
            {
                "symbol": "BTCUSDT",
                "recvWindow": "3000",
                "timestamp": "1760000000789",
            },
        ),
        (
            "manual_order_cancel",
            lambda settings, approvals, artifact_reviews, runs, pause, audits, transport: (
                cancel_manual_order(
                    settings,
                    lookup=ManualTestnetOrderLookup(client_order_id="cancel-canary-1"),
                    approvals=approvals,
                    artifact_reviews=artifact_reviews,
                    runs=runs,
                    pause=pause,
                    audits=audits,
                    transport=transport,
                )
            ),
            "/api/v3/order",
            {
                "symbol": "BTCUSDT",
                "recvWindow": "3000",
                "timestamp": "1760000000789",
                "origClientOrderId": "cancel-canary-1",
            },
        ),
    ],
)
async def test_manual_testnet_order_operations_use_resolved_timestamp_in_signed_urls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    runner: Any,
    expected_path: str,
    expected_query: dict[str, str],
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    from trade_bot.operations import manual_testnet_order_runtime as runtime_module

    async def fixed_timestamp(*, timeout_seconds: float, transport: object | None = None) -> Any:
        del timeout_seconds, transport
        return SignedRequestTimestamp(
            timestamp_ms="1760000000789",
            server_time_offset_ms=456,
        )

    monkeypatch.setattr(runtime_module, "resolve_signed_request_timestamp", fixed_timestamp)
    request_urls: list[str] = []

    async def transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del headers, timeout_seconds
        request_urls.append(url)
        if operation == "manual_open_orders_list":
            return httpx.Response(200, json=[])
        return httpx.Response(
            200,
            json={"orderId": 1, "status": "NEW", "transactTime": 1760000000000},
        )

    result = await runner(
        settings,
        approvals,
        artifact_reviews,
        runs,
        pause,
        audits,
        transport,
    )

    assert result.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    split = urlsplit(request_urls[0])
    assert split.path == expected_path
    assert {
        key: values[0]
        for key, values in parse_qs(split.query).items()
        if key != "signature"
    } == expected_query


async def _http_response(url: str, timeout_seconds: float, *, status_code: int) -> httpx.Response:
    assert url.endswith(SIGNED_REQUEST_SERVER_TIME_ENDPOINT_PATH)
    assert timeout_seconds == 1.0
    return httpx.Response(status_code, json={})


async def _invalid_json_response(url: str, timeout_seconds: float) -> httpx.Response:
    assert url.endswith(SIGNED_REQUEST_SERVER_TIME_ENDPOINT_PATH)
    assert timeout_seconds == 1.0
    return httpx.Response(200, text="not-json")


async def _server_time_response(
    url: str,
    timeout_seconds: float,
    *,
    server_time_ms: int,
) -> httpx.Response:
    assert url.endswith(SIGNED_REQUEST_SERVER_TIME_ENDPOINT_PATH)
    assert timeout_seconds == 1.0
    return httpx.Response(200, json={"serverTime": server_time_ms})


@pytest.mark.parametrize(
    ("scenario", "expected_status", "expected_http_status"),
    [
        ("blocked", ManualTestnetOrderAttemptStatus.BLOCKED, 403),
        ("timeout", ManualTestnetOrderAttemptStatus.TIMEOUT, 504),
        ("http_error", ManualTestnetOrderAttemptStatus.HTTP_ERROR, 502),
    ],
)
async def test_manual_testnet_order_place_preserves_typed_failures_when_audit_persist_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    expected_status: ManualTestnetOrderAttemptStatus,
    expected_http_status: int,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={
            "enabled": scenario != "blocked",
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 120.0,
        },
    )
    request = ManualLimitBuyOrderRequest(
        symbol="BTCUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity="0.00100000",
        price="25000.00",
    )

    def fail_persist(record: ManualTestnetOrderAuditRecord) -> None:
        del record
        raise OSError("disk full")

    monkeypatch.setattr(audits, "_persist", fail_persist)

    async def transport(
        url: str,
        headers: Mapping[str, str],
        timeout_seconds: float,
    ) -> httpx.Response:
        del headers, timeout_seconds
        if scenario == "timeout":
            raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("POST", url))
        return httpx.Response(503, json={})

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await place_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=transport,
        )

    assert exc_info.value.status_code == expected_http_status
    assert exc_info.value.audit_record.status is expected_status
    assert exc_info.value.audit_storage is not None
    assert exc_info.value.audit_storage["degraded"] is True
    assert "audit store persist failed" in cast(str, exc_info.value.audit_storage["reason"])
    latest_record = audits.latest_record()
    assert latest_record is not None
    assert latest_record.status is expected_status


async def test_manual_testnet_order_preview_success_reports_degraded_audit_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    def fail_persist(record: ManualTestnetOrderAuditRecord) -> None:
        del record
        raise OSError("disk full")

    monkeypatch.setattr(audits, "_persist", fail_persist)

    result = await preview_manual_limit_buy_order(
        settings,
        request=ManualLimitBuyOrderRequest(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity="0.00100000",
            price="25000.00",
        ),
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
    )

    assert result.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    assert result.audit_storage is not None
    assert result.audit_storage["degraded"] is True
    assert "audit store persist failed" in cast(str, result.audit_storage["reason"])
    latest_record = audits.latest_record()
    assert latest_record is not None
    assert latest_record.status is ManualTestnetOrderAttemptStatus.SUCCEEDED


def test_manual_testnet_order_proposal_repository_quarantines_corrupt_store(
    tmp_path: Path,
) -> None:
    proposal_path = tmp_path / "manual_testnet_order_proposals.json"
    proposal_path.write_text("{not-json", encoding="utf-8")

    repository = LocalManualTestnetOrderProposalRepository(proposal_path)

    storage = repository.storage_status()

    assert storage is not None
    assert storage["degraded"] is True
    assert storage["recovery_required"] is True
    assert storage["recovery_kind"] == "corrupt_store"
    assert storage["quarantine_path"] is not None
    assert proposal_path.exists() is False
    assert Path(cast(str, storage["quarantine_path"])).exists() is True
    assert repository.list_records() == ()


def test_manual_testnet_order_proposal_repository_persist_failure_rolls_back_and_marks_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proposal_path = tmp_path / "manual_testnet_order_proposals.json"
    repository = LocalManualTestnetOrderProposalRepository(proposal_path)
    proposal = ManualLimitBuyProposal(
        proposal_id="mtp-1",
        preview_digest="abcd" * 16,
        signal=ManualLimitBuySignal(
            signal_type="long_pullback",
            entry="25000.00",
            stop="24500.00",
            target="26000.00",
        ),
        request=ManualLimitBuyOrderRequest(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity="0.00100000",
            price="25000.00",
        ),
        created_at=datetime.now(UTC),
        expires_at=datetime.now(UTC),
    )

    def fail_persist() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(repository, "_persist", fail_persist)

    with pytest.raises(RuntimeError) as exc_info:
        repository.create(proposal)

    storage = repository.storage_status()
    marker_path = proposal_path.with_name(f"{proposal_path.name}.recovery.json")

    assert "failed closed during proposal preview" in str(exc_info.value)
    assert storage is not None
    assert storage["degraded"] is True
    assert storage["recovery_required"] is True
    assert storage["recovery_kind"] == "persist_failure"
    assert "proposal store persist failed: disk full" in cast(str, storage["reason"])
    assert repository.list_records() == ()
    assert marker_path.exists() is True


def test_manual_testnet_order_allowlist_approve_creates_active_entry_and_persists(
    tmp_path: Path,
) -> None:
    path = tmp_path / "manual_testnet_order_allowlist.json"
    repository = LocalManualTestnetOrderAllowlistRepository(path)

    entry = repository.approve(
        strategy="long_pullback",
        symbol="BTCUSDT",
        operator_label="operator-a",
        reason="Trusted pair after manual review",
    )

    assert entry.status is AllowlistStatus.ACTIVE
    assert entry.strategy == "long_pullback"
    assert entry.symbol == "BTCUSDT"
    assert entry.operator_label == "operator-a"
    assert entry.reason == "Trusted pair after manual review"
    assert entry.entry_id
    assert entry.created_at == entry.updated_at
    assert entry.revoked_at is None
    assert path.exists() is True
    reloaded = LocalManualTestnetOrderAllowlistRepository(path)
    assert reloaded.has_active("long_pullback", "BTCUSDT") is True


def test_manual_testnet_order_allowlist_has_active_flips_on_revoke(tmp_path: Path) -> None:
    path = tmp_path / "manual_testnet_order_allowlist.json"
    repository = LocalManualTestnetOrderAllowlistRepository(path)
    repository.approve(
        strategy="long_breakout",
        symbol="BTCUSDT",
        operator_label="operator-a",
        reason="Initial trust",
    )

    revoked = repository.revoke(
        strategy="long_breakout",
        symbol="BTCUSDT",
        operator_label="operator-b",
        reason="Operator retracted trust",
    )

    assert repository.has_active("long_breakout", "BTCUSDT") is False
    assert revoked.status is AllowlistStatus.REVOKED
    assert revoked.revoked_at is not None
    assert revoked.revocation_reason == "Operator retracted trust"
    reloaded = LocalManualTestnetOrderAllowlistRepository(path)
    assert reloaded.has_active("long_breakout", "BTCUSDT") is False


def test_manual_testnet_order_allowlist_list_entries_orders_most_recent_first(
    tmp_path: Path,
) -> None:
    repository = LocalManualTestnetOrderAllowlistRepository(tmp_path / "allowlist.json")
    first = repository.approve(
        strategy="long_pullback",
        symbol="BTCUSDT",
        operator_label="operator-a",
        reason="First trust",
    )
    second = repository.approve(
        strategy="long_breakout",
        symbol="BTCUSDT",
        operator_label="operator-a",
        reason="Second trust",
    )

    entries = repository.list_entries()

    assert entries[0].entry_id == second.entry_id
    assert entries[1].entry_id == first.entry_id
    assert all(isinstance(entry, AllowlistEntry) for entry in entries)


def test_manual_testnet_order_allowlist_revoke_unknown_pair_raises(tmp_path: Path) -> None:
    repository = LocalManualTestnetOrderAllowlistRepository(tmp_path / "allowlist.json")

    with pytest.raises(ValueError, match="allowlist entry not found"):
        repository.revoke(
            strategy="long_pullback",
            symbol="BTCUSDT",
            operator_label="operator-a",
            reason="Nothing to revoke",
        )


def test_manual_testnet_order_allowlist_quarantines_corrupt_store(tmp_path: Path) -> None:
    path = tmp_path / "manual_testnet_order_allowlist.json"
    path.write_text("{not-json", encoding="utf-8")

    repository = LocalManualTestnetOrderAllowlistRepository(path)
    storage = repository.storage_status()

    assert repository.list_entries() == ()
    assert storage is not None
    assert storage == {
        "storage_path_configured": True,
        "storage_path": str(path),
        "degraded": True,
        "reason": cast(str, storage["reason"]),
        "recovery_required": True,
        "recovery_kind": "corrupt_store",
        "recovery_reason": cast(str, storage["recovery_reason"]),
        "quarantine_path": cast(str, storage["quarantine_path"]),
        "fallback_sink_path": None,
        "record_count": 0,
    }
    assert "allowlist store load failed" in cast(str, storage["reason"])
    assert "operator review required" in cast(str, storage["recovery_reason"])
    assert Path(cast(str, storage["quarantine_path"])).exists()
    assert path.exists() is False
    entry = repository.approve(
        strategy="long_pullback",
        symbol="BTCUSDT",
        operator_label="operator-a",
        reason="Still usable after quarantine",
    )
    assert entry.status is AllowlistStatus.ACTIVE


def test_manual_testnet_order_allowlist_mutations_invoke_audit_sink(tmp_path: Path) -> None:
    path = tmp_path / "manual_testnet_order_allowlist.json"
    recorded: list[tuple[str, AllowlistEntry, str]] = []

    def audit_sink(operation: str, entry: AllowlistEntry, operator_label: str) -> None:
        recorded.append((operation, entry, operator_label))

    repository = LocalManualTestnetOrderAllowlistRepository(path, audit_sink=audit_sink)
    repository.approve(
        strategy="long_pullback",
        symbol="BTCUSDT",
        operator_label="operator-a",
        reason="Trust after review",
    )
    repository.revoke(
        strategy="long_pullback",
        symbol="BTCUSDT",
        operator_label="operator-b",
        reason="Retract trust",
    )

    assert [
        (operation, entry.strategy, operator_label)
        for operation, entry, operator_label in recorded
    ] == [
        ("approve", "long_pullback", "operator-a"),
        ("revoke", "long_pullback", "operator-b"),
    ]
    assert all(entry.operator_label in {"operator-a", "operator-b"} for _, entry, _ in recorded)


def test_manual_testnet_order_allowlist_approve_is_idempotent_for_active_pair(
    tmp_path: Path,
) -> None:
    path = tmp_path / "manual_testnet_order_allowlist.json"
    repository = LocalManualTestnetOrderAllowlistRepository(path)

    first = repository.approve(
        strategy="long_pullback",
        symbol="BTCUSDT",
        operator_label="operator-a",
        reason="Trust after review",
    )
    second = repository.approve(
        strategy="long_pullback",
        symbol="BTCUSDT",
        operator_label="operator-b",
        reason="Repeated approval must not duplicate the active pair",
    )
    reloaded = LocalManualTestnetOrderAllowlistRepository(path)

    assert second.entry_id == first.entry_id
    assert repository.has_active("long_pullback", "BTCUSDT") is True
    assert len(repository.list_entries()) == 1
    assert len(reloaded.list_entries()) == 1
    assert reloaded.list_entries()[0].status is AllowlistStatus.ACTIVE


def test_manual_testnet_order_allowlist_revoke_clears_duplicate_active_entries(
    tmp_path: Path,
) -> None:
    path = tmp_path / "manual_testnet_order_allowlist.json"
    path.write_text(
        json.dumps(
            [
                {
                    "entry_id": "entry-2",
                    "strategy": "long_pullback",
                    "symbol": "BTCUSDT",
                    "status": "active",
                    "operator_label": "operator-b",
                    "reason": "duplicate",
                    "created_at": "2026-08-01T00:01:00+00:00",
                    "updated_at": "2026-08-01T00:01:00+00:00",
                    "revoked_at": None,
                    "revocation_reason": None,
                },
                {
                    "entry_id": "entry-1",
                    "strategy": "long_pullback",
                    "symbol": "BTCUSDT",
                    "status": "active",
                    "operator_label": "operator-a",
                    "reason": "original",
                    "created_at": "2026-08-01T00:00:00+00:00",
                    "updated_at": "2026-08-01T00:00:00+00:00",
                    "revoked_at": None,
                    "revocation_reason": None,
                },
            ],
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    repository = LocalManualTestnetOrderAllowlistRepository(path)

    revoked = repository.revoke(
        strategy="long_pullback",
        symbol="BTCUSDT",
        operator_label="operator-c",
        reason="Retract trust",
    )

    assert revoked.status is AllowlistStatus.REVOKED
    assert repository.has_active("long_pullback", "BTCUSDT") is False
    assert all(entry.status is AllowlistStatus.REVOKED for entry in repository.list_entries())


def test_manual_testnet_order_allowlist_approve_rolls_back_in_memory_on_persist_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "manual_testnet_order_allowlist.json"
    repository = LocalManualTestnetOrderAllowlistRepository(path)

    def fail_replace(source: str | bytes | Path, destination: str | bytes | Path) -> None:
        del source, destination
        raise OSError("disk full")

    monkeypatch.setattr("trade_bot.operations.allowlist.os.replace", fail_replace)

    with pytest.raises(OSError, match="disk full"):
        repository.approve(
            strategy="long_pullback",
            symbol="BTCUSDT",
            operator_label="operator-a",
            reason="Trust after review",
        )

    assert repository.list_entries() == ()
    assert repository.has_active("long_pullback", "BTCUSDT") is False
    assert path.exists() is False


def test_manual_testnet_order_allowlist_revoke_restores_active_state_on_persist_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "manual_testnet_order_allowlist.json"
    repository = LocalManualTestnetOrderAllowlistRepository(path)
    approved = repository.approve(
        strategy="long_pullback",
        symbol="BTCUSDT",
        operator_label="operator-a",
        reason="Trust after review",
    )

    def fail_replace(source: str | bytes | Path, destination: str | bytes | Path) -> None:
        del source, destination
        raise OSError("disk full")

    monkeypatch.setattr("trade_bot.operations.allowlist.os.replace", fail_replace)

    with pytest.raises(OSError, match="disk full"):
        repository.revoke(
            strategy="long_pullback",
            symbol="BTCUSDT",
            operator_label="operator-b",
            reason="Retract trust",
        )

    active_entries = [
        entry
        for entry in repository.list_entries()
        if entry.strategy == "long_pullback" and entry.symbol == "BTCUSDT"
    ]

    assert repository.has_active("long_pullback", "BTCUSDT") is True
    assert len(active_entries) == 1
    assert active_entries[0].status is AllowlistStatus.ACTIVE
    assert active_entries[0].entry_id == approved.entry_id
    assert active_entries[0].revoked_at is None
    reloaded_repository = LocalManualTestnetOrderAllowlistRepository(path)
    assert reloaded_repository.has_active("long_pullback", "BTCUSDT") is True


def test_manual_testnet_order_allowlist_quarantines_missing_required_keys(tmp_path: Path) -> None:
    path = tmp_path / "manual_testnet_order_allowlist.json"
    path.write_text(
        json.dumps(
            [
                {
                    "entry_id": "missing-symbol",
                    "strategy": "long_pullback",
                    "status": "active",
                    "operator_label": "operator-a",
                    "reason": "broken payload",
                    "created_at": "2026-08-01T00:00:00+00:00",
                    "updated_at": "2026-08-01T00:00:00+00:00",
                }
            ],
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    repository = LocalManualTestnetOrderAllowlistRepository(path)
    storage = repository.storage_status()

    assert repository.list_entries() == ()
    assert storage is not None
    assert storage["degraded"] is True
    assert storage["recovery_kind"] == "corrupt_store"
    assert Path(cast(str, storage["quarantine_path"])).exists()
    assert path.exists() is False


async def test_manual_testnet_order_allowlist_approved_pair_auto_executes_without_confirm(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    allowlist = LocalManualTestnetOrderAllowlistRepository(tmp_path / "allowlist.json")
    allowlist.approve(
        strategy="long_pullback",
        symbol="BTCUSDT",
        operator_label="operator-a",
        reason="Trusted pair",
    )
    proposals = LocalManualTestnetOrderProposalRepository(tmp_path / "proposals.json")
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="binance-key-must-not-be-used",
        binance_api_secret="binance-secret-must-not-be-used",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport_calls: list[str] = []

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del timeout_seconds
        assert headers == {"X-MBX-APIKEY": "placeholder-key"}
        transport_calls.append(url)
        return httpx.Response(
            200,
            json={
                "symbol": "BTCUSDT",
                "orderId": 987654321,
                "clientOrderId": "auto-execute-canary-1",
                "transactTime": 1760000000000,
                "status": "NEW",
            },
        )

    result = await propose_manual_limit_buy_signal_preview(
        settings,
        signal=ManualLimitBuySignal(
            signal_type="long_pullback",
            entry="25000.00",
            stop="24500.00",
            target="26000.00",
        ),
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        proposals=proposals,
        allowlist=allowlist,
        transport=success_transport,
    )

    assert result["proposal_kind"] == "manual_testnet_limit_buy_signal_preview_auto_executed"
    assert result["result_kind"] == "manual_testnet_limit_buy_place"
    order = cast(dict[str, object], result["order"])
    assert order["exchange_order_id"] == 987654321
    metadata = cast(dict[str, object], result["metadata"])
    assert metadata["allowlist_auto_executed"] is True
    assert metadata["automated_placement"] is True
    assert metadata["strategy"] == "long_pullback"
    assert len(transport_calls) == 1
    assert proposals.list_records() == ()
    latest = audits.latest_record()
    assert latest is not None
    assert latest.operation == "manual_limit_buy_place"
    assert latest.status is ManualTestnetOrderAttemptStatus.SUCCEEDED


async def test_manual_testnet_order_allowlist_unapproved_pair_still_requires_confirm(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    allowlist = LocalManualTestnetOrderAllowlistRepository(tmp_path / "allowlist.json")
    proposals = LocalManualTestnetOrderProposalRepository(tmp_path / "proposals.json")
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport_called = False

    async def transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        nonlocal transport_called
        del url, headers, timeout_seconds
        transport_called = True
        return httpx.Response(200, json={})

    result = await propose_manual_limit_buy_signal_preview(
        settings,
        signal=ManualLimitBuySignal(
            signal_type="long_pullback",
            entry="25000.00",
            stop="24500.00",
            target="26000.00",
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

    assert result["proposal_kind"] == "manual_testnet_limit_buy_signal_preview_proposal"
    assert cast(dict[str, object], result["proposal"])["requires_explicit_confirmation"] is True
    assert transport_called is False
    assert len(proposals.list_records()) == 1


async def test_manual_testnet_order_direct_place_blocked_for_unapproved_pair(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    allowlist = LocalManualTestnetOrderAllowlistRepository(tmp_path / "allowlist.json")
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport_called = False

    async def transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        nonlocal transport_called
        del url, headers, timeout_seconds
        transport_called = True
        return httpx.Response(200, json={})

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await place_manual_limit_buy_order(
            settings,
            request=ManualLimitBuyOrderRequest(
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                quantity="0.00100000",
                price="25000.00",
            ),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            allowlist=allowlist,
            strategy="long_pullback",
            transport=transport,
        )

    assert exc_info.value.status_code == 403
    assert "requires preview and explicit confirmation" in str(exc_info.value)
    assert transport_called is False
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.BLOCKED
    assert latest.operation == "manual_limit_buy_place"


async def test_manual_testnet_order_allowlist_revoked_pair_requires_confirm_again(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    allowlist = LocalManualTestnetOrderAllowlistRepository(tmp_path / "allowlist.json")
    allowlist.approve(
        strategy="long_breakout",
        symbol="BTCUSDT",
        operator_label="operator-a",
        reason="Trusted pair",
    )
    allowlist.revoke(
        strategy="long_breakout",
        symbol="BTCUSDT",
        operator_label="operator-b",
        reason="Retract trust",
    )
    proposals = LocalManualTestnetOrderProposalRepository(tmp_path / "proposals.json")
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport_called = False

    async def transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        nonlocal transport_called
        del url, headers, timeout_seconds
        transport_called = True
        return httpx.Response(200, json={})

    result = await propose_manual_limit_buy_signal_preview(
        settings,
        signal=ManualLimitBuySignal(
            signal_type="long_breakout",
            entry="25000.00",
            stop="24500.00",
            target="26000.00",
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

    assert result["proposal_kind"] == "manual_testnet_limit_buy_signal_preview_proposal"
    assert cast(dict[str, object], result["proposal"])["requires_explicit_confirmation"] is True
    assert transport_called is False
    assert allowlist.has_active("long_breakout", "BTCUSDT") is False


async def test_manual_testnet_order_confirmed_placement_grants_allowlist_trust(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    allowlist = LocalManualTestnetOrderAllowlistRepository(tmp_path / "allowlist.json")
    proposals = LocalManualTestnetOrderProposalRepository(tmp_path / "proposals.json")
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="binance-key-must-not-be-used",
        binance_api_secret="binance-secret-must-not-be-used",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    signal = ManualLimitBuySignal(
        signal_type="long_pullback",
        entry="25000.00",
        stop="24500.00",
        target="26000.00",
    )
    created_at = datetime.now(UTC)
    request, _ = plan_manual_limit_buy_signal_preview(signal, created_at=created_at)
    proposal_result = await propose_manual_limit_buy_signal_preview(
        settings,
        signal=signal,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        proposals=proposals,
        allowlist=allowlist,
    )
    proposal_id = str(cast(dict[str, object], proposal_result["proposal"])["proposal_id"])
    transport_called = False

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        nonlocal transport_called
        del timeout_seconds
        assert headers == {"X-MBX-APIKEY": "placeholder-key"}
        transport_called = True
        return httpx.Response(
            200,
            json={
                "symbol": "BTCUSDT",
                "orderId": 555666777,
                "clientOrderId": "confirm-trust-canary-1",
                "transactTime": 1760000000000,
                "status": "NEW",
            },
        )

    result = await confirm_manual_limit_buy_signal_preview(
        settings,
        proposal_id=proposal_id,
        request=request,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        proposals=proposals,
        allowlist=allowlist,
        transport=success_transport,
    )

    assert result.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    assert transport_called is True
    assert allowlist.has_active("long_pullback", "BTCUSDT") is True
    records = audits.list_records()
    place_record = next(
        record for record in records if record.operation == "manual_limit_buy_place"
    )
    assert place_record.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    approve_record = next(
        record
        for record in records
        if record.operation == "manual_testnet_order_allowlist_approve"
    )
    assert approve_record.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    approve_metadata = approve_record.response_metadata
    assert approve_metadata is not None
    assert approve_metadata["operator_label"] == "confirmed-preview-placement"


async def test_manual_testnet_order_persist_failure_writes_durable_fallback_and_marker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    def fail_persist(record: ManualTestnetOrderAuditRecord) -> None:
        del record
        raise OSError("disk full")

    monkeypatch.setattr(audits, "_persist", fail_persist)

    result = await preview_manual_limit_buy_order(
        settings,
        request=ManualLimitBuyOrderRequest(
            symbol="BTCUSDT",
            side="BUY",
            order_type="LIMIT",
            quantity="0.00100000",
            price="25000.00",
        ),
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
    )

    storage = result.audit_storage
    assert storage is not None
    assert storage["degraded"] is True
    assert storage["recovery_required"] is True
    assert storage["recovery_kind"] == "persist_failure"
    assert "audit store persist failed" in cast(str, storage["reason"])
    assert "record captured in fallback sink" in cast(str, storage["recovery_reason"])
    fallback_sink_path = Path(cast(str, storage["fallback_sink_path"]))
    assert fallback_sink_path.exists() is True
    assert '"audit_id": "' in fallback_sink_path.read_text(encoding="utf-8")

    reloaded_repository = LocalManualTestnetOrderAuditRepository(
        tmp_path / "manual_testnet_order_audit.jsonl"
    )
    reloaded_storage = reloaded_repository.storage_status()
    reloaded_latest = reloaded_repository.latest_record()

    assert reloaded_storage is not None
    assert reloaded_storage["degraded"] is True
    assert reloaded_storage["recovery_required"] is True
    assert reloaded_storage["recovery_kind"] == "persist_failure"
    assert reloaded_storage["fallback_sink_path"] == str(fallback_sink_path)
    assert reloaded_storage["record_count"] == 1
    assert reloaded_latest is not None
    assert reloaded_latest.audit_id == result.audit_record.audit_id
    assert reloaded_latest.status is ManualTestnetOrderAttemptStatus.SUCCEEDED


def test_manual_testnet_order_persist_failure_artifacts_clear_after_successful_recovery(
    tmp_path: Path,
) -> None:
    audit_path = tmp_path / "manual_testnet_order_audit.jsonl"
    fallback_path = audit_path.with_name(f"{audit_path.name}.persist-failures.jsonl")
    marker_path = audit_path.with_name(f"{audit_path.name}.recovery.json")
    record = ManualTestnetOrderAuditRecord(
        audit_id="manual-order-recovered-1",
        phase="phase_40_manual_testnet_order_lifecycle_mvp",
        record_kind="binance_spot_testnet_manual_order_lifecycle",
        operation="manual_limit_buy_preview",
        endpoint_host="testnet.binance.vision",
        endpoint_path="/api/v3/order",
        execution_mode="testnet",
        status=ManualTestnetOrderAttemptStatus.SUCCEEDED,
        reason="success",
        manual_testnet_order_runtime_enabled=True,
        authenticated_read_only_gate_ready=True,
        authenticated_transport_boundary_ready=True,
        authenticated_transport_runtime_gate_ready=True,
        authenticated_runtime_preflight_ready=True,
        pre_testnet_ready=True,
        runtime_testnet_ready=True,
        operational_pause_active=False,
        runtime_exchange_enabled=False,
        credential_values_used=False,
        signing_used=False,
        timeout_seconds=1.0,
        minimum_interval_seconds=120.0,
        recv_window_ms=3000,
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
        duration_ms=1,
    )
    fallback_path.write_text(
        json.dumps(manual_testnet_order_audit_record_to_dict(record), sort_keys=True) + "\n",
        encoding="utf-8",
    )
    recovery_reason = (
        "audit store persist failed previously; "
        f"1 record(s) remain in fallback sink {fallback_path}; "
        "operator review required"
    )
    marker_path.write_text(
        json.dumps(
            {
                "recovery_required": True,
                "recovery_kind": "persist_failure",
                "recovery_reason": recovery_reason,
                "quarantine_path": None,
                "fallback_sink_path": str(fallback_path),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    repository = LocalManualTestnetOrderAuditRepository(audit_path)

    appended = repository.append(
        ManualTestnetOrderAuditRecord(
            audit_id="manual-order-recovered-2",
            phase="phase_40_manual_testnet_order_lifecycle_mvp",
            record_kind="binance_spot_testnet_manual_order_lifecycle",
            operation="manual_limit_buy_place",
            endpoint_host="testnet.binance.vision",
            endpoint_path="/api/v3/order",
            execution_mode="testnet",
            status=ManualTestnetOrderAttemptStatus.SUCCEEDED,
            reason="success",
            manual_testnet_order_runtime_enabled=True,
            authenticated_read_only_gate_ready=True,
            authenticated_transport_boundary_ready=True,
            authenticated_transport_runtime_gate_ready=True,
            authenticated_runtime_preflight_ready=True,
            pre_testnet_ready=True,
            runtime_testnet_ready=True,
            operational_pause_active=False,
            runtime_exchange_enabled=False,
            credential_values_used=True,
            signing_used=True,
            timeout_seconds=1.0,
            minimum_interval_seconds=120.0,
            recv_window_ms=3000,
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
            duration_ms=1,
        )
    )

    storage = repository.storage_status()
    persisted = LocalManualTestnetOrderAuditRepository(audit_path)

    assert appended.audit_id == "manual-order-recovered-2"
    assert storage is not None
    assert storage["degraded"] is False
    assert storage["recovery_required"] is False
    assert storage["recovery_kind"] is None
    assert storage["fallback_sink_path"] is None
    assert marker_path.exists() is False
    assert fallback_path.exists() is False
    assert len(persisted.list_records()) == 2


@pytest.mark.parametrize(
    ("lookup", "expected_message"),
    [
        (
            ManualTestnetOrderLookup(),
            "requires exactly one of order_id or client_order_id",
        ),
        (
            ManualTestnetOrderLookup(order_id="0"),
            "order_id must be a positive integer string",
        ),
        (
            ManualTestnetOrderLookup(client_order_id="bad id"),
            "client_order_id is invalid",
        ),
    ],
)
async def test_manual_testnet_order_lookup_rejects_invalid_inputs(
    tmp_path: Path,
    lookup: ManualTestnetOrderLookup,
    expected_message: str,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await fetch_manual_order_status(
            settings,
            lookup=lookup,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
        )

    assert exc_info.value.status_code == 422
    assert expected_message in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.BLOCKED


async def test_manual_testnet_order_status_success_is_sanitized(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        assert url.startswith("https://testnet.binance.vision/api/v3/order?")
        assert "orderId=123456789" in url
        assert "recvWindow=3000" in url
        assert "signature=" in url
        assert headers == {"X-MBX-APIKEY": "placeholder-key"}
        assert timeout_seconds == 1.0
        return httpx.Response(
            200,
            json={
                "symbol": "BTCUSDT",
                "orderId": 123456789,
                "clientOrderId": "fetch-canary-1",
                "price": "25000.00",
                "origQty": "0.00100000",
                "executedQty": "0.00000000",
                "cummulativeQuoteQty": "0.00000000",
                "status": "NEW",
                "type": "LIMIT",
                "side": "BUY",
                "timeInForce": "GTC",
                "updateTime": 1760000000000,
            },
        )

    result = await fetch_manual_order_status(
        settings,
        lookup=ManualTestnetOrderLookup(order_id="123456789"),
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        transport=success_transport,
    )

    assert result.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    assert result.payload["result_kind"] == "manual_testnet_order_status"
    order = cast(dict[str, object], result.payload["order"])
    assert order["symbol"] == "BTCUSDT"
    assert order["exchange_order_id"] == 123456789
    assert order["client_order_id"] == "fetch-canary-1"
    assert order["exchange_status"] == "NEW"
    assert order["lookup"] == {"order_id": "123456789", "client_order_id": None}
    bounded_text = json.dumps(result.payload).lower()
    assert "signature" not in bounded_text
    assert "x-mbx-apikey" not in bounded_text
    assert "placeholder-secret" not in bounded_text


async def test_manual_testnet_open_orders_list_stays_bounded_to_btcusdt(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        assert url.startswith("https://testnet.binance.vision/api/v3/openOrders?")
        assert "symbol=BTCUSDT" in url
        assert "recvWindow=3000" in url
        assert "signature=" in url
        assert headers == {"X-MBX-APIKEY": "placeholder-key"}
        assert timeout_seconds == 1.0
        return httpx.Response(
            200,
            json=[
                {
                    "symbol": "BTCUSDT",
                    "orderId": 111,
                    "clientOrderId": "btc-order-1",
                    "price": "25000.00",
                    "origQty": "0.00100000",
                    "executedQty": "0.00000000",
                    "status": "NEW",
                    "type": "LIMIT",
                    "side": "BUY",
                    "timeInForce": "GTC",
                },
                {
                    "symbol": "ETHUSDT",
                    "orderId": 222,
                    "clientOrderId": "eth-order-should-not-surface",
                    "status": "NEW",
                },
            ],
        )

    async def server_time_transport(url: str, timeout_seconds: float) -> httpx.Response:
        assert url.endswith(SIGNED_REQUEST_SERVER_TIME_ENDPOINT_PATH)
        assert timeout_seconds == 1.0
        return httpx.Response(200, json={"serverTime": 1760000000000})

    result = await list_manual_open_orders(
        settings,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        transport=success_transport,
        server_time_transport=server_time_transport,
    )

    assert result.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    assert result.payload["result_kind"] == "manual_testnet_open_orders"
    assert result.payload["symbol"] == "BTCUSDT"
    open_orders = cast(list[dict[str, object]], result.payload["open_orders"])
    assert len(open_orders) == 1
    assert open_orders[0]["symbol"] == "BTCUSDT"
    assert open_orders[0]["exchange_order_id"] == 111
    payload_text = json.dumps(result.payload).lower()
    assert "ethusdt" not in payload_text
    assert "signature" not in payload_text


@pytest.mark.parametrize(
    ("scenario", "transport", "expected_status", "expected_http_status"),
    [
        (
            "auth_failure",
            lambda url, headers, timeout_seconds: httpx.Response(
                401,
                json={"code": -1022, "msg": "invalid signature"},
            ),
            ManualTestnetOrderAttemptStatus.AUTH_FAILURE,
            502,
        ),
        (
            "http_error",
            lambda url, headers, timeout_seconds: httpx.Response(503, json={"code": -1000}),
            ManualTestnetOrderAttemptStatus.HTTP_ERROR,
            502,
        ),
    ],
)
async def test_manual_testnet_order_status_preserves_http_failures(
    tmp_path: Path,
    scenario: str,
    transport: Callable[[str, Mapping[str, str], float], httpx.Response],
    expected_status: ManualTestnetOrderAttemptStatus,
    expected_http_status: int,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def wrapped_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        return transport(url, headers, timeout_seconds)

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await fetch_manual_order_status(
            settings,
            lookup=ManualTestnetOrderLookup(order_id="123456789"),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=wrapped_transport,
        )

    assert scenario
    assert exc_info.value.status_code == expected_http_status
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is expected_status


async def test_manual_testnet_order_cancel_handles_timeout_network_and_success(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def timeout_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("DELETE", url))

    with pytest.raises(ManualTestnetOrderRuntimeError) as timeout_exc:
        await cancel_manual_order(
            settings,
            lookup=ManualTestnetOrderLookup(client_order_id="cancel-canary-1"),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=timeout_transport,
        )

    assert timeout_exc.value.status_code == 504
    latest_timeout = audits.latest_record()
    assert latest_timeout is not None
    assert latest_timeout.status is ManualTestnetOrderAttemptStatus.TIMEOUT

    network_audits = LocalManualTestnetOrderAuditRepository(
        tmp_path / "manual_cancel_network.jsonl"
    )

    async def network_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        raise httpx.ConnectError("simulated network error", request=httpx.Request("DELETE", url))

    with pytest.raises(ManualTestnetOrderRuntimeError) as network_exc:
        await cancel_manual_order(
            settings,
            lookup=ManualTestnetOrderLookup(client_order_id="cancel-canary-1"),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=network_audits,
            transport=network_transport,
        )

    assert network_exc.value.status_code == 502
    latest_network = network_audits.latest_record()
    assert latest_network is not None
    assert latest_network.status is ManualTestnetOrderAttemptStatus.NETWORK_ERROR

    success_audits = LocalManualTestnetOrderAuditRepository(
        tmp_path / "manual_cancel_success.jsonl"
    )

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        assert url.startswith("https://testnet.binance.vision/api/v3/order?")
        assert "origClientOrderId=cancel-canary-1" in url
        assert headers == {"X-MBX-APIKEY": "placeholder-key"}
        assert timeout_seconds == 1.0
        return httpx.Response(
            200,
            json={
                "symbol": "BTCUSDT",
                "orderId": 555,
                "clientOrderId": "cancel-canary-1",
                "price": "25000.00",
                "origQty": "0.00100000",
                "executedQty": "0.00000000",
                "status": "CANCELED",
                "type": "LIMIT",
                "side": "BUY",
                "timeInForce": "GTC",
                "transactTime": 1760000000000,
            },
        )

    result = await cancel_manual_order(
        settings,
        lookup=ManualTestnetOrderLookup(client_order_id="cancel-canary-1"),
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=success_audits,
        transport=success_transport,
    )

    assert result.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    assert result.payload["result_kind"] == "manual_testnet_order_cancel"
    assert cast(dict[str, object], result.payload["order"])["exchange_status"] == "CANCELED"


@pytest.mark.parametrize(
    ("operation", "transport_factory"),
    [
        (
            "fetch",
            lambda: (
                fetch_manual_order_status,
                ManualTestnetOrderLookup(order_id="123456789"),
                lambda: httpx.Response(
                    200,
                    json={
                        "symbol": "BTCUSDT",
                        "orderId": 123456789,
                        "clientOrderId": "paused-fetch-1",
                        "status": "NEW",
                        "type": "LIMIT",
                        "side": "BUY",
                        "timeInForce": "GTC",
                    },
                ),
            ),
        ),
        (
            "open_orders",
            lambda: (
                list_manual_open_orders,
                None,
                lambda: httpx.Response(
                    200,
                    json=[
                        {
                            "symbol": "BTCUSDT",
                            "orderId": 123456789,
                            "clientOrderId": "paused-open-orders-1",
                            "status": "NEW",
                            "type": "LIMIT",
                            "side": "BUY",
                            "timeInForce": "GTC",
                        }
                    ],
                ),
            ),
        ),
        (
            "cancel",
            lambda: (
                cancel_manual_order,
                ManualTestnetOrderLookup(client_order_id="paused-cancel-1"),
                lambda: httpx.Response(
                    200,
                    json={
                        "symbol": "BTCUSDT",
                        "orderId": 123456789,
                        "clientOrderId": "paused-cancel-1",
                        "status": "CANCELED",
                        "type": "LIMIT",
                        "side": "BUY",
                        "timeInForce": "GTC",
                    },
                ),
            ),
        ),
    ],
)
async def test_manual_testnet_lifecycle_recovery_operations_are_allowed_during_pause(
    tmp_path: Path,
    operation: str,
    transport_factory: Callable[
        [],
        tuple[
            Callable[..., object],
            ManualTestnetOrderLookup | None,
            Callable[[], httpx.Response],
        ],
    ],
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    pause.pause(reason="Investigate remote order state", operator_label="operator-a")
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    _runner, lookup, success_response = transport_factory()

    async def success_transport(
        url: str,
        headers: Mapping[str, str],
        timeout_seconds: float,
    ) -> httpx.Response:
        del url, headers, timeout_seconds
        return success_response()

    if operation == "fetch":
        result = await fetch_manual_order_status(
            settings,
            lookup=cast(ManualTestnetOrderLookup, lookup),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=success_transport,
        )
    elif operation == "open_orders":
        result = await list_manual_open_orders(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=success_transport,
        )
    else:
        result = await cancel_manual_order(
            settings,
            lookup=cast(ManualTestnetOrderLookup, lookup),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=success_transport,
        )

    assert result.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    assert result.audit_record.operational_pause_active is True
    assert result.audit_record.recovery_mode_active is True
    assert result.audit_record.recovery_mode_reason == (
        "Operational pause recovery mode: Investigate remote order state"
    )


async def test_manual_testnet_order_place_stays_blocked_during_pause(tmp_path: Path) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    pause.pause(reason="Contain incident", operator_label="operator-a")
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await place_manual_limit_buy_order(
            settings,
            request=ManualLimitBuyOrderRequest(
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                quantity="0.00100000",
                price="25000.00",
            ),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
        )

    assert exc_info.value.status_code == 403
    assert str(exc_info.value) == "Operational pause is active"
    assert exc_info.value.audit_record.recovery_mode_active is False


@pytest.mark.parametrize(
    ("operation", "failure_kind"),
    [
        ("fetch", "timeout"),
        ("fetch", "network"),
        ("fetch", "auth"),
        ("fetch", "http"),
        ("open_orders", "timeout"),
        ("open_orders", "network"),
        ("open_orders", "auth"),
        ("open_orders", "http"),
        ("cancel", "timeout"),
        ("cancel", "network"),
        ("cancel", "auth"),
        ("cancel", "http"),
    ],
)
async def test_manual_testnet_lifecycle_failure_does_not_rate_limit_immediate_retry(
    tmp_path: Path,
    operation: str,
    failure_kind: str,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 120.0,
        },
    )
    lookup = ManualTestnetOrderLookup(order_id="123456789")
    cancel_lookup = ManualTestnetOrderLookup(client_order_id="retry-cancel-1")

    async def failing_transport(
        url: str,
        headers: Mapping[str, str],
        timeout_seconds: float,
    ) -> httpx.Response:
        del headers, timeout_seconds
        if failure_kind == "timeout":
            raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("GET", url))
        if failure_kind == "network":
            raise httpx.ConnectError("simulated network error", request=httpx.Request("GET", url))
        if failure_kind == "auth":
            return httpx.Response(401, json={"code": -1022, "msg": "invalid signature"})
        return httpx.Response(503, json={"code": -1000})

    async def success_transport(
        url: str,
        headers: Mapping[str, str],
        timeout_seconds: float,
    ) -> httpx.Response:
        del url, headers, timeout_seconds
        if operation == "open_orders":
            return httpx.Response(
                200,
                json=[
                    {
                        "symbol": "BTCUSDT",
                        "orderId": 123456789,
                        "clientOrderId": "retry-open-orders-1",
                        "status": "NEW",
                        "type": "LIMIT",
                        "side": "BUY",
                        "timeInForce": "GTC",
                    }
                ],
            )
        return httpx.Response(
            200,
            json={
                "symbol": "BTCUSDT",
                "orderId": 123456789,
                "clientOrderId": "retry-order-1",
                "status": "CANCELED" if operation == "cancel" else "NEW",
                "type": "LIMIT",
                "side": "BUY",
                "timeInForce": "GTC",
            },
        )

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        if operation == "fetch":
            await fetch_manual_order_status(
                settings,
                lookup=lookup,
                approvals=approvals,
                artifact_reviews=artifact_reviews,
                runs=runs,
                pause=pause,
                audits=audits,
                transport=failing_transport,
            )
        elif operation == "open_orders":
            await list_manual_open_orders(
                settings,
                approvals=approvals,
                artifact_reviews=artifact_reviews,
                runs=runs,
                pause=pause,
                audits=audits,
                transport=failing_transport,
            )
        else:
            await cancel_manual_order(
                settings,
                lookup=cancel_lookup,
                approvals=approvals,
                artifact_reviews=artifact_reviews,
                runs=runs,
                pause=pause,
                audits=audits,
                transport=failing_transport,
            )

    assert exc_info.value.audit_record.status is not ManualTestnetOrderAttemptStatus.RATE_LIMITED

    if operation == "fetch":
        result = await fetch_manual_order_status(
            settings,
            lookup=lookup,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=success_transport,
        )
    elif operation == "open_orders":
        result = await list_manual_open_orders(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=success_transport,
        )
    else:
        result = await cancel_manual_order(
            settings,
            lookup=cancel_lookup,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            transport=success_transport,
        )

    assert result.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    assert audits.list_records()[-2].status is not ManualTestnetOrderAttemptStatus.RATE_LIMITED


def test_manual_testnet_signal_preview_planner_stays_bounded_to_limit_buy_only() -> None:
    request, metadata = plan_manual_limit_buy_signal_preview(
        ManualLimitBuySignal(
            signal_type="long_pullback",
            entry="25000.12990000",
            stop="24500.00000000",
            target="26000.00000000",
            timeframe="1h",
            client_order_id="signal-canary-1",
        ),
        created_at=datetime(2026, 8, 1, 0, 0, tzinfo=UTC),
    )

    assert request.symbol == "BTCUSDT"
    assert request.side == "BUY"
    assert request.order_type == "LIMIT"
    assert request.price == "25000.12"
    assert request.quantity == "0.00099999"
    assert request.client_order_id == "signal-canary-1"
    assert metadata == {
        "signal_type": "long_pullback",
        "timeframe": "1h",
        "entry": "25000.12990000",
        "stop": "24500.00000000",
        "target": "26000.00000000",
        "risk_reward_ratio": "2.00",
        "max_notional": f"{MANUAL_TESTNET_SIGNAL_PREVIEW_MAX_NOTIONAL:.2f}",
        "created_at": "2026-08-01T00:00:00Z",
    }


@pytest.mark.parametrize(
    "signal",
    [
        ManualLimitBuySignal(
            signal_type="short_breakdown",
            entry="25000.00",
            stop="25500.00",
            target="24000.00",
        ),
        ManualLimitBuySignal(
            signal_type="long_pullback",
            entry="25000.00",
            stop="25000.00",
            target="26000.00",
        ),
        ManualLimitBuySignal(
            signal_type="long_breakout",
            entry="25000.00",
            stop="24500.00",
            target="24900.00",
        ),
    ],
)
def test_manual_testnet_signal_preview_planner_rejects_broader_or_invalid_signal_shapes(
    signal: ManualLimitBuySignal,
) -> None:
    with pytest.raises(ValueError):
        plan_manual_limit_buy_signal_preview(signal, created_at=datetime.now(UTC))


def _strategy_snapshot(timeframe: str, **overrides: object) -> TimeframeSnapshot:
    values: dict[str, object] = {
        "timeframe": timeframe,
        "current_index": 100,
        "close": Decimal("102050.00"),
        "high": Decimal("102120.00"),
        "low": Decimal("101900.00"),
        "ema_fast": Decimal("101980.00"),
        "ema_mid": Decimal("101600.00"),
        "ema_slow": Decimal("101100.00"),
        "atr": Decimal("180.00"),
        "adx": Decimal("25.00"),
        "plus_di": Decimal("29.00"),
        "minus_di": Decimal("13.00"),
        "structure": StructureClassification.BULLISH,
        "trend": TrendClassification.BULLISH,
        "break_of_structure": timeframe == "1h",
        "momentum": Decimal("2.00"),
        "previous_momentum": Decimal("1.00"),
        "nearest_support": Decimal("101900.00"),
        "nearest_resistance": Decimal("101980.00"),
        "last_swing_low": Decimal("101600.00"),
        "last_swing_high": Decimal("102200.00"),
        "closed": True,
        "wyckoff": "neutral",
    }
    values.update(overrides)
    return TimeframeSnapshot(**values)  # type: ignore[arg-type]


def test_strategy_signal_preview_returns_no_signal_reasoning_without_proposal() -> None:
    evaluation = evaluate_strategy_signal_preview(
        settings=Settings(
            execution_mode="testnet",
            # Regression baseline: 1h setup / 4h context (TFS-09).
            trading={"setup_timeframe": "1h"},
        ),
        input_payload=StrategySignalEvaluationInput(
            four_hour=_strategy_snapshot(BASELINE_CONTEXT_TIMEFRAME),
            one_hour=_strategy_snapshot(
                BASELINE_SETUP_TIMEFRAME,
                low=Decimal("102020.00"),
                ema_fast=Decimal("102100.00"),
                nearest_support=Decimal("101500.00"),
                nearest_resistance=Decimal("102500.00"),
            ),
        ),
        snapshot_source="operator_provided_snapshot",
        evaluated_at=datetime(2026, 8, 2, 0, 0, tzinfo=UTC),
    )

    assert evaluation.state == "no_signal"
    assert evaluation.proposal_created is False
    assert evaluation.proposal_payload is None
    assert evaluation.explanation["blocked_checks"]
    price_basis = cast(dict[str, object], evaluation.explanation["price_basis"])
    quantity_basis = cast(dict[str, object], evaluation.explanation["quantity_basis"])
    assert price_basis["entry_source"] == f"{BASELINE_SETUP_TIMEFRAME}.close"
    assert quantity_basis["preview_quantity"] is None


def test_strategy_signal_preview_requires_testnet_mode() -> None:
    with pytest.raises(StrategySignalPreviewError) as exc_info:
        evaluate_strategy_signal_preview(
            settings=Settings(execution_mode="paper"),
            input_payload=StrategySignalEvaluationInput(
                four_hour=_strategy_snapshot("4h"),
                one_hour=_strategy_snapshot("1h"),
            ),
            snapshot_source="operator_provided_snapshot",
            evaluated_at=datetime(2026, 8, 2, 0, 1, tzinfo=UTC),
        )
    assert exc_info.value.reason_code.value == "testnet_only"
    assert exc_info.value.status_code == 403


@pytest.mark.parametrize(
    ("setup_timeframe", "four_hour_timeframe", "one_hour_timeframe"),
    [
        # SI-1 (testnet-only) holds per mode, exactly as before the change.
        pytest.param("5m", "5m", "1h", id="5m_mode"),
        pytest.param("1h", "4h", "1h", id="1h_mode"),
        pytest.param("4h", "4h", "1d", id="4h_mode"),
    ],
)
def test_strategy_signal_preview_testnet_only_gate_holds_per_mode(
    setup_timeframe: str,
    four_hour_timeframe: str,
    one_hour_timeframe: str,
) -> None:
    with pytest.raises(StrategySignalPreviewError) as exc_info:
        evaluate_strategy_signal_preview(
            settings=Settings(
                execution_mode="paper",
                trading={"setup_timeframe": setup_timeframe},
            ),
            input_payload=StrategySignalEvaluationInput(
                four_hour=_strategy_snapshot(four_hour_timeframe),
                one_hour=_strategy_snapshot(one_hour_timeframe),
            ),
            snapshot_source="operator_provided_snapshot",
            evaluated_at=datetime(2026, 8, 2, 0, 1, tzinfo=UTC),
        )
    assert exc_info.value.reason_code.value == "testnet_only"
    assert exc_info.value.status_code == 403


@pytest.mark.parametrize(
    ("setup_timeframe",),
    [
        # SI-2 caps hold per mode: over-cap quantity is rejected exactly as
        # before the timeframe-selector change (5m boot included).
        pytest.param("5m", id="5m_mode"),
        pytest.param("1h", id="1h_mode"),
        pytest.param("4h", id="4h_mode"),
    ],
)
async def test_manual_testnet_order_rejects_over_cap_quantity_per_mode(
    tmp_path: Path,
    setup_timeframe: str,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
        trading={"setup_timeframe": setup_timeframe},
    )

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await preview_manual_limit_buy_order(
            settings,
            request=ManualLimitBuyOrderRequest(
                symbol="BTCUSDT",
                side="BUY",
                order_type="LIMIT",
                quantity="0.02000000",
                price="25000.00",
                client_order_id="over-cap-canary",
            ),
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
        )

    assert exc_info.value.status_code == 422
    assert "quantity exceeds the canary maximum" in str(exc_info.value)
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is ManualTestnetOrderAttemptStatus.BLOCKED


@pytest.mark.parametrize(
    ("setup_timeframe", "signal_timeframe"),
    [
        # SI-2 preview planner caps stay bounded per mode (5m boot included).
        pytest.param("5m", "5m", id="5m_mode"),
        pytest.param("1h", "1h", id="1h_mode"),
        pytest.param("4h", "4h", id="4h_mode"),
    ],
)
def test_manual_testnet_signal_preview_planner_stays_bounded_per_mode(
    setup_timeframe: str,
    signal_timeframe: str,
) -> None:
    request, metadata = plan_manual_limit_buy_signal_preview(
        ManualLimitBuySignal(
            signal_type="long_pullback",
            entry="2000.00000000",
            stop="1950.00000000",
            target="2100.00000000",
            timeframe=signal_timeframe,
            client_order_id=f"bounded-canary-{setup_timeframe}",
        ),
        created_at=datetime(2026, 8, 1, 0, 0, tzinfo=UTC),
    )

    assert request.quantity == "0.01000000"
    assert Decimal(request.quantity) <= Decimal("0.01000000")
    assert metadata["max_notional"] == "25.00"


def test_strategy_signal_preview_5m_mode_labels_entry_source_and_checks() -> None:
    """TFS-05: in 5m mode the setup is 5m, so the entry basis and the setup
    check labels must use the 5m timeframe (1h context accepted)."""
    evaluation = evaluate_strategy_signal_preview(
        settings=Settings(execution_mode="testnet", trading={"setup_timeframe": "5m"}),
        input_payload=StrategySignalEvaluationInput(
            # Slots keep storage names (D5): setup 5m in the four_hour slot,
            # context 1h in the one_hour slot.
            four_hour=_strategy_snapshot("5m"),
            one_hour=_strategy_snapshot("1h"),
        ),
        snapshot_source="operator_provided_snapshot",
        evaluated_at=datetime(2026, 8, 2, 0, 2, tzinfo=UTC),
    )

    price_basis = cast(dict[str, object], evaluation.explanation["price_basis"])
    assert price_basis["entry_source"] == "5m.close"
    passed_checks = cast(list[str], evaluation.strategy["passed_checks"])
    assert any(check == "1h candle is closed" for check in passed_checks)
    assert any(check == "5m candle is closed" for check in passed_checks)
    assert any(check == "5m momentum is improving" for check in passed_checks)


def test_strategy_signal_preview_creates_bounded_preview_metadata() -> None:
    evaluation = evaluate_strategy_signal_preview(
        settings=Settings(
            execution_mode="testnet",
            # Regression baseline: 1h setup / 4h context (TFS-09).
            trading={"setup_timeframe": "1h"},
        ),
        input_payload=StrategySignalEvaluationInput(
            four_hour=_strategy_snapshot(
                BASELINE_CONTEXT_TIMEFRAME,
                close=Decimal("102000.00"),
                high=Decimal("102500.00"),
                low=Decimal("100800.00"),
                ema_fast=Decimal("101200.00"),
                ema_mid=Decimal("100500.00"),
                ema_slow=Decimal("99200.00"),
                atr=Decimal("900.00"),
                adx=Decimal("28.00"),
                plus_di=Decimal("31.00"),
                minus_di=Decimal("14.00"),
            ),
            one_hour=_strategy_snapshot(BASELINE_SETUP_TIMEFRAME),
            equity=Decimal("900.00"),
        ),
        snapshot_source="operator_provided_snapshot",
        evaluated_at=datetime(2026, 8, 2, 0, 5, tzinfo=UTC),
    )

    assert evaluation.state == "preview_ready"
    assert evaluation.proposal_created is True
    assert evaluation.proposal_payload is not None
    preview = cast(dict[str, object], evaluation.proposal_payload["preview"])
    order = cast(dict[str, object], preview["order"])
    assert order["symbol"] == "BTCUSDT"
    assert order["side"] == "BUY"
    assert order["type"] == "LIMIT"
    assert order["time_in_force"] == "GTC"
    assert preview["automated_placement"] is False
    assert len(cast(list[str], evaluation.explanation["passed_checks"])) <= 20
    assert len(cast(list[str], evaluation.explanation["blocked_checks"])) <= 20


def test_strategy_signal_repository_reuses_latest_operator_snapshot(tmp_path: Path) -> None:
    repository = LocalStrategySignalRepository(tmp_path / "strategy_signal_runtime.json")
    evaluation = evaluate_strategy_signal_preview(
        settings=Settings(execution_mode="testnet"),
        input_payload=StrategySignalEvaluationInput(
            four_hour=_strategy_snapshot(BASELINE_CONTEXT_TIMEFRAME),
            one_hour=_strategy_snapshot(BASELINE_SETUP_TIMEFRAME),
            equity=Decimal("900.00"),
        ),
        snapshot_source="operator_provided_snapshot",
        evaluated_at=datetime(2026, 8, 2, 0, 10, tzinfo=UTC),
    )

    repository.store(evaluation)
    latest = latest_snapshot_input_from_repository(repository)

    assert latest is not None
    assert latest.four_hour.timeframe == BASELINE_CONTEXT_TIMEFRAME
    assert latest.one_hour.timeframe == BASELINE_SETUP_TIMEFRAME


def test_manual_testnet_order_runtime_proves_no_other_order_actions_are_possible() -> None:
    settings = Settings()

    assert settings.manual_testnet_order_runtime.available_operations == (
        "manual_limit_buy_preview",
        "manual_limit_buy_place",
        "manual_order_status_fetch",
        "manual_open_orders_list",
        "manual_order_cancel",
    )
    assert (
        settings.manual_testnet_order_runtime.available_operations
        == MANUAL_TESTNET_ORDER_ALLOWED_OPERATIONS
    )


def test_dry_run_execution_planner_blocks_unreviewed_or_rejected_artifacts(
    tmp_path: Path,
) -> None:
    contract = validate_binance_spot_testnet_contract(
        "place_order",
        {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "MARKET",
            "quantity": "0.0100",
            "timestamp": "1760000000000",
        },
    )
    repository = LocalArtifactReviewRepository(tmp_path / "artifact_reviews.json")
    pending = repository.create_review(
        artifact_digest="a" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    rejected = repository.create_review(
        artifact_digest="b" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    repository.record_decision(
        rejected.review_id,
        decision=ArtifactReviewDecision.REJECTED,
        reason="Digest mismatch",
        reviewer_label="reviewer-a",
    )

    pending_plan = plan_dry_run_execution(
        contract,
        artifact_digest=pending.artifact_digest,
        artifact_reviews=repository.list_reviews(),
    )
    rejected_plan = plan_dry_run_execution(
        contract,
        artifact_digest=rejected.artifact_digest,
        artifact_reviews=repository.list_reviews(),
    )

    assert pending_plan.executable is False
    assert rejected_plan.executable is False
    assert pending_plan.runtime_exchange_enabled is False
    assert rejected_plan.runtime_exchange_enabled is False
    assert "Referenced artifact digest is not reviewed and approved" in pending_plan.blockers
    assert "Referenced artifact digest is not reviewed and approved" in rejected_plan.blockers
    assert pending_plan.approval_evidence is None
    assert rejected_plan.approval_evidence is None


def test_dry_run_execution_planner_accepts_approved_digest_but_stays_non_executable(
    tmp_path: Path,
) -> None:
    contract = validate_binance_spot_testnet_contract(
        "place_order",
        {
            "symbol": "BTCUSDT",
            "side": "SELL",
            "type": "MARKET",
            "quantity": "0.0100",
            "timestamp": "1760000000000",
            "recvWindow": "5000",
        },
    )
    repository = LocalArtifactReviewRepository(tmp_path / "artifact_reviews.json")
    review = repository.create_review(
        artifact_digest="c" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    approved = repository.record_decision(
        review.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )

    plan = plan_dry_run_execution(
        contract,
        artifact_digest=approved.artifact_digest,
        artifact_reviews=repository.list_reviews(),
    )
    payload = dry_run_execution_plan_to_dict(plan)
    payload_text = str(payload).lower()

    assert payload["operation"] == "place_order"
    assert payload["symbol"] == "BTCUSDT"
    assert payload["side"] == "SELL"
    assert payload["type"] == "MARKET"
    assert payload["quantity"] == "0.0100"
    assert payload["artifact_digest"] == "c" * 64
    assert payload["approval_evidence"] is not None
    assert payload["executable"] is False
    assert payload["runtime_exchange_enabled"] is False
    assert "Plan is non-executable" in payload["blockers"][0]
    assert "exchange_order_placement_or_cancellation" in payload["blocked_capabilities"]
    assert "canonical_payload" not in payload
    assert "signature" not in payload_text
    assert "secret" not in payload_text
    assert "authorization" not in payload_text


def test_run_records_capture_status_fingerprints_provenance_and_results(tmp_path: Path) -> None:
    repository = LocalRunRecordRepository(tmp_path / "runs.json")
    started = repository.start_run(
        workflow_type=WorkflowType.OFFLINE_BACKTEST,
        config_payload={"mode": "backtest", "fee": "0.001"},
        input_payload={"symbol": "BTCUSDT", "rows": 100},
        provenance={"source": "unit-test"},
    )
    completed = repository.complete_run(started.run_id, summary={"orders": 2})
    reloaded = LocalRunRecordRepository(tmp_path / "runs.json").list_records()

    assert started.status is RunStatus.RUNNING
    assert started.config_fingerprint == fingerprint_payload({"fee": "0.001", "mode": "backtest"})
    assert completed.status is RunStatus.SUCCEEDED
    assert completed.outcome is RunOutcome.SUCCESS
    assert completed.summary == {"orders": 2}
    assert completed.ended_at is not None
    assert reloaded == (completed,)


def test_run_records_capture_safe_failure_without_losing_context(tmp_path: Path) -> None:
    repository = LocalRunRecordRepository(tmp_path / "runs.json")
    started = repository.start_run(
        workflow_type=WorkflowType.PAPER_OPERATION,
        config_payload={"mode": "paper"},
        input_payload={"operation": "reset"},
        provenance={"state_file": "paper_state.json"},
    )
    failed = repository.fail_run(started.run_id, error="gate blocked", summary={"allowed": False})

    assert failed.status is RunStatus.FAILED
    assert failed.outcome is RunOutcome.FAILURE
    assert failed.error == "gate blocked"
    assert failed.summary == {"allowed": False}


def test_run_records_list_recent_and_detail_lookup(tmp_path: Path) -> None:
    repository = LocalRunRecordRepository(tmp_path / "runs.json")
    first = repository.start_run(
        workflow_type=WorkflowType.OFFLINE_IMPORT,
        config_payload={"mode": "backtest"},
        input_payload={"file": "a.csv"},
        provenance={"source": "unit-test"},
    )
    second = repository.start_run(
        workflow_type=WorkflowType.OFFLINE_BACKTEST,
        config_payload={"mode": "backtest"},
        input_payload={"file": "b.csv"},
        provenance={"source": "unit-test"},
    )

    assert repository.list_recent(limit=1) == (second,)
    assert repository.get_record(first.run_id) == first
    assert repository.get_record("missing") is None


def test_operator_approvals_capture_lifecycle_and_active_scopes(tmp_path: Path) -> None:
    repository = LocalApprovalRepository(tmp_path / "approvals.json")
    approval = repository.create_approval(
        approval_type="testnet_readiness",
        scope="human_testnet_approval_recorded",
        reason="Reviewed readiness checklist",
        operator_label="local-operator",
    )
    reloaded = LocalApprovalRepository(tmp_path / "approvals.json")

    assert approval.status is ApprovalStatus.ACTIVE
    assert reloaded.active_scopes("testnet_readiness") == frozenset(
        {"human_testnet_approval_recorded"}
    )

    revoked = reloaded.revoke_approval(approval.approval_id, reason="Superseded review")

    assert revoked.status is ApprovalStatus.REVOKED
    assert revoked.revoked_at is not None
    assert revoked.revocation_reason == "Superseded review"
    assert reloaded.active_scopes("testnet_readiness") == frozenset()


def test_artifact_reviews_capture_digest_bound_lifecycle(tmp_path: Path) -> None:
    digest = "a" * 64
    repository = LocalArtifactReviewRepository(tmp_path / "artifact_reviews.json")

    pending = repository.create_review(
        artifact_digest=digest.upper(),
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    approved = repository.record_decision(
        pending.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )
    reloaded = LocalArtifactReviewRepository(tmp_path / "artifact_reviews.json")

    assert pending.status is ArtifactReviewStatus.PENDING
    assert pending.decision is None
    assert approved.status is ArtifactReviewStatus.REVIEWED
    assert approved.decision is ArtifactReviewDecision.APPROVED
    assert approved.artifact_digest == digest
    assert approved.reviewed_at is not None
    assert reloaded.approved_digests() == frozenset({digest})


def test_artifact_reviews_reject_non_digest_claims(tmp_path: Path) -> None:
    repository = LocalArtifactReviewRepository(tmp_path / "artifact_reviews.json")

    try:
        repository.create_review(
            artifact_digest="reviewed the latest artifact",
            reason="Free text claim",
            operator_label="operator-a",
        )
    except ValueError as exc:
        assert "SHA-256" in str(exc)
    else:
        raise AssertionError("Expected invalid digest to be rejected")


def test_testnet_readiness_is_report_only_and_requires_prerequisites() -> None:
    report = evaluate_testnet_readiness(Settings(execution_mode="testnet"))
    approved = evaluate_testnet_readiness(
        Settings(
            execution_mode="testnet",
            binance_api_key="placeholder-key",
            binance_api_secret="placeholder-secret",
        ),
        approved_criteria=set(REQUIRED_HUMAN_APPROVALS),
        approved_artifact_digests={"a" * 64},
    )

    assert report.ready is False
    assert "not configured" in report.failed[0]
    assert report.pending
    assert approved.ready is True
    assert approved.report_only is True
    assert approved.runtime_exchange_enabled is False
    assert approved.adapter_status["adapter_enabled"] is False
    assert approved.adapter_status["runtime_exchange_enabled"] is False
    assert approved.adapter_status["network_client_instantiated"] is False
    assert approved.client_boundary["boundary_exists"] is True
    assert approved.client_boundary["client_enabled"] is False
    assert approved.client_boundary["runtime_exchange_enabled"] is False
    assert approved.client_boundary["network_client_instantiated"] is False
    assert approved.client_boundary["credential_values_used"] is False
    assert approved.failed == ()
    assert approved.pending == ()
    assert approved.missing_approval_scopes == ()
    assert approved.reviewed_artifact_digests == ("a" * 64,)
    assert approved.blocked_capabilities


def test_testnet_readiness_keeps_broker_contracts_disabled_and_approval_explicit() -> None:
    report = evaluate_testnet_readiness(
        Settings(
            execution_mode="testnet",
            binance_api_key="placeholder-key",
            binance_api_secret="placeholder-secret",
        )
    )

    assert report.ready is False
    assert {item.key for item in report.approval_criteria} == REQUIRED_HUMAN_APPROVALS
    assert all(item.status is ReadinessItemStatus.PENDING for item in report.approval_criteria)
    assert {item.key: item.status for item in report.broker_capabilities} == {
        "exchange_connectivity": BrokerCapabilityStatus.DISABLED,
        "contract_validation": BrokerCapabilityStatus.REPORT_ONLY,
        "request_artifact_review": BrokerCapabilityStatus.REPORT_ONLY,
        "testnet_adapter": BrokerCapabilityStatus.DISABLED,
        "testnet_client_boundary": BrokerCapabilityStatus.DISABLED,
        "order_placement": BrokerCapabilityStatus.DISABLED,
        "credential_use": BrokerCapabilityStatus.REPORT_ONLY,
        "runtime_trading_loop": BrokerCapabilityStatus.DISABLED,
    }
    assert set(report.missing_approval_scopes) == REQUIRED_HUMAN_APPROVALS


def test_testnet_artifact_review_requires_digest_bound_evidence() -> None:
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
    )
    free_text_scope = evaluate_testnet_readiness(
        settings,
        approved_criteria=REQUIRED_HUMAN_APPROVALS,
    )
    digest_bound = evaluate_testnet_readiness(
        settings,
        approved_criteria=REQUIRED_HUMAN_APPROVALS - {"testnet_artifact_reviewed"},
        approved_artifact_digests={"b" * 64},
    )

    assert free_text_scope.ready is False
    assert "testnet_artifact_reviewed" in free_text_scope.missing_approval_scopes
    assert free_text_scope.reviewed_artifact_digests == ()
    assert digest_bound.ready is True
    assert digest_bound.reviewed_artifact_digests == ("b" * 64,)


def test_testnet_readiness_rejects_live_or_unsafe_credential_shapes() -> None:
    live_report = evaluate_testnet_readiness(
        Settings(
            execution_mode="testnet",
            binance_api_key="live-placeholder-key",
            binance_api_secret="placeholder-secret",
        ),
        approved_criteria=REQUIRED_HUMAN_APPROVALS,
        approved_artifact_digests={"a" * 64},
    )
    whitespace_report = evaluate_testnet_readiness(
        Settings(
            execution_mode="testnet",
            binance_api_key="placeholder key",
            binance_api_secret="placeholder-secret",
        ),
        approved_criteria=REQUIRED_HUMAN_APPROVALS,
        approved_artifact_digests={"a" * 64},
    )

    assert live_report.ready is False
    assert whitespace_report.ready is False
    assert any("Credential placeholders" in item for item in live_report.failed)
    assert any("Credential placeholders" in item for item in whitespace_report.failed)


def test_testnet_readiness_reports_runtime_exchange_enabled_when_execution_gate_on() -> None:
    enabled = evaluate_testnet_readiness(
        Settings(
            execution_mode="testnet",
            binance_api_key="placeholder-key",
            binance_api_secret="placeholder-secret",
            testnet_execution={"enabled": True},
        ),
        approved_criteria=REQUIRED_HUMAN_APPROVALS,
        approved_artifact_digests={"a" * 64},
    )
    default = evaluate_testnet_readiness(
        Settings(
            execution_mode="testnet",
            binance_api_key="placeholder-key",
            binance_api_secret="placeholder-secret",
        )
    )

    assert enabled.ready is True
    assert enabled.runtime_exchange_enabled is True
    assert enabled.report_only is True
    assert default.runtime_exchange_enabled is False


def test_pre_testnet_package_requires_quality_runs_and_human_approvals(tmp_path: Path) -> None:
    runs = LocalRunRecordRepository(tmp_path / "runs.json")
    import_run = runs.start_run(
        workflow_type=WorkflowType.OFFLINE_IMPORT,
        config_payload={"mode": "backtest"},
        input_payload={"file": "candles.csv"},
        provenance={"source": "unit-test"},
    )
    runs.complete_run(import_run.run_id)
    backtest_run = runs.start_run(
        workflow_type=WorkflowType.OFFLINE_BACKTEST,
        config_payload={"mode": "backtest"},
        input_payload={"file": "candles.csv"},
        provenance={"source": "unit-test"},
    )
    runs.complete_run(backtest_run.run_id)
    paper_run = runs.start_run(
        workflow_type=WorkflowType.PAPER_OPERATION,
        config_payload={"mode": "paper"},
        input_payload={"operation": "query"},
        provenance={"source": "unit-test"},
    )
    runs.complete_run(paper_run.run_id)
    approvals = REQUIRED_PRE_TESTNET_APPROVALS

    package = evaluate_pre_testnet_readiness_package(
        Settings(),
        active_approval_scopes=approvals,
        pause_state=LocalOperationalPauseRepository(tmp_path / "pause.json").get_state(),
        run_records=runs.list_records(),
    )

    assert package.ready is True
    assert package.pre_testnet_ready is True
    assert package.runtime_testnet_ready is False
    assert package.report_only is True
    assert package.runtime_exchange_enabled is False
    assert package.missing_approval_scopes == ()
    assert all(section.status is PreTestnetSectionStatus.PASSED for section in package.sections)
    assert "testnet_runtime_trading_loop" in package.blocked_capabilities
    assert package.testnet_readiness["ready"] is False


def test_pre_testnet_package_blocks_on_active_pause_and_missing_approvals(tmp_path: Path) -> None:
    pause = LocalOperationalPauseRepository(tmp_path / "pause.json").pause(
        reason="Investigate local state",
        operator_label="operator-a",
    )

    package = evaluate_pre_testnet_readiness_package(
        Settings(execution_mode="testnet"),
        active_approval_scopes=frozenset(),
        pause_state=pause,
        run_records=(),
    )

    sections = {section.key: section for section in package.sections}
    assert package.ready is False
    assert sections["pause_rollback_availability"].status is PreTestnetSectionStatus.BLOCKED
    assert sections["explicit_human_approval"].status is PreTestnetSectionStatus.PENDING
    assert set(package.missing_approval_scopes) == REQUIRED_PRE_TESTNET_APPROVALS


def test_pre_testnet_package_keeps_runtime_approvals_separate(tmp_path: Path) -> None:
    package = evaluate_pre_testnet_readiness_package(
        Settings(
            execution_mode="testnet",
            binance_api_key="placeholder-key",
            binance_api_secret="placeholder-secret",
        ),
        active_approval_scopes=frozenset(),
        runtime_testnet_approval_scopes=REQUIRED_PRE_TESTNET_APPROVALS | REQUIRED_HUMAN_APPROVALS,
        runtime_testnet_artifact_digests={"a" * 64},
        pause_state=LocalOperationalPauseRepository(tmp_path / "pause.json").get_state(),
        run_records=(),
    )

    assert package.ready is False
    assert package.pre_testnet_ready is False
    assert package.runtime_testnet_ready is True
    assert set(package.missing_approval_scopes) == REQUIRED_PRE_TESTNET_APPROVALS
    assert package.active_approval_scopes == ()


def test_runtime_testnet_readiness_ignores_pre_testnet_approvals(tmp_path: Path) -> None:
    package = evaluate_pre_testnet_readiness_package(
        Settings(
            execution_mode="testnet",
            binance_api_key="placeholder-key",
            binance_api_secret="placeholder-secret",
        ),
        active_approval_scopes=REQUIRED_PRE_TESTNET_APPROVALS,
        runtime_testnet_approval_scopes=REQUIRED_PRE_TESTNET_APPROVALS,
        pause_state=LocalOperationalPauseRepository(tmp_path / "pause.json").get_state(),
        run_records=(),
    )

    missing_runtime_scopes = package.testnet_readiness["missing_approval_scopes"]
    assert isinstance(missing_runtime_scopes, list)
    assert package.runtime_testnet_ready is False
    assert set(missing_runtime_scopes) == REQUIRED_HUMAN_APPROVALS
    assert package.runtime_exchange_enabled is False


def test_pre_testnet_package_reports_production_auth_posture(
    tmp_path: Path,
) -> None:
    package = evaluate_pre_testnet_readiness_package(
        Settings(app_env="production", operator_token="Phase14OperatorToken-Strong-2026!"),
        active_approval_scopes=frozenset(),
        pause_state=LocalOperationalPauseRepository(tmp_path / "pause.json").get_state(),
        run_records=(),
    )

    auth_section = next(
        section for section in package.sections if section.key == "operator_auth_posture"
    )
    assert auth_section.status is PreTestnetSectionStatus.PASSED
    assert "Production startup enforces strong operator auth" in auth_section.evidence
    assert "configured" not in " ".join(auth_section.evidence).lower()


async def test_manual_testnet_order_proposal_consume_is_single_use_under_concurrent_access(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    proposal_path = tmp_path / "manual_testnet_order_proposals.json"
    proposals = LocalManualTestnetOrderProposalRepository(proposal_path)
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    signal = ManualLimitBuySignal(
        signal_type="long_pullback",
        entry="25000.00",
        stop="24500.00",
        target="26000.00",
    )
    created_at = datetime.now(UTC)
    request, _ = plan_manual_limit_buy_signal_preview(signal, created_at=created_at)
    proposal_result = await propose_manual_limit_buy_signal_preview(
        settings,
        signal=signal,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        proposals=proposals,
    )
    proposal_payload = cast(dict[str, object], proposal_result["proposal"])
    proposal_id = str(proposal_payload["proposal_id"])
    preview_digest = str(proposal_payload["preview_digest"])

    barrier = threading.Barrier(2)
    outcomes: list[ManualLimitBuyProposal | None] = []
    failures: list[BaseException] = []

    def consumer_worker() -> None:
        repository = LocalManualTestnetOrderProposalRepository(proposal_path)
        barrier.wait(timeout=10)
        try:
            outcomes.append(
                repository.consume(
                    proposal_id,
                    preview_digest=preview_digest,
                    now=datetime.now(UTC),
                )
            )
        except BaseException as exc:  # pragma: no cover - failure path
            failures.append(exc)

    workers = [threading.Thread(target=consumer_worker) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=30)

    assert failures == []
    assert sorted(outcome is not None for outcome in outcomes) == [False, True]
    fresh_repository = LocalManualTestnetOrderProposalRepository(proposal_path)
    assert fresh_repository.has_active(proposal_id, now=datetime.now(UTC)) is False
    assert json.loads(proposal_path.read_text(encoding="utf-8")) == []


async def test_manual_testnet_order_audit_append_preserves_all_records_under_concurrent_access(
    tmp_path: Path,
) -> None:
    audit_path = tmp_path / "manual_testnet_order_audit.jsonl"
    now = datetime.now(UTC)

    def build_record(audit_id: str) -> ManualTestnetOrderAuditRecord:
        return ManualTestnetOrderAuditRecord(
            audit_id=audit_id,
            phase="phase_42_controlled_signal_preview_confirmation",
            record_kind="binance_spot_testnet_manual_order_lifecycle",
            operation="manual_limit_buy_place",
            endpoint_host="testnet.binance.vision",
            endpoint_path="/api/v3/order",
            execution_mode="testnet",
            status=ManualTestnetOrderAttemptStatus.SUCCEEDED,
            reason="success",
            manual_testnet_order_runtime_enabled=True,
            authenticated_read_only_gate_ready=True,
            authenticated_transport_boundary_ready=True,
            authenticated_transport_runtime_gate_ready=True,
            authenticated_runtime_preflight_ready=True,
            pre_testnet_ready=True,
            runtime_testnet_ready=True,
            operational_pause_active=False,
            runtime_exchange_enabled=False,
            credential_values_used=False,
            signing_used=False,
            timeout_seconds=1.0,
            minimum_interval_seconds=120.0,
            recv_window_ms=3000,
            started_at=now,
            completed_at=now,
            duration_ms=1,
        )

    failures: list[BaseException] = []

    def append_worker(audit_id: str) -> None:
        repository = LocalManualTestnetOrderAuditRepository(audit_path)
        try:
            repository.append(build_record(audit_id))
        except BaseException as exc:  # pragma: no cover - failure path
            failures.append(exc)

    workers = [
        threading.Thread(target=append_worker, args=(f"concurrent-audit-{index}",))
        for index in range(4)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=30)

    assert failures == []
    fresh_repository = LocalManualTestnetOrderAuditRepository(audit_path)
    audit_ids = {record.audit_id for record in fresh_repository.list_records()}
    assert audit_ids == {
        "concurrent-audit-0",
        "concurrent-audit-1",
        "concurrent-audit-2",
        "concurrent-audit-3",
    }


async def test_manual_testnet_order_rate_limit_holds_for_stale_placement_snapshot(
    tmp_path: Path,
) -> None:
    approvals, artifact_reviews, runs, pause, _ = _seed_phase_39_repositories(tmp_path)
    audit_path = tmp_path / "manual_testnet_order_audit.jsonl"
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    request = ManualLimitBuyOrderRequest(
        symbol="BTCUSDT",
        side="BUY",
        order_type="LIMIT",
        quantity="0.00100000",
        price="25000.00",
    )
    transport_calls = 0

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        nonlocal transport_calls
        del url, headers, timeout_seconds
        transport_calls += 1
        return httpx.Response(
            200,
            json={
                "symbol": "BTCUSDT",
                "orderId": 555666777,
                "clientOrderId": "rate-limit-canary-1",
                "transactTime": 1760000000000,
                "status": "NEW",
            },
        )

    async def attempt(
        repository: LocalManualTestnetOrderAuditRepository,
    ) -> ManualTestnetOrderAttemptResult:
        return await place_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=repository,
            transport=success_transport,
        )

    first_audits = LocalManualTestnetOrderAuditRepository(audit_path)
    second_audits = LocalManualTestnetOrderAuditRepository(audit_path)
    first_result = await attempt(first_audits)
    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await attempt(second_audits)

    assert first_result.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    assert exc_info.value.status_code == 429
    assert transport_calls == 1
    fresh_repository = LocalManualTestnetOrderAuditRepository(audit_path)
    statuses = [
        record.status
        for record in fresh_repository.list_records()
        if record.operation == "manual_limit_buy_place"
    ]
    assert statuses.count(ManualTestnetOrderAttemptStatus.SUCCEEDED) == 1
    assert statuses.count(ManualTestnetOrderAttemptStatus.RATE_LIMITED) == 1


async def test_manual_testnet_order_confirm_allowlist_persist_failure_is_sanitized(
    tmp_path: Path,
) -> None:
    class FailingPersistAllowlistRepository(LocalManualTestnetOrderAllowlistRepository):
        def _persist(self) -> None:
            raise OSError("disk full")

    approvals, artifact_reviews, runs, pause, audits = _seed_phase_39_repositories(tmp_path)
    allowlist = FailingPersistAllowlistRepository(tmp_path / "allowlist.json")
    proposals = LocalManualTestnetOrderProposalRepository(tmp_path / "proposals.json")
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    signal = ManualLimitBuySignal(
        signal_type="long_pullback",
        entry="25000.00",
        stop="24500.00",
        target="26000.00",
    )
    created_at = datetime.now(UTC)
    request, _ = plan_manual_limit_buy_signal_preview(signal, created_at=created_at)
    proposal_result = await propose_manual_limit_buy_signal_preview(
        settings,
        signal=signal,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        proposals=proposals,
        allowlist=allowlist,
    )
    proposal_id = str(cast(dict[str, object], proposal_result["proposal"])["proposal_id"])

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del url, timeout_seconds
        assert headers == {"X-MBX-APIKEY": "placeholder-key"}
        return httpx.Response(
            200,
            json={
                "symbol": "BTCUSDT",
                "orderId": 555666777,
                "clientOrderId": "allowlist-fail-canary-1",
                "transactTime": 1760000000000,
                "status": "NEW",
            },
        )

    with pytest.raises(ManualTestnetOrderRuntimeError) as exc_info:
        await confirm_manual_limit_buy_signal_preview(
            settings,
            proposal_id=proposal_id,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            proposals=proposals,
            allowlist=allowlist,
            transport=success_transport,
        )

    error = exc_info.value
    assert error.status_code == 503
    assert "placement succeeded" in error.args[0]
    assert "recovery required" in error.args[0]
    assert error.audit_record.operation == "manual_testnet_order_allowlist_approve"
    assert error.audit_record.status is ManualTestnetOrderAttemptStatus.BLOCKED
    records = audits.list_records()
    place_record = next(
        record for record in records if record.operation == "manual_limit_buy_place"
    )
    assert place_record.status is ManualTestnetOrderAttemptStatus.SUCCEEDED
    approve_failure_record = next(
        record
        for record in records
        if record.operation == "manual_testnet_order_allowlist_approve"
    )
    metadata = approve_failure_record.response_metadata
    assert metadata is not None
    assert metadata["placement_audit_id"] == place_record.audit_id
    assert metadata["placement_status"] == "succeeded"
    assert allowlist.has_active("long_pullback", "BTCUSDT") is False
