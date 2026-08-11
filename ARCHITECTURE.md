# Phase 1 Architecture

This project starts with a safe, testable foundation for a BTC/USDT trading bot. Phase 1 establishes service boundaries, configuration, persistence, migrations, and health checks without implementing trading behavior.

## System Shape

| Layer | Responsibility |
|---|---|
| API | FastAPI application, lifecycle wiring, health and readiness endpoints. |
| Core config | Validated runtime settings and safe execution mode restrictions. |
| Persistence | SQLAlchemy 2 async engine/session setup and declarative models. |
| Migrations | Alembic-controlled PostgreSQL schema changes. |
| Tests | Unit-level validation for config and API health/readiness behavior. |

## Safety Boundaries

- Execution mode is limited to `backtest`, `paper`, and `testnet`.
- Default execution mode is `backtest`.
- No `live` or `real` mode exists.
- Binance settings are placeholders only and are not used to connect.
- API readiness checks database connectivity, but tests override the dependency to avoid requiring PostgreSQL.

## Package Layout

```text
src/trade_bot/
  api/
    routes.py
  core/
    config.py
  db/
    base.py
    models.py
    session.py
  main.py
```

## Persistence Model

The schema is intentionally minimal and migration-ready. It stores future audit primitives instead of strategy behavior.

| Table | Purpose |
|---|---|
| `candles` | OHLCV market data snapshots. |
| `signals` | Future strategy output records. |
| `orders` | Future order intent/status audit records. |
| `trades` | Future execution fill records. |
| `positions` | Position state snapshots. |
| `bot_events` | Operational event log. |
| `strategy_runs` | Strategy evaluation run metadata. |
| `configuration_versions` | Versioned runtime/strategy configuration snapshots. |

## Time And Numbers

- Timestamps are timezone-aware and stored with UTC defaults.
- Financial values use `Numeric` columns so Python can work with `Decimal` values.
- JSON payloads use PostgreSQL `JSONB` for future audit metadata.

## Phase 2 Direction

Phase 2 can add backtest data ingestion and deterministic strategy evaluation. Exchange connectivity and order placement should remain behind explicit ports/adapters and must not bypass execution-mode checks.
