from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi import HTTPException
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from yieldbridge_api.api.routes.health import router as health_router
from yieldbridge_api.api.routes.auth import router as auth_router
from yieldbridge_api.api.routes.websocket import router as websocket_router
from yieldbridge_api.api.routes.analytics import router as analytics_router
from yieldbridge_api.api.routes.jobs import router as jobs_router
from yieldbridge_api.api.routes.operations import router as operations_router
from yieldbridge_api.api.routes.incident_actions import router as incident_actions_router
from yieldbridge_api.api.routes.reasoning import router as reasoning_router
from yieldbridge_api.api.routes.simulations import router as simulations_router
from yieldbridge_api.api.routes.traceability import router as traceability_router
from yieldbridge_api.config import AppSettings, get_settings
from yieldbridge_api.analytics_runtime import refresh_operational_analytics
from yieldbridge_api.auth import provision_demo_users
from yieldbridge_api.database import create_public_engine, create_truth_engine
from yieldbridge_api.ingestion import EventIngestor
from yieldbridge_api.internal.routes.simulator import router as simulator_internal_router
from yieldbridge_api.internal.routes.commands import router as simulator_commands_router
from yieldbridge_api.logging_config import configure_logging
from yieldbridge_api.readiness import InfrastructureReadinessProbe, ReadinessProbe
from yieldbridge_api.mqtt_consumer import MqttConsumer
from yieldbridge_api.provisioning import provision_stage2_demo
from yieldbridge_api.reasoning import (
    GeminiAdapter,
    OfficialGoogleGenAIClient,
    ReasoningService,
    ReasoningSettings,
)
from yieldbridge_api.reasoning_runtime import (
    process_next_reasoning_job,
    recover_interrupted_reasoning_jobs,
)
from yieldbridge_api.simulation_service import run_watchdog
from yieldbridge_api.problem import (
    public_http_exception_handler,
    public_unhandled_exception_handler,
    public_validation_exception_handler,
    request_id_middleware,
)


