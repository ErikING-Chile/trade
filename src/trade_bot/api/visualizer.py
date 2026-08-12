from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import cast

ERROR_VISUAL_ACTIONS = frozenset(
    {
        "blocked",
        "rate_limited",
        "timeout",
        "network_error",
        "http_error",
        "auth_failure",
        "signing_error",
        "mapping_error",
    }
)
SUCCESS_VISUAL_ACTIONS = frozenset({"succeeded"})

VISUAL_ROOM_BY_STATE: dict[str, str] = {
    "idle": "Harbor Sleep Quarter",
    "scanning": "Relay Garden",
    "analyzing": "Signal Workshop",
    "preview_ready": "Blueprint Loft",
    "working_order": "Order Bridge",
    "canceled": "Resolve Arcade",
    "error": "Red Beacon Alley",
    "autopilot_scanning": "Relay Garden",
    "autopilot_working_order": "Order Bridge",
    "autopilot_stopped": "Harbor Sleep Quarter",
    "autopilot_killed": "Red Beacon Alley",
}

AUTOPILOT_KILL_STOP_REASONS = frozenset(
    {"manual_pause", "max_consecutive_losses", "max_placement_failures"}
)

VISUAL_STATE_RULES: tuple[dict[str, str], ...] = (
    {
        "state": "autopilot_killed",
        "room": VISUAL_ROOM_BY_STATE["autopilot_killed"],
        "when": (
            "The autopilot runtime is engaged and stopped after a kill-kit stop reason "
            "(manual pause, max consecutive losses, or max placement failures)."
        ),
    },
    {
        "state": "autopilot_working_order",
        "room": VISUAL_ROOM_BY_STATE["autopilot_working_order"],
        "when": (
            "The autopilot runtime is engaged and running with an open position under watch."
        ),
    },
    {
        "state": "autopilot_scanning",
        "room": VISUAL_ROOM_BY_STATE["autopilot_scanning"],
        "when": (
            "The autopilot runtime is engaged and running with no open position."
        ),
    },
    {
        "state": "autopilot_stopped",
        "room": VISUAL_ROOM_BY_STATE["autopilot_stopped"],
        "when": (
            "The autopilot runtime is engaged and stopped without a kill-kit stop reason."
        ),
    },
    {
        "state": "error",
        "room": VISUAL_ROOM_BY_STATE["error"],
        "when": (
            "The newest relevant runtime outcome across read-only, authenticated read-only, "
            "or manual-order telemetry is a failed or blocked result. Older failures do not "
            "override newer successful telemetry."
        ),
    },
    {
        "state": "working_order",
        "room": VISUAL_ROOM_BY_STATE["working_order"],
        "when": (
            "The newest manual-order lifecycle signal reports a succeeded place, open-orders, "
            "or order-status monitoring step."
        ),
    },
    {
        "state": "preview_ready",
        "room": VISUAL_ROOM_BY_STATE["preview_ready"],
        "when": (
            "The newest manual-order lifecycle signal reports a succeeded proposal preview or "
            "local preview generation that still requires explicit operator confirmation."
        ),
    },
    {
        "state": "canceled",
        "room": VISUAL_ROOM_BY_STATE["canceled"],
        "when": (
            "The newest manual-order lifecycle signal reports a succeeded cancel "
            "or resolved outcome."
        ),
    },
    {
        "state": "analyzing",
        "room": VISUAL_ROOM_BY_STATE["analyzing"],
        "when": (
            "No newer manual-order lifecycle outcome exists, and the newest authenticated "
            "read-only runtime signal succeeded, or authenticated/preflight readiness is visible."
        ),
    },
    {
        "state": "scanning",
        "room": VISUAL_ROOM_BY_STATE["scanning"],
        "when": (
            "No newer manual-order/authenticated outcome exists, and the newest read-only "
            "connectivity runtime signal succeeded, or the read-only connectivity gate is ready."
        ),
    },
    {
        "state": "idle",
        "room": VISUAL_ROOM_BY_STATE["idle"],
        "when": (
            "No recent relevant runtime outcome exists, so the visualizer falls back "
            "to passive monitoring."
        ),
    },
)


