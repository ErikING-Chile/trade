# BTC/USDT Trading Bot Foundation

Phase 1 creates the safe foundation for a future BTC/USDT automated trading bot. Phases 2 through 7 add pure offline indicators, market structure, strategy/risk state, backtesting, paper simulation, and local candle ingestion. Phases 8 through 17 add operational gates, run observability, operator status, audited local approvals, pause/rollback reporting, pre-testnet packaging, local evidence capture, and report-only runtime testnet readiness. Phases 18 through 22 add a hard-disabled Binance spot testnet adapter skeleton, pure local dry-run contract validation/signing design, redacted request artifacts, digest-bound human artifact reviews, and `/operator` review UX without exchange runtime.

Phase 23 adds a dry-run execution planner that previews non-executable future exchange actions from validated contracts and approved artifact evidence while keeping `executable=false` and `runtime_exchange_enabled=false`. Phase 24 adds a pure testnet client boundary with request/response envelope models, a capability report, and a fail-closed disabled factory; it still constructs no network client/session and uses no credentials. Phase 25 adds a report-only read-only testnet connectivity design gate; it documents future allowed read-only operations, forbidden trading operations, approval scopes, timeout/rate-limit/audit requirements, pause/rollback interaction, and failure policy while keeping `read_only_connectivity_enabled=false` and `runtime_exchange_enabled=false`. Phase 26 adds the first actual network step: one protected, unauthenticated Binance spot testnet `ping` proof with bounded timeout, conservative local rate limiting, append-only local audit records, and explicit runtime enablement while `runtime_exchange_enabled=false` and all trading paths remain blocked. Phase 27 adds exactly one additional protected, unauthenticated Binance spot testnet read-only operation: `server_time`, using the same fail-closed gates, timeout, local rate limit, append-only audit trail, and no-credentials boundary as `ping`. Phase 28 adds exactly one more protected, unauthenticated read-only operation: bounded `exchange_info` restricted to `BTCUSDT`, sanitized down to minimal symbol planning metadata instead of exposing the broader exchange catalog. Phase 29 adds a pure local authenticated read-only account design gate with separate approvals, intended future account-snapshot scope, credential/signing/timeout/audit/allowed-fields/fail-closed policy metadata, and operator visibility while keeping `authenticated_read_only_enabled=false`, `runtime_exchange_enabled=false`, and `credential_values_used=false`. The project includes FastAPI, validated configuration, PostgreSQL access, Alembic migrations, Docker, pure indicator, market structure, strategy, risk, execution-state, backtesting, paper-trading, local data-ingestion, operational-safety modules, operator status reporting, approval audit storage, artifact review audit storage, operational pause storage, a disabled exchange adapter skeleton, dry-run contract helpers, redacted request artifact helpers, dry-run execution planning, a disabled testnet client boundary, a read-only connectivity design gate, an authenticated read-only account design gate, narrowly scoped read-only `ping`, `server_time`, and bounded `exchange_info` proofs, and tests.

Phase 30 adds the exact sanitized `account_snapshot` response-shape design: fixed-point string decimals, BTC/USDT-only asset filtering, zero-balance omission, redacted timestamp strategy, metadata-only audit references, and a public schema/example endpoint while still adding no authenticated fetch, auth headers, signing, or exchange runtime enablement.

Phase 38 adds `/visualizer`, a separate read-only pixel-world monitoring page. It polls a sanitized visualizer payload derived from the existing operator status and audit sources, maps backend state conservatively into `idle`, `scanning`, `analyzing`, `preview_ready`, `working_order`, `canceled`, or `error` based on the latest relevant runtime outcome, and never exposes trading controls, approvals, or protected runtime mutations. The current version pushes that further with a much larger animated canvas stage, stronger room identity, richer HUD/ticker/event-card telemetry, gate progress strips, and explicit preview or working-order cues while remaining strictly monitoring-only.

Phase 31 adds the authenticated transport/signing design boundary only. It documents the future request-signing input surface, canonical signing-string policy, future header-construction policy, recvWindow/timestamp handling, secret-material handling, and fail-closed error semantics as report metadata. It still performs no authenticated connectivity, no real signing, no auth header construction, and no credential consumption.

Phase 32 adds pure local authenticated request/response mapping fixtures plus failure-policy examples for the future account snapshot endpoint only. It exposes safe placeholder request metadata, bounded raw fixture payload examples, the mapped sanitized Phase 30 response shape, and non-executable auth-failure examples without adding authenticated transport, signing, auth headers on the wire, or any new Binance API call.

Phase 33 adds the final report-only authenticated transport runtime gate with separate approvals and prerequisite review evidence. Phase 34 adds an operator-facing approval workflow on top of that gate without enabling transport. Phase 35 adds the last report-only authenticated runtime preflight and auth-material rehearsal metadata. Phase 36 is the first authenticated runtime step: exactly one protected Binance spot testnet `GET /api/v3/account` call, mapped immediately into the Phase 30 sanitized `account_snapshot` shape, with bounded timeout, conservative local rate limiting, append-only audit records, fail-closed behavior, and no trading capability. Phase 37 hardens that same authenticated response path: it keeps the single endpoint and single runtime call, but rejects unexpected top-level payload drift, enforces `SPOT`-only permission shape, validates tracked balance rows and fixed-point decimals more strictly, requires valid `updateTime`, and records bounded structural mapping-failure metadata without exposing raw payloads. Phase 39 adds the first execution mutation in scope: operator-triggered Binance Spot Testnet manual `LIMIT BUY` preview/place for `BTCUSDT` only. Phase 40 completes the minimum manual lifecycle for that same family only: protected fetch-one-order-status, protected list-open-orders bounded to `BTCUSDT`, and protected cancel-one-order, all behind the same runtime enablement flag and authenticated safety gates. Phase 41 adds one bounded signed-request time-sync helper that reuses Binance testnet `server_time`, caps the sync timeout to one second, applies the computed offset only to signed timestamps, and still fails closed without retry storms or broader network reach. Phase 42 adds controlled automation for that same bounded order family: a pure local signal-to-preview planner plus a short-lived proposal/explicit-confirm workflow that still requires operator auth before any order placement can enter the existing manual place path. Phase 43 moves that one step forward with local strategy evaluation from bounded operator-provided snapshots, automatic proposal preview generation, operator-visible reasoning, reusable stored snapshots, and the same explicit confirm boundary before placement.

Everything outside that Phase 42 controlled-preview-confirm canary remains out of scope: any symbol other than `BTCUSDT`, any side other than `BUY`, any type other than `LIMIT`, market orders, sells, trade-history endpoints, autonomous placement, strategy loops that submit orders, shorts, leverage, margin, futures, withdrawals, websocket streaming, and live/real trading.

## Quick Path

1. Copy environment defaults:

   ```bash
   cp .env.example .env
   ```

2. Run locally:

   ```bash
   python -m venv .venv
   . .venv/bin/activate
   python -m pip install -e ".[dev]"
   uvicorn trade_bot.main:app --reload
   ```

3. Check the API:

    ```bash
     curl http://localhost:8000/health
      curl http://localhost:8000/ready
      curl http://localhost:8000/api/v1/operator/status
      curl http://localhost:8000/api/v1/operator/runs
      curl http://localhost:8000/api/v1/operator/approvals
      curl http://localhost:8000/api/v1/operator/audit
      curl http://localhost:8000/api/v1/operator/pause
       curl http://localhost:8000/api/v1/operator/rollback
       curl http://localhost:8000/api/v1/operator/pre-testnet
       curl http://localhost:8000/api/v1/operator/testnet-readiness
       curl http://localhost:8000/api/v1/operator/read-only-connectivity-gate
       curl http://localhost:8000/api/v1/operator/authenticated-read-only-gate
        curl http://localhost:8000/api/v1/operator/authenticated-read-only-shape
        curl http://localhost:8000/api/v1/operator/authenticated-transport-boundary
        curl http://localhost:8000/api/v1/operator/authenticated-transport-runtime-gate
        curl http://localhost:8000/api/v1/operator/authenticated-runtime-preflight
          curl http://localhost:8000/api/v1/operator/authenticated-read-only-fixtures
       curl http://localhost:8000/api/v1/operator/authenticated-read-only/audit
       curl http://localhost:8000/api/v1/operator/manual-testnet-order/audit
        curl http://localhost:8000/api/v1/operator/artifact-reviews
       curl http://localhost:8000/api/v1/operator/execution-plan/preview
        curl http://localhost:8000/api/v1/operator/read-only-connectivity/audit
            ```

    Open the operator console:

    ```text
    http://localhost:8000/operator
    ```

    Open the visual monitoring page:

    ```text
    http://localhost:8000/visualizer
    ```

   Paper endpoints require `EXECUTION_MODE=paper`:

   ```bash
   curl http://localhost:8000/api/v1/paper/account
    curl http://localhost:8000/api/v1/paper/orders
    ```

    Paper reset is an admin mutation and requires a strong `OPERATOR_TOKEN`:

    ```bash
     export OPERATOR_TOKEN="$(python -c 'import secrets; print("Trade1!" + secrets.token_urlsafe(32))')"
     uvicorn trade_bot.main:app --reload
      curl -X POST http://localhost:8000/api/v1/paper/reset \
        -H "Authorization: Bearer ${OPERATOR_TOKEN}"
     ```

     Approval creation and revocation are admin mutations and require the same token:

     ```bash
      curl -X POST http://localhost:8000/api/v1/operator/approvals \
         -H "Authorization: Bearer ${OPERATOR_TOKEN}" \
        -H "Content-Type: application/json" \
        -d '{"approval_type":"testnet_readiness","scope":"human_testnet_approval_recorded","reason":"Reviewed readiness checklist","operator_label":"local-operator"}'
      ```

      Operational pause/resume mutations also require the same token:

      ```bash
      curl -X POST http://localhost:8000/api/v1/operator/pause \
         -H "Authorization: Bearer ${OPERATOR_TOKEN}" \
        -H "Content-Type: application/json" \
        -d '{"reason":"Manual investigation","operator_label":"local-operator"}'

      curl -X POST http://localhost:8000/api/v1/operator/pause/resume \
         -H "Authorization: Bearer ${OPERATOR_TOKEN}" \
        -H "Content-Type: application/json" \
        -d '{"reason":"Review complete","operator_label":"local-operator"}'
      ```

      Phase 15 readiness evidence markers are admin mutations and require the same token:

      ```bash
      for workflow in offline_import offline_backtest paper_operation; do
        curl -X POST http://localhost:8000/api/v1/operator/runs/evidence \
          -H "Authorization: Bearer ${OPERATOR_TOKEN}" \
          -H "Content-Type: application/json" \
          -d "{\"workflow_type\":\"${workflow}\",\"reason\":\"Record local readiness evidence marker\",\"operator_label\":\"local-operator\",\"source\":\"phase15-readiness-workflow\"}"
      done
      ```

