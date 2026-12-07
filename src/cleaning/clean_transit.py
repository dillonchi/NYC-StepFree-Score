import os
import json
import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

# Metric CRS for NYC (WGS 84 / UTM zone 18N - units in meters)
NYC_METRIC_CRS = "EPSG:32618"
WGS84_CRS = "EPSG:4326"
WALK_BUFFER_METERS = 175  # 175m wheelchair / limited-mobility roll-shed


def _extract_lat_lon(df: pd.DataFrame) -> pd.DataFrame:
    """Resolve latitude and longitude from standard columns, *lat*/*lon* variants, or Socrata georeference dicts."""
    df = df.copy()

    lat_candidates = ["gtfs_latitude", "latitude", "stop_lat", "station_latitude", "entrance_latitude", "lat"]
    lon_candidates = ["gtfs_longitude", "longitude", "stop_lon", "station_longitude", "entrance_longitude", "lon"]

    lat_col = next((c for c in lat_candidates if c in df.columns), None)
    lon_col = next((c for c in lon_candidates if c in df.columns), None)

    if not lat_col:
        lat_col = next((c for c in df.columns if "lat" in c.lower()), None)
    if not lon_col:
        lon_col = next((c for c in df.columns if "lon" in c.lower() or "lng" in c.lower()), None)

    if lat_col and lon_col:
        df["lat"] = pd.to_numeric(df[lat_col], errors="coerce")
        df["lon"] = pd.to_numeric(df[lon_col], errors="coerce")
        return df

    geo_col = next((c for c in ["georeference", "the_geom", "location", "point"] if c in df.columns), None)
    if geo_col:
        def _parse_geo(val):
            if isinstance(val, dict) and "coordinates" in val and len(val["coordinates"]) >= 2:
                return val["coordinates"][1], val["coordinates"][0]
            if isinstance(val, dict) and "latitude" in val and "longitude" in val:
                return val["latitude"], val["longitude"]
            return None, None

        coords = df[geo_col].apply(_parse_geo)
        df["lat"] = pd.to_numeric([c[0] for c in coords], errors="coerce")
        df["lon"] = pd.to_numeric([c[1] for c in coords], errors="coerce")
        return df

    raise ValueError(
        f"Dataset has no spatial coordinate columns (found: {list(df.columns)}). "
        "Ensure data/raw/mta_subway_stations.json exists."
    )


def _coerce_points_gdf(df: pd.DataFrame) -> gpd.GeoDataFrame:
    """Convert a DataFrame with resolvable coordinates into an EPSG:4326 GeoDataFrame."""
    if df.empty:
        return gpd.GeoDataFrame(df, geometry=[], crs=WGS84_CRS)

    df = _extract_lat_lon(df)
    valid_df = df.dropna(subset=["lat", "lon"]).copy()

    for col in valid_df.columns:
        if valid_df[col].apply(lambda x: isinstance(x, (dict, list))).any():
            valid_df[col] = valid_df[col].apply(lambda x: json.dumps(x) if isinstance(x, (dict, list)) else x)

    geometry = [Point(lon, lat) for lon, lat in zip(valid_df["lon"], valid_df["lat"])]
    return gpd.GeoDataFrame(valid_df, geometry=geometry, crs=WGS84_CRS)


def build_mta_subway_accessibility_layer() -> gpd.GeoDataFrame:
    """Clean MTA subway stations dataset (with ADA status & coordinates) into spatial points."""
    file_path = "data/raw/mta_subway_stations.json"
    if not os.path.exists(file_path):
        raise FileNotFoundError(
            f"Missing {file_path}. Run: curl -sL 'https://data.ny.gov/resource/39hk-dx4f.json?$limit=5000' -o {file_path}"
        )

    with open(file_path, "r") as f:
        raw = json.load(f)

    if isinstance(raw, dict) and "features" in raw:
        return gpd.GeoDataFrame.from_features(raw["features"], crs=WGS84_CRS)

    data = raw.get("data", raw) if isinstance(raw, dict) else raw
    return _coerce_points_gdf(pd.DataFrame(data))