def build_visualizer_payload(
    *,
    bot_identifier: str,
    status_payload: Mapping[str, object],
    audit_payload: Mapping[str, object],
) -> dict[str, object]:
    visual = derive_visual_state(status_payload, audit_payload)
    manual_order_lifecycle = derive_manual_order_lifecycle(status_payload, audit_payload)
    heartbeat_entries = _build_heartbeat_entries(audit_payload)
    latest_read_only_status = _latest_runtime_status(
        cast("Mapping[str, object] | None", status_payload.get("read_only_connectivity_runtime")),
    )
    latest_authenticated_status = _latest_runtime_status(
        cast("Mapping[str, object] | None", status_payload.get("authenticated_read_only_runtime")),
    )
    latest_strategy_signal = _mapping_at(
        status_payload,
        "strategy_signal_runtime",
        "latest_evaluation",
    )
    trading_mode = _mapping_at(status_payload, "trading_mode")
    summary = {
        "mode": _string_or_default(status_payload.get("mode"), "unknown"),
        "trading_setup_timeframe": (
            "unknown" if trading_mode is None else _string_or_default(
                trading_mode.get("setup_timeframe"), "unknown"
            )
        ),
        "trading_context_timeframe": (
            "unknown" if trading_mode is None else _string_or_default(
                trading_mode.get("context_timeframe"), "unknown"
            )
        ),
        "trading_mode_warning": _trading_mode_warning(
            trading_mode,
            audit_payload,
        ),
        "paused": _bool_at(status_payload, "operational_pause", "state", "paused"),
        "pre_testnet_ready": _bool_at(
            status_payload,
            "pre_testnet_package",
            "pre_testnet_ready",
        ),
        "runtime_testnet_ready": _bool_at(
            status_payload,
            "pre_testnet_package",
            "runtime_testnet_ready",
        ),
        "read_only_connectivity_gate_ready": _bool_at(
            status_payload,
            "read_only_connectivity_gate",
            "ready",
        ),
        "authenticated_read_only_gate_ready": _bool_at(
            status_payload,
            "authenticated_read_only_gate",
            "ready",
        ),
        "authenticated_runtime_preflight_ready": _bool_at(
            status_payload,
            "authenticated_runtime_preflight",
            "ready",
        ),
        "read_only_audit_count": _int_at(
            status_payload,
            "read_only_connectivity_runtime",
            "audit_count",
        ),
        "authenticated_audit_count": _int_at(
            status_payload,
            "authenticated_read_only_runtime",
            "audit_count",
        ),
        "manual_order_audit_count": _int_at(
            status_payload,
            "manual_testnet_order_runtime",
            "audit_count",
        ),
        "latest_read_only_status": latest_read_only_status,
        "latest_authenticated_status": latest_authenticated_status,
        "latest_manual_order_status": _latest_runtime_status(
            cast(
                "Mapping[str, object] | None",
                status_payload.get("manual_testnet_order_runtime"),
            ),
        ),
        "latest_strategy_signal_state": _string_or_default(
            None if latest_strategy_signal is None else latest_strategy_signal.get("state"),
            "unknown",
        ),
    }
    order_cues = _build_order_cues(manual_order_lifecycle)
    return {
        "status": "ok",
        "bot": {
            "identifier": bot_identifier,
            "display_name": "Trade Bot Pixel Monitor",
        },
        "visual": {
            **visual,
            "mapping_rules": [dict(rule) for rule in VISUAL_STATE_RULES],
            "state_palette": {
                "idle": "moon",
                "scanning": "mint",
                "analyzing": "sky",
                "preview_ready": "amber",
                "working_order": "violet",
                "canceled": "slate",
                "error": "red",
                "autopilot_scanning": "mint",
                "autopilot_working_order": "violet",
                "autopilot_stopped": "moon",
                "autopilot_killed": "red",
            },
            "room_subtitle": _room_subtitle(_string_or_default(visual.get("state"), "idle")),
            "motion_profile": _motion_profile(_string_or_default(visual.get("state"), "idle")),
            "intensity": _visual_intensity(_string_or_default(visual.get("state"), "idle")),
        },
        "summary": summary,
        "heartbeat": {
            "entry_count": len(heartbeat_entries),
            "entries": heartbeat_entries,
        },
        "manual_order_lifecycle": manual_order_lifecycle,
        "scene": _build_scene_metadata(visual, manual_order_lifecycle, summary, order_cues),
        "zones": {"items": _build_zone_cards(_string_or_default(visual.get("state"), "idle"))},
        "gate_progress": {"items": _build_gate_progress(summary)},
        "ticker": {
            "items": _build_ticker_items(
                summary=summary,
                visual=visual,
                lifecycle=manual_order_lifecycle,
                heartbeat_entries=heartbeat_entries,
            )
        },
        "event_cards": {
            "items": _build_event_cards(
                heartbeat_entries=heartbeat_entries,
                visual=visual,
                lifecycle=manual_order_lifecycle,
            )
        },
        "order_cues": order_cues,
        "source_endpoints": {
            "status": "/api/v1/operator/status",
            "audit": "/api/v1/operator/audit?limit=12",
            "visualizer": "/api/v1/operator/visualizer-state",
        },
    }