Phase 21 artifact review mutations also require the same token and bind to an artifact digest:

      ```bash
      curl -X POST http://localhost:8000/api/v1/operator/artifact-reviews \
        -H "Authorization: Bearer ${OPERATOR_TOKEN}" \
        -H "Content-Type: application/json" \
        -d '{"artifact_digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","reason":"Review exported offline artifact digest","operator_label":"local-operator"}'
      ```

      Phase 40 manual testnet order preview/place/status/open-orders/cancel require the same token, `EXECUTION_MODE=testnet`, the existing readiness/approval chain, and the same separate runtime flag:

      ```bash
      curl -X POST http://localhost:8000/api/v1/operator/manual-testnet-order/preview \
        -H "Authorization: Bearer ${OPERATOR_TOKEN}" \
        -H "Content-Type: application/json" \
        -d '{"symbol":"BTCUSDT","side":"BUY","type":"LIMIT","quantity":"0.00100000","price":"25000.00","clientOrderId":"preview-canary-1"}'

      curl -X POST http://localhost:8000/api/v1/operator/manual-testnet-order/place \
        -H "Authorization: Bearer ${OPERATOR_TOKEN}" \
        -H "Content-Type: application/json" \
        -d '{"symbol":"BTCUSDT","side":"BUY","type":"LIMIT","quantity":"0.00100000","price":"25000.00","clientOrderId":"place-canary-1"}'

      curl "http://localhost:8000/api/v1/operator/manual-testnet-order/order?orderId=123456789" \
        -H "Authorization: Bearer ${OPERATOR_TOKEN}"

      curl "http://localhost:8000/api/v1/operator/manual-testnet-order/open-orders" \
        -H "Authorization: Bearer ${OPERATOR_TOKEN}"

      curl -X DELETE "http://localhost:8000/api/v1/operator/manual-testnet-order/order?clientOrderId=place-canary-1" \
        -H "Authorization: Bearer ${OPERATOR_TOKEN}"
      ```

      When Binance rejects the bounded manual order family, the HTTP error detail and manual-order audit record expose only safe diagnostics such as `exchange_code`, `category`, and a bounded filter hint when available. Raw request payloads, auth headers, signatures, and secrets are not returned. Signed authenticated/manual testnet calls also perform one short-lived `/api/v3/time` sync before signing so bounded local clock drift does not trigger Binance `-1021` under normal skew.

      Phase 22 also exposes this workflow in `/operator`. Use the Artifact Review Workflow section to view current review status, create a digest-bound review record, and record an approved/rejected decision. The token is typed into the protected-action form fields only and is not saved by the page.

      The current `/operator` page also includes a `Manual Testnet Order Workbench` for the bounded Phase 42 order family. Use it to:

      1. Type the operator bearer token into the protected-action field for the current tab only.
2. Submit a bounded local 4h/1h market snapshot, or reuse the latest stored operator snapshot, to let the bot evaluate strategy and risk checks locally.
3. Review the returned reasoning block in-page. It lists passed checks, blocked checks, price basis, quantity basis, and whether a bounded proposal was created.
4. If the evaluation reached `preview_ready`, click `Confirm current proposal` to call the existing protected `proposal-confirm` path with the exact preview match.
5. Refresh protected open orders, fetch one order status by `orderId` or `clientOrderId`, and cancel a matching order from the same workbench.

`/visualizer` remains read-only, but it now mirrors both the latest local strategy-evaluation state and the manual-order lifecycle. That means the bot can visibly move from `scanning` into `analyzing` when a real local evaluation runs, then into `preview_ready` only when the bounded strategy/risk checks actually produce a confirmable preview.

## Docker

Start the application and PostgreSQL:

```bash
docker compose up --build
```

Run migrations inside the app container:

```bash
docker compose run --rm app alembic upgrade head
```

Stop services:

```bash
docker compose down
```

Remove database volume:

```bash
docker compose down -v
```

## Local Database

The default local database URL omits username/password-style values:

```text
postgresql+asyncpg://localhost:5432/trade_bot
```

Apply migrations:

```bash
alembic upgrade head
```

Create a new migration after model changes:

```bash
alembic revision --autogenerate -m "describe change"
```

## Tests And Quality

Run tests:

```bash
pytest
```

Run focused Phase 15 operational-safety and operator-console tests:

```bash
pytest tests/test_operations.py tests/test_api.py
```

Run linting:

```bash
ruff check .
```

Run type checks:

```bash
mypy src tests
```

## Configuration

Settings are loaded from environment variables and `.env`.

| Variable | Default | Purpose |
|---|---:|---|
| `APP_NAME` | `trade-bot` | API service name. |
| `APP_ENV` | `local` | Deployment environment label. |
| `EXECUTION_MODE` | `backtest` | Allowed values: `backtest`, `paper`, `testnet`. |
| `DATABASE_URL` | local PostgreSQL URL without embedded credentials | Async SQLAlchemy database URL. Use environment-specific credentials outside public docs/examples. |
| `BINANCE_API_KEY` | empty | Safe placeholder/non-live local value. Used on the wire only by the bounded Phase 36/37 authenticated `account_snapshot` request when that runtime path is explicitly enabled; never logged or returned in public output. |
| `BINANCE_API_SECRET` | empty | Safe placeholder/non-live local value. Used only inside the narrow Phase 36/37 in-memory signing step for the authenticated `account_snapshot` request when that runtime path is explicitly enabled; never logged or returned in public output. |
| `BINANCE_BASE_URL` | `https://testnet.binance.vision` | Exact bounded Phase 27 Binance spot testnet base URL. Custom path prefixes, query strings, fragments, ports, and alternate hosts are rejected. |
| `TRADING__SETUP_TIMEFRAME` | `5m` | Strategy setup timeframe selector. Allowed values: `5m` (setup 5m / context 1h), `1h` (setup 1h / context 4h), `4h` (setup 4h / context 1d). The context timeframe is derived from the setup choice; the autopilot candle interval and the market-data runtime operation pair follow the active mode. |
| `OPERATOR_TOKEN` | empty | Strong bearer token required for admin mutations. If empty, admin mutations are locked; production refuses to start without a strong token. |
| `RUN_RECORDS_FILE` | `data/run_records.json` | Local JSON run-record repository used by safe operator run-history APIs. |
| `OPERATOR_APPROVALS_FILE` | `data/operator_approvals.json` | Local JSON approval audit repository used by operator approval APIs. |
| `ARTIFACT_REVIEWS_FILE` | `data/artifact_reviews.json` | Local JSON artifact review repository used by digest-bound human review APIs. |
| `OPERATIONAL_PAUSE_FILE` | `data/operational_pause.json` | Local JSON pause state and pause/resume audit history. |
| `READ_ONLY_CONNECTIVITY_AUDIT_FILE` | `data/read_only_connectivity_audit.json` | Local append-only audit repository for Phase 28 read-only testnet `ping`, `server_time`, and bounded `exchange_info` attempts. |

If primary persistence for that audit file fails, the runtime keeps the typed request outcome unchanged but records durable operator-recovery metadata in sibling `*.recovery.json` and `*.persist-failures.jsonl` files until the primary audit store successfully persists again.

Phase 28 runtime connectivity controls use nested environment variables:

