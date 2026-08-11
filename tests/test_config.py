from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from trade_bot.core.config import Settings


def test_default_execution_mode_is_backtest() -> None:
    settings = Settings()

    assert settings.execution_mode == "backtest"


@pytest.mark.parametrize("execution_mode", ["backtest", "paper", "testnet"])
def test_allowed_execution_modes(execution_mode: str) -> None:
    settings = Settings(execution_mode=execution_mode)

    assert settings.execution_mode == execution_mode


@pytest.mark.parametrize("execution_mode", ["live", "real"])
def test_live_and_real_execution_modes_are_rejected(execution_mode: str) -> None:
    with pytest.raises(ValidationError):
        Settings(execution_mode=execution_mode)


def test_binance_values_are_safe_placeholders() -> None:
    settings = Settings()

    assert settings.binance_api_key == ""
    assert settings.binance_api_secret == ""
    assert settings.binance_base_url == "https://testnet.binance.vision"


def test_testnet_adapter_settings_are_hard_disabled() -> None:
    settings = Settings()

    assert settings.testnet_adapter.adapter_name == "binance_spot_testnet"
    assert settings.testnet_adapter.adapter_enabled is False
    assert settings.testnet_adapter.runtime_exchange_enabled is False

    with pytest.raises(ValidationError):
        Settings(testnet_adapter={"adapter_enabled": True})

    with pytest.raises(ValidationError):
        Settings(testnet_adapter={"runtime_exchange_enabled": True})


def test_read_only_connectivity_runtime_defaults_include_exchange_info(
) -> None:
    settings = Settings()

    assert settings.read_only_connectivity_runtime.enabled is False
    assert settings.read_only_connectivity_runtime.available_operations == (
        "ping",
        "server_time",
        "exchange_info",
    )
    assert settings.read_only_connectivity_runtime.timeout_seconds == 2.0
    assert settings.read_only_connectivity_runtime.minimum_interval_seconds == 30.0


def test_read_only_connectivity_runtime_rejects_unsafe_timeout_and_interval() -> None:
    with pytest.raises(ValidationError):
        Settings(read_only_connectivity_runtime={"timeout_seconds": 0})

    with pytest.raises(ValidationError):
        Settings(read_only_connectivity_runtime={"timeout_seconds": 6})

    with pytest.raises(ValidationError):
        Settings(read_only_connectivity_runtime={"minimum_interval_seconds": 0.5})

    with pytest.raises(ValidationError):
        Settings(read_only_connectivity_runtime={"available_operations": ("ping",)})


def test_authenticated_read_only_runtime_defaults_are_single_operation_and_disabled() -> None:
    settings = Settings()

    assert settings.authenticated_read_only_runtime.enabled is False
    assert settings.authenticated_read_only_runtime.available_operations == ("account_snapshot",)
    assert settings.authenticated_read_only_runtime.timeout_seconds == 2.0
    assert settings.authenticated_read_only_runtime.minimum_interval_seconds == 60.0
    assert settings.authenticated_read_only_runtime.recv_window_ms == 5000


def test_authenticated_read_only_runtime_rejects_surface_expansion_and_unsafe_limits() -> None:
    with pytest.raises(ValidationError):
        Settings(
            authenticated_read_only_runtime={
                "available_operations": ("account_snapshot", "orders")
            }
        )

    with pytest.raises(ValidationError):
        Settings(authenticated_read_only_runtime={"timeout_seconds": 0})

    with pytest.raises(ValidationError):
        Settings(authenticated_read_only_runtime={"timeout_seconds": 6})

    with pytest.raises(ValidationError):
        Settings(authenticated_read_only_runtime={"minimum_interval_seconds": 0.5})

    with pytest.raises(ValidationError):
        Settings(authenticated_read_only_runtime={"recv_window_ms": 6000})


def test_manual_testnet_order_runtime_defaults_are_fixed_and_disabled() -> None:
    settings = Settings()

    assert settings.manual_testnet_order_runtime.enabled is False
    assert settings.manual_testnet_order_runtime.available_operations == (
        "manual_limit_buy_preview",
        "manual_limit_buy_place",
        "manual_order_status_fetch",
        "manual_open_orders_list",
        "manual_order_cancel",
    )
    assert settings.manual_testnet_order_runtime.timeout_seconds == 2.0
    assert settings.manual_testnet_order_runtime.minimum_interval_seconds == 120.0
    assert settings.manual_testnet_order_runtime.recv_window_ms == 3000


