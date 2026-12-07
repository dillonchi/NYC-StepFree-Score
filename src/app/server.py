"""FastAPI backend for the live weight-tuning map. Local use only (127.0.0.1)."""
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import numpy as np
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.pipeline.build_transit_layers import OUT as TRANSIT_DIR
from src.pipeline.scoring_engine import (
    CATEGORIES,
    LAND_GRID_GEOJSON,
    PRESETS,
    ROOT,
    ScoreParams,
    ScoringData,
    run_sensitivity_loop,
    score_intersections,
    score_intersections_and_aggregate,
    summarize,
)

STATIC = Path(__file__).parent / "static"
TransitLayer = Literal["subway", "bus", "lirr", "metro_north", "nyc_ferry", "si_ferry"]
PLACEHOLDER_KEYS = {"", "PASTE_KEY_HERE", "YOUR_ACTUAL_KEY", "your_carto_basemaps_key_here"}
MAX_DOTS = 6000

load_dotenv(ROOT / ".env")
state: dict = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    state["data"] = ScoringData.load()
    yield
    state.clear()


app = FastAPI(title="NYC Step-Free Score", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=2000, compresslevel=4)
# Rejects DNS-rebinding requests that would otherwise read the tile key from another site.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class Params(BaseModel):
    w_ramp: float = Field(70, ge=0, le=100)
    w_bus: float = Field(20, ge=0, le=100)
    w_subway: float = Field(10, ge=0, le=100)
    target_ramps: int = Field(8, ge=1, le=16)
    bus_radius_m: float = Field(175, ge=100, le=400)
    subway_radius_m: float = Field(150, ge=50, le=400)
    agg_mode: Literal["mean", "max", "p75"] = "mean"

    def to_engine(self) -> ScoreParams:
        return ScoreParams(**{k: getattr(self, k) for k in Params.model_fields})


class DotsRequest(Params):
    south: float
    west: float
    north: float
    east: float


class Profile(BaseModel):
    name: str = Field(max_length=80)
    params: Params


class SweepRequest(BaseModel):
    profiles: list[Profile] | None = Field(None, max_length=50)
    agg_mode: Literal["mean", "max", "p75"] = "mean"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/health")
def health():
    data = state["data"]
    return {"status": "ok", "intersections": len(data.cell), "cells": len(data.cell_ids)}


@app.get("/api/config")
def config():
    key = os.getenv("CARTO_API_KEY", "").strip().strip("\"'")
    return {
        "carto_key": None if key in PLACEHOLDER_KEYS else key,
        "categories": CATEGORIES,
        "presets": [
            {"name": p["name"], "params": Params(**vars(p["params"])).model_dump()} for p in PRESETS
        ],
    }


@app.get("/api/grid")
def grid():
    return FileResponse(LAND_GRID_GEOJSON, media_type="application/geo+json")


@app.get("/api/transit")
def transit_layers():
    return {"available": sorted(p.stem for p in TRANSIT_DIR.glob("*.geojson"))}


@app.get("/api/transit/{layer}")
def transit_layer(layer: TransitLayer):
    path = TRANSIT_DIR / f"{layer}.geojson"
    if not path.exists():
        raise HTTPException(404, "Layer not built; run src/pipeline/build_transit_layers.py")
    return FileResponse(path, media_type="application/geo+json")


@app.post("/api/score")
def score(params: Params):
    started = time.perf_counter()
    engine_params = params.to_engine()
    result = score_intersections_and_aggregate(engine_params, state["data"])
    summary = summarize(result)
    compute_ms = (time.perf_counter() - started) * 1000
    return {
        # Columns aligned with the feature order of /api/grid.
        "cells": {
            k: (v if v.dtype.kind in "iu" else np.round(v, 2)).tolist() for k, v in result.items()
        },
        "summary": summary,
        "formula": engine_params.formula(),
        "compute_ms": round(compute_ms, 2),
    }


@app.post("/api/intersections")
def intersections(req: DotsRequest):
    data = state["data"]
    scores = score_intersections(req.to_engine(), data)[0]
    inside = np.flatnonzero(
        (data.lat >= req.south) & (data.lat <= req.north)
        & (data.lon >= req.west) & (data.lon <= req.east)
    )
    shown = inside[:MAX_DOTS]
    return {
        "total": int(len(inside)),
        "points": [
            [
                round(float(data.lat[i]), 6),
                round(float(data.lon[i]), 6),
                round(float(scores[i]), 1),
                int(data.ramps[i]),
                round(float(data.bus_m[i])),
                round(float(data.subway_m[i])),
                int(data.midblock[i]),
            ]
            for i in shown
        ],
    }


@app.post("/api/sweep")
def sweep(req: SweepRequest):
    profiles = None
    if req.profiles:
        profiles = [{"name": p.name, "params": p.params.to_engine()} for p in req.profiles]
    started = time.perf_counter()
    report = run_sensitivity_loop(profiles, state["data"], agg_mode=req.agg_mode)
    report["compute_ms"] = round((time.perf_counter() - started) * 1000, 2)
    return report
