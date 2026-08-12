"""Tests for the SDD market-autopilot snapshot builder (T6-T9)."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from conftest import FAKE_KLINES_BASE_OPEN_MS

from trade_bot.core.config import SnapshotBuilderSettings
from trade_bot.core.timeframes import TRADING_TIMEFRAME_MODES
from trade_bot.indicators.moving_averages import ema
from trade_bot.operations.market_data_runtime import ClosedKline
from trade_bot.operations.snapshot_builder import (
    LocalSnapshotBuilderAuditRepository,
    SnapshotBuilderAttemptStatus,
    SnapshotBuilderRuntimeError,
    build_snapshot,
    snapshot_builder_audit_record_from_dict,
)
from trade_bot.strategy.models import (
    MultiTimeframeSnapshot,
    StructureClassification,
    TimeframeSnapshot,
    TrendClassification,
)

FOUR_HOUR_INTERVAL_SECONDS = 14400
ONE_HOUR_INTERVAL_SECONDS = 3600
WARMUP = 250

WYCKOFF_CLASSIFICATIONS = {
    "possible_accumulation",
    "possible_distribution",
    "possible_spring",
    "possible_upthrust",
    "neutral",
}


def _klines(
    *,
    count: int,
    interval_seconds: int = FOUR_HOUR_INTERVAL_SECONDS,
    base_open_ms: int = FAKE_KLINES_BASE_OPEN_MS,
    forming: bool = False,
) -> list[ClosedKline]:
    """Return deterministic closed candles (sine-with-drift) oldest->newest.

    The sine amplitude and drift are chosen so pivot fractals confirm and the
    Dow trend is bullish, giving every TimeframeSnapshot field a real value.
    """
    klines: list[ClosedKline] = []
    for index in range(count):
        open_ms = base_open_ms + (index * interval_seconds * 1000)
        close_ms = open_ms + (interval_seconds * 1000) - 1
        phase = 2 * math.pi * index / 20
        price = 100000.0 * (1.0004**index) * (1.0 + 0.02 * math.sin(phase))
        opened_at = datetime.fromtimestamp(open_ms / 1000, tz=UTC)
        close_time = datetime.fromtimestamp(close_ms / 1000, tz=UTC)
        if forming and index == count - 1:
            close_time = datetime.fromtimestamp((close_ms + interval_seconds * 1000) / 1000, tz=UTC)
        klines.append(
            ClosedKline(
                opened_at=opened_at,
                close_time=close_time,
                open=Decimal(str(round(price * 0.9995, 8))),
                high=Decimal(str(round(price * 1.001, 8))),
                low=Decimal(str(round(price * 0.999, 8))),
                close=Decimal(str(round(price * 1.0002, 8))),
                volume=Decimal("12.50000000"),
            )
        )
    return klines


def _settings() -> SnapshotBuilderSettings:
    return SnapshotBuilderSettings()


def _closes(klines: list[ClosedKline]) -> list[float]:
    return [float(kline.close) for kline in klines]


def test_build_snapshot_populates_every_field(tmp_path: Path) -> None:
    """SB-1 Happy: 300 closed 4h + 1h candles produce a full snapshot pair."""
    audits = LocalSnapshotBuilderAuditRepository(tmp_path / "snapshot_builder_audit.jsonl")
    klines_4h = _klines(count=300, interval_seconds=FOUR_HOUR_INTERVAL_SECONDS)
    klines_1h = _klines(
        count=300, interval_seconds=ONE_HOUR_INTERVAL_SECONDS, base_open_ms=0
    )
    now = max(klines_4h[-1].close_time, klines_1h[-1].close_time)

    snapshot = build_snapshot(
        _settings(),
        klines_4h,
        klines_1h,
        audits=audits,
        now=now,
        warmup_closed_candles=WARMUP,
    )

    assert isinstance(snapshot, MultiTimeframeSnapshot)
    four_hour: TimeframeSnapshot = snapshot.four_hour
    one_hour: TimeframeSnapshot = snapshot.one_hour

    for timeframe, timeframe_snapshot, klines in (
        ("4h", four_hour, klines_4h),
        ("1h", one_hour, klines_1h),
    ):
        assert timeframe_snapshot.timeframe == timeframe
        assert timeframe_snapshot.closed is True
        assert timeframe_snapshot.current_index == 299
        assert timeframe_snapshot.close == klines[-1].close
        assert timeframe_snapshot.high == klines[-1].high
        assert timeframe_snapshot.low == klines[-1].low
        assert isinstance(timeframe_snapshot.ema_fast, Decimal)
        assert isinstance(timeframe_snapshot.ema_mid, Decimal)
        assert isinstance(timeframe_snapshot.ema_slow, Decimal)
        assert timeframe_snapshot.atr > Decimal("0")
        assert timeframe_snapshot.adx > Decimal("0")
        assert isinstance(timeframe_snapshot.plus_di, Decimal)
        assert isinstance(timeframe_snapshot.minus_di, Decimal)
        assert timeframe_snapshot.structure in StructureClassification
        assert timeframe_snapshot.trend in TrendClassification
        assert timeframe_snapshot.last_swing_low is not None
        assert timeframe_snapshot.last_swing_high is not None
        assert timeframe_snapshot.nearest_support is not None
        assert timeframe_snapshot.nearest_resistance is not None
        assert timeframe_snapshot.wyckoff in WYCKOFF_CLASSIFICATIONS

    # The fast EMA must come from the existing ema engine, not a copy.
    closes_1h = _closes(klines_1h)
    expected_ema_fast = Decimal(str(ema(closes_1h, 9)[-1]))
    assert one_hour.ema_fast == expected_ema_fast

    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is SnapshotBuilderAttemptStatus.BUILT
    assert latest.warmup_shortfall == 0
    assert latest.four_hour_closed_candles == 300
    assert latest.one_hour_closed_candles == 300


def test_build_snapshot_rejects_array_below_warmup_and_audits_shortfall(
    tmp_path: Path,
) -> None:
    """SB-2 + SB-4 Short: 50 closed 1h candles -> error, no snapshot, shortfall audited."""
    audits = LocalSnapshotBuilderAuditRepository(tmp_path / "snapshot_builder_audit.jsonl")
    klines_4h = _klines(count=300, interval_seconds=FOUR_HOUR_INTERVAL_SECONDS)
    klines_1h = _klines(
        count=50, interval_seconds=ONE_HOUR_INTERVAL_SECONDS, base_open_ms=0
    )
    now = max(klines_4h[-1].close_time, klines_1h[-1].close_time)

    with pytest.raises(SnapshotBuilderRuntimeError) as exc_info:
        build_snapshot(
            _settings(),
            klines_4h,
            klines_1h,
            audits=audits,
            now=now,
            warmup_closed_candles=WARMUP,
        )

    assert "warmup" in exc_info.value.message
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is SnapshotBuilderAttemptStatus.REJECTED
    assert latest.reason == "warmup_shortfall"
    assert latest.one_hour_closed_candles == 50
    assert latest.four_hour_closed_candles == 300
    assert latest.warmup_shortfall == 200


def test_build_snapshot_rejects_forming_candle(tmp_path: Path) -> None:
    """SB-3 Forming input: a forming candle in either array is never accepted."""
    audits = LocalSnapshotBuilderAuditRepository(tmp_path / "snapshot_builder_audit.jsonl")
    klines_4h = _klines(count=300, interval_seconds=FOUR_HOUR_INTERVAL_SECONDS)
    klines_1h = _klines(
        count=300, interval_seconds=ONE_HOUR_INTERVAL_SECONDS, base_open_ms=0
    )
    forming_1h = _klines(
        count=1,
        interval_seconds=FOUR_HOUR_INTERVAL_SECONDS,
        base_open_ms=FAKE_KLINES_BASE_OPEN_MS + (400 * FOUR_HOUR_INTERVAL_SECONDS * 1000),
        forming=True,
    )
    now = klines_4h[-1].close_time

    with pytest.raises(SnapshotBuilderRuntimeError) as exc_info:
        build_snapshot(
            _settings(),
            klines_4h,
            [*klines_1h, *forming_1h],
            audits=audits,
            now=now,
            warmup_closed_candles=WARMUP,
        )

    assert "forming" in exc_info.value.message
    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is SnapshotBuilderAttemptStatus.REJECTED
    assert latest.reason == "forming_candle_rejected"


def test_build_snapshot_audits_field_shortfall_when_engines_cannot_compute(
    tmp_path: Path,
) -> None:
    """SB-4 field-level shortfall: engines that cannot compute at the latest
    closed candle still allow the snapshot to build, with Decimal('0') fallbacks
    and the affected engine names recorded in field_shortfall_engines.

    10 candles pass the (overridden) warmup of 10, but ema_mid(21), ema_slow(50),
    atr(14), dmi(14, 14) and squeeze momentum(20) cannot produce a value at the
    last closed index, so every one of them must land in the audit record while
    the snapshot still builds closed=True.
    """
    audits = LocalSnapshotBuilderAuditRepository(tmp_path / "snapshot_builder_audit.jsonl")
    klines_4h = _klines(count=10, interval_seconds=FOUR_HOUR_INTERVAL_SECONDS)
    klines_1h = _klines(
        count=10, interval_seconds=ONE_HOUR_INTERVAL_SECONDS, base_open_ms=0
    )
    now = max(klines_4h[-1].close_time, klines_1h[-1].close_time)

    snapshot = build_snapshot(
        _settings(),
        klines_4h,
        klines_1h,
        audits=audits,
        now=now,
        warmup_closed_candles=10,
    )

    # The snapshot still builds, with fail-closed zero fallbacks for shortfall fields.
    assert snapshot.four_hour.closed is True
    assert snapshot.one_hour.closed is True
    assert snapshot.four_hour.ema_fast != Decimal("0")  # ema(9) computes on 10 candles
    assert snapshot.four_hour.ema_slow == Decimal("0")
    assert snapshot.four_hour.atr == Decimal("0")
    assert snapshot.four_hour.adx == Decimal("0")

    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is SnapshotBuilderAttemptStatus.BUILT
    assert latest.warmup_shortfall == 0
    # 4h engines first, then 1h engines (identical shortfall sets).
    field_shortfalls = (
        "ema_mid",
        "ema_slow",
        "atr",
        "adx",
        "plus_di",
        "minus_di",
        "momentum",
        "previous_momentum",
    )
    assert latest.field_shortfall_engines == field_shortfalls + field_shortfalls


def test_build_snapshot_field_shortfall_only_for_truly_missing_engines(
    tmp_path: Path,
) -> None:
    """SB-4 triangulation: with 26 candles only the slowest engines shortfall
    (ema_slow needs 50 candles; adx needs 14 valid dx values and only 13 exist),
    while ema_mid(21) and atr(14) compute normally. Proves the audit names only
    engines that actually failed, not the whole warmup set.
    """
    audits = LocalSnapshotBuilderAuditRepository(tmp_path / "snapshot_builder_audit.jsonl")
    klines_4h = _klines(count=26, interval_seconds=FOUR_HOUR_INTERVAL_SECONDS)
    klines_1h = _klines(
        count=26, interval_seconds=ONE_HOUR_INTERVAL_SECONDS, base_open_ms=0
    )
    now = max(klines_4h[-1].close_time, klines_1h[-1].close_time)

    snapshot = build_snapshot(
        _settings(),
        klines_4h,
        klines_1h,
        audits=audits,
        now=now,
        warmup_closed_candles=26,
    )

    assert snapshot.four_hour.ema_mid > Decimal("0")  # 26 >= 21: computed
    assert snapshot.four_hour.atr > Decimal("0")  # 26 >= 14: computed
    assert snapshot.four_hour.ema_slow == Decimal("0")  # 26 < 50: shortfall
    assert snapshot.four_hour.adx == Decimal("0")  # 13 valid dx < 14: shortfall

    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is SnapshotBuilderAttemptStatus.BUILT
    assert latest.field_shortfall_engines == ("ema_slow", "adx") * 2


# --- Timeframe selector: TFS-04 (T7/T8, D5/D6) ---


def test_build_snapshot_5m_mode_builds_context_1h_setup_5m_pair(
    tmp_path: Path,
) -> None:
    """TFS-04: in 5m mode the pair is context 1h + setup 5m; slots keep the
    storage names (D5) and the audit records per-timeframe counts (D6)."""
    audits = LocalSnapshotBuilderAuditRepository(tmp_path / "snapshot_builder_audit.jsonl")
    mode = TRADING_TIMEFRAME_MODES["5m"]
    context_klines = _klines(
        count=300, interval_seconds=ONE_HOUR_INTERVAL_SECONDS, base_open_ms=0
    )
    setup_klines = _klines(count=300, interval_seconds=300)
    now = max(context_klines[-1].close_time, setup_klines[-1].close_time)

    snapshot = build_snapshot(
        _settings(),
        context_klines,
        setup_klines,
        audits=audits,
        now=now,
        mode=mode,
    )

    assert snapshot.one_hour.timeframe == "1h"  # context slot (D5)
    assert snapshot.four_hour.timeframe == "5m"  # setup slot (D5)
    assert snapshot.one_hour.closed is True
    assert snapshot.four_hour.closed is True

    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is SnapshotBuilderAttemptStatus.BUILT
    assert latest.warmup_shortfall == 0
    # Legacy slot counts stay; timeframe_counts is additive per timeframe (D6).
    assert latest.four_hour_closed_candles == 300
    assert latest.one_hour_closed_candles == 300
    assert latest.timeframe_counts == {"1h": 300, "5m": 300}


def test_build_snapshot_1h_mode_timeframe_counts_are_additive(tmp_path: Path) -> None:
    """TFS-04: 1h mode keeps the 4h-context/1h-setup pair with legacy audit
    fields intact and adds the per-timeframe count map."""
    audits = LocalSnapshotBuilderAuditRepository(tmp_path / "snapshot_builder_audit.jsonl")
    mode = TRADING_TIMEFRAME_MODES["1h"]
    klines_4h = _klines(count=300, interval_seconds=FOUR_HOUR_INTERVAL_SECONDS)
    klines_1h = _klines(
        count=300, interval_seconds=ONE_HOUR_INTERVAL_SECONDS, base_open_ms=0
    )
    now = max(klines_4h[-1].close_time, klines_1h[-1].close_time)

    snapshot = build_snapshot(
        _settings(),
        klines_4h,
        klines_1h,
        audits=audits,
        now=now,
        mode=mode,
    )

    assert snapshot.four_hour.timeframe == "4h"  # context
    assert snapshot.one_hour.timeframe == "1h"  # setup
    latest = audits.latest_record()
    assert latest is not None
    assert latest.four_hour_closed_candles == 300
    assert latest.one_hour_closed_candles == 300
    assert latest.timeframe_counts == {"4h": 300, "1h": 300}


def test_snapshot_builder_audit_from_dict_tolerates_legacy_jsonl() -> None:
    """TFS-04: pre-selector JSONL lines (no timeframe_counts key) still parse,
    defaulting the additive field to an empty map."""
    legacy_payload = {
        "audit_id": "sb-legacy",
        "created_at": "2025-01-01T00:00:00+00:00",
        "status": "built",
        "reason": "",
        "warmup_closed_candles": 250,
        "four_hour_closed_candles": 300,
        "one_hour_closed_candles": 300,
        "warmup_shortfall": 0,
        "field_shortfall_engines": [],
    }

    record = snapshot_builder_audit_record_from_dict(legacy_payload)

    assert record.timeframe_counts == {}
    assert record.four_hour_closed_candles == 300
    assert record.status is SnapshotBuilderAttemptStatus.BUILT


def test_build_snapshot_1d_context_degrades_without_hard_reject(
    tmp_path: Path,
) -> None:
    """TFS-02 risk: a young 1d context (5 candles) never hard-rejects in 4h
    mode; the snapshot builds with per-engine shortfalls recorded."""
    audits = LocalSnapshotBuilderAuditRepository(tmp_path / "snapshot_builder_audit.jsonl")
    mode = TRADING_TIMEFRAME_MODES["4h"]
    context_klines = _klines(count=5, interval_seconds=86400)
    setup_klines = _klines(
        count=30, interval_seconds=FOUR_HOUR_INTERVAL_SECONDS, base_open_ms=0
    )
    now = max(context_klines[-1].close_time, setup_klines[-1].close_time)

    snapshot = build_snapshot(
        _settings(),
        context_klines,
        setup_klines,
        audits=audits,
        now=now,
        mode=mode,
    )

    assert snapshot.one_hour.timeframe == "1d"  # context in the non-4h slot (D5)
    assert snapshot.four_hour.timeframe == "4h"  # setup in the 4h slot (D5)
    assert snapshot.one_hour.closed is True
    assert snapshot.four_hour.closed is True

    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is SnapshotBuilderAttemptStatus.BUILT
    assert latest.warmup_shortfall == 0
    assert latest.timeframe_counts == {"1d": 5, "4h": 30}
    # Engines that cannot compute on 5 candles must be recorded, never fatal.
    degrade_engines = {
        "ema_fast",
        "ema_mid",
        "ema_slow",
        "atr",
        "adx",
        "plus_di",
        "minus_di",
        "momentum",
        "previous_momentum",
    }
    assert degrade_engines.issubset(set(latest.field_shortfall_engines))
    assert snapshot.one_hour.ema_slow == Decimal("0")
    assert snapshot.one_hour.atr == Decimal("0")


def test_build_snapshot_empty_1d_context_degrades_without_crash(
    tmp_path: Path,
) -> None:
    """REL-001: a zero-candle 1d context in 4h mode (empty payload or every
    candle still forming upstream) must not crash the build at the latest-candle
    index; the snapshot degrades to safe defaults with every engine recorded as
    shortfall (TFS-02/SB-4)."""
    audits = LocalSnapshotBuilderAuditRepository(tmp_path / "snapshot_builder_audit.jsonl")
    mode = TRADING_TIMEFRAME_MODES["4h"]
    context_klines: list[ClosedKline] = []
    setup_klines = _klines(
        count=30, interval_seconds=FOUR_HOUR_INTERVAL_SECONDS, base_open_ms=0
    )
    now = setup_klines[-1].close_time

    snapshot = build_snapshot(
        _settings(),
        context_klines,
        setup_klines,
        audits=audits,
        now=now,
        mode=mode,
    )

    assert snapshot.one_hour.timeframe == "1d"  # context in the non-4h slot (D5)
    assert snapshot.four_hour.timeframe == "4h"  # setup in the 4h slot (D5)
    assert snapshot.one_hour.closed is True
    assert snapshot.four_hour.closed is True
    # The context snapshot degrades to safe defaults instead of crashing.
    assert snapshot.one_hour.current_index == -1
    assert snapshot.one_hour.close == Decimal("0")
    assert snapshot.one_hour.high == Decimal("0")
    assert snapshot.one_hour.low == Decimal("0")
    assert snapshot.one_hour.ema_slow == Decimal("0")
    assert snapshot.one_hour.structure is StructureClassification.UNKNOWN
    assert snapshot.one_hour.trend is TrendClassification.UNKNOWN
    assert snapshot.one_hour.wyckoff == "neutral"
    # The setup snapshot stays a real, fully-populated build.
    assert snapshot.four_hour.current_index == 29
    assert snapshot.four_hour.close == setup_klines[-1].close

    latest = audits.latest_record()
    assert latest is not None
    assert latest.status is SnapshotBuilderAttemptStatus.BUILT
    assert latest.warmup_shortfall == 0
    assert latest.timeframe_counts == {"1d": 0, "4h": 30}
    degrade_engines = {
        "ema_fast",
        "ema_mid",
        "ema_slow",
        "atr",
        "adx",
        "plus_di",
        "minus_di",
        "momentum",
        "previous_momentum",
    }
    assert degrade_engines.issubset(set(latest.field_shortfall_engines))
