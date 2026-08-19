from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from test_autopilot_runtime import _build_runtime, _evaluate_fn

from trade_bot.api.routes import (
    get_approval_repository,
    get_authenticated_account_snapshot_transport,
    get_exchange_info_transport,
    get_manual_limit_buy_place_transport,
    get_manual_open_orders_transport,
    get_manual_order_cancel_transport,
    get_manual_order_status_transport,
    get_manual_testnet_order_proposal_repository,
    get_paper_broker,
    get_ping_transport,
    get_readiness_checker,
    get_server_time_transport,
)
from trade_bot.core.config import Settings, get_settings
from trade_bot.main import create_app
from trade_bot.operations.allowlist import LocalManualTestnetOrderAllowlistRepository
from trade_bot.operations.approvals import LocalApprovalRepository
from trade_bot.operations.artifact_reviews import (
    ArtifactReviewDecision,
    LocalArtifactReviewRepository,
)
from trade_bot.operations.authenticated_read_only_gate import (
    AUTHENTICATED_READ_ONLY_APPROVAL_TYPE,
    REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS,
)
from trade_bot.operations.authenticated_runtime_preflight import (
    AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
    REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS,
)
from trade_bot.operations.authenticated_transport_boundary import (
    AUTHENTICATED_TRANSPORT_APPROVAL_TYPE,
    REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS,
)
from trade_bot.operations.authenticated_transport_runtime_gate import (
    AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
    REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS,
)
from trade_bot.operations.manual_testnet_order_runtime import (
    LocalManualTestnetOrderAuditRepository,
    LocalManualTestnetOrderProposalRepository,
)
from trade_bot.operations.pre_testnet_readiness import REQUIRED_PRE_TESTNET_APPROVALS
from trade_bot.operations.read_only_connectivity_gate import (
    READ_ONLY_CONNECTIVITY_APPROVAL_TYPE,
    REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS,
)
from trade_bot.operations.read_only_connectivity_runtime import (
    LocalReadOnlyConnectivityAuditRepository,
)
from trade_bot.operations.run_records import LocalRunRecordRepository, WorkflowType
from trade_bot.operations.signed_request_time import SignedRequestTimestamp
from trade_bot.operations.strategy_signal_runtime import STRATEGY_SIGNAL_STORED_SNAPSHOT_TTL
from trade_bot.operations.testnet_readiness import REQUIRED_HUMAN_APPROVALS
from trade_bot.paper_trading.broker import PaperBroker
from trade_bot.paper_trading.models import PaperAccountState
from trade_bot.paper_trading.state_store import JsonPaperStateStore

STRONG_OPERATOR_TOKEN = "Phase13OperatorToken-Strong-2026!"


async def ready_check() -> bool:
    return True


async def not_ready_check() -> bool:
    return False


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as async_client:
        yield async_client


def override_readiness(app: FastAPI, checker: Callable[[], Awaitable[bool]]) -> None:
    app.dependency_overrides[get_readiness_checker] = lambda: checker


async def test_health(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["execution_mode"] == "backtest"


def test_create_app_rejects_production_without_operator_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("OPERATOR_TOKEN", raising=False)
    get_settings.cache_clear()

    with pytest.raises(ValidationError):
        create_app()

    get_settings.cache_clear()


async def test_ready_returns_ready_when_database_check_passes() -> None:
    app = create_app()
    override_readiness(app, ready_check)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


async def test_ready_returns_503_when_database_check_fails() -> None:
    app = create_app()
    override_readiness(app, not_ready_check)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"detail": "Database is not ready"}


