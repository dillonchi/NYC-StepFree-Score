import os
import json
import numpy as np
import geopandas as gpd
import pandas as pd
from shapely.geometry import Point
from sklearn.cluster import DBSCAN

WGS84_CRS = "EPSG:4326"
NYC_METRIC_CRS = "EPSG:32618"
INTERSECTION_CLUSTER_METERS = 28.0
TARGET_RAMPS_PER_INTERSECTION = 8.0
SUBWAY_PROXIMITY_METERS = 150.0


def _load_pedestrian_ramps_gdf() -> gpd.GeoDataFrame:
    path = "data/raw/pedestrian_ramps.json"
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"Missing {path}. Download NYC DOT pedestrian ramps first."
        )

    with open(path, "r") as f:
        df = pd.DataFrame(json.load(f))

    if "the_geom" in df.columns:
        def _parse_point(g):
            if isinstance(g, dict) and "coordinates" in g and len(g["coordinates"]) >= 2:
                return g["coordinates"][1], g["coordinates"][0]
            return None, None

        coords = df["the_geom"].apply(_parse_point)
        df["lat"] = pd.to_numeric([c[0] for c in coords], errors="coerce")
        df["lon"] = pd.to_numeric([c[1] for c in coords], errors="coerce")
    else:
        lat_col = next((c for c in df.columns if "lat" in c.lower()), None)
        lon_col = next((c for c in df.columns if "lon" in c.lower() or "lng" in c.lower()), None)
        df["lat"] = pd.to_numeric(df[lat_col], errors="coerce")
        df["lon"] = pd.to_numeric(df[lon_col], errors="coerce")

    df = df.dropna(subset=["lat", "lon"]).copy()
    geometry = [Point(lon, lat) for lon, lat in zip(df["lon"], df["lat"])]
    return gpd.GeoDataFrame(df, geometry=geometry, crs=WGS84_CRS)


def _build_intersections_from_dbscan(ramps_metric: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Cluster nearby curb ramps within 28m into individual street intersections."""
    coords = np.column_stack([ramps_metric.geometry.x, ramps_metric.geometry.y])
    clustering = DBSCAN(eps=INTERSECTION_CLUSTER_METERS, min_samples=1, metric="euclidean").fit(coords)
    ramps_metric = ramps_metric.copy()
    ramps_metric["intersection_id"] = clustering.labels_.astype(int)
    ramps_metric["x"] = coords[:, 0]
    ramps_metric["y"] = coords[:, 1]

    agg_dict = {
        "x": ("x", "mean"),
        "y": ("y", "mean"),
        "ramp_count": ("intersection_id", "size"),
    }
    if "cornerid" in ramps_metric.columns:
        agg_dict["corner_count"] = ("cornerid", "nunique")
    if "borough" in ramps_metric.columns:
        agg_dict["borough"] = ("borough", "first")

    grouped = ramps_metric.groupby("intersection_id").agg(**agg_dict).reset_index()
    if "corner_count" not in grouped.columns:
        grouped["corner_count"] = grouped["ramp_count"].clip(upper=4)

    geometry = [Point(x, y) for x, y in zip(grouped["x"], grouped["y"])]
    return gpd.GeoDataFrame(grouped.drop(columns=["x", "y"]), geometry=geometry, crs=NYC_METRIC_CRS)


def precompute_intersection_scores() -> gpd.GeoDataFrame:
    ramps_gdf = _load_pedestrian_ramps_gdf()
    print(f"--> Loaded {len(ramps_gdf)} pedestrian ramps.")

    ramps_metric = ramps_gdf.to_crs(NYC_METRIC_CRS)
    intersections = _build_intersections_from_dbscan(ramps_metric)
    print(f"--> Clustered into {len(intersections)} individual intersections.")

    # 1. Ramp completeness barrier (0 pts = 8+ ramps at intersection, 70 pts = 0 ramps)
    intersections["base_ramp_barrier"] = (
        (1.0 - (intersections["ramp_count"].clip(upper=TARGET_RAMPS_PER_INTERSECTION) / TARGET_RAMPS_PER_INTERSECTION))
        * 70.0
    )

    # 2. 175m bus roll-shed coverage penalty (+20 if intersection sits outside bus catchment)
    bus_path = "data/processed/mta_bus_catchment_175m.geojson"
    if os.path.exists(bus_path):
        bus_metric = gpd.read_file(bus_path).to_crs(NYC_METRIC_CRS)
        joined_bus = gpd.sjoin(
            intersections[["intersection_id", "geometry"]],
            bus_metric[["geometry"]],
            how="left",
            predicate="intersects",
        )
        covered_ids = set(joined_bus.dropna(subset=["index_right"])["intersection_id"])
        intersections["bus_gap_penalty"] = intersections["intersection_id"].apply(
            lambda iid: 0.0 if iid in covered_ids else 20.0
        )
    else:
        intersections["bus_gap_penalty"] = 0.0

    # 3. Non-ADA subway desert penalty (+10 if within 150m of a stranded non-ADA subway station)
    desert_path = "data/processed/transit_desert_stations.geojson"
    if os.path.exists(desert_path):
        desert_gdf = gpd.read_file(desert_path)
        if not desert_gdf.empty:
            desert_buf = desert_gdf.to_crs(NYC_METRIC_CRS).copy()
            desert_buf["geometry"] = desert_buf.geometry.buffer(SUBWAY_PROXIMITY_METERS)
            joined_sub = gpd.sjoin(
                intersections[["intersection_id", "geometry"]],
                desert_buf[["geometry"]],
                how="left",
                predicate="intersects",
            )
            desert_ids = set(joined_sub.dropna(subset=["index_right"])["intersection_id"])
            intersections["subway_desert_penalty"] = intersections["intersection_id"].apply(
                lambda iid: 10.0 if iid in desert_ids else 0.0
            )
        else:
            intersections["subway_desert_penalty"] = 0.0
    else:
        intersections["subway_desert_penalty"] = 0.0

    intersections["intersection_score"] = (
        (
            intersections["base_ramp_barrier"]
            + intersections["bus_gap_penalty"]
            + intersections["subway_desert_penalty"]
        )
        .clip(0, 100)
        .round(1)
    )

    intersections_wgs84 = intersections.to_crs(WGS84_CRS)
    intersections_wgs84["lat"] = intersections_wgs84.geometry.y
    intersections_wgs84["lon"] = intersections_wgs84.geometry.x
    return intersections_wgs84


if __name__ == "__main__":
    os.makedirs("data/processed", exist_ok=True)
    scored = precompute_intersection_scores()
    out_path = "data/processed/nyc_intersections_scored.gpkg"
    scored.to_file(out_path, driver="GPKG")
    print(f"--> Saved {len(scored)} precomputed intersections to {out_path}")
    print(scored[["ramp_count", "corner_count", "intersection_score"]].describe())
