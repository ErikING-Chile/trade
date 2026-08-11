from __future__ import annotations

import hmac
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import ClassVar, NoReturn, Protocol
from urllib.parse import urlencode

from trade_bot.core.config import TestnetAdapterSettings
from trade_bot.paper_trading.models import OrderSide, OrderType

TESTNET_ADAPTER_NAME = "binance_spot_testnet"
TESTNET_ADAPTER_PHASE = "phase_19_contract_validation"
TESTNET_ARTIFACT_PHASE = "phase_20_offline_artifact_review"
TESTNET_CLIENT_BOUNDARY_PHASE = "phase_24_testnet_client_boundary"
TESTNET_ADAPTER_CONTRACT_SYMBOL = "BTCUSDT"
TESTNET_ADAPTER_BLOCKED_OPERATIONS = (
    "fetch_account",
    "fetch_order",
    "fetch_open_orders",
    "place_order",
    "cancel_order",
)
DISABLED_OPERATION_CODE = "testnet_adapter_disabled"
DISABLED_CLIENT_BOUNDARY_CODE = "testnet_client_boundary_disabled"
SIGNED_OPERATIONS = frozenset(TESTNET_ADAPTER_BLOCKED_OPERATIONS)
_REQUIRED_PARAMS_BY_OPERATION = {
    "fetch_account": frozenset({"timestamp"}),
    "fetch_order": frozenset({"symbol", "timestamp"}),
    "fetch_open_orders": frozenset({"symbol", "timestamp"}),
    "place_order": frozenset({"symbol", "side", "type", "quantity", "timestamp"}),
    "cancel_order": frozenset({"symbol", "timestamp"}),
}
_ALLOWED_PARAMS_BY_OPERATION = {
    "fetch_account": frozenset({"timestamp", "recvWindow"}),
    "fetch_order": frozenset({"symbol", "orderId", "origClientOrderId", "timestamp", "recvWindow"}),
    "fetch_open_orders": frozenset({"symbol", "timestamp", "recvWindow"}),
    "place_order": frozenset({"symbol", "side", "type", "quantity", "timestamp", "recvWindow"}),
    "cancel_order": frozenset(
        {"symbol", "orderId", "origClientOrderId", "timestamp", "recvWindow"}
    ),
}
_SENSITIVE_PARAM_TERMS = frozenset(
    {"authorization", "bearer", "credential", "password", "secret", "signature", "token"}
)


class DisabledExchangeOperation(RuntimeError):
    def __init__(self, operation: str) -> None:
        self.operation = operation
        self.code = DISABLED_OPERATION_CODE
        super().__init__(
            "Binance spot testnet adapter is hard-disabled in Phase 19; "
            f"operation '{operation}' is not available."
        )


class DisabledTestnetClientBoundary(RuntimeError):
    def __init__(self, operation: str) -> None:
        self.operation = operation
        self.code = DISABLED_CLIENT_BOUNDARY_CODE
        super().__init__(
            "Binance spot testnet client boundary is blocked by Phase 24 safety flags; "
            f"operation '{operation}' is not available."
        )


class ContractValidationError(ValueError):
    pass


class RequestArtifactExportError(ValueError):
    pass


class ExchangeAdapter(Protocol):
    async def fetch_account(self) -> object: ...

    async def fetch_order(self, order_id: str) -> object: ...

    async def fetch_open_orders(self) -> tuple[object, ...]: ...

    async def place_order(
        self,
        *,
        side: OrderSide,
        order_type: OrderType,
        quantity: Decimal,
        symbol: str = "BTCUSDT",
        client_order_id: str | None = None,
    ) -> object: ...

    async def cancel_order(self, order_id: str) -> object: ...


class BinanceSpotTestnetClient(Protocol):
    async def send(
        self,
        request: TestnetClientRequestEnvelope,
    ) -> TestnetClientResponseEnvelope: ...


