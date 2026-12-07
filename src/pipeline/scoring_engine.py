"""Stage 2: vectorized intersection scoring, H3 aggregation and sensitivity sweeps."""
import csv
import json
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
FEATURES_PARQUET = ROOT / "data/processed/nyc_intersections_features.parquet"
LAND_GRID_GEOJSON = ROOT / "data/processed/nyc_h3_land_grid.geojson"
SWEEP_REPORT = ROOT / "data/processed/sensitivity_sweep_results.json"

CATEGORIES = ["Low Barrier", "Moderate Barrier", "High Barrier", "Severe Barrier", "Not Scored"]
CATEGORY_EDGES = [25.0, 50.0, 75.0]
SEVERE, NO_DATA = 3, 4
FEET_PER_METER = 3.28084  # distances are stored in meters and shown in feet

# A 2-ramp, 2-corner cluster with no other cluster close by is treated as a mid-block
# crossing: two ramps complete it. The distance keeps the two halves of a wide
# intersection from qualifying.
MIDBLOCK_RAMPS = 2
MIDBLOCK_ISOLATION_M = 50.0

# The transit penalty is zero within reach and rises evenly to full at this multiple of it.
FULL_PENALTY_MULTIPLE = 2.0
MODES = ("bus", "subway", "rail", "ferry")  # step-free ways to travel
# (minimum weekday departures per hour, share of full service credit). Six an hour, one
# every 10 minutes, is full service; the last tier is anything served less than hourly.
SERVICE_TIERS = ((6, 1.0), (5, 5 / 6), (4, 4 / 6), (3, 3 / 6), (2, 2 / 6), (1, 1 / 6), (0, 1 / 12))
# Land types a cell can be hidden for; each has a hide_ setting and a share_ grid column.
LAND_KINDS = ("park", "cemetery", "airport", "jail", "special")
DISTANCE_COLUMNS = {
    "bus": "nearest_bus_m",
    "ada_subway": "nearest_ada_subway_m",
    "rail": "nearest_accessible_rail_m",
    "ferry": "nearest_ferry_m",
    "non_ada_subway": "nearest_non_ada_subway_m",
}


@dataclass(frozen=True)
class ScoreParams:
    # w_bus and bus_radius_m now cover all step-free transit; the names are kept so
    # saved profiles keep loading.
    w_ramp: float = 70
    w_bus: float = 30
    w_subway: float = 0
    target_ramps: int = 8
    bus_radius_m: float = 175
    subway_radius_m: float = 150
    agg_mode: str = "mean"  # "mean" | "max" | "p75"
    m_bus: float = 100  # how much each mode counts, percent of the transit points
    m_subway: float = 100
    m_rail: float = 100
    m_ferry: float = 25
    freq_weight: float = 100  # percent; 0 ignores how often a stop is served
    # Hide a cell when the ticked land types cover at least hide_share percent of its land.
    hide_share: float = 50
    hide_park: bool = False
    hide_cemetery: bool = False
    hide_airport: bool = False
    hide_jail: bool = False
    hide_special: bool = False

    def weights(self) -> tuple[float, float, float]:
        """Weights rescaled to sum to 100 (all zero stays all zero)."""
        total = self.w_ramp + self.w_bus + self.w_subway
        scale = 100.0 / total if total > 0 else 0.0
        return self.w_ramp * scale, self.w_bus * scale, self.w_subway * scale

    def formula(self) -> str:
        wr, wb, ws = self.weights()
        reach = self.bus_radius_m * FEET_PER_METER
        return (
            f"score = {wr:.1f} × min(ramps, expected) / expected"
            f" + {wb:.1f} × best of [mode share × service × closeness]"
            f" + {ws:.1f} × [non-ADA subway farther than {self.subway_radius_m * FEET_PER_METER:.0f} ft]"
            f"\nexpected = {self.target_ramps} ramps, or {min(MIDBLOCK_RAMPS, self.target_ramps)} at a mid-block crossing"
            f"\nmode share: bus {self.m_bus:.0f}%, subway {self.m_subway:.0f}%,"
            f" rail {self.m_rail:.0f}%, ferry {self.m_ferry:.0f}%"
            f"\nservice = 1 − {self.freq_weight / 100:.2f} × (1 − min(departures per hour, 6) / 6)"
            f"\ncloseness = 1 within {reach:.0f} ft, falling to 0 at {reach * FULL_PENALTY_MULTIPLE:.0f} ft"
        )


