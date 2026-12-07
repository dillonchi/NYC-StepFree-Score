"""Export the default-weight H3 grid for the Folium notebooks.

The live app scores in memory (scoring_engine.py); this writes the same numbers to
GeoJSON under the column names the notebooks already read.
"""
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.pipeline.scoring_engine import (  # noqa: E402
    CATEGORIES,
    LAND_GRID_GEOJSON,
    ROOT,
    ScoreParams,
    default_data,
    score_intersections_and_aggregate,
)

OUTPUT = ROOT / "data/processed/nyc_wheelchair_inaccessibility_res9.geojson"


def aggregate_intersections_to_h3() -> gpd.GeoDataFrame:
    data = default_data()
    result = score_intersections_and_aggregate(ScoreParams(), data)
    grid = gpd.read_file(LAND_GRID_GEOJSON)  # same row order as data.cell_ids

    grid["intersection_count"] = result["count"]
    grid["ramp_count"] = np.bincount(data.cell, weights=data.ramps, minlength=len(grid)).astype(int)
    grid["avg_ramps_per_intersection"] = result["avg_ramps"].round(1)
    grid["base_ramp_barrier"] = result["ramp_pts"].round(1)
    grid["bus_gap_penalty"] = result["transit_pts"].round(1)
    grid["subway_desert_penalty"] = result["subway_pts"].round(1)
    grid["inaccessibility_score"] = result["score"].round(1)
    grid["max_intersection_score"] = result["max_score"].round(1)
    grid["access_category"] = [CATEGORIES[c] for c in result["category"]]
    # Notebooks colour by score, so leave empty cells out of their export.
    return grid[grid["intersection_count"] > 0].reset_index(drop=True)


if __name__ == "__main__":
    out = aggregate_intersections_to_h3()
    out.to_file(OUTPUT, driver="GeoJSON")
    print(f"--> Saved {len(out):,} H3 res-9 cells to {OUTPUT}")
