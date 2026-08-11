from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from trade_bot.backtesting.models import BacktestResult


def result_to_dict(result: BacktestResult) -> dict[str, Any]:
    return {
        "config": {
            "initial_balance": str(result.config.initial_balance),
            "quote_asset": result.config.quote_asset,
            "base_asset": result.config.base_asset,
            "maker_fee": str(result.config.maker_fee),
            "taker_fee": str(result.config.taker_fee),
            "slippage_percentage": str(result.config.slippage_percentage),
        },
        "final_equity": str(result.final_equity),
        "cash": str(result.cash),
        "asset_quantity": str(result.asset_quantity),
        "metrics": result.metrics,
        "benchmarks": result.benchmarks,
        "orders": [
            {
                "side": order.side.value,
                "order_type": order.order_type.value,
                "candle_time": order.candle_time.isoformat(),
                "requested_price": str(order.requested_price),
                "fill_price": str(order.fill_price),
                "quantity": str(order.quantity),
                "gross_value": str(order.gross_value),
                "fee": str(order.fee),
                "reason": order.reason,
            }
            for order in result.orders
        ],
        "trades": [
            {
                "entry_time": trade.entry_time.isoformat(),
                "exit_time": trade.exit_time.isoformat(),
                "quantity": str(trade.quantity),
                "entry_price": str(trade.entry_price),
                "exit_price": str(trade.exit_price),
                "gross_pnl": str(trade.gross_pnl),
                "net_pnl": str(trade.net_pnl),
                "fees": str(trade.fees),
                "return_percentage": str(trade.return_percentage),
                "exit_reason": trade.exit_reason,
            }
            for trade in result.trades
        ],
        "equity_curve": [str(value) for value in result.equity_curve],
    }


def result_to_json(result: BacktestResult) -> str:
    return json.dumps(result_to_dict(result), indent=2, sort_keys=True)


def result_to_html(result: BacktestResult) -> str:
    payload = result_to_dict(result)
    rows = "".join(
        f"<tr><th>{html.escape(key)}</th><td>{html.escape(str(value))}</td></tr>"
        for key, value in payload["metrics"].items()
    )
    return (
        "<!doctype html>\n"
        "<html lang=\"en\">\n"
        "<head><meta charset=\"utf-8\"><title>Backtest Report</title></head>\n"
        "<body>\n"
        "<h1>Backtest Report</h1>\n"
        f"<p>Final equity: {html.escape(str(result.final_equity))}</p>\n"
        "<table>\n"
        f"{rows}\n"
        "</table>\n"
        "</body>\n"
        "</html>\n"
    )


def write_json_report(result: BacktestResult, path: str | Path) -> Path:
    output_path = Path(path)
    output_path.write_text(result_to_json(result), encoding="utf-8")
    return output_path


def write_html_report(result: BacktestResult, path: str | Path) -> Path:
    output_path = Path(path)
    output_path.write_text(result_to_html(result), encoding="utf-8")
    return output_path
