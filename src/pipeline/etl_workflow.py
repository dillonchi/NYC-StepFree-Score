import os
import h3
import geopandas as gpd
import pandas as pd
from shapely.geometry import Polygon

WGS84_CRS = "EPSG:4326"
H3_RESOLUTION = 9


def _latlng_to_h3(lat: float, lon: float, res: int = H3_RESOLUTION) -> str:
    if hasattr(h3, "latlng_to_cell"):
        return h3.latlng_to_cell(lat, lon, res)
    return h3.geo_to_h3(lat, lon, res)


def _h3_to_polygon(cell: str) -> Polygon:
    if hasattr(h3, "cell_to_boundary"):
        coords = [(lon, lat) for lat, lon in h3.cell_to_boundary(cell)]
    else:
        coords = list(h3.h3_to_geo_boundary(cell, geo_json=True))
    return Polygon(coords)


def _categorize_score(score: float) -> str:
    if score < 25:
        return "Low Barrier"
    if score < 50:
        return "Moderate Barrier"
    if score < 75:
        return "High Barrier"
    return "Severe Barrier"


def aggregate_intersections_to_h3() -> gpd.GeoDataFrame:
    intersections_path = "data/processed/nyc_intersections_scored.gpkg"
    if not os.path.exists(intersections_path):
        raise FileNotFoundError(
            f"Missing {intersections_path}. Run python3 src/pipeline/precompute_intersections.py first."
        )

    intersections = gpd.read_file(intersections_path)
    print(f"--> Loaded {len(intersections)} precomputed intersections.")

    intersections["h3_index"] = [
        _latlng_to_h3(lat, lon, H3_RESOLUTION)
        for lat, lon in zip(intersections["lat"], intersections["lon"])
    ]

    # Aggregate individual intersection scores into H3 cell averages + bottleneck max
    cell_stats = (
        intersections.groupby("h3_index")
        .agg(
            intersection_count=("intersection_id", "count"),
            ramp_count=("ramp_count", "sum"),
            avg_ramps_per_intersection=("ramp_count", "mean"),
            base_ramp_barrier=("base_ramp_barrier", "mean"),
            bus_gap_penalty=("bus_gap_penalty", "mean"),
            subway_desert_penalty=("subway_desert_penalty", "mean"),
            inaccessibility_score=("intersection_score", "mean"),
            max_intersection_score=("intersection_score", "max"),
        )
        .reset_index()
    )

    for col in [
        "avg_ramps_per_intersection",
        "base_ramp_barrier",
        "bus_gap_penalty",
        "subway_desert_penalty",
        "inaccessibility_score",
        "max_intersection_score",
    ]:
        cell_stats[col] = cell_stats[col].round(1)

    cell_stats["access_category"] = cell_stats["inaccessibility_score"].apply(_categorize_score)
    cell_stats["geometry"] = cell_stats["h3_index"].apply(_h3_to_polygon)

    return gpd.GeoDataFrame(cell_stats, geometry="geometry", crs=WGS84_CRS)


if __name__ == "__main__":
    os.makedirs("data/processed", exist_ok=True)
    grid_gdf = aggregate_intersections_to_h3()
    output_path = "data/processed/nyc_wheelchair_inaccessibility_res9.geojson"
    grid_gdf.to_file(output_path, driver="GeoJSON")
    print(f"--> Saved {len(grid_gdf)} H3 res-9 cells (averaged from intersections) to {output_path}")
    print(grid_gdf[["intersection_count", "avg_ramps_per_intersection", "inaccessibility_score", "max_intersection_score"]].describe())
