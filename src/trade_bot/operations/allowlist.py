from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4


class AllowlistStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


@dataclass(frozen=True)
class AllowlistEntry:
    """A trusted (strategy, symbol) pair for manual testnet order execution.

    An ACTIVE entry lets subsequent orders for the pair auto-execute without
    preview/confirmation (TEX-07). Revocation flips the pair back to the
    preview + explicit-confirmation path (TEX-08).
    """

    entry_id: str
    strategy: str
    symbol: str
    status: AllowlistStatus
    operator_label: str
    reason: str
    created_at: datetime
    updated_at: datetime
    revoked_at: datetime | None = None
    revocation_reason: str | None = None


class LocalManualTestnetOrderAllowlistRepository:
    """Persisted trusted-pair repository at data/manual_testnet_order_allowlist.json.

    Mirrors the approvals repository shape (create/revoke/list, JSON persist)
    and adds the audit-store resilience patterns: atomic writes via temp file +
    replace, quarantine of unreadable stores, and a mutation audit sink so every
    approve/revoke is recorded with its operator_label (D5, TEX-07/TEX-08).
    """

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        audit_sink: (
            Callable[[str, AllowlistEntry, str], None] | None
        ) = None,
    ) -> None:
        self.path = Path(path) if path is not None else None
        self.audit_sink = audit_sink
        self._entries: list[AllowlistEntry] = []
        self._degraded = False
        self._recovery_required = False
        self._recovery_kind: str | None = None
        self._recovery_reason: str | None = None
        self._quarantine_path: str | None = None
        if self.path is not None and self.path.exists():
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
                self._entries = [allowlist_entry_from_dict(item) for item in payload]
            except (OSError, ValueError, TypeError, KeyError) as exc:
                self._quarantine_unreadable_store(exc)

    def approve(
        self,
        *,
        strategy: str,
        symbol: str,
        operator_label: str,
        reason: str,
    ) -> AllowlistEntry:
        original_entries = list(self._entries)
        matching_active_indexes = [
            index
            for index, entry in enumerate(self._entries)
            if entry.strategy == strategy
            and entry.symbol == symbol
            and entry.status is AllowlistStatus.ACTIVE
        ]
        if matching_active_indexes:
            canonical_index = matching_active_indexes[0]
            entry = self._entries[canonical_index]
            if len(matching_active_indexes) > 1:
                duplicate_indexes = set(matching_active_indexes[1:])
                self._entries = [
                    existing
                    for index, existing in enumerate(self._entries)
                    if index not in duplicate_indexes
                ]
                try:
                    self._persist()
                except Exception:
                    self._entries = original_entries
                    raise
            self._emit_audit("approve", entry, operator_label)
            return entry
        now = datetime.now(UTC)
        entry = AllowlistEntry(
            entry_id=str(uuid4()),
            strategy=strategy,
            symbol=symbol,
            status=AllowlistStatus.ACTIVE,
            operator_label=operator_label,
            reason=reason,
            created_at=now,
            updated_at=now,
        )
        self._entries = [entry, *self._entries]
        try:
            self._persist()
        except Exception:
            self._entries = original_entries
            raise
        self._emit_audit("approve", entry, operator_label)
        return entry

    def revoke(
        self,
        *,
        strategy: str,
        symbol: str,
        operator_label: str,
        reason: str,
    ) -> AllowlistEntry:
        original_entries = list(self._entries)
        now = datetime.now(UTC)
        revoked_entry: AllowlistEntry | None = None
        saw_matching_pair = False
        updated_entries: list[AllowlistEntry] = []
        for entry in self._entries:
            if entry.strategy != strategy or entry.symbol != symbol:
                updated_entries.append(entry)
                continue
            saw_matching_pair = True
            if entry.status is AllowlistStatus.ACTIVE:
                revoked_entry = replace(
                    entry,
                    status=AllowlistStatus.REVOKED,
                    updated_at=now,
                    revoked_at=now,
                    revocation_reason=reason,
                )
                updated_entries.append(revoked_entry)
                continue
            revoked_entry = entry
            updated_entries.append(entry)
        if revoked_entry is not None and any(
            entry.status is AllowlistStatus.ACTIVE
            for entry in original_entries
            if entry.strategy == strategy and entry.symbol == symbol
        ):
            self._entries = updated_entries
            try:
                self._persist()
            except Exception:
                self._entries = original_entries
                raise
            self._emit_audit("revoke", revoked_entry, operator_label)
            return revoked_entry
        if revoked_entry is not None and saw_matching_pair:
            return revoked_entry
        msg = "allowlist entry not found"
        raise ValueError(msg)

    def has_active(self, strategy: str, symbol: str) -> bool:
        return any(
            entry.strategy == strategy
            and entry.symbol == symbol
            and entry.status is AllowlistStatus.ACTIVE
            for entry in self._entries
        )

    def list_entries(self) -> tuple[AllowlistEntry, ...]:
        return tuple(self._entries)

    def storage_status(self) -> dict[str, object] | None:
        if self.path is None:
            return None
        return {
            "storage_path_configured": True,
            "storage_path": str(self.path),
            "degraded": self._degraded,
            "reason": (
                "allowlist store load failed: "
                "store unreadable, quarantined for operator review"
                if self._recovery_required and self._recovery_kind == "corrupt_store"
                else None
            ),
            "recovery_required": self._recovery_required,
            "recovery_kind": self._recovery_kind,
            "recovery_reason": self._recovery_reason,
            "quarantine_path": self._quarantine_path,
            "fallback_sink_path": None,
            "record_count": len(self._entries),
        }

    def _persist(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [allowlist_entry_to_dict(entry) for entry in self._entries]
        encoded = json.dumps(payload, indent=2, sort_keys=True) + "\n"
        temporary_path = self.path.with_name(f"{self.path.name}.tmp")
        temporary_path.write_text(encoded, encoding="utf-8")
        os.replace(temporary_path, self.path)

    def _emit_audit(
        self, operation: str, entry: AllowlistEntry, operator_label: str
    ) -> None:
        if self.audit_sink is not None:
            self.audit_sink(operation, entry, operator_label)

    def _quarantine_unreadable_store(
        self, exc: OSError | ValueError | TypeError | KeyError
    ) -> None:
        if self.path is None:
            return
        quarantine_path = self.path.with_name(
            f"{self.path.name}.corrupt-{datetime.now(UTC).timestamp():.0f}"
        )
        try:
            self.path.replace(quarantine_path)
        except OSError:
            quarantine_path = self.path
        self._degraded = True
        self._recovery_required = True
        self._recovery_kind = "corrupt_store"
        self._recovery_reason = (
            "allowlist store unreadable; operator review required before "
            f"manual_testnet_order_allowlist.json is rebuilt: {exc}"
        )
        self._quarantine_path = str(quarantine_path)


def allowlist_entry_to_dict(entry: AllowlistEntry) -> dict[str, Any]:
    return {
        "entry_id": entry.entry_id,
        "strategy": entry.strategy,
        "symbol": entry.symbol,
        "status": entry.status.value,
        "operator_label": entry.operator_label,
        "reason": entry.reason,
        "created_at": entry.created_at.isoformat(),
        "updated_at": entry.updated_at.isoformat(),
        "revoked_at": entry.revoked_at.isoformat() if entry.revoked_at else None,
        "revocation_reason": entry.revocation_reason,
    }


def allowlist_entry_from_dict(payload: dict[str, Any]) -> AllowlistEntry:
    revoked_at = payload.get("revoked_at")
    return AllowlistEntry(
        entry_id=str(payload["entry_id"]),
        strategy=str(payload["strategy"]),
        symbol=str(payload["symbol"]),
        status=AllowlistStatus(str(payload["status"])),
        operator_label=str(payload["operator_label"]),
        reason=str(payload["reason"]),
        created_at=datetime.fromisoformat(str(payload["created_at"])),
        updated_at=datetime.fromisoformat(str(payload["updated_at"])),
        revoked_at=datetime.fromisoformat(str(revoked_at)) if revoked_at else None,
        revocation_reason=(
            str(payload["revocation_reason"]) if payload.get("revocation_reason") else None
        ),
    )
