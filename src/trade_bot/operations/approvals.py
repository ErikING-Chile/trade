from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4


class ApprovalStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


@dataclass(frozen=True)
class OperatorApproval:
    approval_id: str
    approval_type: str
    scope: str
    reason: str
    operator_label: str
    status: ApprovalStatus
    created_at: datetime
    updated_at: datetime
    revoked_at: datetime | None = None
    revocation_reason: str | None = None


class LocalApprovalRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._approvals: list[OperatorApproval] = []
        if self.path is not None and self.path.exists():
            payload = json.loads(self.path.read_text())
            self._approvals = [approval_from_dict(item) for item in payload]

    def create_approval(
        self,
        *,
        approval_type: str,
        scope: str,
        reason: str,
        operator_label: str,
    ) -> OperatorApproval:
        now = datetime.now(UTC)
        approval = OperatorApproval(
            approval_id=str(uuid4()),
            approval_type=approval_type,
            scope=scope,
            reason=reason,
            operator_label=operator_label,
            status=ApprovalStatus.ACTIVE,
            created_at=now,
            updated_at=now,
        )
        self._approvals.append(approval)
        self._persist()
        return approval

    def revoke_approval(self, approval_id: str, *, reason: str) -> OperatorApproval:
        now = datetime.now(UTC)
        for index, approval in enumerate(self._approvals):
            if approval.approval_id == approval_id:
                if approval.status is ApprovalStatus.REVOKED:
                    return approval
                updated = replace(
                    approval,
                    status=ApprovalStatus.REVOKED,
                    updated_at=now,
                    revoked_at=now,
                    revocation_reason=reason,
                )
                self._approvals[index] = updated
                self._persist()
                return updated
        msg = "approval record not found"
        raise ValueError(msg)

    def list_approvals(self) -> tuple[OperatorApproval, ...]:
        return tuple(self._approvals)

    def active_scopes(self, approval_type: str) -> frozenset[str]:
        return frozenset(
            approval.scope
            for approval in self._approvals
            if approval.approval_type == approval_type and approval.status is ApprovalStatus.ACTIVE
        )

    def _persist(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [approval_to_dict(approval) for approval in self._approvals]
        self.path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def approval_to_dict(approval: OperatorApproval) -> dict[str, Any]:
    return {
        "approval_id": approval.approval_id,
        "approval_type": approval.approval_type,
        "scope": approval.scope,
        "reason": approval.reason,
        "operator_label": approval.operator_label,
        "status": approval.status.value,
        "created_at": approval.created_at.isoformat(),
        "updated_at": approval.updated_at.isoformat(),
        "revoked_at": approval.revoked_at.isoformat() if approval.revoked_at else None,
        "revocation_reason": approval.revocation_reason,
    }


def approval_from_dict(payload: dict[str, Any]) -> OperatorApproval:
    revoked_at = payload.get("revoked_at")
    return OperatorApproval(
        approval_id=str(payload["approval_id"]),
        approval_type=str(payload["approval_type"]),
        scope=str(payload["scope"]),
        reason=str(payload["reason"]),
        operator_label=str(payload["operator_label"]),
        status=ApprovalStatus(str(payload["status"])),
        created_at=datetime.fromisoformat(str(payload["created_at"])),
        updated_at=datetime.fromisoformat(str(payload["updated_at"])),
        revoked_at=datetime.fromisoformat(str(revoked_at)) if revoked_at else None,
        revocation_reason=(
            str(payload["revocation_reason"]) if payload.get("revocation_reason") else None
        ),
    )
