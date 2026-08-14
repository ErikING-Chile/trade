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


def test_testnet_adapter_settings_default_to_disabled_but_are_settable() -> None:
    settings = Settings()

    assert settings.testnet_adapter.adapter_name == "binance_spot_testnet"
    assert settings.testnet_adapter.adapter_enabled is False
    assert settings.testnet_adapter.runtime_exchange_enabled is False

    enabled = Settings(
        testnet_adapter={"adapter_enabled": True, "runtime_exchange_enabled": True}
    )

    assert enabled.testnet_adapter.adapter_enabled is True
    assert enabled.testnet_adapter.runtime_exchange_enabled is True


def test_testnet_execution_settings_default_to_disabled() -> None:
    from trade_bot.core.config import TestnetExecutionSettings

    standalone = TestnetExecutionSettings()

    assert standalone.enabled is False
    assert Settings().testnet_execution.enabled is False


def test_testnet_execution_enablement_requires_testnet_mode_and_bounded_url() -> None:
    with pytest.raises(ValidationError):
        Settings(testnet_execution={"enabled": True})

    enabled = Settings(execution_mode="testnet", testnet_execution={"enabled": True})

    assert enabled.testnet_execution.enabled is True
    assert enabled.binance_base_url == "https://testnet.binance.vision"


def test_testnet_credentials_default_to_empty_and_are_repr_hidden() -> None:
    settings = Settings()

    assert settings.testnet_api_key == ""
    assert settings.testnet_api_secret == ""

    hidden = Settings(
        testnet_api_key="sensitive-testnet-key-value",
        testnet_api_secret="sensitive-testnet-secret-value",
    )
    assert "sensitive-testnet-key-value" not in repr(hidden)
    assert "sensitive-testnet-secret-value" not in repr(hidden)


def test_testnet_credentials_env_override_uses_binance_testnet_env_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "env-testnet-key-value")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "env-testnet-secret-value")

    settings = Settings()

    assert settings.testnet_api_key == "env-testnet-key-value"
    assert settings.testnet_api_secret == "env-testnet-secret-value"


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

    assert settings.autopilot.candle_interval == "5m"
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


# --- Timeframe selector: TFS-01/02/03 (T3/T4, D2/D3/D8) ---


def test_default_boot_is_5m_setup_with_1h_context() -> None:
    settings = Settings()

    mode = settings.trading_mode
    assert mode.setup_timeframe == "5m"
    assert mode.context_timeframe == "1h"
    assert settings.autopilot.candle_interval == "5m"
    assert settings.market_data_runtime.available_operations == ("klines_5m", "klines_1h")


def test_explicit_setup_timeframe_derives_context_and_candle_interval() -> None:
    settings = Settings(trading={"setup_timeframe": "4h"})

    assert settings.trading_mode.setup_timeframe == "4h"
    assert settings.trading_mode.context_timeframe == "1d"
    assert settings.autopilot.candle_interval == "4h"
    assert settings.market_data_runtime.available_operations == ("klines_4h", "klines_1d")


def test_legacy_candle_interval_derives_mode_when_setup_timeframe_unset() -> None:
    settings = Settings(autopilot={"candle_interval": "1h"})

    assert settings.trading_mode.setup_timeframe == "1h"
    assert settings.trading_mode.context_timeframe == "4h"
    assert settings.autopilot.candle_interval == "1h"


def test_conflicting_setup_timeframe_and_candle_interval_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(
            trading={"setup_timeframe": "5m"},
            autopilot={"candle_interval": "1h"},
        )


def test_matching_explicit_setup_timeframe_and_candle_interval_are_accepted() -> None:
    settings = Settings(
        trading={"setup_timeframe": "5m"},
        autopilot={"candle_interval": "5m"},
    )

    assert settings.trading_mode.setup_timeframe == "5m"


def test_market_data_allowlist_accepts_the_active_mode_pair() -> None:
    settings = Settings(
        trading={"setup_timeframe": "1h"},
        market_data_runtime={"available_operations": ("klines_1h", "klines_4h")},
    )

    assert settings.market_data_runtime.available_operations == ("klines_1h", "klines_4h")


def test_market_data_allowlist_rejects_out_of_mode_operations() -> None:
    with pytest.raises(ValidationError):
        Settings(
            trading={"setup_timeframe": "1h"},
            market_data_runtime={"available_operations": ("klines_5m", "klines_1h")},
        )


def test_unsupported_setup_timeframe_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(trading={"setup_timeframe": "15m"})


def test_setup_timeframe_env_override_changes_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRADING__SETUP_TIMEFRAME", "4h")

    settings = Settings()

    assert settings.trading_mode.setup_timeframe == "4h"
    assert settings.trading_mode.context_timeframe == "1d"


def test_legacy_candle_interval_env_derives_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AUTOPILOT__CANDLE_INTERVAL", "1h")

    settings = Settings()

    assert settings.trading_mode.setup_timeframe == "1h"
    assert settings.trading_mode.context_timeframe == "4h"


def test_context_floor_env_overrides_are_optional_and_validated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SNAPSHOT_BUILDER__CONTEXT_WARMUP_CLOSED_CANDLES", "100")
    monkeypatch.setenv("MARKET_DATA_RUNTIME__CONTEXT_MINIMUM_KLINES", "80")

    settings = Settings()

    assert settings.snapshot_builder.context_warmup_closed_candles == 100
    assert settings.market_data_runtime.context_minimum_klines == 80

    with pytest.raises(ValidationError):
        Settings(snapshot_builder={"context_warmup_closed_candles": 10})

    with pytest.raises(ValidationError):
        Settings(market_data_runtime={"context_minimum_klines": 10})


def test_setup_slot_keeps_its_existing_env_floor_override() -> None:
    settings = Settings(
        snapshot_builder={"warmup_closed_candles": 100},
        market_data_runtime={"minimum_klines": 120},
    )

    mode = settings.trading_mode
    assert settings.snapshot_builder.resolved_setup_warmup(mode) == 100
    assert (
        settings.market_data_runtime.resolved_minimum_klines(mode, operation="klines_5m")
        == 120
    )


def test_mode_default_floors_apply_when_no_explicit_override() -> None:
    settings = Settings()

    mode = settings.trading_mode
    assert settings.snapshot_builder.resolved_setup_warmup(mode) == 250
    assert settings.snapshot_builder.resolved_context_warmup(mode) == 60
    assert (
        settings.market_data_runtime.resolved_minimum_klines(mode, operation="klines_5m")
        == 250
    )
    assert (
        settings.market_data_runtime.resolved_minimum_klines(mode, operation="klines_1h")
        == 60
    )


def test_4h_mode_floors_degrade_instead_of_rejecting() -> None:
    settings = Settings(trading={"setup_timeframe": "4h"})

    mode = settings.trading_mode
    assert settings.snapshot_builder.resolved_setup_warmup(mode) == 30
    assert settings.snapshot_builder.resolved_context_warmup(mode) is None
    assert (
        settings.market_data_runtime.resolved_minimum_klines(mode, operation="klines_1d")
        is None
    )