def derive_visual_state(
    status_payload: Mapping[str, object],
    audit_payload: Mapping[str, object],
) -> dict[str, str]:
    autopilot_signal = _autopilot_visual_signal(status_payload)
    if autopilot_signal is not None:
        return autopilot_signal
    latest_signal = _latest_visual_signal(status_payload, audit_payload)
    if latest_signal is not None:
        return latest_signal
    if _has_authenticated_ready_gate(status_payload):
        return {
            "state": "analyzing",
            "room": VISUAL_ROOM_BY_STATE["analyzing"],
            "reason": (
                "Authenticated inspection readiness is present, so the monitor stays "
                "in analysis mode."
            ),
            "signal_source": "readiness",
            "signal_time": "unknown",
        }
    if _bool_at(status_payload, "read_only_connectivity_gate", "ready"):
        return {
            "state": "scanning",
            "room": VISUAL_ROOM_BY_STATE["scanning"],
            "reason": (
                "Read-only connectivity readiness is present, so the monitor stays "
                "in scanning mode."
            ),
            "signal_source": "readiness",
            "signal_time": "unknown",
        }
    return {
        "state": "idle",
        "room": VISUAL_ROOM_BY_STATE["idle"],
        "reason": "No recent runtime signal is available yet.",
        "signal_source": "none",
        "signal_time": "unknown",
    }


def derive_manual_order_lifecycle(
    status_payload: Mapping[str, object],
    audit_payload: Mapping[str, object],
) -> dict[str, str]:
    latest_manual_signal = _latest_manual_signal(status_payload, audit_payload)
    if latest_manual_signal is None:
        return {
            "state": "idle",
            "label": "Awaiting operator preview",
            "detail": (
                "No recent manual testnet order preview, place, status, "
                "or cancel audit is present."
            ),
            "latest_operation": "none",
            "latest_status": "unknown",
            "latest_reason": "No manual testnet order audit recorded yet.",
        }
    return _manual_lifecycle_from_event(latest_manual_signal)


def _latest_manual_order_audit(
    status_payload: Mapping[str, object],
    audit_payload: Mapping[str, object],
) -> Mapping[str, object] | None:
    runtime_section = cast(
        "Mapping[str, object] | None", status_payload.get("manual_testnet_order_runtime")
    )
    if runtime_section is not None:
        last_audit = runtime_section.get("last_audit")
        if isinstance(last_audit, Mapping):
            return last_audit
    for entry in _audit_entries(audit_payload):
        if _string_or_default(entry.get("entry_type"), "") != "manual_testnet_order_runtime_audit":
            continue
        details = entry.get("details")
        if isinstance(details, Mapping):
            return details
    return None


def _latest_strategy_signal(
    status_payload: Mapping[str, object],
) -> Mapping[str, object] | None:
    runtime_section = cast(
        "Mapping[str, object] | None",
        status_payload.get("strategy_signal_runtime"),
    )
    if runtime_section is None:
        return None
    latest = runtime_section.get("latest_evaluation")
    return latest if isinstance(latest, Mapping) else None


def _latest_visual_signal(
    status_payload: Mapping[str, object],
    audit_payload: Mapping[str, object],
) -> dict[str, str] | None:
    candidates = _collect_visual_candidates(status_payload, audit_payload)
    if not candidates:
        return None
    latest = max(candidates, key=_visual_candidate_sort_key)
    return {
        "state": _string_or_default(latest.get("state"), "idle"),
        "room": _string_or_default(
            latest.get("room"),
            VISUAL_ROOM_BY_STATE[_string_or_default(latest.get("state"), "idle")],
        ),
        "reason": _string_or_default(
            latest.get("reason"),
            "No recent runtime signal is available yet.",
        ),
        "signal_source": _string_or_default(latest.get("signal_source"), "runtime"),
        "signal_time": _string_or_default(latest.get("signal_time"), "unknown"),
    }


def _latest_manual_signal(
    status_payload: Mapping[str, object],
    audit_payload: Mapping[str, object],
) -> Mapping[str, object] | None:
    candidates = _manual_signal_candidates(status_payload, audit_payload)
    if not candidates:
        return None
    return max(candidates, key=_event_sort_key)


def _collect_visual_candidates(
    status_payload: Mapping[str, object],
    audit_payload: Mapping[str, object],
) -> list[dict[str, str]]:
    candidates: list[dict[str, str]] = []
    strategy_signal = _latest_strategy_signal(status_payload)
    if strategy_signal is not None:
        mapped_strategy = _map_strategy_signal_to_visual(strategy_signal)
        if mapped_strategy is not None:
            candidates.append(mapped_strategy)
    for event in _manual_signal_candidates(status_payload, audit_payload):
        mapped = _map_manual_event_to_visual(event)
        if mapped is not None:
            candidates.append(mapped)
    for event in _runtime_signal_candidates(status_payload, audit_payload):
        mapped = _map_runtime_event_to_visual(event)
        if mapped is not None:
            candidates.append(mapped)
    return candidates


