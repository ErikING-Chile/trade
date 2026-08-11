# Implementation Plan

Phase 1 builds the project foundation only. The goal is to make future trading work safer by establishing configuration, persistence, migrations, and verification before any exchange behavior exists.

## Completed Work Units

| Work unit | Outcome |
|---|---|
| Project skeleton | Python 3.12 `src/trade_bot` layout with package metadata. |
| Runtime configuration | Pydantic Settings with restricted execution modes and Binance placeholders. |
| API foundation | FastAPI app with `/health` and `/ready`. |
| Persistence foundation | Async SQLAlchemy 2 session management and typed models. |
| Migrations | Alembic setup with initial schema migration. |
| Runtime packaging | Dockerfile, compose stack, `.dockerignore`, and `.env.example`. |
| Verification | Pytest coverage for config validation and API health/readiness. |

## Phase 2 Foundation Progress

| Work unit | Outcome |
|---|---|
| Moving averages | Pure SMA, EMA, slope, percent distance, recent cross count, and relation helpers. |
| Volatility | True range and Wilder ATR. |
| Trend force | DMI, DX, ADX, ADX slope, key-level cross, and force classification helpers. |
| Squeeze momentum | Bollinger Bands, Keltner Channels, squeeze active/released state, numerical momentum, and classifications. |
| Indicator configuration | Validated defaults for moving averages, DMI/ADX, and squeeze momentum. |
| Verification | Deterministic unit tests for known values and crafted indicator states. |

## Phase 3 Market Structure Progress

| Work unit | Outcome |
|---|---|
| Confirmed pivots | Pure pivot high/low detection with `confirmed_index` and append-only availability semantics. |
| Dow structure | Higher high, higher low, lower high, lower low labels plus bullish, bearish, lateral, change-of-character, and break-of-structure state. |
| Support and resistance | Levels derived from confirmed pivots with optional same-kind merge tolerance. |
| Wyckoff heuristics | Informational classifier for possible accumulation, distribution, spring, upthrust, and neutral states with confidence, reasons, and variables. |
| Elliott scaffolding | Experimental informational module disabled by default and without trading decision authority. |
| Market structure configuration | Validated defaults for Dow pivots, Wyckoff heuristics, and Elliott disabled state. |
| Verification | Deterministic unit tests proving no pre-confirmation pivot availability and Phase 3 classifications. |

## Phase 4 Strategy And Risk Progress

| Work unit | Outcome |
|---|---|
| Strategy models | Typed snapshots, signal/exit models, condition audits, and strategy versioning. |
| Context and setup | Pure 4h long-context and 1h long-setup checks using closed-candle snapshots only. |
| Entry rules | Pullback and breakout long trigger evaluators with explicit audits and pullback priority. |
| Exit rules | Long invalidation, momentum-loss warning/stop-adjustment, and full-exit rules. |
| Risk foundation | Decimal position sizing, exchange filters, stop-loss validation/fallback, limit checks, and signal risk manager. |
| Execution state | Pure state machine for flat, pending, open, exit, paused, and error states without orders. |
| Configuration | Validated risk and stop-loss defaults from the Phase 4 spec. |
| Verification | Deterministic tests for strategy decisions, risk rejection/acceptance, limits, stops, and state transitions. |

## Phase 5 Backtesting Progress

| Work unit | Outcome |
|---|---|
| Backtest models | Typed candles, config, strategy intents, positions, orders, trades, contexts, and results. |
| Backtest engine | Chronological closed-candle loop with sorted/unique validation and history-only strategy callback input. |
| Portfolio accounting | Long-only spot cash/BTC accounting with Decimal fills, taker fees, slippage, exits, and stop-loss simulation. |
| Metrics and benchmarks | Total/annualized return, drawdown, profit factor, win rate, expectancy, streaks, fees, gross/net result, Sharpe/Sortino approximations, BTC buy-and-hold, and USDT hold. |
| Reports | Deterministic JSON-serializable payloads plus simple local HTML report helpers. |
| Configuration | Validated backtest defaults for initial balance, quote asset, maker/taker fees, and slippage. |
| Verification | Deterministic tests for candle validation, no-look-ahead callback history, fees/slippage, stops, accounting, metrics, benchmarks, and reports. |

## Phase 6 Safe Paper Trading Progress

| Work unit | Outcome |
|---|---|
| Paper models | Typed orders, fills, position, account state, and order enums using Decimal money/quantity fields. |
| Broker boundary | Async broker protocol plus local `PaperBroker`; Binance testnet placeholder raises `NotImplementedError`. |
| Fill simulation | Deterministic long-only spot market fills with taker fees, adverse slippage, idempotent client order IDs, and explicit rejections. |
| State persistence | Local JSON state store persists/reloads virtual account state and writes atomically via temporary file replacement. |
| Paper API | Dependency-injectable `/api/v1/paper/account`, `/api/v1/paper/orders`, and `/api/v1/paper/reset` endpoints gated by paper execution mode. |
| Configuration | Validated paper defaults for virtual balance, assets, fees, slippage, minimum notional, and state file path. |
| Verification | Deterministic tests for broker behavior, no external exchange path, fills, rejections, idempotency, persistence, and API query/reset. |

## Phase 7 Safe Data Ingestion Progress

| Work unit | Outcome |
|---|---|
| Local candle import | CSV importer reads local/static historical candles only. |
| Validation and provenance | Ingestion requires timezone-aware sorted candles, unique open times, valid OHLCV values, and source metadata. |
| Candle repository | Async repository can insert, upsert, and query candles by symbol, timeframe, and open-time range while preserving existing uniqueness. |
| Audit trail | Imports record `historical_candle_import` events through the existing `BotEvent` audit model. |
| Verification | Unit tests cover validation, CSV ingestion, repository write behavior, updates, and audit payloads. |

## Phase 8 Operational Safety Progress

| Work unit | Outcome |
|---|---|
| Configuration gates | Pure gate reports evaluate whether offline import, offline backtest, and paper operations are allowed for the current settings and safety boundaries. |
| Run observability | Local typed run records capture workflow type, config/input fingerprints, provenance, timestamps, outcome, summary, and error without requiring a migration. |
| Paper operational safety | Paper API access now uses the shared paper-operation gate; tests cover query/reset gating, local-only broker behavior, deterministic persistence, and safe failures. |
| Testnet readiness | Pure readiness report evaluates prerequisites and reasons only; it never creates a client, opens a socket, or runs a trading loop. |
| Verification | Focused operation tests cover gates, run records, no exchange connectivity path, safe failures, and report-only testnet readiness. |

## Phase 9 Testnet Preparation And Operator Foundation Progress

| Work unit | Outcome |
|---|---|
| Testnet broker contracts | Pure report-only broker capability contracts mark exchange connectivity, order placement, and runtime trading loops as disabled. |
| Safety checklist | Testnet readiness includes explicit safety checklist items for BTC/USDT spot-only scope, no margin/futures, report-only evaluation, and disabled runtime exchange behavior. |
| Human approval criteria | Testnet readiness remains blocked until all required human approval criteria are explicitly supplied by a caller. |
| Operator/admin foundation | Read-only `/api/v1/operator/status` summarizes mode, safety gates, paper account endpoint availability, testnet readiness, run-record coverage, dashboard areas, and allowed admin controls. |
| Operator console plan | README documents the intended dashboard, run history, paper account, imports/backtests, safety gates, readiness, manual approvals, and logs/audit flow. |
| Verification | Focused tests cover report-only readiness, disabled exchange capabilities, explicit approvals, and the read-only operator status endpoint. |

## Phase 10 Operator Console And Auth Boundary Progress

| Work unit | Outcome |
|---|---|
| Operator auth boundary | `OPERATOR_TOKEN` config and bearer-token dependency lock admin mutations when no token is configured and reject missing/invalid tokens when configured. |
| Paper reset protection | `POST /api/v1/paper/reset` now requires operator auth in addition to the existing paper-mode gate. |
| Operator console | `/operator` serves a lightweight read-only HTML console foundation linking to health, readiness, and operator status. |
| Status redaction | `/api/v1/operator/status` no longer exposes the local paper state path and reports only the storage kind. |
| Verification | Focused tests cover auth lockout, invalid/valid token behavior, status redaction, and the operator console route. |

