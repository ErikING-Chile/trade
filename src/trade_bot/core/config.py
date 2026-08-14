from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse

from pydantic import AliasChoices, BaseModel, Field, PrivateAttr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from trade_bot.core.timeframes import TRADING_TIMEFRAME_MODES, TimeframeMode

ExecutionMode = Literal["backtest", "paper", "testnet"]
MovingAverageType = Literal["SMA", "EMA"]
SetupTimeframe = Literal["4h", "1h", "5m"]
BINANCE_SPOT_TESTNET_BASE_URL = "https://testnet.binance.vision"


class MovingAverageSettings(BaseModel):
    type: MovingAverageType = "EMA"
    periods: tuple[int, int, int, int] = (10, 50, 150, 250)
    slope_lookback: int = 5

    @field_validator("type", mode="before")
    @classmethod
    def normalize_type(cls, value: str) -> str:
        return value.upper()

    @field_validator("periods")
    @classmethod
    def validate_periods(cls, value: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        if any(period <= 0 for period in value):
            msg = "moving average periods must be greater than zero"
            raise ValueError(msg)
        return value

    @field_validator("slope_lookback")
    @classmethod
    def validate_slope_lookback(cls, value: int) -> int:
        if value <= 0:
            msg = "slope_lookback must be greater than zero"
            raise ValueError(msg)
        return value


class DmiAdxSettings(BaseModel):
    adx_smoothing: int = 14
    di_length: int = 14
    key_level: float = 23.0

    @field_validator("adx_smoothing", "di_length")
    @classmethod
    def validate_positive_period(cls, value: int) -> int:
        if value <= 0:
            msg = "DMI/ADX periods must be greater than zero"
            raise ValueError(msg)
        return value


class SqueezeMomentumSettings(BaseModel):
    bb_length: int = 20
    bb_multiplier: float = 2.0
    kc_length: int = 20
    kc_multiplier: float = 1.5
    use_true_range: bool = True

    @field_validator("bb_length", "kc_length")
    @classmethod
    def validate_positive_length(cls, value: int) -> int:
        if value <= 0:
            msg = "squeeze momentum lengths must be greater than zero"
            raise ValueError(msg)
        return value

    @field_validator("bb_multiplier", "kc_multiplier")
    @classmethod
    def validate_positive_multiplier(cls, value: float) -> float:
        if value <= 0:
            msg = "squeeze momentum multipliers must be greater than zero"
            raise ValueError(msg)
        return value


class DowSettings(BaseModel):
    pivot_left: int = 3
    pivot_right: int = 3
    minimum_atr_distance: float = 0.5

    @field_validator("pivot_left", "pivot_right")
    @classmethod
    def validate_positive_pivot_window(cls, value: int) -> int:
        if value <= 0:
            msg = "pivot windows must be greater than zero"
            raise ValueError(msg)
        return value

    @field_validator("minimum_atr_distance")
    @classmethod
    def validate_non_negative_atr_distance(cls, value: float) -> float:
        if value < 0:
            msg = "minimum_atr_distance must be greater than or equal to zero"
            raise ValueError(msg)
        return value


class WyckoffSettings(BaseModel):
    enabled: bool = True
    minimum_range_bars: int = 20
    volume_average_length: int = 20
    distribution_block_threshold: int = 75

    @field_validator("minimum_range_bars", "volume_average_length")
    @classmethod
    def validate_positive_length(cls, value: int) -> int:
        if value <= 0:
            msg = "Wyckoff lengths must be greater than zero"
            raise ValueError(msg)
        return value

    @field_validator("distribution_block_threshold")
    @classmethod
    def validate_percentage_threshold(cls, value: int) -> int:
        if not 0 <= value <= 100:
            msg = "distribution_block_threshold must be between 0 and 100"
            raise ValueError(msg)
        return value


class ElliottSettings(BaseModel):
    enabled: bool = False


class RiskSettings(BaseModel):
    risk_per_trade: Decimal = Decimal("0.005")
    maximum_open_positions: int = 1
    maximum_daily_loss: Decimal = Decimal("0.015")
    maximum_weekly_loss: Decimal = Decimal("0.03")
    minimum_risk_reward: Decimal = Decimal("1.8")
    maximum_consecutive_losses: int = 3
    cooldown_bars_after_loss: int = 2

    @field_validator(
        "risk_per_trade", "maximum_daily_loss", "maximum_weekly_loss", "minimum_risk_reward"
    )
    @classmethod
    def validate_positive_decimal(cls, value: Decimal) -> Decimal:
        if value <= 0:
            msg = "risk decimal settings must be greater than zero"
            raise ValueError(msg)
        return value

    @field_validator("maximum_open_positions", "maximum_consecutive_losses")
    @classmethod
    def validate_positive_integer(cls, value: int) -> int:
        if value <= 0:
            msg = "risk integer settings must be greater than zero"
            raise ValueError(msg)
        return value

    @field_validator("cooldown_bars_after_loss")
    @classmethod
    def validate_non_negative_cooldown(cls, value: int) -> int:
        if value < 0:
            msg = "cooldown_bars_after_loss must be greater than or equal to zero"
            raise ValueError(msg)
        return value


class StopLossSettings(BaseModel):
    method: Literal["swing_atr"] = "swing_atr"
    atr_length: int = 14
    atr_buffer: Decimal = Decimal("0.25")

    @field_validator("atr_length")
    @classmethod
    def validate_positive_length(cls, value: int) -> int:
        if value <= 0:
            msg = "atr_length must be greater than zero"
            raise ValueError(msg)
        return value

    @field_validator("atr_buffer")
    @classmethod
    def validate_non_negative_buffer(cls, value: Decimal) -> Decimal:
        if value < 0:
            msg = "atr_buffer must be greater than or equal to zero"
            raise ValueError(msg)
        return value


class BacktestSettings(BaseModel):
    initial_balance: Decimal = Decimal("10000")
    quote_asset: str = "USDT"
    maker_fee: Decimal = Decimal("0.001")
    taker_fee: Decimal = Decimal("0.001")
    slippage_percentage: Decimal = Decimal("0.0005")

    @field_validator("initial_balance")
    @classmethod
    def validate_initial_balance(cls, value: Decimal) -> Decimal:
        if value <= 0:
            msg = "backtest initial_balance must be greater than zero"
            raise ValueError(msg)
        return value

    @field_validator("quote_asset")
    @classmethod
    def validate_quote_asset(cls, value: str) -> str:
        if not value:
            msg = "backtest quote_asset must not be empty"
            raise ValueError(msg)
        return value

    @field_validator("maker_fee", "taker_fee", "slippage_percentage")
    @classmethod
    def validate_non_negative_decimal(cls, value: Decimal) -> Decimal:
        if value < 0:
            msg = "backtest fees and slippage must be greater than or equal to zero"
            raise ValueError(msg)
        return value


class PaperTradingSettings(BaseModel):
    initial_balance: Decimal = Decimal("10000")
    quote_asset: str = "USDT"
    base_asset: str = "BTC"
    maker_fee: Decimal = Decimal("0.001")
    taker_fee: Decimal = Decimal("0.001")
    slippage_percentage: Decimal = Decimal("0.0005")
    state_file: str = "data/paper_state.json"
    minimum_notional: Decimal = Decimal("0")

    @field_validator("initial_balance")
    @classmethod
    def validate_initial_balance(cls, value: Decimal) -> Decimal:
        if value <= 0:
            msg = "paper trading initial_balance must be greater than zero"
            raise ValueError(msg)
        return value

    @field_validator("quote_asset", "base_asset", "state_file")
    @classmethod
    def validate_non_empty_string(cls, value: str) -> str:
        if not value:
            msg = "paper trading string settings must not be empty"
            raise ValueError(msg)
        return value

    @field_validator("maker_fee", "taker_fee", "slippage_percentage", "minimum_notional")
    @classmethod
    def validate_non_negative_decimal(cls, value: Decimal) -> Decimal:
        if value < 0:
            msg = "paper trading fees, slippage, and minimum_notional must be non-negative"
            raise ValueError(msg)
        return value


class TestnetAdapterSettings(BaseModel):
    adapter_name: Literal["binance_spot_testnet"] = "binance_spot_testnet"
    adapter_enabled: bool = False
    runtime_exchange_enabled: bool = False


class TestnetExecutionSettings(BaseModel):
    """Kill-switch for real testnet order execution and readiness reports (D1).

    ``enabled`` is a NECESSARY condition for the manual testnet order runtime:
    while False, placement, preview, lookup, and cancellation are blocked with
    an explicit audited reason even when every other gate passes. Defaults to
    ``enabled=False``, preserving the hard-disabled behavior. Enabling alone is
    NOT sufficient: the whole Settings object must also run in testnet mode
    against the exact bounded spot testnet base URL (checked by Settings), the
    manual testnet order runtime must be enabled, and the human approval gates
    must be satisfied at request time.
    """

    enabled: bool = False


class ReadOnlyConnectivityRuntimeSettings(BaseModel):
    enabled: bool = False
    available_operations: tuple[str, ...] = ("ping", "server_time", "exchange_info")
    timeout_seconds: float = 2.0
    minimum_interval_seconds: float = 30.0

    @field_validator("available_operations")
    @classmethod
    def validate_available_operations(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if tuple(value) != ("ping", "server_time", "exchange_info"):
            msg = (
                "read-only connectivity available_operations is fixed to ping, server_time, "
                "and exchange_info in Phase 28"
            )
            raise ValueError(msg)
        return value

    @field_validator("timeout_seconds")
    @classmethod
    def validate_timeout_seconds(cls, value: float) -> float:
        if not 0 < value <= 5:
            msg = "read-only connectivity timeout_seconds must be greater than 0 and at most 5"
            raise ValueError(msg)
        return value

    @field_validator("minimum_interval_seconds")
    @classmethod
    def validate_minimum_interval_seconds(cls, value: float) -> float:
        if not 1 <= value <= 300:
            msg = (
                "read-only connectivity minimum_interval_seconds must be at least 1 and at most 300"
            )
            raise ValueError(msg)
        return value


class AuthenticatedReadOnlyRuntimeSettings(BaseModel):
    enabled: bool = False
    available_operations: tuple[str, ...] = ("account_snapshot",)
    timeout_seconds: float = 2.0
    minimum_interval_seconds: float = 60.0
    recv_window_ms: int = 5000

    @field_validator("available_operations")
    @classmethod
    def validate_available_operations(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if tuple(value) != ("account_snapshot",):
            msg = (
                "authenticated read-only available_operations is fixed to account_snapshot in "
                "Phase 36"
            )
            raise ValueError(msg)
        return value

    @field_validator("timeout_seconds")
    @classmethod
    def validate_timeout_seconds(cls, value: float) -> float:
        if not 0 < value <= 5:
            msg = (
                "authenticated read-only timeout_seconds must be greater than 0 and at most 5"
            )
            raise ValueError(msg)
        return value

    @field_validator("minimum_interval_seconds")
    @classmethod
    def validate_minimum_interval_seconds(cls, value: float) -> float:
        if not 1 <= value <= 300:
            msg = (
                "authenticated read-only minimum_interval_seconds must be at least 1 and at most "
                "300"
            )
            raise ValueError(msg)
        return value

    @field_validator("recv_window_ms")
    @classmethod
    def validate_recv_window_ms(cls, value: int) -> int:
        if not 1 <= value <= 5000:
            msg = "authenticated read-only recv_window_ms must be at least 1 and at most 5000"
            raise ValueError(msg)
        return value


class ManualTestnetOrderRuntimeSettings(BaseModel):
    enabled: bool = False
    available_operations: tuple[str, ...] = (
        "manual_limit_buy_preview",
        "manual_limit_buy_place",
        "manual_order_status_fetch",
        "manual_open_orders_list",
        "manual_order_cancel",
    )
    timeout_seconds: float = 2.0
    minimum_interval_seconds: float = 120.0
    recv_window_ms: int = 3000

    @field_validator("available_operations")
    @classmethod
    def validate_available_operations(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if tuple(value) != (
            "manual_limit_buy_preview",
            "manual_limit_buy_place",
            "manual_order_status_fetch",
            "manual_open_orders_list",
            "manual_order_cancel",
        ):
            msg = (
                "manual testnet order available_operations is fixed to manual_limit_buy_preview "
                "manual_limit_buy_place, manual_order_status_fetch, "
                "manual_open_orders_list, and manual_order_cancel in Phase 40"
            )
            raise ValueError(msg)
        return value

    @field_validator("timeout_seconds")
    @classmethod
    def validate_timeout_seconds(cls, value: float) -> float:
        if not 0 < value <= 5:
            msg = "manual testnet order timeout_seconds must be greater than 0 and at most 5"
            raise ValueError(msg)
        return value

    @field_validator("minimum_interval_seconds")
    @classmethod
    def validate_minimum_interval_seconds(cls, value: float) -> float:
        if not 1 <= value <= 600:
            msg = (
                "manual testnet order minimum_interval_seconds must be at least 1 and at most 600"
            )
            raise ValueError(msg)
        return value

    @field_validator("recv_window_ms")
    @classmethod
    def validate_recv_window_ms(cls, value: int) -> int:
        if not 1 <= value <= 5000:
            msg = "manual testnet order recv_window_ms must be at least 1 and at most 5000"
            raise ValueError(msg)
        return value


class TradingSettings(BaseModel):
    setup_timeframe: SetupTimeframe = "5m"


class MarketDataRuntimeSettings(BaseModel):
    enabled: bool = False
    available_operations: tuple[str, ...] | None = None
    symbol: str = "BTCUSDT"
    kline_limit: int = 300
    minimum_klines: int = 250
    context_minimum_klines: int | None = None
    timeout_seconds: float = 2.0
    minimum_interval_seconds: float = 60.0

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        if value != "BTCUSDT":
            msg = "market data runtime symbol is fixed to BTCUSDT in Phase 43"
            raise ValueError(msg)
        return value

    @field_validator("kline_limit")
    @classmethod
    def validate_kline_limit(cls, value: int) -> int:
        if not 250 <= value <= 1000:
            msg = "market data runtime kline_limit must be at least 250 and at most 1000"
            raise ValueError(msg)
        return value

    @field_validator("minimum_klines")
    @classmethod
    def validate_minimum_klines(cls, value: int) -> int:
        if not 20 <= value <= 1000:
            msg = "market data runtime minimum_klines must be at least 20 and at most 1000"
            raise ValueError(msg)
        return value

    @field_validator("context_minimum_klines")
    @classmethod
    def validate_context_minimum_klines(cls, value: int | None) -> int | None:
        if value is not None and not 20 <= value <= 1000:
            msg = (
                "market data runtime context_minimum_klines must be at least 20 and at most "
                "1000 when set"
            )
            raise ValueError(msg)
        return value

    def resolved_minimum_klines(self, mode: TimeframeMode, *, operation: str) -> int | None:
        """Per-slot fetch floor (D8): mode default unless explicitly overridden.

        The context slot floor is ``None`` in 4h mode, which disables the
        minimum-klines reject so a young 1d testnet feed degrades instead of
        failing closed.
        """
        if operation == mode.context_operation:
            if self.context_minimum_klines is not None:
                return self.context_minimum_klines
            return mode.context_minimum_klines
        if "minimum_klines" in self.model_fields_set:
            return self.minimum_klines
        return mode.setup_warmup_floor

    @field_validator("timeout_seconds")
    @classmethod
    def validate_timeout_seconds(cls, value: float) -> float:
        if not 0 < value <= 5:
            msg = "market data runtime timeout_seconds must be greater than 0 and at most 5"
            raise ValueError(msg)
        return value

    @field_validator("minimum_interval_seconds")
    @classmethod
    def validate_minimum_interval_seconds(cls, value: float) -> float:
        if not 1 <= value <= 600:
            msg = (
                "market data runtime minimum_interval_seconds must be at least 1 and at most 600"
            )
            raise ValueError(msg)
        return value


class SnapshotBuilderSettings(BaseModel):
    warmup_closed_candles: int = 250
    context_warmup_closed_candles: int | None = None

    @field_validator("warmup_closed_candles")
    @classmethod
    def validate_warmup_closed_candles(cls, value: int) -> int:
        if not 20 <= value <= 1000:
            msg = (
                "snapshot builder warmup_closed_candles must be at least 20 and at most 1000; "
                "the slowest indicator engine that fits the closed-candle window is computed "
                "and any shortfall is recorded in the warmup_shortfall audit (SB-4)"
            )
            raise ValueError(msg)
        return value

    @field_validator("context_warmup_closed_candles")
    @classmethod
    def validate_context_warmup_closed_candles(cls, value: int | None) -> int | None:
        if value is not None and not 20 <= value <= 1000:
            msg = (
                "snapshot builder context_warmup_closed_candles must be at least 20 and at most "
                "1000 when set"
            )
            raise ValueError(msg)
        return value

    def resolved_setup_warmup(self, mode: TimeframeMode) -> int:
        """Setup-slot warmup floor (D8): explicit override wins, else mode default."""
        if "warmup_closed_candles" in self.model_fields_set:
            return self.warmup_closed_candles
        return mode.setup_warmup_floor or self.warmup_closed_candles

    def resolved_context_warmup(self, mode: TimeframeMode) -> int | None:
        """Context-slot warmup floor (D8): explicit override wins, else mode default.

        ``None`` in 4h mode signals graceful degradation instead of SB-2 rejection.
        """
        if self.context_warmup_closed_candles is not None:
            return self.context_warmup_closed_candles
        return mode.context_warmup_floor


class AutopilotSettings(BaseModel):
    enabled: bool = False
    available_operations: tuple[str, ...] = (
        "autopilot_order_place",
        "autopilot_order_sell",
    )
    candle_interval: SetupTimeframe = "5m"
    poll_interval_seconds: float = 60.0
    timeout_seconds: float = 2.0
    minimum_interval_seconds: float = 120.0
    recv_window_ms: int = 3000
    max_consecutive_losses: int = 3
    max_placement_failures: int = 3

    @field_validator("available_operations")
    @classmethod
    def validate_available_operations(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if tuple(value) != ("autopilot_order_place", "autopilot_order_sell"):
            msg = (
                "autopilot available_operations is fixed to autopilot_order_place and "
                "autopilot_order_sell in Phase 44"
            )
            raise ValueError(msg)
        return value

    @field_validator("poll_interval_seconds")
    @classmethod
    def validate_poll_interval_seconds(cls, value: float) -> float:
        if value <= 0:
            msg = "autopilot poll_interval_seconds must be greater than 0"
            raise ValueError(msg)
        return value

    @field_validator("timeout_seconds")
    @classmethod
    def validate_timeout_seconds(cls, value: float) -> float:
        if not 0 < value <= 5:
            msg = "autopilot timeout_seconds must be greater than 0 and at most 5"
            raise ValueError(msg)
        return value

    @field_validator("minimum_interval_seconds")
    @classmethod
    def validate_minimum_interval_seconds(cls, value: float) -> float:
        if not 1 <= value <= 600:
            msg = "autopilot minimum_interval_seconds must be at least 1 and at most 600"
            raise ValueError(msg)
        return value

    @field_validator("recv_window_ms")
    @classmethod
    def validate_recv_window_ms(cls, value: int) -> int:
        if not 1 <= value <= 5000:
            msg = "autopilot recv_window_ms must be at least 1 and at most 5000"
            raise ValueError(msg)
        return value

    @field_validator("max_consecutive_losses")
    @classmethod
    def validate_max_consecutive_losses(cls, value: int) -> int:
        if value < 1:
            msg = "autopilot max_consecutive_losses must be at least 1"
            raise ValueError(msg)
        return value

    @field_validator("max_placement_failures")
    @classmethod
    def validate_max_placement_failures(cls, value: int) -> int:
        if value < 1:
            msg = "autopilot max_placement_failures must be at least 1"
            raise ValueError(msg)
        return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", env_nested_delimiter="__", extra="ignore"
    )

    app_name: str = "trade-bot"
    app_env: str = "local"
    execution_mode: ExecutionMode = "backtest"
    database_url: str = "postgresql+asyncpg://localhost:5432/trade_bot"
    binance_api_key: str = Field(default="", repr=False)
    binance_api_secret: str = Field(default="", repr=False)
    testnet_api_key: str = Field(
        default="",
        repr=False,
        validation_alias=AliasChoices("BINANCE_TESTNET_API_KEY", "testnet_api_key"),
    )
    testnet_api_secret: str = Field(
        default="",
        repr=False,
        validation_alias=AliasChoices("BINANCE_TESTNET_API_SECRET", "testnet_api_secret"),
    )
    binance_base_url: str = BINANCE_SPOT_TESTNET_BASE_URL
    operator_token: str = Field(default="", repr=False)
    run_records_file: str = "data/run_records.json"
    operator_approvals_file: str = "data/operator_approvals.json"
    artifact_reviews_file: str = "data/artifact_reviews.json"
    operational_pause_file: str = "data/operational_pause.json"
    read_only_connectivity_audit_file: str = "data/read_only_connectivity_audit.json"
    market_data_audit_file: str = "data/market_data_audit.jsonl"
    snapshot_builder_audit_file: str = "data/snapshot_builder_audit.jsonl"
    authenticated_read_only_audit_file: str = "data/authenticated_read_only_audit.jsonl"
    autopilot_audit_file: str = "data/autopilot_audit.jsonl"
    autopilot_state_file: str = "data/autopilot_state.json"
    moving_averages: MovingAverageSettings = Field(default_factory=MovingAverageSettings)
    dmi_adx: DmiAdxSettings = Field(default_factory=DmiAdxSettings)
    squeeze_momentum: SqueezeMomentumSettings = Field(default_factory=SqueezeMomentumSettings)
    dow: DowSettings = Field(default_factory=DowSettings)
    wyckoff: WyckoffSettings = Field(default_factory=WyckoffSettings)
    elliott: ElliottSettings = Field(default_factory=ElliottSettings)
    risk: RiskSettings = Field(default_factory=RiskSettings)
    stop_loss: StopLossSettings = Field(default_factory=StopLossSettings)
    backtest: BacktestSettings = Field(default_factory=BacktestSettings)
    paper_trading: PaperTradingSettings = Field(default_factory=PaperTradingSettings)
    testnet_adapter: TestnetAdapterSettings = Field(default_factory=TestnetAdapterSettings)
    testnet_execution: TestnetExecutionSettings = Field(default_factory=TestnetExecutionSettings)
    read_only_connectivity_runtime: ReadOnlyConnectivityRuntimeSettings = Field(
        default_factory=ReadOnlyConnectivityRuntimeSettings
    )
    authenticated_read_only_runtime: AuthenticatedReadOnlyRuntimeSettings = Field(
        default_factory=AuthenticatedReadOnlyRuntimeSettings
    )
    manual_testnet_order_runtime: ManualTestnetOrderRuntimeSettings = Field(
        default_factory=ManualTestnetOrderRuntimeSettings
    )
    market_data_runtime: MarketDataRuntimeSettings = Field(
        default_factory=MarketDataRuntimeSettings
    )
    snapshot_builder: SnapshotBuilderSettings = Field(
        default_factory=SnapshotBuilderSettings
    )
    autopilot: AutopilotSettings = Field(default_factory=AutopilotSettings)
    trading: TradingSettings = Field(default_factory=TradingSettings)

    _derived_setup_timeframe: SetupTimeframe = PrivateAttr(default="5m")

    @field_validator("operator_token")
    @classmethod
    def validate_operator_token_strength(cls, value: str) -> str:
        if value == "":
            return value
        if not _is_strong_operator_token(value):
            msg = (
                "operator_token must be at least 32 ASCII characters, include mixed "
                "character classes, contain no whitespace, and not be a placeholder"
            )
            raise ValueError(msg)
        return value

    @field_validator("binance_base_url")
    @classmethod
    def validate_binance_base_url(cls, value: str) -> str:
        return normalize_binance_spot_testnet_base_url(value)

    @model_validator(mode="after")
    def validate_production_safety(self) -> Settings:
        if self.app_env.lower() in {"prod", "production"} and not self.operator_token:
            msg = "production app_env requires a strong operator_token"
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def validate_trading_mode_consistency(self) -> Settings:
        """Resolve the active mode (D3) and enforce mode/interval/allowlist consistency.

        D3: an explicitly set legacy ``candle_interval`` derives the mode when
        ``setup_timeframe`` is unset; when both are explicitly set they must
        agree. D4: an explicit market-data allowlist must equal the active mode
        pair; otherwise the pair is mode-derived.
        """
        candle_explicit = "candle_interval" in self.autopilot.model_fields_set
        setup_explicit = "setup_timeframe" in self.trading.model_fields_set
        if not setup_explicit and candle_explicit:
            derived: SetupTimeframe = self.autopilot.candle_interval
        else:
            derived = self.trading.setup_timeframe
            if candle_explicit and self.autopilot.candle_interval != derived:
                msg = (
                    "autopilot.candle_interval must equal trading.setup_timeframe when "
                    "both are set explicitly"
                )
                raise ValueError(msg)
        self._derived_setup_timeframe = derived
        mode = TRADING_TIMEFRAME_MODES[derived]
        if "candle_interval" not in self.autopilot.model_fields_set:
            self.autopilot = self.autopilot.model_copy(
                update={"candle_interval": derived}
            )
        allowlist_explicit = (
            "available_operations" in self.market_data_runtime.model_fields_set
        )
        if not allowlist_explicit:
            self.market_data_runtime = self.market_data_runtime.model_copy(
                update={
                    "available_operations": (mode.setup_operation, mode.context_operation)
                }
            )
        elif tuple(self.market_data_runtime.available_operations or ()) != (
            mode.setup_operation,
            mode.context_operation,
        ):
            msg = (
                "market data runtime available_operations must equal the active mode "
                f"pair {mode.setup_operation!r}/{mode.context_operation!r}"
            )
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def validate_testnet_execution_enablement(self) -> Settings:
        """Gate testnet execution enablement (D1): testnet mode + bounded base URL."""
        if not self.testnet_execution.enabled:
            return self
        if self.execution_mode != "testnet":
            msg = (
                "testnet_execution.enabled requires EXECUTION_MODE=testnet before "
                "real testnet order execution is allowed"
            )
            raise ValueError(msg)
        if self.binance_base_url != BINANCE_SPOT_TESTNET_BASE_URL:
            msg = (
                "testnet_execution.enabled requires the exact bounded Binance spot "
                "testnet base URL"
            )
            raise ValueError(msg)
        return self

    @property
    def trading_mode(self) -> TimeframeMode:
        return TRADING_TIMEFRAME_MODES[self._derived_setup_timeframe]


def _is_strong_operator_token(value: str) -> bool:
    if len(value) < 32 or not value.isascii() or any(character.isspace() for character in value):
        return False
    normalized = value.lower()
    placeholder_terms = (
        "32-plus",
        "changeme",
        "example",
        "generate",
        "placeholder",
        "random",
        "replace",
        "secret",
    )
    if any(term in normalized for term in placeholder_terms):
        return False
    classes = sum(
        (
            any(character.islower() for character in value),
            any(character.isupper() for character in value),
            any(character.isdigit() for character in value),
            any(not character.isalnum() for character in value),
        )
    )
    return classes >= 3


def normalize_binance_spot_testnet_base_url(value: str) -> str:
    parsed = urlparse(value)
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.hostname != "testnet.binance.vision"
        or parsed.port is not None
        or parsed.path not in ("", "/")
        or parsed.params != ""
        or parsed.query != ""
        or parsed.fragment != ""
    ):
        msg = (
            "binance_base_url must be the exact Phase 27 Binance spot testnet base "
            "https://testnet.binance.vision"
        )
        raise ValueError(msg)
    return BINANCE_SPOT_TESTNET_BASE_URL


@lru_cache
def get_settings() -> Settings:
    return Settings()
