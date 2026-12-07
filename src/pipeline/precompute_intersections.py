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

from src.pipeline.build_transit_layers import LAYERS, feed_paths, stops_of  # noqa: E402
from src.pipeline.scoring_engine import MODES, SERVICE_TIERS  # noqa: E402
from src.pipeline.service_frequency import departures_per_hour  # noqa: E402

RAMPS_CSV = ROOT / "data/raw/pedestrian_ramps.csv"
LAND_AREAS_GEOJSON = ROOT / "data/raw/nta_2020.geojson"
STREETS_CSV = ROOT / "data/raw/street_centerline.csv"
BOROUGHS_GEOJSON = ROOT / "data/raw/nyc_boroughs.geojson"
BUS_STOPS_GEOJSON = ROOT / "data/processed/mta_bus_stops.geojson"
SUBWAY_GEOJSON = ROOT / "data/processed/mta_subway_accessibility.geojson"
FEATURES_PARQUET = ROOT / "data/processed/nyc_intersections_features.parquet"
LAND_GRID_GEOJSON = ROOT / "data/processed/nyc_h3_land_grid.geojson"

WGS84_CRS = "EPSG:4326"
NYC_METRIC_CRS = "EPSG:32618"
CLUSTER_EPS_METERS = 28.0
H3_RESOLUTION = 9
# 90% of street crossings have a ramp within 14 m, so none within 40 m means no record.
UNRECORDED_METERS = 40.0
# Neighborhood types that are not ordinary neighborhoods. The rest have a blank land type.
LAND_TYPES = {5: "jail", 6: "special", 7: "cemetery", 8: "airport", 9: "park"}
NOT_PUBLIC = {"jail", "airport"}  # their crossings are left out of the score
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


def _metric_xy(lon, lat) -> np.ndarray:
    points = gpd.GeoSeries(gpd.points_from_xy(lon, lat), crs=WGS84_CRS).to_crs(NYC_METRIC_CRS)
    return np.column_stack([points.x, points.y])


def street_crossings(streets: pd.DataFrame) -> pd.DataFrame:
    """Points where three or more street ends of at least two streets meet at the same level."""
    ends = []
    for geometry, name, borough, from_level, to_level in streets[
        ["thegeom", "fullstreetname", "boroughcode", "fromlevelcode", "tolevelcode"]
    ].itertuples(index=False):
        points = [point.strip(" ()") for point in geometry[geometry.index("("):].split(",")]
        for point, level in ((points[0], from_level), (points[-1], to_level)):
            lon, lat = point.split()
            ends.append((round(float(lon), 6), round(float(lat), 6), level, name, borough))
    frame = pd.DataFrame(ends, columns=["lon", "lat", "level", "name", "borough"])
    nodes = (
        frame.groupby(["lon", "lat", "level"])
        .agg(ends=("name", "size"), streets=("name", "nunique"), borough=("borough", "first"))
        .reset_index()
    )
    return nodes[(nodes["ends"] >= 3) & (nodes["streets"] >= 2)].reset_index(drop=True)


def unrecorded_intersections(nodes: pd.DataFrame, ramp_xy: np.ndarray) -> pd.DataFrame:
    """Street crossings with no curb ramp record nearby, as intersections with zero ramps."""
    columns = ["x", "y", "ramp_count", "corner_count", "borough"]
    if nodes.empty:
        return pd.DataFrame(columns=columns)
    xy = _metric_xy(nodes["lon"], nodes["lat"])
    frame = pd.DataFrame({
        "label": DBSCAN(eps=CLUSTER_EPS_METERS, min_samples=1).fit(xy).labels_,
        "x": xy[:, 0],
        "y": xy[:, 1],
        "gap": cKDTree(ramp_xy).query(xy)[0],
        "borough": nodes["borough"].map(BOROUGH_NAMES).to_numpy(),
    })
    crossings = frame.groupby("label").agg(
        x=("x", "mean"), y=("y", "mean"), gap=("gap", "min"), borough=("borough", "first")
    )
    missing = crossings[crossings["gap"] > UNRECORDED_METERS]
    return missing.assign(ramp_count=0, corner_count=0)[columns].reset_index(drop=True)