## Phase 11 Run History And Audited Approvals Progress

| Work unit | Outcome |
|---|---|
| Run-history APIs | `/api/v1/operator/runs` and `/api/v1/operator/runs/{run_id}` expose read-only local Phase 8 run records with sanitized public payloads. |
| Approval audit store | Local JSON approval records capture type, scope, reason, operator label, timestamps, status, and revocation metadata without migrations or exchange behavior. |
| Approval admin boundary | Approval create/revoke endpoints require `OPERATOR_TOKEN`; when the token is unset or invalid, mutations fail safely. |
| Readiness integration | Active `testnet_readiness` approval scopes satisfy matching report-only readiness approval criteria but do not enable runtime trading or exchange connectivity. |
| Operator console | `/operator` now shows links and lightweight JSON views for status, run history, approval state, readiness, and explicit admin boundaries. |
| Verification | Focused tests cover run-history endpoints, path/secret redaction, approval auth boundaries, approval lifecycle, readiness integration, and absence of exchange behavior. |

## Phase 12 Logs, Audit Views, Pause, And Rollback Progress

| Work unit | Outcome |
|---|---|
| Operational audit view | `/api/v1/operator/audit` combines sanitized local run records, operator approvals, and pause lifecycle events without exposing absolute paths or secrets. |
| Pause state store | Local JSON pause state records paused/resumed events with reason, operator label, and timestamps. Pause/resume mutations require `OPERATOR_TOKEN` and fail safely when unset or invalid. |
| Gate integration | Active pause state blocks `/ready`, paper-operation gates, and status gate reports while read-only operator endpoints remain readable. |
| Rollback procedure | `/api/v1/operator/rollback` returns a manual, report-only rollback checklist and never performs destructive rollback, file restore, order placement, or order cancellation. |
| Operator console | `/operator` now links and loads audit entries, pause state, rollback procedure, run history, approvals, status, and admin-boundary sections. |
| Documentation | README documents Phase 12 endpoints, configuration, token-protected pause usage, audit reporting, rollback reporting, and exclusions. |
| Verification | Focused tests cover auth boundaries, pause lifecycle, gate/readiness integration, sanitized audit outputs, rollback report-only behavior, and absence of exchange behavior. |

## Phase 13 Security, Deployment, And Auth Hardening Progress

| Work unit | Outcome |
|---|---|
| Operator token hardening | Configured `OPERATOR_TOKEN` values must be strong non-placeholder ASCII tokens; local empty tokens still fail closed for mutations, while production refuses to start without a strong token. |
| Public status hardening | `/api/v1/operator/status` no longer discloses whether an operator token is configured and reports only non-secret auth/deployment posture. |
| Paper read hardening | Missing local paper-state files are no longer created by pure read paths; state files are created only by mutations/persistence writes. |
| Deployment guidance | Operator status and `/operator` document local/private-network admin guidance and CORS posture without exposing secrets or local paths. |
| Credential-looking examples | Runtime and `.env.example` database defaults omit embedded username/password-style values; Docker compose credentials are explicitly marked local-only placeholders. |
| Verification | Focused tests cover strong-token validation, production refusal, non-disclosing status output, side-effect-free paper reads, and existing no-exchange behavior. |

## Phase 14 Pre-Testnet Readiness Packaging Progress

| Work unit | Outcome |
|---|---|
| Final readiness package | `trade_bot.operations.pre_testnet_readiness` aggregates quality/run evidence, auth posture, pause/rollback availability, run/audit/approval state, paper/backtest/import readiness, legacy testnet readiness, and explicit human approval requirements. |
| Report-only API | `/api/v1/operator/pre-testnet` exposes the sanitized package without secrets, authorization headers, absolute paths, credential values, precise token configured state, or runtime exchange controls. |
| Operator console | `/operator` links and loads the pre-testnet package as a dedicated readiness section. |
| Human approval flow | README documents required Phase 14 approval scopes, required evidence, approver responsibility, invalidation conditions, and still-blocked capabilities. |
| CI/release guardrails | README documents safe local guardrail commands and blocks publish/deploy/exchange runtime automation for this phase. |
| Verification | Focused tests cover aggregation, required approvals, production/auth posture, sanitized public output, side-effect-free package reads, and absence of exchange behavior. |

## Phase 15 Operational Evidence Capture Progress

| Work unit | Outcome |
|---|---|
| Evidence capture API | `POST /api/v1/operator/runs/evidence` records local audit-only successful markers for `offline_import`, `offline_backtest`, and `paper_operation`. |
| Auth boundary | Evidence mutation requires `OPERATOR_TOKEN`; missing or invalid bearer auth fails closed and does not write run records. |
| Safe gate checks | Evidence capture evaluates existing offline import, offline backtest, and paper-operation gates in safe local modes and never performs import/backtest/paper execution. |
| Sanitization | Evidence request reason, operator label, source, provenance, summaries, and public responses are sanitized for secrets, authorization text, and absolute local paths. |
| Readiness workflow | README documents generated-token setup, three evidence-marker requests, six pre-testnet approval-scope requests, and readiness progress checks. |
| Operator console | `/operator` includes a lightweight "Complete Readiness Evidence" section listing required run evidence and approval scopes. |
| Verification | Focused tests cover auth boundary, workflow validation, evidence sanitization, readiness improvement after records/approvals, and no exchange-runtime behavior. |

## Phase 16 Readiness Gate Separation Progress

| Work unit | Outcome |
|---|---|
| Readiness semantics | `/api/v1/operator/pre-testnet` now treats `ready` as pre-testnet package readiness and also exposes `pre_testnet_ready`, `runtime_testnet_ready`, `runtime_exchange_enabled: false`, and `report_only: true`. |
| Runtime boundary | The `runtime_boundary` section affirms exchange runtime remains disabled and points to nested `testnet_readiness` as a separate future runtime gate instead of blocking pre-testnet readiness. |
| Runtime report | Nested `testnet_readiness` remains report-only and can stay `ready: false` until testnet mode, safe placeholder credentials, and runtime testnet approval scopes are present. |
| Operator/docs | `/operator`, README, and this plan describe the two gates without implying permission to connect to an exchange. |
| Verification | Focused tests cover pre-testnet ready true while runtime testnet readiness is false, missing evidence/approvals blocking pre-testnet readiness, sanitization, and no exchange-runtime behavior. |

## Phase 17 Runtime Testnet Readiness Gate Progress

| Work unit | Outcome |
|---|---|
| Runtime gate metadata | `trade_bot.operations.testnet_readiness` now exposes report-only status, approval type, required/active/missing runtime approval scopes, blocked runtime capabilities, and `runtime_exchange_enabled: false`. |
| Safe credential checks | Testnet readiness performs only local presence/shape checks for placeholder/non-live credential values and never logs, exposes, or validates credentials over the network. |
| Runtime approval separation | Runtime readiness requires `approval_type: "testnet_readiness"` scopes and does not accept `pre_testnet_readiness` approvals as substitutes. |
| Operator API | `/api/v1/operator/testnet-readiness` exposes the runtime gate directly, while `/api/v1/operator/status` and `/api/v1/operator/pre-testnet` keep pre-testnet package readiness separate from runtime gate readiness. |
| Operator console/docs | `/operator`, README, and this plan document that `runtime_testnet_ready: true` is report-only and does not enable exchange connectivity, credential use, orders, cancellations, runtime loops, or live behavior. |
| Verification | Focused tests cover default false readiness, true readiness only with testnet mode plus safe placeholders plus runtime approvals, approval-type separation, disabled exchange capabilities, and sanitized public output. |

## Phase 18 Testnet Adapter Skeleton Progress