PRESETS = [
    {"name": "Manual Wheelchair 492 ft", "params": ScoreParams(bus_radius_m=150)},
    {"name": "Roll-Shed Default 574 ft", "params": ScoreParams()},
    {"name": "Limited Mobility 820 ft", "params": ScoreParams(bus_radius_m=250)},
    {"name": "Able-Bodied 1,312 ft", "params": ScoreParams(bus_radius_m=400)},
    {"name": "Ramp-Heavy 85/15", "params": ScoreParams(w_ramp=85, w_bus=15)},
    {"name": "Transit-Heavy 40/60", "params": ScoreParams(w_ramp=40, w_bus=60)},
]


class ScoringData:
    """Intersection features as NumPy arrays, indexed against a fixed list of H3 cells."""

    def __init__(self, intersections: pd.DataFrame, cell_ids: list, boroughs: list, shares: dict | None = None):
        self.cell_ids = list(cell_ids)
        self.boroughs = list(boroughs)
        position = {cell: i for i, cell in enumerate(self.cell_ids)}
        cell = intersections["h3_index"].map(position)
        if cell.isna().any():
            raise ValueError("Land grid is out of date; rebuild with ./start.sh --rebuild")

        # Sorting by cell once makes every per-cell group a contiguous slice.
        order = np.argsort(cell.to_numpy(), kind="stable")
        frame = intersections.iloc[order]
        self.cell = cell.to_numpy()[order].astype(np.int64)
        self.ramps = frame["ramp_count"].to_numpy(float)
        # Closest of: bus stop, accessible subway, accessible rail station, ferry landing.
        self.distances = {name: frame[column].to_numpy(float) for name, column in DISTANCE_COLUMNS.items()}
        self.stepfree_m = np.minimum.reduce([self.distances[k] for k in ("bus", "ada_subway", "rail", "ferry")])
        self.subway_m = self.distances["non_ada_subway"]
        self.service = {
            mode: [frame[f"{mode}_t{tier}_m"].to_numpy(float) for tier in range(len(SERVICE_TIERS))]
            for mode in MODES
        }
        self.lat = frame["lat"].to_numpy(float)
        self.lon = frame["lon"].to_numpy(float)
        self.midblock = (
            (self.ramps == MIDBLOCK_RAMPS)
            & (frame["corner_count"].to_numpy() == 2)
            & (frame["nearest_intersection_m"].to_numpy(float) >= MIDBLOCK_ISOLATION_M)
        )

        n_cells = len(self.cell_ids)
        self.shares = {k: np.asarray((shares or {}).get(k, np.zeros(n_cells)), dtype=float) for k in LAND_KINDS}
        self.count = np.bincount(self.cell, minlength=n_cells)
        self.occupied = np.flatnonzero(self.count)
        self.sizes = self.count[self.occupied]
        self.starts = np.concatenate([[0], np.cumsum(self.sizes)[:-1]]).astype(np.int64)
        self.avg_ramps = self._per_cell_mean(self.ramps)
        self.midblock_count = self.per_cell_count(self.midblock)
        self.unrecorded_count = self.per_cell_count(self.ramps == 0)

    def hidden_cells(self, params: "ScoreParams") -> np.ndarray:
        covered = np.zeros(len(self.cell_ids))
        for kind in LAND_KINDS:
            if getattr(params, f"hide_{kind}"):
                covered += self.shares[kind]
        # At 0 percent, any cell that touches a ticked place is hidden, but no others.
        return (covered > 0) & (covered >= params.hide_share)

    def cell_distances(self, index: int) -> dict | None:
        """[closest, farthest] meters to each kind of stop across the cell's intersections."""
        inside = self.cell == index
        if not inside.any():
            return None
        columns = dict(self.distances)
        columns["frequent"] = np.minimum.reduce([self.service[mode][0] for mode in MODES])
        return {k: [float(v[inside].min()), float(v[inside].max())] for k, v in columns.items()}

    def per_cell_count(self, flags: np.ndarray) -> np.ndarray:
        return np.bincount(self.cell[flags], minlength=len(self.cell_ids))

    def _per_cell_mean(self, values: np.ndarray) -> np.ndarray:
        totals = np.bincount(self.cell, weights=values, minlength=len(self.cell_ids))
        return totals / np.maximum(self.count, 1)

    @classmethod
    def load(cls, features: Path = FEATURES_PARQUET, grid: Path = LAND_GRID_GEOJSON) -> "ScoringData":
        properties = [f["properties"] for f in json.loads(Path(grid).read_text())["features"]]
        return cls(
            pd.read_parquet(features),
            [p["h3_index"] for p in properties],
            [p["borough"] for p in properties],
            {k: [p.get(f"share_{k}", 0) for p in properties] for k in LAND_KINDS},
        )


