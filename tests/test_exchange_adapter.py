from __future__ import annotations

import hmac
import inspect
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

import trade_bot.exchange.binance_testnet as binance_testnet
from trade_bot.core.config import Settings, TestnetAdapterSettings
from trade_bot.exchange import (
    BinanceSpotTestnetAdapter,
    ContractValidationError,
    DisabledExchangeOperation,
    DisabledTestnetClientBoundary,
    LocalRequestArtifactRepository,
    RequestArtifactExportError,
    TestnetClientRequestEnvelope,
    TestnetClientResponseEnvelope,
    build_binance_testnet_request_review_artifact,
    build_testnet_client_capability_report,
    create_binance_spot_testnet_client,
    dry_run_sign_contract_payload,
    request_review_artifact_to_dict,
    validate_binance_spot_testnet_contract,
)
from trade_bot.exchange import testnet_adapter_status_to_dict as adapter_status_to_dict
from trade_bot.paper_trading.models import OrderSide, OrderType


async def test_binance_spot_testnet_adapter_defaults_to_disabled_report_only() -> None:
    adapter = BinanceSpotTestnetAdapter()

    assert adapter.network_client is None
    assert adapter.status.adapter_exists is True
    assert adapter.status.adapter_enabled is False
    assert adapter.status.runtime_exchange_enabled is False
    assert adapter.status.network_client_instantiated is False
    assert adapter.status.credential_values_used is False
    assert adapter.status.contract_validation_available is True
    assert adapter.status.dry_run_signing_available is True
    assert adapter.status.request_artifact_review_available is True
    assert adapter.status.request_artifact_export_available is True
    assert adapter.status.signing_uses_settings_credentials is False
    assert adapter.status.signing_public_outputs_exposed is False
    assert adapter.status.client_boundary["boundary_exists"] is True
    assert adapter.status.client_boundary["client_enabled"] is False
    assert adapter.status.client_boundary["network_client_instantiated"] is False
    assert adapter.status.client_boundary["credential_values_used"] is False


def test_binance_spot_testnet_adapter_status_reflects_explicit_settings() -> None:
    adapter = BinanceSpotTestnetAdapter(
        TestnetAdapterSettings(adapter_enabled=True, runtime_exchange_enabled=True)
    )

    assert adapter.status.adapter_enabled is True
    assert adapter.status.runtime_exchange_enabled is True
    assert adapter.status.network_client_instantiated is False
    assert adapter.status.credential_values_used is False


@pytest.mark.parametrize(
    ("operation", "call"),
    [
        ("fetch_account", lambda adapter: adapter.fetch_account()),
        ("fetch_order", lambda adapter: adapter.fetch_order("order-1")),
        ("fetch_open_orders", lambda adapter: adapter.fetch_open_orders()),
        (
            "place_order",
            lambda adapter: adapter.place_order(
                side=OrderSide.BUY,
                order_type=OrderType.MARKET,
                quantity=Decimal("0.01"),
            ),
        ),
        ("cancel_order", lambda adapter: adapter.cancel_order("order-1")),
    ],
)
async def test_binance_spot_testnet_adapter_operations_fail_closed(
    operation: str,
    call: Callable[[BinanceSpotTestnetAdapter], Awaitable[object]],
) -> None:
    adapter = BinanceSpotTestnetAdapter()

    with pytest.raises(DisabledExchangeOperation) as exc_info:
        await call(adapter)

    assert exc_info.value.operation == operation
    assert exc_info.value.code == "testnet_adapter_disabled"
    assert str(exc_info.value) == (
        "Binance spot testnet adapter is report-only; "
        f"operation '{operation}' is not available."
    )
    assert adapter.network_client is None


def test_readiness_true_does_not_enable_adapter_or_use_credentials() -> None:
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
    )
    adapter = BinanceSpotTestnetAdapter(settings.testnet_adapter)

    assert adapter.status.adapter_enabled is False
    assert adapter.status.runtime_exchange_enabled is False
    assert adapter.status.credential_values_used is False
    assert "placeholder-key" not in repr(adapter.status)
    assert "placeholder-secret" not in repr(adapter.status)