| Work unit | Outcome |
|---|---|
| Adapter skeleton | `trade_bot.exchange.binance_testnet` defines a Binance spot testnet adapter protocol/skeleton for future runtime work. |
| Hard-disabled runtime | All adapter fetch/place/cancel methods fail closed with deterministic `DisabledExchangeOperation` exceptions and no network/client/session construction. |
| Config gate | `TESTNET_ADAPTER__ADAPTER_ENABLED` and `TESTNET_ADAPTER__RUNTIME_EXCHANGE_ENABLED` default to false and true values are rejected for this phase. |
| Readiness/status metadata | `/api/v1/operator/testnet-readiness` and `/api/v1/operator/status` expose adapter metadata as disabled/report-only without exposing secrets or enabling operations. |
| Verification | Focused tests cover disabled operations, no network client instantiation, readiness true not enabling adapter operations, deterministic exceptions, and secret-free outputs. |

## Phase 19 Adapter Contract Validation And Dry-Run Signing Progress

| Work unit | Outcome |
|---|---|
| Contract model | `trade_bot.exchange.binance_testnet` defines pure local request contract models for the future Binance spot testnet adapter. |
| Validation boundary | Allowed operation names are limited to the disabled adapter methods; validation rejects unsupported operations, non-`BTCUSDT` symbols, missing parameters, invalid side/type values, invalid timestamp shape, invalid `recvWindow`, and unsafe order lookup shapes. |
| Canonical payloads | Valid contracts produce deterministic sorted query payload strings only; no execution URL, HTTP client, websocket, Binance SDK, or exchange session is constructed. |
| Dry-run signing design | HMAC-SHA256 signing is available only as a pure local helper using an explicitly provided in-memory fixture secret; it does not read `Settings`, environment variables, `.env`, or configured Binance credentials. |
| Readiness/status metadata | Adapter and runtime readiness expose contract-validation and dry-run-signing availability while keeping `adapter_enabled: false`, `runtime_exchange_enabled: false`, network clients disabled, Settings credential use false, and signatures out of public outputs. |
| Verification | Focused tests cover contract rejection, canonicalization determinism, fixture-only signing, secret-free public status, and readiness true not enabling adapter operations. |

## Phase 20 Offline Request Artifact Review/Export Progress

| Work unit | Outcome |
|---|---|
| Review artifact model | `trade_bot.exchange.binance_testnet` builds deterministic redacted review artifacts from validated dry-run contracts with operation, symbol, side/type, canonical payload, timestamp metadata, validation status, blocked capabilities, `report_only: true`, and `runtime_exchange_enabled: false`. |
| Sanitized export repository | `LocalRequestArtifactRepository` writes sanitized JSON artifacts atomically under a configured local directory and rejects absolute paths, URL-like paths, path traversal, UNC-style paths, and non-JSON outputs. |
| Contract hardening | Dry-run contract validation rejects unknown and credential-like parameters before artifact rendering/export. |
| Operator metadata | Runtime readiness and operator status report artifact review/export capability as report-only metadata without adding a mutation endpoint or exchange runtime controls. |
| Documentation | README documents the safe local review/export workflow and reiterates that artifacts must not include signatures, authorization headers, credential values, absolute paths, or executable exchange requests. |
| Verification | Focused tests cover deterministic artifacts, sanitized outputs, unsafe parameter rejection, local-only export paths, metadata integration, and the adapter remaining hard-disabled. |

## Phase 21 Human Artifact Review And Approval Binding Progress

| Work unit | Outcome |
|---|---|
| Artifact review model | `trade_bot.operations.artifact_reviews` records local review status, operator/reviewer labels, approved/rejected decisions, reason, SHA-256 artifact digest, created timestamp, and reviewed timestamp. |
| Local audit repository | `LocalArtifactReviewRepository` persists review records in local JSON via `ARTIFACT_REVIEWS_FILE` without storing raw artifact files, signatures, credential values, authorization headers, or absolute paths. |
| Operator API | `/api/v1/operator/artifact-reviews` and detail reads expose sanitized local review state. Create and decision mutations require `OPERATOR_TOKEN` and accept only digest-bound review metadata. |
| Readiness binding | Runtime testnet readiness requires `testnet_artifact_reviewed`, but that scope is activated only by an approved artifact review bound to a SHA-256 digest; generic approval records cannot satisfy it. |
| Operator console/docs | `/operator`, README, and this plan document the export artifact, review digest, record decision, and inspect readiness workflow while keeping runtime exchange disabled. |
| Verification | Focused tests cover review lifecycle, auth boundary, digest binding, rejection not satisfying readiness, approval satisfying only the intended report gate, sanitized outputs, and no exchange behavior. |

## Phase 22 Operator UX For Artifact Review Progress

| Work unit | Outcome |
|---|---|
| Operator console workflow | `/operator` now shows sanitized artifact review list/status plus create-review and approve/reject decision forms for digest-bound reviews. |
| Auth boundary | The forms reuse the existing protected Phase 21 artifact review APIs and require the local operator to type a bearer token for protected actions; no new mutation endpoint was added. |
| Browser safety | The console does not persist the operator token in browser storage and renders untrusted API content with text-only DOM APIs instead of raw HTML injection. |
| Sanitization and scope | Public outputs remain metadata-only: no raw artifact bodies, signatures, credential values, authorization header values, absolute paths, exchange URLs, or runtime exchange controls. |
| Verification | Focused tests cover operator page artifact-review UX, no token persistence/browser HTML injection APIs, existing auth boundaries, sanitized output, and disabled exchange behavior. |

## Phase 23 Dry-Run Execution Planner Progress

| Work unit | Outcome |
|---|---|
| Planner service | `trade_bot.operations.execution_planner` converts validated dry-run request contracts into metadata-only execution plans. |
| Runtime boundary | Plans always report `executable: false`, `runtime_exchange_enabled: false`, blockers, and blocked capabilities; a plan is not authorization to execute. |
| Artifact evidence | Plans that reference an artifact digest require a reviewed and approved digest-bound artifact review. Pending, missing, or rejected review evidence blocks the plan. |
| Read-only API | `/api/v1/operator/execution-plan/preview` previews plans from query parameters without mutation, token persistence, storage, exchange connectivity, or order execution. |
| Operator/docs | `/operator`, README, and this plan document planner usage and the strict disabled runtime boundary. |
| Sanitization | Plan outputs expose canonical payload digests/references only, not raw payloads, signatures, secrets, authorization headers, credential values, raw artifact content, absolute paths, executable URLs, or runtime controls. |
| Verification | Focused tests cover unreviewed/rejected artifact blockers, approved digest evidence, non-executable output, endpoint metadata, sanitization, side-effect-free reads, and absence of exchange behavior. |

## Phase 24 Testnet Client Boundary Progress

| Work unit | Outcome |
|---|---|
| Client protocol boundary | `trade_bot.exchange.binance_testnet` defines pure request/response envelope models and a future `BinanceSpotTestnetClient` protocol without HTTP, websocket, Binance SDK, or credential imports. |
| Fail-closed factory | `create_binance_spot_testnet_client()` always raises `DisabledTestnetClientBoundary`; no client/session/signer object is constructed. |
| Capability report | `TestnetClientCapabilityReport` exposes boundary metadata with `client_enabled: false`, `runtime_exchange_enabled: false`, `network_client_instantiated: false`, and `credential_values_used: false`. |
| Status/readiness integration | `/api/v1/operator/status` and `/api/v1/operator/testnet-readiness` include client-boundary metadata and a disabled broker capability while keeping existing adapter/runtime flags false. |
| Verification | Focused tests cover fail-closed factory behavior, inert envelopes, no network client/session construction, no credential access, config flag rejection, readiness true not creating a client, planner non-executability, and no exchange endpoints. |

## Phase 25 Read-Only Testnet Connectivity Design Gate Progress

| Work unit | Outcome |
|---|---|
| Local design model | `trade_bot.operations.read_only_connectivity_gate` models future read-only operation scope, forbidden trading operations, timeout/rate-limit/audit requirements, pause/rollback interaction, and failure policy without HTTP, websocket, Binance SDK, credential, or exchange I/O imports. |
| Approval separation | The design gate uses `approval_type: "read_only_connectivity_approval"` and dedicated scopes; `pre_testnet_readiness` and `testnet_readiness` approvals do not satisfy it. |
| Disabled runtime boundary | `read_only_connectivity_gate_ready` can become true while `read_only_connectivity_enabled`, `runtime_exchange_enabled`, `network_calls_enabled`, and `credential_values_used` remain false. |
| Read-only API/operator metadata | `/api/v1/operator/read-only-connectivity-gate`, `/api/v1/operator/status`, and `/operator` expose sanitized report-only metadata with no mutation or execution endpoint. |
| Verification | Focused tests cover false without approvals, ready with dedicated approvals while runtime flags stay false, approval separation, sanitized output, no network imports/calls, and no exchange/order/cancel endpoints. |