@dataclass(frozen=True)
class TestnetAdapterStatus:
    adapter_name: str
    phase: str
    adapter_exists: bool
    adapter_enabled: bool
    runtime_exchange_enabled: bool
    network_client_instantiated: bool
    credential_values_used: bool
    contract_validation_available: bool
    dry_run_signing_available: bool
    request_artifact_review_available: bool
    request_artifact_export_available: bool
    signing_uses_settings_credentials: bool
    signing_public_outputs_exposed: bool
    client_boundary: dict[str, object]
    status: str
    blocked_operations: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class TestnetClientRequestEnvelope:
    __test__: ClassVar[bool] = False

    request_id: str
    operation: str
    method: str
    path_template: str
    params: tuple[tuple[str, str], ...]
    signed: bool
    metadata: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class TestnetClientResponseEnvelope:
    __test__: ClassVar[bool] = False

    request_id: str
    operation: str
    status: str
    payload: Mapping[str, object]
    metadata: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class TestnetClientCapabilityReport:
    boundary_name: str
    phase: str
    boundary_exists: bool
    client_enabled: bool
    runtime_exchange_enabled: bool
    factory_available: bool
    factory_status: str
    network_client_instantiated: bool
    credential_values_used: bool
    request_envelope_available: bool
    response_envelope_available: bool
    blocked_operations: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class BinanceTestnetRequestContract:
    operation: str
    params: tuple[tuple[str, str], ...]
    canonical_payload: str
    signed: bool


@dataclass(frozen=True)
class DryRunSignature:
    algorithm: str
    payload: str
    signature: str


@dataclass(frozen=True)
class RequestArtifactTimestampMetadata:
    generated_at: datetime
    request_timestamp_ms: str | None
    recv_window_ms: str | None


@dataclass(frozen=True)
class BinanceTestnetRequestReviewArtifact:
    artifact_version: str
    artifact_id: str
    phase: str
    operation: str
    symbol: str | None
    side: str | None
    order_type: str | None
    canonical_payload: str
    timestamp_metadata: RequestArtifactTimestampMetadata
    validation_status: str
    blocked_capabilities: tuple[str, ...]
    report_only: bool
    runtime_exchange_enabled: bool


class BinanceSpotTestnetAdapter:
    adapter_name = TESTNET_ADAPTER_NAME
    phase = TESTNET_ADAPTER_PHASE

    def __init__(self, settings: TestnetAdapterSettings | None = None) -> None:
        self.settings = settings or TestnetAdapterSettings()
        self.network_client: None = None

    @property
    def status(self) -> TestnetAdapterStatus:
        return TestnetAdapterStatus(
            adapter_name=self.adapter_name,
            phase=self.phase,
            adapter_exists=True,
            adapter_enabled=self.settings.adapter_enabled,
            runtime_exchange_enabled=self.settings.runtime_exchange_enabled,
            network_client_instantiated=False,
            credential_values_used=False,
            contract_validation_available=True,
            dry_run_signing_available=True,
            request_artifact_review_available=True,
            request_artifact_export_available=True,
            signing_uses_settings_credentials=False,
            signing_public_outputs_exposed=False,
            client_boundary=testnet_client_capability_report_to_dict(
                build_testnet_client_capability_report(self.settings)
            ),
            status="disabled",
            blocked_operations=TESTNET_ADAPTER_BLOCKED_OPERATIONS,
            reason=(
                "Contract validation and dry-run signing design only: exchange I/O is unavailable "
                "until a future phase explicitly enables it."
            ),
        )

    async def fetch_account(self) -> NoReturn:
        self._raise_disabled("fetch_account")

    async def fetch_order(self, order_id: str) -> NoReturn:
        self._raise_disabled("fetch_order")

    async def fetch_open_orders(self) -> NoReturn:
        self._raise_disabled("fetch_open_orders")

    async def place_order(
        self,
        *,
        side: OrderSide,
        order_type: OrderType,
        quantity: Decimal,
        symbol: str = "BTCUSDT",
        client_order_id: str | None = None,
    ) -> NoReturn:
        self._raise_disabled("place_order")

    async def cancel_order(self, order_id: str) -> NoReturn:
        self._raise_disabled("cancel_order")

    @staticmethod
    def _raise_disabled(operation: str) -> NoReturn:
        raise DisabledExchangeOperation(operation)