| Variable | Default | Purpose |
|---|---:|---|
| `READ_ONLY_CONNECTIVITY_RUNTIME__ENABLED` | `false` | Explicit Phase 28 runtime enablement for the protected `ping`, `server_time`, and bounded `exchange_info` operations. If false, connectivity remains blocked even when all approvals are present. |
| `READ_ONLY_CONNECTIVITY_RUNTIME__TIMEOUT_SECONDS` | `2.0` | Short bounded timeout for the unauthenticated testnet `ping`, `server_time`, and bounded `exchange_info` requests. |
| `READ_ONLY_CONNECTIVITY_RUNTIME__MINIMUM_INTERVAL_SECONDS` | `30.0` | Conservative local rate-limit guard between `ping`, `server_time`, and bounded `exchange_info` attempts. |
| `AUTHENTICATED_READ_ONLY_RUNTIME__ENABLED` | `false` | Explicit Phase 36/37 runtime enablement for the one protected authenticated `account_snapshot` operation. If false, the request remains blocked even when all approvals and preflight checks are satisfied. |
| `AUTHENTICATED_READ_ONLY_RUNTIME__TIMEOUT_SECONDS` | `2.0` | Short bounded timeout for the authenticated `GET /api/v3/account` request. |
| `AUTHENTICATED_READ_ONLY_RUNTIME__MINIMUM_INTERVAL_SECONDS` | `60.0` | Conservative local rate-limit guard between authenticated account-snapshot attempts. |
| `AUTHENTICATED_READ_ONLY_RUNTIME__RECV_WINDOW_MS` | `5000` | Fixed bounded recvWindow used for the authenticated account-snapshot request. |
| `MANUAL_TESTNET_ORDER_RUNTIME__ENABLED` | `false` | Explicit Phase 40 runtime enablement for the bounded manual Spot Testnet order family only: `BTCUSDT` `LIMIT BUY` preview/place plus status fetch, open-orders list, and cancel. |
| `MANUAL_TESTNET_ORDER_RUNTIME__TIMEOUT_SECONDS` | `2.0` | Short bounded timeout for the Phase 40 signed `GET`/`POST`/`DELETE` manual order calls. |
| `MANUAL_TESTNET_ORDER_RUNTIME__MINIMUM_INTERVAL_SECONDS` | `120.0` | Conservative local rate-limit guard between Phase 40 manual order lifecycle attempts, evaluated per operation. |
| `MANUAL_TESTNET_ORDER_RUNTIME__RECV_WINDOW_MS` | `3000` | Fixed bounded recvWindow for the Phase 40 manual order lifecycle calls. |

There is no `live` or `real` execution mode.

The active timeframe mode is reported by `/api/v1/operator/status` under `trading_mode` (`setup_timeframe` / `context_timeframe`) and rendered by the visualizer summary (`trading_setup_timeframe`, `trading_context_timeframe`). When the context timeframe is `1d` and the latest snapshot build recorded a field-indicator shortfall, the visualizer surfaces a `trading_mode_warning` so the operator can see the degraded context clearly. Changing `TRADING__SETUP_TIMEFRAME` requires a restart; the runtime derives the operation pair and autopilot cadence from the active mode at startup.

## Development Progress

Progress is tracked in `IMPLEMENTATION_PLAN.md`. Each completed phase has a progress table. The latest trading-surface phase is Phase 43, which keeps the testnet surface bounded to the existing Spot Testnet `BTCUSDT` `LIMIT BUY` family while adding only local strategy-signal evaluation, automatic preview creation, stored operator snapshots, and the same explicit confirmation before placement. The current `/operator` workbench now exposes that evaluate-preview-confirm-order-status-cancel workflow through the existing protected APIs without token persistence or autonomous placement. Phase 38 also adds a separate read-only monitoring route: `/visualizer` polls `/api/v1/operator/visualizer-state`, which is derived from the same sanitized operator status and audit sources while keeping trading, orders, approvals, pause/resume, and any protected runtime action outside the page.

## Phase 40 Manual Testnet Order Lifecycle MVP

- Protected endpoints in scope are exactly: `POST /api/v1/operator/manual-testnet-order/preview`, `POST /api/v1/operator/manual-testnet-order/place`, `GET /api/v1/operator/manual-testnet-order/order`, `GET /api/v1/operator/manual-testnet-order/open-orders`, `DELETE /api/v1/operator/manual-testnet-order/order`, and `GET /api/v1/operator/manual-testnet-order/audit`.
- The runtime remains testnet-only and requires operator auth, `EXECUTION_MODE=testnet`, `manual_testnet_order_runtime.enabled=true`, the existing readiness/approval chain, exact canonical Binance Spot Testnet base URL, bounded timeout, bounded `recvWindow`, conservative local rate limiting, append-only audit, and no retries. Operational pause still blocks preview/place, but status fetch, open-orders list, and cancel stay available as explicit audited recovery-mode actions while pause is active.
- Scope stays narrow: only `BTCUSDT`, only spot, only `BUY`, only `LIMIT`, and only the existing manual operator-triggered flow family.
- Status fetch and cancel require exactly one lookup key: `orderId` or `clientOrderId`.
- Open-orders output is bounded to `BTCUSDT` only even if broader upstream data is returned.
- Success responses and failures are sanitized. Public output never exposes API secrets, auth headers, signatures, or raw sensitive payload fragments.
- Non-goals: no live/real mode, no other symbols, no sell orders, no market orders, no trade history, no websocket, no automated strategy loop, no shorts, no leverage, no margin, no futures, no withdrawals, and no broader exchange client surface.

## Phase 42 Controlled Signal Preview Confirmation

- Added exactly two more protected operator endpoints on top of the existing manual lifecycle: `POST /api/v1/operator/manual-testnet-order/proposal-preview` and `POST /api/v1/operator/manual-testnet-order/proposal-confirm`.
- `proposal-preview` is pure local planning only. It accepts a bounded long signal shape (`long_pullback` or `long_breakout` with `entry`, `stop`, `target`, optional `timeframe`, optional `clientOrderId`), deterministically rounds the candidate LIMIT price down from `entry`, sizes quantity from a fixed `25.00` USDT notional cap, validates the result against the exact existing `BTCUSDT` `BUY` `LIMIT` `GTC` constraints, and then returns a manual preview plus a short-lived proposal id/digest.
- A preview proposal never places an order. It performs no Binance order mutation, no autonomous execution, and no background strategy loop.
- `proposal-confirm` still requires operator auth and still lands in the existing manual place path only after the operator sends the exact proposal id plus an exact preview match. Invalid, stale, expired, or mismatched proposals fail closed and do not place anything.
- Proposal confirmation is single-use by design. The proposal is consumed before placement so timeout/network ambiguity cannot be retried blindly with the same token.
- Existing manual place gates remain intact: testnet only, same readiness chain, same pause behavior, same timeout/rate-limit envelope, same sanitized audit, same signed request flow, and same no-retries posture.
- `/operator` now includes a protected manual-order workbench that reuses the existing proposal-preview, proposal-confirm, open-orders, fetch-one-order, and cancel-one-order endpoints. The page keeps the bearer token only in memory for the current tab, renders responses with safe text-only DOM APIs, and never auto-confirms a preview.
- Non-goals: no automatic placement, no signal polling loop, no broader symbols, no sells, no market orders, no live/real mode, and no additional exchange mutation families.

## Phase 43 Local Strategy Signal Preview

- Added one more protected local endpoint: `POST /api/v1/operator/strategy/proposal-preview`.
- The new endpoint is backend-enforced as testnet-only for every evaluation path, including blocked and no-proposal outcomes. Requests outside `EXECUTION_MODE=testnet` fail closed before any strategy preview evaluation is persisted.
- The new endpoint accepts either an explicit bounded operator-provided 4h/1h snapshot payload or `useStoredSnapshot=true` to reuse the latest locally stored operator snapshot.
- Stored snapshot reuse is bounded by a local freshness TTL. Once the latest stored snapshot is older than that TTL, `useStoredSnapshot=true` fails closed with a typed stale-snapshot reason instead of silently reusing stale data.
- Strategy evaluation stays local and conservative. It reuses the existing 4h context checks, 1h setup checks, trigger selection, ATR stop logic, trading-limit checks, and bounded preview sizing logic before it can create any proposal.
- Automatic behavior still stops at preview creation only. Even when the evaluation reaches `preview_ready`, placement remains impossible until the operator sends the returned proposal plus exact preview into the existing protected `POST /api/v1/operator/manual-testnet-order/proposal-confirm` boundary.
- Every evaluation returns bounded reasoning metadata: passed checks, blocked checks, price basis, quantity basis, and a plain explanation of why a proposal was or was not created.
- Strategy preview evaluations now also write append-only sanitized operational audit entries for proposal-created, blocked, no-signal, stale-snapshot, and testnet-only outcomes. `/api/v1/operator/status` and `/api/v1/operator/audit` expose that bounded visibility without leaking raw snapshot values, credentials, or local paths.
- `/operator` now drives proposal creation through this local strategy-evaluation endpoint first, while `/visualizer` can show `analyzing` and `preview_ready` from real evaluation results instead of only manual preview inputs.

## Phase 38 Visualizer Monitor

