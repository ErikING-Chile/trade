from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from trade_bot.market_structure.pivots import Pivot

LevelKind = Literal["support", "resistance"]


@dataclass(frozen=True)
class SupportResistanceLevel:
    kind: LevelKind
    price: float
    source_index: int
    confirmed_index: int
    touches: int


def levels_from_pivots(
    pivots: list[Pivot], *, merge_tolerance: float = 0.0
) -> list[SupportResistanceLevel]:
    if merge_tolerance < 0:
        msg = "merge_tolerance must be greater than or equal to zero"
        raise ValueError(msg)

    levels: list[SupportResistanceLevel] = []
    for pivot in pivots:
        kind: LevelKind = "resistance" if pivot.kind == "high" else "support"
        match_index = next(
            (
                index
                for index, level in enumerate(levels)
                if level.kind == kind and abs(level.price - pivot.price) <= merge_tolerance
            ),
            None,
        )
        if match_index is None:
            levels.append(
                SupportResistanceLevel(kind, pivot.price, pivot.index, pivot.confirmed_index, 1)
            )
            continue

        level = levels[match_index]
        touches = level.touches + 1
        levels[match_index] = SupportResistanceLevel(
            kind=level.kind,
            price=((level.price * level.touches) + pivot.price) / touches,
            source_index=level.source_index,
            confirmed_index=pivot.confirmed_index,
            touches=touches,
        )

    return levels