def test_contract_validation_accepts_btcusdt_and_builds_deterministic_payload() -> None:
    first = validate_binance_spot_testnet_contract(
        "place_order",
        {
            "timestamp": 1760000000000,
            "quantity": Decimal("0.0100"),
            "symbol": "BTCUSDT",
            "type": "MARKET",
            "side": "BUY",
            "recvWindow": 5000,
        },
    )
    second = validate_binance_spot_testnet_contract(
        "place_order",
        {
            "side": "BUY",
            "recvWindow": 5000,
            "type": "MARKET",
            "symbol": "BTCUSDT",
            "quantity": Decimal("0.0100"),
            "timestamp": 1760000000000,
        },
    )

    assert first == second
    assert first.operation == "place_order"
    assert first.signed is True
    assert first.canonical_payload == (
        "quantity=0.0100&recvWindow=5000&side=BUY&symbol=BTCUSDT&"
        "timestamp=1760000000000&type=MARKET"
    )


@pytest.mark.parametrize(
    ("operation", "params", "message"),
    [
        ("withdraw", {"timestamp": 1760000000000}, "Unsupported"),
        (
            "place_order",
            {
                "symbol": "ETHUSDT",
                "side": "BUY",
                "type": "MARKET",
                "quantity": "0.01",
                "timestamp": 1760000000000,
            },
            "BTCUSDT",
        ),
        (
            "place_order",
            {
                "symbol": "BTCUSDT",
                "side": "SHORT",
                "type": "MARKET",
                "quantity": "0.01",
                "timestamp": 1760000000000,
            },
            "BUY or SELL",
        ),
        (
            "place_order",
            {
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "LIMIT",
                "quantity": "0.01",
                "timestamp": 1760000000000,
            },
            "MARKET",
        ),
        (
            "place_order",
            {
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "MARKET",
                "quantity": "0",
                "timestamp": 1760000000000,
            },
            "positive decimal",
        ),
        (
            "fetch_account",
            {"timestamp": 1760000000000, "symbol": "BTCUSDT"},
            "Unsupported parameters",
        ),
        ("fetch_order", {"symbol": "BTCUSDT", "timestamp": 1760000000000}, "exactly one"),
        (
            "cancel_order",
            {
                "symbol": "BTCUSDT",
                "orderId": "1",
                "origClientOrderId": "client-1",
                "timestamp": 1760000000000,
            },
            "exactly one",
        ),
        (
            "fetch_open_orders",
            {"symbol": "BTCUSDT", "timestamp": 176000000000, "recvWindow": 60001},
            "timestamp",
        ),
        (
            "fetch_account",
            {"timestamp": 1760000000000, "signature": "must-not-pass"},
            "not allowed",
        ),
        (
            "fetch_account",
            {"timestamp": 1760000000000, "extra": "not-allowed"},
            "Unsupported parameters",
        ),
    ],
)
def test_contract_validation_rejects_unsafe_operations_and_parameters(
    operation: str,
    params: dict[str, object],
    message: str,
) -> None:
    with pytest.raises(ContractValidationError, match=message):
        validate_binance_spot_testnet_contract(operation, params)


def test_dry_run_signing_uses_only_explicit_fixture_secret_not_settings() -> None:
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="settings-secret-must-not-be-used",
    )
    adapter = BinanceSpotTestnetAdapter(settings.testnet_adapter)
    contract = validate_binance_spot_testnet_contract(
        "fetch_account",
        {"timestamp": 1760000000000, "recvWindow": 5000},
    )

    signature = dry_run_sign_contract_payload(contract, fixture_secret="fixture-secret")
    settings_secret_signature = dry_run_sign_contract_payload(
        contract,
        fixture_secret=settings.binance_api_secret,
    )

    assert signature.payload == "recvWindow=5000&timestamp=1760000000000"
    assert signature.signature != settings_secret_signature.signature
    assert hmac.compare_digest(
        signature.signature,
        "6d3b8375178d7c8666ea26175aa5d303a512ffdb79f425266e9ed5fc7f4f97f0",
    )
    assert adapter.status.credential_values_used is False
    assert adapter.status.signing_uses_settings_credentials is False
    assert "settings-secret-must-not-be-used" not in repr(signature)
    assert "fixture-secret" not in repr(signature)