def test_manual_testnet_order_runtime_rejects_surface_expansion_and_unsafe_limits() -> None:
    with pytest.raises(ValidationError):
        Settings(
            manual_testnet_order_runtime={"available_operations": ("manual_limit_buy_place",)}
        )

    with pytest.raises(ValidationError):
        Settings(manual_testnet_order_runtime={"timeout_seconds": 0})

    with pytest.raises(ValidationError):
        Settings(manual_testnet_order_runtime={"timeout_seconds": 6})

    with pytest.raises(ValidationError):
        Settings(manual_testnet_order_runtime={"minimum_interval_seconds": 601})

    with pytest.raises(ValidationError):
        Settings(manual_testnet_order_runtime={"recv_window_ms": 6000})


@pytest.mark.parametrize(
    "binance_base_url",
    [
        "http://testnet.binance.vision",
        "https://testnet.binance.vision/api",
        "https://testnet.binance.vision?scope=expanded",
        "https://testnet.binance.vision#fragment",
        "https://testnet.binance.vision:9443",
        "https://api.binance.com",
    ],
)
def test_binance_base_url_must_remain_exact_bounded_testnet_base(binance_base_url: str) -> None:
    with pytest.raises(ValidationError):
        Settings(binance_base_url=binance_base_url)


def test_binance_base_url_allows_the_exact_bounded_testnet_base() -> None:
    settings = Settings(binance_base_url="https://testnet.binance.vision/")

    assert settings.binance_base_url == "https://testnet.binance.vision"


def test_operator_token_is_empty_by_default() -> None:
    settings = Settings()

    assert settings.operator_token == ""


def test_configured_operator_token_must_be_strong() -> None:
    with pytest.raises(ValidationError):
        Settings(operator_token="local-token")

    with pytest.raises(ValidationError):
        Settings(operator_token="replace-with-local-dev-token")

    with pytest.raises(ValidationError):
        Settings(operator_token="generate-a-random-32-plus-char-token")

    settings = Settings(operator_token="Phase13OperatorToken-Strong-2026!")

    assert settings.operator_token == "Phase13OperatorToken-Strong-2026!"


def test_production_environment_requires_operator_token() -> None:
    with pytest.raises(ValidationError):
        Settings(app_env="production")

    settings = Settings(
        app_env="production",
        operator_token="Phase13OperatorToken-Strong-2026!",
    )

    assert settings.app_env == "production"


def test_default_indicator_settings_match_phase_2_spec() -> None:
    settings = Settings()

    assert settings.moving_averages.type == "EMA"
    assert settings.moving_averages.periods == (10, 50, 150, 250)
    assert settings.moving_averages.slope_lookback == 5
    assert settings.dmi_adx.adx_smoothing == 14
    assert settings.dmi_adx.di_length == 14
    assert settings.dmi_adx.key_level == 23.0
    assert settings.squeeze_momentum.bb_length == 20
    assert settings.squeeze_momentum.bb_multiplier == 2.0
    assert settings.squeeze_momentum.kc_length == 20
    assert settings.squeeze_momentum.kc_multiplier == 1.5
    assert settings.squeeze_momentum.use_true_range is True


def test_default_market_structure_settings_match_phase_3_spec() -> None:
    settings = Settings()

    assert settings.dow.pivot_left == 3
    assert settings.dow.pivot_right == 3
    assert settings.dow.minimum_atr_distance == 0.5
    assert settings.wyckoff.enabled is True
    assert settings.wyckoff.minimum_range_bars == 20
    assert settings.wyckoff.volume_average_length == 20
    assert settings.wyckoff.distribution_block_threshold == 75
    assert settings.elliott.enabled is False


def test_default_strategy_risk_settings_match_phase_4_spec() -> None:
    settings = Settings()

    assert settings.risk.risk_per_trade == Decimal("0.005")
    assert settings.risk.maximum_open_positions == 1
    assert settings.risk.maximum_daily_loss == Decimal("0.015")
    assert settings.risk.maximum_weekly_loss == Decimal("0.03")
    assert settings.risk.minimum_risk_reward == Decimal("1.8")
    assert settings.risk.maximum_consecutive_losses == 3
    assert settings.risk.cooldown_bars_after_loss == 2
    assert settings.stop_loss.method == "swing_atr"
    assert settings.stop_loss.atr_length == 14
    assert settings.stop_loss.atr_buffer == Decimal("0.25")


def test_default_backtest_settings_match_phase_5_spec() -> None:
    settings = Settings()

    assert settings.backtest.initial_balance == Decimal("10000")
    assert settings.backtest.quote_asset == "USDT"
    assert settings.backtest.maker_fee == Decimal("0.001")
    assert settings.backtest.taker_fee == Decimal("0.001")
    assert settings.backtest.slippage_percentage == Decimal("0.0005")


def test_default_paper_trading_settings_match_phase_6_spec() -> None:
    settings = Settings()

    assert settings.paper_trading.initial_balance == Decimal("10000")
    assert settings.paper_trading.quote_asset == "USDT"
    assert settings.paper_trading.base_asset == "BTC"
    assert settings.paper_trading.maker_fee == Decimal("0.001")
    assert settings.paper_trading.taker_fee == Decimal("0.001")
    assert settings.paper_trading.slippage_percentage == Decimal("0.0005")
    assert settings.paper_trading.state_file == "data/paper_state.json"