def testnet_adapter_status_to_dict(status: TestnetAdapterStatus) -> dict[str, object]:
    return {
        "adapter_name": status.adapter_name,
        "phase": status.phase,
        "adapter_exists": status.adapter_exists,
        "adapter_enabled": status.adapter_enabled,
        "runtime_exchange_enabled": status.runtime_exchange_enabled,
        "network_client_instantiated": status.network_client_instantiated,
        "credential_values_used": status.credential_values_used,
        "contract_validation_available": status.contract_validation_available,
        "dry_run_signing_available": status.dry_run_signing_available,
        "request_artifact_review_available": status.request_artifact_review_available,
        "request_artifact_export_available": status.request_artifact_export_available,
        "signing_uses_settings_credentials": status.signing_uses_settings_credentials,
        "signing_public_outputs_exposed": status.signing_public_outputs_exposed,
        "client_boundary": status.client_boundary,
        "status": status.status,
        "blocked_operations": list(status.blocked_operations),
        "reason": status.reason,
    }


def build_testnet_client_capability_report(
    settings: TestnetAdapterSettings | None = None,
) -> TestnetClientCapabilityReport:
    adapter_settings = settings or TestnetAdapterSettings()
    return TestnetClientCapabilityReport(
        boundary_name="binance_spot_testnet_client",
        phase=TESTNET_CLIENT_BOUNDARY_PHASE,
        boundary_exists=True,
        client_enabled=False,
        runtime_exchange_enabled=adapter_settings.runtime_exchange_enabled,
        factory_available=True,
        factory_status="disabled_fail_closed",
        network_client_instantiated=False,
        credential_values_used=False,
        request_envelope_available=True,
        response_envelope_available=True,
        blocked_operations=TESTNET_ADAPTER_BLOCKED_OPERATIONS,
        reason=(
            "Pure client boundary metadata only: no HTTP session, streaming connection, SDK, "
            "credentials, signing, or exchange I/O is available."
        ),
    )


def testnet_client_capability_report_to_dict(
    report: TestnetClientCapabilityReport,
) -> dict[str, object]:
    return {
        "boundary_name": report.boundary_name,
        "phase": report.phase,
        "boundary_exists": report.boundary_exists,
        "client_enabled": report.client_enabled,
        "runtime_exchange_enabled": report.runtime_exchange_enabled,
        "factory_available": report.factory_available,
        "factory_status": report.factory_status,
        "network_client_instantiated": report.network_client_instantiated,
        "credential_values_used": report.credential_values_used,
        "request_envelope_available": report.request_envelope_available,
        "response_envelope_available": report.response_envelope_available,
        "blocked_operations": list(report.blocked_operations),
        "reason": report.reason,
    }


def create_binance_spot_testnet_client(
    settings: TestnetAdapterSettings | None = None,
) -> NoReturn:
    build_testnet_client_capability_report(settings)
    raise DisabledTestnetClientBoundary("create_binance_spot_testnet_client")


def validate_binance_spot_testnet_contract(
    operation: str,
    params: Mapping[str, object],
) -> BinanceTestnetRequestContract:
    if operation not in SIGNED_OPERATIONS:
        msg = f"Unsupported Binance spot testnet operation: {operation}"
        raise ContractValidationError(msg)

    normalized = _normalize_params(params)
    required = _REQUIRED_PARAMS_BY_OPERATION[operation]
    allowed = _ALLOWED_PARAMS_BY_OPERATION[operation]
    unknown = tuple(sorted(key for key in normalized if key not in allowed))
    if unknown:
        msg = f"Unsupported parameters for {operation}: {', '.join(unknown)}"
        raise ContractValidationError(msg)
    missing = tuple(sorted(key for key in required if key not in normalized))
    if missing:
        msg = f"Missing required parameters for {operation}: {', '.join(missing)}"
        raise ContractValidationError(msg)

    _validate_symbol(operation, normalized)
    _validate_order_lookup(operation, normalized)
    _validate_side_and_type(operation, normalized)
    _validate_timestamp_and_recv_window(normalized)

    if operation == "place_order":
        _validate_positive_decimal("quantity", normalized["quantity"])

    canonical_params = tuple(sorted(normalized.items()))
    return BinanceTestnetRequestContract(
        operation=operation,
        params=canonical_params,
        canonical_payload=urlencode(canonical_params),
        signed=operation in SIGNED_OPERATIONS,
    )


