import os
import geopandas as gpd
import folium
from dotenv import load_dotenv

load_dotenv()


def generate_interactive_h3_map():
    grid_path = "data/processed/nyc_wheelchair_inaccessibility_res9.geojson"
    if not os.path.exists(grid_path):
        raise FileNotFoundError(
            f"Missing {grid_path}. Run python3 src/pipeline/etl_workflow.py first."
        )

    gdf = gpd.read_file(grid_path)
    print(f"--> Loaded {len(gdf)} H3 cells from {grid_path}")

    nyc_center = [40.7357, -73.9906]
    m = folium.Map(location=nyc_center, zoom_start=13, tiles=None)

    carto_key = os.getenv("CARTO_API_KEY", "").strip().strip('"').strip("'")
    if carto_key and carto_key not in {"PASTE_KEY_HERE", "YOUR_ACTUAL_KEY", "your_carto_basemaps_key_here"}:
        print(f"--> Using CARTO API key (length={len(carto_key)})")
        folium.TileLayer(
            tiles=f"https://basemaps.cartocdn.com/rastertiles/voyager/{{z}}/{{x}}/{{y}}.png?key={carto_key}",
            attr="&copy; OpenStreetMap contributors, &copy; CARTO",
            name="CartoDB Voyager",
            show=True,
        ).add_to(m)
    else:
        print("[Warning] CARTO_API_KEY missing or placeholder — falling back to keyless Esri Light Gray Canvas.")
        folium.TileLayer(
            tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
            attr="Tiles &copy; Esri &mdash; Esri, DeLorme, NAVTEQ",
            name="Esri Light Gray Canvas (Keyless)",
            show=True,
        ).add_to(m)

    folium.Choropleth(
        geo_data=gdf.__geo_interface__,
        name="Wheelchair Inaccessibility Score",
        data=gdf,
        columns=["h3_index", "inaccessibility_score"],
        key_on="feature.properties.h3_index",
        fill_color="YlOrRd",
        fill_opacity=0.65,
        line_opacity=0.2,
        legend_name="Inaccessibility Score (0 = Accessible, 100 = Severe Barrier)",
    ).add_to(m)

    field_map = [
        ("h3_index", "H3 Cell ID:"),
        ("ramp_count", "Ramp Count:"),
        ("inaccessibility_score", "Barrier Score:"),
        ("access_category", "Category:"),
    ]
    valid_fields = [f for f, _ in field_map if f in gdf.columns]
    valid_aliases = [a for f, a in field_map if f in gdf.columns]

    tooltip = folium.GeoJsonTooltip(
        fields=valid_fields,
        aliases=valid_aliases,
        localize=True,
    )

    folium.GeoJson(
        gdf,
        name="H3 Cell Hover Tooltips",
        style_function=lambda x: {"fillColor": "#00000000", "color": "#00000000"},
        tooltip=tooltip,
    ).add_to(m)

    desert_path = "data/processed/transit_desert_stations.geojson"
    if os.path.exists(desert_path):
        desert_gdf = gpd.read_file(desert_path)
        if not desert_gdf.empty:
            station_cols = [c for c in ["stop_name", "borough", "daytime_routes", "ada"] if c in desert_gdf.columns]
            folium.GeoJson(
                desert_gdf,
                name="Transit-Desert Non-ADA Subway Stations",
                marker=folium.CircleMarker(
                    radius=6,
                    fill=True,
                    color="#1f78b4",
                    fill_color="#1f78b4",
                    fill_opacity=0.9,
                ),
                tooltip=folium.GeoJsonTooltip(fields=station_cols) if station_cols else None,
                show=False,
            ).add_to(m)

    folium.LayerControl(collapsed=False).add_to(m)

    output_html = "notebooks/interactive_inaccessibility_map.html"
    m.save(output_html)
    print(f"--> Interactive map saved to {output_html}")


if __name__ == "__main__":
    generate_interactive_h3_map()
