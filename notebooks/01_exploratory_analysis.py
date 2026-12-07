# %% [markdown]
# # Lesson 7.1: NYC Step-Free Score — Exploratory Spatial Analysis
# Inspects the scored H3 resolution-9 grid (or Lesson 6.3 transit layers) and renders an interactive Folium map.

# %%
import os
import geopandas as gpd
import pandas as pd
import folium

print("--> Initializing Exploratory Notebook Workspace...")

# Load scored H3 spatial grid
grid_path = "data/processed/nyc_wheelchair_inaccessibility_res9.geojson"

if os.path.exists(grid_path):
    gdf = gpd.read_file(grid_path)
    print(f"Loaded {len(gdf)} H3 cells for analysis.")
    print("Columns available:", gdf.columns.tolist())
    print("\nSummary Statistics:")
    print(gdf[["ramp_count", "inaccessibility_score"]].describe())
else:
    print(f"[Notice] File {grid_path} not found. Execute src/pipeline/etl_workflow.py first.")
    # Fallback preview using Lesson 6.3 outputs so you can still verify Folium rendering
    fallback_path = "data/processed/transit_desert_stations.geojson"
    if os.path.exists(fallback_path):
        gdf = gpd.read_file(fallback_path)
        print(f"[Fallback] Loaded {len(gdf)} transit-desert stations from {fallback_path} for map preview.")
    else:
        gdf = gpd.GeoDataFrame()

# %%
# Render interactive Folium map (displays inline in Jupyter or exports to notebooks/preview_map.html)
if not gdf.empty:
    m = folium.Map(location=[40.7505, -73.9400], zoom_start=11, tiles="CartoDB positron")

    if "inaccessibility_score" in gdf.columns:
        gdf.explore(
            m=m,
            column="inaccessibility_score",
            cmap="YlOrRd",
            scheme="Quantiles",
            k=5,
            legend=True,
            tooltip=[c for c in ["h3_index", "ramp_count", "inaccessibility_score"] if c in gdf.columns],
        )
    else:
        gdf.explore(
            m=m,
            color="#d95f02",
            marker_kwds={"radius": 6},
            tooltip=[c for c in ["stop_name", "borough", "daytime_routes", "ada"] if c in gdf.columns],
        )

    os.makedirs("notebooks/output", exist_ok=True)
    m.save("notebooks/output/exploratory_map.html")
    print("Saved interactive map preview to notebooks/output/exploratory_map.html")
    m