def _manual_signal_candidates(
    status_payload: Mapping[str, object],
    audit_payload: Mapping[str, object],
) -> list[Mapping[str, object]]:
    candidates: list[Mapping[str, object]] = []
    latest_audit = _latest_manual_order_audit(status_payload, audit_payload)
    if latest_audit is not None:
        candidates.append(latest_audit)
    for entry in _audit_entries(audit_payload):
        if _string_or_default(entry.get("entry_type"), "") != "manual_testnet_order_runtime_audit":
            continue
        details = entry.get("details")
        if not isinstance(details, Mapping):
            continue
        candidates.append(
            {
                **cast("dict[str, object]", dict(details)),
                "created_at": _string_or_default(
                    details.get("created_at") or entry.get("created_at"),
                    "unknown",
                ),
            }
        )
    return candidates


def _runtime_signal_candidates(
    status_payload: Mapping[str, object],
    audit_payload: Mapping[str, object],
) -> list[Mapping[str, object]]:
    candidates: list[Mapping[str, object]] = []
    runtime_sections = (
        ("read_only", "read_only_connectivity_runtime"),
        ("authenticated", "authenticated_read_only_runtime"),
    )
    for source, section_name in runtime_sections:
        runtime_section = cast("Mapping[str, object] | None", status_payload.get(section_name))
        if runtime_section is None:
            continue
        last_audit = runtime_section.get("last_audit")
        if isinstance(last_audit, Mapping):
            candidates.append(
                {
                    **cast("dict[str, object]", dict(last_audit)),
                    "signal_source": source,
                }
            )
    for entry in _audit_entries(audit_payload):
        entry_type = _string_or_default(entry.get("entry_type"), "")
        entry_source = _runtime_source_from_entry_type(entry_type)
        if entry_source is None:
            continue
        details = entry.get("details")
        if not isinstance(details, Mapping):
            continue
        candidates.append(
            {
                **cast("dict[str, object]", dict(details)),
                "created_at": _string_or_default(
                    details.get("created_at") or entry.get("created_at"),
                    "unknown",
                ),
                "signal_source": entry_source,
            }
        )
    return candidates


def _map_manual_event_to_visual(event: Mapping[str, object]) -> dict[str, str] | None:
    lifecycle = _manual_lifecycle_from_event(event)
    state = _string_or_default(cast("object", lifecycle.get("state")), "idle")
    if state == "idle":
        return None
    return {
        "state": state,
        "room": VISUAL_ROOM_BY_STATE[state],
        "reason": _string_or_default(
            cast("object", lifecycle.get("detail")),
            _string_or_default(
                cast("object", lifecycle.get("latest_reason")),
                "No detail available.",
            ),
        ),
        "signal_source": "manual_order",
        "signal_time": _event_time(event),
    }


def _map_runtime_event_to_visual(event: Mapping[str, object]) -> dict[str, str] | None:
    status = _string_or_default(
        event.get("status"),
        _string_or_default(event.get("action"), "unknown"),
    )
    source = _string_or_default(event.get("signal_source"), "runtime")
    if status in ERROR_VISUAL_ACTIONS:
        return {
            "state": "error",
            "room": VISUAL_ROOM_BY_STATE["error"],
            "reason": _runtime_reason(event, source),
            "signal_source": source,
            "signal_time": _event_time(event),
        }
    if status not in SUCCESS_VISUAL_ACTIONS:
        return None
    if source == "authenticated":
        return {
            "state": "analyzing",
            "room": VISUAL_ROOM_BY_STATE["analyzing"],
            "reason": _runtime_reason(event, source),
            "signal_source": source,
            "signal_time": _event_time(event),
        }
    return {
        "state": "scanning",
        "room": VISUAL_ROOM_BY_STATE["scanning"],
        "reason": _runtime_reason(event, source),
        "signal_source": source,
        "signal_time": _event_time(event),
    }


def _map_strategy_signal_to_visual(event: Mapping[str, object]) -> dict[str, str] | None:
    state = _string_or_default(event.get("state"), "unknown")
    reason = _string_or_default(event.get("summary"), "No strategy evaluation detail is available.")
    signal_time = _string_or_default(event.get("evaluated_at"), "unknown")
    if state == "preview_ready":
        return {
            "state": "preview_ready",
            "room": VISUAL_ROOM_BY_STATE["preview_ready"],
            "reason": reason,
            "signal_source": "strategy_signal",
            "signal_time": signal_time,
        }
    if state in {"blocked", "no_signal", "analyzing"}:
        return {
            "state": "analyzing",
            "room": VISUAL_ROOM_BY_STATE["analyzing"],
            "reason": reason,
            "signal_source": "strategy_signal",
            "signal_time": signal_time,
        }
    return None