def transit_stops() -> dict[str, list[tuple[float, float, float]]]:
    """Step-free stops per mode as (lon, lat, weekday departures per hour)."""
    stops: dict[str, list] = {mode: [] for mode in MODES}

    rates = departures_per_hour(feed_paths("bus"))
    seen = {}
    for station, lon, lat in stops_of("bus", accessible_only=False):  # feeds publish no bus ADA flag
        seen[station] = (lon, lat, rates.get(station, 0.0))
    stops["bus"] = list(seen.values())

    rates = departures_per_hour(feed_paths("subway"))
    subway = gpd.read_file(SUBWAY_GEOJSON)
    full = subway[subway["ada"].astype(str).str.strip() == "1"]
    stops["subway"] = [
        (point.x, point.y, rates.get(station, 0.0))
        for station, point in zip(full["gtfs_stop_id"], full.geometry)
    ]

    for mode, layers in [("rail", ["lirr", "metro_north"]), ("ferry", ["nyc_ferry", "si_ferry"])]:
        for layer in layers:
            paths = feed_paths(layer)
            if not paths:
                continue
            rates = departures_per_hour(paths, route_type=LAYERS[layer].get("route_type"))
            stops[mode] += [(lon, lat, rates.get(station, 0.0)) for station, lon, lat in stops_of(layer)]
    return stops


def add_service_distances(out: pd.DataFrame, xy: np.ndarray, stops: dict) -> None:
    """For each mode and frequency tier, meters to the nearest stop served at least that often."""
    for mode in MODES:
        table = np.array(stops[mode], dtype=float).reshape(-1, 3)
        for tier, (minimum, _) in enumerate(SERVICE_TIERS):
            served = table[(table[:, 2] > 0) & (table[:, 2] >= minimum)]
            out[f"{mode}_t{tier}_m"] = (
                cKDTree(_metric_xy(served[:, 0], served[:, 1])).query(xy)[0] if len(served) else np.inf
            )


def _nearest_meters(xy: np.ndarray, points: gpd.GeoDataFrame) -> np.ndarray:
    if points.empty:
        raise ValueError("Transit layer is empty; re-run src/cleaning/clean_transit.py")
    metric = points.to_crs(NYC_METRIC_CRS)
    tree = cKDTree(np.column_stack([metric.geometry.x, metric.geometry.y]))
    return tree.query(xy)[0]


def add_features(intersections: pd.DataFrame, unrecorded: pd.DataFrame) -> pd.DataFrame:
    # Measured between ramp clusters only, so adding unrecorded crossings leaves
    # the mid-block rule unchanged.
    ramp_xy = intersections[["x", "y"]].to_numpy()
    intersections = intersections.assign(nearest_intersection_m=cKDTree(ramp_xy).query(ramp_xy, k=2)[0][:, 1])
    intersections = pd.concat([intersections, unrecorded], ignore_index=True)
    intersections["intersection_id"] = np.arange(len(intersections))
    intersections["nearest_intersection_m"] = intersections["nearest_intersection_m"].fillna(np.inf)
    intersections = intersections.astype({"ramp_count": int, "corner_count": int, "x": float, "y": float})
    xy = intersections[["x", "y"]].to_numpy()
    bus = gpd.read_file(BUS_STOPS_GEOJSON)
    subway = gpd.read_file(SUBWAY_GEOJSON)
    ada = subway["ada"].astype(str).str.strip()  # MTA: 0 = no, 1 = full, 2 = partial

    out = intersections.copy()
    out["nearest_bus_m"] = _nearest_meters(xy, bus)
    out["nearest_non_ada_subway_m"] = _nearest_meters(xy, subway[ada != "1"])
    out["nearest_ada_subway_m"] = _nearest_meters(xy, subway[ada == "1"])

    for column, layers in [
        ("nearest_accessible_rail_m", ["lirr", "metro_north"]),
        ("nearest_ferry_m", ["nyc_ferry", "si_ferry"]),
    ]:
        points = [(lon, lat) for layer in layers for _, lon, lat in stops_of(layer)]
        lon, lat = zip(*points) if points else ((), ())
        out[column] = _nearest_meters(xy, gpd.GeoDataFrame(geometry=gpd.points_from_xy(lon, lat), crs=WGS84_CRS))

    add_service_distances(out, xy, transit_stops())

    wgs84 = gpd.GeoSeries(gpd.points_from_xy(out["x"], out["y"]), crs=NYC_METRIC_CRS).to_crs(WGS84_CRS)
    out["lat"], out["lon"] = wgs84.y.to_numpy(), wgs84.x.to_numpy()
    out["h3_index"] = [h3.latlng_to_cell(a, o, H3_RESOLUTION) for a, o in zip(out["lat"], out["lon"])]
    return out.drop(columns=["x", "y"])