async def test_operator_status_is_read_only_phase_9_foundation(tmp_path: Path) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        run_records_file=str(tmp_path / "runs.json"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "backtest"
    assert payload["safety_gates"]["offline_backtest"]["allowed"] is True
    assert payload["paper_account"]["available"] is False
    assert payload["paper_account"]["state_storage"] == "local_json_file"
    assert "state_file" not in payload["paper_account"]
    assert payload["testnet_readiness"]["ready"] is False
    assert payload["testnet_readiness"]["report_only"] is True
    assert payload["testnet_readiness"]["runtime_exchange_enabled"] is False
    assert payload["testnet_readiness"]["adapter_status"]["adapter_enabled"] is False
    adapter_status = payload["testnet_readiness"]["adapter_status"]
    assert adapter_status["request_artifact_review_available"] is True
    assert payload["testnet_adapter"]["adapter_enabled"] is False
    assert payload["testnet_adapter"]["network_client_instantiated"] is False
    assert payload["testnet_client_boundary"]["boundary_exists"] is True
    assert payload["testnet_client_boundary"]["client_enabled"] is False
    assert payload["testnet_client_boundary"]["runtime_exchange_enabled"] is False
    assert payload["testnet_client_boundary"]["network_client_instantiated"] is False
    assert payload["testnet_readiness"]["client_boundary"] == payload["testnet_client_boundary"]
    assert payload["read_only_connectivity_gate"]["endpoint"] == (
        "/api/v1/operator/read-only-connectivity-gate"
    )
    assert payload["read_only_connectivity_gate"]["gate_exists"] is True
    assert payload["read_only_connectivity_gate"]["ready"] is False
    assert payload["read_only_connectivity_gate"]["read_only_connectivity_gate_ready"] is False
    assert payload["read_only_connectivity_gate"]["read_only_connectivity_enabled"] is False
    assert payload["read_only_connectivity_gate"]["runtime_exchange_enabled"] is False
    assert payload["read_only_connectivity_gate"]["network_calls_enabled"] is False
    assert payload["authenticated_read_only_gate"]["endpoint"] == (
        "/api/v1/operator/authenticated-read-only-gate"
    )
    assert payload["authenticated_read_only_gate"]["ready"] is False
    assert payload["authenticated_read_only_gate"]["authenticated_read_only_gate_ready"] is False
    assert payload["authenticated_read_only_gate"]["authenticated_read_only_enabled"] is False
    assert payload["authenticated_read_only_gate"]["runtime_exchange_enabled"] is False
    assert payload["authenticated_read_only_gate"]["connectivity_enabled"] is False
    assert payload["authenticated_read_only_gate"]["credential_values_used"] is False
    assert payload["authenticated_read_only_gate"]["signing_used"] is False
    assert payload["authenticated_transport_boundary"]["endpoint"] == (
        "/api/v1/operator/authenticated-transport-boundary"
    )
    assert payload["authenticated_transport_boundary"]["ready"] is False
    assert (
        payload["authenticated_transport_boundary"]["authenticated_transport_boundary_ready"]
        is False
    )
    assert (
        payload["authenticated_transport_boundary"]["authenticated_connectivity_enabled"] is False
    )
    assert payload["authenticated_transport_boundary"]["transport_implemented"] is False
    assert payload["authenticated_transport_boundary"]["signing_implemented"] is False
    assert payload["authenticated_transport_boundary"]["auth_headers_constructed"] is False
    assert payload["authenticated_transport_boundary"]["runtime_exchange_enabled"] is False
    assert payload["authenticated_transport_boundary"]["credential_values_used"] is False
    assert payload["authenticated_transport_boundary"]["settings_secrets_used"] is False
    assert payload["authenticated_transport_runtime_gate"]["endpoint"] == (
        "/api/v1/operator/authenticated-transport-runtime-gate"
    )
    assert payload["authenticated_transport_runtime_gate"]["ready"] is False
    assert payload["authenticated_transport_runtime_gate"]["design_ready"] is False
    assert payload["authenticated_transport_runtime_gate"]["runtime_enabled"] is False
    assert (
        payload["authenticated_transport_runtime_gate"]["authenticated_transport_enabled"] is False
    )
    assert (
        payload["authenticated_transport_runtime_gate"]["authenticated_connectivity_enabled"]
        is False
    )
    assert payload["authenticated_transport_runtime_gate"]["transport_implemented"] is False
    assert payload["authenticated_transport_runtime_gate"]["signing_implemented"] is False
    assert payload["authenticated_transport_runtime_gate"]["auth_headers_constructed"] is False
    assert payload["authenticated_transport_runtime_gate"]["runtime_exchange_enabled"] is False
    assert payload["authenticated_transport_runtime_gate"]["credential_values_used"] is False
    assert payload["authenticated_transport_runtime_gate"]["settings_secrets_used"] is False
    assert payload["authenticated_transport_runtime_gate"]["progress"] == {
        "required_scope_count": len(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS),
        "active_scope_count": 0,
        "missing_scope_count": len(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS),
        "prerequisite_gate_count": 2,
        "passed_prerequisite_gate_count": 0,
    }
    workflow = payload["authenticated_transport_runtime_gate"]["approval_workflow"]
    assert workflow["approval_type"] == AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE
    assert workflow["approvals_endpoint"] == "/api/v1/operator/approvals"
    assert workflow["create_endpoint"] == "/api/v1/operator/approvals"
    assert workflow["revoke_endpoint_template"] == "/api/v1/operator/approvals/{approval_id}/revoke"
    assert workflow["operator_console_path"] == "/operator"
    assert workflow["mutation_auth_required"] is True
    assert workflow["missing_scope_count"] == len(
        REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS
    )
    assert workflow["next_missing_scope"] in REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS
    assert len(workflow["steps"]) == len(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS)
    assert all(item["why_it_matters"] for item in workflow["steps"])
    assert all(item["evidence_expected"] for item in workflow["steps"])
    assert payload["authenticated_runtime_preflight"]["endpoint"] == (
        "/api/v1/operator/authenticated-runtime-preflight"
    )
    assert payload["authenticated_runtime_preflight"]["ready"] is False
    assert payload["authenticated_runtime_preflight"]["report_only"] is True
    assert payload["authenticated_runtime_preflight"]["authenticated_connectivity_enabled"] is False
    assert payload["authenticated_runtime_preflight"]["transport_implemented"] is False
    assert payload["authenticated_runtime_preflight"]["signing_implemented"] is False
    assert payload["authenticated_runtime_preflight"]["auth_headers_constructed"] is False
    assert payload["authenticated_runtime_preflight"]["runtime_exchange_enabled"] is False
    assert payload["authenticated_runtime_preflight"]["credential_values_used"] is False
    assert payload["authenticated_runtime_preflight"]["settings_secrets_used"] is False
    assert payload["authenticated_runtime_preflight"]["approved_artifact_review_present"] is False
    assert payload["authenticated_runtime_preflight"]["progress"] == {
        "checklist_item_count": 9,
        "passed_checklist_item_count": 1,
        "required_scope_count": len(REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS),
        "active_scope_count": 0,
        "missing_scope_count": len(REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS),
        "operator_checkpoint_count": 3,
        "failure_example_count": 3,
    }
    assert payload["authenticated_read_only_shape"] == {
        "endpoint": "/api/v1/operator/authenticated-read-only-shape",
        "endpoint_key": "account_snapshot",
        "schema_version": "phase30.account_snapshot.v1",
        "report_only": True,
        "authenticated_read_only_enabled": False,
        "runtime_exchange_enabled": False,
        "connectivity_enabled": False,
        "credential_values_used": False,
        "signing_used": False,
        "raw_payload_exposed": False,
        "allowed_top_level_fields": [
            "snapshot_kind",
            "account_type",
            "permissions",
            "balances",
            "as_of",
            "metadata",
        ],
        "allowed_balance_fields": ["asset", "free", "locked", "total"],
        "zero_balance_assets_included": False,
        "decimal_encoding": "fixed_point_string",
        "asset_scope": ["BTC", "USDT"],
    }
    assert payload["authenticated_read_only_fixtures"] == {
        "endpoint": "/api/v1/operator/authenticated-read-only-fixtures",
        "endpoint_key": "account_snapshot",
        "fixture_version": "phase32.authenticated_account_fixture.v1",
        "sanitized_shape_schema_version": "phase30.account_snapshot.v1",
        "report_only": True,
        "authenticated_read_only_enabled": False,
        "connectivity_enabled": False,
        "transport_implemented": False,
        "signing_implemented": False,
        "auth_headers_constructed": False,
        "runtime_exchange_enabled": False,
        "credential_values_used": False,
        "settings_secrets_used": False,
        "raw_fixture_fields": [
            "accountType",
            "permissions",
            "balances",
            "updateTime",
            "makerCommission",
            "accountAlias",
            "uid",
        ],
        "raw_balance_fixture_fields": ["asset", "free", "locked"],
        "sanitized_top_level_fields": [
            "snapshot_kind",
            "account_type",
            "permissions",
            "balances",
            "as_of",
            "metadata",
        ],
        "sanitized_balance_fields": ["asset", "free", "locked", "total"],
        "mapping_rule_count": 7,
        "failure_policy_example_keys": [
            "invalid_signature",
            "timestamp_drift",
            "recv_window_expired",
            "permission_denied",
            "rate_limited",
            "service_unavailable",
        ],
        "failure_policy_handler_implemented": False,
    }
    assert payload["read_only_connectivity_runtime"] == {
        "operation_endpoints": {
            "ping": "/api/v1/operator/read-only-connectivity/ping",
            "server_time": "/api/v1/operator/read-only-connectivity/server-time",
            "exchange_info": "/api/v1/operator/read-only-connectivity/exchange-info",
        },
        "audit_endpoint": "/api/v1/operator/read-only-connectivity/audit",
        "available_operations": ["ping", "server_time", "exchange_info"],
        "read_only_runtime_enabled": False,
        "runtime_exchange_enabled": False,
        "credential_values_used": False,
        "timeout_seconds": 2.0,
        "minimum_interval_seconds": 30.0,
        "mutation_auth_required": True,
        "audit_count": 0,
        "audit_storage": {
            "storage_path_configured": True,
            "storage_path": "<local_path>",
            "degraded": False,
            "reason": None,
            "recovery_required": False,
            "recovery_kind": None,
            "recovery_reason": None,
            "quarantine_path": None,
            "fallback_sink_path": None,
            "record_count": 0,
        },
        "last_audit": None,
        "non_goals": [
            "order_placement",
            "order_cancellation",
            "account_endpoints",
            "broad_exchange_metadata_catalog",
            "websocket_streaming",
            "runtime_trading_loop",
            "live_or_real_trading",
        ],
    }
    assert payload["authenticated_read_only_runtime"] == {
        "operation_endpoints": {
            "account_snapshot": "/api/v1/operator/authenticated-read-only/account-snapshot"
        },
        "audit_endpoint": "/api/v1/operator/authenticated-read-only/audit",
        "available_operations": ["account_snapshot"],
        "authenticated_read_only_runtime_enabled": False,
        "runtime_exchange_enabled": False,
        "credential_values_used": False,
        "signing_used": False,
        "timeout_seconds": 2.0,
        "minimum_interval_seconds": 60.0,
        "recv_window_ms": 5000,
        "response_shape_endpoint": "/api/v1/operator/authenticated-read-only-shape",
        "mutation_auth_required": True,
        "audit_count": 0,
        "audit_storage": {
            "storage_path_configured": True,
            "storage_path": "<local_path>",
            "degraded": False,
            "reason": None,
            "recovery_required": False,
            "recovery_kind": None,
            "recovery_reason": None,
            "quarantine_path": None,
            "fallback_sink_path": None,
            "record_count": 0,
        },
        "last_audit": None,
        "non_goals": [
            "order_placement",
            "order_cancellation",
            "open_orders",
            "trade_history",
            "websocket_streaming",
            "runtime_trading_loop",
            "live_or_real_trading",
        ],
    }
    assert payload["manual_testnet_order_runtime"] == {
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
        "available_operations": [
            "manual_limit_buy_preview",
            "manual_limit_buy_place",
            "manual_order_status_fetch",
            "manual_open_orders_list",
            "manual_order_cancel",
        ],
        "manual_testnet_order_runtime_enabled": False,
        "runtime_exchange_enabled": False,
        "credential_values_used": False,
        "signing_used": False,
        "timeout_seconds": 2.0,
        "minimum_interval_seconds": 120.0,
        "recv_window_ms": 3000,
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
        "audit_count": 0,
        "audit_storage": {
            "storage_path_configured": True,
            "storage_path": "<local_path>",
            "degraded": False,
            "reason": None,
            "recovery_required": False,
            "recovery_kind": None,
            "recovery_reason": None,
            "quarantine_path": None,
            "fallback_sink_path": None,
            "record_count": 0,
        },
        "proposal_storage": {
            "storage_path_configured": True,
            "storage_path": "<local_path>",
            "degraded": False,
            "reason": None,
            "recovery_required": False,
            "recovery_kind": None,
            "recovery_reason": None,
            "quarantine_path": None,
            "record_count": 0,
        },
        "last_audit": None,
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
    }
    assert payload["strategy_signal_runtime"] == {
        "endpoint": "/api/v1/operator/strategy/proposal-preview",
        "report_only_until_confirm": True,
        "uses_existing_confirmation_boundary": True,
        "operator_snapshot_required_when_no_stored_snapshot": True,
        "stores_latest_operator_snapshot_locally": True,
        "stored_snapshot_ttl_seconds": int(STRATEGY_SIGNAL_STORED_SNAPSHOT_TTL.total_seconds()),
        "automated_placement": False,
        "fixed_order_constraints": {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "LIMIT",
            "time_in_force": "GTC",
        },
        "snapshot_storage": {
            "storage_path_configured": True,
            "storage_path": "<local_path>",
            "degraded": False,
            "reason": None,
            "record_present": False,
        },
        "audit_count": 0,
        "audit_storage": {
            "storage_path_configured": True,
            "storage_path": "<local_path>",
            "degraded": False,
            "reason": None,
            "record_count": 0,
        },
        "latest_evaluation": None,
        "last_audit": None,
    }
    assert payload["testnet_readiness"]["approval_type"] == "testnet_readiness"
    assert payload["testnet_readiness"]["approval_criteria"]
    assert payload["admin_controls"] == {
        "read_only_status": True,
        "operator_console": "/operator",
        "auth": {
            "scheme": "bearer_token",
            "configured_state": "not_disclosed",
            "strong_auth_required": True,
        },
        "deployment": {
            "environment": "local",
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
    }
    assert payload["run_records"]["recent_endpoint"] == "/api/v1/operator/runs"
    assert payload["approvals"]["endpoint"] == "/api/v1/operator/approvals"
    assert isinstance(payload["approvals"]["active_pre_testnet_readiness_scopes"], list)
    assert isinstance(payload["approvals"]["active_read_only_connectivity_approval_scopes"], list)
    assert isinstance(
        payload["approvals"]["active_authenticated_read_only_design_approval_scopes"], list
    )
    assert isinstance(
        payload["approvals"]["active_authenticated_transport_design_approval_scopes"], list
    )
    assert isinstance(
        payload["approvals"]["active_authenticated_transport_runtime_gate_approval_scopes"],
        list,
    )
    assert isinstance(
        payload["approvals"]["active_authenticated_runtime_preflight_approval_scopes"],
        list,
    )
    assert payload["operational_pause"]["endpoint"] == "/api/v1/operator/pause"
    assert payload["operational_pause"]["state"]["paused"] is False
    assert payload["audit"]["endpoint"] == "/api/v1/operator/audit"
    assert "read_only_connectivity_audit" in payload["audit"]["sources"]
    assert "authenticated_read_only_runtime_audit" in payload["audit"]["sources"]
    assert "manual_testnet_order_runtime_audit" in payload["audit"]["sources"]
    assert payload["rollback"]["endpoint"] == "/api/v1/operator/rollback"
    assert payload["rollback"]["report_only"] is True
    assert payload["pre_testnet_package"]["endpoint"] == "/api/v1/operator/pre-testnet"
    assert payload["pre_testnet_package"]["runtime_testnet_ready"] is False
    assert payload["pre_testnet_package"]["report_only"] is True
    assert payload["pre_testnet_package"]["runtime_exchange_enabled"] is False
    assert payload["offline_request_artifacts"]["approved_review_count"] >= 0
    assert payload["offline_request_artifacts"] | {"approved_review_count": 0} == {
        "available": True,
        "export_available": True,
        "report_only": True,
        "runtime_exchange_enabled": False,
        "storage": "optional_local_json_file",
        "review_endpoint": "/api/v1/operator/artifact-reviews",
        "approved_review_count": 0,
        "public_output": "redacted_no_signatures_no_authorization_headers_no_credentials",
    }
    assert payload["dry_run_execution_planner"] == {
        "available": True,
        "endpoint": "/api/v1/operator/execution-plan/preview",
        "report_only": True,
        "executable": False,
        "runtime_exchange_enabled": False,
        "requires_approved_artifact_digest_when_referenced": True,
        "mutation_auth_required": False,
        "storage": "none",
    }
    assert "manual_testnet_order_runtime" in payload["dashboard_areas"]
    capabilities = {
        item["key"]: item["status"] for item in payload["testnet_readiness"]["broker_capabilities"]
    }
    assert capabilities["exchange_connectivity"] == "disabled"
    assert capabilities["request_artifact_review"] == "report_only"
    assert capabilities["testnet_adapter"] == "disabled"
    assert capabilities["testnet_client_boundary"] == "disabled"
    assert capabilities["order_placement"] == "disabled"
    assert "token_configured" not in response.text
    assert "operator_token" not in response.text
    assert "strong_token" not in response.text


# --- T13: trading_mode in the status payload and generalized workbench JS ---


async def test_operator_status_exposes_trading_mode_default_boot(tmp_path: Path) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        run_records_file=str(tmp_path / "runs.json"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["trading_mode"] == {
        "setup_timeframe": "5m",
        "context_timeframe": "1h",
    }


async def test_operator_status_exposes_trading_mode_explicit_1h(tmp_path: Path) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        run_records_file=str(tmp_path / "runs.json"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        trading={"setup_timeframe": "1h"},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["trading_mode"] == {
        "setup_timeframe": "1h",
        "context_timeframe": "4h",
    }


async def test_workbench_manual_order_form_uses_derived_timeframe_placeholders(
    tmp_path: Path,
) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        run_records_file=str(tmp_path / "runs.json"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/operator")

    assert response.status_code == 200
    html = response.text
    assert "useStoredSnapshot" in html
    assert 'timeframe: "4h",' not in html
    assert 'timeframe: "1h",' not in html
    assert "fourHourTimeframe" in html
    assert "oneHourTimeframe" in html


async def test_visualizer_state_payload_has_trading_mode_labels(tmp_path: Path) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        run_records_file=str(tmp_path / "runs.json"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/visualizer-state")

    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"]["trading_setup_timeframe"] == "5m"
    assert payload["summary"]["trading_context_timeframe"] == "1h"
    assert payload["summary"]["trading_mode_warning"] == ""


async def test_operator_console_route_is_available(client: AsyncClient) -> None:
    response = await client.get("/operator")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "BTC/USDT Operator Console" in response.text
    assert "/api/v1/operator/status" in response.text
    assert "/api/v1/operator/runs" in response.text
    assert "/api/v1/operator/approvals" in response.text
    assert "/api/v1/operator/audit" in response.text
    assert "/api/v1/operator/pause" in response.text
    assert "/api/v1/operator/rollback" in response.text
    assert "/api/v1/operator/pre-testnet" in response.text
    assert "/api/v1/operator/testnet-readiness" in response.text
    assert "/api/v1/operator/read-only-connectivity-gate" in response.text
    assert "/api/v1/operator/authenticated-read-only-gate" in response.text
    assert "/api/v1/operator/authenticated-read-only-shape" in response.text
    assert "/api/v1/operator/authenticated-read-only-fixtures" in response.text
    assert "/api/v1/operator/authenticated-read-only/account-snapshot" in response.text
    assert "/api/v1/operator/authenticated-transport-boundary" in response.text
    assert "/api/v1/operator/authenticated-transport-runtime-gate" in response.text
    assert "/api/v1/operator/authenticated-runtime-preflight" in response.text
    assert "/api/v1/operator/strategy/proposal-preview" in response.text
    assert "/api/v1/operator/manual-testnet-order/proposal-preview" in response.text
    assert "/api/v1/operator/manual-testnet-order/proposal-confirm" in response.text
    assert "/api/v1/operator/manual-testnet-order/open-orders" in response.text
    assert "/api/v1/operator/manual-testnet-order/order" in response.text
    assert "/api/v1/operator/manual-testnet-order/audit" in response.text
    assert "/api/v1/operator/visualizer-state" in response.text
    assert "/visualizer" in response.text
    assert "/api/v1/operator/read-only-connectivity/ping" in response.text
    assert "/api/v1/operator/read-only-connectivity/server-time" in response.text
    assert "/api/v1/operator/read-only-connectivity/exchange-info" in response.text
    assert "/api/v1/operator/read-only-connectivity/audit" in response.text
    assert "/api/v1/operator/artifact-reviews" in response.text
    assert "/api/v1/operator/execution-plan/preview" in response.text
    assert "Runtime Testnet Readiness Gate" in response.text
    assert "Artifact Review Workflow" in response.text
    assert "Dry-Run Execution Planner" in response.text
    assert "Read-Only Testnet Connectivity Design Gate" in response.text
    assert "Authenticated Read-Only Account Design Gate" in response.text
    assert "Authenticated Transport And Signing Boundary" in response.text
    assert "Authenticated Transport Runtime Gate" in response.text
    assert "Authenticated Runtime Preflight" in response.text
    assert "Manual Testnet Order Workbench" in response.text
    assert "Create Proposal Preview" in response.text
    assert "Local strategy evaluation only" in response.text
    assert "Confirm current proposal" in response.text
    assert "Refresh open orders" in response.text
    assert "Refresh lifecycle telemetry" in response.text
    assert "Inspect Or Cancel Order" in response.text
    assert "Authenticated Transport Runtime Approval Workflow" in response.text
    assert "Authenticated Read-Only Account Response Shape" in response.text
    assert "Authenticated Read-Only Request/Response Fixtures" in response.text
    assert "create-authenticated-transport-runtime-approval" in response.text
    assert "revoke-authenticated-transport-runtime-approval" in response.text
    assert "authenticated-transport-runtime-checklist" in response.text
    assert "authenticated-transport-runtime-approval-records" in response.text
    assert "Ping is the safer first" in response.text
    assert "BTCUSDT symbol planning metadata" in response.text
    assert "authenticated_read_only_enabled" in response.text
    assert "zero-total assets are" in response.text
    assert "invalid signature, timestamp" in response.text
    assert "A plan is not authorization to execute" in response.text
    assert "auth-material handling rehearsal metadata only" in response.text
    assert "fresh explicit human approval" in response.text
    assert "offline request artifact review/export" in response.text.lower()
    assert "Complete Readiness Evidence" in response.text
    assert "POST /api/v1/operator/runs/evidence" in response.text
    assert "Public status never" in response.text
    assert "Create Review" in response.text
    assert "Record Decision" in response.text
    assert "Review List And Status" in response.text
    assert "create-artifact-review" in response.text
    assert "decide-artifact-review" in response.text
    assert "manual-order-proposal-preview" in response.text
    assert "manual-order-confirm-proposal" in response.text
    assert "manual-order-open-orders" in response.text
    assert "manual-order-status" in response.text
    assert "manual-order-audit" in response.text
    assert "operator_token" in response.text
    assert 'type="password"' in response.text
    assert "postJsonWithOperatorToken" in response.text
    assert "requestProtectedJson" in response.text
    assert "/api/v1/operator/artifact-reviews/" in response.text
    assert "/api/v1/operator/approvals/{approval_id}/revoke" in response.text


async def test_operator_console_artifact_review_ux_avoids_token_persistence(
    client: AsyncClient,
) -> None:
    response = await client.get("/operator")

    assert response.status_code == 200
    page = response.text
    assert "localStorage" not in page
    assert "sessionStorage" not in page
    assert "document.cookie" not in page
    assert "cookie" not in page.lower()
    assert "innerHTML" not in page
    assert "textContent" in page
    assert "createElement" in page
    assert "Authorization" in page
    assert "runtime_exchange_enabled" in page
    assert "No Binance calls" in page
    assert "manual_order_lifecycle" in page
    assert "currentManualOrderProposal" in page
    assert "requestProtectedJson" in page
    assert "refreshManualOrderTelemetry" in page
    assert "pure testnet client boundary" in page.lower()
    assert "/api/v1/operator/read-only-connectivity/ping" in page
    assert "/api/v1/operator/read-only-connectivity/server-time" in page
    assert "/api/v1/operator/read-only-connectivity/exchange-info" in page
    assert "/api/v1/operator/authenticated-read-only-gate" in page
    assert "/api/v1/operator/authenticated-read-only-shape" in page
    assert "/api/v1/operator/authenticated-read-only-fixtures" in page
    assert "/api/v1/operator/authenticated-read-only/account-snapshot" in page
    assert "/api/v1/operator/authenticated-transport-boundary" in page
    assert "/api/v1/operator/authenticated-transport-runtime-gate" in page
    assert "/api/v1/operator/authenticated-runtime-preflight" in page
    assert "/api/v1/operator/strategy/proposal-preview" in page
    assert "/api/v1/operator/manual-testnet-order/proposal-preview" in page
    assert "/api/v1/operator/manual-testnet-order/proposal-confirm" in page
    assert "/api/v1/operator/manual-testnet-order/open-orders" in page
    assert "/api/v1/operator/manual-testnet-order/order" in page
    assert "authenticated_transport_runtime_gate_approval" in page
    assert "refreshAuthenticatedTransportRuntimeWorkflow" in page
    assert "refreshApprovals" in page


async def test_authenticated_transport_runtime_gate_workflow_reuses_protected_approval_api(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path = tmp_path / "approvals.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        before_response = await client.get("/api/v1/operator/authenticated-transport-runtime-gate")
        create_response = await client.post(
            "/api/v1/operator/approvals",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "approval_type": AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
                "scope": "phase30_account_shape_reviewed",
                "reason": "Reviewed Phase 30 account shape evidence",
                "operator_label": "operator-a",
            },
        )
        status_response = await client.get("/api/v1/operator/status")
        after_response = await client.get("/api/v1/operator/authenticated-transport-runtime-gate")

    assert before_response.status_code == 200
    assert create_response.status_code == 201
    assert after_response.status_code == 200
    assert before_response.json()["approval_workflow"]["active_scope_count"] == 0
    assert create_response.json()["approval_type"] == AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE
    status_gate = status_response.json()["authenticated_transport_runtime_gate"]
    assert status_gate["runtime_enabled"] is False
    assert status_gate["authenticated_transport_enabled"] is False
    assert status_gate["authenticated_connectivity_enabled"] is False
    assert status_gate["auth_headers_constructed"] is False
    assert after_response.json()["approval_workflow"]["active_scope_count"] == 1
    assert "phase30_account_shape_reviewed" in after_response.json()["active_approval_scopes"]
    response_text = create_response.text + after_response.text + status_response.text
    assert STRONG_OPERATOR_TOKEN not in response_text
    assert "Authorization: Bearer" not in response_text
    assert "api_secret" not in response_text.lower()
    assert "x-mbx-apikey" not in response_text.lower()


async def test_authenticated_transport_runtime_gate_ignores_other_approval_families_in_status(
    tmp_path: Path,
) -> None:
    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for scope in sorted(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_TRANSPORT_APPROVAL_TYPE,
            scope=scope,
            reason="Recorded under the wrong approval family",
            operator_label="operator-a",
        )

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        operator_approvals_file=str(tmp_path / "approvals.json"),
        run_records_file=str(tmp_path / "runs.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["authenticated_transport_runtime_gate"]["ready"] is False
    assert (
        payload["authenticated_transport_runtime_gate"]["approval_workflow"]["active_scope_count"]
        == 0
    )
    assert payload["approvals"]["active_authenticated_transport_design_approval_scopes"]
    assert payload["approvals"]["active_authenticated_transport_runtime_gate_approval_scopes"] == []


def test_no_exchange_runtime_endpoints_are_added() -> None:
    app = create_app()

    paths: set[str] = set()
    for route in app.routes:
        path = getattr(route, "path", None)
        if isinstance(path, str):
            paths.add(path)
    assert "/api/v1/operator/execution-plan/preview" in paths
    assert "/api/v1/operator/read-only-connectivity/ping" in paths
    assert "/api/v1/operator/read-only-connectivity/server-time" in paths
    assert "/api/v1/operator/read-only-connectivity/exchange-info" in paths
    assert "/api/v1/operator/read-only-connectivity/audit" in paths
    assert "/api/v1/operator/authenticated-read-only-gate" in paths
    assert "/api/v1/operator/authenticated-read-only-shape" in paths
    assert "/api/v1/operator/authenticated-read-only-fixtures" in paths
    assert "/api/v1/operator/authenticated-read-only/account-snapshot" in paths
    assert "/api/v1/operator/manual-testnet-order/proposal-preview" in paths
    assert "/api/v1/operator/strategy/proposal-preview" in paths
    assert "/api/v1/operator/manual-testnet-order/preview" in paths
    assert "/api/v1/operator/manual-testnet-order/proposal-confirm" in paths
    assert "/api/v1/operator/manual-testnet-order/place" in paths
    assert "/api/v1/operator/manual-testnet-order/order" in paths
    assert "/api/v1/operator/manual-testnet-order/open-orders" in paths
    assert "/api/v1/operator/manual-testnet-order/audit" in paths
    assert "/api/v1/operator/authenticated-transport-boundary" in paths
    assert "/api/v1/operator/authenticated-transport-runtime-gate" in paths
    assert "/api/v1/operator/authenticated-runtime-preflight" in paths
    assert not any(
        path.startswith("/api/v1/exchange")
        or path.startswith("/api/v1/operator/exchange")
        or path.startswith("/api/v1/operator/testnet-client")
        for path in paths
    )


async def test_local_operator_public_routes_start_without_token_or_local_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_records_path = tmp_path / "missing" / "runs.json"
    approvals_path = tmp_path / "missing" / "approvals.json"
    pause_path = tmp_path / "missing" / "pause.json"
    artifact_reviews_path = tmp_path / "missing" / "artifact_reviews.json"
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("OPERATOR_TOKEN", "")
    monkeypatch.setenv("RUN_RECORDS_FILE", str(run_records_path))
    monkeypatch.setenv("OPERATOR_APPROVALS_FILE", str(approvals_path))
    monkeypatch.setenv("OPERATIONAL_PAUSE_FILE", str(pause_path))
    monkeypatch.setenv("ARTIFACT_REVIEWS_FILE", str(artifact_reviews_path))
    get_settings.cache_clear()
    app = create_app()
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        responses = [
            await asyncio.wait_for(client.get(path), timeout=1.0)
            for path in (
                "/health",
                "/operator",
                "/api/v1/operator/status",
                "/api/v1/operator/pre-testnet",
                "/api/v1/operator/testnet-readiness",
                "/api/v1/operator/read-only-connectivity-gate",
                "/api/v1/operator/authenticated-read-only-gate",
                "/api/v1/operator/authenticated-read-only-shape",
                "/api/v1/operator/authenticated-read-only-fixtures",
                "/api/v1/operator/authenticated-read-only/account-snapshot",
                "/api/v1/operator/authenticated-transport-boundary",
                "/api/v1/operator/authenticated-transport-runtime-gate",
                "/api/v1/operator/authenticated-runtime-preflight",
                "/api/v1/operator/execution-plan/preview",
            )
        ]

    assert [response.status_code for response in responses] == [
        200,
        200,
        200,
        200,
        200,
        200,
        200,
        200,
        200,
        405,
        200,
        200,
        200,
        200,
    ]
    assert responses[0].json()["environment"] == "local"
    assert responses[2].json()["status"] == "ok"
    assert responses[3].json()["report_only"] is True
    assert responses[4].json()["report_only"] is True
    assert responses[5].json()["report_only"] is True
    assert responses[5].json()["read_only_connectivity_enabled"] is False
    assert responses[6].json()["report_only"] is True
    assert responses[6].json()["authenticated_read_only_enabled"] is False
    assert responses[7].json()["report_only"] is True
    assert responses[7].json()["raw_payload_exposed"] is False
    assert responses[8].json()["transport_implemented"] is False
    assert responses[8].json()["failure_policy_examples"][0]["non_executable"] is True
    assert responses[9].status_code == 405
    assert responses[10].json()["report_only"] is True
    assert responses[10].json()["auth_headers_constructed"] is False
    assert responses[11].json()["report_only"] is True
    assert responses[11].json()["runtime_enabled"] is False
    assert responses[12].json()["report_only"] is True
    assert responses[12].json()["authenticated_connectivity_enabled"] is False
    assert responses[13].json()["executable"] is False
    assert not run_records_path.exists()
    assert not approvals_path.exists()
    assert not pause_path.exists()
    assert not artifact_reviews_path.exists()
    get_settings.cache_clear()


async def test_authenticated_read_only_gate_endpoint_stays_design_only_when_approved(
    tmp_path: Path,
) -> None:
    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for scope in sorted(REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_READ_ONLY_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 29 test",
            operator_label="operator-a",
        )

    app = create_app()
    app.dependency_overrides[get_approval_repository] = lambda: approvals
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/authenticated-read-only-gate")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ready"] is True
    assert payload["approval_type"] == "authenticated_read_only_design_approval"
    assert payload["authenticated_read_only_enabled"] is False
    assert payload["runtime_exchange_enabled"] is False
    assert payload["connectivity_enabled"] is False
    assert payload["credential_values_used"] is False
    assert payload["signing_used"] is False
    assert payload["intended_first_endpoint"]["key"] == "account_snapshot"
    assert "api_secret" not in response.text
    assert "authorization" not in response.text.lower()


async def test_authenticated_read_only_shape_endpoint_returns_sanitized_schema_only() -> None:
    app = create_app()
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/authenticated-read-only-shape")

    assert response.status_code == 200
    payload = response.json()
    assert payload["endpoint_key"] == "account_snapshot"
    assert payload["schema_version"] == "phase30.account_snapshot.v1"
    assert payload["report_only"] is True
    assert payload["authenticated_read_only_enabled"] is False
    assert payload["runtime_exchange_enabled"] is False
    assert payload["connectivity_enabled"] is False
    assert payload["credential_values_used"] is False
    assert payload["signing_used"] is False
    assert payload["raw_payload_exposed"] is False
    assert payload["allowed_top_level_fields"] == [
        "snapshot_kind",
        "account_type",
        "permissions",
        "balances",
        "as_of",
        "metadata",
    ]
    assert payload["allowed_balance_fields"] == ["asset", "free", "locked", "total"]
    assert "makerCommission" in payload["excluded_raw_fields"]
    assert "updateTime" in payload["excluded_raw_fields"]
    assert payload["sample_response"]["metadata"]["audit_reference"]["transport_enabled"] is False
    assert "authorization" not in response.text.lower()
    assert "api_secret" not in response.text.lower()
    assert "signature" not in response.text.lower()


async def test_authenticated_read_only_fixtures_endpoint_returns_safe_local_examples_only() -> None:
    app = create_app()
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/authenticated-read-only-fixtures")

    assert response.status_code == 200
    payload = response.json()
    assert payload["endpoint_key"] == "account_snapshot"
    assert payload["fixture_version"] == "phase32.authenticated_account_fixture.v1"
    assert payload["sanitized_shape_schema_version"] == "phase30.account_snapshot.v1"
    assert payload["report_only"] is True
    assert payload["authenticated_read_only_enabled"] is False
    assert payload["connectivity_enabled"] is False
    assert payload["transport_implemented"] is False
    assert payload["signing_implemented"] is False
    assert payload["auth_headers_constructed"] is False
    assert payload["runtime_exchange_enabled"] is False
    assert payload["credential_values_used"] is False
    assert payload["settings_secrets_used"] is False
    assert payload["request_fixture"]["endpoint_path"] == "/api/v3/account"
    assert payload["request_fixture"]["request_scope"]["signature_attached"] is False
    assert payload["raw_response_fixture"]["accountAlias"] == "<fixture_account_alias>"
    assert payload["raw_response_fixture"]["uid"] == "<fixture_uid>"
    assert payload["sanitized_response_fixture"]["metadata"]["fixture_source"] == (
        "phase32_local_safe_placeholder"
    )
    assert payload["failure_policy_examples"][0]["non_executable"] is True
    response_text = response.text.lower()
    assert "authorization:" not in response_text
    assert "bearer " not in response_text
    assert "x-mbx-apikey" not in response_text
    assert '"signature":' not in response_text
    assert "api_secret" not in response_text


async def test_authenticated_transport_boundary_endpoint_stays_design_only_when_approved(
    tmp_path: Path,
) -> None:
    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for scope in sorted(REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_TRANSPORT_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 31 test",
            operator_label="operator-a",
        )

    app = create_app()
    app.dependency_overrides[get_approval_repository] = lambda: approvals
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/authenticated-transport-boundary")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ready"] is True
    assert payload["approval_type"] == "authenticated_transport_design_approval"
    assert payload["authenticated_connectivity_enabled"] is False
    assert payload["transport_implemented"] is False
    assert payload["signing_implemented"] is False
    assert payload["auth_headers_constructed"] is False
    assert payload["runtime_exchange_enabled"] is False
    assert payload["credential_values_used"] is False
    assert payload["settings_secrets_used"] is False
    assert "api_secret" not in response.text.lower()
    assert "authorization" not in response.text.lower()
    assert "x-mbx-apikey" not in response.text.lower()


async def test_authenticated_runtime_preflight_endpoint_stays_report_only_when_ready(
    tmp_path: Path,
) -> None:
    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for scope in sorted(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 35 test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_TRANSPORT_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 35 test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_READ_ONLY_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 35 test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 35 test",
            operator_label="operator-a",
        )

    reviews = LocalArtifactReviewRepository(tmp_path / "artifact_reviews.json")
    review = reviews.create_review(
        artifact_digest="b" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    reviews.record_decision(
        review.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/authenticated-runtime-preflight")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ready"] is True
    assert payload["approval_type"] == "authenticated_runtime_preflight_approval"
    assert payload["report_only"] is True
    assert payload["authenticated_connectivity_enabled"] is False
    assert payload["transport_implemented"] is False
    assert payload["signing_implemented"] is False
    assert payload["auth_headers_constructed"] is False
    assert payload["runtime_exchange_enabled"] is False
    assert payload["credential_values_used"] is False
    assert payload["settings_secrets_used"] is False
    assert payload["approved_artifact_review_present"] is True
    assert [item["key"] for item in payload["checklist"]] == [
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
    response_text = response.text.lower()
    assert "authorization:" not in response_text
    assert "bearer " not in response_text
    assert "x-mbx-apikey" not in response_text
    assert '"signature":' not in response_text
    assert "api_secret=" not in response_text


async def test_operator_status_keeps_authenticated_read_only_gate_separate_from_other_approvals(
    tmp_path: Path,
) -> None:
    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for scope in sorted(REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS):
        approvals.create_approval(
            approval_type=READ_ONLY_CONNECTIVITY_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 29 separation test",
            operator_label="operator-a",
        )

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        operator_approvals_file=str(tmp_path / "approvals.json"),
        run_records_file=str(tmp_path / "runs.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["read_only_connectivity_gate"]["ready"] is True
    assert payload["authenticated_read_only_gate"]["ready"] is False
    assert payload["approvals"]["active_read_only_connectivity_approval_scopes"]
    assert payload["approvals"]["active_authenticated_read_only_design_approval_scopes"] == []
    assert payload["approvals"]["active_authenticated_transport_design_approval_scopes"] == []


async def test_operator_status_keeps_authenticated_transport_boundary_separate_from_other_approvals(
    tmp_path: Path,
) -> None:
    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for scope in sorted(REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_TRANSPORT_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 31 separation test",
            operator_label="operator-a",
        )

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        operator_approvals_file=str(tmp_path / "approvals.json"),
        run_records_file=str(tmp_path / "runs.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["authenticated_transport_boundary"]["ready"] is True
    assert payload["authenticated_read_only_gate"]["ready"] is False
    assert payload["approvals"]["active_authenticated_transport_design_approval_scopes"]
    assert payload["approvals"]["active_authenticated_read_only_design_approval_scopes"] == []


async def test_operator_status_keeps_authenticated_runtime_preflight_separate_from_other_approvals(
    tmp_path: Path,
) -> None:
    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for scope in sorted(REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
            scope=scope,
            reason="Recorded under the wrong approval family",
            operator_label="operator-a",
        )

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        operator_approvals_file=str(tmp_path / "approvals.json"),
        run_records_file=str(tmp_path / "runs.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["authenticated_runtime_preflight"]["ready"] is False
    assert payload["authenticated_runtime_preflight"]["progress"]["active_scope_count"] == 0
    assert payload["approvals"]["active_authenticated_transport_runtime_gate_approval_scopes"]
    assert payload["approvals"]["active_authenticated_runtime_preflight_approval_scopes"] == []


def _seed_phase_26_api_state(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    approvals_path = tmp_path / "approvals.json"
    reviews_path = tmp_path / "artifact_reviews.json"
    runs_path = tmp_path / "runs.json"
    pause_path = tmp_path / "pause.json"
    connectivity_audit_path = tmp_path / "connectivity_audit.json"

    approvals = LocalApprovalRepository(approvals_path)
    for scope in sorted(REQUIRED_PRE_TESTNET_APPROVALS):
        approvals.create_approval(
            approval_type="pre_testnet_readiness",
            scope=scope,
            reason="Approved for phase 26 API test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_HUMAN_APPROVALS - {"testnet_artifact_reviewed"}):
        approvals.create_approval(
            approval_type="testnet_readiness",
            scope=scope,
            reason="Approved for phase 26 API test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS):
        approvals.create_approval(
            approval_type=READ_ONLY_CONNECTIVITY_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 26 API test",
            operator_label="operator-a",
        )

    reviews = LocalArtifactReviewRepository(reviews_path)
    review = reviews.create_review(
        artifact_digest="a" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    reviews.record_decision(
        review.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )

    runs = LocalRunRecordRepository(runs_path)
    for workflow_type in (
        WorkflowType.OFFLINE_IMPORT,
        WorkflowType.OFFLINE_BACKTEST,
        WorkflowType.PAPER_OPERATION,
    ):
        started = runs.start_run(
            workflow_type=workflow_type,
            config_payload={"mode": workflow_type.value},
            input_payload={"source": "phase-26-api-test"},
            provenance={"source": "phase-26-api-test"},
        )
        runs.complete_run(started.run_id, summary={"workflow": workflow_type.value})

    return approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path


def _seed_phase_36_api_state(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_26_api_state(tmp_path)
    )
    approvals = LocalApprovalRepository(approvals_path)
    for scope in sorted(REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_READ_ONLY_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 36 API test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_TRANSPORT_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 36 API test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 36 API test",
            operator_label="operator-a",
        )
    for scope in sorted(REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS):
        approvals.create_approval(
            approval_type=AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
            scope=scope,
            reason="Approved for phase 36 API test",
            operator_label="operator-a",
        )
    return approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path


async def test_read_only_connectivity_ping_requires_operator_token(tmp_path: Path) -> None:
    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_26_api_state(tmp_path)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token="",
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
        read_only_connectivity_runtime={"enabled": True},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/api/v1/operator/read-only-connectivity/ping")

    assert response.status_code == 403
    assert response.json() == {"detail": "Operator token is not configured"}


async def test_read_only_connectivity_ping_success_and_audit_listing(tmp_path: Path) -> None:
    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_26_api_state(tmp_path)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
        read_only_connectivity_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 300.0,
        },
    )

    async def success_transport(url: str, timeout_seconds: float) -> httpx.Response:
        assert url == "https://testnet.binance.vision/api/v3/ping"
        assert timeout_seconds == 1.0
        return httpx.Response(200, json={})

    app.dependency_overrides[get_ping_transport] = lambda: success_transport
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/read-only-connectivity/ping",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        audit_response = await client.get("/api/v1/operator/read-only-connectivity/audit")

    assert response.status_code == 200
    payload = response.json()
    assert payload["operation"] == "ping"
    assert payload["status"] == "succeeded"
    assert payload["reachable"] is True
    assert payload["runtime_exchange_enabled"] is False
    assert payload["credential_values_used"] is False
    assert payload["audit_record"]["endpoint_path"] == "/api/v3/ping"
    assert payload["audit_record"]["http_status_code"] == 200

    assert audit_response.status_code == 200
    audit_payload = audit_response.json()
    assert audit_payload["available_operations"] == ["ping", "server_time", "exchange_info"]
    assert audit_payload["count"] == 1
    assert audit_payload["records"][0]["status"] == "succeeded"


async def test_read_only_connectivity_server_time_success_and_audit_listing(tmp_path: Path) -> None:
    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_26_api_state(tmp_path)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
        read_only_connectivity_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 300.0,
        },
    )

    async def success_transport(url: str, timeout_seconds: float) -> httpx.Response:
        assert url == "https://testnet.binance.vision/api/v3/time"
        assert timeout_seconds == 1.0
        return httpx.Response(200, json={"serverTime": 1760000000000})

    app.dependency_overrides[get_server_time_transport] = lambda: success_transport
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/read-only-connectivity/server-time",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        audit_response = await client.get("/api/v1/operator/read-only-connectivity/audit")

    assert response.status_code == 200
    payload = response.json()
    assert payload["operation"] == "server_time"
    assert payload["status"] == "succeeded"
    assert payload["reachable"] is True
    assert payload["audit_record"]["endpoint_path"] == "/api/v3/time"
    assert payload["audit_record"]["response_metadata"] == {"server_time_epoch_ms": 1760000000000}

    assert audit_response.status_code == 200
    audit_payload = audit_response.json()
    assert audit_payload["count"] == 1
    assert audit_payload["records"][0]["operation"] == "server_time"
    assert audit_payload["records"][0]["response_metadata"] == {
        "server_time_epoch_ms": 1760000000000
    }


async def test_read_only_connectivity_exchange_info_success_is_bounded_and_audited(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_26_api_state(tmp_path)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
        read_only_connectivity_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 300.0,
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
                "symbols": [
                    {
                        "symbol": "BTCUSDT",
                        "status": "TRADING",
                        "baseAsset": "BTC",
                        "quoteAsset": "USDT",
                        "baseAssetPrecision": 8,
                        "quoteAssetPrecision": 8,
                        "permissions": ["SPOT", "MARGIN"],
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
                "rateLimits": [{"rateLimitType": "REQUEST_WEIGHT", "limit": 6000}],
            },
        )

    app.dependency_overrides[get_exchange_info_transport] = lambda: success_transport
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/read-only-connectivity/exchange-info",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        audit_response = await client.get("/api/v1/operator/read-only-connectivity/audit")

    assert response.status_code == 200
    payload = response.json()
    assert payload["operation"] == "exchange_info"
    assert payload["status"] == "succeeded"
    assert payload["reachable"] is True
    assert payload["audit_record"]["endpoint_path"] == "/api/v3/exchangeInfo?symbol=BTCUSDT"
    assert payload["market_metadata"] == {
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
    response_text = response.text
    assert "timezone" not in response_text
    assert "rateLimits" not in response_text
    assert "permissions" not in response_text
    assert '"symbols"' not in response_text

    assert audit_response.status_code == 200
    audit_payload = audit_response.json()
    assert audit_payload["count"] == 1
    assert audit_payload["records"][0]["operation"] == "exchange_info"
    assert audit_payload["records"][0]["response_metadata"] == payload["market_metadata"]


async def test_read_only_connectivity_exchange_info_timeout_returns_504_and_persists_audit(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_26_api_state(tmp_path)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
        read_only_connectivity_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def timeout_transport(url: str, timeout_seconds: float) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("GET", url))

    app.dependency_overrides[get_exchange_info_transport] = lambda: timeout_transport
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/read-only-connectivity/exchange-info",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        audit_response = await client.get("/api/v1/operator/read-only-connectivity/audit")

    assert response.status_code == 504
    assert response.json()["detail"]["audit_record"]["status"] == "timeout"
    assert response.json()["detail"]["audit_record"]["operation"] == "exchange_info"
    assert audit_response.json()["records"][0]["operation"] == "exchange_info"
    assert audit_response.json()["records"][0]["status"] == "timeout"


async def test_read_only_connectivity_server_time_timeout_returns_504_and_persists_audit(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_26_api_state(tmp_path)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
        read_only_connectivity_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def timeout_transport(url: str, timeout_seconds: float) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("GET", url))

    app.dependency_overrides[get_server_time_transport] = lambda: timeout_transport
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/read-only-connectivity/server-time",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        audit_response = await client.get("/api/v1/operator/read-only-connectivity/audit")

    assert response.status_code == 504
    assert response.json()["detail"]["audit_record"]["status"] == "timeout"
    assert response.json()["detail"]["audit_record"]["operation"] == "server_time"
    assert audit_response.json()["records"][0]["operation"] == "server_time"
    assert audit_response.json()["records"][0]["status"] == "timeout"


async def test_read_only_connectivity_ping_timeout_returns_504_and_persists_audit(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_26_api_state(tmp_path)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
        read_only_connectivity_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def timeout_transport(url: str, timeout_seconds: float) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("GET", url))

    app.dependency_overrides[get_ping_transport] = lambda: timeout_transport
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/read-only-connectivity/ping",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        audit_response = await client.get("/api/v1/operator/read-only-connectivity/audit")

    assert response.status_code == 504
    assert response.json()["detail"]["audit_record"]["status"] == "timeout"
    assert response.json()["detail"]["audit_record"]["runtime_exchange_enabled"] is False
    assert audit_response.json()["records"][0]["status"] == "timeout"


async def test_read_only_connectivity_routes_degrade_gracefully_when_audit_json_is_corrupt(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_26_api_state(tmp_path)
    )
    connectivity_audit_path.write_text("{not-json", encoding="utf-8")
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
        read_only_connectivity_runtime={"enabled": False},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        status_response = await client.get("/api/v1/operator/status")
        audit_response = await client.get("/api/v1/operator/read-only-connectivity/audit")
        ping_response = await client.post(
            "/api/v1/operator/read-only-connectivity/ping",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert status_response.status_code == 200
    assert (
        status_response.json()["read_only_connectivity_runtime"]["audit_storage"]["degraded"]
        is True
    )
    assert (
        "audit store load failed"
        in status_response.json()["read_only_connectivity_runtime"]["audit_storage"]["reason"]
    )
    assert audit_response.status_code == 200
    assert audit_response.json()["storage"]["degraded"] is True
    assert audit_response.json()["records"] == []
    assert ping_response.status_code == 403
    assert ping_response.json()["detail"]["audit_record"]["status"] == "blocked"
    assert ping_response.json()["detail"]["audit_storage"]["degraded"] is True
    assert ping_response.json()["detail"]["audit_storage"]["recovery_required"] is True
    assert ping_response.json()["detail"]["audit_storage"]["quarantine_path"] is not None
    assert ping_response.json()["detail"]["audit_storage"]["quarantine_path"] == "<local_path>"


@pytest.mark.parametrize(
    ("scenario", "expected_status_code", "expected_status"),
    [
        ("blocked", 403, "blocked"),
        ("timeout", 504, "timeout"),
        ("success", 200, "succeeded"),
    ],
)
async def test_read_only_connectivity_ping_preserves_http_behavior_when_audit_write_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    expected_status_code: int,
    expected_status: str,
) -> None:
    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_26_api_state(tmp_path)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
        read_only_connectivity_runtime={
            "enabled": scenario != "blocked",
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 30.0,
        },
    )

    from trade_bot.api import routes

    class FailingAuditRepository(LocalReadOnlyConnectivityAuditRepository):
        def _persist(self) -> None:
            raise OSError("disk full")

    monkeypatch.setattr(routes, "LocalReadOnlyConnectivityAuditRepository", FailingAuditRepository)

    async def transport_fn(url: str, timeout_seconds: float) -> httpx.Response:
        if scenario == "timeout":
            raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("GET", url))
        return httpx.Response(200, json={})

    app.dependency_overrides[get_ping_transport] = lambda: transport_fn
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/read-only-connectivity/ping",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        status_response = await client.get("/api/v1/operator/status")
        audit_response = await client.get("/api/v1/operator/read-only-connectivity/audit")

    assert response.status_code == expected_status_code
    payload = response.json()
    detail_or_payload = payload["detail"] if expected_status_code != 200 else payload
    assert detail_or_payload["audit_record"]["status"] == expected_status
    assert detail_or_payload["audit_storage"]["degraded"] is True
    assert "audit store persist failed" in detail_or_payload["audit_storage"]["reason"]
    assert detail_or_payload["audit_storage"]["recovery_kind"] == "persist_failure"
    assert detail_or_payload["audit_storage"]["fallback_sink_path"] == "<local_path>"
    assert status_response.status_code == 200
    status_audit_storage = status_response.json()["read_only_connectivity_runtime"]["audit_storage"]
    assert status_audit_storage["degraded"] is True
    assert status_audit_storage["recovery_kind"] == "persist_failure"
    assert status_audit_storage["fallback_sink_path"] == "<local_path>"
    assert audit_response.status_code == 200
    assert audit_response.json()["storage"]["degraded"] is True
    assert audit_response.json()["storage"]["recovery_kind"] == "persist_failure"
    assert audit_response.json()["storage"]["fallback_sink_path"] == "<local_path>"
    assert audit_response.json()["count"] == 1


async def test_authenticated_account_snapshot_requires_operator_token(tmp_path: Path) -> None:
    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_36_api_state(tmp_path)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token="",
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
        authenticated_read_only_runtime={"enabled": True},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/api/v1/operator/authenticated-read-only/account-snapshot")

    assert response.status_code == 403
    assert response.json() == {"detail": "Operator token is not configured"}


async def test_authenticated_account_snapshot_success_returns_phase_30_shape_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from trade_bot.operations import authenticated_read_only_runtime as runtime_module

    async def fixed_timestamp(*, timeout_seconds: float, transport: object | None = None) -> object:
        del timeout_seconds, transport
        return SignedRequestTimestamp(
            timestamp_ms="1760000000456",
            server_time_offset_ms=0,
        )

    monkeypatch.setattr(runtime_module, "resolve_signed_request_timestamp", fixed_timestamp)

    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_36_api_state(tmp_path)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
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
        assert parse_qs(urlsplit(url).query)["timestamp"] == ["1760000000456"]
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
                    {"asset": "ETH", "free": "5.00000000", "locked": "0.00000000"},
                ],
                "updateTime": 1760000000000,
                "uid": "12345",
                "accountAlias": "alias",
            },
        )

    app.dependency_overrides[get_authenticated_account_snapshot_transport] = lambda: (
        success_transport
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/authenticated-read-only/account-snapshot",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        audit_response = await client.get(
            "/api/v1/operator/authenticated-read-only/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert tuple(payload) == (
        "snapshot_kind",
        "account_type",
        "permissions",
        "balances",
        "as_of",
        "metadata",
    )
    assert payload["snapshot_kind"] == "sanitized_account_snapshot"
    assert payload["account_type"] == "SPOT"
    assert payload["permissions"] == ["SPOT"]
    assert payload["balances"] == [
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
    response_text = response.text.lower()
    assert "uid" not in response_text
    assert "accountalias" not in response_text
    assert "signature" not in response_text
    assert "x-mbx-apikey" not in response_text
    assert "placeholder-key" not in response_text
    assert "placeholder-secret" not in response_text
    assert "eth" not in response_text

    assert audit_response.status_code == 200
    audit_payload = audit_response.json()
    assert audit_payload["available_operations"] == ["account_snapshot"]
    assert audit_payload["count"] == 1
    assert audit_payload["records"][0]["status"] == "succeeded"
    assert audit_payload["records"][0]["credential_values_used"] is True
    assert audit_payload["records"][0]["signing_used"] is True


async def test_authenticated_account_snapshot_auth_timeout_and_rate_limit_are_audited(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_36_api_state(tmp_path)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
        authenticated_read_only_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 300.0,
        },
    )
    audit_path = connectivity_audit_path.with_name("authenticated_read_only_runtime_audit.jsonl")
    transport = ASGITransport(app=app)

    async def auth_failure_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        return httpx.Response(
            401,
            json={"code": -1022, "msg": "Signature for this request is not valid."},
        )

    app.dependency_overrides[get_authenticated_account_snapshot_transport] = lambda: (
        auth_failure_transport
    )

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        auth_failure = await client.post(
            "/api/v1/operator/authenticated-read-only/account-snapshot",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert auth_failure.status_code == 502
    assert auth_failure.json()["detail"]["audit_record"]["status"] == "auth_failure"
    assert "signature for this request is not valid" not in auth_failure.text.lower()

    audit_path.unlink(missing_ok=True)

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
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

    app.dependency_overrides[get_authenticated_account_snapshot_transport] = lambda: (
        success_transport
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        first = await client.post(
            "/api/v1/operator/authenticated-read-only/account-snapshot",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        second = await client.post(
            "/api/v1/operator/authenticated-read-only/account-snapshot",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["detail"]["audit_record"]["status"] == "rate_limited"

    app = create_app()
    timeout_connectivity_audit_path = tmp_path / "timeout-scope" / "connectivity_audit.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(timeout_connectivity_audit_path),
        authenticated_read_only_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 1.0,
        },
    )

    async def timeout_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("GET", url))

    app.dependency_overrides[get_authenticated_account_snapshot_transport] = lambda: (
        timeout_transport
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        timeout_response = await client.post(
            "/api/v1/operator/authenticated-read-only/account-snapshot",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert timeout_response.status_code == 504
    assert timeout_response.json()["detail"]["audit_record"]["status"] == "timeout"


async def test_authenticated_account_snapshot_mapping_failure_response_and_audit_stay_bounded(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path, reviews_path, runs_path, pause_path, connectivity_audit_path = (
        _seed_phase_36_api_state(tmp_path)
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(connectivity_audit_path),
        authenticated_read_only_runtime={
            "enabled": True,
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 60.0,
        },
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

    app.dependency_overrides[get_authenticated_account_snapshot_transport] = lambda: (
        invalid_payload_transport
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/authenticated-read-only/account-snapshot",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        audit_response = await client.get(
            "/api/v1/operator/authenticated-read-only/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert response.status_code == 502
    payload = response.json()["detail"]
    assert payload["audit_record"]["status"] == "mapping_error"
    assert payload["audit_record"]["response_metadata"] == {
        "mapping_policy": "update_time_non_negative_int_required",
        "response_digest": payload["audit_record"]["response_metadata"]["response_digest"],
    }
    assert len(payload["audit_record"]["response_metadata"]["response_digest"]) == 64

    assert audit_response.status_code == 200
    audit_payload = audit_response.json()
    assert audit_payload["count"] == 1
    assert audit_payload["records"][0]["status"] == "mapping_error"
    assert audit_payload["records"][0]["response_metadata"] == {
        "mapping_policy": "update_time_non_negative_int_required",
        "response_digest": audit_payload["records"][0]["response_metadata"]["response_digest"],
    }

    combined_text = (response.text + audit_response.text).lower()
    assert "raw-body" not in combined_text
    assert "placeholder-secret" not in combined_text
    assert "authorization=bearer" not in combined_text
    assert "private.json" not in combined_text


async def test_manual_testnet_order_endpoints_require_operator_token_and_audit_auth_failure(
    tmp_path: Path,
) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        operator_token="",
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        responses = [
            await client.post(
                "/api/v1/operator/manual-testnet-order/proposal-preview",
                json={
                    "signalType": "long_pullback",
                    "entry": "25000.00",
                    "stop": "24000.00",
                    "target": "27000.00",
                },
            ),
            await client.post(
                "/api/v1/operator/manual-testnet-order/preview",
                json={
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "LIMIT",
                    "quantity": "0.00100000",
                    "price": "25000.00",
                },
            ),
            await client.get(
                "/api/v1/operator/manual-testnet-order/order",
                params={"orderId": "123456789"},
            ),
            await client.get("/api/v1/operator/manual-testnet-order/open-orders"),
            await client.delete(
                "/api/v1/operator/manual-testnet-order/order",
                params={"orderId": "123456789"},
            ),
            await client.post(
                "/api/v1/operator/manual-testnet-order/proposal-confirm",
                json={
                    "proposalId": "mtp-missing",
                    "preview": {
                        "symbol": "BTCUSDT",
                        "side": "BUY",
                        "type": "LIMIT",
                        "quantity": "0.00100000",
                        "price": "25000.00",
                    },
                },
            ),
        ]
        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert [response.status_code for response in responses] == [403, 403, 403, 403, 403, 403]
    assert all(
        response.json()["detail"]["message"] == "Operator token is not configured"
        for response in responses
    )
    assert audit_response.status_code == 403
    assert audit_response.json()["detail"] == "Operator token is not configured"


async def test_operator_audit_endpoints_require_operator_token(tmp_path: Path) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        unauthorized_operator = await client.get("/api/v1/operator/audit")
        unauthorized_authenticated = await client.get(
            "/api/v1/operator/authenticated-read-only/audit"
        )
        unauthorized_manual = await client.get("/api/v1/operator/manual-testnet-order/audit")
        authorized_operator = await client.get(
            "/api/v1/operator/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        authorized_authenticated = await client.get(
            "/api/v1/operator/authenticated-read-only/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        authorized_manual = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert unauthorized_operator.status_code == 401
    assert unauthorized_operator.json()["detail"] == "Invalid operator token"
    assert unauthorized_authenticated.status_code == 401
    assert unauthorized_authenticated.json()["detail"] == "Invalid operator token"
    assert unauthorized_manual.status_code == 401
    assert unauthorized_manual.json()["detail"] == "Invalid operator token"
    assert authorized_operator.status_code == 200
    assert authorized_authenticated.status_code == 200
    assert authorized_manual.status_code == 200


def _seed_manual_testnet_order_runtime_state(tmp_path: Path) -> None:
    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for approval_type, scopes in (
        ("pre_testnet_readiness", REQUIRED_PRE_TESTNET_APPROVALS),
        ("testnet_readiness", REQUIRED_HUMAN_APPROVALS),
        (AUTHENTICATED_READ_ONLY_APPROVAL_TYPE, REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS),
        (AUTHENTICATED_TRANSPORT_APPROVAL_TYPE, REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS),
        (
            AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
            REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS,
        ),
        (
            AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
            REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS,
        ),
    ):
        for scope in sorted(scopes):
            approvals.create_approval(
                approval_type=approval_type,
                scope=scope,
                reason="Enable manual order test",
                operator_label="operator-a",
            )
    reviews = LocalArtifactReviewRepository(tmp_path / "artifact_reviews.json")
    review = reviews.create_review(
        artifact_digest="f" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    reviews.record_decision(
        review.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )
    runs = LocalRunRecordRepository(tmp_path / "runs.json")
    for workflow in (
        WorkflowType.OFFLINE_IMPORT,
        WorkflowType.OFFLINE_BACKTEST,
        WorkflowType.PAPER_OPERATION,
    ):
        started = runs.start_run(
            workflow_type=workflow,
            config_payload={"workflow": workflow.value},
            input_payload={"source": "manual-order-test"},
            provenance={"source": "manual-order-test"},
        )
        runs.complete_run(started.run_id, summary={"workflow": workflow.value})


def _strategy_snapshot_payload(*, blocked: bool = False) -> dict[str, object]:
    one_hour = {
        "timeframe": "1h",
        "currentIndex": 100,
        "close": "102050.00",
        "high": "102120.00",
        "low": "101900.00",
        "emaFast": "101980.00",
        "emaMid": "101600.00",
        "emaSlow": "101100.00",
        "atr": "180.00",
        "adx": "25.00",
        "plusDi": "29.00",
        "minusDi": "13.00",
        "structure": "bullish",
        "trend": "bullish",
        "momentum": "2.00",
        "previousMomentum": "1.00",
        "nearestSupport": "101900.00",
        "nearestResistance": "101980.00" if not blocked else "102500.00",
        "lastSwingLow": "101600.00",
        "breakOfStructure": True,
        "closed": True,
    }
    if blocked:
        one_hour["low"] = "102020.00"
        one_hour["emaFast"] = "102100.00"
    return {
        "label": "operator-btc-scan",
        "equity": "900",
        "currentOpenPositions": 0,
        "limitState": {
            "dailyLossFraction": "0",
            "weeklyLossFraction": "0",
            "consecutiveLosses": 0,
            "barsSinceLastLoss": None,
        },
        "fourHour": {
            "timeframe": "4h",
            "currentIndex": 400,
            "close": "102000.00",
            "high": "102500.00",
            "low": "100800.00",
            "emaFast": "101200.00",
            "emaMid": "100500.00",
            "emaSlow": "99200.00",
            "atr": "900.00",
            "adx": "28.00",
            "plusDi": "31.00",
            "minusDi": "14.00",
            "structure": "bullish",
            "trend": "bullish",
            "closed": True,
        },
        "oneHour": one_hour,
    }


async def test_manual_testnet_order_preview_success_shape(tmp_path: Path) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    from trade_bot.operations.approvals import LocalApprovalRepository

    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for approval_type, scopes in (
        ("pre_testnet_readiness", REQUIRED_PRE_TESTNET_APPROVALS),
        ("testnet_readiness", REQUIRED_HUMAN_APPROVALS),
        (AUTHENTICATED_READ_ONLY_APPROVAL_TYPE, REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS),
        (AUTHENTICATED_TRANSPORT_APPROVAL_TYPE, REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS),
        (
            AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
            REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS,
        ),
        (
            AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
            REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS,
        ),
    ):
        for scope in sorted(scopes):
            approvals.create_approval(
                approval_type=approval_type,
                scope=scope,
                reason="Enable manual order test",
                operator_label="operator-a",
            )
    reviews = LocalArtifactReviewRepository(tmp_path / "artifact_reviews.json")
    review = reviews.create_review(
        artifact_digest="f" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    reviews.record_decision(
        review.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )
    runs = LocalRunRecordRepository(tmp_path / "runs.json")
    for workflow in (
        WorkflowType.OFFLINE_IMPORT,
        WorkflowType.OFFLINE_BACKTEST,
        WorkflowType.PAPER_OPERATION,
    ):
        started = runs.start_run(
            workflow_type=workflow,
            config_payload={"workflow": workflow.value},
            input_payload={"source": "manual-order-test"},
            provenance={"source": "manual-order-test"},
        )
        runs.complete_run(started.run_id, summary={"workflow": workflow.value})

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/manual-testnet-order/preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "quantity": "0.00100000",
                "price": "25000.00",
                "clientOrderId": "preview-canary-1",
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["preview_kind"] == "manual_testnet_limit_buy_preview"
    assert payload["order"]["symbol"] == "BTCUSDT"
    assert payload["order"]["type"] == "LIMIT"
    assert payload["order"]["notional"] == "25.00"


async def test_manual_testnet_order_place_endpoint_blocks_when_execution_flag_disabled(
    tmp_path: Path,
) -> None:
    """RES-001: the kill-switch surfaces as an explicit 403 at the API boundary.

    All approvals and artifacts are seeded, so only the missing
    testnet_execution.enabled flag can block placement.
    """
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/manual-testnet-order/place",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "strategy": "long_pullback",
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "quantity": "0.00100000",
                "price": "25000.00",
                "clientOrderId": "disabled-flag-api-canary-1",
            },
        )

    assert response.status_code == 403
    detail = response.json()["detail"]
    assert "testnet_execution.enabled" in detail["message"]
    assert detail["audit_record"]["status"] == "blocked"
    assert detail["audit_record"]["reason"].startswith("Testnet execution is disabled")


async def test_manual_testnet_order_signal_proposal_preview_is_local_only_and_never_places(
    tmp_path: Path,
) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        proposal_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "signalType": "long_pullback",
                "entry": "25000.12990000",
                "stop": "24500.00000000",
                "target": "26000.00000000",
                "timeframe": "1h",
                "clientOrderId": "signal-canary-1",
            },
        )
        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert proposal_response.status_code == 200
    payload = proposal_response.json()
    assert payload["proposal_kind"] == "manual_testnet_limit_buy_signal_preview_proposal"
    assert payload["preview"]["preview_kind"] == "manual_testnet_limit_buy_preview"
    assert payload["preview"]["order"] == {
        "symbol": "BTCUSDT",
        "side": "BUY",
        "type": "LIMIT",
        "time_in_force": "GTC",
        "quantity": "0.00099999",
        "price": "25000.12",
        "notional": "25.00",
        "client_order_id": "signal-canary-1",
    }
    assert payload["metadata"]["automated_placement"] is False
    assert payload["proposal"]["requires_explicit_confirmation"] is True
    assert audit_response.status_code == 200
    assert audit_response.json()["records"][0]["operation"] == "manual_limit_buy_preview_proposal"
    assert all(
        record["operation"] != "manual_limit_buy_place"
        for record in audit_response.json()["records"]
    )
    repo = LocalManualTestnetOrderProposalRepository(
        tmp_path / "manual_testnet_order_proposals.json"
    )
    assert len(repo.list_records()) == 1


async def test_strategy_signal_preview_returns_reasoning_without_auto_place(tmp_path: Path) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/strategy/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={"marketSnapshot": _strategy_snapshot_payload(blocked=True)},
        )
        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        operator_audit_response = await client.get(
            "/api/v1/operator/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        status_response = await client.get("/api/v1/operator/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["evaluation"]["state"] in {"blocked", "no_signal"}
    assert payload["evaluation"]["proposal_created"] is False
    assert payload["evaluation"]["explanation"]["blocked_checks"]
    assert payload["metadata"]["automated_placement"] is False
    assert all(
        record["operation"] != "manual_limit_buy_place"
        for record in audit_response.json()["records"]
    )
    assert status_response.json()["strategy_signal_runtime"]["audit_count"] == 1
    assert status_response.json()["strategy_signal_runtime"]["last_audit"]["reason_code"] in {
        "blocked",
        "no_signal",
    }
    assert any(
        entry["entry_type"] == "strategy_signal_runtime_audit"
        for entry in operator_audit_response.json()["entries"]
    )


async def test_strategy_signal_preview_creates_confirmable_proposal_and_reuses_stored_snapshot(
    tmp_path: Path,
) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        # Regression baseline: 1h setup / 4h context (TFS-09).
        trading={"setup_timeframe": "1h"},
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        first = await client.post(
            "/api/v1/operator/strategy/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={"marketSnapshot": _strategy_snapshot_payload()},
        )
        second = await client.post(
            "/api/v1/operator/strategy/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={"useStoredSnapshot": True},
        )
        status_response = await client.get("/api/v1/operator/status")
        operator_audit_response = await client.get(
            "/api/v1/operator/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert first.status_code == 200
    assert second.status_code == 200
    first_payload = first.json()
    second_payload = second.json()
    assert first_payload["evaluation"]["state"] == "preview_ready"
    assert first_payload["proposal"]["requires_explicit_confirmation"] is True
    assert first_payload["preview"]["order"]["symbol"] == "BTCUSDT"
    assert first_payload["preview"]["order"]["side"] == "BUY"
    assert first_payload["preview"]["order"]["type"] == "LIMIT"
    assert first_payload["preview"]["order"]["time_in_force"] == "GTC"
    assert first_payload["metadata"]["automated_placement"] is False
    assert second_payload["evaluation"]["snapshot_source"] == "stored_operator_snapshot"
    assert status_response.json()["strategy_signal_runtime"]["latest_evaluation"]["state"] == (
        "preview_ready"
    )
    assert status_response.json()["strategy_signal_runtime"]["audit_count"] == 2
    assert status_response.json()["strategy_signal_runtime"]["last_audit"]["reason_code"] == (
        "proposal_created"
    )
    assert any(
        entry["entry_type"] == "strategy_signal_runtime_audit"
        for entry in operator_audit_response.json()["entries"]
    )


async def test_strategy_signal_preview_fails_closed_outside_testnet_and_audits_block(
    tmp_path: Path,
) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="paper",
        operator_token=STRONG_OPERATOR_TOKEN,
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/strategy/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={"marketSnapshot": _strategy_snapshot_payload()},
        )
        status_response = await client.get("/api/v1/operator/status")

    assert response.status_code == 403
    detail = response.json()["detail"]
    assert detail["reason_code"] == "testnet_only"
    assert status_response.json()["strategy_signal_runtime"]["latest_evaluation"] is None
    assert status_response.json()["strategy_signal_runtime"]["audit_count"] == 1
    assert status_response.json()["strategy_signal_runtime"]["last_audit"]["reason_code"] == (
        "testnet_only"
    )


async def test_strategy_signal_preview_blocks_stale_stored_snapshot_reuse(tmp_path: Path) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        seeded = await client.post(
            "/api/v1/operator/strategy/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={"marketSnapshot": _strategy_snapshot_payload()},
        )
        assert seeded.status_code == 200
        snapshot_path = tmp_path / "strategy_signal_runtime.json"
        stored = json.loads(snapshot_path.read_text(encoding="utf-8"))
        stored["evaluated_at"] = "2000-01-01T00:00:00+00:00"
        snapshot_path.write_text(
            json.dumps(stored, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        response = await client.post(
            "/api/v1/operator/strategy/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={"useStoredSnapshot": True},
        )
        status_response = await client.get("/api/v1/operator/status")
        operator_audit_response = await client.get(
            "/api/v1/operator/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["reason_code"] == "stored_snapshot_stale"
    assert detail["metadata"]["stored_snapshot_ttl_seconds"] == int(
        STRATEGY_SIGNAL_STORED_SNAPSHOT_TTL.total_seconds()
    )
    assert status_response.json()["strategy_signal_runtime"]["audit_count"] == 2
    assert status_response.json()["strategy_signal_runtime"]["last_audit"]["reason_code"] == (
        "stored_snapshot_stale"
    )
    assert any(
        entry["entry_type"] == "strategy_signal_runtime_audit"
        and entry["details"]["reason_code"] == "stored_snapshot_stale"
        for entry in operator_audit_response.json()["entries"]
    )


async def test_manual_testnet_order_signal_proposal_preview_fails_closed_on_corrupt_proposal_store(
    tmp_path: Path,
) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    proposal_path = tmp_path / "manual_testnet_order_proposals.json"
    proposal_path.write_text("{not-json", encoding="utf-8")
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        status_response = await client.get("/api/v1/operator/status")
        proposal_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "signalType": "long_pullback",
                "entry": "25000.00",
                "stop": "24500.00",
                "target": "26000.00",
            },
        )

    assert status_response.status_code == 200
    proposal_storage = status_response.json()["manual_testnet_order_runtime"]["proposal_storage"]
    assert proposal_storage["degraded"] is True
    assert proposal_storage["recovery_required"] is True
    assert proposal_storage["recovery_kind"] == "corrupt_store"
    assert proposal_storage["quarantine_path"] == "<local_path>"
    assert proposal_response.status_code == 503
    detail = proposal_response.json()["detail"]
    assert detail["message"] == (
        "Manual testnet proposal storage requires operator recovery before "
        "proposal preview can continue"
    )
    assert detail["audit_record"]["status"] == "blocked"
    assert detail["proposal_storage"]["degraded"] is True
    assert detail["proposal_storage"]["quarantine_path"] == "<local_path>"


async def test_manual_testnet_order_proposal_confirm_requires_auth_and_exact_preview_match(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from trade_bot.operations import manual_testnet_order_runtime as runtime_module

    async def fixed_timestamp(*, timeout_seconds: float, transport: object | None = None) -> object:
        del timeout_seconds, transport
        return SignedRequestTimestamp(timestamp_ms="1760000000789", server_time_offset_ms=0)

    monkeypatch.setattr(runtime_module, "resolve_signed_request_timestamp", fixed_timestamp)
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        assert url.startswith("https://testnet.binance.vision/api/v3/order?")
        assert headers == {"X-MBX-APIKEY": "placeholder-key"}
        assert timeout_seconds == 1.0
        return httpx.Response(
            200,
            json={
                "symbol": "BTCUSDT",
                "orderId": 123456789,
                "clientOrderId": "signal-confirm-1",
                "transactTime": 1760000000000,
                "status": "NEW",
            },
        )

    app.dependency_overrides[get_manual_limit_buy_place_transport] = lambda: success_transport
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        proposal_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "signalType": "long_breakout",
                "entry": "25000.00",
                "stop": "24500.00",
                "target": "26000.00",
                "clientOrderId": "signal-confirm-1",
            },
        )
        proposal_payload = proposal_response.json()
        unauthorized_confirm = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-confirm",
            json={
                "proposalId": proposal_payload["proposal"]["proposal_id"],
                "preview": {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "LIMIT",
                    "quantity": "0.00100000",
                    "price": "25000.00",
                    "clientOrderId": "signal-confirm-1",
                },
            },
        )
        confirm_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-confirm",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "proposalId": proposal_payload["proposal"]["proposal_id"],
                "preview": {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "LIMIT",
                    "quantity": "0.00100000",
                    "price": "25000.00",
                    "clientOrderId": "signal-confirm-1",
                },
            },
        )
        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert proposal_response.status_code == 200
    assert unauthorized_confirm.status_code == 401
    assert unauthorized_confirm.json()["detail"]["message"] == "Invalid operator token"
    assert confirm_response.status_code == 200
    assert confirm_response.json()["result_kind"] == "manual_testnet_limit_buy_place"
    assert confirm_response.json()["order"]["exchange_order_id"] == 123456789
    operations = [record["operation"] for record in audit_response.json()["records"]]
    place_record = next(
        record
        for record in audit_response.json()["records"]
        if record["operation"] == "manual_limit_buy_place"
    )
    assert "manual_limit_buy_preview_proposal" in operations
    assert "manual_limit_buy_place_confirmation" in operations
    assert "manual_limit_buy_place" in operations
    assert (
        place_record["response_metadata"]["proposal_id"]
        == proposal_payload["proposal"]["proposal_id"]
    )
    assert (
        place_record["response_metadata"]["preview_digest"]
        == proposal_payload["proposal"]["preview_digest"]
    )


async def test_manual_testnet_order_allowlist_approve_endpoint_activates_pair_and_audits(
    tmp_path: Path,
) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/manual-testnet-order/allowlist/approve",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "strategy": "long_pullback",
                "symbol": "BTCUSDT",
                "reason": "Trusted pair",
                "operatorLabel": "operator-a",
            },
        )
        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    entry = response.json()["entry"]
    assert entry["strategy"] == "long_pullback"
    assert entry["symbol"] == "BTCUSDT"
    assert entry["status"] == "active"
    records = audit_response.json()["records"]
    approve_record = next(
        record
        for record in records
        if record["operation"] == "manual_testnet_order_allowlist_approve"
    )
    assert approve_record["status"] == "succeeded"
    assert approve_record["response_metadata"]["operator_label"] == "operator-a"


async def test_manual_testnet_order_allowlist_status_endpoint_lists_entries(
    tmp_path: Path,
) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/api/v1/operator/manual-testnet-order/allowlist/approve",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "strategy": "long_breakout",
                "symbol": "BTCUSDT",
                "reason": "Trusted pair",
                "operatorLabel": "operator-a",
            },
        )
        response = await client.get(
            "/api/v1/operator/manual-testnet-order/allowlist/status",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert response.status_code == 200
    assert [entry["strategy"] for entry in response.json()["entries"]] == ["long_breakout"]
    assert response.json()["entries"][0]["symbol"] == "BTCUSDT"
    assert response.json()["entries"][0]["status"] == "active"


async def test_manual_testnet_order_allowlist_revoke_endpoint_flips_pair_and_audits(
    tmp_path: Path,
) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/api/v1/operator/manual-testnet-order/allowlist/approve",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "strategy": "long_pullback",
                "symbol": "BTCUSDT",
                "reason": "Trusted pair",
                "operatorLabel": "operator-a",
            },
        )
        revoke_response = await client.delete(
            "/api/v1/operator/manual-testnet-order/allowlist/long_pullback/BTCUSDT",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            params={"reason": "Retract trust", "operatorLabel": "operator-b"},
        )
        status_response = await client.get(
            "/api/v1/operator/manual-testnet-order/allowlist/status",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert revoke_response.status_code == 200
    assert revoke_response.json()["status"] == "revoked"
    assert revoke_response.json()["entry"]["status"] == "revoked"
    assert status_response.json()["entries"][0]["status"] == "revoked"
    records = audit_response.json()["records"]
    revoke_record = next(
        record
        for record in records
        if record["operation"] == "manual_testnet_order_allowlist_revoke"
    )
    assert revoke_record["status"] == "succeeded"
    assert revoke_record["response_metadata"]["operator_label"] == "operator-b"


async def test_manual_testnet_order_allowlist_endpoints_require_operator_token(
    tmp_path: Path,
) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        approve_response = await client.post(
            "/api/v1/operator/manual-testnet-order/allowlist/approve",
            json={
                "strategy": "long_pullback",
                "symbol": "BTCUSDT",
                "reason": "Trusted pair",
                "operatorLabel": "operator-a",
            },
        )
        status_response = await client.get(
            "/api/v1/operator/manual-testnet-order/allowlist/status"
        )
        revoke_response = await client.delete(
            "/api/v1/operator/manual-testnet-order/allowlist/long_pullback/BTCUSDT",
        )

    assert approve_response.status_code == 401
    assert approve_response.json()["detail"]["message"] == "Invalid operator token"
    assert status_response.status_code == 401
    assert status_response.json()["detail"]["message"] == "Invalid operator token"
    assert revoke_response.status_code == 401
    assert revoke_response.json()["detail"]["message"] == "Invalid operator token"


async def test_manual_testnet_order_allowlist_approve_requires_testnet_execution(
    tmp_path: Path,
) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="paper",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": False},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/manual-testnet-order/allowlist/approve",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "strategy": "long_pullback",
                "symbol": "BTCUSDT",
                "reason": "Trusted pair",
                "operatorLabel": "operator-a",
            },
        )

    assert response.status_code == 403
    assert "testnet" in response.json()["detail"]["message"].lower()


async def test_manual_testnet_order_allowlist_api_pair_auto_executes_proposal_preview(
    tmp_path: Path,
) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del timeout_seconds
        assert headers == {"X-MBX-APIKEY": "placeholder-key"}
        return httpx.Response(
            200,
            json={
                "symbol": "BTCUSDT",
                "orderId": 777888999,
                "clientOrderId": "api-allowlist-canary-1",
                "transactTime": 1760000000000,
                "status": "NEW",
            },
        )

    app.dependency_overrides[get_manual_limit_buy_place_transport] = lambda: success_transport
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        approve_response = await client.post(
            "/api/v1/operator/manual-testnet-order/allowlist/approve",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "strategy": "long_pullback",
                "symbol": "BTCUSDT",
                "reason": "Trusted pair",
                "operatorLabel": "operator-a",
            },
        )
        preview_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "signalType": "long_pullback",
                "entry": "25000.00",
                "stop": "24500.00",
                "target": "26000.00",
            },
        )

    assert approve_response.status_code == 200
    assert preview_response.status_code == 200
    payload = preview_response.json()
    assert payload["proposal_kind"] == "manual_testnet_limit_buy_signal_preview_auto_executed"
    assert payload["result_kind"] == "manual_testnet_limit_buy_place"
    assert payload["order"]["exchange_order_id"] == 777888999
    assert payload["metadata"]["allowlist_auto_executed"] is True


