from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4


class ArtifactReviewStatus(StrEnum):
    PENDING = "pending"
    REVIEWED = "reviewed"


class ArtifactReviewDecision(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(frozen=True)
class ArtifactReview:
    review_id: str
    artifact_digest: str
    status: ArtifactReviewStatus
    decision: ArtifactReviewDecision | None
    reason: str
    operator_label: str
    reviewer_label: str | None
    created_at: datetime
    reviewed_at: datetime | None = None


class LocalArtifactReviewRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._reviews: list[ArtifactReview] = []
        if self.path is not None and self.path.exists():
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            self._reviews = [artifact_review_from_dict(item) for item in payload]

    def create_review(
        self,
        *,
        artifact_digest: str,
        reason: str,
        operator_label: str,
    ) -> ArtifactReview:
        digest = _validate_artifact_digest(artifact_digest)
        now = datetime.now(UTC)
        review = ArtifactReview(
            review_id=str(uuid4()),
            artifact_digest=digest,
            status=ArtifactReviewStatus.PENDING,
            decision=None,
            reason=reason,
            operator_label=operator_label,
            reviewer_label=None,
            created_at=now,
            reviewed_at=None,
        )
        self._reviews.append(review)
        self._persist()
        return review

    def record_decision(
        self,
        review_id: str,
        *,
        decision: ArtifactReviewDecision,
        reason: str,
        reviewer_label: str,
    ) -> ArtifactReview:
        now = datetime.now(UTC)
        for index, review in enumerate(self._reviews):
            if review.review_id == review_id:
                updated = replace(
                    review,
                    status=ArtifactReviewStatus.REVIEWED,
                    decision=decision,
                    reason=reason,
                    reviewer_label=reviewer_label,
                    reviewed_at=now,
                )
                self._reviews[index] = updated
                self._persist()
                return updated
        msg = "artifact review not found"
        raise ValueError(msg)

    def list_reviews(self) -> tuple[ArtifactReview, ...]:
        return tuple(self._reviews)

    def get_review(self, review_id: str) -> ArtifactReview | None:
        for review in self._reviews:
            if review.review_id == review_id:
                return review
        return None

    def approved_digests(self) -> frozenset[str]:
        return frozenset(
            review.artifact_digest
            for review in self._reviews
            if review.status is ArtifactReviewStatus.REVIEWED
            and review.decision is ArtifactReviewDecision.APPROVED
        )

    def _persist(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [artifact_review_to_dict(review) for review in self._reviews]
        self.path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def artifact_review_to_dict(review: ArtifactReview) -> dict[str, Any]:
    return {
        "review_id": review.review_id,
        "artifact_digest": review.artifact_digest,
        "status": review.status.value,
        "decision": review.decision.value if review.decision else None,
        "reason": review.reason,
        "operator_label": review.operator_label,
        "reviewer_label": review.reviewer_label,
        "created_at": review.created_at.isoformat(),
        "reviewed_at": review.reviewed_at.isoformat() if review.reviewed_at else None,
    }


def artifact_review_from_dict(payload: dict[str, Any]) -> ArtifactReview:
    decision = payload.get("decision")
    reviewed_at = payload.get("reviewed_at")
    return ArtifactReview(
        review_id=str(payload["review_id"]),
        artifact_digest=_validate_artifact_digest(str(payload["artifact_digest"])),
        status=ArtifactReviewStatus(str(payload["status"])),
        decision=ArtifactReviewDecision(str(decision)) if decision else None,
        reason=str(payload["reason"]),
        operator_label=str(payload["operator_label"]),
        reviewer_label=str(payload["reviewer_label"]) if payload.get("reviewer_label") else None,
        created_at=datetime.fromisoformat(str(payload["created_at"])),
        reviewed_at=datetime.fromisoformat(str(reviewed_at)) if reviewed_at else None,
    )


def _validate_artifact_digest(value: str) -> str:
    digest = value.strip().lower()
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        msg = "artifact_digest must be a SHA-256 hex digest"
        raise ValueError(msg)
    return digest