def test_adapter_status_public_output_exposes_design_flags_without_secrets() -> None:
    adapter = BinanceSpotTestnetAdapter()
    payload = adapter_status_to_dict(adapter.status)

    assert payload["contract_validation_available"] is True
    assert payload["dry_run_signing_available"] is True
    assert payload["request_artifact_review_available"] is True
    assert payload["request_artifact_export_available"] is True
    assert payload["signing_uses_settings_credentials"] is False
    assert payload["signing_public_outputs_exposed"] is False
    assert payload["client_boundary"] == {
        "boundary_name": "binance_spot_testnet_client",
        "phase": "phase_24_testnet_client_boundary",
        "boundary_exists": True,
        "client_enabled": False,
        "runtime_exchange_enabled": False,
        "factory_available": True,
        "factory_status": "disabled_fail_closed",
        "network_client_instantiated": False,
        "credential_values_used": False,
        "request_envelope_available": True,
        "response_envelope_available": True,
        "blocked_operations": list(binance_testnet.TESTNET_ADAPTER_BLOCKED_OPERATIONS),
        "reason": (
            "Pure client boundary metadata only: no HTTP session, streaming connection, SDK, "
            "credentials, signing, or exchange I/O is available."
        ),
    }
    assert "signature" not in str(payload).lower()


def test_testnet_client_boundary_factory_fails_closed_without_network_or_credentials() -> None:
    settings = Settings(
        execution_mode="testnet",
        binance_api_key="placeholder-key",
        binance_api_secret="placeholder-secret",
        testnet_api_key="placeholder-key",
        testnet_api_secret="placeholder-secret",
    )
    report = build_testnet_client_capability_report(settings.testnet_adapter)

    with pytest.raises(DisabledTestnetClientBoundary) as exc_info:
        create_binance_spot_testnet_client(settings.testnet_adapter)

    assert exc_info.value.code == "testnet_client_boundary_disabled"
    assert exc_info.value.operation == "create_binance_spot_testnet_client"
    assert report.client_enabled is False
    assert report.runtime_exchange_enabled is False
    assert report.network_client_instantiated is False
    assert report.credential_values_used is False
    assert "placeholder-key" not in repr(report)
    assert "placeholder-secret" not in repr(report)


def test_testnet_client_boundary_envelopes_are_inert_metadata_only() -> None:
    request = TestnetClientRequestEnvelope(
        request_id="request-1",
        operation="fetch_account",
        method="GET",
        path_template="/api/v3/account",
        params=(("timestamp", "1760000000000"),),
        signed=True,
    )
    response = TestnetClientResponseEnvelope(
        request_id=request.request_id,
        operation=request.operation,
        status="not_sent",
        payload={"runtime_exchange_enabled": False},
    )

    assert request.path_template == "/api/v3/account"
    assert response.status == "not_sent"
    assert response.payload["runtime_exchange_enabled"] is False