@pytest.mark.parametrize(
    ("scenario", "confirmation_payload"),
    [
        (
            "invalid",
            {
                "proposalId": "mtp-missing",
                "preview": {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "LIMIT",
                    "quantity": "0.00100000",
                    "price": "25000.00",
                },
            },
        ),
        (
            "mismatched",
            {
                "proposalId": "__FROM_PROPOSAL__",
                "preview": {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "LIMIT",
                    "quantity": "0.00100000",
                    "price": "25001.00",
                },
            },
        ),
        (
            "stale",
            {
                "proposalId": "__FROM_PROPOSAL__",
                "preview": {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "LIMIT",
                    "quantity": "0.00100000",
                    "price": "25000.00",
                },
            },
        ),
    ],
)
async def test_manual_testnet_order_proposal_confirm_fails_closed(
    tmp_path: Path,
    scenario: str,
    confirmation_payload: dict[str, object],
) -> None:
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        proposal_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "signalType": "long_pullback",
                "entry": "25000.00",
                "stop": "24500.00",
                "target": "26000.00",
            },
        )
        assert proposal_response.status_code == 200
        proposal_id = proposal_response.json()["proposal"]["proposal_id"]
        if scenario != "invalid":
            confirmation_payload["proposalId"] = proposal_id
        if scenario == "stale":
            proposal_path = tmp_path / "manual_testnet_order_proposals.json"
            proposals = json.loads(proposal_path.read_text(encoding="utf-8"))
            proposals[0]["expires_at"] = "2000-01-01T00:00:00+00:00"
            proposal_path.write_text(
                json.dumps(proposals, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        confirm_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-confirm",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json=confirmation_payload,
        )
        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert confirm_response.status_code == 409
    assert confirm_response.json()["detail"]["audit_record"]["status"] == "blocked"
    if scenario == "mismatched":
        assert confirm_response.json()["detail"]["message"] == (
            "Manual testnet preview confirmation does not match the active proposal"
        )
    else:
        assert confirm_response.json()["detail"]["message"] == (
            "Manual testnet preview proposal is stale or invalid"
        )
    operations = [record["operation"] for record in audit_response.json()["records"]]
    assert operations[0] == "manual_limit_buy_place_confirmation"
    assert "manual_limit_buy_place" not in operations[:1]


@pytest.mark.parametrize(
    ("scenario", "expected_status", "transport_status_code"),
    [
        ("timeout", "timeout", None),
        ("http_error", "http_error", 400),
    ],
)
async def test_manual_testnet_order_proposal_confirm_preserves_proposal_linkage_on_place_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    expected_status: str,
    transport_status_code: int | None,
) -> None:
    from trade_bot.operations import manual_testnet_order_runtime as runtime_module

    async def fixed_timestamp(*, timeout_seconds: float, transport: object | None = None) -> object:
        del timeout_seconds, transport
        return SignedRequestTimestamp(timestamp_ms="1760000000789", server_time_offset_ms=0)

    monkeypatch.setattr(runtime_module, "resolve_signed_request_timestamp", fixed_timestamp)
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def failing_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del headers, timeout_seconds
        if scenario == "timeout":
            raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("POST", url))
        assert transport_status_code is not None
        return httpx.Response(transport_status_code, json={"code": -2010, "msg": "rejected"})

    app.dependency_overrides[get_manual_limit_buy_place_transport] = lambda: failing_transport
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        proposal_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "signalType": "long_breakout",
                "entry": "25000.00",
                "stop": "24500.00",
                "target": "26000.00",
                "clientOrderId": "signal-confirm-fail-1",
            },
        )
        proposal_payload = proposal_response.json()["proposal"]
        confirm_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-confirm",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "proposalId": proposal_payload["proposal_id"],
                "preview": {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "LIMIT",
                    "quantity": "0.00100000",
                    "price": "25000.00",
                    "clientOrderId": "signal-confirm-fail-1",
                },
            },
        )
        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert proposal_response.status_code == 200
    assert confirm_response.status_code in {502, 504}
    place_record = next(
        record
        for record in audit_response.json()["records"]
        if record["operation"] == "manual_limit_buy_place"
    )
    assert place_record["status"] == expected_status
    assert place_record["response_metadata"]["proposal_id"] == proposal_payload["proposal_id"]
    assert place_record["response_metadata"]["preview_digest"] == proposal_payload["preview_digest"]