@lru_cache(maxsize=1)
def default_data() -> ScoringData:
    return ScoringData.load()


def transit_credit(params: ScoreParams, data: ScoringData) -> np.ndarray:
    """Share (0-1) of the transit points each intersection earns from its best single option.

    A farther stop with frequent service can beat a nearer, rarely served one.
    """
    reach = params.bus_radius_m
    credit = np.zeros(len(data.cell))
    for mode in MODES:
        share = getattr(params, f"m_{mode}") / 100
        if share <= 0:
            continue
        for (_, service), distance in zip(SERVICE_TIERS, data.service[mode]):
            usable = share * (1 - params.freq_weight / 100 * (1 - service))
            # A reach of 0 leaves no fade band; the floor only avoids dividing by zero.
            fade = (distance - reach) / max(reach * (FULL_PENALTY_MULTIPLE - 1), 1e-9)
            np.maximum(credit, usable * (1 - np.clip(fade, 0.0, 1.0)), out=credit)
    return credit


def score_intersections(params: ScoreParams, data: ScoringData, credit: np.ndarray | None = None) -> tuple[np.ndarray, ...]:
    """Per-intersection barrier (total, ramp, transit, subway): points lost, higher is worse."""
    wr, wb, ws = params.weights()
    target = float(params.target_ramps)
    expected = np.where(data.midblock, min(MIDBLOCK_RAMPS, target), target)
    # Expecting 0 ramps means none can be missing.
    present = np.divide(np.minimum(data.ramps, expected), expected, out=np.ones_like(expected), where=expected > 0)
    ramp = wr * (1.0 - present)
    credit = transit_credit(params, data) if credit is None else credit
    transit = wb * (1.0 - credit)
    subway = ws * (data.subway_m <= params.subway_radius_m)
    return ramp + transit + subway, ramp, transit, subway


def score_intersections_and_aggregate(params: ScoreParams, data: ScoringData | None = None) -> dict:
    """Score every intersection, then roll up to H3 cells.

    Returns arrays aligned with data.cell_ids. Scores run 0 (worst) to 100 (best) and the
    three point arrays are the points earned, adding up to "score". For "max" they come
    from the worst intersection; "p75" is the 75th percentile of barrier, so only a
    quarter of the cell's intersections score lower.
    """
    data = data or default_data()
    credit = transit_credit(params, data)
    score, ramp, transit, subway = score_intersections(params, data, credit)
    parts = (ramp, transit, subway)
    n_cells = len(data.cell_ids)
    occ, starts, sizes = data.occupied, data.starts, data.sizes

    # Order intersections by (cell, score) so rank-based picks are simple index maths.
    ranked = np.lexsort((score, data.cell))
    worst = ranked[starts + sizes - 1]
    max_score = np.zeros(n_cells)
    max_score[occ] = score[worst]

    if params.agg_mode == "mean":
        cell_parts = [data._per_cell_mean(p) for p in parts]
    else:
        if params.agg_mode == "max":
            low, high, frac = worst, worst, 0.0
        elif params.agg_mode == "p75":
            rank = 0.75 * (sizes - 1)
            floor = np.floor(rank).astype(np.int64)
            low = ranked[starts + floor]
            high = ranked[starts + np.ceil(rank).astype(np.int64)]
            frac = rank - floor
        else:
            raise ValueError(f"Unknown agg_mode: {params.agg_mode}")
        cell_parts = []
        for part in parts:
            values = np.zeros(n_cells)
            values[occ] = part[low] + (part[high] - part[low]) * frac
            cell_parts.append(values)

    barrier = cell_parts[0] + cell_parts[1] + cell_parts[2]
    # Round before binning so the category always agrees with the displayed score.
    category = np.searchsorted(CATEGORY_EDGES, np.round(barrier, 1), side="right")
    category[data.count == 0] = NO_DATA

    # Everything above ranks by barrier; flip to "100 is best" only for what is returned.
    scored = data.count > 0
    earned = [np.where(scored, weight - lost, 0.0) for weight, lost in zip(params.weights(), cell_parts)]

    return {
        "score": np.where(scored, 100.0 - barrier, 0.0),
        "worst_score": np.where(scored, 100.0 - max_score, 0.0),
        "count": data.count,
        "avg_ramps": data.avg_ramps,
        "ramp_pts": earned[0],
        "transit_pts": earned[1],
        "subway_pts": earned[2],
        "category": category,
        "hidden": data.hidden_cells(params).astype(np.int8),
        "midblock_count": data.midblock_count,
        "short_transit_count": data.per_cell_count(credit < 0.999),
        "no_transit_count": data.per_cell_count(credit <= 0),
        "unrecorded_count": data.unrecorded_count,
        "subway_near_count": data.per_cell_count(data.subway_m <= params.subway_radius_m),
    }


