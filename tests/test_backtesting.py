from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from trade_bot.backtesting import (
    BacktestConfig,
    BacktestContext,
    Candle,
    StrategyIntent,
    run_backtest,
)
from trade_bot.backtesting.report import result_to_dict, result_to_html, result_to_json


def make_candles(closes: list[str], *, lows: list[str] | None = None) -> tuple[Candle, ...]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    candles = []
    for index, close_value in enumerate(closes):
        close = Decimal(close_value)
        low = Decimal(lows[index]) if lows is not None else close - Decimal("1")
        candles.append(
            Candle(
                open_time=start + timedelta(hours=index),
                close_time=start + timedelta(hours=index + 1),
                open=close,
                high=close + Decimal("1"),
                low=low,
                close=close,
                volume=Decimal("10"),
            )
        )
    return tuple(candles)


def test_rejects_unsorted_duplicate_and_open_candles() -> None:
    candles = make_candles(["100", "101"])

    with pytest.raises(ValueError, match="chronologically"):
        run_backtest((candles[1], candles[0]), lambda _context: StrategyIntent.hold())

    duplicate = Candle(
        open_time=candles[0].open_time,
        close_time=candles[0].close_time,
        open=Decimal("100"),
        high=Decimal("101"),
        low=Decimal("99"),
        close=Decimal("100"),
    )
    with pytest.raises(ValueError, match="unique"):
        run_backtest((candles[0], duplicate), lambda _context: StrategyIntent.hold())

    open_candle = Candle(
        open_time=candles[0].open_time,
        close_time=candles[0].close_time,
        open=Decimal("100"),
        high=Decimal("101"),
        low=Decimal("99"),
        close=Decimal("100"),
        closed=False,
    )
    with pytest.raises(ValueError, match="closed"):
        run_backtest((open_candle,), lambda _context: StrategyIntent.hold())


def test_rejects_overlapping_and_duplicate_open_time_candles() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    first = Candle(
        open_time=start,
        close_time=start + timedelta(hours=1),
        open=Decimal("100"),
        high=Decimal("101"),
        low=Decimal("99"),
        close=Decimal("100"),
    )
    overlapping = Candle(
        open_time=start + timedelta(minutes=30),
        close_time=start + timedelta(hours=2),
        open=Decimal("101"),
        high=Decimal("102"),
        low=Decimal("100"),
        close=Decimal("101"),
    )
    duplicate_open = Candle(
        open_time=first.open_time,
        close_time=start + timedelta(hours=2),
        open=Decimal("101"),
        high=Decimal("102"),
        low=Decimal("100"),
        close=Decimal("101"),
    )

    with pytest.raises(ValueError, match="non-overlapping"):
        run_backtest((first, overlapping), lambda _context: StrategyIntent.hold())

    with pytest.raises(ValueError, match="unique open_time"):
        run_backtest((first, duplicate_open), lambda _context: StrategyIntent.hold())


def test_strategy_receives_only_history_through_current_candle() -> None:
    candles = make_candles(["100", "101", "102"])
    observed_lengths: list[int] = []
    observed_last_closes: list[Decimal] = []

    def strategy(context: BacktestContext) -> StrategyIntent:
        observed_lengths.append(len(context.history))
        observed_last_closes.append(context.candle.close)
        assert context.history == candles[: context.current_index + 1]
        return StrategyIntent.hold()

    run_backtest(candles, strategy)

    assert observed_lengths == [1, 2, 3]
    assert observed_last_closes == [Decimal("100"), Decimal("101"), Decimal("102")]


def test_fees_slippage_and_accounting_apply_to_entry_and_exit() -> None:
    candles = make_candles(["100", "110", "120"])
    config = BacktestConfig(
        initial_balance=Decimal("1000"),
        taker_fee=Decimal("0.01"),
        slippage_percentage=Decimal("0.01"),
    )

    def strategy(context: BacktestContext) -> StrategyIntent:
        if context.current_index == 0:
            return StrategyIntent.enter_long(reason="buy")
        if context.current_index == 1:
            return StrategyIntent.exit_long(reason="sell")
        return StrategyIntent.hold()

    result = run_backtest(candles, strategy, config)

    entry, exit_order = result.orders
    assert entry.fill_price == Decimal("101.00")
    assert entry.quantity == Decimal("1000") / (Decimal("101.00") * Decimal("1.01"))
    assert entry.fee == entry.gross_value * Decimal("0.01")
    assert exit_order.fill_price == Decimal("108.90")
    assert exit_order.fee == exit_order.gross_value * Decimal("0.01")
    assert result.asset_quantity == Decimal("0")
    assert result.cash == result.final_equity
    assert result.final_equity > Decimal("1000")