async def test_manual_testnet_order_proposal_confirm_returns_bounded_detail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from trade_bot.api import routes

    class ConsumePersistFailingProposalRepository(LocalManualTestnetOrderProposalRepository):
        def _persist(self) -> None:
            if not self._records:
                raise OSError("disk full")
            super()._persist()

    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    monkeypatch.setattr(
        routes,
        "LocalManualTestnetOrderProposalRepository",
        ConsumePersistFailingProposalRepository,
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        proposal_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "signalType": "long_pullback",
                "entry": "25000.00",
                "stop": "24500.00",
                "target": "26000.00",
            },
        )
        proposal_payload = proposal_response.json()["proposal"]
        confirm_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-confirm",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "proposalId": proposal_payload["proposal_id"],
                "preview": {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "LIMIT",
                    "quantity": "0.00100000",
                    "price": "25000.00",
                },
            },
        )

    assert proposal_response.status_code == 200
    assert confirm_response.status_code == 503
    detail = confirm_response.json()["detail"]
    assert detail["message"] == (
        "Manual testnet proposal storage failed closed during proposal "
        "confirmation; operator recovery required"
    )
    assert detail["audit_record"]["status"] == "blocked"
    assert detail["proposal_storage"]["degraded"] is True
    assert detail["proposal_storage"]["recovery_kind"] == "persist_failure"