- `/visualizer` is a separate operator-facing visual page for monitoring only. It does not submit approvals, pause/resume operations, evidence markers, artifact reviews, account snapshots, manual-order mutations, or any other protected action.
- `/api/v1/operator/visualizer-state` is a read-only consolidated payload built from `/api/v1/operator/status` and `/api/v1/operator/audit` inputs. It returns bot identity, visual room/state, summary stats, heartbeat entries, and explicit mapping rules.
- The page now renders a larger animated canvas scene with a side panel, bot movement between zones, passive particles, and heartbeat log updates while staying read-only and safe-DOM-only.
- The visualizer mirrors the latest manual testnet order lifecycle from sanitized status/audit inputs only, so operators can see `preview_ready`, `working_order`, `canceled`, and `error` states without exposing protected mutation controls.
- Visual state mapping is conservative and explicit:
  - newest relevant runtime outcome wins
  - older stale failures do not override newer successful telemetry
  - manual-order lifecycle outcomes outrank generic readiness-only metadata
  - readiness metadata is used only when no newer runtime outcome exists
  - `error`: the newest relevant runtime outcome across read-only, authenticated read-only, or manual-order telemetry is failed or blocked
  - `working_order`: the newest manual-order lifecycle outcome reports successful placement, order-status monitoring, or open-orders monitoring
  - `preview_ready`: the newest manual-order lifecycle outcome reports a successful preview/proposal awaiting explicit confirmation
  - `canceled`: the newest manual-order lifecycle outcome reports a successful cancel or resolved step
  - `analyzing`: no newer manual-order lifecycle outcome exists, and the newest authenticated read-only runtime succeeded or authenticated readiness metadata is available
  - `scanning`: no newer manual-order/authenticated outcome exists, and the newest read-only connectivity runtime succeeded or read-only readiness metadata is available
  - `idle`: no recent relevant runtime signal is available yet
- The page uses safe DOM text rendering only. It does not use `innerHTML`, `localStorage`, `sessionStorage`, cookies, or bearer-token fields.

## Phase 37 Authenticated Response Hardening

- `trade_bot.operations.authenticated_read_only_runtime` adds exactly one protected Binance spot testnet authenticated request: `GET /api/v3/account` for `account_snapshot` only.
- `POST /api/v1/operator/authenticated-read-only/account-snapshot` requires the prior readiness, approval, transport-runtime-gate, and runtime-preflight checks plus `authenticated_read_only_runtime.enabled=true`.
- The success response is only the Phase 30 sanitized `account_snapshot` shape. Raw account payloads, account identifiers, signatures, auth headers, and credential values are never returned.
- The mapper accepts only the required `accountType`/`permissions`/`balances`/`updateTime` subset plus a documented allowlist of known raw Binance account fields; unknown top-level fields fail closed as payload drift.
- Permissions are bounded to a deduplicated `SPOT`-only sanitized list. Balance rows must be object-shaped, use only `asset`/`free`/`locked`, parse as non-negative fixed-point decimal strings, and must not duplicate assets.
- Zero-total tracked balances are still omitted, out-of-scope assets are still excluded from the public response, and `as_of` now requires a valid bounded `updateTime` normalization instead of silently falling back.
- `/api/v1/operator/authenticated-read-only/audit`, `/api/v1/operator/status`, and `/operator` expose only sanitized audit/status metadata. Mapping failures surface bounded structural metadata such as missing field names or violated mapping policy, never raw payload bodies.
- The runtime still uses the exact canonical base URL, bounded timeout, conservative local rate limit, bounded `recvWindow`, no retries, append-only local audit, and fail-closed handling for auth failure, signing failure, timeout, invalid mapping, and HTTP/network errors.
- Non-goals: no new authenticated endpoints, no extra Binance API calls, no broader permission surface, no orders, no cancels, no open-orders endpoint, no websocket, no trade history, no trading loop, and no live/real mode.

## Phase 35 Authenticated Runtime Preflight Checklist And Auth-Material Handling Rehearsal

- `trade_bot.operations.authenticated_runtime_preflight` defines a pure local preflight report for the future first authenticated read-only runtime step.
- `/api/v1/operator/authenticated-runtime-preflight`, `/api/v1/operator/status`, and `/operator` expose only sanitized metadata for the preflight checklist and auth-material rehearsal.
- The checklist explicitly covers gate approvals complete, approved artifact review presence, sanitized account-shape approval, transport-boundary approval, runtime-gate approval, canonical testnet base confirmation, operator auth posture, timeout/rate-limit/audit readiness, and kill-switch readiness.
- The rehearsal documents how future API key and API secret material must be provided, what is never persisted or logged, which operator-visible checkpoints must stay redacted, failure examples for missing/weak/malformed material, and the safe handling lifecycle.
- All auth/runtime flags remain false: `authenticated_read_only_enabled`, `authenticated_connectivity_enabled`, `transport_implemented`, `signing_implemented`, `auth_headers_constructed`, `runtime_exchange_enabled`, `credential_values_used`, and `settings_secrets_used` do not turn on here.
- Still excluded: authenticated Binance requests, signing with configured secrets, auth headers on the wire, new authenticated API calls, account runtime execution, order placement/cancellation, websocket usage, runtime trading loops, and live trading.
- Stop boundary: the next step would require fresh explicit human approval because it would approach a first authenticated read-only runtime path.

## Phase 34 Operator-Driven Approval Workflow For The Authenticated Transport Runtime Gate

- `/api/v1/operator/authenticated-transport-runtime-gate` and `/api/v1/operator/status` now expose approval-workflow metadata for `approval_type: "authenticated_transport_runtime_gate_approval"`, including missing scopes, why each scope matters, and the evidence each scope is meant to represent.
- `/operator` now renders a dedicated authenticated transport runtime approval checklist plus protected record/revoke forms that reuse the existing approval endpoints: `POST /api/v1/operator/approvals` and `POST /api/v1/operator/approvals/{approval_id}/revoke`.
- The workflow is report-only. Recording or revoking approvals changes gate visibility only; it does not enable authenticated transport, signing, auth headers, account runtime execution, or any exchange connectivity flag.
- Public output remains sanitized and metadata-only. No secrets, auth headers, signatures, credential values, raw payloads, or absolute local paths are exposed.
- Still excluded: authenticated Binance requests, signing with configured secrets, auth headers on the wire, new authenticated API calls, account runtime execution, order placement/cancellation, websocket usage, runtime trading loops, and live trading.

## Phase 33 Authenticated Transport Runtime Gate Design

- `trade_bot.operations.authenticated_transport_runtime_gate` defines the final pure local gate that must be reviewed before any future authenticated runtime step is even proposed.
- The gate uses separate `approval_type: "authenticated_transport_runtime_gate_approval"` scopes and does not accept `pre_testnet_readiness`, `testnet_readiness`, `read_only_connectivity_approval`, `authenticated_read_only_design_approval`, or `authenticated_transport_design_approval` as substitutes.
- It requires prior review of the Phase 29 authenticated read-only gate, Phase 30 sanitized account shape, Phase 31 authenticated transport boundary, and Phase 32 local fixtures, plus reviewed credential custody, signing/time-sync, timeout/rate-limit, audit, and kill-switch plans.
- `/api/v1/operator/authenticated-transport-runtime-gate`, `/api/v1/operator/status`, and `/operator` expose sanitized metadata that clearly distinguishes `design_ready` from `runtime_enabled`.
- `runtime_enabled`, `authenticated_transport_enabled`, `authenticated_connectivity_enabled`, `transport_implemented`, `signing_implemented`, `auth_headers_constructed`, `runtime_exchange_enabled`, `credential_values_used`, and `settings_secrets_used` all remain false.
- Still excluded: authenticated Binance requests, signing with configured secrets, auth headers on the wire, new authenticated API calls, account runtime execution, order placement/cancellation, websocket usage, runtime trading loops, and live trading.

## Phase 32 Local Authenticated Mapping Fixtures

- `trade_bot.operations.authenticated_read_only_fixtures` defines pure local fixtures for the future authenticated `account_snapshot` endpoint only.
- The request fixture documents a future `GET /api/v3/account` shape with safe placeholders only. `transport_implemented`, `signing_implemented`, `auth_headers_constructed`, `runtime_exchange_enabled`, and `credential_values_used` all remain false.
- The bounded raw response fixture uses safe placeholder-only account metadata and balance rows, then maps into the Phase 30 sanitized response shape with BTC/USDT filtering, computed `total`, zero-total omission, and redacted `as_of` handling.
- Structured failure-policy examples now cover invalid signature, timestamp drift, recvWindow expiry, permission denial, rate limiting, and service unavailability. Every example is report-only and non-executable; no runtime handler or retry loop is introduced.
- `/api/v1/operator/authenticated-read-only-fixtures`, `/api/v1/operator/status`, and `/operator` expose only sanitized fixture metadata and safe placeholders.
- Still excluded: authenticated Binance requests, real signing, auth headers on the wire, configured secret use, new Binance API calls, order placement/cancellation, websocket usage, runtime trading loops, and live trading.

## Phase 31 Authenticated Transport/Signing Design Boundary

