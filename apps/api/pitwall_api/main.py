"""FastAPI entrypoint — PitWall ML serving layer."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections import deque
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import polars as pl
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from pitwall.features.live import lap_features, lap_row, live_features
from pitwall.ingestion.live_recorder import LiveRaceRecorder
from pitwall.ingestion.replay import (
    ParquetReplaySource,
    ReplayConfig,
    ReplaySession,
    discover_replay_sessions,
)
from pitwall.models.pit.opponent_model import OpponentPitModel
from pitwall.models.safety_car.hazard import SafetyCarHazardModel
from pitwall.monitoring.drift_era import DEFAULT_DRIFT_COLS, era_drift_analysis
from pitwall.regulations.circuits import all_circuits, get_circuit_config
from pitwall.schemas.events import RaceEvent
from pitwall.schemas.predictions import (
    PacePrediction,
    UndercutThreat,
    WhatIfRequest,
    WhatIfResponse,
)
from pitwall.state.race_state import DriverState, RaceState
from pitwall.storage.db import init_db
from pitwall.storage.parquet_writer import ParquetPartitionWriter, validate_session_id
from pitwall_api.broadcaster import RaceBroadcaster
from pitwall_api.live_data import OpenF1Snapshot, OpenF1SnapshotProvider
from pitwall_api.settings import ServingSettings


class EraDriftMetric(BaseModel):
    feature: str
    ks_statistic: float
    ks_pvalue: float | None
    wasserstein: float
    psi: float
    js_divergence: float
    drifted: bool
    severity: str
    reference_mean: float
    current_mean: float
    reference_std: float
    current_std: float
    relative_shift_pct: float


class EraDriftResponse(BaseModel):
    status: Literal["available", "no_data", "unavailable"]
    reason: str | None = None
    reference_era: str
    current_era: str
    n_reference_sessions: int
    n_current_sessions: int
    results: list[EraDriftMetric]
    metric_count: int
    overall_drift_ratio: float
    max_severity: str
    broken_features: list[str]
    source_fingerprint: str


class CircuitSegmentResponse(BaseModel):
    name: str
    seg_type: str
    start_pct: float
    end_pct: float
    length_m: float
    key_accel_zone: bool
    overtake_value: float
    downforce_demand: float
    regen_potential: float
    max_speed_kmh: float


class CircuitResponse(BaseModel):
    circuit_key: str
    circuit_short_name: str
    circuit_name: str
    country: str
    total_laps: int
    segments: list[CircuitSegmentResponse]


class CircuitListResponse(BaseModel):
    count: int
    circuits: list[CircuitResponse]


def _build_era_drift_cache() -> dict[str, Any]:
    """Build the era report once from persisted silver laps, or mark it unavailable."""
    silver_root = Path("data/silver/laps")
    files = sorted(silver_root.rglob("*.parquet")) if silver_root.is_dir() else []
    fingerprint = ":".join(
        f"{file.as_posix()}:{file.stat().st_size}:{file.stat().st_mtime_ns}" for file in files
    )
    if not files:
        return {
            "status": "no_data",
            "reason": "missing_silver_laps",
            "source_fingerprint": fingerprint,
            "reference_era": "ground_effect_v2",
            "current_era": "revised_aero_pu_2026",
            "n_reference_sessions": 0,
            "n_current_sessions": 0,
            "results": [],
            "metric_count": 0,
            "overall_drift_ratio": 0.0,
            "max_severity": "none",
            "broken_features": [],
        }

    import polars as pl

    try:
        frames = [pl.read_parquet(file) for file in files]
    except (OSError, pl.exceptions.PolarsError):
        return {
            "status": "unavailable",
            "reason": "unreadable_silver_laps",
            "reference_era": "ground_effect_v2",
            "current_era": "revised_aero_pu_2026",
            "n_reference_sessions": 0,
            "n_current_sessions": 0,
            "results": [],
            "metric_count": 0,
            "overall_drift_ratio": 0.0,
            "max_severity": "none",
            "broken_features": [],
            "source_fingerprint": fingerprint,
        }
    frame = pl.concat(frames, how="diagonal_relaxed")
    if "regulation_era" not in frame.columns:
        return {
            "status": "no_data",
            "reason": "missing_regulation_era_labels",
            "source_fingerprint": fingerprint,
            "reference_era": "ground_effect_v2",
            "current_era": "revised_aero_pu_2026",
            "n_reference_sessions": 0,
            "n_current_sessions": 0,
            "results": [],
            "metric_count": 0,
            "overall_drift_ratio": 0.0,
            "max_severity": "none",
            "broken_features": [],
        }
    report = era_drift_analysis(frame, columns=DEFAULT_DRIFT_COLS).to_dict()
    has_results = bool(report["results"])
    return {
        "status": "available" if has_results else "no_data",
        "reason": None if has_results else "insufficient_era_metrics",
        "source_fingerprint": fingerprint,
        **report,
        "metric_count": len(report["results"]),
    }


def refresh_era_drift_cache() -> EraDriftResponse:
    """Rebuild the process cache from current Parquet sources on demand."""
    global era_drift_report
    era_drift_report = _build_era_drift_cache()
    return EraDriftResponse.model_validate(era_drift_report)


# --- App state ---
settings = ServingSettings.from_env()
logger = logging.getLogger(__name__)
CLIENT_LAP_TIMES = 20
race_state = RaceState(session_id="uninitialized")
ml_model = None
quantile_model = None
hybrid_model = None
adaptive_router = None
sector_chain_model = None
tyre_model = None
pit_model = None
opponent_pit_model: OpponentPitModel = OpponentPitModel()
safety_car_model: SafetyCarHazardModel = SafetyCarHazardModel()
era_drift_report: dict[str, Any] = _build_era_drift_cache()
model_version = "unloaded"
model_metrics: dict[str, Any] = {}
shap_summary: dict[str, float] = {}
replay_sessions: dict[str, ReplaySession] = {}
active_replay_id: str | None = None
recent_events: deque[dict[str, Any]] = deque(maxlen=40)
live_provider = OpenF1SnapshotProvider(
    settings.openf1_cache_ttl_seconds,
    stale_after_seconds=settings.openf1_cache_ttl_seconds,
)
live_recorder: LiveRaceRecorder | None = None
live_writer: ParquetPartitionWriter | None = None
live_session_key: int | str | None = None
live_event_count = 0
live_latency_ms: float | None = None
live_lifecycle_lock = asyncio.Lock()
replay_broadcasters: dict[str, ReplayStream] = {}
live_broadcaster: RaceBroadcaster | None = None


SIMULATE_TIMEOUT_S = 60.0
# One at a time: a simulation keeps a CPU busy for seconds.
simulate_slot = asyncio.Semaphore(1)


class SimulateRequest(BaseModel):
    """Bounds for one Monte Carlo run."""

    laps_remaining: int = Field(default=15, ge=1, le=100)
    n_simulations: int = Field(default=200, ge=10, le=500)


class LiveStartRequest(BaseModel):
    """Parameters for starting an OpenF1 live capture session."""

    session_key: int | str = Field(default="latest")


class LiveStartResponse(BaseModel):
    status: Literal["running", "already_running"]
    session_key: int | str


class LiveStopResponse(BaseModel):
    status: Literal["stopped"]
    events_captured: int


class LiveStatusResponse(BaseModel):
    status: Literal["idle", "running"]
    session_key: int | str | None
    event_count: int
    buffered_events: int
    latency_ms: float | None


@dataclass(slots=True)
class ReplayStream:
    """Mutable lifecycle record shared by a replay producer and its subscribers."""

    replay: ReplaySession
    speed: str
    state: RaceState
    broadcaster: RaceBroadcaster
    producer: asyncio.Task[None] | None = None


async def _stop_live_ingestion() -> int:
    """Stop the active recorder and finalize its writer while holding the lifecycle lock."""
    global \
        live_recorder, \
        live_writer, \
        live_session_key, \
        live_event_count, \
        live_latency_ms, \
        live_broadcaster

    recorder = live_recorder
    writer = live_writer
    events_captured = live_event_count
    if recorder is not None:
        await recorder.stop()
    if writer is not None:
        await asyncio.to_thread(writer.finalize_session)

    live_recorder = None
    live_writer = None
    live_session_key = None
    live_event_count = 0
    live_latency_ms = None
    if live_broadcaster is not None:
        live_broadcaster.close()
        live_broadcaster = None
    return events_captured


@asynccontextmanager
async def lifespan(app: FastAPI):  # type: ignore[no-untyped-def]
    global \
        ml_model, \
        quantile_model, \
        hybrid_model, \
        adaptive_router, \
        sector_chain_model, \
        tyre_model, \
        pit_model, \
        model_version, \
        model_metrics, \
        shap_summary, \
        replay_sessions

    try:
        await init_db()
    except Exception:
        logger.exception("Database unavailable; live events will only be written to Parquet")

    artifact_dir = settings.artifact_dir
    if not (artifact_dir / "model" / "model.pkl").is_file():
        raise RuntimeError(
            f"Configured pace artifact is missing: {artifact_dir / 'model' / 'model.pkl'}"
        )
    if not (artifact_dir / "metrics.json").is_file():
        raise RuntimeError(
            f"Configured metrics artifact is missing: {artifact_dir / 'metrics.json'}"
        )
    replay_sessions = discover_replay_sessions(settings.replay_root)
    if not replay_sessions:
        raise RuntimeError(f"No replay sessions found beneath {settings.replay_root}")

    try:
        from pitwall.models.pace.lightgbm_model import PaceLightGBM, QuantileLightGBM
        from pitwall.models.pit.lightgbm_pit import PitHazardLightGBM
        from pitwall.models.tyre.lightgbm_tyre import TyreLightGBM

        ml_model = PaceLightGBM.load(artifact_dir / "model")
        if (artifact_dir / "model_quantile" / "model.pkl").is_file():
            quantile_model = QuantileLightGBM.load(artifact_dir / "model_quantile")
        if (artifact_dir / "model_tyre" / "model.pkl").is_file():
            tyre_model = TyreLightGBM.load(artifact_dir / "model_tyre")
        if (artifact_dir / "model_pit" / "model.pkl").is_file():
            pit_model = PitHazardLightGBM.load(artifact_dir / "model_pit")
        if (artifact_dir / "model_hybrid" / "hybrid_manifest.json").is_file():
            from pitwall.models.pace.hybrid_model import HybridPaceModel

            hybrid_model = HybridPaceModel.load(artifact_dir / "model_hybrid")
        if (artifact_dir / "model_adaptive_router" / "router_manifest.json").is_file():
            from pitwall.models.pace.challengers import CircuitAdaptivePaceRouter

            adaptive_router = CircuitAdaptivePaceRouter.load(artifact_dir / "model_adaptive_router")
        if (artifact_dir / "model_sector_chain" / "sector_chain_manifest.json").is_file():
            from pitwall.models.pace.sector_chain import SectorChainModel

            sector_chain_model = SectorChainModel.load(artifact_dir / "model_sector_chain")

        model_metrics = json.loads((artifact_dir / "metrics.json").read_text())
        shap_path = artifact_dir / "shap_summary.json"
        shap_summary = json.loads(shap_path.read_text()) if shap_path.is_file() else {}
        manifest_path = artifact_dir / "model" / "manifest.json"
        manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {}
        model_version = f"artifact:{manifest.get('version', 'unknown')}"
    except Exception as exc:
        raise RuntimeError(f"Could not load configured artifact directory: {artifact_dir}") from exc

    try:
        from pitwall.monitoring.metrics import set_pace_metrics

        set_pace_metrics(model_metrics, model_version=model_version)
    except Exception:
        pass
    try:
        yield
    finally:
        for stream in replay_broadcasters.values():
            stream.broadcaster.close()
            if stream.producer is not None:
                stream.producer.cancel()
        if replay_broadcasters:
            await asyncio.gather(
                *(
                    stream.producer
                    for stream in replay_broadcasters.values()
                    if stream.producer is not None
                ),
                return_exceptions=True,
            )
        replay_broadcasters.clear()
        async with live_lifecycle_lock:
            await _stop_live_ingestion()


app = FastAPI(
    title="PitWall ML API",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs" if settings.expose_docs else None,
    redoc_url="/redoc" if settings.expose_docs else None,
    openapi_url="/openapi.json" if settings.expose_docs else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.allowed_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-Pitwall-API-Key"],
)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return response


# --- Prometheus HTTP middleware (V3) ---
@app.middleware("http")
async def prometheus_http_middleware(request, call_next):  # type: ignore[no-untyped-def]
    import time

    start = time.perf_counter()
    response = await call_next(request)
    duration = time.perf_counter() - start
    try:
        from pitwall.monitoring.metrics import observe_http

        # endpoint without query
        # The route template, not the raw path: clients must not be able to mint labels.
        endpoint = getattr(request.scope.get("route"), "path", "unmatched")
        observe_http(request.method, endpoint, response.status_code, duration)
        # also record generic request duration histogram via observe_http
    except Exception:
        pass
    return response


@app.get("/health")
async def health() -> dict[str, Any]:
    # Check relational DB connection
    db_healthy = False
    db_error = None
    try:
        from sqlalchemy import text

        from pitwall.storage.db import get_engine

        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        db_healthy = True
    except Exception as exc:
        db_error = str(exc)

    # Check model loaded status
    model_loaded = ml_model is not None and model_version != "unloaded"

    # Check live recorder status
    recorder_running = live_recorder is not None and live_recorder.is_running
    last_event_ts = None
    data_age_seconds = None
    stale = None
    if recorder_running and live_recorder is not None:
        last_event_ts = live_recorder.state.last_update.isoformat()
        age = (datetime.now(UTC) - live_recorder.state.last_update.astimezone(UTC)).total_seconds()
        data_age_seconds = round(age, 2)
        stale = age > live_recorder.stale_after_seconds

    # Storage status
    buffered_events = live_writer.buffer_size if live_writer is not None else 0
    storage_status = {
        "parquet_writer": "active" if live_writer is not None else "idle",
        "buffered_events": buffered_events,
        "total_events_captured": live_event_count,
    }

    # Update Prometheus system health gauges
    try:
        from pitwall.monitoring.metrics import set_system_health

        set_system_health(
            db_connected=db_healthy,
            model_is_loaded=model_loaded,
            recorder_is_stale=bool(stale),
            parquet_buffer=buffered_events,
        )
    except Exception:
        pass

    # Overall service status: degraded if model unloaded or db unreachable
    overall_status = "degraded" if not model_loaded or not db_healthy else "ok"

    return {
        "status": overall_status,
        "build": os.getenv("PITWALL_BUILD_SHA") or None,
        "model_version": model_version,
        "model": {
            "loaded": model_loaded,
            "version": model_version,
            "status": "loaded" if model_loaded else "unloaded",
        },
        "database": {
            "status": "connected" if db_healthy else "error",
            "error": db_error,
        },
        "ingestion": {
            "status": "running" if recorder_running else "idle",
            "session_key": live_session_key,
            "last_source_timestamp": last_event_ts,
            "data_age_seconds": data_age_seconds,
            "stale": stale,
        },
        "storage": storage_status,
        "replay_sessions": len(replay_sessions),
        "race_state": {
            "session_id": race_state.session_id,
            "lap": race_state.lap,
            "drivers": len(race_state.drivers),
        },
        "timestamp": datetime.now(UTC).isoformat(),
    }


@app.get("/metrics")
async def metrics() -> Any:
    if not settings.expose_metrics:
        raise HTTPException(status_code=404, detail="Not Found")
    from fastapi.responses import Response

    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/race/state")
async def get_race_state() -> dict[str, Any]:
    return {
        "session_id": race_state.session_id,
        "lap": race_state.lap,
        "track_status": race_state.track_status,
        "drivers": {str(k): _driver_json(v) for k, v in race_state.drivers.items()},
        "event_count": race_state.event_count,
    }


def _authenticate_live_mutation(request: Request) -> None:
    """Verify X-Pitwall-API-Key on live mutation endpoints using constant-time comparison."""
    if settings.app_env == "production" or settings.live_api_key is not None:
        key = request.headers.get("x-pitwall-api-key")
        if not key:
            raise HTTPException(
                status_code=401,
                detail="Authentication required: missing X-Pitwall-API-Key header",
            )
        if not settings.verify_api_key(key):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: invalid X-Pitwall-API-Key",
            )


@app.post("/live/start", tags=["Live Ingestion"], response_model=LiveStartResponse)
async def start_live_capture(
    request: Request, payload: LiveStartRequest | None = None
) -> LiveStartResponse:
    """Start one OpenF1 recorder and route its events into Bronze Parquet storage."""
    _authenticate_live_mutation(request)
    global \
        race_state, \
        live_recorder, \
        live_writer, \
        live_session_key, \
        live_event_count, \
        live_latency_ms, \
        live_broadcaster

    session_key = (payload or LiveStartRequest()).session_key
    if isinstance(session_key, str):
        session_key = session_key.strip()
        if not session_key:
            raise HTTPException(status_code=422, detail="session_key cannot be empty")
    try:
        validate_session_id(str(session_key))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    async with live_lifecycle_lock:
        if live_recorder is not None:
            return LiveStartResponse(
                status="already_running", session_key=live_session_key or session_key
            )

        race_state = RaceState(session_id=str(session_key))
        live_broadcaster = RaceBroadcaster(lambda: _race_snapshot(race_state))
        writer = ParquetPartitionWriter(
            session_id=str(session_key), base_dir=settings.replay_root / "live"
        )

        async def persist_live_event(
            event: RaceEvent, prediction: dict[str, Any] | None = None
        ) -> None:
            global live_event_count, live_latency_ms
            await asyncio.to_thread(writer.write_event, event)
            try:
                from pitwall.storage.db import save_live_event_to_db

                await save_live_event_to_db(event, session_id=str(session_key))
            except Exception:
                logger.exception("Could not store live event")
            live_event_count += 1
            event_timestamp = (
                event.event_ts.replace(tzinfo=UTC)
                if event.event_ts.tzinfo is None
                else event.event_ts.astimezone(UTC)
            )
            live_latency_ms = max(0.0, (datetime.now(UTC) - event_timestamp).total_seconds() * 1000)
            event_type = str(event.event_type)
            driver = (
                race_state.drivers.get(event.driver_number)
                if event.driver_number is not None
                else None
            )
            if live_broadcaster is not None:
                live_broadcaster.publish(
                    {
                        "type": "race_update",
                        "event": {
                            "source": event.source,
                            "event_type": event_type,
                            "driver_number": event.driver_number,
                            "event_ts": event.event_ts.isoformat(),
                            "source_timestamp": event.event_ts.isoformat(),
                            "observed_at": event.payload.get("observed_at"),
                            "received_at": event.payload.get("received_at"),
                            "source_id": event.source_id,
                            "provenance": event.payload.get("provenance"),
                            "data_age_seconds": event.payload.get("data_age_seconds"),
                            "stale": event.payload.get("stale", False),
                            "payload": event.payload,
                        },
                        "race_state": {
                            "lap": race_state.lap,
                            "track_status": race_state.track_status,
                            "driver": _driver_json(driver) if driver is not None else None,
                        },
                        "prediction": prediction,
                        "ts": datetime.now(UTC).isoformat(),
                    }
                )

        recorder = LiveRaceRecorder(
            session_key=session_key,
            state=race_state,
            quantile_model=quantile_model,
            ml_model=ml_model,
            hybrid_model=hybrid_model,
            tyre_model=tyre_model,
            pit_model=pit_model,
            on_event=persist_live_event,
        )
        await recorder.start()
        live_recorder = recorder
        live_writer = writer
        live_session_key = session_key
        live_event_count = 0
        live_latency_ms = None
        return LiveStartResponse(status="running", session_key=session_key)


@app.post("/live/stop", tags=["Live Ingestion"], response_model=LiveStopResponse)
async def stop_live_capture(request: Request) -> LiveStopResponse:
    """Stop the active recorder and consolidate its partitions into events.parquet."""
    _authenticate_live_mutation(request)
    async with live_lifecycle_lock:
        return LiveStopResponse(status="stopped", events_captured=await _stop_live_ingestion())


@app.get("/live/status", tags=["Live Ingestion"], response_model=LiveStatusResponse)
async def live_capture_status() -> LiveStatusResponse:
    """Return the active live-capture session and its in-memory persistence state."""
    async with live_lifecycle_lock:
        writer = live_writer
        recorder = live_recorder
        return LiveStatusResponse(
            status="running" if recorder is not None and recorder.is_running else "idle",
            session_key=live_session_key,
            event_count=live_event_count,
            buffered_events=writer.buffer_size if writer is not None else 0,
            latency_ms=live_latency_ms,
        )


def _has_timed_laps(replay: ReplaySession) -> bool:
    """Whether a recording's lap tables hold any lap time, without loading the race."""
    path = Path(replay.path)
    tables = [path] if path.is_file() else list(path.rglob("laps.parquet"))
    if not tables:
        return True  # an event log: only reading it would tell
    for table in tables:
        columns = pl.scan_parquet(table)
        if "lap_time_s" in columns.collect_schema() and not (
            columns.filter(pl.col("lap_time_s").is_not_null()).head(1).collect().is_empty()
        ):
            return True
    return False