def summarize(result: dict) -> dict:
    shown = result["hidden"] == 0  # hidden cells are left out of every total
    scored = (result["count"] > 0) & shown
    counts = np.bincount(result["category"][shown], minlength=len(CATEGORIES))
    return {
        "citywide_mean": round(float(result["score"][scored].mean()), 2) if scored.any() else 0.0,
        "severe_cell_count": int(counts[SEVERE]),
        "category_counts": {name: int(counts[i]) for i, name in enumerate(CATEGORIES)},
        "scored_cell_count": int(scored.sum()),
        "total_cell_count": int(len(scored)),
        "intersection_count": int(result["count"][shown].sum()),
        "hidden_cell_count": int((~shown).sum()),
    }


def run_sensitivity_loop(
    profiles: list | None = None,
    data: ScoringData | None = None,
    out_path: Path = SWEEP_REPORT,
    agg_mode: str = "mean",
    top_n: int = 10,
    view: dict | None = None,
) -> dict:
    """Score every profile and report which cells change category against the default weights."""
    data = data or default_data()
    profiles = profiles or PRESETS
    view = view or {}  # hide_ settings, applied to every profile alike
    base_params = ScoreParams(agg_mode=agg_mode, **view)
    base = score_intersections_and_aggregate(base_params, data)

    iterations = []
    for profile in profiles:
        params = replace(profile["params"], agg_mode=agg_mode, **view)
        result = score_intersections_and_aggregate(params, data)
        delta = result["score"] - base["score"]
        flipped = np.flatnonzero((result["category"] != base["category"]) & (result["hidden"] == 0))
        top = flipped[np.argsort(-np.abs(delta[flipped]), kind="stable")][:top_n]
        iterations.append({
            "name": profile["name"],
            "params": asdict(params),
            **summarize(result),
            "flipped_cell_count": int(len(flipped)),
            "top_flipped_cells": [
                {
                    "h3_index": data.cell_ids[i],
                    "borough": data.boroughs[i],
                    "from": CATEGORIES[base["category"][i]],
                    "to": CATEGORIES[result["category"][i]],
                    "score": round(float(result["score"][i]), 1),
                    "delta": round(float(delta[i]), 1),
                }
                for i in top
            ],
        })

    report = {"baseline": asdict(base_params), "iterations": iterations}
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2))

    columns = ["name", "citywide_mean", "severe_cell_count", "flipped_cell_count"]
    with open(out_path.with_suffix(".csv"), "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(iterations)
    return report


if __name__ == "__main__":
    for row in run_sensitivity_loop()["iterations"]:
        print(
            f"{row['name']:<26} mean={row['citywide_mean']:<6} "
            f"severe={row['severe_cell_count']:<5} flipped={row['flipped_cell_count']}"
        )