- `trade_bot.operations.authenticated_transport_boundary` defines the future authenticated transport/signing boundary as pure local metadata only.
- The boundary documents reviewed request-signing inputs, a deterministic canonical signing-string policy, future header-construction policy, recvWindow/timestamp policy, secret-material handling expectations, fail-closed error classes, and explicit blocked capabilities.
- `/api/v1/operator/authenticated-transport-boundary`, `/api/v1/operator/status`, and `/operator` expose sanitized report-only metadata for this boundary.
- All transport/signing/auth flags remain false: no authenticated connectivity, no transport implementation, no real signing, no auth headers constructed, no settings/env secret consumption, and no order/trading capability.
- Still excluded: authenticated Binance requests, account fetches, order placement/cancellation, websocket usage, runtime trading loops, and live trading.

## Phase 30 Exact Sanitized Authenticated Account Shape

- `trade_bot.operations.authenticated_account_shape` defines the exact future sanitized `account_snapshot` response contract as pure local metadata only.
- The allowed public top-level fields are bounded to `snapshot_kind`, `account_type`, `permissions`, `balances`, `as_of`, and `metadata`.
- Balance entries are bounded to `asset`, `free`, `locked`, and computed `total`, and all decimal-like values remain fixed-point strings.
- The first account scope is limited to BTC and USDT assets only; assets with zero total balance are omitted from the public `balances` list.
- Raw exchange timestamp fields are excluded. Public output uses a redacted UTC ISO-8601 `as_of` field instead of raw exchange millisecond fields.
- Metadata may include schema version, decimal encoding, asset-scope markers, zero-balance policy, and metadata-only future audit references. It must not include raw exchange payloads, auth headers, signatures, credential values, or account identifiers.
- `/api/v1/operator/authenticated-read-only-shape`, `/api/v1/operator/status`, and `/operator` expose the design metadata and safe placeholder examples only.
- Still excluded: authenticated Binance requests, request signing, auth header construction, raw account payload exposure, order placement/cancellation, trading loops, websocket usage, and live trading.

## Phase 8 Operational Safety

- `trade_bot.operations.gates` exposes pure gate reports for offline import, offline backtest, and paper operations.
- `trade_bot.operations.run_records` exposes typed local run records with workflow type, config/input fingerprints, provenance, timestamps, outcome, summary, and error.
- `trade_bot.operations.testnet_readiness` exposes a pure checklist report for testnet prerequisites and never connects to Binance.
- The paper API uses the shared paper-operation gate before creating the local paper broker.
- Phase 8 still excludes Binance API calls, websocket/HTTP exchange connectivity, credential usage beyond readiness checks, live trading, testnet runtime loops, and exchange order placement.

## Phase 9 Testnet Preparation And Operator Foundation

- `trade_bot.operations.testnet_readiness` now models broker capability contracts, safety checklist items, and human approval criteria as report-only data.
- Testnet readiness remains blocked until configuration checks pass and every required human approval criterion is explicitly supplied by a caller.
- Broker capabilities report exchange connectivity, order placement, and runtime trading loops as disabled. Credential handling remains a placeholder/readiness check only.
- `/api/v1/operator/status` exposes a safe read-only operator summary: current mode, gate reports, paper account endpoint availability, testnet readiness, run-record coverage, future dashboard areas, and currently available admin controls.
- No Binance API calls, websocket/HTTP exchange connectivity, runtime testnet loop, live trading mode, exchange order placement, shorts, leverage, margin, futures, or withdrawals exist in Phase 9.

## Phase 10 Operator Console And Auth Boundary

- `/operator` serves a lightweight read-only HTML operator console foundation with links to `/health`, `/ready`, and `/api/v1/operator/status`.
- `/api/v1/operator/status` remains public/read-only for local visibility and redacts local paper-state paths as `state_storage: local_json_file`.
- `OPERATOR_TOKEN` enables local bearer-token authentication for admin mutations. When it is not configured, admin mutations are locked.
- `POST /api/v1/paper/reset` now requires `Authorization: Bearer <OPERATOR_TOKEN>` and still requires paper-mode safety gates.
- Future work remains: audited approvals, run-history APIs, richer console views, pause/rollback controls, and any exchange/testnet runtime work after separate safety design.
- Still excluded: Binance API calls, websocket/HTTP exchange connectivity, live trading, testnet runtime trading loops, exchange order placement, shorts, leverage, margin, futures, and withdrawals.

## Phase 11 Run History And Audited Approvals

- `/api/v1/operator/runs` and `/api/v1/operator/runs/{run_id}` expose read-only local run history from the Phase 8 run-record repository.
- Run-history responses sanitize sensitive keys, bearer values, and absolute local paths before returning public JSON.
- `/api/v1/operator/approvals` lists local audit-only approval records. `POST /api/v1/operator/approvals` creates an approval and `POST /api/v1/operator/approvals/{approval_id}/revoke` revokes it; both mutations require `OPERATOR_TOKEN`.
- Approval records include approval type, scope, reason, operator label, timestamps, status, and optional revocation reason. They are local audit records only and do not enable exchange/testnet runtime behavior.
- Active approval records with `approval_type: "testnet_readiness"` are consumed by the report-only readiness checklist as approved scopes.
- `/operator` now loads recent run history and approval state through lightweight browser `fetch` calls, while keeping admin boundaries explicit.
- Still excluded: Binance API calls, websocket/HTTP exchange connectivity, live trading, testnet runtime trading loops, exchange order placement, shorts, leverage, margin, futures, and withdrawals.

## Phase 12 Logs, Audit, Pause, And Rollback

- `/api/v1/operator/audit` exposes a sanitized local audit view combining run records, operator approvals, and operational pause events.
- `/api/v1/operator/pause` reads local pause state. `POST /api/v1/operator/pause` and `POST /api/v1/operator/pause/resume` require `OPERATOR_TOKEN` and record reason, operator label, and timestamps.
- Active pause state is integrated into `/ready`, `/api/v1/operator/status`, and paper-operation gates so future risky operations are blocked while read-only operator APIs remain readable.
- `/api/v1/operator/rollback` returns a manual, report-only rollback checklist. It never restores files, resets state, places/cancels orders, or performs destructive actions.
- `/operator` now links and loads status, run history, approvals, audit entries, pause state, and rollback procedure sections.
- Public outputs sanitize sensitive keys, bearer values, credential-like text, and absolute local paths.
- Still excluded: Binance API calls, websocket/HTTP exchange connectivity, live trading, testnet runtime trading loops, exchange order placement, shorts, leverage, margin, futures, and withdrawals.

## Phase 13 Security, Deployment, And Auth Hardening

- Configured `OPERATOR_TOKEN` values must be strong: at least 32 ASCII characters, no whitespace, not placeholder-like, and mixed character classes. Empty local tokens keep admin mutations locked.
- `APP_ENV=production` refuses startup unless a strong `OPERATOR_TOKEN` is configured.
- `/api/v1/operator/status` does not reveal whether an operator token is configured; it only reports that bearer auth is required for mutations.
- Paper account/order reads do not create a missing local paper-state file. The file is created only when paper state is reset or mutated.
- Keep `/operator` and admin APIs bound to localhost or a private operator network. CORS middleware is not configured by default.
- Public docs and `.env.example` avoid embedded database credentials. Docker compose uses local-only placeholder database credentials and should not be reused outside local development.
- Still excluded: Binance API calls, websocket/HTTP exchange connectivity, live trading, testnet runtime trading loops, exchange order placement, shorts, leverage, margin, futures, and withdrawals.

## Phase 14 Pre-Testnet Readiness Packaging

- `/api/v1/operator/pre-testnet` returns a sanitized, report-only final readiness package.
- The package aggregates quality/run evidence, operator auth posture, pause/rollback availability, run/audit/approval state, paper/backtest/import readiness, and explicit pre-testnet human approval requirements.
- `/api/v1/operator/status` links to the package and `/operator` displays it as a dedicated section.
- Public output does not expose `OPERATOR_TOKEN`, authorization headers, credential values, absolute local paths, or precise token configured/unconfigured state.
- `ready` and `pre_testnet_ready` mean the pre-testnet package gate passed: all pre-testnet approval scopes are active, local run evidence exists for import/backtest/paper workflows, no operational pause is active, and existing offline/paper gates are available.
- `runtime_testnet_ready` is the separate future runtime gate. It reflects the nested report-only `testnet_readiness` checklist and may remain `false` until `EXECUTION_MODE=testnet`, safe placeholder credentials, and runtime testnet approval scopes are present.
- `runtime_exchange_enabled` remains `false`; neither readiness gate permits exchange connectivity, credential use beyond safe validation, or a trading loop.
- Still excluded: Binance API calls, websocket/HTTP exchange connectivity, live trading, testnet runtime trading loops, exchange order placement, shorts, leverage, margin, futures, and withdrawals.

Required Phase 14 approval scopes use `approval_type: "pre_testnet_readiness"`:

Approvals recorded under `approval_type: "testnet_readiness"` are reserved for the separate runtime testnet checklist and do not satisfy `ready` or `pre_testnet_ready`.

- `ci_quality_evidence_reviewed`
- `operator_auth_posture_reviewed`
- `pause_rollback_plan_reviewed`
- `run_audit_trail_reviewed`
- `paper_backtest_import_readiness_reviewed`
- `explicit_human_pre_testnet_approval_recorded`

The human approver must be the designated local operator for the deployment environment. Approval evidence must include focused and broad test results, lint/type-check results when available, operator auth posture review, pause/rollback review, sanitized audit/run review, and confirmation that no exchange runtime capability has been added.