def dry_run_sign_contract_payload(
    contract: BinanceTestnetRequestContract,
    *,
    fixture_secret: str,
) -> DryRunSignature:
    if not fixture_secret:
        msg = "Dry-run signing requires an explicit in-memory fixture secret"
        raise ContractValidationError(msg)
    signature = hmac.new(
        fixture_secret.encode("utf-8"),
        contract.canonical_payload.encode("utf-8"),
        sha256,
    ).hexdigest()
    return DryRunSignature(
        algorithm="HMAC-SHA256 dry-run local only",
        payload=contract.canonical_payload,
        signature=signature,
    )


def build_binance_testnet_request_review_artifact(
    contract: BinanceTestnetRequestContract,
    *,
    generated_at: datetime | None = None,
) -> BinanceTestnetRequestReviewArtifact:
    created_at = generated_at or datetime.now(UTC)
    if created_at.tzinfo is None:
        msg = "generated_at must be timezone-aware"
        raise RequestArtifactExportError(msg)
    params = dict(contract.params)
    canonical_payload = urlencode(
        tuple((key, _redact_param_value(key, value)) for key, value in contract.params)
    )
    fingerprint_payload = {
        "artifact_version": "1",
        "phase": TESTNET_ARTIFACT_PHASE,
        "operation": contract.operation,
        "canonical_payload": canonical_payload,
        "generated_at": created_at.astimezone(UTC).isoformat(),
        "validation_status": "validated",
        "report_only": True,
        "runtime_exchange_enabled": False,
    }
    artifact_id = sha256(
        json.dumps(fingerprint_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return BinanceTestnetRequestReviewArtifact(
        artifact_version="1",
        artifact_id=artifact_id,
        phase=TESTNET_ARTIFACT_PHASE,
        operation=contract.operation,
        symbol=params.get("symbol"),
        side=params.get("side"),
        order_type=params.get("type"),
        canonical_payload=canonical_payload,
        timestamp_metadata=RequestArtifactTimestampMetadata(
            generated_at=created_at.astimezone(UTC),
            request_timestamp_ms=params.get("timestamp"),
            recv_window_ms=params.get("recvWindow"),
        ),
        validation_status="validated",
        blocked_capabilities=TESTNET_ADAPTER_BLOCKED_OPERATIONS,
        report_only=True,
        runtime_exchange_enabled=False,
    )


def request_review_artifact_to_dict(
    artifact: BinanceTestnetRequestReviewArtifact,
) -> dict[str, object]:
    return {
        "artifact_version": artifact.artifact_version,
        "artifact_id": artifact.artifact_id,
        "phase": artifact.phase,
        "operation": artifact.operation,
        "symbol": artifact.symbol,
        "side": artifact.side,
        "type": artifact.order_type,
        "canonical_payload": artifact.canonical_payload,
        "timestamp_metadata": {
            "generated_at": artifact.timestamp_metadata.generated_at.isoformat(),
            "request_timestamp_ms": artifact.timestamp_metadata.request_timestamp_ms,
            "recv_window_ms": artifact.timestamp_metadata.recv_window_ms,
        },
        "validation_status": artifact.validation_status,
        "blocked_capabilities": list(artifact.blocked_capabilities),
        "report_only": artifact.report_only,
        "runtime_exchange_enabled": artifact.runtime_exchange_enabled,
    }


class LocalRequestArtifactRepository:
    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)

    def export_json(
        self,
        artifact: BinanceTestnetRequestReviewArtifact,
        relative_path: str | Path,
    ) -> None:
        destination = self._resolve_local_path(relative_path)
        payload = request_review_artifact_to_dict(artifact)
        serialized = json.dumps(payload, indent=2, sort_keys=True) + "\n"
        if _contains_sensitive_text(serialized):
            msg = "Request artifact export payload contains sensitive material"
            raise RequestArtifactExportError(msg)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f".{destination.name}.tmp")
        temporary.write_text(serialized, encoding="utf-8")
        os.replace(temporary, destination)

    def _resolve_local_path(self, relative_path: str | Path) -> Path:
        candidate = Path(relative_path)
        text = str(relative_path)
        if candidate.is_absolute() or "://" in text or text.startswith(("\\\\", "//")):
            msg = "Request artifact exports require a relative local path"
            raise RequestArtifactExportError(msg)
        resolved_base = self.base_dir.resolve()
        resolved_destination = (resolved_base / candidate).resolve()
        if resolved_destination.suffix.lower() != ".json":
            msg = "Request artifact exports must use a .json file"
            raise RequestArtifactExportError(msg)
        if (
            resolved_destination != resolved_base
            and resolved_base not in resolved_destination.parents
        ):
            msg = "Request artifact export path must stay within the configured local directory"
            raise RequestArtifactExportError(msg)
        return resolved_destination