def test_request_review_artifact_is_deterministic_report_only_and_sanitized() -> None:
    contract = validate_binance_spot_testnet_contract(
        "place_order",
        {
            "timestamp": 1760000000000,
            "quantity": Decimal("0.0100"),
            "symbol": "BTCUSDT",
            "type": "MARKET",
            "side": "BUY",
            "recvWindow": 5000,
        },
    )
    generated_at = datetime(2026, 7, 26, 1, 2, 3, tzinfo=UTC)

    first = build_binance_testnet_request_review_artifact(contract, generated_at=generated_at)
    second = build_binance_testnet_request_review_artifact(contract, generated_at=generated_at)
    payload = request_review_artifact_to_dict(first)
    payload_text = json.dumps(payload, sort_keys=True)

    assert first == second
    assert payload["artifact_id"] == second.artifact_id
    assert payload["operation"] == "place_order"
    assert payload["symbol"] == "BTCUSDT"
    assert payload["side"] == "BUY"
    assert payload["type"] == "MARKET"
    assert payload["canonical_payload"] == (
        "quantity=0.0100&recvWindow=5000&side=BUY&symbol=BTCUSDT&"
        "timestamp=1760000000000&type=MARKET"
    )
    assert payload["timestamp_metadata"] == {
        "generated_at": "2026-07-26T01:02:03+00:00",
        "request_timestamp_ms": "1760000000000",
        "recv_window_ms": "5000",
    }
    assert payload["validation_status"] == "validated"
    assert payload["report_only"] is True
    assert payload["runtime_exchange_enabled"] is False
    blocked_capabilities = payload["blocked_capabilities"]
    assert isinstance(blocked_capabilities, list)
    assert "place_order" in blocked_capabilities
    assert "signature" not in payload_text.lower()
    assert "authorization" not in payload_text.lower()
    assert "secret" not in payload_text.lower()
    assert "api_key" not in payload_text.lower()


def test_request_review_artifact_requires_timezone_aware_generation_time() -> None:
    contract = validate_binance_spot_testnet_contract(
        "fetch_account",
        {"timestamp": 1760000000000},
    )

    with pytest.raises(RequestArtifactExportError, match="timezone-aware"):
        build_binance_testnet_request_review_artifact(
            contract,
            generated_at=datetime(2026, 7, 26, 1, 2, 3),
        )


def test_local_request_artifact_repository_writes_atomically_under_base_dir(
    tmp_path: Path,
) -> None:
    contract = validate_binance_spot_testnet_contract(
        "fetch_account",
        {"timestamp": 1760000000000, "recvWindow": 5000},
    )
    artifact = build_binance_testnet_request_review_artifact(
        contract,
        generated_at=datetime(2026, 7, 26, 1, 2, 3, tzinfo=UTC),
    )
    repository = LocalRequestArtifactRepository(tmp_path / "artifacts")

    repository.export_json(artifact, "reviews/fetch-account.json")

    destination = tmp_path / "artifacts" / "reviews" / "fetch-account.json"
    assert destination.exists()
    payload = json.loads(destination.read_text(encoding="utf-8"))
    assert payload == request_review_artifact_to_dict(artifact)
    assert not (destination.parent / ".fetch-account.json.tmp").exists()


@pytest.mark.parametrize(
    "relative_path",
    [
        "../escape.json",
        "https://example.test/artifact.json",
        "artifact.txt",
        "C:/tmp/artifact.json",
        "//server/share/artifact.json",
    ],
)
def test_local_request_artifact_repository_rejects_non_local_or_unsafe_paths(
    tmp_path: Path,
    relative_path: str,
) -> None:
    contract = validate_binance_spot_testnet_contract(
        "fetch_account",
        {"timestamp": 1760000000000},
    )
    artifact = build_binance_testnet_request_review_artifact(
        contract,
        generated_at=datetime(2026, 7, 26, 1, 2, 3, tzinfo=UTC),
    )
    repository = LocalRequestArtifactRepository(tmp_path / "artifacts")

    with pytest.raises(RequestArtifactExportError):
        repository.export_json(artifact, relative_path)


def test_adapter_module_has_no_network_or_binance_sdk_imports() -> None:
    source = inspect.getsource(binance_testnet).lower()

    assert "import httpx" not in source
    assert "import requests" not in source
    assert "websocket" not in source
    assert "binance.client" not in source
    assert "http.client" not in source
    assert "session(" not in source
