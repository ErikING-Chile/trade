from __future__ import annotations

from trade_bot.backtesting.benchmark import calculate_benchmarks
from trade_bot.backtesting.metrics import calculate_metrics
from trade_bot.backtesting.models import (
    BacktestConfig,
    BacktestContext,
    BacktestResult,
    Candle,
    IntentType,
    OrderType,
    StrategyCallback,
)
from trade_bot.backtesting.portfolio import Portfolio


def run_backtest(
    candles: tuple[Candle, ...] | list[Candle],
    strategy: StrategyCallback,
    config: BacktestConfig | None = None,
) -> BacktestResult:
    backtest_config = config or BacktestConfig()
    closed_candles = _validate_candles(tuple(candles))
    portfolio = Portfolio(
        cash=backtest_config.initial_balance,
        taker_fee=backtest_config.taker_fee,
        slippage_percentage=backtest_config.slippage_percentage,
    )
    equity_curve = []

    for index, candle in enumerate(closed_candles):
        stop_price = portfolio.stop_breached(candle)
        if stop_price is not None:
            portfolio.exit_long(
                candle,
                requested_price=stop_price,
                order_type=OrderType.STOP,
                reason="stop_loss",
            )
        else:
            context = BacktestContext(
                current_index=index,
                history=closed_candles[: index + 1],
                position=portfolio.position,
                cash=portfolio.cash,
                asset_quantity=portfolio.asset_quantity,
            )
            intent = strategy(context)
            if intent.intent_type is IntentType.ENTER_LONG:
                portfolio.enter_long(
                    candle,
                    fraction=intent.fraction,
                    stop_loss=intent.stop_loss,
                    reason=intent.reason or "entry",
                )
            elif intent.intent_type is IntentType.EXIT_LONG:
                portfolio.exit_long(
                    candle,
                    requested_price=candle.close,
                    order_type=OrderType.MARKET,
                    reason=intent.reason or "exit",
                )
        equity_curve.append(portfolio.equity(candle.close))

    final_equity = equity_curve[-1]
    trades = tuple(portfolio.trades)
    orders = tuple(portfolio.orders)
    metrics = calculate_metrics(
        initial_balance=backtest_config.initial_balance,
        final_equity=final_equity,
        equity_curve=tuple(equity_curve),
        trades=trades,
        orders=orders,
        candles=closed_candles,
    )
    benchmarks = calculate_benchmarks(backtest_config, closed_candles)
    return BacktestResult(
        config=backtest_config,
        candles=closed_candles,
        orders=orders,
        trades=trades,
        equity_curve=tuple(equity_curve),
        cash=portfolio.cash,
        asset_quantity=portfolio.asset_quantity,
        final_equity=final_equity,
        metrics=metrics,
        benchmarks=benchmarks,
    )


def _validate_candles(candles: tuple[Candle, ...]) -> tuple[Candle, ...]:
    if not candles:
        msg = "at least one candle is required"
        raise ValueError(msg)
    previous_close_time = None
    seen_open_times = set()
    seen_close_times = set()
    for candle in candles:
        if not candle.closed:
            msg = "all candles must be closed"
            raise ValueError(msg)
        if candle.open_time in seen_open_times:
            msg = "candles must have unique open_time values"
            raise ValueError(msg)
        if candle.close_time in seen_close_times:
            msg = "candles must have unique close_time values"
            raise ValueError(msg)
        if previous_close_time is not None and candle.close_time <= previous_close_time:
            msg = "candles must be sorted chronologically by close_time"
            raise ValueError(msg)
        if previous_close_time is not None and candle.open_time < previous_close_time:
            msg = "candles must have non-overlapping open_time and close_time ranges"
            raise ValueError(msg)
        seen_open_times.add(candle.open_time)
        seen_close_times.add(candle.close_time)
        previous_close_time = candle.close_time
    return candles