@pytest.mark.parametrize("average_type", ["SMA", "EMA", "sma", "ema"])
def test_moving_average_type_accepts_sma_or_ema(average_type: str) -> None:
    settings = Settings(moving_averages={"type": average_type})

    assert settings.moving_averages.type == average_type.upper()


def test_invalid_indicator_periods_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(dmi_adx={"di_length": 0})

    with pytest.raises(ValidationError):
        Settings(squeeze_momentum={"bb_multiplier": -1.0})


def test_invalid_market_structure_settings_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(dow={"pivot_left": 0})

    with pytest.raises(ValidationError):
        Settings(dow={"minimum_atr_distance": -0.1})

    with pytest.raises(ValidationError):
        Settings(wyckoff={"distribution_block_threshold": 101})


def test_invalid_strategy_risk_settings_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(risk={"risk_per_trade": "0"})

    with pytest.raises(ValidationError):
        Settings(risk={"maximum_open_positions": 0})

    with pytest.raises(ValidationError):
        Settings(stop_loss={"atr_buffer": "-0.1"})


def test_invalid_backtest_settings_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(backtest={"initial_balance": "0"})

    with pytest.raises(ValidationError):
        Settings(backtest={"quote_asset": ""})

    with pytest.raises(ValidationError):
        Settings(backtest={"slippage_percentage": "-0.1"})


def test_invalid_paper_trading_settings_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(paper_trading={"initial_balance": "0"})

    with pytest.raises(ValidationError):
        Settings(paper_trading={"base_asset": ""})

    with pytest.raises(ValidationError):
        Settings(paper_trading={"taker_fee": "-0.1"})


# --- Slice S4: CFG-1 (T23) configurable self-stop thresholds ---


def test_autopilot_self_stop_thresholds_are_configurable() -> None:
    settings = Settings(
        execution_mode="testnet",
        autopilot={"max_consecutive_losses": 1, "max_placement_failures": 2},
    )

    assert settings.autopilot.max_consecutive_losses == 1
    assert settings.autopilot.max_placement_failures == 2


def test_autopilot_self_stop_threshold_defaults() -> None:
    settings = Settings(execution_mode="testnet", autopilot={"enabled": True})

    assert settings.autopilot.max_consecutive_losses == 3
    assert settings.autopilot.max_placement_failures == 3


# --- Slice S4: CFG-2 (T24) cadence anchors ---


def test_autopilot_cadence_anchors_are_configurable() -> None:
    settings = Settings(
        execution_mode="testnet",
        autopilot={
            "poll_interval_seconds": 30.0,
            "timeout_seconds": 1.5,
            "minimum_interval_seconds": 180.0,
            "recv_window_ms": 2500,
        },
    )

    assert settings.autopilot.poll_interval_seconds == 30.0
    assert settings.autopilot.timeout_seconds == 1.5
    assert settings.autopilot.minimum_interval_seconds == 180.0
    assert settings.autopilot.recv_window_ms == 2500


def test_autopilot_cadence_anchor_safe_defaults() -> None:
    settings = Settings(execution_mode="testnet", autopilot={"enabled": True})

    assert settings.autopilot.candle_interval == "1h"
    assert settings.autopilot.poll_interval_seconds == 60.0
    assert settings.autopilot.timeout_seconds == 2.0
    assert settings.autopilot.minimum_interval_seconds == 120.0
    assert settings.autopilot.recv_window_ms == 3000


@pytest.mark.parametrize(
    "autopilot",
    [
        {"timeout_seconds": 0},
        {"timeout_seconds": 6},
        {"minimum_interval_seconds": 0},
        {"minimum_interval_seconds": 601},
        {"recv_window_ms": 0},
        {"recv_window_ms": 5001},
    ],
)
def test_autopilot_invalid_cadence_values_are_rejected(autopilot: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        Settings(execution_mode="testnet", autopilot=autopilot)


def test_market_data_runtime_minimum_klines_floor_is_testnet_viable() -> None:
    settings = Settings(market_data_runtime={"minimum_klines": 30})

    assert settings.market_data_runtime.minimum_klines == 30

    with pytest.raises(ValidationError):
        Settings(market_data_runtime={"minimum_klines": 10})


def test_snapshot_builder_warmup_floor_is_testnet_viable() -> None:
    settings = Settings(snapshot_builder={"warmup_closed_candles": 30})

    assert settings.snapshot_builder.warmup_closed_candles == 30

    with pytest.raises(ValidationError):
        Settings(snapshot_builder={"warmup_closed_candles": 10})