def create_app(
    settings: AppSettings | None = None,
    readiness_probe: ReadinessProbe | None = None,
) -> FastAPI:
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)
    resolved_probe = readiness_probe or InfrastructureReadinessProbe(resolved_settings)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        logging.getLogger("yieldbridge.startup").info(
            "API started",
            extra={
                "environment": resolved_settings.environment,
                "gemini_enabled": resolved_settings.gemini_enabled,
                "simulated": True,
            },
        )
        if resolved_settings.database_url_value.startswith("postgresql"):
            application.state.public_engine = create_public_engine(resolved_settings)
            application.state.truth_engine = create_truth_engine(resolved_settings)
            provision_stage2_demo(application.state.truth_engine)
            provision_demo_users(application.state.public_engine, resolved_settings)
            secret = resolved_settings.mqtt_hmac_secret.get_secret_value()
            if not secret:
                raise RuntimeError("MQTT_HMAC_SECRET must be configured for signed ingestion")
            ingestor = EventIngestor(
                application.state.public_engine,
                resolved_settings.mqtt_hmac_key_id,
                secret,
                resolved_settings.mqtt_max_payload_bytes,
            )
            application.state.mqtt_consumer = MqttConsumer(resolved_settings, ingestor)
            application.state.mqtt_consumer.start()
            application.state.watchdog_task = asyncio.create_task(
                _watch_runtime(application, resolved_settings),
                name="yieldbridge-runtime-watchdog",
            )
            application.state.analytics_task = asyncio.create_task(
                _refresh_analytics(application),
                name="yieldbridge-operational-analytics",
            )
            application.state.reasoning_service = _reasoning_service(resolved_settings)
            recovered_jobs = recover_interrupted_reasoning_jobs(
                application.state.public_engine
            )
            if recovered_jobs:
                logging.getLogger("yieldbridge.incident_reasoning").warning(
                    "Recovered interrupted local incident-analysis jobs",
                    extra={"recovered_job_count": recovered_jobs, "simulated": True},
                )
            application.state.reasoning_task = asyncio.create_task(
                _process_reasoning_jobs(application),
                name="yieldbridge-incident-reasoning",
            )
        yield
        background_tasks = [
            task for task in (
                getattr(application.state, "watchdog_task", None),
                getattr(application.state, "analytics_task", None),
                getattr(application.state, "reasoning_task", None),
            )
            if task is not None
        ]
        for task in background_tasks:
            task.cancel()
        for task in background_tasks:
            with suppress(asyncio.CancelledError):
                await task
        consumer = getattr(application.state, "mqtt_consumer", None)
        if consumer is not None:
            consumer.close()
        for name in ("public_engine", "truth_engine"):
            engine = getattr(application.state, name, None)
            if engine is not None:
                engine.dispose()
        close = getattr(application.state.readiness_probe, "close", None)
        if callable(close):
            close()

    application = FastAPI(
        title="YieldBridge API",
        description="Local API for fictional and simulated manufacturing data only.",
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.state.readiness_probe = resolved_probe
    application.state.public_engine = None
    application.state.truth_engine = None
    application.state.watchdog_task = None
    application.state.analytics_task = None
    application.state.reasoning_service = None
    application.state.reasoning_task = None
    application.middleware("http")(request_id_middleware)
    application.add_exception_handler(HTTPException, public_http_exception_handler)
    application.add_exception_handler(StarletteHTTPException, public_http_exception_handler)
    application.add_exception_handler(RequestValidationError, public_validation_exception_handler)
    application.add_exception_handler(Exception, public_unhandled_exception_handler)
    application.include_router(health_router, prefix="/api/v1")
    application.include_router(auth_router, prefix="/api/v1")
    application.include_router(websocket_router, prefix="/api/v1")
    application.include_router(analytics_router, prefix="/api/v1")
    application.include_router(simulations_router, prefix="/api/v1")
    application.include_router(jobs_router, prefix="/api/v1")
    application.include_router(operations_router, prefix="/api/v1")
    application.include_router(incident_actions_router, prefix="/api/v1")
    application.include_router(reasoning_router, prefix="/api/v1")
    application.include_router(traceability_router, prefix="/api/v1")
    application.include_router(simulator_internal_router)
    application.include_router(simulator_commands_router)
    return application


async def _watch_runtime(application: FastAPI, settings: AppSettings) -> None:
    """Run the fail-closed lease/command watchdog without blocking the API loop."""

    watchdog_logger = logging.getLogger("yieldbridge.runtime_watchdog")
    while True:
        try:
            result = await asyncio.to_thread(
                run_watchdog,
                application.state.truth_engine,
                command_max_age_seconds=settings.command_max_age_seconds,
                degraded_after_seconds=settings.simulator_degraded_after_seconds,
                failed_after_seconds=settings.simulator_failed_after_seconds,
            )
            if any(result.__dict__.values()):
                watchdog_logger.warning(
                    "Simulated runtime watchdog applied fail-closed transitions",
                    extra={**result.__dict__, "simulated": True},
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            watchdog_logger.exception("Simulated runtime watchdog cycle failed")
        await asyncio.sleep(2.0)


async def _refresh_analytics(application: FastAPI) -> None:
    """Refresh authoritative analytics outside the MQTT ingestion callback."""

    analytics_logger = logging.getLogger("yieldbridge.operational_analytics")
    while True:
        try:
            with application.state.public_engine.connect() as connection:
                run_ids = tuple(
                    connection.execute(
                        text(
                            "SELECT id FROM simulation_runs "
                            "WHERE state IN ('running','paused','completed') ORDER BY created_at"
                        )
                    ).scalars()
                )
            for run_id in run_ids:
                await asyncio.to_thread(
                    refresh_operational_analytics,
                    application.state.public_engine,
                    run_id,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            analytics_logger.exception("Operational analytics refresh failed")
        await asyncio.sleep(2.0)


def _reasoning_service(settings: AppSettings) -> ReasoningService:
    reasoning_settings = ReasoningSettings(
        gemini_enabled=settings.gemini_enabled,
        gemini_model=settings.gemini_model,
        timeout_seconds=settings.gemini_timeout_seconds,
        gemini_max_attempts=settings.gemini_max_attempts,
        max_call_cycles_per_evidence=settings.gemini_call_limit_per_incident_version,
    )
    if not settings.gemini_enabled:
        return ReasoningService(reasoning_settings)
    client = OfficialGoogleGenAIClient(settings.gemini_api_key.get_secret_value())
    return ReasoningService(
        reasoning_settings,
        gemini=GeminiAdapter(
            client=client,
            model=settings.gemini_model,
            timeout_seconds=settings.gemini_timeout_seconds,
        ),
    )


async def _process_reasoning_jobs(application: FastAPI) -> None:
    """Process durable incident-analysis jobs without blocking request handling."""

    reasoning_logger = logging.getLogger("yieldbridge.incident_reasoning")
    while True:
        try:
            result = await asyncio.to_thread(
                process_next_reasoning_job,
                application.state.public_engine,
                application.state.reasoning_service,
            )
            if result is not None:
                reasoning_logger.info(
                    "Simulated incident analysis job completed",
                    extra={
                        "job_id": result.job_id,
                        "status": result.status,
                        "safe_failure_code": result.failure_reason,
                        "simulated": True,
                    },
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            reasoning_logger.exception("Simulated incident reasoning cycle failed")
        await asyncio.sleep(0.5)


app = create_app()
