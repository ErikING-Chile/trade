from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from trade_bot.api.routes import router
from trade_bot.core.config import Settings, get_settings
from trade_bot.operations.autopilot_runtime import (
    AutopilotRunStatus,
    AutopilotRuntime,
    build_autopilot_runtime,
)

logger = logging.getLogger(__name__)


def _build_autopilot_runtime(settings: Settings) -> AutopilotRuntime:
    """D2: lifespan-constructed autopilot runtime from settings-owned paths."""
    return build_autopilot_runtime(settings)


async def _autopilot_loop(runtime: AutopilotRuntime, settings: Settings) -> None:
    """D2 supervisor: a SINGLE background task that observes the shared persisted
    run state each poll cycle (read-through).

    It runs cycles only while the runtime reports RUNNING and idles otherwise, so
    an endpoint stop/start or an operator pause is observed within one poll cycle
    and no zombie loop can keep cycling under a dead run_id
    (RES-001/RES-002/REL-001). Cycle failures are logged and surfaced through the
    runtime's loop-error counter instead of being swallowed (RES-006).
    """
    while True:
        try:
            state = runtime.get_state()
            if state.status is AutopilotRunStatus.RUNNING:
                try:
                    await runtime.run_cycle()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception("autopilot loop cycle failed")
                    runtime.record_loop_error(exc)
                else:
                    runtime.reset_loop_error_count()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("autopilot supervisor iteration failed; backing off")
        await asyncio.sleep(settings.autopilot.poll_interval_seconds)


def _build_lifespan(settings: Settings) -> Any:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        autopilot_task: asyncio.Task[None] | None = None
        runtime: AutopilotRuntime | None = None
        if settings.autopilot.enabled:
            runtime = _build_autopilot_runtime(settings)
            runtime.recover_crashed_state()
            runtime.start()
            # U1: the control plane and the loop share ONE runtime instance; the
            # operator endpoints read it from app.state (fall back to the factory
            # only when no lifespan ran).
            app.state.autopilot_runtime = runtime
            autopilot_task = asyncio.create_task(_autopilot_loop(runtime, settings))
        yield
        if autopilot_task is not None:
            autopilot_task.cancel()
            try:
                await autopilot_task
            except (asyncio.CancelledError, Exception):
                pass
        if runtime is not None:
            runtime.stop()

    return lifespan


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="BTC/USDT Trading Bot", version="0.1.0", lifespan=_build_lifespan(settings))
    app.include_router(router)
    return app


app = create_app()