async def test_manual_testnet_order_place_requires_allowlisted_strategy_on_direct_route(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from trade_bot.operations import manual_testnet_order_runtime as runtime_module

    async def fixed_timestamp(*, timeout_seconds: float, transport: object | None = None) -> object:
        del timeout_seconds, transport
        return SignedRequestTimestamp(
            timestamp_ms="1760000000789",
            server_time_offset_ms=0,
        )

    monkeypatch.setattr(runtime_module, "resolve_signed_request_timestamp", fixed_timestamp)
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    transport_called = False

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        nonlocal transport_called
        del url, headers, timeout_seconds
        transport_called = True
        return httpx.Response(
            200,
            json={"orderId": 1, "status": "NEW", "transactTime": 1760000000000},
        )

    app.dependency_overrides[get_manual_limit_buy_place_transport] = lambda: success_transport
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/manual-testnet-order/place",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "strategy": "long_pullback",
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "quantity": "0.00100000",
                "price": "25000.00",
                "clientOrderId": "direct-place-needs-allowlist",
            },
        )

    assert response.status_code == 403
    assert "requires preview and explicit confirmation" in response.json()["detail"]["message"]
    assert transport_called is False


async def test_manual_testnet_order_place_success_shape_and_sanitization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from trade_bot.operations import manual_testnet_order_runtime as runtime_module

    async def fixed_timestamp(*, timeout_seconds: float, transport: object | None = None) -> object:
        del timeout_seconds, transport
        return SignedRequestTimestamp(
            timestamp_ms="1760000000789",
            server_time_offset_ms=0,
        )

    monkeypatch.setattr(runtime_module, "resolve_signed_request_timestamp", fixed_timestamp)

    app = create_app()
    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for approval_type, scopes in (
        ("pre_testnet_readiness", REQUIRED_PRE_TESTNET_APPROVALS),
        ("testnet_readiness", REQUIRED_HUMAN_APPROVALS),
        (AUTHENTICATED_READ_ONLY_APPROVAL_TYPE, REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS),
        (AUTHENTICATED_TRANSPORT_APPROVAL_TYPE, REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS),
        (
            AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
            REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS,
        ),
        (
            AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
            REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS,
        ),
    ):
        for scope in sorted(scopes):
            approvals.create_approval(
                approval_type=approval_type,
                scope=scope,
                reason="Enable manual order test",
                operator_label="operator-a",
            )
    reviews = LocalArtifactReviewRepository(tmp_path / "artifact_reviews.json")
    review = reviews.create_review(
        artifact_digest="f" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    reviews.record_decision(
        review.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )
    runs = LocalRunRecordRepository(tmp_path / "runs.json")
    for workflow in (
        WorkflowType.OFFLINE_IMPORT,
        WorkflowType.OFFLINE_BACKTEST,
        WorkflowType.PAPER_OPERATION,
    ):
        started = runs.start_run(
            workflow_type=workflow,
            config_payload={"workflow": workflow.value},
            input_payload={"source": "manual-order-test"},
            provenance={"source": "manual-order-test"},
        )
        runs.complete_run(started.run_id, summary={"workflow": workflow.value})

    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        assert url.startswith("https://testnet.binance.vision/api/v3/order?")
        assert parse_qs(urlsplit(url).query)["timestamp"] == ["1760000000789"]
        assert "signature=" in url
        assert headers == {"X-MBX-APIKEY": "placeholder-key"}
        assert timeout_seconds == 1.0
        return httpx.Response(
            200,
            json={
                "symbol": "BTCUSDT",
                "orderId": 123456789,
                "clientOrderId": "place-canary-1",
                "transactTime": 1760000000000,
                "status": "NEW",
            },
        )

    app.dependency_overrides[get_manual_limit_buy_place_transport] = lambda: success_transport
    transport = ASGITransport(app=app)
    LocalManualTestnetOrderAllowlistRepository(
        tmp_path / "manual_testnet_order_allowlist.json"
    ).approve(
        strategy="long_pullback",
        symbol="BTCUSDT",
        operator_label="operator-a",
        reason="Trusted direct route",
    )

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/manual-testnet-order/place",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "strategy": "long_pullback",
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "quantity": "0.00100000",
                "price": "25000.00",
                "clientOrderId": "place-canary-1",
            },
        )
        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["result_kind"] == "manual_testnet_limit_buy_place"
    assert payload["order"]["exchange_order_id"] == 123456789
    assert payload["order"]["exchange_status"] == "NEW"
    assert "signature" not in response.text.lower()
    assert "placeholder-secret" not in response.text.lower()
    assert audit_response.status_code == 200
    assert audit_response.json()["records"][0]["status"] == "succeeded"


async def test_manual_testnet_order_status_open_orders_and_cancel_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from trade_bot.operations import manual_testnet_order_runtime as runtime_module

    async def fixed_timestamp(*, timeout_seconds: float, transport: object | None = None) -> object:
        del timeout_seconds, transport
        return SignedRequestTimestamp(
            timestamp_ms="1760000000789",
            server_time_offset_ms=0,
        )

    monkeypatch.setattr(runtime_module, "resolve_signed_request_timestamp", fixed_timestamp)

    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def status_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        assert parse_qs(urlsplit(url).query)["timestamp"] == ["1760000000789"]
        assert "orderId=123456789" in url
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
                "status": "NEW",
                "type": "LIMIT",
                "side": "BUY",
                "timeInForce": "GTC",
            },
        )

    async def open_orders_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        assert parse_qs(urlsplit(url).query)["timestamp"] == ["1760000000789"]
        assert "/api/v3/openOrders?" in url
        assert "symbol=BTCUSDT" in url
        assert headers == {"X-MBX-APIKEY": "placeholder-key"}
        assert timeout_seconds == 1.0
        return httpx.Response(
            200,
            json=[
                {
                    "symbol": "BTCUSDT",
                    "orderId": 1,
                    "clientOrderId": "btc-only-1",
                    "price": "25000.00",
                    "origQty": "0.00100000",
                    "executedQty": "0.00000000",
                    "status": "NEW",
                    "type": "LIMIT",
                    "side": "BUY",
                    "timeInForce": "GTC",
                },
                {"symbol": "ETHUSDT", "orderId": 2, "clientOrderId": "must-not-surface"},
            ],
        )

    async def cancel_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        assert parse_qs(urlsplit(url).query)["timestamp"] == ["1760000000789"]
        assert "clientOrderId" not in url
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
            },
        )

    app.dependency_overrides[get_manual_order_status_transport] = lambda: status_transport
    app.dependency_overrides[get_manual_open_orders_transport] = lambda: open_orders_transport
    app.dependency_overrides[get_manual_order_cancel_transport] = lambda: cancel_transport
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        status_response = await client.get(
            "/api/v1/operator/manual-testnet-order/order",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            params={"orderId": "123456789"},
        )
        open_orders_response = await client.get(
            "/api/v1/operator/manual-testnet-order/open-orders",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        cancel_response = await client.delete(
            "/api/v1/operator/manual-testnet-order/order",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            params={"clientOrderId": "cancel-canary-1"},
        )

    assert status_response.status_code == 200
    assert status_response.json()["result_kind"] == "manual_testnet_order_status"
    assert status_response.json()["order"]["exchange_order_id"] == 123456789
    assert status_response.json()["order"]["exchange_status"] == "NEW"
    assert open_orders_response.status_code == 200
    assert open_orders_response.json()["result_kind"] == "manual_testnet_open_orders"
    assert len(open_orders_response.json()["open_orders"]) == 1
    assert open_orders_response.json()["open_orders"][0]["symbol"] == "BTCUSDT"
    assert "ETHUSDT" not in open_orders_response.text
    assert cancel_response.status_code == 200
    assert cancel_response.json()["result_kind"] == "manual_testnet_order_cancel"
    assert cancel_response.json()["order"]["exchange_status"] == "CANCELED"
    combined_text = status_response.text + open_orders_response.text + cancel_response.text
    assert "signature" not in combined_text.lower()
    assert "x-mbx-apikey" not in combined_text.lower()
    assert "placeholder-secret" not in combined_text.lower()


async def test_manual_testnet_order_status_and_audit_surfaces_stay_available_with_corrupt_store(
    tmp_path: Path,
) -> None:
    audit_path = tmp_path / "manual_testnet_order_runtime_audit.jsonl"
    audit_path.write_text("{not-json", encoding="utf-8")
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        status_response = await client.get("/api/v1/operator/status")
        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        preview_response = await client.post(
            "/api/v1/operator/manual-testnet-order/preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "quantity": "0.00100000",
                "price": "25000.00",
            },
        )

    assert status_response.status_code == 200
    status_storage = status_response.json()["manual_testnet_order_runtime"]["audit_storage"]
    assert status_storage["degraded"] is True
    assert "audit store load failed" in status_storage["reason"]
    assert status_storage["quarantine_path"] == "<local_path>"
    assert audit_response.status_code == 200
    assert audit_response.json()["storage"]["degraded"] is True
    assert audit_response.json()["records"] == []
    assert preview_response.status_code == 403
    assert preview_response.json()["detail"]["audit_record"]["status"] == "blocked"
    assert preview_response.json()["detail"]["audit_storage"]["degraded"] is True
    assert preview_response.json()["detail"]["audit_storage"]["recovery_required"] is True
    assert preview_response.json()["detail"]["audit_storage"]["quarantine_path"] == "<local_path>"


async def test_manual_testnet_order_place_http_detail_includes_bounded_exchange_diagnostic(
    tmp_path: Path,
) -> None:
    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for approval_type, scopes in (
        ("pre_testnet_readiness", REQUIRED_PRE_TESTNET_APPROVALS),
        ("testnet_readiness", REQUIRED_HUMAN_APPROVALS),
        (AUTHENTICATED_READ_ONLY_APPROVAL_TYPE, REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS),
        (AUTHENTICATED_TRANSPORT_APPROVAL_TYPE, REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS),
        (
            AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
            REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS,
        ),
        (
            AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
            REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS,
        ),
    ):
        for scope in sorted(scopes):
            approvals.create_approval(
                approval_type=approval_type,
                scope=scope,
                reason="Enable manual order test",
                operator_label="operator-a",
            )
    reviews = LocalArtifactReviewRepository(tmp_path / "artifact_reviews.json")
    review = reviews.create_review(
        artifact_digest="f" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    reviews.record_decision(
        review.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )
    runs = LocalRunRecordRepository(tmp_path / "runs.json")
    for workflow in (
        WorkflowType.OFFLINE_IMPORT,
        WorkflowType.OFFLINE_BACKTEST,
        WorkflowType.PAPER_OPERATION,
    ):
        started = runs.start_run(
            workflow_type=workflow,
            config_payload={"workflow": workflow.value},
            input_payload={"source": "manual-order-test"},
            provenance={"source": "manual-order-test"},
        )
        runs.complete_run(started.run_id, summary={"workflow": workflow.value})

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def filter_failure_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del url, headers, timeout_seconds
        return httpx.Response(
            400,
            json={
                "code": -1013,
                "msg": "Filter failure: LOT_SIZE SECRET=placeholder-secret",
            },
        )

    app.dependency_overrides[get_manual_limit_buy_place_transport] = lambda: (
        filter_failure_transport
    )
    transport = ASGITransport(app=app)
    LocalManualTestnetOrderAllowlistRepository(
        tmp_path / "manual_testnet_order_allowlist.json"
    ).approve(
        strategy="long_pullback",
        symbol="BTCUSDT",
        operator_label="operator-a",
        reason="Trusted direct route",
    )

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/manual-testnet-order/place",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "strategy": "long_pullback",
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "quantity": "0.00100000",
                "price": "25000.00",
            },
        )

    assert response.status_code == 502
    detail = response.json()["detail"]
    assert detail["message"] == (
        "Manual testnet LIMIT BUY rejected by Binance filter rules (LOT_SIZE)"
    )
    assert detail["exchange_diagnostic"] == {
        "exchange_code": -1013,
        "category": "filter_failure",
        "filter_hint": "LOT_SIZE",
    }
    assert detail["audit_record"]["response_metadata"] == detail["exchange_diagnostic"]
    response_text = response.text.lower()
    assert "placeholder-secret" not in response_text
    assert "signature" not in response_text
    assert "x-mbx-apikey" not in response_text