## Phase 26 First Read-Only Testnet Connectivity Progress

| Work unit | Outcome |
|---|---|
| Narrow runtime scope | Phase 26 implements exactly one real Binance spot testnet operation: unauthenticated `ping`. `server_time`, account endpoints, order placement, cancellation, websocket streaming, and runtime trading remain out of scope. |
| Explicit runtime enablement | `read_only_connectivity_runtime.enabled` defaults to false, so connectivity remains blocked unless pre-testnet readiness, runtime testnet readiness, read-only connectivity approvals, and the new Phase 26 runtime control are all satisfied together. |
| Fail-closed transport | `trade_bot.operations.read_only_connectivity_runtime` performs one short-lived HTTP request with bounded timeout, no retries, no credentials, no persistent session reuse, and conservative local minimum-interval rate limiting. |
| Audit trail | Every blocked, rate-limited, timeout, network-error, HTTP-error, or successful ping attempt is written to a local sanitized audit repository and surfaced through operator status plus `/api/v1/operator/read-only-connectivity/audit`. |
| Operator API/status | `POST /api/v1/operator/read-only-connectivity/ping` requires `OPERATOR_TOKEN`; `/api/v1/operator/status` distinguishes Phase 26 read-only connectivity runtime settings from `runtime_exchange_enabled: false`. |
| Verification | Focused tests cover config defaults/validation, gating, fail-closed behavior, timeout handling, rate-limit guard, audit persistence, protected API behavior, and proof that order/cancel/trading methods remain disabled. |

## Phase 27 Second Read-Only Testnet Connectivity Progress

| Work unit | Outcome |
|---|---|
| Narrow runtime scope | Phase 27 adds exactly one additional real Binance spot testnet operation: unauthenticated `server_time`. `exchange_info`, account endpoints, order placement, cancellation, websocket streaming, and runtime trading remain out of scope. |
| Shared safety envelope | `server_time` reuses the explicit runtime enable flag, testnet host check, readiness gates, pause gate, bounded timeout, no retries, and conservative local minimum-interval rate limiting already established for `ping`. |
| Audit metadata | Read-only connectivity audit records now distinguish `ping` versus `server_time` and capture minimal response metadata for `server_time` as `server_time_epoch_ms` without logging credentials, headers, or raw payloads. |
| Operator API/status | `POST /api/v1/operator/read-only-connectivity/server-time` requires `OPERATOR_TOKEN`; `/api/v1/operator/status` now reports both protected read-only operations while keeping `runtime_exchange_enabled: false`. |
| Verification | Focused tests cover config defaults/validation, gating, timeout/network/http failures, success metadata, audit listing, and proof that orders/cancel/trading methods remain disabled. |

## Phase 28 Bounded Market Metadata Progress

| Work unit | Outcome |
|---|---|
| Narrow runtime scope | Phase 28 adds exactly one additional real Binance spot testnet operation: unauthenticated bounded `exchange_info` for `BTCUSDT` only. Broad exchange catalog fetches, account endpoints, order placement, cancellation, websocket streaming, and runtime trading remain out of scope. |
| Shared safety envelope | Bounded `exchange_info` reuses the explicit runtime enable flag, exact canonical testnet base URL, readiness gates, operational pause gate, bounded timeout, no retries, append-only audit, and conservative local minimum-interval rate limiting already established for `ping` and `server_time`. |
| Sanitized metadata boundary | Success responses and audit metadata expose only a minimal BTCUSDT planning subset: symbol status, base/quote assets, precisions, and selected price/lot/min-notional filter metadata. Raw payloads, broader symbol lists, timezone, rate limits, and permissions are not returned. |
| Audit resilience | If the main read-only connectivity audit JSON persist fails, the runtime still preserves the typed outcome while durably writing a sibling recovery marker plus fallback sink so operator-visible degraded metadata survives reloads until the primary store successfully recovers. |
| Operator API/status | `POST /api/v1/operator/read-only-connectivity/exchange-info` requires `OPERATOR_TOKEN`; `/api/v1/operator/status` and `/operator` now distinguish all three protected read-only operations while keeping `runtime_exchange_enabled: false` and all order/trading capabilities disabled. |
| Verification | Focused tests cover config defaults/validation, gating, timeout/network/http failures, bounded success sanitization, audit listing, and proof that broader exchange metadata is not exposed. |

## Phase 29 Authenticated Read-Only Account Design Gate Progress

| Work unit | Outcome |
|---|---|
| Local design model | `trade_bot.operations.authenticated_read_only_gate` models the future authenticated read-only account scope, credential handling policy, signing policy, timeout/rate-limit policy, audit/redaction policy, allowed-fields policy, and fail-closed auth-failure policy without network, signing, or credential use. |
| Approval separation | The design gate uses `approval_type: "authenticated_read_only_design_approval"`; `pre_testnet_readiness`, `testnet_readiness`, and `read_only_connectivity_approval` scopes do not satisfy it. |
| Read-only API/operator metadata | `/api/v1/operator/authenticated-read-only-gate`, `/api/v1/operator/status`, and `/operator` expose sanitized design metadata and distinguish design-ready from connectivity-enabled. |
| Disabled auth boundary | Even when the design gate is ready, `authenticated_read_only_enabled`, `runtime_exchange_enabled`, `connectivity_enabled`, `credential_values_used`, and `signing_used` remain false. |
| Verification | Focused tests cover approval separation, report-only semantics, no network/auth/signing implementation, secret-free public output, and proof that no order or trading capability was added. |

## Phase 30 Exact Sanitized Authenticated Account Shape Progress

| Work unit | Outcome |
|---|---|
| Local response-shape model | `trade_bot.operations.authenticated_account_shape` defines the exact sanitized future `account_snapshot` response as pure local metadata with no authenticated fetch path. |
| Allowed-field boundary | Public top-level fields are bounded to `snapshot_kind`, `account_type`, `permissions`, `balances`, `as_of`, and `metadata`; balance rows are bounded to `asset`, `free`, `locked`, and `total`. |
| Decimal/asset/zero policy | Money and quantity values remain fixed-point strings, asset scope is limited to BTC and USDT, and zero-total balances are omitted to reduce operator noise. |
| Timestamp/audit policy | Raw exchange timestamps are excluded in favor of a redacted UTC ISO-8601 `as_of` field, while metadata-only audit references avoid raw payloads, credentials, headers, and executable transport details. |
| Read-only API/operator metadata | `/api/v1/operator/authenticated-read-only-shape`, `/api/v1/operator/status`, and `/operator` expose only the schema report and safe placeholder examples while all authenticated/runtime flags remain false. |
| Non-goals | No authenticated transport, signing, auth headers, raw account payload examples, order capabilities, websocket work, or runtime exchange enablement were added. |
| Verification | Focused tests prove the shape is bounded, disallowed raw fields stay excluded, public output remains secret-free, and the design stays report-only. |

## Phase 32 Pure Local Authenticated Mapping Fixtures Progress

