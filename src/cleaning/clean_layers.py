import os
import json
import pandas as pd
import geopandas as gpd
from shapely.geometry import Point
from shapely.validation import make_valid

def load_raw_json(dataset_key: str) -> pd.DataFrame:
    """Load raw JSON dataset from data/raw/."""
    file_path = os.path.join("data", "raw", f"{dataset_key}.json")
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Raw file not found: {file_path}. Run fetch_data.py first.")
    
    with open(file_path, "r") as f:
        data = json.load(f)
    return pd.DataFrame(data)

def clean_pedestrian_ramps() -> gpd.GeoDataFrame:
    """Clean pedestrian ramp data and build a GeoDataFrame."""
    df = load_raw_json("pedestrian_ramps")
    
    # Ensure numeric coordinates exist
    if "latitude" in df.columns and "longitude" in df.columns:
        df["latitude"] = pd.to_numeric(df["latitude"], errors="coerce")
        df["longitude"] = pd.to_numeric(df["longitude"], errors="coerce")
        df = df.dropna(subset=["latitude", "longitude"]).copy()
        
        # Build Shapely Points in WGS 84 (EPSG:4326)
        geometry = [Point(lon, lat) for lon, lat in zip(df["longitude"], df["latitude"])]
        gdf = gpd.GeoDataFrame(df, geometry=geometry, crs="EPSG:4326")
    else:
        # Fallback empty GeoDataFrame if schema varies
        gdf = gpd.GeoDataFrame(df, geometry=[], crs="EPSG:4326")
    
    # Validate and repair invalid geometries
    gdf["geometry"] = gdf["geometry"].apply(make_valid)
    return gdf

def calculate_slope_percent(elevation_change_ft: float, run_distance_ft: float) -> float:
    """Calculate slope percentage: (rise / run) * 100."""
    if run_distance_ft <= 0:
        return 0.0
    slope = (abs(elevation_change_ft) / run_distance_ft) * 100.0
    return round(slope, 2)

def classify_ada_ramp_slope(slope_percent: float) -> str:
    """Classify slope percentage based on ADA physical guidelines."""
    if slope_percent <= 5.0:
        return "ADA Compliant / Gentle"
    elif 5.0 < slope_percent <= 8.33:
        return "Moderate Incline (ADA Max Ramp)"
    else:
        return "ADA Non-Compliant (Steep Barrier)"

if __name__ == "__main__":
    print("--> Processing Pedestrian Ramps Layer...")
    ramps_wgs84 = clean_pedestrian_ramps()
    print(f"    Loaded {len(ramps_wgs84)} valid spatial points in {ramps_wgs84.crs}")
    
    # Reproject to NYC State Plane (EPSG:2263)
    ramps_state_plane = ramps_wgs84.to_crs("EPSG:2263")
    print(f"    Reprojected to {ramps_state_plane.crs} for distance analysis")
    
    # Save clean processed outputs
    os.makedirs("data/processed", exist_ok=True)
    ramps_wgs84.to_file("data/processed/pedestrian_ramps_wgs84.geojson", driver="GeoJSON")
    print("    Saved clean GeoJSON to data/processed/pedestrian_ramps_wgs84.geojson")