def _manual_lifecycle_from_event(event: Mapping[str, object]) -> dict[str, str]:
    operation = _string_or_default(event.get("operation"), "unknown")
    status = _string_or_default(event.get("status"), "unknown")
    reason = _string_or_default(event.get("reason"), "No detail available.")

    if status in ERROR_VISUAL_ACTIONS:
        return {
            "state": "error",
            "label": "Operator action needs review",
            "detail": reason,
            "latest_operation": operation,
            "latest_status": status,
            "latest_reason": reason,
        }
    if (
        operation in {"manual_limit_buy_preview_proposal", "manual_limit_buy_preview"}
        and status == "succeeded"
    ):
        return {
            "state": "preview_ready",
            "label": "Preview ready",
            "detail": (
                "A bounded BTCUSDT BUY LIMIT preview is ready and still requires "
                "explicit operator confirmation."
            ),
            "latest_operation": operation,
            "latest_status": status,
            "latest_reason": reason,
        }
    if operation in {
        "manual_limit_buy_place_confirmation",
        "manual_limit_buy_place",
        "manual_order_status_fetch",
        "manual_open_orders_list",
    } and status == "succeeded":
        return {
            "state": "working_order",
            "label": "Working order",
            "detail": reason,
            "latest_operation": operation,
            "latest_status": status,
            "latest_reason": reason,
        }
    if operation == "manual_order_cancel" and status == "succeeded":
        return {
            "state": "canceled",
            "label": "Canceled or resolved",
            "detail": reason,
            "latest_operation": operation,
            "latest_status": status,
            "latest_reason": reason,
        }
    return {
        "state": "idle",
        "label": "Awaiting next operator action",
        "detail": reason,
        "latest_operation": operation,
        "latest_status": status,
        "latest_reason": reason,
    }


def _build_heartbeat_entries(audit_payload: Mapping[str, object]) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for entry in _audit_entries(audit_payload)[:12]:
        details = cast("Mapping[str, object]", entry.get("details") or {})
        entry_type = _string_or_default(entry.get("entry_type"), "event")
        action = _string_or_default(entry.get("action"), "observed")
        entries.append(
            {
                "id": _string_or_default(entry.get("entry_id"), "unknown"),
                "time": _string_or_default(entry.get("created_at"), "unknown"),
                "label": f"{entry_type}:{action}",
                "message": _heartbeat_message(details, action),
            }
        )
    return entries


def _build_scene_metadata(
    visual: Mapping[str, object],
    lifecycle: Mapping[str, object],
    summary: Mapping[str, object],
    order_cues: Mapping[str, object],
) -> dict[str, object]:
    state = _string_or_default(visual.get("state"), "idle")
    room = _string_or_default(visual.get("room"), VISUAL_ROOM_BY_STATE["idle"])
    lifecycle_state = _string_or_default(lifecycle.get("state"), "idle")
    paused = summary.get("paused") is True
    headline = {
        "idle": "Passive harbor watch",
        "scanning": "Read-only network sweep",
        "analyzing": "Authenticated telemetry focus",
        "preview_ready": "Preview staged for operator review",
        "working_order": "Order lane remains under watch",
        "canceled": "Resolved order trail archived",
        "error": "Latest signal needs operator review",
        "autopilot_scanning": "Autopilot scan lane active",
        "autopilot_working_order": "Autopilot position under watch",
        "autopilot_stopped": "Autopilot monitor in standby",
        "autopilot_killed": "Autopilot kill-kit stop needs review",
    }.get(state, "Passive harbor watch")
    return {
        "headline": headline,
        "subheadline": f"{room} is driven by the latest relevant sanitized runtime outcome.",
        "ambient_label": "paused" if paused else _room_subtitle(state),
        "motion_profile": _motion_profile(state),
        "intensity": _visual_intensity(state),
        "lifecycle_overlay": lifecycle_state,
        "order_attention": _string_or_default(order_cues.get("headline"), "No active order cue."),
        "stale_state_policy": (
            "Latest relevant outcome wins, while preview-ready and working-order cues "
            "remain visible "
            "so older failures do not dominate fresher telemetry."
        ),
    }