| Work unit | Outcome |
|---|---|
| Local request/response fixtures | `trade_bot.operations.authenticated_read_only_fixtures` defines a pure local future `GET /api/v3/account` request fixture, a bounded safe placeholder raw account fixture, and the mapped Phase 30 sanitized response fixture. |
| Mapping boundary | Fixture metadata explicitly documents included and excluded field mappings, BTC/USDT-only balance filtering, zero-total omission, computed `total`, and redacted `as_of` handling without introducing authenticated transport. |
| Failure-policy examples | Structured design-only examples now cover invalid signature, timestamp drift, recvWindow expiry, permission denial, rate limiting, and service unavailability. All examples remain non-executable and add no runtime handlers. |
| Read-only API/operator metadata | `/api/v1/operator/authenticated-read-only-fixtures`, `/api/v1/operator/status`, and `/operator` expose only sanitized fixture/design metadata while `authenticated_read_only_enabled`, `transport_implemented`, `signing_implemented`, `auth_headers_constructed`, and `runtime_exchange_enabled` remain false. |
| Non-goals | No authenticated network requests, no signing implementation with configured secrets, no auth headers on the wire, no additional Binance API calls, no runtime failure handlers, and no order/trading capability were added. |
| Verification | Focused tests prove bounded fixture fields, safe placeholder-only raw fixture data, no secret/auth-header/signature exposure, no real transport/signing, and non-executable failure-policy examples. |

## Phase 33 Authenticated Transport Runtime Gate Design Progress

| Work unit | Outcome |
|---|---|
| Final local gate model | `trade_bot.operations.authenticated_transport_runtime_gate` defines the last pure local report before any future authenticated runtime step, including prerequisite gate state, reviewed artifact/account-shape requirements, credential custody prerequisites, signing/time-sync prerequisites, timeout/rate-limit prerequisites, audit prerequisites, and kill-switch conditions. |
| Approval separation | The gate uses `approval_type: "authenticated_transport_runtime_gate_approval"`; prior approval families do not satisfy it. |
| Operator visibility | `/api/v1/operator/authenticated-transport-runtime-gate`, `/api/v1/operator/status`, and `/operator` expose sanitized metadata and distinguish `design_ready` from `runtime_enabled`. |
| Disabled runtime boundary | Even when the design gate is ready, `runtime_enabled`, `authenticated_transport_enabled`, `authenticated_connectivity_enabled`, `transport_implemented`, `signing_implemented`, `auth_headers_constructed`, `runtime_exchange_enabled`, `credential_values_used`, and `settings_secrets_used` remain false. |
| Non-goals | No authenticated transport implementation, no signing with configured secrets, no auth headers on the wire, no new authenticated Binance API calls, no account runtime execution, and no order/trading capability were added. |
| Verification | Focused tests prove approval separation, prerequisite dependency, report-only semantics, secret-free public output, no authenticated transport/signing/connectivity path, and no order/trading capability. |

## Phase 34 Operator-Driven Approval Workflow Progress

| Work unit | Outcome |
|---|---|
| Workflow metadata | The authenticated transport runtime gate now exposes approval-workflow metadata that makes missing scopes explicit, explains why each scope matters, and states what evidence each scope is meant to represent. |
| Reused protected mutation surface | `/operator` drives the workflow through the existing protected approval APIs only: `POST /api/v1/operator/approvals` and `POST /api/v1/operator/approvals/{approval_id}/revoke`. No new unsafe mutation surface was added. |
| Operator visibility | `/api/v1/operator/status` now surfaces gate progress counts and the workflow metadata more clearly, while `/operator` renders a checklist plus record/revoke forms for `authenticated_transport_runtime_gate_approval`. |
| Report-only runtime boundary | Recording approvals still does not enable authenticated transport, signing, auth headers, authenticated network calls, account runtime execution, or exchange runtime flags. |
| Non-goals | No authenticated transport implementation, no signing with configured secrets, no auth headers on the wire, no extra Binance API calls, no new authenticated endpoints, and no order/trading capability were added. |
| Verification | Focused tests prove workflow visibility, approval-family separation, protected approval API reuse, report-only semantics, sanitized public output, and preserved backend auth boundaries. |

## Phase 35 Authenticated Runtime Preflight Checklist And Auth-Material Handling Rehearsal Progress

| Work unit | Outcome |
|---|---|
| Final local preflight report | `trade_bot.operations.authenticated_runtime_preflight` defines a pure local preflight report for the future first authenticated read-only runtime step, including a bounded nine-item checklist for gate completion, artifact review presence, account-shape approval, transport-boundary approval, runtime-gate approval, canonical base confirmation, operator auth posture, timeout/rate-limit/audit readiness, and kill-switch readiness. |
| Auth-material rehearsal metadata | The same report documents how future API key and API secret material must be provided, what is never persisted or logged, which operator-visible checkpoints must stay redacted, failure examples for missing/weak/malformed material, and the safe handling lifecycle. |
| Approval separation | The preflight uses `approval_type: "authenticated_runtime_preflight_approval"`; prior approval families do not satisfy its Phase 35 review scopes. |
| Operator visibility | `/api/v1/operator/authenticated-runtime-preflight`, `/api/v1/operator/status`, and `/operator` expose sanitized report-only metadata and keep the next-step stop boundary explicit. |
| Disabled runtime boundary | Even when the preflight reports ready, `authenticated_read_only_enabled`, `authenticated_connectivity_enabled`, `transport_implemented`, `signing_implemented`, `auth_headers_constructed`, `runtime_exchange_enabled`, `credential_values_used`, and `settings_secrets_used` remain false. |
| Non-goals | No authenticated transport implementation, no signing with configured secrets, no auth headers on the wire, no additional Binance API calls, no account runtime execution, and no order/trading capability were added. |
| Verification | Focused tests prove report-only semantics, approval-family separation, bounded checklist fields, secret-free public output, and absence of authenticated transport/signing implementation. |

## Phase 36 First Authenticated Read-Only Runtime Step Progress

| Work unit | Outcome |
|---|---|
| Single authenticated runtime operation | `trade_bot.operations.authenticated_read_only_runtime` adds exactly one protected Binance spot testnet authenticated request: `GET /api/v3/account` mapped to the `account_snapshot` operation only. |
| Shared safety envelope | The runtime requires explicit `authenticated_read_only_runtime.enabled`, the exact canonical base URL, pre-testnet readiness, runtime testnet readiness, the authenticated read-only gate, the authenticated transport boundary, the authenticated transport runtime gate, the authenticated runtime preflight, an inactive operational pause, bounded timeout, conservative local rate limiting, bounded `recvWindow`, no retries, append-only audit, and fail-closed behavior. |
| Tight signing scope | Signing is implemented only inside the Phase 36 runtime module for the one account-snapshot request. It constructs no generic authenticated client surface and never returns auth headers, signatures, or raw secret material. |
| Sanitized mapping boundary | The runtime maps only `accountType`, `permissions`, `balances`, and `updateTime` into the Phase 30 sanitized shape, filters balances to BTC/USDT, omits zero totals, computes fixed-point `total`, and safely ignores unrelated raw fields. |
| Protected runtime/operator metadata | `POST /api/v1/operator/authenticated-read-only/account-snapshot` is the only new protected authenticated runtime endpoint. `/api/v1/operator/authenticated-read-only/audit`, `/api/v1/operator/status`, and `/operator` expose only sanitized audit/status metadata. |
| Non-goals | No order placement, no order cancellation, no open-orders endpoint, no trade history, no websocket, no runtime trading loop, no live mode, and no broader authenticated transport surface were added. |
| Verification | Focused tests cover gating, signing failure, auth failure, timeout, rate limit, mapping, sanitization, audit outcomes, API protection, and proof that trading capabilities remain disabled. |

## Phase 37 Authenticated Response Hardening Progress

| Work unit | Outcome |
|---|---|
| Conservative payload contract | The authenticated `account_snapshot` mapper still accepts only the existing `GET /api/v3/account` runtime, but now requires `accountType`, `permissions`, `balances`, and `updateTime` and rejects unexpected top-level fields outside a documented allowlist of known raw Binance account fields. |
| Permission and balance hardening | Permissions are bounded to a deduplicated `SPOT`-only sanitized list. Balance rows must be object-shaped, use only `asset`/`free`/`locked`, parse as non-negative fixed-point decimal strings, and must not duplicate assets. |
| Timestamp and asset-scope hardening | `updateTime` must be a non-negative integer and is normalized to UTC ISO-8601 only when within a bounded future tolerance. Tracked BTC/USDT zero-total balances are omitted, while out-of-scope assets remain excluded from the public response. |
| Bounded audit failure metadata | Mapping failures still fail closed, but audit metadata now records only structural context such as mapping-policy keys, missing field names, unexpected field names, asset identifiers, and row indexes. Raw payload bodies and secret material remain excluded. |
| Non-goals | No new authenticated endpoints, no extra Binance API calls, no broader permission/account surface, no orders, no cancels, no websocket, and no live/real mode were added. |
| Verification | Focused fixture/stub tests cover payload drift, malformed permissions, malformed balances, duplicate assets, timestamp validation, zero-balance omission, and bounded mapping-failure audit metadata. |