Readiness is invalidated by any failed quality check, revoked/superseded approval, unresolved operational pause, leaked secret/path in public output, added exchange connectivity/order/runtime loop, or production startup that does not enforce strong operator auth.

## Phase 15 Operational Evidence Capture

- `POST /api/v1/operator/runs/evidence` records a local audit-only successful run marker for `offline_import`, `offline_backtest`, or `paper_operation` after evaluating the existing safe local gates.
- The evidence endpoint requires `OPERATOR_TOKEN`; missing or invalid bearer auth fails closed and does not create a record.
- Evidence capture sanitizes reason, operator label, source, provenance, and summaries before persistence/output. Absolute local paths, bearer values, credential-like values, and authorization text are not published.
- Evidence records include workflow type, config/input fingerprints, provenance, timestamps, outcome/status, and a summary. They do not import files, run backtests, execute paper trades, connect to Binance, place/cancel orders, or start a strategy loop.
- `/operator` includes a lightweight "Complete Readiness Evidence" section with the three required workflow records and six pre-testnet approval scopes.

### Readiness Evidence Workflow

Generate a strong local operator token before starting the API:

```bash
export OPERATOR_TOKEN="$(python -c 'import secrets; print("Trade1!" + secrets.token_urlsafe(32))')"
uvicorn trade_bot.main:app --reload
```

Create the three local run evidence records:

```bash
for workflow in offline_import offline_backtest paper_operation; do
  curl -X POST http://localhost:8000/api/v1/operator/runs/evidence \
    -H "Authorization: Bearer ${OPERATOR_TOKEN}" \
    -H "Content-Type: application/json" \
    -d "{\"workflow_type\":\"${workflow}\",\"reason\":\"Record local readiness evidence marker\",\"operator_label\":\"local-operator\",\"source\":\"phase15-readiness-workflow\"}"
done
```

Create the six pre-testnet approval scopes:

```bash
for scope in \
  ci_quality_evidence_reviewed \
  operator_auth_posture_reviewed \
  pause_rollback_plan_reviewed \
  run_audit_trail_reviewed \
  paper_backtest_import_readiness_reviewed \
  explicit_human_pre_testnet_approval_recorded; do
  curl -X POST http://localhost:8000/api/v1/operator/approvals \
    -H "Authorization: Bearer ${OPERATOR_TOKEN}" \
    -H "Content-Type: application/json" \
    -d "{\"approval_type\":\"pre_testnet_readiness\",\"scope\":\"${scope}\",\"reason\":\"Reviewed local pre-testnet readiness evidence\",\"operator_label\":\"local-operator\"}"
done
```

Check progress:

```bash
curl http://localhost:8000/api/v1/operator/runs
curl http://localhost:8000/api/v1/operator/approvals
curl http://localhost:8000/api/v1/operator/pre-testnet
```

The pre-testnet package can report `ready: true` while the nested `testnet_readiness.ready` / `runtime_testnet_ready` remains `false`. Runtime testnet readiness is a future gate and still does not enable exchange runtime behavior.

## Phase 17 Runtime Testnet Readiness Gate

- `/api/v1/operator/testnet-readiness` returns the report-only runtime testnet readiness gate directly.
- `/api/v1/operator/status` and `/api/v1/operator/pre-testnet` also expose `runtime_testnet_ready`, `runtime_exchange_enabled: false`, required runtime approval scopes, missing runtime criteria, and blocked capabilities.
- `runtime_testnet_ready: true` means only that the local report-only gate is satisfied. It does not enable Binance connectivity, credential use, orders, cancellations, a testnet loop, or strategy execution.
- Runtime testnet approvals use `approval_type: "testnet_readiness"` and are separate from `approval_type: "pre_testnet_readiness"`.

Start the API in report-only testnet mode with safe local placeholder values:

```bash
export EXECUTION_MODE=testnet
export BINANCE_API_KEY=placeholder-testnet-key
export BINANCE_API_SECRET=placeholder-testnet-secret
export BINANCE_BASE_URL=https://testnet.binance.vision
export OPERATOR_TOKEN="$(python -c 'import secrets; print("Trade1!" + secrets.token_urlsafe(32))')"
uvicorn trade_bot.main:app --reload
```

The credential checks are local shape checks only: values must be present, ASCII, whitespace-free, and must not identify live/real/production/mainnet credentials. The application does not validate credentials over the network and does not expose their values in public outputs.

Create the five runtime testnet approval scopes:

```bash
for scope in \
  human_testnet_approval_recorded \
  operational_tests_reviewed \
  paper_account_reviewed \
  phase_8_stability_reviewed \
  rollback_plan_reviewed; do
  curl -X POST http://localhost:8000/api/v1/operator/approvals \
    -H "Authorization: Bearer ${OPERATOR_TOKEN}" \
    -H "Content-Type: application/json" \
    -d "{\"approval_type\":\"testnet_readiness\",\"scope\":\"${scope}\",\"reason\":\"Reviewed report-only runtime testnet readiness gate\",\"operator_label\":\"local-operator\"}"
done
```

Check the runtime gate:

```bash
curl http://localhost:8000/api/v1/operator/testnet-readiness
curl http://localhost:8000/api/v1/operator/status
```

Expected interpretation: `ready: true` on `/api/v1/operator/testnet-readiness` can coexist with `runtime_exchange_enabled: false` and disabled broker/client capabilities. That is correct for Phase 17 and remains correct in Phase 24.

## Phase 18 Testnet Adapter Skeleton

- `trade_bot.exchange.binance_testnet` defines a Binance spot testnet adapter interface/skeleton for future work.
- The adapter is hard-disabled: `adapter_enabled: false`, `runtime_exchange_enabled: false`, no network client is constructed, and credential values are not used.
- Runtime methods for fetch/place/cancel operations raise deterministic `DisabledExchangeOperation` exceptions and perform no exchange I/O.
- `/api/v1/operator/testnet-readiness` and `/api/v1/operator/status` expose adapter metadata as a blocked capability without secrets, absolute paths, authorization headers, or credential values.
- Readiness `ready: true` still does not enable adapter operations. A future phase must explicitly design and enable runtime exchange behavior before any connectivity exists.
- Still excluded: Binance API calls, HTTP/websocket exchange connectivity, live trading, testnet runtime trading loops, exchange order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, and credential use beyond local readiness/config shape checks.

## Phase 19 Adapter Contract Validation And Dry-Run Signing

- `trade_bot.exchange.binance_testnet` now includes pure local request contract validation for the future Binance spot testnet adapter.
- Allowed operations remain the existing disabled adapter methods: `fetch_account`, `fetch_order`, `fetch_open_orders`, `place_order`, and `cancel_order`.
- Contract validation is limited to `BTCUSDT`, validates required parameters, `BUY`/`SELL` side shape, Phase 19 `MARKET` order design, timestamp and `recvWindow` shape, and deterministic canonical payload construction.
- Dry-run signing uses HMAC-SHA256 only with an explicitly provided in-memory fixture secret. It does not read `Settings`, environment variables, `.env`, or configured Binance credential fields.
- Readiness metadata reports that contract validation and dry-run signing design exist, while `adapter_enabled: false`, `runtime_exchange_enabled: false`, network client construction, exchange I/O, order placement/canceling, and runtime loops remain unavailable.
- Public readiness/status outputs do not expose secrets, signatures, authorization headers, credential values, absolute paths, or runtime exchange controls.
- Still excluded: Binance API calls, HTTP/websocket exchange connectivity, Binance SDK imports, live trading, testnet runtime trading loops, exchange order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, and real credential use.

## Phase 20 Offline Request Artifact Review/Export

- `build_binance_testnet_request_review_artifact()` accepts a validated dry-run request contract and returns a deterministic redacted review artifact with operation, symbol, side/type when applicable, canonical payload, timestamp metadata, validation status, blocked capabilities, `report_only: true`, and `runtime_exchange_enabled: false`.
- Artifact generation does not sign payloads, read `Settings`, read environment credentials, construct executable HTTP requests, construct exchange URLs, create clients, or perform network I/O.
- Contract validation now rejects unknown and credential-like parameters before artifact generation. Artifact serialization still redacts sensitive parameter names as a defense-in-depth boundary.
- `LocalRequestArtifactRepository` can write sanitized JSON artifacts atomically under a configured local directory using only relative `.json` paths. It rejects absolute paths, URL-like paths, traversal outside the base directory, UNC-style paths, and non-JSON outputs.
- `/api/v1/operator/status` and `/operator` expose only read-only metadata that artifact review/export capability exists. No artifact mutation endpoint is exposed in Phase 20.
- Safe review workflow: build a contract with `validate_binance_spot_testnet_contract()`, generate an artifact with a timezone-aware `generated_at`, convert it with `request_review_artifact_to_dict()`, and optionally export it through `LocalRequestArtifactRepository(base_dir).export_json(artifact, "review/name.json")`.
- Public outputs and exported JSON must not include signatures, fixture secrets, configured Binance credentials, authorization headers, absolute local paths, or runtime exchange controls.
- Still excluded: Binance API calls, HTTP/websocket exchange connectivity, Binance SDK imports, live trading, testnet runtime trading loops, exchange order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, and real credential use.