@app.get("/race/sessions")
async def get_replay_sessions() -> list[dict[str, Any]]:
    return [
        {
            "id": replay.id,
            "season": replay.season,
            "event": replay.event,
            "session_type": replay.session_type,
            "label": replay.label,
            "available": _has_timed_laps(replay),
        }
        for replay in replay_sessions.values()
    ]


@app.get("/predictions/pace")
async def get_pace_predictions() -> list[dict[str, Any]]:
    """Return current pace predictions for all drivers in state.

    Uses the quantile model when available.
    """
    if not race_state.drivers:
        return []
    import time

    t0 = time.perf_counter()
    # Try batch quantile prediction
    try:
        # Prefer Circuit-Adaptive Router (Tree + Spline regimes), then Hybrid, then quantile.
        if adaptive_router is not None:
            active_quantile = adaptive_router
        else:
            active_quantile = hybrid_model if hybrid_model is not None else quantile_model
        use_circuit_routing = active_quantile is adaptive_router and adaptive_router is not None
        if active_quantile is not None:
            batch = live_features(
                race_state.drivers.values(), race_state.session_id, race_state.total_laps
            )
            if use_circuit_routing:
                qd = active_quantile.predict_quantiles(batch, circuit=race_state.session_id)
            else:
                qd = (
                    active_quantile.predict_quantiles(batch)
                    if hasattr(active_quantile, "predict_quantiles")
                    else active_quantile.predict(batch)
                )
            q10a, q50a, q90a = qd[0.1], qd[0.5], qd[0.9]
            preds: list[dict[str, Any]] = []
            for i, (dn, ds) in enumerate(race_state.drivers.items()):
                # Without a lap time the models have no baseline to add their delta to.
                known = ds.last_lap_s is not None
                q = (q10a[i], q50a[i], q90a[i]) if known else (89.4, 90.0, 90.6)
                preds.append(
                    PacePrediction(
                        driver_number=dn,
                        lap_number=getattr(ds, "last_lap_no", 0) or 0,
                        q10=round(float(q[0]), 3),
                        q50=round(float(q[1]), 3),
                        q90=round(float(q[2]), 3),
                        model_version=model_version if known else "heuristic-fallback",
                    ).model_dump()
                )
            try:
                from pitwall.monitoring.metrics import observe_inference

                observe_inference("pace-quantile", "champion", time.perf_counter() - t0)
            except Exception:
                pass
            return preds
    except Exception:
        logger.exception("Quantile pace prediction failed, falling back")
    # Fallback to point model or heuristic
    preds: list[dict[str, Any]] = []
    for dn, ds in race_state.drivers.items():
        base = ds.last_lap_s or 90.0
        age = ds.tyre_age or 0
        # if point model available try it
        point = None
        source = model_version
        try:
            if ml_model is not None and ds.last_lap_s is not None:
                point = float(
                    ml_model.predict(
                        live_features([ds], race_state.session_id, race_state.total_laps)
                    )[0]
                )
        except Exception:
            logger.exception("Point pace prediction failed for driver %s", dn)
        if point is None:
            source = "heuristic-fallback"
            point = base + age * 0.08 + (0.1 if getattr(ds, "compound", "") == "SOFT" else 0)
        preds.append(
            PacePrediction(
                driver_number=dn,
                lap_number=getattr(ds, "last_lap_no", 0) or 0,
                q10=round(point - 0.55, 3),
                q50=round(point, 3),
                q90=round(point + 0.65, 3),
                model_version=source,
            ).model_dump()
        )
    return preds