## Phase 40 Manual Testnet Order Lifecycle MVP Progress

| Work unit | Outcome |
|---|---|
| Exact execution scope | Added only the bounded manual Spot Testnet `BTCUSDT` `LIMIT BUY` lifecycle family: protected preview, place, fetch-one-order-status, list-open-orders, and cancel-one-order. |
| Separate runtime enablement | `manual_testnet_order_runtime.enabled` is a dedicated flag and does not reuse read-only runtime enablement. |
| Shared safety envelope | Preview/place/fetch/list/cancel require operator auth, the exact canonical testnet base, pre-testnet readiness, runtime testnet readiness, the authenticated read-only gate, the authenticated transport boundary, the authenticated transport runtime gate, the authenticated runtime preflight, bounded timeout, bounded `recvWindow`, conservative per-operation local rate limiting, append-only audit, and fail-closed behavior with no retries. Operational pause still blocks preview/place, while fetch/list/cancel are allowed only as explicit recovery-mode lifecycle actions and record that posture in audit metadata. |
| Hard-coded payload boundary | Runtime validation accepts only `symbol=BTCUSDT`, `side=BUY`, `type=LIMIT`, fixed `timeInForce=GTC`, positive fixed-point `quantity`, positive fixed-point `price`, and an optional bounded safe `client_order_id`; status/cancel require exactly one of `orderId` or `clientOrderId`; open-orders are bounded to `BTCUSDT` only. |
| Sanitized output and audit | Public/operator responses and audit metadata never expose API secrets, auth headers, signatures, or raw sensitive payload fragments; exchange failures are reduced to bounded structural metadata only. |
| Non-goals | No live/real mode, no other symbols, no sell orders, no market orders, no trade-history endpoint, no shorts, no leverage, no margin, no futures, no withdrawals, no websocket, no automated strategy loop, and no broader exchange client surface were added. |
| Verification | Focused tests cover all blocking gates, invalid payload and invalid lookup rejection, preview/place/status/list/cancel success shapes, fail-closed auth/signing/http/network/timeout behavior, bounded open-orders output, audit boundedness, config allowlist constraints, and proof that scope does not broaden beyond the manual `BTCUSDT` `LIMIT BUY` lifecycle. |

## Phase 41 Signed Timestamp Drift Hardening Progress

| Work unit | Outcome |
|---|---|
| Narrow hardening scope | Added only a bounded server-time synchronization helper for signed Binance spot testnet requests already in scope: authenticated account snapshot plus manual testnet order place/status/open-orders/cancel. |
| Conservative sync policy | Each signed request performs at most one short-lived `/api/v3/time` sync, caps sync timeout to one second, computes a midpoint-based local offset, applies that offset only to the signed `timestamp`, and performs no background loop or retry expansion. |
| Fail-closed behavior | If time sync times out, hits a network/HTTP error, or returns invalid payload shape, signing fails closed before the authenticated request is sent. |
| Sanitization boundary | Public responses and audit records still expose no auth headers, secrets, signatures, or raw payloads; sync failures surface only bounded operator-safe reasons through existing signing-error paths. |
| Verification | Focused tests cover positive and negative clock skew compensation, skip-sync behavior when a known offset is already available, mocked `-1021`-class skew elimination after offset application, and fail-closed runtime behavior when sync itself fails. |

## Phase 42 Controlled Signal Preview Confirmation Progress

| Work unit | Outcome |
|---|---|
| Exact execution scope | Added only a pure local signal-to-preview planner plus protected proposal-preview and proposal-confirm endpoints on top of the existing manual Spot Testnet `BTCUSDT` `LIMIT BUY` lifecycle. |
| Deterministic planning boundary | Proposal planning accepts only bounded long signal metadata (`long_pullback` or `long_breakout` with `entry`, `stop`, `target`, optional `timeframe`, optional `client_order_id`), rounds the LIMIT price down from `entry`, derives quantity from a fixed `25.00` USDT cap, and then validates the output against the exact existing `BTCUSDT` `BUY` `LIMIT` `GTC` request boundary. |
| Explicit confirmation only | A preview proposal stores only a short-lived local proposal id plus preview digest and never places an order; placement still requires operator auth plus an exact preview/proposal match before entering the existing manual place path. |
| Fail-closed proposal lifecycle | Invalid, stale, expired, or mismatched proposals fail closed with audited blocked outcomes. Proposal confirmation is consumed before placement so ambiguous timeout/network outcomes cannot be retried blindly with the same proposal token. |
| Operator UX workbench | `/operator` now exposes the protected bounded workflow directly in UI: create proposal preview, explicitly confirm the current proposal, inspect one order, list open orders, cancel one order, and review public audit/lifecycle feedback without adding any broader endpoint. |
| Visual lifecycle mirror | `/visualizer` remains read-only and now mirrors the latest manual-order lifecycle state from sanitized status/audit inputs only, including `preview_ready`, `working_order`, `canceled`, and `error` states. |
| Preserved safety envelope | Existing manual place gates remain unchanged: testnet-only execution mode, same readiness/approval chain, same operational pause posture, same bounded timeout/rate-limit behavior, same signed request timestamp hardening, same append-only audit posture, and same sanitized public output. |
| Non-goals | No autonomous execution, no strategy loop that submits orders, no broader symbols/sides/types, no live/real mode, no sell flow, no market orders, and no new exchange mutation families were added. |
| Verification | Focused tests prove proposal preview never places, confirmation requires operator auth and exact preview match, stale/invalid/mismatched proposals fail closed, the planner does not broaden beyond `BTCUSDT` `LIMIT BUY`, operator/visualizer HTML stays storage-free and safe-DOM-only, lifecycle mapping remains deterministic, and audit records distinguish proposal preview from confirmed placement; full `pytest`, `ruff`, and `mypy` remain green. |

## Phase 43 Local Strategy Signal Preview Progress

| Work unit | Outcome |
|---|---|
| Exact execution scope | Added only one protected local strategy-evaluation endpoint, `POST /api/v1/operator/strategy/proposal-preview`, on top of the existing Phase 42 preview/confirm boundary. |
| Bounded snapshot input | The new workflow accepts either an explicit operator-provided 4h/1h snapshot payload or a reuse flag for the latest locally stored operator snapshot. Stored snapshot reuse is fail-closed behind a bounded freshness TTL, so stale snapshots return a typed blocked outcome instead of being reused indefinitely. No websocket feed, background polling, or new exchange market-data dependency was added. |
| Strategy and risk reuse | Local evaluation reuses the existing 4h context checks, 1h setup checks, trigger selection, ATR stop logic, trading-limit checks, and bounded preview sizing concepts before creating any proposal. |
| Operator-visible reasoning | Every evaluation returns bounded passed checks, blocked checks, price basis, quantity basis, and a plain explanation for why a proposal was or was not created. |
| No auto-place boundary | Automatic behavior still stops at preview generation only. A `preview_ready` outcome persists a local proposal and still requires explicit operator confirmation through the existing protected `proposal-confirm` place boundary. |
| Operator and visualizer integration | `/operator` now drives proposal creation through the strategy-evaluation path, stores the latest local snapshot/evaluation state, records append-only sanitized strategy-preview audit entries, and `/visualizer` can move through `scanning`, `analyzing`, and `preview_ready` from real evaluation results rather than only manual preview input. |
| Preserved trading scope | The new phase keeps testnet only, `BTCUSDT` only, `BUY` only, `LIMIT` only, `GTC` only, no live/real mode, and no broadened order family. |
| Verification | Focused tests cover blocked/no-signal outcomes, valid proposal creation, strict testnet-only enforcement, stale stored-snapshot blocking, append-only audit visibility, bounded explanation metadata, no auto-place behavior, operator route exposure, and visualizer state mapping; broader `pytest`, `ruff`, and `mypy` were also run when feasible. |

