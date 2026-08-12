from __future__ import annotations

from pathlib import Path
from typing import cast

from httpx import ASGITransport, AsyncClient

from trade_bot.api.visualizer import (
    build_visualizer_payload,
    derive_manual_order_lifecycle,
    derive_visual_state,
)
from trade_bot.core.config import Settings, get_settings
from trade_bot.main import create_app

STRONG_OPERATOR_TOKEN = "Phase13OperatorToken-Strong-2026!"


def _autopilot_status_block(status: str, **overrides: object) -> dict[str, object]:
    return {
        "status": status,
        "run_id": "run-1" if status == "running" else None,
        "stop_reason": None,
        "consecutive_losses": 0,
        "placement_failures": 0,
        "open_position": None,
        **overrides,
    }


async def test_visualizer_route_serves_read_only_safe_html() -> None:
    app = create_app()
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/visualizer")

    assert response.status_code == 200
    assert "Trade Bot Visualizer" in response.text
    assert "/api/v1/operator/visualizer-state" in response.text
    assert "world-canvas" in response.text
    assert "visualizer-sidebar" in response.text
    assert "Pulse Stream" in response.text
    assert "State Mapping Precedence" in response.text
    assert "manual-lifecycle-state" in response.text
    assert "scene-ticker" in response.text
    assert "gate-strip-grid" in response.text
    assert "event-card-grid" in response.text
    assert "zone-identity-grid" in response.text
    assert "<button" not in response.text.lower()
    assert "manual-testnet-order/place" not in response.text
    assert "manual-testnet-order/preview" not in response.text
    assert "manual-testnet-order/order" not in response.text
    assert "Authorization" not in response.text
    assert "localStorage" not in response.text
    assert "sessionStorage" not in response.text
    assert "document.cookie" not in response.text
    assert "innerHTML" not in response.text


