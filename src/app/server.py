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

from src.app import settings_store
from src.pipeline.build_transit_layers import OUT as TRANSIT_DIR
from src.pipeline.cell_names import name_for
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
    state["names"] = [name_for(cell) for cell in state["data"].cell_ids]
    yield
    state.clear()


app = FastAPI(title="NYC Step-Free Score", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=2000, compresslevel=4)
# Rejects DNS-rebinding requests that would otherwise read the tile key from another site.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class Params(BaseModel):
    w_ramp: float = Field(70, ge=0, le=100)
    w_bus: float = Field(30, ge=0, le=100)
    w_subway: float = Field(0, ge=0, le=100)
    target_ramps: int = Field(8, ge=0, le=16)
    bus_radius_m: float = Field(175, ge=0, le=400)
    subway_radius_m: float = Field(150, ge=0, le=400)
    agg_mode: Literal["mean", "max", "p75"] = "mean"
    m_bus: float = Field(100, ge=0, le=100)
    m_subway: float = Field(100, ge=0, le=100)
    m_rail: float = Field(100, ge=0, le=100)
    m_ferry: float = Field(25, ge=0, le=100)
    freq_weight: float = Field(100, ge=0, le=100)
    hide_share: float = Field(50, ge=0, le=100)
    hide_park: bool = False
    hide_cemetery: bool = False
    hide_airport: bool = False
    hide_jail: bool = False
    hide_special: bool = False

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


def saved_settings() -> dict:
    """Stored settings, with any entry that no longer validates left out."""
    stored = settings_store.load()
    profiles, default = [], None
    for entry in stored["profiles"]:
        try:
            profiles.append(Profile(**entry))
        except (ValueError, TypeError):
            continue
    try:
        if stored["default"] is not None:
            default = Params(**stored["default"])
    except (ValueError, TypeError):
        pass
    return {"default": default, "profiles": profiles}


def all_profiles() -> list[dict]:
    built_in = [{"name": p["name"], "params": Params(**vars(p["params"])), "custom": False} for p in PRESETS]
    custom = [{"name": p.name, "params": p.params, "custom": True} for p in saved_settings()["profiles"]]
    return built_in + custom


class SweepRequest(BaseModel):
    profiles: list[Profile] | None = Field(None, max_length=50)
    agg_mode: Literal["mean", "max", "p75"] = "mean"
    view: Params | None = None  # only its hide_ settings are used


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
    default = saved_settings()["default"]
    return {
        "carto_key": None if key in PLACEHOLDER_KEYS else key,
        "categories": CATEGORIES,
        "presets": all_profiles(),
        "default": default,
        "names": state["names"],  # same order as /api/grid
    }


# PUT and DELETE always trigger a browser preflight, so other websites cannot call these.
@app.put("/api/settings/default")
def save_default(params: Params):
    settings_store.set_default(params.model_dump())
    return {"default": params}


@app.delete("/api/settings/default")
def clear_default():
    settings_store.set_default(None)
    return {"default": None}


@app.put("/api/profiles")
def save_profile(profile: Profile):
    name = profile.name.strip()
    if not name:
        raise HTTPException(422, "Give the profile a name")
    if name.lower() in {p["name"].lower() for p in PRESETS}:
        raise HTTPException(409, "That name belongs to a built-in profile")
    settings_store.put_profile(name, profile.params.model_dump())
    return {"presets": all_profiles()}


@app.delete("/api/profiles")
def remove_profile(name: str):
    settings_store.delete_profile(name)
    return {"presets": all_profiles()}


@app.get("/api/grid")
def grid():
    return FileResponse(LAND_GRID_GEOJSON, media_type="application/geo+json")


@app.get("/api/cells/{cell}")
def cell_detail(cell: str):
    data = state["data"]
    if cell not in data.cell_ids:
        raise HTTPException(404, "No such cell on this map")
    return {"distances": data.cell_distances(data.cell_ids.index(cell))}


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
    params = req.to_engine()
    scores = score_intersections(params, data)[0]
    inside = np.flatnonzero(
        ~data.hidden_cells(params)[data.cell]
        & (data.lat >= req.south) & (data.lat <= req.north)
        & (data.lon >= req.west) & (data.lon <= req.east)
    )
    shown = inside[:MAX_DOTS]
    return {
        "total": int(len(inside)),
        "points": [
            [
                round(float(data.lat[i]), 6),
                round(float(data.lon[i]), 6),
                round(100 - float(scores[i]), 1),
                int(data.ramps[i]),
                round(float(data.stepfree_m[i])),
                round(float(data.subway_m[i])),
                int(data.midblock[i]),
            ]
            for i in shown
        ],
    }


@app.post("/api/sweep")
def sweep(req: SweepRequest):
    chosen = [{"name": p.name, "params": p.params} for p in req.profiles] if req.profiles else all_profiles()
    profiles = [{"name": p["name"], "params": p["params"].to_engine()} for p in chosen]
    started = time.perf_counter()
    view = {k: v for k, v in req.view.model_dump().items() if k.startswith("hide_")} if req.view else None
    report = run_sensitivity_loop(profiles, state["data"], agg_mode=req.agg_mode, view=view)
    report["compute_ms"] = round((time.perf_counter() - started) * 1000, 2)
    return report