def test_stop_executes_when_long_candle_low_breaches_stop() -> None:
    candles = make_candles(["100", "105", "106"], lows=["99", "94", "105"])

    def strategy(context: BacktestContext) -> StrategyIntent:
        if context.current_index == 0:
            return StrategyIntent.enter_long(stop_loss=Decimal("95"), reason="entry")
        return StrategyIntent.hold()

    result = run_backtest(candles, strategy, BacktestConfig(slippage_percentage=Decimal("0")))

    assert len(result.trades) == 1
    assert result.orders[1].order_type == "stop"
    assert result.orders[1].requested_price == Decimal("95")
    assert result.trades[0].exit_reason == "stop_loss"


def test_rejects_long_stop_at_or_above_entry_fill_price() -> None:
    candles = make_candles(["100", "101"])

    def strategy(context: BacktestContext) -> StrategyIntent:
        if context.current_index == 0:
            return StrategyIntent.enter_long(stop_loss=Decimal("101"), reason="invalid_stop")
        return StrategyIntent.hold()

    with pytest.raises(ValueError, match="below entry fill price"):
        run_backtest(candles, strategy, BacktestConfig(slippage_percentage=Decimal("0.01")))


def test_gap_through_long_stop_fills_at_open_with_adverse_slippage() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    candles = (
        Candle(
            open_time=start,
            close_time=start + timedelta(hours=1),
            open=Decimal("100"),
            high=Decimal("101"),
            low=Decimal("99"),
            close=Decimal("100"),
        ),
        Candle(
            open_time=start + timedelta(hours=1),
            close_time=start + timedelta(hours=2),
            open=Decimal("90"),
            high=Decimal("92"),
            low=Decimal("88"),
            close=Decimal("89"),
        ),
    )

    def strategy(context: BacktestContext) -> StrategyIntent:
        if context.current_index == 0:
            return StrategyIntent.enter_long(stop_loss=Decimal("95"), reason="entry")
        return StrategyIntent.hold()

    result = run_backtest(candles, strategy, BacktestConfig(slippage_percentage=Decimal("0.001")))

    stop_order = result.orders[1]
    assert stop_order.order_type == "stop"
    assert stop_order.requested_price == Decimal("90")
    assert stop_order.fill_price == Decimal("89.910")
    assert stop_order.fill_price < Decimal("95")
    assert result.trades[0].exit_price == Decimal("89.910")


def test_metrics_cover_drawdown_profit_factor_win_rate_expectancy_fees_and_results() -> None:
    candles = make_candles(["100", "120", "100", "90", "90"])

    def strategy(context: BacktestContext) -> StrategyIntent:
        if context.current_index in (0, 2):
            return StrategyIntent.enter_long(reason="entry")
        if context.current_index in (1, 3):
            return StrategyIntent.exit_long(reason="exit")
        return StrategyIntent.hold()

    result = run_backtest(candles, strategy, BacktestConfig(slippage_percentage=Decimal("0")))
    metrics = result.metrics

    assert metrics["trade_count"] == 2
    assert metrics["win_rate"] == 0.5
    assert float(metrics["profit_factor"]) > 1.0
    assert Decimal(str(metrics["max_drawdown"])) > 0
    assert Decimal(str(metrics["total_fees"])) > 0
    assert Decimal(str(metrics["gross_result"])) > Decimal(str(metrics["net_result"]))
    assert Decimal(str(metrics["expectancy"])) > 0
    assert metrics["longest_win_streak"] == 1
    assert metrics["longest_loss_streak"] == 1


def test_buy_and_hold_and_usdt_benchmarks_are_reported() -> None:
    result = run_backtest(make_candles(["100", "150"]), lambda _context: StrategyIntent.hold())

    assert result.benchmarks["buy_and_hold_btc"]["final_equity"] != "10000"
    assert float(result.benchmarks["buy_and_hold_btc"]["total_return"]) > 0
    assert result.benchmarks["hold_usdt"]["final_equity"] == "10000"
    assert result.benchmarks["hold_usdt"]["total_return"] == 0.0


def test_json_and_html_reports_are_deterministic_and_serializable() -> None:
    candles = make_candles(["100", "110"])

    def strategy(context: BacktestContext) -> StrategyIntent:
        if context.current_index == 0:
            return StrategyIntent.enter_long(reason="entry")
        return StrategyIntent.exit_long(reason="exit")

    result = run_backtest(candles, strategy)
    report = result_to_dict(result)
    json_report = result_to_json(result)
    html_report = result_to_html(result)

    assert json.loads(json_report) == report
    assert result_to_json(result) == json_report
    assert "<h1>Backtest Report</h1>" in html_report
    assert str(result.final_equity) in html_report