@pytest.mark.parametrize(
    ("scenario", "expected_status_code", "expected_status"),
    [
        ("blocked", 403, "blocked"),
        ("timeout", 504, "timeout"),
        ("success", 200, "succeeded"),
    ],
)
async def test_manual_testnet_order_preserves_http_behavior_when_audit_write_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    expected_status_code: int,
    expected_status: str,
) -> None:
    approvals = LocalApprovalRepository(tmp_path / "approvals.json")
    for approval_type, scopes in (
        ("pre_testnet_readiness", REQUIRED_PRE_TESTNET_APPROVALS),
        ("testnet_readiness", REQUIRED_HUMAN_APPROVALS),
        (AUTHENTICATED_READ_ONLY_APPROVAL_TYPE, REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS),
        (AUTHENTICATED_TRANSPORT_APPROVAL_TYPE, REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS),
        (
            AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
            REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS,
        ),
        (
            AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
            REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS,
        ),
    ):
        for scope in sorted(scopes):
            approvals.create_approval(
                approval_type=approval_type,
                scope=scope,
                reason="Enable manual order test",
                operator_label="operator-a",
            )
    reviews = LocalArtifactReviewRepository(tmp_path / "artifact_reviews.json")
    review = reviews.create_review(
        artifact_digest="f" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    reviews.record_decision(
        review.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )
    runs = LocalRunRecordRepository(tmp_path / "runs.json")
    for workflow in (
        WorkflowType.OFFLINE_IMPORT,
        WorkflowType.OFFLINE_BACKTEST,
        WorkflowType.PAPER_OPERATION,
    ):
        started = runs.start_run(
            workflow_type=workflow,
            config_payload={"workflow": workflow.value},
            input_payload={"source": "manual-order-test"},
            provenance={"source": "manual-order-test"},
        )
        runs.complete_run(started.run_id, summary={"workflow": workflow.value})

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={
            "enabled": scenario != "blocked",
            "timeout_seconds": 1.0,
            "minimum_interval_seconds": 120.0,
        },
    )

    from trade_bot.api import routes

    class FailingAuditRepository(LocalManualTestnetOrderAuditRepository):
        def _persist(self, record: object) -> None:
            del record
            raise OSError("disk full")

    monkeypatch.setattr(routes, "LocalManualTestnetOrderAuditRepository", FailingAuditRepository)

    async def transport_fn(
        url: str,
        headers: Mapping[str, str],
        timeout_seconds: float,
    ) -> httpx.Response:
        del headers, timeout_seconds
        if scenario == "timeout":
            raise httpx.ReadTimeout("simulated timeout", request=httpx.Request("POST", url))
        return httpx.Response(
            200,
            json={"orderId": 1, "status": "NEW", "transactTime": 1760000000000},
        )

    app.dependency_overrides[get_manual_limit_buy_place_transport] = lambda: transport_fn
    transport = ASGITransport(app=app)
    if scenario != "blocked":
        LocalManualTestnetOrderAllowlistRepository(
            tmp_path / "manual_testnet_order_allowlist.json"
        ).approve(
            strategy="long_pullback",
            symbol="BTCUSDT",
            operator_label="operator-a",
            reason="Trusted direct route",
        )

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        endpoint = (
            "/api/v1/operator/manual-testnet-order/preview"
            if scenario == "blocked"
            else "/api/v1/operator/manual-testnet-order/place"
        )
        response = await client.post(
            endpoint,
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "strategy": "long_pullback" if scenario != "blocked" else None,
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "quantity": "0.00100000",
                "price": "25000.00",
            },
        )
        status_response = await client.get("/api/v1/operator/status")
        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert response.status_code == expected_status_code
    payload = response.json()
    if expected_status_code == 200:
        assert payload.get("result_kind") == "manual_testnet_limit_buy_place"
    else:
        detail = payload["detail"]
        assert detail["audit_record"]["status"] == expected_status
        assert detail["audit_storage"]["degraded"] is True
        assert "audit store persist failed" in detail["audit_storage"]["reason"]
        assert detail["audit_storage"]["recovery_kind"] == "persist_failure"
        assert detail["audit_storage"]["fallback_sink_path"] == "<local_path>"
    assert status_response.status_code == 200
    status_audit_storage = status_response.json()["manual_testnet_order_runtime"]["audit_storage"]
    assert status_audit_storage["degraded"] is True
    assert status_audit_storage["recovery_kind"] == "persist_failure"
    assert status_audit_storage["fallback_sink_path"] == "<local_path>"
    assert audit_response.status_code == 200
    assert audit_response.json()["storage"]["degraded"] is True
    assert audit_response.json()["storage"]["recovery_kind"] == "persist_failure"
    assert audit_response.json()["storage"]["fallback_sink_path"] == "<local_path>"
    assert audit_response.json()["count"] == 1
    assert audit_response.json()["records"][0]["status"] == expected_status


async def test_dry_run_execution_plan_preview_requires_approved_artifact_and_is_sanitized(
    tmp_path: Path,
) -> None:
    app = create_app()
    reviews_path = tmp_path / "artifact_reviews.json"
    reviews = LocalArtifactReviewRepository(reviews_path)
    rejected = reviews.create_review(
        artifact_digest="d" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    reviews.record_decision(
        rejected.review_id,
        decision=ArtifactReviewDecision.REJECTED,
        reason="Digest mismatch",
        reviewer_label="reviewer-a",
    )
    approved = reviews.create_review(
        artifact_digest="e" * 64,
        reason="Review exported offline artifact digest",
        operator_label="operator-a",
    )
    reviews.record_decision(
        approved.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        artifact_reviews_file=str(reviews_path)
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        rejected_response = await client.get(
            "/api/v1/operator/execution-plan/preview",
            params={"artifact_digest": "d" * 64},
        )
        approved_response = await client.get(
            "/api/v1/operator/execution-plan/preview",
            params={"artifact_digest": "e" * 64},
        )

    assert rejected_response.status_code == 200
    assert approved_response.status_code == 200
    rejected_payload = rejected_response.json()
    approved_payload = approved_response.json()
    assert rejected_payload["executable"] is False
    assert rejected_payload["runtime_exchange_enabled"] is False
    assert "Referenced artifact digest is not reviewed and approved" in rejected_payload["blockers"]
    assert rejected_payload["approval_evidence"] is None
    assert approved_payload["approval_evidence"]["artifact_digest"] == "e" * 64
    assert approved_payload["executable"] is False
    assert approved_payload["runtime_exchange_enabled"] is False
    assert "canonical_payload_digest" in approved_payload
    assert "canonical_payload" not in approved_payload
    response_text = rejected_response.text + approved_response.text
    assert "signature" not in response_text.lower()
    assert "secret" not in response_text.lower()
    assert "authorization" not in response_text.lower()
    assert "placeholder-key" not in response_text


async def test_dry_run_execution_plan_preview_rejects_invalid_contract_without_mutation(
    tmp_path: Path,
) -> None:
    app = create_app()
    reviews_path = tmp_path / "missing" / "artifact_reviews.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        artifact_reviews_file=str(reviews_path)
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/v1/operator/execution-plan/preview",
            params={"symbol": "ETHUSDT"},
        )

    assert response.status_code == 422
    assert "BTCUSDT" in response.json()["detail"]
    assert not reviews_path.exists()


async def test_operator_run_history_is_read_only_and_sanitized(tmp_path: Path) -> None:
    app = create_app()
    runs_path = tmp_path / "runs.json"
    repository = LocalRunRecordRepository(runs_path)
    started = repository.start_run(
        workflow_type=WorkflowType.OFFLINE_BACKTEST,
        config_payload={"operator_token": "secret-token"},
        input_payload={"file": str(tmp_path / "candles.csv")},
        provenance={
            "source_path": str(tmp_path / "candles.csv"),
            "Authorization": "Bearer secret-token",
            "api_key": "api-key-value",
            "password": "password-value",
            "text": "{'key': 'generic-key-value', 'bearer': 'bearer-key-value', "
            "'note': 'context before Authorization: Bearer embedded-token after', "
            "'posix_error': 'failed to load /home/trader/data/candles.csv for BTC/USDT', "
            "'windows_error': 'failed to load C:\\Users\\trader\\candles.csv for BTC/USDT'}",
        },
    )
    repository.fail_run(
        started.run_id,
        error=f"Failed to read {tmp_path / 'candles.csv'} with bearer inline-token",
        summary={"api_secret": "secret-value", "rows": 0, "message": "Loaded /api/v1/public"},
    )
    app.dependency_overrides[get_settings] = lambda: Settings(run_records_file=str(runs_path))
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        list_response = await client.get("/api/v1/operator/runs")
        detail_response = await client.get(f"/api/v1/operator/runs/{started.run_id}")

    assert list_response.status_code == 200
    assert detail_response.status_code == 200
    payload_text = list_response.text + detail_response.text
    assert str(tmp_path) not in payload_text
    assert "secret-token" not in payload_text
    assert "secret-value" not in payload_text
    assert "api-key-value" not in payload_text
    assert "password-value" not in payload_text
    assert "generic-key-value" not in payload_text
    assert "bearer-key-value" not in payload_text
    assert "embedded-token" not in payload_text
    assert "inline-token" not in payload_text
    assert "/home/trader/data/candles.csv" not in payload_text
    assert "C:\\Users\\trader\\candles.csv" not in payload_text
    assert "context before" in payload_text
    assert "after" in payload_text
    assert "for BTC/USDT" in payload_text
    assert "/api/v1/public" in payload_text
    assert "<local_path>" in payload_text
    assert list_response.json()["runs"][0]["summary"]["api_secret"] == "[redacted]"
    assert detail_response.json()["provenance"]["password"] == "[redacted]"
    assert "[redacted]" in detail_response.json()["provenance"]["text"]


async def test_operator_approval_mutations_require_operator_token(tmp_path: Path) -> None:
    app = create_app()
    approvals_path = tmp_path / "approvals.json"
    reviews_path = tmp_path / "artifact_reviews.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        list_response = await client.get("/api/v1/operator/approvals")
        create_response = await client.post(
            "/api/v1/operator/approvals",
            json={
                "approval_type": "testnet_readiness",
                "scope": "human_testnet_approval_recorded",
                "reason": "Reviewed readiness checklist",
                "operator_label": "local-operator",
            },
        )

    assert list_response.status_code == 200
    assert create_response.status_code == 403
    assert create_response.json() == {"detail": "Operator token is not configured"}


async def test_operator_run_evidence_capture_requires_operator_token(tmp_path: Path) -> None:
    app = create_app()
    runs_path = tmp_path / "runs.json"
    app.dependency_overrides[get_settings] = lambda: Settings(run_records_file=str(runs_path))
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/operator/runs/evidence",
            json={
                "workflow_type": "offline_import",
                "reason": "Record local evidence marker",
                "operator_label": "local-operator",
                "source": "phase15-manual-check",
            },
        )

    assert response.status_code == 403
    assert response.json() == {"detail": "Operator token is not configured"}
    assert not runs_path.exists()


async def test_artifact_review_mutations_require_operator_token_and_bind_digest(
    tmp_path: Path,
) -> None:
    app = create_app()
    reviews_path = tmp_path / "artifact_reviews.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        artifact_reviews_file=str(reviews_path)
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        list_response = await client.get("/api/v1/operator/artifact-reviews")
        create_response = await client.post(
            "/api/v1/operator/artifact-reviews",
            json={
                "artifact_digest": "a" * 64,
                "reason": "Reviewed exported artifact digest",
                "operator_label": "operator-a",
            },
        )

    assert list_response.status_code == 200
    assert list_response.json()["reviews"] == []
    assert create_response.status_code == 403
    assert create_response.json() == {"detail": "Operator token is not configured"}
    assert not reviews_path.exists()


async def test_artifact_review_lifecycle_is_sanitized_and_updates_readiness(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path = tmp_path / "approvals.json"
    reviews_path = tmp_path / "artifact_reviews.json"
    approvals = LocalApprovalRepository(approvals_path)
    for scope in REQUIRED_HUMAN_APPROVALS - {"testnet_artifact_reviewed"}:
        approvals.create_approval(
            approval_type="testnet_readiness",
            scope=scope,
            reason="Reviewed runtime testnet readiness gate",
            operator_label="operator-a",
        )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        before_response = await client.get("/api/v1/operator/testnet-readiness")
        invalid_digest_response = await client.post(
            "/api/v1/operator/artifact-reviews",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "artifact_digest": "reviewed latest artifact",
                "reason": "Free-text claim",
                "operator_label": "operator-a",
            },
        )
        create_response = await client.post(
            "/api/v1/operator/artifact-reviews",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "artifact_digest": "B" * 64,
                "reason": (
                    "Reviewed Authorization: Bearer secret-token in "
                    "C:\\Users\\operator\\artifact.json"
                ),
                "operator_label": "operator-a",
            },
        )
        reject_response = await client.post(
            f"/api/v1/operator/artifact-reviews/{create_response.json()['review_id']}/decision",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "decision": "rejected",
                "reason": "Digest mismatch",
                "reviewer_label": "reviewer-a",
            },
        )
        rejected_readiness_response = await client.get("/api/v1/operator/testnet-readiness")
        second_create_response = await client.post(
            "/api/v1/operator/artifact-reviews",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "artifact_digest": "c" * 64,
                "reason": "Reviewed exported artifact digest",
                "operator_label": "operator-a",
            },
        )
        approve_response = await client.post(
            f"/api/v1/operator/artifact-reviews/{second_create_response.json()['review_id']}/decision",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "decision": "approved",
                "reason": "Digest matches exported artifact",
                "reviewer_label": "reviewer-a",
            },
        )
        after_response = await client.get("/api/v1/operator/testnet-readiness")
        detail_response = await client.get(
            f"/api/v1/operator/artifact-reviews/{second_create_response.json()['review_id']}"
        )

    assert before_response.json()["ready"] is False
    assert "testnet_artifact_reviewed" in before_response.json()["missing_approval_scopes"]
    assert invalid_digest_response.status_code == 422
    assert create_response.status_code == 201
    assert create_response.json()["artifact_digest"] == "b" * 64
    assert reject_response.json()["decision"] == ArtifactReviewDecision.REJECTED.value
    assert rejected_readiness_response.json()["ready"] is False
    assert (
        "testnet_artifact_reviewed" in rejected_readiness_response.json()["missing_approval_scopes"]
    )
    assert approve_response.json()["decision"] == ArtifactReviewDecision.APPROVED.value
    assert after_response.json()["ready"] is True
    assert after_response.json()["reviewed_artifact_digests"] == ["c" * 64]
    assert detail_response.json()["decision"] == "approved"
    response_text = create_response.text + detail_response.text + reviews_path.read_text()
    assert "secret-token" not in response_text
    assert "Authorization" not in response_text
    assert "C:\\Users\\operator" not in response_text


async def test_operator_run_evidence_capture_validates_and_sanitizes_inputs(
    tmp_path: Path,
) -> None:
    app = create_app()
    runs_path = tmp_path / "runs.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        operator_token=STRONG_OPERATOR_TOKEN,
        run_records_file=str(runs_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        invalid_token_response = await client.post(
            "/api/v1/operator/runs/evidence",
            headers={"Authorization": "Bearer wrong-token"},
            json={
                "workflow_type": "offline_import",
                "reason": "Record local evidence marker",
                "operator_label": "local-operator",
                "source": "phase15-manual-check",
            },
        )
        invalid_workflow_response = await client.post(
            "/api/v1/operator/runs/evidence",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "workflow_type": "unknown_workflow",
                "reason": "Record local evidence marker",
                "operator_label": "local-operator",
                "source": "phase15-manual-check",
            },
        )
        create_response = await client.post(
            "/api/v1/operator/runs/evidence",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "workflow_type": "offline_import",
                "reason": (
                    "Reviewed Authorization: Bearer secret-token in C:\\Users\\operator\\notes.md"
                ),
                "operator_label": "operator-a",
                "source": str(tmp_path / "candles.csv"),
            },
        )

    assert invalid_token_response.status_code == 401
    assert invalid_workflow_response.status_code == 422
    assert create_response.status_code == 201
    payload = create_response.json()
    assert payload["workflow_type"] == "offline_import"
    assert payload["status"] == "succeeded"
    assert payload["outcome"] == "success"
    assert payload["summary"]["evidence_kind"] == "phase15_local_marker"
    assert payload["summary"]["exchange_runtime_enabled"] is False
    response_text = create_response.text
    persisted_text = runs_path.read_text()
    assert "secret-token" not in response_text + persisted_text
    assert "Authorization" not in response_text + persisted_text
    assert "C:\\Users\\operator" not in response_text + persisted_text
    assert str(tmp_path) not in response_text + persisted_text
    assert "<local_path>" in response_text


async def test_operator_run_evidence_and_approvals_improve_pre_testnet_readiness(
    tmp_path: Path,
) -> None:
    app = create_app()
    runs_path = tmp_path / "runs.json"
    approvals_path = tmp_path / "approvals.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        run_records_file=str(runs_path),
        operator_approvals_file=str(approvals_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        before_response = await client.get("/api/v1/operator/pre-testnet")
        for workflow_type in (
            "offline_import",
            "offline_backtest",
            "paper_operation",
        ):
            await client.post(
                "/api/v1/operator/runs/evidence",
                headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
                json={
                    "workflow_type": workflow_type,
                    "reason": "Record Phase 15 local evidence marker",
                    "operator_label": "local-operator",
                    "source": "phase15-readiness-workflow",
                },
            )
        for scope in REQUIRED_PRE_TESTNET_APPROVALS:
            await client.post(
                "/api/v1/operator/approvals",
                headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
                json={
                    "approval_type": "pre_testnet_readiness",
                    "scope": scope,
                    "reason": "Reviewed Phase 15 readiness evidence",
                    "operator_label": "local-operator",
                },
            )
        after_response = await client.get("/api/v1/operator/pre-testnet")

    before = before_response.json()
    after = after_response.json()
    assert before["ready"] is False
    assert any(
        "Missing successful" in blocker
        for section in before["sections"]
        for blocker in section["blockers"]
    )
    assert after["ready"] is True
    assert after["pre_testnet_ready"] is True
    assert after["runtime_testnet_ready"] is False
    assert after["missing_approval_scopes"] == []
    assert after["testnet_readiness"]["ready"] is False
    sections = {section["key"]: section for section in after["sections"]}
    assert sections["tests_quality_evidence"]["status"] == "passed"
    assert set(sections["tests_quality_evidence"]["evidence"]) == {
        "offline_import",
        "offline_backtest",
        "paper_operation",
    }


async def test_operational_pause_lifecycle_requires_operator_token(tmp_path: Path) -> None:
    app = create_app()
    pause_path = tmp_path / "pause.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="paper",
        operator_token=STRONG_OPERATOR_TOKEN,
        operational_pause_file=str(pause_path),
        paper_trading={"state_file": str(tmp_path / "state.json")},
    )
    override_readiness(app, ready_check)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        missing_response = await client.post(
            "/api/v1/operator/pause",
            json={"reason": "Investigate local state", "operator_label": "operator-a"},
        )
        invalid_response = await client.post(
            "/api/v1/operator/pause",
            headers={"Authorization": "Bearer wrong-token"},
            json={"reason": "Investigate local state", "operator_label": "operator-a"},
        )
        pause_response = await client.post(
            "/api/v1/operator/pause",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "reason": "Investigate C:\\Users\\operator\\state.json with bearer secret-token",
                "operator_label": "operator-a",
            },
        )
        ready_response = await client.get("/ready")
        paper_response = await client.get("/api/v1/paper/account")
        status_response = await client.get("/api/v1/operator/status")
        resume_response = await client.post(
            "/api/v1/operator/pause/resume",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={"reason": "Reviewed local state", "operator_label": "operator-a"},
        )

    assert missing_response.status_code == 401
    assert invalid_response.status_code == 401
    assert pause_response.status_code == 200
    assert pause_response.json()["paused"] is True
    assert "secret-token" not in pause_response.text
    assert "C:\\Users\\operator" not in pause_response.text
    assert ready_response.status_code == 503
    assert ready_response.json() == {"detail": "Operations are paused"}
    assert paper_response.status_code == 403
    assert "Operational pause is active" in paper_response.json()["detail"]
    assert status_response.json()["operational_pause"]["state"]["paused"] is True
    assert status_response.json()["safety_gates"]["paper_query"]["allowed"] is False
    assert resume_response.status_code == 200
    assert resume_response.json()["paused"] is False