def _build_zone_cards(current_state: str) -> list[dict[str, object]]:
    zone_details = {
        "idle": "Quiet fallback when no newer runtime signal is available.",
        "scanning": "Unauthenticated connectivity proof and gate visibility.",
        "analyzing": "Authenticated read-only inspection and readiness focus.",
        "preview_ready": "Proposal preview exists and still requires explicit confirmation.",
        "working_order": "Placement, open-order, or order-status telemetry is the newest cue.",
        "canceled": "Cancel or resolved telemetry is the newest manual-order outcome.",
        "error": "A newer blocked or failed signal now has precedence.",
        "autopilot_scanning": "Autopilot is engaged and scanning for a new signal.",
        "autopilot_working_order": "Autopilot is engaged and watching an open position.",
        "autopilot_stopped": "Autopilot is engaged but currently stopped.",
        "autopilot_killed": "Autopilot stopped itself through a kill-kit stop reason.",
    }
    items: list[dict[str, object]] = []
    for key, room in VISUAL_ROOM_BY_STATE.items():
        items.append(
            {
                "key": key,
                "room": room,
                "title": _room_subtitle(key),
                "detail": zone_details[key],
                "active": key == current_state,
                "intensity": _visual_intensity(key),
            }
        )
    return items


def _build_gate_progress(summary: Mapping[str, object]) -> list[dict[str, object]]:
    gate_defs = (
        (
            "Read-only gate",
            summary.get("read_only_connectivity_gate_ready") is True,
            "Connectivity inspection gate",
        ),
        (
            "Authenticated gate",
            summary.get("authenticated_read_only_gate_ready") is True,
            "Authenticated read-only design gate",
        ),
        (
            "Auth preflight",
            summary.get("authenticated_runtime_preflight_ready") is True,
            "Final authenticated runtime preflight",
        ),
        (
            "Pre-testnet",
            summary.get("pre_testnet_ready") is True,
            "Pre-testnet package readiness",
        ),
        (
            "Runtime testnet",
            summary.get("runtime_testnet_ready") is True,
            "Separate runtime readiness gate",
        ),
    )
    return [
        {
            "label": label,
            "ready": ready,
            "percent": 100 if ready else 28,
            "detail": detail,
        }
        for label, ready, detail in gate_defs
    ]


def _build_ticker_items(
    *,
    summary: Mapping[str, object],
    visual: Mapping[str, object],
    lifecycle: Mapping[str, object],
    heartbeat_entries: list[dict[str, str]],
) -> list[dict[str, str]]:
    visual_state = _string_or_default(visual.get("state"), "idle")
    return [
        {
            "label": "mode",
            "value": _string_or_default(summary.get("mode"), "unknown"),
            "tone": "neutral",
        },
        {
            "label": "visual",
            "value": visual_state,
            "tone": visual_state,
        },
        {
            "label": "manual",
            "value": _string_or_default(lifecycle.get("state"), "idle"),
            "tone": _string_or_default(lifecycle.get("state"), "idle"),
        },
        {
            "label": "paused",
            "value": "yes" if summary.get("paused") is True else "no",
            "tone": "warn" if summary.get("paused") is True else "good",
        },
        {
            "label": "audits",
            "value": str(len(heartbeat_entries)),
            "tone": "info",
        },
    ]


def _build_event_cards(
    *,
    heartbeat_entries: list[dict[str, str]],
    visual: Mapping[str, object],
    lifecycle: Mapping[str, object],
) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for entry in heartbeat_entries[:4]:
        tone = "neutral"
        if "error" in entry["label"] or "failure" in entry["message"].lower():
            tone = "bad"
        elif "succeeded" in entry["label"]:
            tone = "good"
        items.append(
            {
                "id": entry["id"],
                "title": entry["label"],
                "message": entry["message"],
                "time": entry["time"],
                "tone": tone,
            }
        )
    if items:
        return items
    return [
        {
            "id": "empty-visualizer",
            "title": _string_or_default(visual.get("state"), "idle"),
            "message": _string_or_default(
                lifecycle.get("detail"),
                "No recent heartbeat event exists yet.",
            ),
            "time": "unknown",
            "tone": "neutral",
        }
    ]


def _build_order_cues(lifecycle: Mapping[str, object]) -> dict[str, object]:
    state = _string_or_default(lifecycle.get("state"), "idle")
    operation = _string_or_default(lifecycle.get("latest_operation"), "none")
    status = _string_or_default(lifecycle.get("latest_status"), "unknown")
    detail = _string_or_default(lifecycle.get("detail"), "No order cue available.")
    headline = {
        "preview_ready": "Proposal preview is waiting for explicit confirmation",
        "working_order": "Latest telemetry still points at an active order lane",
        "canceled": "Latest lifecycle outcome shows a resolved order path",
        "error": "Latest manual-order outcome needs review",
        "idle": "No recent manual-order cue is active",
    }.get(state, "No recent manual-order cue is active")
    return {
        "state": state,
        "headline": headline,
        "detail": detail,
        "latest_operation": operation,
        "latest_status": status,
        "proposal_preview_active": state == "preview_ready",
        "working_order_active": state == "working_order",
        "open_order_signal_active": operation in {
            "manual_limit_buy_place_confirmation",
            "manual_limit_buy_place",
            "manual_order_status_fetch",
            "manual_open_orders_list",
        }
        and status == "succeeded",
        "operator_attention": state in {"preview_ready", "working_order", "error"},
    }


