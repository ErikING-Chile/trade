from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from trade_bot.market_structure.pivots import Pivot, available_pivots

PivotLabel = Literal["HH", "HL", "LH", "LL", "initial_high", "initial_low"]
StructureTrend = Literal["bullish", "bearish", "lateral", "unknown"]


@dataclass(frozen=True)
class DowPoint:
    pivot: Pivot
    label: PivotLabel


@dataclass(frozen=True)
class DowStructure:
    points: tuple[DowPoint, ...]
    trend: StructureTrend
    change_of_character: bool
    break_of_structure: bool


def classify_pivots(pivots: list[Pivot]) -> list[DowPoint]:
    points: list[DowPoint] = []
    previous_high: Pivot | None = None
    previous_low: Pivot | None = None

    for pivot in pivots:
        if pivot.kind == "high":
            if previous_high is None:
                label: PivotLabel = "initial_high"
            else:
                label = "HH" if pivot.price > previous_high.price else "LH"
            previous_high = pivot
        else:
            if previous_low is None:
                label = "initial_low"
            else:
                label = "HL" if pivot.price > previous_low.price else "LL"
            previous_low = pivot
        points.append(DowPoint(pivot, label))

    return points


def _trend_from_points(points: list[DowPoint]) -> StructureTrend:
    last_high = next((point for point in reversed(points) if point.pivot.kind == "high"), None)
    last_low = next((point for point in reversed(points) if point.pivot.kind == "low"), None)

    if last_high is None or last_low is None:
        return "unknown"
    if last_high.label == "HH" and last_low.label == "HL":
        return "bullish"
    if last_high.label == "LH" and last_low.label == "LL":
        return "bearish"
    if last_high.label.startswith("initial") or last_low.label.startswith("initial"):
        return "unknown"
    return "lateral"


def _previous_trend(points: list[DowPoint]) -> StructureTrend:
    if len(points) < 2:
        return "unknown"
    return _trend_from_points(points[:-1])


def analyze_dow_structure(pivots: list[Pivot], *, current_index: int) -> DowStructure:
    """Analyze Dow structure using only pivots confirmed by current_index."""
    if current_index < 0:
        msg = "current_index must be greater than or equal to zero"
        raise ValueError(msg)

    points = classify_pivots(available_pivots(pivots, current_index))
    trend = _trend_from_points(points)
    previous_trend = _previous_trend(points)
    latest = points[-1] if points else None

    change_of_character = bool(
        latest is not None
        and ((previous_trend == "bullish" and latest.label == "LL")
        or (previous_trend == "bearish" and latest.label == "HH"))
    )
    break_of_structure = bool(
        latest is not None
        and ((trend == "bullish" and latest.label == "HH")
        or (trend == "bearish" and latest.label == "LL"))
    )

    return DowStructure(tuple(points), trend, change_of_character, break_of_structure)