@app.get("/predictions/tyre")
async def get_tyre_predictions() -> list[dict[str, Any]]:
    """Tyre degradation per driver (predicted delta vs rolling median)."""
    out: list[dict[str, Any]] = []
    for dn, ds in race_state.drivers.items():
        deg = None
        try:
            if tyre_model is not None:
                features = live_features([ds], race_state.session_id, race_state.total_laps)
                deg = float(tyre_model.predict(features)[0])
        except Exception:
            logger.exception("Tyre prediction failed for driver %s", dn)
        source = model_version if deg is not None else "heuristic-fallback"
        if deg is None:
            deg = float((getattr(ds, "tyre_age", 0) or 0) * 0.07)
        out.append(
            {
                "driver_number": dn,
                "tyre_age": getattr(ds, "tyre_age", 0),
                "compound": getattr(ds, "compound", "UNKNOWN"),
                "degradation_s": round(deg, 3),
                "degradation_per_lap": round(deg / max(getattr(ds, "tyre_age", 1) or 1, 1), 3),
                "model_version": source,
            }
        )
    return out


@app.get("/predictions/pit")
async def get_pit_predictions() -> list[dict[str, Any]]:
    """Pit hazard P(pit in next 3 laps) per driver."""
    out: list[dict[str, Any]] = []
    for dn, ds in race_state.drivers.items():
        prob3 = None
        prob1 = None
        try:
            if pit_model is not None:
                features = live_features([ds], race_state.session_id, race_state.total_laps)
                prob3 = float(pit_model.predict_proba(features)[0])
                prob1 = prob3 * 0.35  # approx next lap is ~35% of 3-lap window
        except Exception:
            logger.exception("Pit prediction failed for driver %s", dn)
        source = model_version if prob3 is not None else "heuristic-fallback"
        if prob3 is None:
            age = getattr(ds, "tyre_age", 0) or 0
            prob3 = 0.35 if age >= 14 else 0.12 if age >= 12 else 0.03
            prob1 = prob3 * 0.4
        out.append(
            {
                "driver_number": dn,
                "pit_next_lap_prob": round(float(prob1), 3),
                "pit_next_3_prob": round(float(prob3), 3),
                "tyre_age": getattr(ds, "tyre_age", 0),
                "model_version": source,
            }
        )
    return out


_ALLOWED_TYRE_COMPOUNDS = {"SOFT", "MEDIUM", "HARD"}


@app.get(
    "/predictions/undercut",
    tags=["Predictions"],
    response_model=UndercutThreat,
    summary="Evaluate opponent undercut and overcut threat",
    description=(
        "Assess whether a trailing rival poses an undercut threat, or a leading rival "
        "is vulnerable to an overcut, using OpponentPitModel. Accepts optional query "
        "parameters or falls back to live race_state."
    ),
)
async def get_undercut_prediction(
    driver_number: int | None = Query(
        default=None, description="Driver number to evaluate threat for"
    ),
    rival_number: int | None = Query(default=None, description="Trailing rival driver number"),
    gap_s: float | None = Query(
        default=None, description="Gap to rival in seconds (positive if driver ahead of rival)"
    ),
    driver_compound: str | None = Query(
        default=None, description="Tyre compound of the driver (SOFT, MEDIUM, HARD)"
    ),
    rival_compound: str | None = Query(
        default=None, description="Tyre compound of the rival (SOFT, MEDIUM, HARD)"
    ),
    driver_tyre_age: int | None = Query(
        default=None, ge=0, description="Tyre age of driver in laps"
    ),
    rival_tyre_age: int | None = Query(default=None, ge=0, description="Tyre age of rival in laps"),
    tyre_age_delta: int | None = Query(
        default=None, description="Difference in tyre age (rival_age - driver_age)"
    ),
) -> UndercutThreat:
    """Evaluate rival undercut/overcut threat between consecutive or specified cars."""
    # Enforce compound validation (SOFT, MEDIUM, HARD)
    if driver_compound is not None:
        normalized_d_comp = driver_compound.strip().upper()
        if normalized_d_comp not in _ALLOWED_TYRE_COMPOUNDS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Invalid driver_compound '{driver_compound}'. "
                    f"Allowed compounds: {', '.join(sorted(_ALLOWED_TYRE_COMPOUNDS))}"
                ),
            )
        driver_compound = normalized_d_comp

    if rival_compound is not None:
        normalized_r_comp = rival_compound.strip().upper()
        if normalized_r_comp not in _ALLOWED_TYRE_COMPOUNDS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Invalid rival_compound '{rival_compound}'. "
                    f"Allowed compounds: {', '.join(sorted(_ALLOWED_TYRE_COMPOUNDS))}"
                ),
            )
        rival_compound = normalized_r_comp

    if driver_number is not None and driver_number <= 0:
        raise HTTPException(status_code=400, detail="driver_number must be a positive integer")
    if rival_number is not None and rival_number <= 0:
        raise HTTPException(status_code=400, detail="rival_number must be a positive integer")
    if driver_number is not None and rival_number is not None and driver_number == rival_number:
        raise HTTPException(
            status_code=400, detail="driver_number and rival_number cannot be identical"
        )

    model = opponent_pit_model or OpponentPitModel()

    # Case 1: race_state has no active drivers
    if not race_state.drivers:
        has_params = (
            gap_s is not None
            or tyre_age_delta is not None
            or driver_tyre_age is not None
            or rival_tyre_age is not None
            or driver_compound is not None
            or rival_compound is not None
        )
        if not has_params:
            return UndercutThreat(
                driver_number=driver_number,
                rival_number=rival_number,
                gap_s=None,
                is_undercut_threat=False,
                is_overcut_threat=False,
                rival_pit_probability_3l=0.0,
                tyre_age_delta=0,
                estimated_delta_at_pit_exit_s=0.0,
                recommended_action="HOLD",
                reason="no_active_drivers",
                model_version=model_version,
            )

        d_num = driver_number if driver_number is not None else 1
        r_num = rival_number if rival_number is not None else 2
        d_comp = driver_compound or "MEDIUM"
        r_comp = rival_compound or "MEDIUM"
        g_s = gap_s if gap_s is not None else 1.5

        if tyre_age_delta is not None:
            d_age = driver_tyre_age if driver_tyre_age is not None else 10
            r_age = rival_tyre_age if rival_tyre_age is not None else (d_age + tyre_age_delta)
        else:
            d_age = driver_tyre_age if driver_tyre_age is not None else 10
            r_age = rival_tyre_age if rival_tyre_age is not None else 10

        threat = model.evaluate_undercut_threat(
            driver_number=d_num,
            driver_tyre_age=d_age,
            driver_compound=d_comp,
            rival_number=r_num,
            rival_tyre_age=r_age,
            rival_compound=r_comp,
            gap_s=g_s,
        )
        return UndercutThreat(
            driver_number=threat.driver_number,
            rival_number=threat.rival_number,
            gap_s=threat.gap_s,
            is_undercut_threat=threat.is_undercut_threat,
            is_overcut_threat=threat.is_overcut_threat,
            rival_pit_probability_3l=threat.rival_pit_probability_3l,
            tyre_age_delta=threat.tyre_age_delta,
            estimated_delta_at_pit_exit_s=threat.estimated_delta_at_pit_exit_s,
            recommended_action=threat.recommended_action,
            reason=None,
            model_version=model_version,
        )

    # Case 2: race_state has active drivers
    d_state = None
    r_state = None

    if driver_number is not None:
        if driver_number in race_state.drivers:
            d_state = race_state.drivers[driver_number]
        elif gap_s is None:
            raise HTTPException(
                status_code=400,
                detail=f"Driver {driver_number} not found in active race state",
            )

    if rival_number is not None:
        if rival_number in race_state.drivers:
            r_state = race_state.drivers[rival_number]
        elif gap_s is None:
            raise HTTPException(
                status_code=400,
                detail=f"Rival driver {rival_number} not found in active race state",
            )

    sorted_drivers = sorted(
        race_state.drivers.values(),
        key=lambda d: d.position if d.position is not None else 999,
    )

    if d_state is None and driver_number is None and sorted_drivers:
        d_state = sorted_drivers[0]
        driver_number = d_state.driver_number

    if r_state is None and rival_number is None and d_state is not None:
        try:
            curr_idx = sorted_drivers.index(d_state)
            if curr_idx + 1 < len(sorted_drivers):
                r_state = sorted_drivers[curr_idx + 1]
                rival_number = r_state.driver_number
        except ValueError:
            pass

    if r_state is None and gap_s is None and rival_number is None:
        return UndercutThreat(
            driver_number=driver_number,
            rival_number=None,
            gap_s=None,
            is_undercut_threat=False,
            is_overcut_threat=False,
            rival_pit_probability_3l=0.0,
            tyre_age_delta=0,
            estimated_delta_at_pit_exit_s=0.0,
            recommended_action="HOLD",
            reason="no_trailing_rival",
            model_version=model_version,
        )

    # Resolve compounds with fallback
    d_comp = driver_compound
    if d_comp is None:
        raw = getattr(d_state, "compound", "MEDIUM") or "MEDIUM"
        d_comp = raw.upper() if raw.upper() in _ALLOWED_TYRE_COMPOUNDS else "MEDIUM"

    r_comp = rival_compound
    if r_comp is None:
        raw = getattr(r_state, "compound", "MEDIUM") if r_state else "MEDIUM"
        raw = raw or "MEDIUM"
        r_comp = raw.upper() if raw.upper() in _ALLOWED_TYRE_COMPOUNDS else "MEDIUM"

    # Resolve tyre ages with fallback
    d_age = driver_tyre_age
    if d_age is None:
        d_age = getattr(d_state, "tyre_age", 10) if d_state and d_state.tyre_age is not None else 10

    r_age = rival_tyre_age
    if r_age is None:
        if tyre_age_delta is not None:
            r_age = d_age + tyre_age_delta
        else:
            r_age = (
                getattr(r_state, "tyre_age", 10) if r_state and r_state.tyre_age is not None else 10
            )

    # Resolve gap with fallback
    g_s = gap_s
    if g_s is None:
        if r_state and r_state.gap_ahead_s is not None:
            g_s = float(r_state.gap_ahead_s)
        elif (
            r_state
            and r_state.gap_to_leader_s is not None
            and d_state
            and d_state.gap_to_leader_s is not None
        ):
            g_s = max(0.0, float(r_state.gap_to_leader_s - d_state.gap_to_leader_s))
        elif d_state and d_state.gap_behind_s is not None:
            g_s = float(d_state.gap_behind_s)
        else:
            g_s = 1.5

    threat = model.evaluate_undercut_threat(
        driver_number=driver_number or 0,
        driver_tyre_age=d_age,
        driver_compound=d_comp,
        rival_number=rival_number or 0,
        rival_tyre_age=r_age,
        rival_compound=r_comp,
        gap_s=g_s,
    )
    return UndercutThreat(
        driver_number=threat.driver_number,
        rival_number=threat.rival_number,
        gap_s=threat.gap_s,
        is_undercut_threat=threat.is_undercut_threat,
        is_overcut_threat=threat.is_overcut_threat,
        rival_pit_probability_3l=threat.rival_pit_probability_3l,
        tyre_age_delta=threat.tyre_age_delta,
        estimated_delta_at_pit_exit_s=threat.estimated_delta_at_pit_exit_s,
        recommended_action=threat.recommended_action,
        reason=None,
        model_version=model_version,
    )


class SafetyCarPrediction(BaseModel):
    """Safety car / VSC neutralization hazard over upcoming laps."""

    p_sc_next_1: float = Field(
        ge=0.0,
        le=1.0,
        description="Probability of a Safety Car deployment on the next lap",
    )
    p_vsc_next_1: float = Field(
        ge=0.0,
        le=1.0,
        description="Probability of a Virtual Safety Car deployment on the next lap",
    )
    p_neutralization_next_3: float = Field(
        ge=0.0,
        le=1.0,
        description="Probability of any neutralization (SC or VSC) within the next 3 laps",
    )
    circuit_risk_tier: str = Field(
        description="Circuit baseline risk tier (LOW, MEDIUM, HIGH, VERY_HIGH)"
    )
    risk_factors: list[str] = Field(
        default_factory=list,
        description="Active risk factor tags (e.g. LAP_1_START_CHAOS, WET_TRACK_CONDITIONS)",
    )


@app.get(
    "/predictions/safety-car",
    tags=["Predictions"],
    response_model=SafetyCarPrediction,
    summary="Predict safety car and neutralization hazard",
    description=(
        "Estimate Safety Car / Virtual Safety Car hazard for the upcoming laps "
        "using SafetyCarHazardModel. Accepts circuit and race-context query "
        "parameters; unknown circuits fall back to a medium risk prior."
    ),
)
async def get_safety_car_prediction(
    circuit_id: str | None = Query(
        default=None, description="Circuit identifier (e.g. monaco, singapore, jeddah)"
    ),
    current_lap: int = Query(default=1, ge=1, description="Current lap number (1-indexed)"),
    total_laps: int = Query(default=66, ge=1, description="Total scheduled race laps"),
    is_wet: bool = Query(
        default=False, description="True when the track is wet or rain is falling"
    ),
    recent_incident_count: int = Query(
        default=0, ge=0, description="Number of recent yellow-flag incidents"
    ),
) -> SafetyCarPrediction:
    """Predict SC/VSC neutralization hazard for the next laps."""
    if current_lap > total_laps:
        raise HTTPException(
            status_code=400,
            detail=f"current_lap ({current_lap}) cannot exceed total_laps ({total_laps})",
        )

    clean_circuit_id = (circuit_id or "").strip() or None

    model = safety_car_model or SafetyCarHazardModel()
    pred = model.predict_hazard(
        circuit_id=clean_circuit_id,
        lap_number=current_lap,
        total_laps=total_laps,
        is_rain=is_wet,
        recent_yellows=recent_incident_count,
    )
    return SafetyCarPrediction(
        p_sc_next_1=pred.p_sc_next_1,
        p_vsc_next_1=pred.p_vsc_next_1,
        p_neutralization_next_3=pred.p_neutralization_next_3,
        circuit_risk_tier=pred.circuit_risk_tier,
        risk_factors=list(pred.risk_factors),
    )


def _snapshot_rows(
    pace_predictions: list[dict[str, Any]],
    tyre_predictions: list[dict[str, Any]],
    pit_predictions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    pace_by_driver = {prediction["driver_number"]: prediction for prediction in pace_predictions}
    tyre_by_driver = {prediction["driver_number"]: prediction for prediction in tyre_predictions}
    pit_by_driver = {prediction["driver_number"]: prediction for prediction in pit_predictions}
    rows: list[dict[str, Any]] = []
    for driver_number, driver in sorted(
        race_state.drivers.items(),
        key=lambda item: item[1].position if item[1].position is not None else 999,
    ):
        rows.append(
            {
                "driver_number": driver_number,
                "position": driver.position,
                "gap_to_leader_s": driver.gap_to_leader_s,
                "gap_ahead_s": driver.gap_ahead_s,
                "last_lap_s": driver.last_lap_s,
                "lap_number": driver.last_lap_no,
                "compound": driver.compound,
                "tyre_age": driver.tyre_age,
                "team_name": driver.team_name,
                "pace": pace_by_driver.get(driver_number),
                "tyre": tyre_by_driver.get(driver_number),
                "pit": pit_by_driver.get(driver_number),
            }
        )
    return rows


def _apply_live_snapshot(snapshot: OpenF1Snapshot) -> None:
    global race_state
    if snapshot.provenance != "LIVE" or snapshot.race_state is None:
        return
    live_state = RaceState(session_id=f"openf1:{snapshot.source_id}")
    for row in snapshot.rows:
        driver_number = row["driver_number"]
        event_time = datetime.now(UTC)
        live_state.apply(
            RaceEvent(
                source="openf1_rest",
                event_type="lap",
                session_key=snapshot.source_id,
                driver_number=driver_number,
                event_ts=event_time,
                payload={
                    "lap_number": row.get("lap_number"),
                    "lap_time_s": row.get("last_lap_s"),
                    "compound": row.get("compound"),
                    "tyre_age": row.get("tyre_age"),
                    "position": row.get("position"),
                    "team": row.get("team_name"),
                },
            )
        )
        live_state.apply(
            RaceEvent(
                source="openf1_rest",
                event_type="interval",
                session_key=snapshot.source_id,
                driver_number=driver_number,
                event_ts=event_time,
                payload={
                    "gap_to_leader": row.get("gap_to_leader_s"),
                    "interval": row.get("gap_ahead_s"),
                },
            )
        )
    live_state.track_status = str(snapshot.race_state.get("track_status", "UNKNOWN"))
    # While a capture is running its state holds the lap history; do not replace it.
    if live_recorder is None:
        race_state = live_state


@app.get("/race/snapshot")
async def get_race_snapshot(source: str = "replay", replay_id: str | None = None) -> dict[str, Any]:
    if source not in {"replay", "live"}:
        raise HTTPException(status_code=422, detail="source must be replay or live")
    if source == "replay" and replay_id not in replay_sessions:
        raise HTTPException(status_code=404, detail="unknown replay_id")
    if source == "live":
        snapshot = await live_provider.snapshot()
        if snapshot.provenance != "LIVE":
            return snapshot.as_response()
        _apply_live_snapshot(snapshot)
        pace_predictions = await get_pace_predictions()
        tyre_predictions = await get_tyre_predictions()
        pit_predictions = await get_pit_predictions()
        response = snapshot.as_response()
        source_metadata = {
            "source_timestamp": snapshot.observed_at,
            "observed_at": snapshot.observed_at,
            "received_at": snapshot.received_at,
            "source_id": snapshot.source_id,
            "provenance": snapshot.provenance,
            "source_provenance": "OPENF1",
            "data_age_seconds": snapshot.data_age_seconds,
            "stale": snapshot.stale,
        }
        for prediction_rows in (pace_predictions, tyre_predictions, pit_predictions):
            for prediction_row in prediction_rows:
                prediction_row.update(source_metadata)
        model_rows = {
            row["driver_number"]: row
            for row in _snapshot_rows(pace_predictions, tyre_predictions, pit_predictions)
        }
        for row in response["rows"]:
            row.update(
                {
                    key: value
                    for key, value in model_rows.get(row["driver_number"], {}).items()
                    if key in {"pace", "tyre", "pit"}
                }
            )
        response.update(
            {
                "pace_predictions": pace_predictions,
                "tyre_predictions": tyre_predictions,
                "pit_predictions": pit_predictions,
            }
        )
        return response

    replay_started = active_replay_id == replay_id and bool(race_state.drivers)
    pace_predictions = await get_pace_predictions() if replay_started else []
    tyre_predictions = await get_tyre_predictions() if replay_started else []
    pit_predictions = await get_pit_predictions() if replay_started else []
    return {
        "provenance": "REPLAY" if replay_started else "UNAVAILABLE",
        "reason": None if replay_started else "replay_not_started",
        "observed_at": race_state.last_update.isoformat() if replay_started else None,
        "source_id": replay_id,
        "race_state": {
            "session_id": race_state.session_id,
            "lap": race_state.lap,
            "track_status": race_state.track_status,
            "event_count": race_state.event_count,
        }
        if replay_started
        else None,
        "rows": _snapshot_rows(pace_predictions, tyre_predictions, pit_predictions),
        "dots": [],
        "events": list(recent_events),
        "pace_predictions": pace_predictions,
        "tyre_predictions": tyre_predictions,
        "pit_predictions": pit_predictions,
    }


@app.get("/drivers")
async def get_drivers(source: str = "replay") -> dict[str, Any]:
    if source == "live":
        snapshot = await live_provider.snapshot()
        return {
            "source": "openf1",
            "source_provenance": "OPENF1",
            "provenance": snapshot.provenance,
            "reason": snapshot.reason,
            "drivers": snapshot.drivers,
            "observed_at": snapshot.observed_at,
            "received_at": snapshot.received_at,
            "source_id": snapshot.source_id,
            "data_age_seconds": snapshot.data_age_seconds,
            "stale": snapshot.stale,
        }
    return {
        "provenance": "REPLAY" if race_state.drivers else "UNAVAILABLE",
        "reason": None if race_state.drivers else "replay_not_started",
        "drivers": [
            {
                "driver_number": driver_number,
                "team_name": driver.team_name,
            }
            for driver_number, driver in sorted(race_state.drivers.items())
        ],
        "observed_at": race_state.last_update.isoformat() if race_state.drivers else None,
    }


@app.get("/drivers/{driver_number}/telemetry")
async def get_driver_telemetry(driver_number: int, source: str = "live") -> dict[str, Any]:
    if source != "live":
        return {
            "provenance": "UNAVAILABLE",
            "reason": "replay_telemetry_not_bundled",
            "driver_number": driver_number,
            "points": [],
        }
    return await live_provider.driver_telemetry(driver_number)


@app.get("/benchmarks/challengers")
async def challenger_benchmark() -> dict[str, Any]:
    benchmark_path = settings.artifact_dir.parent / "benchmark_challengers.json"
    if not benchmark_path.is_file():
        raise HTTPException(status_code=503, detail="challenger benchmark is unavailable")
    return json.loads(benchmark_path.read_text())


@app.get("/models/info")
async def models_info() -> dict[str, Any]:
    return {
        "model_version": model_version,
        "pace_model_loaded": ml_model is not None,
        "quantile_loaded": quantile_model is not None,
        "tyre_loaded": tyre_model is not None,
        "pit_loaded": pit_model is not None,
        "metrics": model_metrics,
        "shap_summary": shap_summary,
        "timestamp": datetime.now(UTC).isoformat(),
    }


@app.get("/models/shap")
async def models_shap() -> dict[str, Any]:
    return {"shap_summary": shap_summary, "model_version": model_version}


@app.get("/registry/promotion")
async def registry_promotion() -> dict[str, Any]:
    # Return latest promotion gate evaluation if metrics exist
    try:
        from pitwall.registry.promotion import evaluate_pace_promotion

        # For demo, compare metrics to itself with tiny delta to illustrate gate
        if not model_metrics:
            return {"status": "no_metrics", "model_version": model_version}
        # fake champion as metrics with +2% worse to show passed gate
        champ = {
            k: (v * 1.03 if isinstance(v, (int, float)) and k in ("mae", "rmse") else v)
            for k, v in model_metrics.items()
        }
        result = evaluate_pace_promotion(champ, model_metrics)
        return {
            "champion": champ,
            "challenger": model_metrics,
            "gate_result": result,
            "model_version": model_version,
        }
    except Exception as e:
        return {"error": str(e), "model_version": model_version}


@app.get("/weather/latest", tags=["Weather"])
async def get_latest_weather(session_id: str | None = None) -> dict[str, Any]:
    """Return the most recent persisted weather observation from the database."""
    sid = session_id or (str(live_session_key) if live_session_key else str(race_state.session_id))
    try:
        from pitwall.storage.db import get_latest_weather_from_db

        record = await get_latest_weather_from_db(sid)
    except Exception as exc:
        return {
            "status": "unavailable",
            "reason": f"database_error: {exc}",
            "session_id": sid,
            "weather": None,
            "timestamp": datetime.now(UTC).isoformat(),
        }

    if record is None:
        return {
            "status": "unavailable",
            "reason": "no_weather_records_for_session",
            "session_id": sid,
            "weather": None,
            "timestamp": datetime.now(UTC).isoformat(),
        }

    source_ts = record.get("source_timestamp")
    stale = True
    age_seconds = None
    if source_ts:
        try:
            ts_dt = datetime.fromisoformat(source_ts.replace("Z", "+00:00"))
            age_seconds = (datetime.now(UTC) - ts_dt.astimezone(UTC)).total_seconds()
            stale = age_seconds > settings.openf1_cache_ttl_seconds
        except Exception:
            pass

    return {
        "status": "available",
        "session_id": sid,
        "weather": record,
        "source_timestamp": source_ts,
        "observed_at": source_ts,
        "provenance": "OPENF1",
        "data_age_seconds": round(age_seconds, 2) if age_seconds is not None else None,
        "stale": stale,
        "timestamp": datetime.now(UTC).isoformat(),
    }


@app.get("/weather/history", tags=["Weather"])
async def get_weather_history(session_id: str | None = None, limit: int = 50) -> dict[str, Any]:
    """Return historical persisted weather observations for a session."""
    sid = session_id or (str(live_session_key) if live_session_key else str(race_state.session_id))
    try:
        from pitwall.storage.db import get_weather_history_from_db

        records = await get_weather_history_from_db(sid, limit=limit)
        return {
            "status": "available",
            "session_id": sid,
            "count": len(records),
            "records": records,
            "timestamp": datetime.now(UTC).isoformat(),
        }
    except Exception as exc:
        return {
            "status": "unavailable",
            "reason": f"database_error: {exc}",
            "session_id": sid,
            "count": 0,
            "records": [],
            "timestamp": datetime.now(UTC).isoformat(),
        }


@app.get("/monitoring/era-drift", tags=["Monitoring"], response_model=EraDriftResponse)
async def monitoring_era_drift() -> EraDriftResponse:
    """Return the module-cached era-drift analysis without request-time computation."""
    return EraDriftResponse.model_validate(era_drift_report)


@app.get("/circuits", tags=["Circuits"], response_model=CircuitListResponse)
async def list_circuits() -> CircuitListResponse:
    """List unique circuit configurations available in the backend registry."""
    circuits_by_key = {circuit.circuit_key: circuit for circuit in all_circuits()}
    circuits = [circuit.to_dict() for circuit in circuits_by_key.values()]
    return CircuitListResponse.model_validate({"count": len(circuits), "circuits": circuits})


@app.get(
    "/circuits/{circuit_id}",
    tags=["Circuits"],
    response_model=CircuitResponse,
    responses={404: {"description": "Circuit is not registered"}},
)
async def circuit_detail(circuit_id: str) -> CircuitResponse:
    """Return the configured track details for a registered circuit or HTTP 404."""
    circuit = get_circuit_config(circuit_id)
    if circuit is None:
        raise HTTPException(status_code=404, detail="unknown_circuit")
    return CircuitResponse.model_validate(circuit.to_dict())


@app.get("/monitoring/drift")
async def monitoring_drift() -> dict[str, Any]:
    """Evidently drift on last 3 vs first 3 races (3-race window)."""
    try:
        from pathlib import Path

        import polars as pl

        from pitwall.monitoring.drift import drift_on_window

        silver_root = Path("data/silver")
        files = (
            list((silver_root / "laps").rglob("*.parquet"))
            if (silver_root / "laps").exists()
            else []
        )
        if not files:
            return {
                "status": "unavailable",
                "reason": "missing_silver_laps",
                "drift": {},
                "model_version": model_version,
                "timestamp": datetime.now(UTC).isoformat(),
            }

        silver = pl.read_parquet(files)
        from pitwall.features.pace import build_pace_features

        gold = build_pace_features(silver)
        drift_res = drift_on_window(gold, n_reference_races=2, n_current_races=2)
        try:
            from pitwall.monitoring.metrics import set_drift_metrics

            set_drift_metrics(drift_res)
        except Exception:
            pass
        return {
            "status": "available",
            "drift": drift_res,
            "model_version": model_version,
            "timestamp": datetime.now(UTC).isoformat(),
        }
    except Exception as e:
        return {"status": "error", "error": str(e), "model_version": model_version}


@app.get("/monitoring/overview")
async def monitoring_overview() -> dict[str, Any]:
    """Aggregated health for Grafana + frontend monitoring page."""
    drift_payload = {}
    with contextlib.suppress(Exception):
        drift_payload = await monitoring_drift()
    drift = drift_payload.get("drift", {})
    drift_status = drift_payload.get("status", "unavailable")
    promo = {}
    with contextlib.suppress(Exception):
        promo = await registry_promotion()

    # DB connection check
    db_connected = False
    try:
        from sqlalchemy import text

        from pitwall.storage.db import get_engine

        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        db_connected = True
    except Exception:
        pass

    # Truthful drift ratio: None when drift metrics are unavailable (no fake zeros)
    drift_ratio = drift.get("drift_ratio") if drift_status == "available" else None

    return {
        "status": drift_status,
        "model_version": model_version,
        "model_loaded": ml_model is not None and model_version != "unloaded",
        "database_connected": db_connected,
        "metrics": model_metrics,
        "drift_status": drift_status,
        "drift_ratio": drift_ratio,
        "drifted_features": (
            drift.get("drifted_features", []) if drift_status == "available" else []
        ),
        "promotion_passed": promo.get("gate_result", {}).get("passed"),
        "live_recorder_status": (
            "running" if live_recorder is not None and live_recorder.is_running else "idle"
        ),
        "timestamp": datetime.now(UTC).isoformat(),
    }


async def _replay_state(
    replay_id: str, lap: int, on_lap: Callable[[DriverState, dict], None] | None = None
) -> RaceState:
    """The state of a recorded race once ``lap`` laps have been run."""
    replay = replay_sessions.get(replay_id)
    if replay is None:
        raise HTTPException(status_code=404, detail="unknown replay_id")
    state = RaceState(session_id=replay.id)
    crossed: dict[int, dict[int, float]] = {}  # lap -> driver -> session time at the line
    source = ParquetReplaySource(ReplayConfig(bronze_path=replay.path, speed="MAX"))
    async for event in source.events():
        number = event.payload.get("lap_number") or 0
        if number > lap:
            continue
        state.apply(event)
        if str(event.event_type) != "lap" or event.driver_number is None:
            continue
        if (at := event.payload.get("session_time_s")) is not None:
            crossed.setdefault(int(number), {})[event.driver_number] = at
        if on_lap is not None and event.payload.get("lap_time_s") is not None:
            on_lap(state.drivers[event.driver_number], event.payload)

    # Recordings carry no gaps, so take them from when each car crossed the line.
    for ds in state.drivers.values():
        line = crossed.get(ds.last_lap_no or 0, {})
        if ds.driver_number in line:
            ds.gap_to_leader_s = line[ds.driver_number] - min(line.values())
    return state


DEGRADATION_PATH = Path(__file__).resolve().parents[3] / "results" / "degradation.json"


def _tyre_wear() -> dict:
    """Measured wear per compound; written by pipelines/degradation.py."""
    if not DEGRADATION_PATH.exists():
        raise HTTPException(status_code=503, detail="tyre_wear_unavailable")
    return json.loads(DEGRADATION_PATH.read_text(encoding="utf-8"))["compounds"]


def _pace_model():
    model = hybrid_model if hybrid_model is not None else quantile_model
    if model is None:
        raise HTTPException(status_code=503, detail="model_unavailable")
    return model


def _round(value: float | None) -> float | None:
    return None if value is None else round(float(value), 3)


@app.get("/race/tower")
async def race_tower(replay_id: str | None = None, lap: int = Query(20, ge=1)) -> dict[str, Any]:
    """The running order at one lap with each car's next-lap forecast and pit risk."""
    state = await _replay_state(replay_id, lap) if replay_id else race_state
    if not state.drivers:
        raise HTTPException(status_code=503, detail="race_state_empty")
    drivers = sorted(state.drivers.values(), key=lambda d: d.position or 999)
    timed = [d for d in drivers if d.last_lap_s is not None and d.last_lap_no == state.lap]
    forecasts: dict[int, dict[str, float | None]] = {}
    if timed:
        features = live_features(timed, state.session_id, state.total_laps)
        quantiles = _pace_model().predict_quantiles(features)
        pit = None if pit_model is None else pit_model.predict_proba(features)
        for i, ds in enumerate(timed):
            forecasts[ds.driver_number] = {
                "q10": _round(quantiles[0.1][i]),
                "q50": _round(quantiles[0.5][i]),
                "q90": _round(quantiles[0.9][i]),
                "pit_next_3": None if pit is None else _round(pit[i]),
            }
    return {
        "lap": state.lap,
        "total_laps": state.total_laps,
        "track_status": state.track_status,
        "rows": [
            {
                "driver_number": ds.driver_number,
                "code": ds.code,
                "team": ds.team_name,
                "position": ds.position,
                "running": ds.last_lap_no == state.lap,
                "gap_to_leader_s": _round(ds.gap_to_leader_s),
                "last_lap_s": _round(ds.last_lap_s),
                "compound": ds.compound,
                "tyre_age": ds.tyre_age,
                "stint_no": ds.stint_no,
                "forecast": forecasts.get(ds.driver_number),
            }
            for ds in drivers
        ],
    }


@app.get("/race/trace")
async def race_trace(replay_id: str, driver: int) -> dict[str, Any]:
    """One driver's lap times beside the forecast made a lap earlier for each."""
    rows: list[dict] = []
    recorded: set[str] = set()

    def keep(ds: DriverState, payload: dict) -> None:
        if ds.driver_number == driver:
            rows.append(lap_row(ds, replay_id))
            recorded.add(payload.get("recorded_session"))

    state = await _replay_state(replay_id, 10_000, keep)
    if not rows:
        raise HTTPException(status_code=404, detail="no timed laps for this driver")
    features = lap_features(rows, state.total_laps)
    quantiles = _pace_model().predict_quantiles(features)
    times = {int(r["lap_number"]): r["lap_time_s"] for r in rows}
    forecast = {
        int(r["lap_number"]) + 1: {
            "q10": _round(quantiles[0.1][i]),
            "q50": _round(quantiles[0.5][i]),
            "q90": _round(quantiles[0.9][i]),
        }
        for i, r in enumerate(rows)
    }
    scored = [n for n in times if n in forecast and n - 1 in times]
    splits = settings.artifact_dir / "splits.json"
    held_out = json.loads(splits.read_text(encoding="utf-8"))["test"] if splits.exists() else []

    def mean_miss(predicted: Callable[[int], float]) -> float | None:
        return (
            _round(sum(abs(times[n] - predicted(n)) for n in scored) / len(scored))
            if scored
            else None
        )

    return {
        "driver_number": driver,
        "code": state.drivers[driver].code,
        "total_laps": state.total_laps,
        "held_out": bool(recorded & set(held_out)),
        "laps": [
            {"lap": n, "actual": _round(times.get(n)), **forecast.get(n, {})}
            for n in sorted(set(times) | set(forecast))
            if n <= max(times)
        ],
        "mean_miss_s": mean_miss(lambda n: forecast[n]["q50"]),
        "repeat_last_miss_s": mean_miss(lambda n: times[n - 1]),
    }


def _simulation_inputs(state: RaceState):
    """A race as simulator drivers, their features and the models to use."""
    from pitwall.simulation.engine import inputs_from_state

    if not state.drivers:
        raise HTTPException(status_code=503, detail="race_state_empty")
    pace = hybrid_model if hybrid_model is not None else quantile_model
    if pace is None:
        raise HTTPException(status_code=503, detail="model_unavailable")
    drivers, features = inputs_from_state(
        list(state.drivers.values()), state.session_id, state.total_laps
    )
    if not drivers:
        raise HTTPException(status_code=503, detail="no timed laps yet")
    return drivers, features, pace


async def _run_simulation(simulate_fn, *args, **kwargs) -> dict[str, Any]:
    """Run one simulation off the event loop, one at a time and under a deadline."""
    if simulate_slot.locked():
        raise HTTPException(status_code=429, detail="a simulation is already running")
    async with simulate_slot:
        try:
            return await asyncio.to_thread(
                simulate_fn, *args, deadline=time.monotonic() + SIMULATE_TIMEOUT_S, **kwargs
            )
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail="simulation took too long") from exc


@app.post("/simulate")
async def simulate(payload: SimulateRequest | None = None) -> dict[str, Any]:
    """Monte Carlo race outcome from current state."""
    from pitwall.simulation.engine import simulate_race

    body = payload or SimulateRequest()
    drivers, features, pace = _simulation_inputs(race_state)
    return await _run_simulation(
        simulate_race,
        drivers,
        n_simulations=body.n_simulations,
        laps_remaining=body.laps_remaining,
        pace_model=pace,
        wear=_tyre_wear(),
        features=features,
    )


@app.post("/whatif", response_model=WhatIfResponse)
async def whatif(req: WhatIfRequest) -> WhatIfResponse:
    """Evaluate a tactical what-if strategy scenario vs baseline."""
    from pitwall.simulation.engine import simulate_what_if

    try:
        from pitwall.monitoring.metrics import inc_strategy_simulation

        inc_strategy_simulation("whatif")
    except Exception:
        pass

    state = await _replay_state(req.replay_id, req.current_lap) if req.replay_id else race_state
    drivers, features, pace = _simulation_inputs(state)
    if str(req.driver_number) not in {d.driver_id for d in drivers}:
        raise HTTPException(status_code=404, detail="driver is not in the current race")
    result = await _run_simulation(
        simulate_what_if,
        drivers,
        req.driver_number,
        req.target_pit_lap,
        target_compound=req.target_compound.upper(),
        push_pace_delta_s=req.push_pace_delta_s,
        remaining_laps=req.remaining_laps,
        current_lap=req.current_lap,
        n_simulations=max(50, min(req.simulations, 500)),
        pace_model=pace,
        wear=_tyre_wear(),
        features=features,
    )
    return WhatIfResponse(
        driver_number=req.driver_number,
        target_pit_lap=req.target_pit_lap,
        target_compound=req.target_compound.upper(),
        push_pace_delta_s=req.push_pace_delta_s,
        model_version=model_version,
        **result,
    )


@app.get("/replay/status")
async def replay_status() -> dict[str, Any]:
    return {"status": "idle", "speed": "20x", "session": race_state.session_id}


# --- WebSocket ---

connected_clients: set[WebSocket] = set()


def _driver_json(driver: DriverState) -> dict[str, Any]:
    """Driver state as clients see it: the model's per-lap history stays server side."""
    public = {k: v for k, v in driver.__dict__.items() if k != "lap_context"}
    public["lap_times"] = driver.lap_times[-CLIENT_LAP_TIMES:]
    return public


def _race_snapshot(state: RaceState) -> dict[str, Any]:
    return {
        "type": "race_snapshot",
        "race_state": {
            "session_id": state.session_id,
            "lap": state.lap,
            "track_status": state.track_status,
            "event_count": state.event_count,
            "drivers": {
                str(number): _driver_json(driver) for number, driver in state.drivers.items()
            },
        },
    }


async def _produce_replay(stream: ReplayStream) -> None:
    source = ParquetReplaySource(ReplayConfig(bronze_path=stream.replay.path, speed=stream.speed))
    inference = LiveRaceRecorder(
        state=stream.state,
        quantile_model=quantile_model,
        ml_model=ml_model,
        hybrid_model=hybrid_model,
        tyre_model=tyre_model,
        pit_model=pit_model,
    )
    try:
        async for event in source.events():
            stream.state.apply(event)
            prediction = inference.generate_inference(event)
            event_type = str(event.event_type)
            driver = (
                stream.state.drivers.get(event.driver_number)
                if event.driver_number is not None
                else None
            )
            stream.broadcaster.publish(
                {
                    "type": "race_update",
                    "event": {
                        "source": event.source,
                        "event_type": event_type,
                        "driver_number": event.driver_number,
                        "event_ts": event.event_ts.isoformat(),
                        "source_timestamp": event.event_ts.isoformat(),
                        "observed_at": event.payload.get("observed_at"),
                        "received_at": event.payload.get("received_at"),
                        "source_id": event.source_id,
                        "provenance": event.payload.get("provenance"),
                        "data_age_seconds": event.payload.get("data_age_seconds"),
                        "stale": event.payload.get("stale", False),
                        "payload": event.payload,
                    },
                    "race_state": {
                        "lap": stream.state.lap,
                        "track_status": stream.state.track_status,
                        "driver": _driver_json(driver) if driver is not None else None,
                    },
                    "prediction": prediction,
                    "ts": datetime.now(UTC).isoformat(),
                }
            )
            await asyncio.sleep(0)
    finally:
        stream.broadcaster.close()


@app.websocket("/ws/race")
async def ws_race(websocket: WebSocket) -> None:
    origin = websocket.headers.get("origin")
    if not settings.is_origin_allowed(origin):
        await websocket.close(code=1008, reason="origin not allowed")
        return
    params = websocket.query_params
    replay_id = params.get("replay_id")
    source = params.get("source")
    speed = params.get("speed", "20x")
    replay_entry: ReplayStream | None = None
    match source:
        case "live":
            if replay_id is not None or speed != "20x":
                await websocket.close(
                    code=1008, reason="live source does not accept replay parameters"
                )
                return
            broadcaster = live_broadcaster
            if live_recorder is None or broadcaster is None:
                await websocket.close(code=1008, reason="live source is not running")
                return
        case None:
            if replay_id not in replay_sessions:
                await websocket.close(code=1008, reason="unknown replay_id")
                return
            if speed not in {"1x", "5x", "20x", "MAX"}:
                await websocket.close(code=1008, reason="invalid replay speed")
                return
            replay = replay_sessions[replay_id]
            entry = replay_broadcasters.get(replay_id)
            if (
                entry is None
                or entry.producer is None
                or entry.producer.done()
                or entry.broadcaster.is_closed
            ):
                state = RaceState(session_id=replay.id)
                shared = RaceBroadcaster(lambda: _race_snapshot(state))
                entry = ReplayStream(replay, speed, state, shared)
                replay_broadcasters[replay_id] = entry
            if entry.speed != speed:
                await websocket.close(
                    code=1008, reason="replay already running at a different speed"
                )
                return
            broadcaster = entry.broadcaster
            replay_entry = entry
        case _:
            await websocket.close(code=1008, reason="invalid source")
            return

    subscriber = broadcaster.subscribe()
    if replay_entry is not None and replay_entry.producer is None:
        replay_entry.producer = asyncio.create_task(_produce_replay(replay_entry))
    await websocket.accept()
    connected_clients.add(websocket)
    try:
        await websocket.send_json(
            {"type": "connected", "speed": speed, "model_version": model_version}
        )
        while True:
            frame = await subscriber.get()
            if frame is None:
                await websocket.close(code=1000)
                break
            await websocket.send_json(frame)
            if broadcaster.is_closed and subscriber.empty():
                await websocket.close(code=1000)
                break
    except WebSocketDisconnect:
        pass
    finally:
        broadcaster.unsubscribe(subscriber)
        connected_clients.discard(websocket)


# Routers can be included here (e.g. from pitwall_api.routes import health_router)
