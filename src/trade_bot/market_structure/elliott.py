from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ElliottWaveResult:
    enabled: bool
    message: str
    waves: tuple[float, ...]
    decision_authority: bool = False


def analyze_elliott_wave(prices: list[float], *, enabled: bool = False) -> ElliottWaveResult:
    """Return disabled-by-default informational scaffolding only."""
    if not enabled:
        return ElliottWaveResult(
            enabled=False,
            message="Elliott wave analysis is experimental and disabled by default.",
            waves=(),
        )
    return ElliottWaveResult(
        enabled=True,
        message="Experimental informational scaffold only; not a trading signal.",
        waves=tuple(prices[-5:]),
    )