async def test_operational_pause_fails_safe_when_token_unset(tmp_path: Path) -> None:
    app = create_app()
    runs_path = tmp_path / "runs.json"
    approvals_path = tmp_path / "approvals.json"
    pause_path = tmp_path / "pause.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        run_records_file=str(runs_path),
        operator_approvals_file=str(approvals_path),
        operational_pause_file=str(pause_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        get_response = await client.get("/api/v1/operator/pause")
        post_response = await client.post(
            "/api/v1/operator/pause",
            json={"reason": "Investigate local state", "operator_label": "operator-a"},
        )

    assert get_response.status_code == 200
    assert get_response.json()["paused"] is False
    assert post_response.status_code == 403
    assert post_response.json() == {"detail": "Operator token is not configured"}


async def test_operator_approval_lifecycle_updates_report_only_readiness(tmp_path: Path) -> None:
    app = create_app()
    approvals_path = tmp_path / "approvals.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_token=STRONG_OPERATOR_TOKEN,
        operator_approvals_file=str(approvals_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        invalid_response = await client.post(
            "/api/v1/operator/approvals",
            headers={"Authorization": "Bearer wrong-token"},
            json={
                "approval_type": "testnet_readiness",
                "scope": "human_testnet_approval_recorded",
                "reason": "Reviewed readiness checklist",
                "operator_label": "local-operator",
            },
        )
        create_response = await client.post(
            "/api/v1/operator/approvals",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "approval_type": "testnet_readiness",
                "scope": "human_testnet_approval_recorded",
                "reason": "Reviewed readiness checklist",
                "operator_label": "local-operator",
            },
        )
        status_response = await client.get("/api/v1/operator/status")
        revoke_response = await client.post(
            f"/api/v1/operator/approvals/{create_response.json()['approval_id']}/revoke",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={"reason": "Superseded review"},
        )
        revoked_status_response = await client.get("/api/v1/operator/status")

    assert invalid_response.status_code == 401
    assert create_response.status_code == 201
    assert create_response.json()["status"] == "active"
    approval_criteria = {
        item["key"]: item["status"]
        for item in status_response.json()["testnet_readiness"]["approval_criteria"]
    }
    assert approval_criteria["human_testnet_approval_recorded"] == "passed"
    assert (
        "human_testnet_approval_recorded"
        in status_response.json()["approvals"]["active_testnet_readiness_scopes"]
    )
    assert status_response.json()["testnet_readiness"]["ready"] is False
    assert revoke_response.status_code == 200
    assert revoke_response.json()["status"] == "revoked"
    assert (
        "human_testnet_approval_recorded"
        not in revoked_status_response.json()["approvals"]["active_testnet_readiness_scopes"]
    )


async def test_runtime_testnet_readiness_endpoint_can_pass_without_enabling_exchange(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path = tmp_path / "approvals.json"
    reviews_path = tmp_path / "artifact_reviews.json"
    approvals = LocalApprovalRepository(approvals_path)
    for scope in REQUIRED_HUMAN_APPROVALS:
        approvals.create_approval(
            approval_type="testnet_readiness",
            scope=scope,
            reason="Reviewed runtime testnet readiness gate",
            operator_label="operator-a",
        )
    reviews = LocalArtifactReviewRepository(reviews_path)
    review = reviews.create_review(
        artifact_digest="a" * 64,
        reason="Reviewed exported artifact digest",
        operator_label="operator-a",
    )
    reviews.record_decision(
        review.review_id,
        decision=ArtifactReviewDecision.APPROVED,
        reason="Digest matches exported artifact",
        reviewer_label="reviewer-a",
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/testnet-readiness")
        status_response = await client.get("/api/v1/operator/status")

    payload = response.json()
    assert response.status_code == 200
    assert payload["ready"] is True
    assert payload["report_only"] is True
    assert payload["runtime_exchange_enabled"] is False
    assert payload["adapter_status"]["adapter_enabled"] is False
    assert payload["adapter_status"]["network_client_instantiated"] is False
    assert payload["missing_approval_scopes"] == []
    assert set(payload["active_approval_scopes"]) == REQUIRED_HUMAN_APPROVALS
    assert payload["reviewed_artifact_digests"] == ["a" * 64]
    assert "binance_http_or_websocket_connectivity" in payload["blocked_capabilities"]
    assert "placeholder-key" not in response.text
    assert "placeholder-secret" not in response.text
    assert status_response.json()["pre_testnet_package"]["runtime_testnet_ready"] is True
    assert status_response.json()["pre_testnet_package"]["runtime_exchange_enabled"] is False


async def test_runtime_testnet_readiness_endpoint_ignores_pre_testnet_approvals(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path = tmp_path / "approvals.json"
    reviews_path = tmp_path / "artifact_reviews.json"
    approvals = LocalApprovalRepository(approvals_path)
    for scope in REQUIRED_HUMAN_APPROVALS | REQUIRED_PRE_TESTNET_APPROVALS:
        approvals.create_approval(
            approval_type="pre_testnet_readiness",
            scope=scope,
            reason="Recorded under pre-testnet readiness only",
            operator_label="operator-a",
        )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/testnet-readiness")

    payload = response.json()
    assert response.status_code == 200
    assert payload["ready"] is False
    assert payload["active_approval_scopes"] == []
    assert set(payload["missing_approval_scopes"]) == REQUIRED_HUMAN_APPROVALS
    assert payload["runtime_exchange_enabled"] is False


async def test_read_only_connectivity_gate_endpoint_is_separate_and_report_only(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path = tmp_path / "approvals.json"
    runs_path = tmp_path / "runs.json"
    pause_path = tmp_path / "pause.json"
    reviews_path = tmp_path / "artifact_reviews.json"
    approvals = LocalApprovalRepository(approvals_path)
    for scope in REQUIRED_HUMAN_APPROVALS | REQUIRED_PRE_TESTNET_APPROVALS:
        approvals.create_approval(
            approval_type="testnet_readiness",
            scope=scope,
            reason="Recorded for a different readiness gate",
            operator_label="operator-a",
        )
        approvals.create_approval(
            approval_type="pre_testnet_readiness",
            scope=scope,
            reason="Recorded for a different readiness package",
            operator_label="operator-a",
        )
    app.dependency_overrides[get_settings] = lambda: Settings(
        operator_approvals_file=str(approvals_path),
        run_records_file=str(runs_path),
        operational_pause_file=str(pause_path),
        artifact_reviews_file=str(reviews_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        wrong_type_response = await client.get("/api/v1/operator/read-only-connectivity-gate")
        for scope in REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS:
            approvals.create_approval(
                approval_type=READ_ONLY_CONNECTIVITY_APPROVAL_TYPE,
                scope=scope,
                reason="Reviewed read-only connectivity design gate",
                operator_label="operator-a",
            )
        ready_response = await client.get("/api/v1/operator/read-only-connectivity-gate")
        status_response = await client.get("/api/v1/operator/status")

    wrong_type_payload = wrong_type_response.json()
    ready_payload = ready_response.json()
    status_payload = status_response.json()
    assert wrong_type_response.status_code == 200
    assert ready_response.status_code == 200
    assert wrong_type_payload["ready"] is False
    assert wrong_type_payload["active_approval_scopes"] == []
    assert set(wrong_type_payload["missing_approval_scopes"]) == (
        REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS
    )
    assert ready_payload["ready"] is True
    assert ready_payload["read_only_connectivity_gate_ready"] is True
    assert ready_payload["read_only_connectivity_enabled"] is False
    assert ready_payload["runtime_exchange_enabled"] is False
    assert ready_payload["network_calls_enabled"] is False
    assert ready_payload["credential_values_used"] is False
    assert status_payload["read_only_connectivity_gate"]["ready"] is True
    assert status_payload["testnet_readiness"]["ready"] is False
    assert status_payload["pre_testnet_package"]["pre_testnet_ready"] is False


async def test_read_only_connectivity_gate_output_is_sanitized(tmp_path: Path) -> None:
    app = create_app()
    approvals_path = tmp_path / "approvals.json"
    approvals = LocalApprovalRepository(approvals_path)
    approvals.create_approval(
        approval_type=READ_ONLY_CONNECTIVITY_APPROVAL_TYPE,
        scope="failure_policy_reviewed",
        reason="Reviewed Authorization: Bearer secret-token in C:\\Users\\operator\\notes.md",
        operator_label="operator-a",
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        operator_approvals_file=str(approvals_path)
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/read-only-connectivity-gate")

    assert response.status_code == 200
    assert response.json()["report_only"] is True
    assert "secret-token" not in response.text
    assert "Authorization" not in response.text
    assert "C:\\Users\\operator" not in response.text


async def test_runtime_testnet_readiness_rejects_free_text_artifact_approval(
    tmp_path: Path,
) -> None:
    app = create_app()
    approvals_path = tmp_path / "approvals.json"
    reviews_path = tmp_path / "artifact_reviews.json"
    approvals = LocalApprovalRepository(approvals_path)
    for scope in REQUIRED_HUMAN_APPROVALS:
        approvals.create_approval(
            approval_type="testnet_readiness",
            scope=scope,
            reason="Recorded generic readiness approval",
            operator_label="operator-a",
        )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/testnet-readiness")

    payload = response.json()
    assert response.status_code == 200
    assert payload["ready"] is False
    assert "testnet_artifact_reviewed" in payload["missing_approval_scopes"]
    assert payload["reviewed_artifact_digests"] == []


async def test_operator_audit_view_combines_sources_and_is_sanitized(tmp_path: Path) -> None:
    app = create_app()
    runs_path = tmp_path / "runs.json"
    approvals_path = tmp_path / "approvals.json"
    pause_path = tmp_path / "pause.json"
    reviews_path = tmp_path / "artifact_reviews.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        operator_token=STRONG_OPERATOR_TOKEN,
        run_records_file=str(runs_path),
        operator_approvals_file=str(approvals_path),
        artifact_reviews_file=str(reviews_path),
        operational_pause_file=str(pause_path),
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        market_data_audit_file=str(tmp_path / "market_data_audit.jsonl"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        autopilot_audit_file=str(tmp_path / "autopilot_audit.jsonl"),
        autopilot_state_file=str(tmp_path / "autopilot_state.json"),
    )
    LocalRunRecordRepository(runs_path).start_run(
        workflow_type=WorkflowType.OFFLINE_IMPORT,
        config_payload={"token": "secret-token"},
        input_payload={"file": str(tmp_path / "candles.csv")},
        provenance={"source_path": str(tmp_path / "candles.csv")},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/api/v1/operator/approvals",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "approval_type": "testnet_readiness",
                "scope": "rollback_plan_reviewed",
                "reason": "Reviewed C:\\Users\\operator\\rollback.md",
                "operator_label": "operator-a",
            },
        )
        await client.post(
            "/api/v1/operator/pause",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={"reason": "Pause before bearer inline-token", "operator_label": "operator-a"},
        )
        create_review_response = await client.post(
            "/api/v1/operator/artifact-reviews",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "artifact_digest": "d" * 64,
                "reason": "Reviewed C:\\Users\\operator\\artifact.json",
                "operator_label": "operator-a",
            },
        )
        await client.post(
            f"/api/v1/operator/artifact-reviews/{create_review_response.json()['review_id']}/decision",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "decision": "approved",
                "reason": "Digest matches artifact",
                "reviewer_label": "reviewer-a",
            },
        )
        response = await client.get(
            "/api/v1/operator/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert {entry["entry_type"] for entry in payload["entries"]} == {
        "run_record",
        "operator_approval",
        "artifact_review",
        "operational_pause",
    }
    assert "secret-token" not in response.text
    assert "inline-token" not in response.text
    assert "C:\\Users\\operator" not in response.text
    assert str(tmp_path) not in response.text


async def test_rollback_endpoint_is_report_only_and_never_mutates(tmp_path: Path) -> None:
    app = create_app()
    pause_path = tmp_path / "pause.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        operational_pause_file=str(pause_path)
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/rollback")

    assert response.status_code == 200
    payload = response.json()
    assert payload["report_only"] is True
    assert payload["automated_rollback_available"] is False
    assert "manual_procedure" in payload
    assert not pause_path.exists()


async def test_pre_testnet_package_endpoint_is_report_only_and_sanitized(tmp_path: Path) -> None:
    app = create_app()
    runs_path = tmp_path / "runs.json"
    approvals_path = tmp_path / "approvals.json"
    pause_path = tmp_path / "pause.json"
    runs = LocalRunRecordRepository(runs_path)
    for workflow_type in (
        WorkflowType.OFFLINE_IMPORT,
        WorkflowType.OFFLINE_BACKTEST,
        WorkflowType.PAPER_OPERATION,
    ):
        run = runs.start_run(
            workflow_type=workflow_type,
            config_payload={"operator_token": "secret-token"},
            input_payload={"file": str(tmp_path / "candles.csv")},
            provenance={"source_path": str(tmp_path / "candles.csv")},
        )
        runs.complete_run(run.run_id)
    approvals = LocalApprovalRepository(approvals_path)
    for scope in REQUIRED_PRE_TESTNET_APPROVALS:
        approvals.create_approval(
            approval_type="pre_testnet_readiness",
            scope=scope,
            reason="Reviewed Authorization: Bearer secret-token in C:\\Users\\operator\\notes.md",
            operator_label="operator-a",
        )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        run_records_file=str(runs_path),
        operator_approvals_file=str(approvals_path),
        operational_pause_file=str(pause_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/pre-testnet")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ready"] is True
    assert payload["pre_testnet_ready"] is True
    assert payload["runtime_testnet_ready"] is False
    assert payload["report_only"] is True
    assert payload["runtime_exchange_enabled"] is False
    assert payload["testnet_readiness"]["ready"] is False
    assert "testnet_runtime_trading_loop" in payload["blocked_capabilities"]
    assert "secret-token" not in response.text
    assert "Authorization" not in response.text
    assert "C:\\Users\\operator" not in response.text
    assert str(tmp_path) not in response.text


async def test_pre_testnet_package_ignores_testnet_readiness_approval_type(
    tmp_path: Path,
) -> None:
    app = create_app()
    runs_path = tmp_path / "runs.json"
    approvals_path = tmp_path / "approvals.json"
    pause_path = tmp_path / "pause.json"
    runs = LocalRunRecordRepository(runs_path)
    for workflow_type in (
        WorkflowType.OFFLINE_IMPORT,
        WorkflowType.OFFLINE_BACKTEST,
        WorkflowType.PAPER_OPERATION,
    ):
        run = runs.start_run(
            workflow_type=workflow_type,
            config_payload={"mode": "backtest"},
            input_payload={"source": "unit-test"},
            provenance={"source": "unit-test"},
        )
        runs.complete_run(run.run_id)
    approvals = LocalApprovalRepository(approvals_path)
    for scope in REQUIRED_PRE_TESTNET_APPROVALS:
        approvals.create_approval(
            approval_type="testnet_readiness",
            scope=scope,
            reason="Recorded under the wrong approval type",
            operator_label="operator-a",
        )
    app.dependency_overrides[get_settings] = lambda: Settings(
        run_records_file=str(runs_path),
        operator_approvals_file=str(approvals_path),
        operational_pause_file=str(pause_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        wrong_type_response = await client.get("/api/v1/operator/pre-testnet")

        for scope in REQUIRED_PRE_TESTNET_APPROVALS:
            approvals.create_approval(
                approval_type="pre_testnet_readiness",
                scope=scope,
                reason="Recorded under the required approval type",
                operator_label="operator-a",
            )
        correct_type_response = await client.get("/api/v1/operator/pre-testnet")

    wrong_type_payload = wrong_type_response.json()
    correct_type_payload = correct_type_response.json()
    assert wrong_type_payload["ready"] is False
    assert wrong_type_payload["pre_testnet_ready"] is False
    assert set(wrong_type_payload["missing_approval_scopes"]) == REQUIRED_PRE_TESTNET_APPROVALS
    assert wrong_type_payload["active_approval_scopes"] == []
    assert correct_type_payload["ready"] is True
    assert correct_type_payload["pre_testnet_ready"] is True
    assert correct_type_payload["missing_approval_scopes"] == []
    assert set(correct_type_payload["active_approval_scopes"]) == REQUIRED_PRE_TESTNET_APPROVALS


async def test_operator_status_pre_testnet_package_ignores_testnet_readiness_approval_type(
    tmp_path: Path,
) -> None:
    app = create_app()
    runs_path = tmp_path / "runs.json"
    approvals_path = tmp_path / "approvals.json"
    pause_path = tmp_path / "pause.json"
    runs = LocalRunRecordRepository(runs_path)
    for workflow_type in (
        WorkflowType.OFFLINE_IMPORT,
        WorkflowType.OFFLINE_BACKTEST,
        WorkflowType.PAPER_OPERATION,
    ):
        run = runs.start_run(
            workflow_type=workflow_type,
            config_payload={"mode": "backtest"},
            input_payload={"source": "unit-test"},
            provenance={"source": "unit-test"},
        )
        runs.complete_run(run.run_id)
    approvals = LocalApprovalRepository(approvals_path)
    for scope in REQUIRED_PRE_TESTNET_APPROVALS:
        approvals.create_approval(
            approval_type="testnet_readiness",
            scope=scope,
            reason="Recorded under the runtime approval type",
            operator_label="operator-a",
        )
    app.dependency_overrides[get_settings] = lambda: Settings(
        run_records_file=str(runs_path),
        operator_approvals_file=str(approvals_path),
        operational_pause_file=str(pause_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        wrong_type_response = await client.get("/api/v1/operator/status")

        for scope in REQUIRED_PRE_TESTNET_APPROVALS:
            approvals.create_approval(
                approval_type="pre_testnet_readiness",
                scope=scope,
                reason="Recorded under the package approval type",
                operator_label="operator-a",
            )
        correct_type_response = await client.get("/api/v1/operator/status")

    wrong_type_package = wrong_type_response.json()["pre_testnet_package"]
    correct_type_package = correct_type_response.json()["pre_testnet_package"]
    assert wrong_type_package["ready"] is False
    assert wrong_type_package["pre_testnet_ready"] is False
    assert correct_type_package["ready"] is True
    assert correct_type_package["pre_testnet_ready"] is True


async def test_pre_testnet_package_endpoint_does_not_mutate_state(tmp_path: Path) -> None:
    app = create_app()
    runs_path = tmp_path / "runs.json"
    approvals_path = tmp_path / "approvals.json"
    pause_path = tmp_path / "pause.json"
    app.dependency_overrides[get_settings] = lambda: Settings(
        run_records_file=str(runs_path),
        operator_approvals_file=str(approvals_path),
        operational_pause_file=str(pause_path),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/pre-testnet")

    assert response.status_code == 200
    assert response.json()["ready"] is False
    assert not pause_path.exists()


async def test_paper_reset_is_locked_when_operator_token_is_not_configured() -> None:
    app = create_app()
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/api/v1/paper/reset")

    assert response.status_code == 403
    assert response.json() == {"detail": "Operator token is not configured"}


async def test_paper_reset_requires_matching_operator_token(tmp_path: Path) -> None:
    app = create_app()
    settings = Settings()
    broker = PaperBroker(
        JsonPaperStateStore(tmp_path / "state.json", PaperAccountState()),
        taker_fee=settings.paper_trading.taker_fee,
        slippage_percentage=settings.paper_trading.slippage_percentage,
        minimum_notional=settings.paper_trading.minimum_notional,
    )
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="paper",
        operator_token=STRONG_OPERATOR_TOKEN,
        paper_trading={"state_file": str(tmp_path / "state.json")},
    )
    app.dependency_overrides[get_paper_broker] = lambda: broker
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        missing_response = await client.post("/api/v1/paper/reset")
        invalid_response = await client.post(
            "/api/v1/paper/reset",
            headers={"Authorization": "Bearer wrong-token"},
        )
        valid_response = await client.post(
            "/api/v1/paper/reset",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert missing_response.status_code == 401
    assert invalid_response.status_code == 401
    assert valid_response.status_code == 200
    assert valid_response.json()["quote_balance"] == "10000"


# --- Slice S4: UI-1 (T26) operator autopilot control endpoints ---


def _autopilot_operator_settings(tmp_path: Path) -> Settings:
    return Settings(
        operator_token=STRONG_OPERATOR_TOKEN,
        autopilot={"enabled": True},
        run_records_file=str(tmp_path / "runs.json"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        autopilot_audit_file=str(tmp_path / "autopilot_audit.jsonl"),
        autopilot_state_file=str(tmp_path / "autopilot_state.json"),
        market_data_audit_file=str(tmp_path / "market_data_audit.jsonl"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
    )


async def test_operator_autopilot_state_reports_stopped_by_default(tmp_path: Path) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: _autopilot_operator_settings(tmp_path)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/autopilot")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "stopped"


async def test_operator_autopilot_start_requires_operator_token(tmp_path: Path) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: _autopilot_operator_settings(tmp_path)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        missing_response = await client.post("/api/v1/operator/autopilot/start")
        invalid_response = await client.post(
            "/api/v1/operator/autopilot/start",
            headers={"Authorization": "Bearer wrong-token"},
        )

    assert missing_response.status_code == 401
    assert invalid_response.status_code == 401


async def test_operator_autopilot_start_stop_cycle_is_explicit_and_visible(
    tmp_path: Path,
) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: _autopilot_operator_settings(tmp_path)
    transport = ASGITransport(app=app)
    headers = {"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"}

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        before_response = await client.get("/api/v1/operator/autopilot")
        start_response = await client.post("/api/v1/operator/autopilot/start", headers=headers)
        running_response = await client.get("/api/v1/operator/autopilot")
        stop_response = await client.post("/api/v1/operator/autopilot/stop", headers=headers)
        after_response = await client.get("/api/v1/operator/autopilot")

    assert before_response.json()["status"] == "stopped"
    assert start_response.status_code == 200
    assert start_response.json()["status"] == "running"
    assert running_response.json()["status"] == "running"
    assert running_response.json()["run_id"] is not None
    assert stop_response.status_code == 200
    assert stop_response.json()["status"] == "stopped"
    assert after_response.json()["status"] == "stopped"


async def test_operator_autopilot_second_start_is_conflict(tmp_path: Path) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: _autopilot_operator_settings(tmp_path)
    transport = ASGITransport(app=app)
    headers = {"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"}

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        first_response = await client.post("/api/v1/operator/autopilot/start", headers=headers)
        second_response = await client.post("/api/v1/operator/autopilot/start", headers=headers)

    assert first_response.status_code == 200
    assert second_response.status_code == 409


# --- Slice S4: UI-3 (T28) the UI never places autopilot orders ---


async def test_operator_autopilot_has_no_order_placement_route(tmp_path: Path) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: _autopilot_operator_settings(tmp_path)
    transport = ASGITransport(app=app)
    headers = {"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"}

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        place_response = await client.post(
            "/api/v1/operator/autopilot/place",
            headers=headers,
            json={"side": "BUY", "quantity": "0.01000000", "price": "100000.00"},
        )
        order_response = await client.post("/api/v1/operator/autopilot/order", headers=headers)

    assert place_response.status_code == 404
    assert order_response.status_code == 404


async def test_operator_autopilot_start_ignores_order_shaped_body(tmp_path: Path) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: _autopilot_operator_settings(tmp_path)
    transport = ASGITransport(app=app)
    headers = {"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"}

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        start_response = await client.post(
            "/api/v1/operator/autopilot/start",
            headers=headers,
            json={"side": "BUY", "quantity": "0.01000000", "price": "100000.00"},
        )

    assert start_response.status_code == 200
    assert start_response.json()["status"] == "running"
    audit_text = (tmp_path / "autopilot_audit.jsonl").read_text(encoding="utf-8")
    assert "order_place" not in audit_text
    assert "order_sell" not in audit_text


async def test_visualizer_html_exposes_no_autopilot_order_paths() -> None:
    app = create_app()
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/visualizer")

    assert response.status_code == 200
    assert "autopilot_order" not in response.text
    assert "/api/v3/order" not in response.text
    assert "autopilot/place" not in response.text


# --- Correction U1: shared control plane + loop state (RES-001, RES-002, REL-001) ---


def _wait_until(
    predicate: Callable[[], bool],
    *,
    timeout_seconds: float = 5.0,
) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def _autopilot_lifespan_settings(tmp_path: Path) -> Settings:
    return Settings(
        operator_token=STRONG_OPERATOR_TOKEN,
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        autopilot={"enabled": True, "poll_interval_seconds": 1.5},
        market_data_runtime={
            "enabled": True,
            "minimum_interval_seconds": 1.0,
            "timeout_seconds": 1.0,
        },
        authenticated_read_only_runtime={
            "enabled": True,
            "minimum_interval_seconds": 60.0,
            "timeout_seconds": 1.0,
        },
        run_records_file=str(tmp_path / "runs.json"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        autopilot_audit_file=str(tmp_path / "autopilot_audit.jsonl"),
        autopilot_state_file=str(tmp_path / "autopilot_state.json"),
        market_data_audit_file=str(tmp_path / "market_data_audit.jsonl"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
    )


async def test_operator_autopilot_start_is_rejected_when_enablement_is_disabled(
    tmp_path: Path,
) -> None:
    """REL-001: start is rejected (audited BLOCKED) when autopilot.enabled is False."""
    app = create_app()
    lifespan_settings = _autopilot_lifespan_settings(tmp_path)
    settings = lifespan_settings.model_copy(
        update={"autopilot": lifespan_settings.autopilot.model_copy(update={"enabled": False})}
    )
    app.dependency_overrides[get_settings] = lambda: settings
    transport = ASGITransport(app=app)
    headers = {"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"}

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/api/v1/operator/autopilot/start", headers=headers)

    assert response.status_code == 403
    assert "enablement is disabled" in response.json()["detail"]
    audit_text = (tmp_path / "autopilot_audit.jsonl").read_text(encoding="utf-8")
    assert '"status": "blocked"' in audit_text


def test_operator_pause_is_observed_by_the_autopilot_loop(tmp_path: Path) -> None:
    """RES-001: a pause issued through the operator endpoint fires the loop kill
    path (AP-5) within one poll cycle: KILLED audit + self-stop."""
    from trade_bot import main as main_module

    settings = _autopilot_lifespan_settings(tmp_path)
    runtime, _ = _build_runtime(
        tmp_path,
        settings=settings,
        evaluate=_evaluate_fn(state="no_signal"),
    )
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "_build_autopilot_runtime", lambda s: runtime)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    headers = {"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"}

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert _wait_until(
            lambda: client.get("/api/v1/operator/autopilot").json()["status"] == "running",
            timeout_seconds=15.0,
        )
        pause_response = client.post(
            "/api/v1/operator/pause",
            headers=headers,
            json={"reason": "operator pause", "operator_label": "operator-a"},
        )
        assert pause_response.status_code == 200
        assert _wait_until(
            lambda: client.get("/api/v1/operator/autopilot").json()["status"] == "stopped",
            timeout_seconds=15.0,
        )

    state = json.loads((tmp_path / "autopilot_state.json").read_text(encoding="utf-8"))
    assert state["status"] == "stopped"
    assert state["stop_reason"] == "manual_pause"
    audit_text = (tmp_path / "autopilot_audit.jsonl").read_text(encoding="utf-8")
    assert '"status": "killed"' in audit_text
    assert "manual_pause" in audit_text
    monkeypatch.undo()


def test_operator_stop_stops_the_loop_and_start_restarts_actual_cycling(
    tmp_path: Path,
) -> None:
    """RES-002/REL-001: the endpoint stop terminates the running loop (no zombie
    cycles) and a later start re-creates real cycling through app wiring."""
    from conftest import AdvancingKlinesTransport

    from trade_bot import main as main_module

    settings = _autopilot_lifespan_settings(tmp_path)
    klines = AdvancingKlinesTransport()
    runtime, _ = _build_runtime(
        tmp_path,
        settings=settings,
        klines_transport=klines,
        evaluate=_evaluate_fn(state="no_signal"),
    )
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "_build_autopilot_runtime", lambda s: runtime)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    headers = {"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"}

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        # lifespan auto-start: loop must be cycling (advancing candles -> fetches)
        assert _wait_until(lambda: len(klines.calls) >= 2, timeout_seconds=15.0)

        stop_response = client.post("/api/v1/operator/autopilot/stop", headers=headers)
        assert stop_response.status_code == 200
        assert stop_response.json()["status"] == "stopped"
        assert _wait_until(
            lambda: client.get("/api/v1/operator/autopilot").json()["status"] == "stopped",
            timeout_seconds=15.0,
        )
        # let any in-flight cycle finish, then prove no new cycles happen
        calls_after_stop = len(klines.calls)
        time.sleep(1.8)
        assert len(klines.calls) == calls_after_stop

        start_response = client.post("/api/v1/operator/autopilot/start", headers=headers)
        assert start_response.status_code == 200
        assert start_response.json()["status"] == "running"
        assert _wait_until(
            lambda: len(klines.calls) >= calls_after_stop + 2,
            timeout_seconds=15.0,
        )

    monkeypatch.undo()


# --- Correction U2: crash recovery on startup (RES-003) ---


def test_app_boots_after_crash_with_stale_running_state(tmp_path: Path) -> None:
    """RES-003: a stale RUNNING autopilot state file must not prevent the app from
    booting; the dangling run is failed with a crash-recovery audit and the
    operator can stop/start cleanly."""
    from trade_bot import main as main_module
    from trade_bot.operations.autopilot_runtime import AUTOPILOT_RUNTIME_PHASE
    from trade_bot.operations.run_records import WorkflowType

    settings = _autopilot_lifespan_settings(tmp_path)
    runtime, repos = _build_runtime(
        tmp_path,
        settings=settings,
        evaluate=_evaluate_fn(state="no_signal"),
    )
    dangling = repos["runs"].start_run(
        workflow_type=WorkflowType.AUTOPILOT,
        config_payload={"execution_mode": "testnet"},
        input_payload={"symbol": "BTCUSDT"},
        provenance={"operator": "autopilot-runtime", "phase": AUTOPILOT_RUNTIME_PHASE},
    )
    state_path = tmp_path / "autopilot_state.json"
    state_path.write_text(
        json.dumps(
            {
                "run_id": dangling.run_id,
                "status": "running",
                "last_candle_close_time": None,
                "consecutive_losses": 0,
                "placement_failures": 0,
                "open_position": None,
                "stop_reason": None,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "_build_autopilot_runtime", lambda s: runtime)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    headers = {"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"}

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert _wait_until(
            lambda: client.get("/api/v1/operator/autopilot").json()["status"] == "running",
            timeout_seconds=15.0,
        )

        stop_response = client.post("/api/v1/operator/autopilot/stop", headers=headers)
        assert stop_response.status_code == 200
        start_response = client.post("/api/v1/operator/autopilot/start", headers=headers)
        assert start_response.status_code == 200
        assert start_response.json()["status"] == "running"

    run_record = repos["runs"].get_record(dangling.run_id)
    assert run_record is not None
    assert run_record.status.value == "failed"
    assert run_record.error == "crash_recovery"
    audit_text = (tmp_path / "autopilot_audit.jsonl").read_text(encoding="utf-8")
    assert "crash_recovery" in audit_text
    monkeypatch.undo()


# --- Correction U5: autopilot visibility in status/audit endpoints (RES-006) ---


async def test_operator_audit_view_includes_autopilot_runtime_audits(
    tmp_path: Path,
) -> None:
    """RES-006: autopilot/market-data/snapshot-builder runtime audits surface in
    the operator audit view instead of being excluded from it."""
    from test_autopilot_runtime import _test_audit_record

    from trade_bot.operations.autopilot_runtime import LocalAutopilotAuditRepository

    app = create_app()
    settings = _autopilot_operator_settings(tmp_path)
    LocalAutopilotAuditRepository(tmp_path / "autopilot_audit.jsonl").append(
        _test_audit_record(audit_id="autopilot-audit-1")
    )
    app.dependency_overrides[get_settings] = lambda: settings
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/v1/operator/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert "autopilot_runtime_audit" in payload["sources"]
    assert "market_data_runtime_audit" in payload["sources"]
    assert "snapshot_builder_audit" in payload["sources"]
    assert any(
        entry["entry_type"] == "autopilot_runtime_audit"
        and entry["entry_id"] == "autopilot-audit-1"
        for entry in payload["entries"]
    )


async def test_operator_audit_view_reads_snapshot_builder_audit_records(
    tmp_path: Path,
) -> None:
    """Regression: the operator audit view must tolerate non-empty snapshot-builder
    audit stores. Records carry `created_at` (the build completion time), not
    `completed_at` — reading the wrong key was crashing the endpoint (KeyError)
    as soon as the first real record existed."""
    from datetime import UTC, datetime

    from trade_bot.operations.snapshot_builder import (
        LocalSnapshotBuilderAuditRepository,
        SnapshotBuilderAttemptStatus,
        SnapshotBuilderAuditRecord,
    )

    settings = _autopilot_operator_settings(tmp_path)
    LocalSnapshotBuilderAuditRepository(
        tmp_path / "snapshot_builder_audit.jsonl"
    ).append(
        SnapshotBuilderAuditRecord(
            audit_id="sb-audit-1",
            created_at=datetime(2026, 8, 11, 1, 0, tzinfo=UTC),
            status=SnapshotBuilderAttemptStatus.BUILT,
            reason="built for regression test",
            warmup_closed_candles=30,
            four_hour_closed_candles=32,
            one_hour_closed_candles=127,
            warmup_shortfall=0,
            field_shortfall_engines=(),
        )
    )
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/v1/operator/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert any(
        entry["entry_type"] == "snapshot_builder_audit"
        and entry["entry_id"] == "sb-audit-1"
        for entry in payload["entries"]
    )


async def test_operator_status_exposes_autopilot_state_and_audit_storage(
    tmp_path: Path,
) -> None:
    """RES-006: operator status surfaces the autopilot runtime state and the
    autopilot audit storage status while the autopilot is enabled."""
    from trade_bot.operations.autopilot_runtime import (
        AutopilotRunStatus,
        AutopilotState,
        LocalAutopilotStateRepository,
    )

    app = create_app()
    settings = _autopilot_operator_settings(tmp_path)
    LocalAutopilotStateRepository(tmp_path / "autopilot_state.json").save(
        AutopilotState(run_id="run-vis", status=AutopilotRunStatus.RUNNING)
    )
    app.dependency_overrides[get_settings] = lambda: settings
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/status")

    assert response.status_code == 200
    payload = response.json()
    autopilot = payload["autopilot"]
    assert autopilot is not None
    assert autopilot["status"] == "running"
    assert autopilot["run_id"] == "run-vis"
    assert autopilot["audit_storage"]["storage_path_configured"] is True
    assert "autopilot_runtime_audit" in payload["audit"]["sources"]
    assert "market_data_runtime_audit" in payload["audit"]["sources"]
    assert "snapshot_builder_audit" in payload["audit"]["sources"]


async def test_manual_testnet_order_proposal_confirm_single_use_under_concurrent_requests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from trade_bot.operations import manual_testnet_order_runtime as runtime_module

    async def fixed_timestamp(*, timeout_seconds: float, transport: object | None = None) -> object:
        del timeout_seconds, transport
        return SignedRequestTimestamp(
            timestamp_ms="1760000000789",
            server_time_offset_ms=0,
        )

    monkeypatch.setattr(runtime_module, "resolve_signed_request_timestamp", fixed_timestamp)
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )
    proposal_path = tmp_path / "manual_testnet_order_proposals.json"
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        proposal_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "signalType": "long_pullback",
                "entry": "25000.00",
                "stop": "24500.00",
                "target": "26000.00",
            },
        )
        assert proposal_response.status_code == 200
        proposal_payload = proposal_response.json()["proposal"]
        proposal_id = proposal_payload["proposal_id"]
        preview_payload = {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "LIMIT",
            "quantity": "0.00100000",
            "price": "25000.00",
        }

        transport_calls = 0

        async def gated_transport(
            url: str, headers: Mapping[str, str], timeout_seconds: float
        ) -> httpx.Response:
            nonlocal transport_calls
            del url, headers, timeout_seconds
            transport_calls += 1
            if transport_calls == 1:
                transport_entered.set()
                await release_transport.wait()
            return httpx.Response(
                200,
                json={
                    "symbol": "BTCUSDT",
                    "orderId": 555666777,
                    "clientOrderId": "concurrent-confirm-canary-1",
                    "transactTime": 1760000000000,
                    "status": "NEW",
                },
            )

        app.dependency_overrides[get_manual_limit_buy_place_transport] = lambda: gated_transport

        di_loaded = asyncio.Event()
        release_di = asyncio.Event()
        transport_entered = asyncio.Event()
        release_transport = asyncio.Event()
        loaded_repositories = 0

        async def gated_proposal_provider() -> LocalManualTestnetOrderProposalRepository:
            nonlocal loaded_repositories
            repository = LocalManualTestnetOrderProposalRepository(proposal_path)
            loaded_repositories += 1
            if loaded_repositories == 2:
                di_loaded.set()
            await release_di.wait()
            return repository

        app.dependency_overrides[
            get_manual_testnet_order_proposal_repository
        ] = gated_proposal_provider

        async def confirm_request() -> httpx.Response:
            return await client.post(
                "/api/v1/operator/manual-testnet-order/proposal-confirm",
                headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
                json={
                    "proposalId": proposal_id,
                    "preview": preview_payload,
                },
            )

        first_confirm = asyncio.create_task(confirm_request())
        second_confirm = asyncio.create_task(confirm_request())
        await asyncio.wait_for(di_loaded.wait(), timeout=10)
        release_di.set()
        await asyncio.wait_for(transport_entered.wait(), timeout=10)
        release_transport.set()
        first_response = await asyncio.wait_for(first_confirm, timeout=10)
        second_response = await asyncio.wait_for(second_confirm, timeout=10)

        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert sorted([first_response.status_code, second_response.status_code]) == [200, 409]
    assert transport_calls == 1
    place_records = [
        record
        for record in audit_response.json()["records"]
        if record["operation"] == "manual_limit_buy_place"
    ]
    assert len(place_records) == 1
    assert place_records[0]["status"] == "succeeded"


async def test_manual_testnet_order_proposal_confirm_allowlist_persist_failure_is_sanitized(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from trade_bot.api import routes
    from trade_bot.operations import manual_testnet_order_runtime as runtime_module

    class FailingPersistAllowlistRepository(LocalManualTestnetOrderAllowlistRepository):
        def _persist(self) -> None:
            raise OSError("disk full")

    async def fixed_timestamp(*, timeout_seconds: float, transport: object | None = None) -> object:
        del timeout_seconds, transport
        return SignedRequestTimestamp(
            timestamp_ms="1760000000789",
            server_time_offset_ms=0,
        )

    monkeypatch.setattr(runtime_module, "resolve_signed_request_timestamp", fixed_timestamp)
    monkeypatch.setattr(
        routes,
        "LocalManualTestnetOrderAllowlistRepository",
        FailingPersistAllowlistRepository,
    )
    _seed_manual_testnet_order_runtime_state(tmp_path)
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        execution_mode="testnet",
        operator_token=STRONG_OPERATOR_TOKEN,
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        run_records_file=str(tmp_path / "runs.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        testnet_execution={"enabled": True},
        manual_testnet_order_runtime={"enabled": True, "timeout_seconds": 1.0},
    )

    async def success_transport(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> httpx.Response:
        del url, headers, timeout_seconds
        return httpx.Response(
            200,
            json={
                "symbol": "BTCUSDT",
                "orderId": 555666777,
                "clientOrderId": "allowlist-fail-canary-2",
                "transactTime": 1760000000000,
                "status": "NEW",
            },
        )

    app.dependency_overrides[get_manual_limit_buy_place_transport] = lambda: success_transport
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        proposal_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-preview",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json={
                "signalType": "long_pullback",
                "entry": "25000.00",
                "stop": "24500.00",
                "target": "26000.00",
            },
        )
        assert proposal_response.status_code == 200
        proposal_payload = proposal_response.json()["proposal"]
        confirmation_payload = {
            "proposalId": proposal_payload["proposal_id"],
            "preview": {
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "quantity": "0.00100000",
                "price": "25000.00",
            },
        }
        confirm_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-confirm",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json=confirmation_payload,
        )
        retry_response = await client.post(
            "/api/v1/operator/manual-testnet-order/proposal-confirm",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
            json=confirmation_payload,
        )
        audit_response = await client.get(
            "/api/v1/operator/manual-testnet-order/audit",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )

    assert confirm_response.status_code == 503
    detail = confirm_response.json()["detail"]
    assert detail["message"] == (
        "Manual testnet LIMIT BUY placement succeeded, but the trusted allowlist "
        "approval could not be persisted; operator recovery required"
    )
    assert detail["audit_record"]["operation"] == "manual_testnet_order_allowlist_approve"
    assert detail["audit_record"]["status"] == "blocked"
    assert retry_response.status_code == 409
    records = audit_response.json()["records"]
    place_record = next(
        record for record in records if record["operation"] == "manual_limit_buy_place"
    )
    assert place_record["status"] == "succeeded"
    approve_failure_record = next(
        record
        for record in records
        if record["operation"] == "manual_testnet_order_allowlist_approve"
    )
    failure_metadata = approve_failure_record["response_metadata"]
    assert failure_metadata["placement_audit_id"] == place_record["audit_id"]
    assert failure_metadata["placement_status"] == "succeeded"
