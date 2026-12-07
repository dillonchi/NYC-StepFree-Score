"""Stage 1: cluster curb ramps into intersections and cache unweighted spatial features.

Nothing here depends on weights or distance thresholds, so the scoring engine can change
them live without repeating any spatial work.

Run from the project root, after clean_transit.py:
    python src/pipeline/precompute_intersections.py
"""
import sys
from pathlib import Path

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from shapely.geometry import shape
from sklearn.cluster import DBSCAN

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.pipeline.build_transit_layers import accessible_stops  # noqa: E402

RAMPS_CSV = ROOT / "data/raw/pedestrian_ramps.csv"
BOROUGHS_GEOJSON = ROOT / "data/raw/nyc_boroughs.geojson"
BUS_STOPS_GEOJSON = ROOT / "data/processed/mta_bus_stops.geojson"
SUBWAY_GEOJSON = ROOT / "data/processed/mta_subway_accessibility.geojson"
FEATURES_PARQUET = ROOT / "data/processed/nyc_intersections_features.parquet"
LAND_GRID_GEOJSON = ROOT / "data/processed/nyc_h3_land_grid.geojson"

WGS84_CRS = "EPSG:4326"
NYC_METRIC_CRS = "EPSG:32618"
CLUSTER_EPS_METERS = 28.0
H3_RESOLUTION = 9
BOROUGH_NAMES = {1: "Manhattan", 2: "Bronx", 3: "Brooklyn", 4: "Queens", 5: "Staten Island"}


def load_ramps() -> gpd.GeoDataFrame:
    df = pd.read_csv(RAMPS_CSV, usecols=["the_geom", "cornerid", "rampid", "borough"])
    coords = df["the_geom"].str.extract(r"POINT \((\S+) (\S+)\)").astype(float)
    df["lon"], df["lat"] = coords[0], coords[1]
    df = df.dropna(subset=["lat", "lon"]).drop_duplicates(subset=["rampid"])
    return gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df["lon"], df["lat"]), crs=WGS84_CRS)


def cluster_intersections(ramps: gpd.GeoDataFrame) -> pd.DataFrame:
    """Group curb ramps within 28 m of each other (chained) into one intersection."""
    metric = ramps.to_crs(NYC_METRIC_CRS)
    xy = np.column_stack([metric.geometry.x, metric.geometry.y])
    labels = DBSCAN(eps=CLUSTER_EPS_METERS, min_samples=1).fit(xy).labels_

    frame = pd.DataFrame({
        "intersection_id": labels,
        "x": xy[:, 0],
        "y": xy[:, 1],
        "cornerid": ramps["cornerid"].to_numpy(),
        "borough": ramps["borough"].map(BOROUGH_NAMES).to_numpy(),
    })
    return (
        frame.groupby("intersection_id")
        .agg(
            x=("x", "mean"),
            y=("y", "mean"),
            ramp_count=("x", "size"),
            corner_count=("cornerid", "nunique"),
            borough=("borough", "first"),
        )
        .reset_index()
    )


def _nearest_meters(xy: np.ndarray, points: gpd.GeoDataFrame) -> np.ndarray:
    if points.empty:
        raise ValueError("Transit layer is empty; re-run src/cleaning/clean_transit.py")
    metric = points.to_crs(NYC_METRIC_CRS)
    tree = cKDTree(np.column_stack([metric.geometry.x, metric.geometry.y]))
    return tree.query(xy)[0]


def add_features(intersections: pd.DataFrame) -> pd.DataFrame:
    xy = intersections[["x", "y"]].to_numpy()
    bus = gpd.read_file(BUS_STOPS_GEOJSON)
    subway = gpd.read_file(SUBWAY_GEOJSON)
    ada = subway["ada"].astype(str).str.strip()  # MTA: 0 = no, 1 = full, 2 = partial

    out = intersections.copy()
    out["nearest_intersection_m"] = cKDTree(xy).query(xy, k=2)[0][:, 1]
    out["nearest_bus_m"] = _nearest_meters(xy, bus)
    out["nearest_non_ada_subway_m"] = _nearest_meters(xy, subway[ada != "1"])
    out["nearest_ada_subway_m"] = _nearest_meters(xy, subway[ada == "1"])

    for column, layers in [
        ("nearest_accessible_rail_m", ["lirr", "metro_north"]),
        ("nearest_ferry_m", ["nyc_ferry", "si_ferry"]),
    ]:
        points = [point for layer in layers for point in accessible_stops(layer)]
        lon, lat = zip(*points) if points else ((), ())
        out[column] = _nearest_meters(xy, gpd.GeoDataFrame(geometry=gpd.points_from_xy(lon, lat), crs=WGS84_CRS))

    wgs84 = gpd.GeoSeries(gpd.points_from_xy(out["x"], out["y"]), crs=NYC_METRIC_CRS).to_crs(WGS84_CRS)
    out["lat"], out["lon"] = wgs84.y.to_numpy(), wgs84.x.to_numpy()
    out["h3_index"] = [h3.latlng_to_cell(a, o, H3_RESOLUTION) for a, o in zip(out["lat"], out["lon"])]
    return out.drop(columns=["x", "y"])


def build_land_grid(intersections: pd.DataFrame) -> gpd.GeoDataFrame:
    """H3 cells covering all borough land, including cells with no intersections."""
    cells: dict[str, str] = {}
    boroughs = gpd.read_file(BOROUGHS_GEOJSON).to_crs(WGS84_CRS)
    for name, geometry in zip(boroughs["BoroName"], boroughs.geometry):
        for part in getattr(geometry, "geoms", [geometry]):
            for cell in h3.geo_to_cells(part, H3_RESOLUTION):
                cells[cell] = name
    # Shoreline cells whose centre falls in the water can still hold intersections.
    for cell, name in zip(intersections["h3_index"], intersections["borough"]):
        cells.setdefault(cell, name)

    ids = sorted(cells)
    return gpd.GeoDataFrame(
        {"h3_index": ids, "borough": [cells[c] for c in ids]},
        geometry=[shape(h3.cells_to_geo([c])) for c in ids],
        crs=WGS84_CRS,
    )


def main() -> None:
    ramps = load_ramps()
    print(f"--> Loaded {len(ramps):,} pedestrian ramps.")
    intersections = add_features(cluster_intersections(ramps))
    print(f"--> Clustered into {len(intersections):,} intersections.")

    grid = build_land_grid(intersections)
    empty = len(grid) - intersections["h3_index"].nunique()
    print(f"--> Land grid: {len(grid):,} H3 res-9 cells ({empty:,} with no curb data).")

    FEATURES_PARQUET.parent.mkdir(parents=True, exist_ok=True)
    intersections.to_parquet(FEATURES_PARQUET, index=False)
    LAND_GRID_GEOJSON.unlink(missing_ok=True)
    grid.to_file(LAND_GRID_GEOJSON, driver="GeoJSON", COORDINATE_PRECISION=6)
    print(f"--> Saved {FEATURES_PARQUET.name} and {LAND_GRID_GEOJSON.name}")


if __name__ == "__main__":
    main()