async def test_visualizer_state_endpoint_returns_read_only_summary(tmp_path: Path) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        app_name="pixel-bot",
        run_records_file=str(tmp_path / "runs.json"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        read_only_connectivity_audit_file=str(tmp_path / "connectivity_audit.json"),
        market_data_audit_file=str(tmp_path / "market_data_audit.jsonl"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        autopilot_audit_file=str(tmp_path / "autopilot_audit.jsonl"),
        autopilot_state_file=str(tmp_path / "autopilot_state.json"),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/operator/visualizer-state")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["bot"] == {
        "identifier": "pixel-bot",
        "display_name": "Trade Bot Pixel Monitor",
    }
    assert payload["visual"]["state"] == "idle"
    assert payload["visual"]["room"] == "Harbor Sleep Quarter"
    assert payload["visual"]["room_subtitle"] == "Quiet harbor skyline"
    assert payload["visual"]["motion_profile"] == "low drift"
    assert payload["manual_order_lifecycle"]["state"] == "idle"
    assert payload["order_cues"]["proposal_preview_active"] is False
    assert payload["scene"]["headline"] == "Passive harbor watch"
    assert payload["scene"]["stale_state_policy"].startswith("Latest relevant outcome wins")
    assert payload["summary"]["mode"] == "backtest"
    assert payload["summary"]["read_only_audit_count"] == 0
    assert payload["summary"]["manual_order_audit_count"] == 0
    assert payload["heartbeat"]["entry_count"] == 0
    assert payload["zones"]["items"][0]["room"] == "Harbor Sleep Quarter"
    assert payload["gate_progress"]["items"][0]["label"] == "Read-only gate"
    assert payload["ticker"]["items"][0]["label"] == "mode"
    assert payload["event_cards"]["items"][0]["id"] == "empty-visualizer"
    assert payload["source_endpoints"]["visualizer"] == "/api/v1/operator/visualizer-state"


def test_visualizer_mapping_prefers_error_for_failed_runtime_audit() -> None:
    visual = derive_visual_state(
        status_payload={},
        audit_payload={
            "entries": [
                {
                    "entry_type": "authenticated_read_only_runtime_audit",
                    "entry_id": "audit-1",
                    "action": "auth_failure",
                    "created_at": "2026-07-31T00:00:00+00:00",
                    "details": {"operation": "account_snapshot", "status": "auth_failure"},
                }
            ]
        },
    )

    assert visual["state"] == "error"
    assert visual["room"] == "Red Beacon Alley"


def test_visualizer_mapping_uses_latest_runtime_signal_instead_of_stale_error() -> None:
    visual = derive_visual_state(
        status_payload={
            "read_only_connectivity_gate": {"ready": True},
            "read_only_connectivity_runtime": {
                "last_audit": {
                    "operation": "ping",
                    "status": "succeeded",
                    "created_at": "2026-08-01T10:05:00+00:00",
                }
            },
        },
        audit_payload={
            "entries": [
                {
                    "entry_type": "authenticated_read_only_runtime_audit",
                    "entry_id": "audit-2",
                    "action": "auth_failure",
                    "created_at": "2026-08-01T10:01:00+00:00",
                    "details": {
                        "operation": "account_snapshot",
                        "status": "auth_failure",
                        "created_at": "2026-08-01T10:01:00+00:00",
                    },
                }
            ]
        },
    )

    assert visual["state"] == "scanning"
    assert visual["room"] == "Relay Garden"


def test_visualizer_mapping_marks_authenticated_success_as_analyzing() -> None:
    visual = derive_visual_state(
        status_payload={
            "authenticated_read_only_runtime": {
                "last_audit": {
                    "operation": "account_snapshot",
                    "status": "succeeded",
                    "created_at": "2026-08-01T10:08:00+00:00",
                }
            }
        },
        audit_payload={"entries": []},
    )

    assert visual["state"] == "analyzing"
    assert visual["room"] == "Signal Workshop"


def test_manual_order_lifecycle_maps_preview_place_cancel_and_error_states() -> None:
    preview = derive_manual_order_lifecycle(
        status_payload={
            "manual_testnet_order_runtime": {
                "last_audit": {
                    "operation": "manual_limit_buy_preview_proposal",
                    "status": "succeeded",
                    "reason": "Manual testnet signal preview prepared",
                    "created_at": "2026-08-01T10:00:00+00:00",
                }
            }
        },
        audit_payload={},
    )
    placed = derive_manual_order_lifecycle(
        status_payload={
            "manual_testnet_order_runtime": {
                "last_audit": {
                    "operation": "manual_limit_buy_place",
                    "status": "succeeded",
                    "reason": "Manual testnet LIMIT BUY placed successfully",
                    "created_at": "2026-08-01T10:01:00+00:00",
                }
            }
        },
        audit_payload={},
    )
    canceled = derive_manual_order_lifecycle(
        status_payload={
            "manual_testnet_order_runtime": {
                "last_audit": {
                    "operation": "manual_order_cancel",
                    "status": "succeeded",
                    "reason": "Manual testnet order canceled successfully",
                    "created_at": "2026-08-01T10:02:00+00:00",
                }
            }
        },
        audit_payload={},
    )
    failed = derive_manual_order_lifecycle(
        status_payload={
            "manual_testnet_order_runtime": {
                "last_audit": {
                    "operation": "manual_limit_buy_place",
                    "status": "http_error",
                    "reason": "Exchange rejected the request",
                    "created_at": "2026-08-01T10:03:00+00:00",
                }
            }
        },
        audit_payload={},
    )

    assert preview["state"] == "preview_ready"
    assert placed["state"] == "working_order"
    assert canceled["state"] == "canceled"
    assert failed["state"] == "error"


def test_visualizer_mapping_prefers_latest_manual_lifecycle_signal() -> None:
    visual = derive_visual_state(
        status_payload={
            "manual_testnet_order_runtime": {
                "last_audit": {
                    "operation": "manual_order_cancel",
                    "status": "succeeded",
                    "reason": "Manual testnet order canceled successfully",
                    "created_at": "2026-08-01T11:00:00+00:00",
                }
            }
        },
        audit_payload={
            "entries": [
                {
                    "entry_type": "manual_testnet_order_runtime_audit",
                    "entry_id": "audit-3",
                    "action": "http_error",
                    "created_at": "2026-08-01T10:59:00+00:00",
                    "details": {
                        "operation": "manual_limit_buy_place",
                        "status": "http_error",
                        "reason": "Older failure should not dominate",
                        "created_at": "2026-08-01T10:59:00+00:00",
                    },
                }
            ]
        },
    )

    assert visual["state"] == "canceled"
    assert visual["room"] == "Resolve Arcade"


def test_visualizer_payload_includes_manual_order_lifecycle_summary() -> None:
    payload = build_visualizer_payload(
        bot_identifier="pixel-bot",
        status_payload={
            "mode": "testnet",
            "manual_testnet_order_runtime": {
                "last_audit": {
                    "operation": "manual_limit_buy_preview_proposal",
                    "status": "succeeded",
                    "reason": "Manual testnet signal preview prepared",
                    "created_at": "2026-08-01T10:00:00+00:00",
                }
            },
            "read_only_connectivity_runtime": {"audit_count": 0, "last_audit": None},
            "authenticated_read_only_runtime": {"audit_count": 0, "last_audit": None},
            "pre_testnet_package": {"pre_testnet_ready": True, "runtime_testnet_ready": True},
            "operational_pause": {"state": {"paused": False}},
            "read_only_connectivity_gate": {"ready": False},
            "authenticated_read_only_gate": {"ready": False},
            "authenticated_runtime_preflight": {"ready": False},
        },
        audit_payload={"entries": []},
    )

    lifecycle = cast("dict[str, object]", payload["manual_order_lifecycle"])
    order_cues = cast("dict[str, object]", payload["order_cues"])
    scene = cast("dict[str, object]", payload["scene"])

    assert lifecycle["state"] == "preview_ready"
    assert lifecycle["latest_operation"] == "manual_limit_buy_preview_proposal"
    assert order_cues["proposal_preview_active"] is True
    assert order_cues["working_order_active"] is False
    assert scene["order_attention"] == "Proposal preview is waiting for explicit confirmation"


def test_visualizer_payload_builds_heartbeat_from_safe_audit_entries() -> None:
    payload = build_visualizer_payload(
        bot_identifier="pixel-bot",
        status_payload={
            "mode": "paper",
            "read_only_connectivity_runtime": {
                "audit_count": 1,
                "last_audit": {"status": "succeeded"},
            },
            "authenticated_read_only_runtime": {"audit_count": 0, "last_audit": None},
            "pre_testnet_package": {"pre_testnet_ready": False, "runtime_testnet_ready": False},
            "operational_pause": {"state": {"paused": False}},
            "read_only_connectivity_gate": {"ready": False},
            "authenticated_read_only_gate": {"ready": False},
            "authenticated_runtime_preflight": {"ready": False},
        },
        audit_payload={
            "entries": [
                {
                    "entry_type": "read_only_connectivity_audit",
                    "entry_id": "audit-3",
                    "action": "succeeded",
                    "created_at": "2026-07-31T00:00:00+00:00",
                    "details": {
                        "operation": "ping",
                        "status": "succeeded",
                        "created_at": "2026-07-31T00:00:00+00:00",
                    },
                }
            ]
        },
    )

    summary = cast("dict[str, object]", payload["summary"])
    visual = cast("dict[str, object]", payload["visual"])
    heartbeat = cast("dict[str, object]", payload["heartbeat"])
    entries = cast("list[dict[str, str]]", heartbeat["entries"])
    event_cards = cast("dict[str, object]", payload["event_cards"])
    ticker = cast("dict[str, object]", payload["ticker"])
    ticker_items = cast("list[dict[str, str]]", ticker["items"])
    event_card_items = cast("list[dict[str, str]]", event_cards["items"])

    assert summary["mode"] == "paper"
    assert visual["state"] == "scanning"
    assert ticker_items[1]["value"] == "scanning"
    assert event_card_items[0]["title"] == "read_only_connectivity_audit:succeeded"
    assert entries == [
        {
            "id": "audit-3",
            "time": "2026-07-31T00:00:00+00:00",
            "label": "read_only_connectivity_audit:succeeded",
            "message": "ping succeeded",
        }
    ]


def test_visualizer_payload_marks_working_order_open_order_signal() -> None:
    payload = build_visualizer_payload(
        bot_identifier="pixel-bot",
        status_payload={
            "mode": "testnet",
            "manual_testnet_order_runtime": {
                "audit_count": 2,
                "last_audit": {
                    "operation": "manual_open_orders_list",
                    "status": "succeeded",
                    "reason": "Open BTCUSDT order telemetry refreshed",
                    "created_at": "2026-08-01T10:11:00+00:00",
                }
            },
            "read_only_connectivity_runtime": {"audit_count": 1, "last_audit": None},
            "authenticated_read_only_runtime": {"audit_count": 0, "last_audit": None},
            "pre_testnet_package": {"pre_testnet_ready": True, "runtime_testnet_ready": False},
            "operational_pause": {"state": {"paused": False}},
            "read_only_connectivity_gate": {"ready": True},
            "authenticated_read_only_gate": {"ready": False},
            "authenticated_runtime_preflight": {"ready": False},
        },
        audit_payload={"entries": []},
    )

    order_cues = cast("dict[str, object]", payload["order_cues"])
    visual = cast("dict[str, object]", payload["visual"])

    assert visual["state"] == "working_order"
    assert order_cues["working_order_active"] is True
    assert order_cues["open_order_signal_active"] is True
    assert order_cues["operator_attention"] is True


def test_visualizer_uses_latest_strategy_signal_preview_state() -> None:
    visual = derive_visual_state(
        status_payload={
            "strategy_signal_runtime": {
                "latest_evaluation": {
                    "state": "preview_ready",
                    "summary": "Signal passed strategy and risk checks.",
                    "evaluated_at": "2026-08-02T10:00:00+00:00",
                }
            }
        },
        audit_payload={"entries": []},
    )

    assert visual["state"] == "preview_ready"
    assert visual["room"] == "Blueprint Loft"


# --- Slice S4: UI-2 (T27) autopilot state rendered in the visualizer ---


def test_visualizer_derives_autopilot_scanning_when_running_without_position() -> None:
    visual = derive_visual_state(
        status_payload={"autopilot": _autopilot_status_block("running")},
        audit_payload={"entries": []},
    )

    assert visual["state"] == "autopilot_scanning"
    assert visual["room"] == "Relay Garden"
    assert visual["signal_source"] == "autopilot"


def test_visualizer_derives_autopilot_working_order_when_running_with_position() -> None:
    visual = derive_visual_state(
        status_payload={
            "autopilot": _autopilot_status_block(
                "running",
                open_position={"entry": "100000.00", "stop": "95000.00", "target": "105000.00"},
            )
        },
        audit_payload={"entries": []},
    )

    assert visual["state"] == "autopilot_working_order"
    assert visual["room"] == "Order Bridge"


def test_visualizer_derives_autopilot_stopped_when_not_running() -> None:
    visual = derive_visual_state(
        status_payload={"autopilot": _autopilot_status_block("stopped")},
        audit_payload={"entries": []},
    )

    assert visual["state"] == "autopilot_stopped"
    assert visual["room"] == "Harbor Sleep Quarter"


def test_visualizer_derives_autopilot_killed_on_kill_kit_stop_reason() -> None:
    visual = derive_visual_state(
        status_payload={
            "autopilot": _autopilot_status_block(
                "stopped",
                stop_reason="max_consecutive_losses",
            )
        },
        audit_payload={"entries": []},
    )

    assert visual["state"] == "autopilot_killed"
    assert visual["room"] == "Red Beacon Alley"


def test_visualizer_payload_renders_autopilot_state_palette_and_rules() -> None:
    payload = build_visualizer_payload(
        bot_identifier="pixel-bot",
        status_payload={"autopilot": _autopilot_status_block("running")},
        audit_payload={"entries": []},
    )

    assert payload["visual"]["state"] == "autopilot_scanning"
    assert payload["visual"]["state_palette"]["autopilot_scanning"] == "mint"
    assert payload["visual"]["state_palette"]["autopilot_killed"] == "red"
    rule_states = [rule["state"] for rule in payload["visual"]["mapping_rules"]]
    assert rule_states[:4] == [
        "autopilot_killed",
        "autopilot_working_order",
        "autopilot_scanning",
        "autopilot_stopped",
    ]
    zone_keys = [item["key"] for item in payload["zones"]["items"]]
    assert {"autopilot_scanning", "autopilot_working_order", "autopilot_stopped",
            "autopilot_killed"} <= set(zone_keys)


async def test_visualizer_state_endpoint_renders_running_autopilot(tmp_path: Path) -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        app_name="pixel-bot",
        operator_token=STRONG_OPERATOR_TOKEN,
        run_records_file=str(tmp_path / "runs.json"),
        operator_approvals_file=str(tmp_path / "approvals.json"),
        artifact_reviews_file=str(tmp_path / "artifact_reviews.json"),
        operational_pause_file=str(tmp_path / "pause.json"),
        autopilot_audit_file=str(tmp_path / "autopilot_audit.jsonl"),
        autopilot_state_file=str(tmp_path / "autopilot_state.json"),
        snapshot_builder_audit_file=str(tmp_path / "snapshot_builder_audit.jsonl"),
        autopilot={"enabled": True},
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        start_response = await client.post(
            "/api/v1/operator/autopilot/start",
            headers={"Authorization": f"Bearer {STRONG_OPERATOR_TOKEN}"},
        )
        payload_response = await client.get("/api/v1/operator/visualizer-state")

    assert start_response.status_code == 200
    assert payload_response.status_code == 200
    payload = payload_response.json()
    assert payload["visual"]["state"] == "autopilot_scanning"
    assert payload["visual"]["room"] == "Relay Garden"
    assert payload["summary"]["mode"] == "backtest"


# --- Slice T13: trading-mode labels and 1d context shortfall warning ---


def test_visualizer_summary_exposes_trading_mode_labels() -> None:
    payload = build_visualizer_payload(
        bot_identifier="pixel-bot",
        status_payload={
            "trading_mode": {
                "setup_timeframe": "5m",
                "context_timeframe": "1h",
            }
        },
        audit_payload={"entries": []},
    )

    summary = cast("dict[str, object]", payload["summary"])
    assert summary["trading_setup_timeframe"] == "5m"
    assert summary["trading_context_timeframe"] == "1h"
    assert summary["trading_mode_warning"] == ""


def test_visualizer_summary_warns_on_1d_context_shortfall() -> None:
    payload = build_visualizer_payload(
        bot_identifier="pixel-bot",
        status_payload={
            "trading_mode": {
                "setup_timeframe": "4h",
                "context_timeframe": "1d",
            }
        },
        audit_payload={
            "entries": [
                {
                    "entry_type": "snapshot_builder_audit",
                    "entry_id": "audit-1d-shortfall",
                    "action": "completed",
                    "created_at": "2026-08-02T10:00:00+00:00",
                    "details": {
                        "audit_id": "audit-1d-shortfall",
                        "status": "completed",
                        "field_shortfall_engines": ["atr"],
                        "timeframe_counts": {"1d": 12},
                    },
                }
            ]
        },
    )

    summary = cast("dict[str, object]", payload["summary"])
    assert summary["trading_setup_timeframe"] == "4h"
    assert summary["trading_context_timeframe"] == "1d"
    warning = cast(str, summary["trading_mode_warning"])
    assert "1d" in warning
    assert "atr" in warning


def test_visualizer_summary_no_warning_without_1d_shortfall() -> None:
    payload = build_visualizer_payload(
        bot_identifier="pixel-bot",
        status_payload={
            "trading_mode": {
                "setup_timeframe": "4h",
                "context_timeframe": "1d",
            }
        },
        audit_payload={
            "entries": [
                {
                    "entry_type": "snapshot_builder_audit",
                    "entry_id": "audit-healthy",
                    "action": "completed",
                    "created_at": "2026-08-02T10:00:00+00:00",
                    "details": {
                        "audit_id": "audit-healthy",
                        "status": "completed",
                        "field_shortfall_engines": [],
                        "timeframe_counts": {"1d": 500},
                    },
                }
            ]
        },
    )

    summary = cast("dict[str, object]", payload["summary"])
    assert summary["trading_mode_warning"] == ""


def test_visualizer_summary_unknown_trading_mode_when_absent() -> None:
    payload = build_visualizer_payload(
        bot_identifier="pixel-bot",
        status_payload={},
        audit_payload={"entries": []},
    )

    summary = cast("dict[str, object]", payload["summary"])
    assert summary["trading_setup_timeframe"] == "unknown"
    assert summary["trading_context_timeframe"] == "unknown"
    assert summary["trading_mode_warning"] == ""
