import os
import geopandas as gpd
import pandas as pd
import h3
from shapely.geometry import Polygon

def point_to_h3(lat: float, lng: float, resolution: int = 9) -> str:
    """Convert latitude and longitude to an H3 index string (supports h3 v3 & v4)."""
    if hasattr(h3, 'latlng_to_cell'):
        return h3.latlng_to_cell(lat, lng, resolution)
    elif hasattr(h3, 'geo_to_h3'):
        return h3.geo_to_h3(lat, lng, resolution)
    else:
        return h3.latlng_to_h3(lat, lng, resolution)

def h3_to_polygon(h3_index: str) -> Polygon:
    """Convert an H3 hex address string into a Shapely Polygon (supports h3 v3 & v4)."""
    if hasattr(h3, 'cell_to_boundary'):
        boundary = h3.cell_to_boundary(h3_index)
    elif hasattr(h3, 'h3_to_geo_boundary'):
        boundary = h3.h3_to_geo_boundary(h3_index, geo_json=True)
    else:
        boundary = h3.cell_to_boundary(h3_index, geo_json=True)
    
    # Ensure coordinates are (longitude, latitude) tuples for Shapely Polygon
    boundary_lon_lat = [(coord[1], coord[0]) for coord in boundary]
    return Polygon(boundary_lon_lat)

def aggregate_point_layer_to_h3(
    gdf: gpd.GeoDataFrame, 
    resolution: int = 9, 
    count_col_name: str = "feature_count"
) -> gpd.GeoDataFrame:
    """
    Assign point geometries to H3 cells and compute summary counts per cell.
    """
    # Ensure dataset is in Geographic WGS84 coordinates (EPSG:4326)
    gdf_wgs = gdf.to_crs("EPSG:4326").copy()
    
    # Filter out any non-Point or empty geometries
    gdf_wgs = gdf_wgs[gdf_wgs.geometry.notnull() & ~gdf_wgs.geometry.is_empty].copy()
    
    # Map points to H3 cell indices
    gdf_wgs["h3_index"] = gdf_wgs.apply(
        lambda row: point_to_h3(row.geometry.y, row.geometry.x, resolution), 
        axis=1
    )
    
    # Group by H3 Index
    summary = gdf_wgs.groupby("h3_index").size().reset_index(name=count_col_name)
    
    # Convert H3 strings to spatial polygons
    summary["geometry"] = summary["h3_index"].apply(h3_to_polygon)
    
    # Return spatial GeoDataFrame
    return gpd.GeoDataFrame(summary, crs="EPSG:4326")

if __name__ == "__main__":
    processed_ramps_path = "data/processed/pedestrian_ramps_wgs84.geojson"
    
    if os.path.exists(processed_ramps_path):
        print("--> Loading processed pedestrian ramps...")
        ramps_gdf = gpd.read_file(processed_ramps_path)
        
        print("--> Binning points into H3 Resolution 9 (~2-3 NYC blocks)...")
        h3_res9_gdf = aggregate_point_layer_to_h3(ramps_gdf, resolution=9, count_col_name="ramp_count")
        
        output_path = "data/processed/h3_res9_pedestrian_ramps.geojson"
        os.makedirs("data/processed", exist_ok=True)
        h3_res9_gdf.to_file(output_path, driver="GeoJSON")
        print(f"    Successfully generated {len(h3_res9_gdf)} H3 Res 9 cells.")
        print(f"    Saved indexed hex grid to {output_path}")
    else:
        print(f"[Notice] Cleaned file {processed_ramps_path} not found. Run clean_layers.py first.")