def land_areas() -> gpd.GeoDataFrame:
    areas = gpd.read_file(LAND_AREAS_GEOJSON).to_crs(WGS84_CRS)
    areas["land_type"] = areas["NTAType"].astype(int).map(LAND_TYPES).fillna("")
    return areas.rename(columns={"NTAName": "place"})[["place", "land_type", "geometry"]]


def area_at(lon, lat, areas: gpd.GeoDataFrame) -> pd.DataFrame:
    """The place name and land type under each point; blank outside every area."""
    points = gpd.GeoDataFrame(geometry=gpd.points_from_xy(lon, lat), crs=WGS84_CRS)
    found = gpd.sjoin(points, areas, how="left", predicate="within")
    found = found[~found.index.duplicated()]
    return found[["place", "land_type"]].fillna("")


def land_shares(grid: gpd.GeoDataFrame, areas: gpd.GeoDataFrame) -> pd.DataFrame:
    """Percent of each cell's land that belongs to each land type, one share_ column each."""
    cells = grid[["geometry"]].to_crs(NYC_METRIC_CRS).reset_index(names="cell")
    pieces = gpd.overlay(cells, areas.to_crs(NYC_METRIC_CRS), how="intersection", keep_geom_type=True)
    pieces["area"] = pieces.geometry.area
    land = pieces.groupby("cell")["area"].sum()  # water is outside every neighborhood
    shares = pd.DataFrame(index=grid.index)
    for kind in LAND_TYPES.values():
        inside = pieces[pieces["land_type"] == kind].groupby("cell")["area"].sum()
        shares[f"share_{kind}"] = (inside / land * 100).reindex(grid.index).fillna(0).round().astype(int)
    return shares


def build_land_grid(intersections: pd.DataFrame, areas: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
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
    shapes = [shape(h3.cells_to_geo([c])) for c in ids]
    centres = [h3.cell_to_latlng(c) for c in ids]
    labels = area_at([lon for _, lon in centres], [lat for lat, _ in centres], areas)
    grid = gpd.GeoDataFrame(
        {
            "h3_index": ids,
            "borough": [cells[c] for c in ids],
            "place": labels["place"].to_numpy(),
            "land_type": labels["land_type"].to_numpy(),
        },
        geometry=shapes,
        crs=WGS84_CRS,
    )
    return grid.join(land_shares(grid, areas))


def main() -> None:
    ramps = load_ramps()
    print(f"--> Loaded {len(ramps):,} pedestrian ramps.")
    clustered = cluster_intersections(ramps)
    print(f"--> Clustered into {len(clustered):,} intersections.")
    metric = ramps.to_crs(NYC_METRIC_CRS)
    unrecorded = unrecorded_intersections(
        street_crossings(pd.read_csv(STREETS_CSV)),
        np.column_stack([metric.geometry.x, metric.geometry.y]),
    )
    print(f"--> Added {len(unrecorded):,} street crossings with no curb ramp record.")
    intersections = add_features(clustered, unrecorded)

    areas = land_areas()
    closed = area_at(intersections["lon"], intersections["lat"], areas)["land_type"].isin(NOT_PUBLIC).to_numpy()
    intersections = intersections[~closed].reset_index(drop=True)
    print(f"--> Left out {closed.sum():,} crossings inside airports and Rikers Island.")

    grid = build_land_grid(intersections, areas)
    empty = len(grid) - intersections["h3_index"].nunique()
    print(f"--> Land grid: {len(grid):,} H3 res-9 cells ({empty:,} not scored).")

    FEATURES_PARQUET.parent.mkdir(parents=True, exist_ok=True)
    intersections.to_parquet(FEATURES_PARQUET, index=False)
    LAND_GRID_GEOJSON.unlink(missing_ok=True)
    grid.to_file(LAND_GRID_GEOJSON, driver="GeoJSON", COORDINATE_PRECISION=6)
    print(f"--> Saved {FEATURES_PARQUET.name} and {LAND_GRID_GEOJSON.name}")


if __name__ == "__main__":
    main()