def _room_subtitle(state: str) -> str:
    subtitles = {
        "idle": "Quiet harbor skyline",
        "scanning": "Relay towers awake",
        "analyzing": "Signal lab in focus",
        "preview_ready": "Blueprint lights armed",
        "working_order": "Bridge lanes active",
        "canceled": "Resolve lane cooling down",
        "error": "Beacon warning district",
        "autopilot_scanning": "Autopilot relay towers awake",
        "autopilot_working_order": "Autopilot bridge lanes active",
        "autopilot_stopped": "Autopilot harbor in standby",
        "autopilot_killed": "Autopilot beacon warning district",
    }
    return subtitles.get(state, subtitles["idle"])


def _motion_profile(state: str) -> str:
    profiles = {
        "idle": "low drift",
        "scanning": "sweeping scan lines",
        "analyzing": "focused pulse",
        "preview_ready": "charged blueprint shimmer",
        "working_order": "fast bridge traffic",
        "canceled": "cooldown fade",
        "error": "alert strobe",
        "autopilot_scanning": "autopilot sweep lines",
        "autopilot_working_order": "autopilot bridge traffic",
        "autopilot_stopped": "autopilot standby drift",
        "autopilot_killed": "autopilot alert strobe",
    }
    return profiles.get(state, profiles["idle"])


def _visual_intensity(state: str) -> str:
    intensities = {
        "idle": "low",
        "scanning": "medium",
        "analyzing": "medium",
        "preview_ready": "high",
        "working_order": "high",
        "canceled": "medium",
        "error": "critical",
        "autopilot_scanning": "medium",
        "autopilot_working_order": "high",
        "autopilot_stopped": "low",
        "autopilot_killed": "critical",
    }
    return intensities.get(state, "low")


def _heartbeat_message(details: Mapping[str, object], action: str) -> str:
    reason = details.get("reason")
    if isinstance(reason, str) and reason:
        return reason
    operation = details.get("operation")
    if isinstance(operation, str) and operation:
        status = _string_or_default(details.get("status"), action)
        return f"{operation} {status}"
    workflow_type = details.get("workflow_type")
    if isinstance(workflow_type, str) and workflow_type:
        return f"{workflow_type} {action}"
    scope = details.get("scope")
    if isinstance(scope, str) and scope:
        return f"{scope} {action}"
    return action


def _autopilot_visual_signal(
    status_payload: Mapping[str, object],
) -> dict[str, str] | None:
    autopilot = _mapping_at(status_payload, "autopilot")
    if autopilot is None:
        return None
    status = _string_or_default(autopilot.get("status"), "unknown")
    if status == "running":
        if _mapping_at(autopilot, "open_position") is not None:
            return {
                "state": "autopilot_working_order",
                "room": VISUAL_ROOM_BY_STATE["autopilot_working_order"],
                "reason": (
                    "Autopilot is engaged, running, and watching an open position."
                ),
                "signal_source": "autopilot",
                "signal_time": "unknown",
            }
        return {
            "state": "autopilot_scanning",
            "room": VISUAL_ROOM_BY_STATE["autopilot_scanning"],
            "reason": "Autopilot is engaged and running with no open position.",
            "signal_source": "autopilot",
            "signal_time": "unknown",
        }
    stop_reason = _string_or_default(autopilot.get("stop_reason"), "")
    if stop_reason in AUTOPILOT_KILL_STOP_REASONS:
        return {
            "state": "autopilot_killed",
            "room": VISUAL_ROOM_BY_STATE["autopilot_killed"],
            "reason": (
                f"Autopilot stopped itself after a kill-kit stop reason "
                f"({stop_reason})."
            ),
            "signal_source": "autopilot",
            "signal_time": "unknown",
        }
    return {
        "state": "autopilot_stopped",
        "room": VISUAL_ROOM_BY_STATE["autopilot_stopped"],
        "reason": "Autopilot is engaged but currently stopped.",
        "signal_source": "autopilot",
        "signal_time": "unknown",
    }


def _has_authenticated_ready_gate(status_payload: Mapping[str, object]) -> bool:
    return any(
        (
            _bool_at(status_payload, "authenticated_read_only_gate", "ready"),
            _bool_at(status_payload, "authenticated_transport_runtime_gate", "design_ready"),
            _bool_at(status_payload, "authenticated_runtime_preflight", "ready"),
        )
    )


def _latest_runtime_status(runtime_section: Mapping[str, object] | None) -> str:
    if runtime_section is None:
        return "unknown"
    last_audit = runtime_section.get("last_audit")
    if isinstance(last_audit, Mapping):
        return _string_or_default(last_audit.get("status"), "unknown")
    return "unknown"


