from __future__ import annotations

from decimal import Decimal
from math import sqrt

from trade_bot.backtesting.models import BacktestOrder, BacktestTrade, Candle

TRADING_DAYS_PER_YEAR = Decimal("365")


def calculate_metrics(
    *,
    initial_balance: Decimal,
    final_equity: Decimal,
    equity_curve: tuple[Decimal, ...],
    trades: tuple[BacktestTrade, ...],
    orders: tuple[BacktestOrder, ...],
    candles: tuple[Candle, ...],
) -> dict[str, int | float | str]:
    wins = tuple(trade for trade in trades if trade.net_pnl > 0)
    losses = tuple(trade for trade in trades if trade.net_pnl < 0)
    gross_profit = sum((trade.net_pnl for trade in wins), Decimal("0"))
    gross_loss = abs(sum((trade.net_pnl for trade in losses), Decimal("0")))
    gross_result = sum((trade.gross_pnl for trade in trades), Decimal("0"))
    fees = sum((order.fee for order in orders), Decimal("0"))
    net_result = final_equity - initial_balance
    total_return = net_result / initial_balance
    avg_win = gross_profit / Decimal(len(wins)) if wins else Decimal("0")
    avg_loss = gross_loss / Decimal(len(losses)) if losses else Decimal("0")
    win_rate = Decimal(len(wins)) / Decimal(len(trades)) if trades else Decimal("0")
    expectancy = (
        (win_rate * avg_win) - ((Decimal("1") - win_rate) * avg_loss) if trades else Decimal("0")
    )
    return {
        "initial_balance": str(initial_balance),
        "final_equity": str(final_equity),
        "gross_result": str(gross_result),
        "net_result": str(net_result),
        "total_fees": str(fees),
        "total_return": float(total_return),
        "annualized_return": float(_annualized_return(total_return, candles)),
        "max_drawdown": float(_max_drawdown(equity_curve)),
        "profit_factor": float(gross_profit / gross_loss) if gross_loss > 0 else 0.0,
        "win_rate": float(win_rate),
        "trade_count": len(trades),
        "avg_win": str(avg_win),
        "avg_loss": str(avg_loss),
        "expectancy": str(expectancy),
        "gain_loss_ratio": float(avg_win / avg_loss) if avg_loss > 0 else 0.0,
        "sharpe": _sharpe(equity_curve),
        "sortino": _sortino(equity_curve),
        "time_in_market": _time_in_market(trades, candles),
        "longest_win_streak": _longest_streak(trades, winning=True),
        "longest_loss_streak": _longest_streak(trades, winning=False),
    }


def _annualized_return(total_return: Decimal, candles: tuple[Candle, ...]) -> Decimal:
    elapsed = candles[-1].close_time - candles[0].open_time
    days = Decimal(str(elapsed.total_seconds())) / Decimal("86400")
    if days <= 0:
        return Decimal("0")
    return (Decimal("1") + total_return) ** (TRADING_DAYS_PER_YEAR / days) - Decimal("1")


def _max_drawdown(equity_curve: tuple[Decimal, ...]) -> Decimal:
    peak = equity_curve[0]
    max_drawdown = Decimal("0")
    for equity in equity_curve:
        if equity > peak:
            peak = equity
        drawdown = (peak - equity) / peak
        if drawdown > max_drawdown:
            max_drawdown = drawdown
    return max_drawdown


def _returns(equity_curve: tuple[Decimal, ...]) -> list[float]:
    values = []
    for previous, current in zip(equity_curve, equity_curve[1:], strict=False):
        if previous > 0:
            values.append(float((current - previous) / previous))
    return values


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _stddev(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = _mean(values)
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    return sqrt(variance)


def _sharpe(equity_curve: tuple[Decimal, ...]) -> float:
    returns = _returns(equity_curve)
    stddev = _stddev(returns)
    if stddev == 0:
        return 0.0
    return _mean(returns) / stddev


def _sortino(equity_curve: tuple[Decimal, ...]) -> float:
    returns = _returns(equity_curve)
    downside = [value for value in returns if value < 0]
    downside_stddev = _stddev(downside)
    if downside_stddev == 0:
        return 0.0
    return _mean(returns) / downside_stddev


def _time_in_market(trades: tuple[BacktestTrade, ...], candles: tuple[Candle, ...]) -> float:
    if not trades:
        return 0.0
    total_seconds = (candles[-1].close_time - candles[0].open_time).total_seconds()
    if total_seconds <= 0:
        return 0.0
    market_seconds = float(
        sum((trade.exit_time - trade.entry_time).total_seconds() for trade in trades)
    )
    return float(market_seconds / total_seconds)


def _longest_streak(trades: tuple[BacktestTrade, ...], *, winning: bool) -> int:
    longest = 0
    current = 0
    for trade in trades:
        if trade.is_win is winning:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest
