"""AI Pulse web service.

Endpoints
  GET  /                         explainer page
  GET  /api/v1/info              version + build metadata
  GET  /api/v1/presets           model and GPU presets
  POST /api/v1/compute/estimate  GPU memory estimate
  GET  /healthz                  liveness  (process is up)
  GET  /readyz                   readiness (ready for traffic; flips false on shutdown)
  GET  /metrics                  Prometheus metrics
"""

from __future__ import annotations

import logging
import os
import random
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from pydantic import BaseModel, Field

from . import __version__
from .compute import BYTES_PER_PARAM, GPUS, PRESETS, ModelShape, estimate
from .content import SECTIONS

BASE = Path(__file__).parent

APP_VERSION = os.getenv("APP_VERSION", __version__)
GIT_SHA = os.getenv("GIT_SHA", "dev")
ENVIRONMENT = os.getenv("ENVIRONMENT", "local")
# Used only to demonstrate an automated rollback: a canary built with
# FAULT_ERROR_RATE=0.3 fails its analysis and Argo Rollouts aborts it.
FAULT_ERROR_RATE = float(os.getenv("FAULT_ERROR_RATE", "0"))

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format='{"ts":"%(asctime)s","level":"%(levelname)s","msg":"%(message)s"}',
)
log = logging.getLogger("aipulse")

REQUESTS = Counter("http_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
ESTIMATES = Counter("aipulse_estimates_total", "Compute estimates served", ["gpu", "precision"])
BUILD = Gauge("aipulse_build_info", "Build metadata", ["version", "git_sha", "environment"])
BUILD.labels(APP_VERSION, GIT_SHA, ENVIRONMENT).set(1)

_ready = {"value": True}


@asynccontextmanager
async def lifespan(_app):
    log.info(f"starting version={APP_VERSION} sha={GIT_SHA} env={ENVIRONMENT}")
    yield
    # uvicorn stops accepting connections and drains in-flight requests on SIGTERM.
    # The pod's preStop sleep has already given the ALB time to deregister us.
    _ready["value"] = False
    log.info("shutdown complete")


app = FastAPI(title="AI Pulse", version=APP_VERSION, docs_url="/docs", redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=str(BASE / "templates"))


@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    start = time.perf_counter()
    status = 500
    try:
        if FAULT_ERROR_RATE > 0 and request.url.path.startswith("/api/") and random.random() < FAULT_ERROR_RATE:
            response: Response = JSONResponse({"error": "injected fault"}, status_code=500)
        else:
            response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        path = getattr(route, "path", "unmatched")
        if path not in ("/metrics", "/healthz", "/readyz"):
            REQUESTS.labels(request.method, path, str(status)).inc()
            LATENCY.labels(request.method, path).observe(time.perf_counter() - start)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "sections": SECTIONS,
            "version": APP_VERSION,
            "sha": GIT_SHA[:7],
            "environment": ENVIRONMENT,
            "presets": sorted(PRESETS),
            "gpus": list(GPUS),
            "precisions": list(BYTES_PER_PARAM),
        },
    )


@app.get("/api/v1/info")
def info():
    return {"version": APP_VERSION, "git_sha": GIT_SHA, "environment": ENVIRONMENT}


@app.get("/api/v1/presets")
def presets():
    return {
        "models": {k: v.__dict__ for k, v in PRESETS.items()},
        "gpus": GPUS,
        "precisions": BYTES_PER_PARAM,
    }


class EstimateRequest(BaseModel):
    model: Optional[str] = Field(None, description="preset name, e.g. llama-3.1-70b")
    params_billion: Optional[float] = Field(None, gt=0, le=10000)
    layers: Optional[int] = Field(None, gt=0, le=1000)
    kv_heads: Optional[int] = Field(None, gt=0, le=1024)
    head_dim: Optional[int] = Field(None, gt=0, le=1024)
    precision: str = "bf16"
    context_tokens: int = Field(8192, gt=0, le=2_000_000)
    concurrent_requests: int = Field(8, gt=0, le=10_000)
    gpu: str = "H100-80GB"


@app.post("/api/v1/compute/estimate")
def compute_estimate(req: EstimateRequest):
    if req.model:
        shape = PRESETS.get(req.model)
        if shape is None:
            raise HTTPException(404, f"unknown model preset {req.model!r}")
    else:
        if None in (req.params_billion, req.layers, req.kv_heads, req.head_dim):
            raise HTTPException(422, "give a model preset, or params_billion, layers, kv_heads and head_dim")
        shape = ModelShape(req.params_billion, req.layers, req.kv_heads, req.head_dim)
    try:
        result = estimate(
            shape,
            precision=req.precision,
            context_tokens=req.context_tokens,
            concurrent_requests=req.concurrent_requests,
            gpu=req.gpu,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    ESTIMATES.labels(req.gpu, req.precision).inc()
    return result.to_dict()


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/readyz")
def readyz():
    if not _ready["value"]:
        return JSONResponse({"status": "shutting down"}, status_code=503)
    return {"status": "ready"}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