## Phase 21 Human Artifact Review And Approval Binding

- `/api/v1/operator/artifact-reviews` lists sanitized local artifact review records. Detail reads are available at `/api/v1/operator/artifact-reviews/{review_id}`.
- `POST /api/v1/operator/artifact-reviews` creates a pending local review and requires `Authorization: Bearer ${OPERATOR_TOKEN}`. The request stores `artifact_digest`, reason, operator label, and timestamps only; it does not store raw artifact files or credentials.
- `POST /api/v1/operator/artifact-reviews/{review_id}/decision` records an `approved` or `rejected` decision with reviewer label and reason. It also requires `Authorization: Bearer ${OPERATOR_TOKEN}`.
- Runtime readiness now includes `testnet_artifact_reviewed`, but that scope is satisfied only by an approved artifact review bound to a SHA-256 artifact digest. A generic approval record with that scope is ignored.
- Rejected artifact reviews remain audit evidence but do not satisfy readiness. Approved reviews affect only the report-only runtime testnet gate and its nested status inside the pre-testnet package.
- Workflow: export a redacted offline artifact, inspect its `artifact_id` digest, create an artifact review using that digest, record an approved/rejected decision, then inspect `/api/v1/operator/testnet-readiness` and `/api/v1/operator/status`.
- Still excluded: Binance API calls, HTTP/websocket exchange connectivity, Binance SDK imports, live trading, testnet runtime trading loops, exchange order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, and real credential use.

## Phase 22 Operator UX For Artifact Review

- `/operator` now shows a lightweight artifact-review workflow with the current sanitized review list/status, a create-review form, and an approve/reject decision form.
- The forms reuse the existing protected Phase 21 endpoints: `POST /api/v1/operator/artifact-reviews` and `POST /api/v1/operator/artifact-reviews/{review_id}/decision`.
- The local operator must type the bearer token into the form for each protected action. The page does not persist the token in browser storage, and public read endpoints still do not reveal token configuration state.
- Browser rendering uses text-only DOM updates for API data. Untrusted API content is not injected as raw HTML.
- Public API and console output remain sanitized: no raw artifact bodies, signatures, credential values, authorization header values, absolute paths, exchange URLs, or runtime exchange controls are exposed.
- Still excluded: Binance API calls, HTTP/websocket exchange connectivity, Binance SDK imports, live trading, testnet runtime trading loops, exchange order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, and real credential use.

## Phase 23 Dry-Run Execution Planner

- `trade_bot.operations.execution_planner` converts already validated dry-run request contracts into non-executable execution plans.
- `/api/v1/operator/execution-plan/preview` exposes a read-only preview using query parameters for the existing validated contract shape. It does not require or store an operator token because it does not mutate state.
- Plans include operation metadata, symbol, side/type/quantity when applicable, a canonical payload SHA-256 digest/reference, risk and safety checks, approved artifact evidence when referenced, creation time, blockers, and blocked capabilities.
- Plans always return `executable: false` and `runtime_exchange_enabled: false`. A plan is not authorization to execute.
- If `artifact_digest` is supplied, the digest must have a reviewed and approved local artifact review. Missing, pending, or rejected digest evidence blocks the plan.
- Plan outputs do not include signatures, secrets, authorization headers, credential values, raw artifact content, raw canonical payloads, executable URLs, absolute paths, or runtime exchange controls.
- Still excluded: Binance API calls, HTTP/websocket exchange connectivity, Binance SDK imports, live trading, testnet runtime trading loops, exchange order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, and real credential use.

## Phase 24 Testnet Client Boundary

- `trade_bot.exchange.binance_testnet` now defines pure future-client boundary types: `BinanceSpotTestnetClient`, `TestnetClientRequestEnvelope`, `TestnetClientResponseEnvelope`, and `TestnetClientCapabilityReport`.
- `create_binance_spot_testnet_client()` fails closed with `DisabledTestnetClientBoundary`; it does not construct an HTTP session, websocket, Binance SDK client, signer, or credential-bearing object.
- `/api/v1/operator/status` and `/api/v1/operator/testnet-readiness` expose `testnet_client_boundary` metadata with `client_enabled: false`, `runtime_exchange_enabled: false`, `network_client_instantiated: false`, and `credential_values_used: false`.
- Existing adapter/runtime flags remain hard-disabled and true values are rejected by configuration validation.
- No exchange endpoint was added. The dry-run execution planner remains non-executable and does not call the client boundary factory.
- Still excluded: Binance API calls, HTTP/websocket exchange connectivity, Binance SDK imports, live trading, testnet runtime trading loops, exchange order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, and real credential use.

## Phase 25 Read-Only Testnet Connectivity Design Gate

- `trade_bot.operations.read_only_connectivity_gate` defines a pure local report for a future read-only connectivity gate. It performs no HTTP, websocket, Binance SDK, credential, signing, or exchange I/O work.
- `/api/v1/operator/read-only-connectivity-gate` returns the sanitized report. `/api/v1/operator/status` and `/operator` link to the same gate metadata.
- Future read-only operations are design-only: `ping`, `server_time`, and `exchange_info` are allowed design candidates; `account_snapshot` remains pending because it needs credential policy before implementation.
- Forbidden operations remain explicit: order placement, order cancellation, runtime trading loops, strategy execution loops, live/real mode, shorts, leverage, margin, futures, and withdrawals.
- Gate approvals are separate from pre-testnet and runtime-testnet approvals. Use `approval_type: "read_only_connectivity_approval"` with the required scopes returned by the gate report.
- `read_only_connectivity_gate_ready: true` means only that the local design gate was reviewed. It does not enable networking, runtime exchange behavior, credentials, orders, cancellations, or trading loops.
- `read_only_connectivity_enabled`, `runtime_exchange_enabled`, `network_calls_enabled`, and `credential_values_used` remain `false` in every Phase 25 output.
- Still excluded: Binance API calls, HTTP/websocket exchange connectivity, Binance SDK imports, live trading, testnet runtime trading loops, exchange order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, and real credential use.

## CI And Release Guardrails

Before tagging, packaging, or handing this service to a testnet-runtime implementation phase, run and archive the output from:

```bash
pytest
ruff check .
mypy src tests
```

Release automation must remain non-secret and non-deploying at this phase. Do not add publish jobs, deployment jobs, exchange credentials, Binance connectivity checks, or testnet runtime smoke tests until a separate approved runtime phase exists.

## Operator Console / Admin Plan

The operator experience starts as a read-only console backed by safe APIs before any richer frontend is added.

- Dashboard overview: show `/health`, `/ready`, current `EXECUTION_MODE`, database readiness, and the `/api/v1/operator/status` summary.
- Safety gates: show offline import, offline backtest, paper operation, and testnet readiness gate reports with clear blocked reasons.
- Run history: show sanitized local run records for imports, backtests, and paper operations with fingerprints, provenance, status, outcome, summary, and error.
- Paper account: show `/api/v1/paper/account` and `/api/v1/paper/orders` only when `EXECUTION_MODE=paper`; keep reset as the only existing paper mutation and keep it mode-gated.
- Imports and backtests: show local import/backtest inputs, provenance, generated reports, metrics, and benchmark comparisons.
- Testnet readiness: show broker capability contracts, safety checklist status, pending human approval criteria, and the explicit rule that readiness is report-only.
- Read-only connectivity gate: show allowed future read-only operation design, forbidden trading operations, separate approval scopes, failure policy, and disabled runtime flags.
- Manual approvals: record approval criteria in the local audit-only approval store. Approval criteria must be explicit and reviewed by a human before any future runtime connectivity work.
- Logs and audit: expose sanitized run records, approval records, and pause lifecycle events before adding operational mutations.
- Pause and rollback: expose local pause state and report-only rollback readiness. Pause blocks operational gates, while rollback remains manual and non-destructive.

The console must not expose credentials, live mode toggles, exchange order controls, withdrawal controls, margin/futures controls, or runtime exchange connectivity controls.

Indicator settings are validated as nested settings and can be overridden with `__` separated environment variables, for example `MOVING_AVERAGES__TYPE=SMA`.

| Setting | Default | Purpose |
|---|---:|---|
| `MOVING_AVERAGES__TYPE` | `EMA` | Moving average type. Allowed values: `SMA`, `EMA`. |
| `MOVING_AVERAGES__PERIODS` | `(10, 50, 150, 250)` | Moving average periods used by later strategy layers. |
| `MOVING_AVERAGES__SLOPE_LOOKBACK` | `5` | Lookback for slope helpers. |
| `DMI_ADX__ADX_SMOOTHING` | `14` | ADX Wilder smoothing period. |
| `DMI_ADX__DI_LENGTH` | `14` | DMI period. |
| `DMI_ADX__KEY_LEVEL` | `23.0` | Force classification threshold. |
| `SQUEEZE_MOMENTUM__BB_LENGTH` | `20` | Bollinger Band length. |
| `SQUEEZE_MOMENTUM__BB_MULTIPLIER` | `2.0` | Bollinger Band standard deviation multiplier. |
| `SQUEEZE_MOMENTUM__KC_LENGTH` | `20` | Keltner Channel length. |
| `SQUEEZE_MOMENTUM__KC_MULTIPLIER` | `1.5` | Keltner Channel range multiplier. |
| `SQUEEZE_MOMENTUM__USE_TRUE_RANGE` | `true` | Use true range instead of high-low range for Keltner Channels. |

