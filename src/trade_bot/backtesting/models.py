from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum


class OrderSide(StrEnum):
    BUY = "buy"
    SELL = "sell"


class OrderType(StrEnum):
    MARKET = "market"
    STOP = "stop"


class IntentType(StrEnum):
    HOLD = "hold"
    ENTER_LONG = "enter_long"
    EXIT_LONG = "exit_long"


@dataclass(frozen=True)
class Candle:
    open_time: datetime
    close_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal = Decimal("0")
    closed: bool = True

    def __post_init__(self) -> None:
        if self.close_time <= self.open_time:
            msg = "close_time must be after open_time"
            raise ValueError(msg)
        if min(self.open, self.high, self.low, self.close) <= 0:
            msg = "OHLC prices must be greater than zero"
            raise ValueError(msg)
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close):
            msg = "high/low must contain open and close"
            raise ValueError(msg)
        if self.volume < 0:
            msg = "volume must be greater than or equal to zero"
            raise ValueError(msg)


@dataclass(frozen=True)
class BacktestConfig:
    initial_balance: Decimal = Decimal("10000")
    quote_asset: str = "USDT"
    base_asset: str = "BTC"
    maker_fee: Decimal = Decimal("0.001")
    taker_fee: Decimal = Decimal("0.001")
    slippage_percentage: Decimal = Decimal("0.0005")

    def __post_init__(self) -> None:
        if self.initial_balance <= 0:
            msg = "initial_balance must be greater than zero"
            raise ValueError(msg)
        if not self.quote_asset:
            msg = "quote_asset must not be empty"
            raise ValueError(msg)
        if not self.base_asset:
            msg = "base_asset must not be empty"
            raise ValueError(msg)
        for value in (self.maker_fee, self.taker_fee, self.slippage_percentage):
            if value < 0:
                msg = "fees and slippage must be greater than or equal to zero"
                raise ValueError(msg)


@dataclass(frozen=True)
class StrategyIntent:
    intent_type: IntentType = IntentType.HOLD
    fraction: Decimal = Decimal("1")
    stop_loss: Decimal | None = None
    reason: str = ""

    @classmethod
    def hold(cls, reason: str = "") -> StrategyIntent:
        return cls(intent_type=IntentType.HOLD, reason=reason)

    @classmethod
    def enter_long(
        cls, *, fraction: Decimal = Decimal("1"), stop_loss: Decimal | None = None, reason: str = ""
    ) -> StrategyIntent:
        return cls(
            intent_type=IntentType.ENTER_LONG,
            fraction=fraction,
            stop_loss=stop_loss,
            reason=reason,
        )

    @classmethod
    def exit_long(cls, reason: str = "") -> StrategyIntent:
        return cls(intent_type=IntentType.EXIT_LONG, reason=reason)

    def __post_init__(self) -> None:
        if not Decimal("0") < self.fraction <= Decimal("1"):
            msg = "fraction must be greater than zero and less than or equal to one"
            raise ValueError(msg)
        if self.stop_loss is not None and self.stop_loss <= 0:
            msg = "stop_loss must be greater than zero"
            raise ValueError(msg)


@dataclass(frozen=True)
class Position:
    quantity: Decimal
    entry_price: Decimal
    entry_time: datetime
    stop_loss: Decimal | None = None

    @property
    def is_open(self) -> bool:
        return self.quantity > 0


@dataclass(frozen=True)
class BacktestOrder:
    side: OrderSide
    order_type: OrderType
    candle_time: datetime
    requested_price: Decimal
    fill_price: Decimal
    quantity: Decimal
    gross_value: Decimal
    fee: Decimal
    reason: str


@dataclass(frozen=True)
class BacktestTrade:
    entry_time: datetime
    exit_time: datetime
    quantity: Decimal
    entry_price: Decimal
    exit_price: Decimal
    gross_entry_value: Decimal
    gross_exit_value: Decimal
    entry_fee: Decimal
    exit_fee: Decimal
    gross_pnl: Decimal
    net_pnl: Decimal
    return_percentage: Decimal
    exit_reason: str

    @property
    def fees(self) -> Decimal:
        return self.entry_fee + self.exit_fee

    @property
    def is_win(self) -> bool:
        return self.net_pnl > 0


@dataclass(frozen=True)
class BacktestContext:
    current_index: int
    history: tuple[Candle, ...]
    position: Position | None
    cash: Decimal
    asset_quantity: Decimal

    @property
    def candle(self) -> Candle:
        return self.history[-1]


StrategyCallback = Callable[[BacktestContext], StrategyIntent]


@dataclass(frozen=True)
class BacktestResult:
    config: BacktestConfig
    candles: tuple[Candle, ...]
    orders: tuple[BacktestOrder, ...]
    trades: tuple[BacktestTrade, ...]
    equity_curve: tuple[Decimal, ...]
    cash: Decimal
    asset_quantity: Decimal
    final_equity: Decimal
    metrics: dict[str, int | float | str]
    benchmarks: dict[str, dict[str, int | float | str]] = field(default_factory=dict)