## Acceptance Checklist

- [x] No trading, exchange connectivity, indicators, or strategy logic.
- [x] No credentials committed.
- [x] App does not run as root in Docker.
- [x] Readiness checks database connectivity in normal operation.
- [x] Unit tests can run without a real database.
- [x] PostgreSQL schema is Alembic-managed.
- [x] Indicator helpers are pure and independent from DB/API runtime.
- [x] Indicator state exposes numerical values and booleans, not color-only states.
- [x] Indicator calculations avoid look-ahead by using only current and historical values.
- [x] Market structure helpers are pure and independent from DB/API/runtime I/O.
- [x] Pivots are emitted only after the right-side confirmation window closes.
- [x] Wyckoff and Elliott modules are informational only and do not produce trading decisions.
- [x] Strategy and risk helpers are pure and independent from DB/API/runtime I/O.
- [x] Strategy decisions expose explicit passed and failed condition audits.
- [x] Risk calculations use `Decimal` for equity, price, quantity, notional, and risk values.
- [x] Long stops are rejected or corrected when they are not below entry.
- [x] Execution state transitions do not place or model external exchange orders.
- [x] Backtesting helpers are pure and independent from DB/API/runtime I/O.
- [x] Backtest strategy callbacks receive only candles up to the current closed candle.
- [x] Backtest accounting uses `Decimal` for balances, quantities, prices, fees, and PnL.
- [x] Backtesting remains long-only spot with no shorts, leverage, margin, paper/testnet loop, or exchange orders.
- [x] Paper trading simulates only and does not import or call Binance, HTTP, websocket, or credential paths.
- [x] Paper trading persists virtual account state across restarts.
- [x] Paper trading remains long-only spot with no shorts, leverage, margin, futures, withdrawals, testnet runtime, or live mode.
- [x] Historical data ingestion reads only local/static files and does not call Binance, HTTP, websocket, or credential paths.
- [x] Historical candle imports require provenance metadata and emit audit events.
- [x] Candle persistence preserves uniqueness on `(symbol, timeframe, opened_at)`.
- [x] Offline import, offline backtest, and paper operations have explicit local safety gate reports.
- [x] Import/backtest/paper workflows can produce typed local run observability records with fingerprints and outcomes.
- [x] Testnet readiness is report-only and does not connect to an exchange or place orders.
- [x] No Phase 8 code adds live trading, exchange connectivity, strategy loops, shorts, leverage, margin, futures, or withdrawals.
- [x] Phase 9 testnet preparation is contract/checklist/report-only and does not add exchange runtime behavior.
- [x] Testnet readiness requires explicit human approval criteria before reporting ready.
- [x] Operator/admin status is read-only and exposes no credential, order-placement, live-mode, withdrawal, margin, futures, or exchange-runtime control.
- [x] Phase 10 admin mutations require an explicit local operator token and remain locked when no token is configured.
- [x] Phase 10 operator console is read-only and does not add exchange connectivity or runtime trading controls.
- [x] Phase 11 run-history APIs expose only sanitized local run records and no absolute local paths, authorization headers, or credential values.
- [x] Phase 11 approval mutations require an explicit local operator token and remain locked when no token is configured.
- [x] Phase 11 approvals are audit-only readiness inputs and do not add exchange connectivity, testnet runtime trading, or order placement.
- [x] Phase 12 audit APIs expose only sanitized local operational records and no absolute local paths, authorization headers, or credential values.
- [x] Phase 12 pause mutations require an explicit local operator token and remain locked when no token is configured.
- [x] Phase 12 pause state blocks operational gates/readiness while keeping read-only operator endpoints readable.
- [x] Phase 12 rollback procedures are report-only/manual and do not automate destructive rollback, exchange connectivity, order placement, or order cancellation.
- [x] Phase 13 requires configured operator tokens to be strong and refuses production startup without one.
- [x] Phase 13 public status avoids configured/unconfigured operator-token disclosure.
- [x] Phase 13 paper read endpoints do not create a missing paper-state file on pure reads.
- [x] Phase 13 docs/config examples avoid or clearly label credential-looking local placeholders.
- [x] Phase 14 pre-testnet readiness packaging is report-only and aggregates existing gates, runs, audit/approval state, pause/rollback posture, and explicit approval requirements.
- [x] Phase 14 public package/status output avoids secrets, authorization headers, credential values, absolute paths, and precise operator-token configured state.
- [x] Phase 14 does not add exchange connectivity, order placement/canceling, credential use beyond readiness validation, or testnet runtime trading loops.
- [x] Phase 15 evidence capture records only token-protected local audit markers for required readiness workflows.
- [x] Phase 15 evidence capture evaluates safe local gates and does not import files, execute backtests, run paper trades, connect to exchanges, place/cancel orders, or start strategy loops.
- [x] Phase 15 docs provide a step-by-step readiness-evidence workflow with generated-token instructions and `${OPERATOR_TOKEN}` placeholders only.
- [x] Phase 16 separates pre-testnet package readiness from future testnet runtime readiness.
- [x] Phase 16 keeps `runtime_exchange_enabled` false and does not add exchange connectivity, Binance clients, order methods, runtime loops, or credential use beyond readiness validation.
- [x] Phase 17 exposes a report-only runtime testnet readiness gate without exchange connectivity, Binance clients, order methods, runtime loops, or network credential validation.
- [x] Phase 17 keeps runtime testnet approvals separate from pre-testnet package approvals and requires all `testnet_readiness` scopes before reporting runtime gate readiness.
- [x] Phase 17 keeps `runtime_exchange_enabled` false even when `runtime_testnet_ready` is true.
- [x] Phase 18 adds only a hard-disabled Binance spot testnet adapter skeleton with no HTTP/websocket/Binance SDK imports and no network client construction.
- [x] Phase 18 rejects adapter/runtime enablement config and keeps readiness true from enabling adapter operations.
- [x] Phase 18 public readiness/status metadata exposes disabled adapter state without credential values, authorization headers, or absolute local paths.
- [x] Phase 19 adds only pure local adapter contract validation and deterministic canonical payload construction without exchange I/O or execution URL construction.
- [x] Phase 19 dry-run signing uses only explicitly provided in-memory fixture secrets and never reads Settings credentials, environment secrets, or `.env` values.
- [x] Phase 19 readiness/status metadata reports validation design availability while keeping `runtime_exchange_enabled` false, adapter operations hard-disabled, and public outputs free of signatures and secrets.
- [x] Phase 20 review artifacts are generated only from validated dry-run contracts and remain report-only with `runtime_exchange_enabled` false.
- [x] Phase 20 artifact outputs and exports exclude signatures, authorization headers, real or configured credentials, absolute paths, executable exchange URLs, and runtime exchange controls.
- [x] Phase 20 optional JSON export is atomic, local-directory scoped, relative-path only, and rejects URL-like, absolute, traversal, UNC-style, and non-JSON paths.
- [x] Phase 20 does not add Binance API calls, HTTP/websocket exchange connectivity, Binance SDK imports, live mode, runtime trading loops, order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, or adapter/runtime enablement flags.
- [x] Phase 21 artifact reviews are local/audit-only and bind approvals to SHA-256 artifact digests instead of free-text claims.
- [x] Phase 21 review mutations require `OPERATOR_TOKEN`; read outputs are sanitized and do not expose secrets, authorization headers, credential values, absolute paths, or raw artifact content.
- [x] Phase 21 approved artifact reviews satisfy only the report-only runtime testnet artifact-review criterion; rejected reviews and generic approval records do not satisfy it.
- [x] Phase 21 does not add Binance API calls, HTTP/websocket exchange connectivity, Binance SDK imports, live mode, runtime trading loops, order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, or adapter/runtime enablement flags.
- [x] Phase 22 operator console artifact-review forms reuse existing protected APIs and do not add new risky mutation endpoints.
- [x] Phase 22 browser code does not persist the operator token and uses safe DOM text APIs for untrusted API data.
- [x] Phase 22 keeps artifact-review UI output sanitized and does not expose raw artifacts, signatures, secrets, authorization header values, credential values, absolute paths, exchange URLs, or exchange runtime controls.
- [x] Phase 22 does not add Binance API calls, HTTP/websocket exchange connectivity, Binance SDK imports, live mode, runtime trading loops, order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, or adapter/runtime enablement flags.
- [x] Phase 23 dry-run execution plans remain non-executable with `runtime_exchange_enabled` false and do not authorize exchange actions.
- [x] Phase 23 planner outputs are sanitized and expose no signatures, secrets, authorization headers, credential values, raw artifacts, raw canonical payloads, executable URLs, absolute paths, or runtime controls.
- [x] Phase 23 does not add Binance API calls, HTTP/websocket exchange connectivity, Binance SDK imports, live mode, runtime trading loops, order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, or adapter/runtime enablement flags.
- [x] Phase 24 testnet client boundary is pure metadata/protocol/envelope design with a fail-closed factory and no network client/session construction.
- [x] Phase 24 readiness/status metadata reports the client boundary as present but disabled with `runtime_exchange_enabled` false and no credential use.
- [x] Phase 24 does not add exchange endpoints, Binance API calls, HTTP/websocket exchange connectivity, Binance SDK imports, live mode, runtime trading loops, order placement/canceling, strategy execution loops, shorts, leverage, margin, futures, withdrawals, or adapter/runtime enablement flags.
- [x] Phase 25 read-only connectivity gate is report-only local design metadata and does not add network connectivity, credential use, runtime loops, execution endpoints, or adapter/runtime enablement flags.
- [x] Phase 25 uses separate `read_only_connectivity_approval` scopes and keeps `read_only_connectivity_enabled` and `runtime_exchange_enabled` false even when the design gate is ready.
- [x] Phase 25 public outputs expose only sanitized gate metadata and no secrets, authorization headers, credential values, absolute paths, raw artifacts, signatures, executable URLs, order controls, or cancel controls.
- [x] Phase 26 adds only one protected unauthenticated Binance spot testnet `ping` request with bounded timeout, conservative local rate limiting, append-only audit records, and explicit runtime enablement.
- [x] Phase 27 adds only one additional protected unauthenticated Binance spot testnet `server_time` request and reuses the same fail-closed gates, timeout, local rate limiting, and append-only audit boundary.
- [x] Phase 27 audit output distinguishes `ping` and `server_time` while exposing only minimal response metadata and no credentials, authorization headers, or raw payload bodies.
- [x] Phase 29 adds only a pure local authenticated read-only account design gate and does not add authenticated connectivity, request signing, auth headers, credential use on the wire, account/trade endpoint calls, or exchange runtime enablement.
- [x] Phase 29 uses separate `authenticated_read_only_design_approval` scopes and keeps `authenticated_read_only_enabled`, `runtime_exchange_enabled`, `connectivity_enabled`, `credential_values_used`, and `signing_used` false even when the design gate is ready.
- [x] Phase 29 public outputs expose only sanitized design metadata and no secrets, signatures, authorization headers, credential values, raw artifact content, or absolute paths.
- [x] Phase 30 defines the exact sanitized `account_snapshot` response shape without adding authenticated fetches, auth headers, signing, or runtime exchange enablement.
- [x] Phase 30 public outputs bound allowed fields, exclude raw account identifiers/commission/timestamp payload fields, and use only safe placeholder examples plus metadata-only audit references.
- [x] Phase 31 adds only a pure local authenticated transport/signing design boundary and does not add authenticated connectivity, real signing, auth-header construction, Settings/env secret consumption, transport implementation, or order/trading capability.
- [x] Phase 31 uses separate `authenticated_transport_design_approval` scopes and keeps `authenticated_connectivity_enabled`, `transport_implemented`, `signing_implemented`, `auth_headers_constructed`, `runtime_exchange_enabled`, `credential_values_used`, and `settings_secrets_used` false even when the design boundary is ready.
- [x] Phase 31 public outputs expose only sanitized boundary metadata and no secrets, signatures, auth headers, credential values, raw payloads, or absolute paths.
- [x] Phase 32 adds only pure local authenticated request/response mapping fixtures and design-only failure-policy examples for the future account snapshot endpoint.
- [x] Phase 32 keeps authenticated transport, signing, auth headers on the wire, configured secret use, runtime failure handlers, and `runtime_exchange_enabled` disabled while exposing only safe placeholders and sanitized fixture metadata.
- [x] Phase 33 adds only a final report-only authenticated transport runtime gate design with separate approvals, prerequisite gate review, artifact/account-shape review requirements, credential custody prerequisites, signing/time-sync prerequisites, timeout/rate-limit prerequisites, audit prerequisites, and kill-switch conditions.
- [x] Phase 33 keeps `runtime_enabled`, `authenticated_transport_enabled`, `authenticated_connectivity_enabled`, `transport_implemented`, `signing_implemented`, `auth_headers_constructed`, `runtime_exchange_enabled`, `credential_values_used`, and `settings_secrets_used` false while exposing only sanitized metadata.
- [x] Phase 36 adds exactly one protected authenticated read-only Binance spot testnet `GET /api/v3/account` call, mapped immediately into the Phase 30 sanitized `account_snapshot` shape, with no broader authenticated surface.
- [x] Phase 36 keeps trading capabilities disabled: no orders, no cancels, no open-orders endpoint, no websocket, no trade history, no runtime trading loop, and no live/real mode.
- [x] Phase 37 hardens the existing authenticated account mapper without adding any new authenticated endpoint or Binance API call.
- [x] Phase 37 rejects unexpected payload drift, malformed permissions/balances/timestamps, and duplicate tracked account data while keeping audit metadata bounded and secret-free.
- [x] Phase 39 adds only the first manual execution mutation family: protected manual testnet `BTCUSDT` `LIMIT BUY` preview/place with a separate runtime flag.
- [x] Phase 40 completes only the minimum safe lifecycle for that same bounded family: fetch one order status, list open `BTCUSDT` orders, and cancel one order.
- [x] Phase 40 keeps broader trading actions forbidden: no other symbols, no sell orders, no market orders, no trade history, no shorts, no leverage, no margin, no futures, no withdrawals, no websocket, and no live/real mode.
- [x] Phase 41 adds only bounded signed-request timestamp synchronization via Binance spot testnet `/api/v3/time` for already-approved signed paths.
- [x] Phase 41 performs no live/real mode work, no broader authenticated client expansion, no background time-sync loop, and no retry widening.