Market structure settings are also validated as nested settings.

| Setting | Default | Purpose |
|---|---:|---|
| `DOW__PIVOT_LEFT` | `3` | Left-side bars required for confirmed pivot detection. |
| `DOW__PIVOT_RIGHT` | `3` | Right-side bars required before a pivot is emitted. |
| `DOW__MINIMUM_ATR_DISTANCE` | `0.5` | Minimum distance from the previous same-kind pivot, expressed in ATR multiples. |
| `WYCKOFF__ENABLED` | `true` | Enables conservative Wyckoff heuristic classification. |
| `WYCKOFF__MINIMUM_RANGE_BARS` | `20` | Prior range length used by Wyckoff heuristics. |
| `WYCKOFF__VOLUME_AVERAGE_LENGTH` | `20` | Volume average length used by Wyckoff confidence heuristics. |
| `WYCKOFF__DISTRIBUTION_BLOCK_THRESHOLD` | `75` | Upper-range percentage threshold for possible distribution. |
| `ELLIOTT__ENABLED` | `false` | Keeps experimental Elliott scaffolding disabled by default. |

Strategy risk settings are validated as nested settings.

| Setting | Default | Purpose |
|---|---:|---|
| `RISK__RISK_PER_TRADE` | `0.005` | Fraction of equity risked per trade candidate. |
| `RISK__MAXIMUM_OPEN_POSITIONS` | `1` | Maximum concurrently open strategy positions. |
| `RISK__MAXIMUM_DAILY_LOSS` | `0.015` | Daily loss fraction limit. |
| `RISK__MAXIMUM_WEEKLY_LOSS` | `0.03` | Weekly loss fraction limit. |
| `RISK__MINIMUM_RISK_REWARD` | `1.8` | Minimum target-to-risk ratio. |
| `RISK__MAXIMUM_CONSECUTIVE_LOSSES` | `3` | Loss streak limit before rejection. |
| `RISK__COOLDOWN_BARS_AFTER_LOSS` | `2` | Bars required after a loss before new risk is allowed. |
| `STOP_LOSS__METHOD` | `swing_atr` | Stop method used by the pure strategy foundation. |
| `STOP_LOSS__ATR_LENGTH` | `14` | ATR length expected by the stop-loss layer. |
| `STOP_LOSS__ATR_BUFFER` | `0.25` | ATR multiple subtracted from the swing reference. |

Backtest settings are validated as nested settings and are used only by offline backtesting helpers.

| Setting | Default | Purpose |
|---|---:|---|
| `BACKTEST__INITIAL_BALANCE` | `10000` | Starting quote balance for offline simulations. |
| `BACKTEST__QUOTE_ASSET` | `USDT` | Quote asset label for reports. |
| `BACKTEST__MAKER_FEE` | `0.001` | Default maker fee rate reserved for backtest configuration. |
| `BACKTEST__TAKER_FEE` | `0.001` | Fee rate applied to simulated market entries, exits, and stops. |
| `BACKTEST__SLIPPAGE_PERCENTAGE` | `0.0005` | Adverse slippage applied to simulated fills. |

Paper trading settings are validated as nested settings and are used only by the local paper broker when `EXECUTION_MODE=paper` or when tests inject the dependency directly.

| Setting | Default | Purpose |
|---|---:|---|
| `PAPER_TRADING__INITIAL_BALANCE` | `10000` | Starting virtual quote balance. |
| `PAPER_TRADING__QUOTE_ASSET` | `USDT` | Quote asset label. |
| `PAPER_TRADING__BASE_ASSET` | `BTC` | Base asset label. |
| `PAPER_TRADING__MAKER_FEE` | `0.001` | Reserved maker fee setting. |
| `PAPER_TRADING__TAKER_FEE` | `0.001` | Fee rate applied to simulated market fills. |
| `PAPER_TRADING__SLIPPAGE_PERCENTAGE` | `0.0005` | Adverse slippage applied to simulated market fills. |
| `PAPER_TRADING__STATE_FILE` | `data/paper_state.json` | Local JSON file used to persist virtual account state. |
| `PAPER_TRADING__MINIMUM_NOTIONAL` | `0` | Minimum simulated order notional. |

Testnet adapter settings are validated as nested settings and are hard-disabled in Phase 25.

| Setting | Default | Purpose |
|---|---:|---|
| `TESTNET_ADAPTER__ADAPTER_NAME` | `binance_spot_testnet` | Metadata name for the future Binance spot testnet adapter skeleton. |
| `TESTNET_ADAPTER__ADAPTER_ENABLED` | `false` | Must remain false in Phase 25; true values are rejected. |
| `TESTNET_ADAPTER__RUNTIME_EXCHANGE_ENABLED` | `false` | Must remain false in Phase 25; true values are rejected. |

## Phase 1 Scope

- FastAPI app with `/health` and `/ready`.
- Pydantic Settings validation.
- Async SQLAlchemy 2 database setup.
- Alembic migration for foundation tables.
- Minimal audit-ready models for candles, signals, orders, trades, positions, bot events, strategy runs, and configuration versions.
- Docker image running as a non-root user.

## Phase 2 Indicator Foundation

- Pure list-based SMA, EMA, moving average slope, percent distance, cross count, and relation helpers.
- True range and Wilder ATR.
- DMI, DX, ADX, ADX slope, key-level cross, and force classification helpers.
- Bollinger Bands, Keltner Channels, squeeze active/released booleans, numerical momentum, and momentum classifications.
- Indicator configuration defaults and validation.

## Phase 3 Market Structure Foundation

- Confirmed pivot highs/lows with explicit `confirmed_index` and no emitted pivot before the right-side window closes.
- Dow labels for higher highs, higher lows, lower highs, and lower lows plus bullish, bearish, lateral, change-of-character, and break-of-structure state where confirmed pivots allow it.
- Support and resistance levels derived only from confirmed pivots.
- Conservative Wyckoff heuristic classifier for possible accumulation, distribution, spring, upthrust, and neutral states. It is informational only and requires a following confirmation candle for spring/upthrust.
- Experimental Elliott wave scaffolding disabled by default and explicitly marked as having no trading decision authority.
- Market structure configuration defaults and validation.

## Phase 4 Strategy And Risk Foundation

- Typed strategy snapshots, signals, exit signals, condition audits, and strategy versioning.
- 4h long-context and 1h long-setup evaluation using closed-candle snapshots only.
- Pullback and breakout long trigger evaluators with pullback priority when both pass.
- Long invalidation, momentum-loss warning/stop-adjustment recommendation, and full-exit rules.
- Decimal-based position sizing, exchange filter checks, stop-loss validation, risk limits, and risk-manager rejection/acceptance.
- Execution state machine for `FLAT`, `LONG_PENDING`, `LONG_OPEN`, `EXIT_PENDING`, `PAUSED`, and `ERROR` without external orders.
- Strategy/risk/stop configuration defaults and validation.

## Phase 5 Offline Backtesting Foundation

- Pure candle, order, trade, position, configuration, and result models.
- Chronological closed-candle engine that passes only current and historical candles to strategy callbacks.
- Long-only spot portfolio accounting with Decimal cash, BTC quantity, fees, slippage, market exits, and stop execution.
- Deterministic performance metrics, BTC buy-and-hold benchmark, USDT hold benchmark, and JSON/HTML reports.
- No DB, FastAPI, exchange, paper, testnet, live, short, leverage, or margin execution behavior.

## Phase 6 Safe Paper Trading

- Local `PaperBroker` implementing the broker protocol without Binance, HTTP, websocket, or credential usage.
- Deterministic market-order fill simulation with Decimal balances, fees, adverse slippage, and long-only spot accounting.
- JSON paper state persistence with atomic file replacement for restart-safe virtual account state.
- Safe query/reset API endpoints at `/api/v1/paper/account`, `/api/v1/paper/orders`, and `/api/v1/paper/reset` gated behind `EXECUTION_MODE=paper` unless tests inject the dependency.
- No Binance orders, testnet runtime, live mode, shorts, leverage, margin, futures, or withdrawals.

## Phase 7 Local Data Ingestion

- Local/static CSV historical candle import with required `opened_at`, `open`, `high`, `low`, `close`, and `volume` columns.
- Validation for timezone-aware timestamps, chronological order, unique open times, valid OHLC ranges, non-negative volume, and explicit source metadata.
- Async candle repository methods for inserting, upserting, and querying candles by symbol, timeframe, and optional open-time range while preserving the existing `(symbol, timeframe, opened_at)` uniqueness boundary.
- Import audit events are recorded through the existing `BotEvent` model with local source metadata and inserted/updated counts.
- No Binance API calls, HTTP/websocket exchange connectivity, credentials usage, strategy execution loop, order placement, live mode, or testnet trading loop.

## Out Of Scope

- Binance API calls.
- Binance order placement.
- Live mode or real trading mode.
- Exchange strategy execution loops.
- Testnet runtime execution.
- Exchange market orders or exchange execution.