def _runtime_source_from_entry_type(entry_type: str) -> str | None:
    if entry_type == "read_only_connectivity_audit":
        return "read_only"
    if entry_type == "authenticated_read_only_runtime_audit":
        return "authenticated"
    return None


def _runtime_reason(event: Mapping[str, object], source: str) -> str:
    explicit_reason = event.get("reason")
    if isinstance(explicit_reason, str) and explicit_reason:
        return explicit_reason
    operation = _string_or_default(event.get("operation"), "inspection")
    status = _string_or_default(
        event.get("status"),
        _string_or_default(event.get("action"), "unknown"),
    )
    if source == "authenticated":
        return f"Authenticated read-only runtime reported {operation} {status}."
    return f"Read-only connectivity runtime reported {operation} {status}."


def _event_time(event: Mapping[str, object]) -> str:
    return _string_or_default(event.get("created_at"), "unknown")


def _event_sort_key(event: Mapping[str, object]) -> tuple[datetime, int, str]:
    return (_parse_event_time(_event_time(event)), _event_priority(event), _event_time(event))


def _visual_candidate_sort_key(candidate: Mapping[str, object]) -> tuple[datetime, int, str]:
    return (
        _parse_event_time(_string_or_default(candidate.get("signal_time"), "unknown")),
        _visual_state_priority(_string_or_default(candidate.get("state"), "idle")),
        _string_or_default(candidate.get("signal_time"), "unknown"),
    )


def _event_priority(event: Mapping[str, object]) -> int:
    operation = _string_or_default(event.get("operation"), "")
    signal_source = _string_or_default(event.get("signal_source"), "")
    if operation == "manual_order_cancel":
        return 7
    if operation in {
        "manual_limit_buy_place_confirmation",
        "manual_limit_buy_place",
        "manual_order_status_fetch",
        "manual_open_orders_list",
    }:
        return 6
    if operation in {"manual_limit_buy_preview_proposal", "manual_limit_buy_preview"}:
        return 5
    if signal_source == "authenticated":
        return 4
    if signal_source == "read_only":
        return 3
    return 1


def _visual_state_priority(state: str) -> int:
    priorities = {
        "error": 7,
        "working_order": 6,
        "preview_ready": 5,
        "canceled": 4,
        "analyzing": 3,
        "scanning": 2,
        "idle": 1,
        "autopilot_killed": 7,
        "autopilot_working_order": 6,
        "autopilot_scanning": 2,
        "autopilot_stopped": 1,
    }
    return priorities.get(state, 0)


def _parse_event_time(value: str) -> datetime:
    if not value or value == "unknown":
        return datetime.min.replace(tzinfo=UTC)
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)


def _audit_entries(audit_payload: Mapping[str, object]) -> list[Mapping[str, object]]:
    raw_entries = audit_payload.get("entries")
    if not isinstance(raw_entries, list):
        return []
    return [item for item in raw_entries if isinstance(item, Mapping)]


def _bool_at(payload: Mapping[str, object], *path: str) -> bool:
    value: object = payload
    for key in path:
        if not isinstance(value, Mapping):
            return False
        value = value.get(key)
    return value is True


def _int_at(payload: Mapping[str, object], *path: str) -> int:
    value: object = payload
    for key in path:
        if not isinstance(value, Mapping):
            return 0
        value = value.get(key)
    return value if isinstance(value, int) else 0


def _string_or_default(value: object, default: str) -> str:
    return value if isinstance(value, str) and value else default


def _mapping_at(payload: Mapping[str, object], *path: str) -> Mapping[str, object] | None:
    value: object = payload
    for key in path:
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value if isinstance(value, Mapping) else None


def _trading_mode_warning(
    trading_mode: Mapping[str, object] | None,
    audit_payload: Mapping[str, object],
) -> str:
    if trading_mode is None:
        return ""
    if _string_or_default(trading_mode.get("context_timeframe"), "") != "1d":
        return ""
    entries = audit_payload.get("entries")
    if not isinstance(entries, list):
        return ""
    for entry in reversed(entries):
        if not isinstance(entry, Mapping):
            continue
        if _string_or_default(entry.get("entry_type"), "") != "snapshot_builder_audit":
            continue
        details = entry.get("details")
        if not isinstance(details, Mapping):
            continue
        shortfall = details.get("field_shortfall_engines")
        if not isinstance(shortfall, list) or not shortfall:
            return ""
        engines = ", ".join(str(engine) for engine in shortfall)
        return (
            "1d context shortfall: field indicator engines "
            f"({engines}) fell back to safe defaults on the latest snapshot build."
        )
    return ""
