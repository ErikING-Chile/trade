from __future__ import annotations

import asyncio
import inspect
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from trade_bot.api.routes import get_paper_broker, require_operator_auth
from trade_bot.core.config import get_settings
from trade_bot.main import create_app
from trade_bot.paper_trading.broker import BinanceTestnetBroker, PaperBroker
from trade_bot.paper_trading.models import OrderSide, OrderStatus, OrderType, PaperAccountState
from trade_bot.paper_trading.simulator import PaperOrderRejected
from trade_bot.paper_trading.state_store import JsonPaperStateStore


def make_broker(path: Path) -> PaperBroker:
    return PaperBroker(
        JsonPaperStateStore(path, PaperAccountState()),
        taker_fee=Decimal("0.001"),
        slippage_percentage=Decimal("0.0005"),
        minimum_notional=Decimal("10"),
    )


def test_paper_broker_has_no_external_exchange_connectivity() -> None:
    source = inspect.getsource(PaperBroker)

    assert "httpx" not in source
    assert "websocket" not in source.lower()
    assert "binance" not in source.lower()
    assert "api_key" not in source
    with pytest.raises(NotImplementedError):
        BinanceTestnetBroker()


async def test_place_order_get_balance_get_order_and_open_orders(tmp_path: Path) -> None:
    broker = make_broker(tmp_path / "state.json")

    order = await broker.place_order(
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.1"),
        mark_price=Decimal("50000"),
        client_order_id="buy-1",
    )
    account = await broker.get_balance()

    assert order.status is OrderStatus.FILLED
    assert order.fill is not None
    assert order.fill.price == Decimal("50025.0000")
    assert account.quote_balance == Decimal("4992.49750000")
    assert account.base_balance == Decimal("0.1")
    assert await broker.get_order(order.order_id) == order
    assert await broker.get_open_orders() == ()


async def test_market_sell_applies_slippage_fees_and_decimal_accounting(tmp_path: Path) -> None:
    broker = make_broker(tmp_path / "state.json")
    await broker.place_order(
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.1"),
        mark_price=Decimal("50000"),
    )

    order = await broker.place_order(
        side=OrderSide.SELL,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.04"),
        mark_price=Decimal("51000"),
    )
    account = await broker.get_balance()

    assert order.fill is not None
    assert order.fill.price == Decimal("50974.5000")
    assert order.fill.gross_value == Decimal("2038.980000")
    assert order.fill.fee == Decimal("2.038980000")
    assert account.quote_balance == Decimal("7029.438520000")
    assert account.base_balance == Decimal("0.06")


@pytest.mark.parametrize(
    ("quantity", "price", "message"),
    [
        (Decimal("0"), Decimal("50000"), "quantity"),
        (Decimal("0.0001"), Decimal("50000"), "minimum"),
        (Decimal("10"), Decimal("50000"), "insufficient quote"),
    ],
)
async def test_invalid_buy_orders_are_rejected(
    tmp_path: Path, quantity: Decimal, price: Decimal, message: str
) -> None:
    broker = make_broker(tmp_path / "state.json")

    with pytest.raises(PaperOrderRejected, match=message):
        await broker.place_order(
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=quantity,
            mark_price=price,
        )


async def test_rejects_short_or_selling_more_btc_than_held(tmp_path: Path) -> None:
    broker = make_broker(tmp_path / "state.json")

    with pytest.raises(PaperOrderRejected, match="insufficient base"):
        await broker.place_order(
            side=OrderSide.SELL,
            order_type=OrderType.MARKET,
            quantity=Decimal("0.01"),
            mark_price=Decimal("50000"),
        )


async def test_cancel_filled_order_rejects_safely(tmp_path: Path) -> None:
    broker = make_broker(tmp_path / "state.json")
    order = await broker.place_order(
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.1"),
        mark_price=Decimal("50000"),
    )

    with pytest.raises(PaperOrderRejected, match="only open"):
        await broker.cancel_order(order.order_id)


async def test_duplicate_client_order_id_reuses_existing_order(tmp_path: Path) -> None:
    broker = make_broker(tmp_path / "state.json")
    first = await broker.place_order(
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.1"),
        mark_price=Decimal("50000"),
        client_order_id="same-id",
    )
    second = await broker.place_order(
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.2"),
        mark_price=Decimal("50000"),
        client_order_id="same-id",
    )
    account = await broker.get_balance()

    assert second == first
    assert len(account.orders) == 1
    assert account.base_balance == Decimal("0.1")


async def test_concurrent_duplicate_client_order_id_reuses_one_order(
    tmp_path: Path,
) -> None:
    broker = make_broker(tmp_path / "state.json")

    first, second = await asyncio.gather(
        broker.place_order(
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=Decimal("0.1"),
            mark_price=Decimal("50000"),
            client_order_id="same-concurrent-id",
        ),
        broker.place_order(
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=Decimal("0.2"),
            mark_price=Decimal("50000"),
            client_order_id="same-concurrent-id",
        ),
    )
    account = await broker.get_balance()

    assert second == first
    assert len(account.orders) == 1
    assert account.base_balance == Decimal("0.1")


async def test_state_persists_across_restart(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    broker = make_broker(path)
    await broker.place_order(
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.1"),
        mark_price=Decimal("50000"),
    )

    restarted = make_broker(path)
    account = await restarted.get_balance()

    assert account.quote_balance == Decimal("4992.49750000")
    assert account.base_balance == Decimal("0.1")
    assert len(account.orders) == 1


async def test_reading_missing_paper_state_does_not_create_state_file(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    broker = make_broker(path)

    account = await broker.get_balance()

    assert account.quote_balance == Decimal("10000")
    assert not path.exists()


def override_paper_broker(app: FastAPI, broker: PaperBroker) -> None:
    app.dependency_overrides[get_paper_broker] = lambda: broker
    app.dependency_overrides[require_operator_auth] = lambda: None


async def test_paper_api_account_orders_and_reset_are_dependency_injectable(tmp_path: Path) -> None:
    app = create_app()
    broker = make_broker(tmp_path / "state.json")
    override_paper_broker(app, broker)
    await broker.place_order(
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.1"),
        mark_price=Decimal("50000"),
    )
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        account_response = await client.get("/api/v1/paper/account")
        orders_response = await client.get("/api/v1/paper/orders")
        reset_response = await client.post("/api/v1/paper/reset")

    assert account_response.status_code == 200
    assert account_response.json()["position"]["quantity"] == "0.1"
    assert orders_response.status_code == 200
    assert len(orders_response.json()) == 1
    assert reset_response.status_code == 200
    assert reset_response.json()["quote_balance"] == "10000"
    assert reset_response.json()["position"]["quantity"] == "0"


async def test_paper_api_rejects_when_execution_mode_is_not_paper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EXECUTION_MODE", "backtest")
    get_settings.cache_clear()
    app = create_app()
    transport = ASGITransport(app=app)

    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            account_response = await client.get("/api/v1/paper/account")
            orders_response = await client.get("/api/v1/paper/orders")
            reset_response = await client.post("/api/v1/paper/reset")
    finally:
        get_settings.cache_clear()

    assert account_response.status_code == 403
    assert orders_response.status_code == 403
    assert reset_response.status_code == 403