## Phase 38 Visual Operator Monitor Progress

| Work unit | Outcome |
|---|---|
| Separate visual route | `/visualizer` serves a much larger animated canvas-based pixel-world monitor separate from `/operator`, with a denser stage, stronger room identity, ticker telemetry, progress strips, and event-card overlays. |
| Read-only consolidated payload | `/api/v1/operator/visualizer-state` derives richer visual metadata from existing sanitized operator status and audit data, including scene cues, order cues, gate strips, ticker items, event cards, and zone cards without adding any mutation path. |
| Conservative state mapping | Visual state is explicitly mapped to `idle`, `scanning`, `analyzing`, `preview_ready`, `working_order`, `canceled`, or `error` using the latest relevant runtime outcome, with documented precedence so stale errors do not dominate newer success signals and newer preview or active-order cues remain visible. |
| Browser safety | The page uses canvas plus safe text-only DOM rendering and avoids `innerHTML`, `localStorage`, `sessionStorage`, cookies, token entry fields, and protected-action controls. |
| Verification | Focused tests cover the upgraded route structure, enriched read-only payload contract, persistence-free browser code, read-only UI surface, order-cue behavior, and deterministic visual-state precedence helpers. |

## Next Phase Boundary

Phase 43 is the current exchange-runtime boundary. Do not add live/real mode, extra Binance endpoints, background synchronization loops, automatic retry logic, broader symbol/order families, token persistence, autonomous placement, or any broader authenticated/trading surface unless a later phase explicitly approves that narrower next step. `/visualizer` remains read-only only.