def _normalize_params(params: Mapping[str, object]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for key, value in params.items():
        if not key or value is None:
            msg = "Contract parameters must use non-empty names and values"
            raise ContractValidationError(msg)
        if _is_sensitive_param_name(str(key)):
            msg = f"Contract parameter {key} is not allowed in dry-run review artifacts"
            raise ContractValidationError(msg)
        text = str(value)
        if text == "":
            msg = f"Contract parameter {key} must not be empty"
            raise ContractValidationError(msg)
        normalized[key] = text
    return normalized


def _redact_param_value(key: str, value: str) -> str:
    if _is_sensitive_param_name(key):
        return "[redacted]"
    return value


def _is_sensitive_param_name(key: str) -> bool:
    normalized = key.replace("-", "_").lower()
    return "api_key" in normalized or any(term in normalized for term in _SENSITIVE_PARAM_TERMS)


def _contains_sensitive_text(value: str) -> bool:
    lowered = value.lower()
    return any(term in lowered for term in ("authorization", "bearer ", "api_key", "secret"))


def _validate_symbol(operation: str, params: Mapping[str, str]) -> None:
    if operation == "fetch_account":
        if "symbol" in params:
            msg = "fetch_account must not include a symbol parameter"
            raise ContractValidationError(msg)
        return
    if params.get("symbol") != TESTNET_ADAPTER_CONTRACT_SYMBOL:
        msg = "Binance spot testnet contract validation is limited to BTCUSDT"
        raise ContractValidationError(msg)


def _validate_order_lookup(operation: str, params: Mapping[str, str]) -> None:
    if operation not in {"fetch_order", "cancel_order"}:
        return
    has_order_id = bool(params.get("orderId"))
    has_client_order_id = bool(params.get("origClientOrderId"))
    if has_order_id == has_client_order_id:
        msg = f"{operation} requires exactly one of orderId or origClientOrderId"
        raise ContractValidationError(msg)


def _validate_side_and_type(operation: str, params: Mapping[str, str]) -> None:
    if operation != "place_order":
        return
    if params["side"] not in {"BUY", "SELL"}:
        msg = "place_order side must be BUY or SELL"
        raise ContractValidationError(msg)
    if params["type"] != "MARKET":
        msg = "Phase 19 place_order contract design is limited to MARKET orders"
        raise ContractValidationError(msg)


def _validate_timestamp_and_recv_window(params: Mapping[str, str]) -> None:
    timestamp = params.get("timestamp")
    if timestamp is None or not timestamp.isdecimal() or int(timestamp) <= 0:
        msg = "timestamp must be a positive integer millisecond value"
        raise ContractValidationError(msg)
    if len(timestamp) != 13:
        msg = "timestamp must use millisecond shape with 13 digits"
        raise ContractValidationError(msg)

    recv_window = params.get("recvWindow")
    if recv_window is None:
        return
    if not recv_window.isdecimal() or not 1 <= int(recv_window) <= 60000:
        msg = "recvWindow must be an integer between 1 and 60000 milliseconds"
        raise ContractValidationError(msg)


def _validate_positive_decimal(key: str, value: str) -> None:
    try:
        parsed = Decimal(value)
    except Exception as exc:
        msg = f"{key} must be a positive decimal value"
        raise ContractValidationError(msg) from exc
    if parsed <= 0:
        msg = f"{key} must be a positive decimal value"
        raise ContractValidationError(msg)