def build_mta_bus_catchment_layer(buffer_meters: int = WALK_BUFFER_METERS) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Ingest MTA bus stops and generate walking/rolling catchment buffers."""
    json_path = "data/raw/mta_bus_stops.json"
    csv_path = "data/raw/stops.txt"

    if os.path.exists(json_path):
        with open(json_path, "r") as f:
            raw = json.load(f)
        if isinstance(raw, dict) and "features" in raw:
            bus_points_gdf = gpd.GeoDataFrame.from_features(raw["features"], crs=WGS84_CRS)
        else:
            data = raw.get("data", raw) if isinstance(raw, dict) else raw
            bus_points_gdf = _coerce_points_gdf(pd.DataFrame(data))
    elif os.path.exists(csv_path):
        bus_points_gdf = _coerce_points_gdf(pd.read_csv(csv_path))
    else:
        raise FileNotFoundError("Missing data/raw/stops.txt or data/raw/mta_bus_stops.json")

    if "stop_id" in bus_points_gdf.columns:
        bus_points_gdf = bus_points_gdf.drop_duplicates(subset=["stop_id"]).copy()

    # Project to UTM 18N (meters), apply exact metric buffer, dissolve overlaps, and return to WGS84
    bus_metric = bus_points_gdf.to_crs(NYC_METRIC_CRS)
    bus_metric["geometry"] = bus_metric.geometry.buffer(buffer_meters)

    catchment_metric = bus_metric[["geometry"]].dissolve().reset_index(drop=True)
    catchment_gdf = catchment_metric.to_crs(WGS84_CRS)

    return bus_points_gdf, catchment_gdf


def identify_transit_desert_stations(
    subway_gdf: gpd.GeoDataFrame,
    bus_catchment_gdf: gpd.GeoDataFrame,
    include_partial_ada: bool = True,
) -> gpd.GeoDataFrame:
    """Identify non-accessible subway stations falling outside the bus catchment."""
    ada_col = next(
        (c for c in subway_gdf.columns if c.lower() in ["ada", "ada_accessible", "is_ada"] or "ada" in c.lower()),
        None,
    )
    if not ada_col:
        raise ValueError(f"No ADA column found in {list(subway_gdf.columns)}")

    print(f"[Info] ADA column '{ada_col}' breakdown: {subway_gdf[ada_col].value_counts(dropna=False).to_dict()}")

    # MTA coding: '0' = Not ADA, '1' = Fully ADA, '2' = Partially ADA (one direction only)
    target_codes = ["0", "0.0", "false", "n", "no"]
    if include_partial_ada:
        target_codes.extend(["2", "2.0"])

    non_ada = subway_gdf[subway_gdf[ada_col].astype(str).str.strip().str.lower().isin(target_codes)].copy()
    print(f"[Info] Filtered to {len(non_ada)} non-fully-ADA stations (out of {len(subway_gdf)} total).")

    joined = gpd.sjoin(non_ada, bus_catchment_gdf, how="left", predicate="intersects")
    desert_stations = joined[joined["index_right"].isna()].drop(columns=["index_right"])

    return desert_stations


if __name__ == "__main__":
    os.makedirs("data/processed", exist_ok=True)

    # Remove stale 400m output if present
    stale_400m = "data/processed/mta_bus_catchment_400m.geojson"
    if os.path.exists(stale_400m):
        os.remove(stale_400m)

    # 1. Process Subway Accessibility
    subway_gdf = build_mta_subway_accessibility_layer()
    subway_gdf.to_file("data/processed/mta_subway_accessibility.geojson", driver="GeoJSON")
    print(f"Saved {len(subway_gdf)} subway stations to data/processed/mta_subway_accessibility.geojson")

    # 2. Process Bus Stops & 175m Catchment Buffers
    bus_stops_gdf, bus_catchment_gdf = build_mta_bus_catchment_layer(WALK_BUFFER_METERS)
    bus_stops_gdf.to_file("data/processed/mta_bus_stops.geojson", driver="GeoJSON")
    catchment_out = f"data/processed/mta_bus_catchment_{WALK_BUFFER_METERS}m.geojson"
    bus_catchment_gdf.to_file(catchment_out, driver="GeoJSON")
    print(f"Saved {len(bus_stops_gdf)} bus stops and {WALK_BUFFER_METERS}m catchment polygons to {catchment_out}")

    # 3. Isolate Transit-Desert Non-ADA Subway Stations
    desert_gdf = identify_transit_desert_stations(subway_gdf, bus_catchment_gdf, include_partial_ada=True)
    desert_gdf.to_file("data/processed/transit_desert_stations.geojson", driver="GeoJSON")
    print(f"Identified {len(desert_gdf)} non-ADA subway stations lacking {WALK_BUFFER_METERS}m bus coverage.")
