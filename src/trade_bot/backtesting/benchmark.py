from __future__ import annotations

from decimal import Decimal

from trade_bot.backtesting.models import BacktestConfig, Candle


def calculate_benchmarks(
    config: BacktestConfig, candles: tuple[Candle, ...]
) -> dict[str, dict[str, int | float | str]]:
    first_close = candles[0].close
    last_close = candles[-1].close
    buy_fill = first_close * (Decimal("1") + config.slippage_percentage)
    quantity = config.initial_balance / (buy_fill * (Decimal("1") + config.taker_fee))
    final_equity = quantity * last_close
    btc_return = (final_equity - config.initial_balance) / config.initial_balance
    return {
        "buy_and_hold_btc": {
            "initial_balance": str(config.initial_balance),
            "final_equity": str(final_equity),
            "total_return": float(btc_return),
        },
        "hold_usdt": {
            "initial_balance": str(config.initial_balance),
            "final_equity": str(config.initial_balance),
            "total_return": 0.0,
        },
    }
