import os
import json
import geopandas as gpd
import folium
import branca.colormap as cm
from dotenv import load_dotenv

load_dotenv()


def generate_diagnostic_h3_map():
    grid_path = "data/processed/nyc_wheelchair_inaccessibility_res9.geojson"
    if not os.path.exists(grid_path):
        raise FileNotFoundError(
            f"Missing {grid_path}. Run python3 src/pipeline/etl_workflow.py first."
        )

    gdf = gpd.read_file(grid_path)
    print(f"--> Loaded {len(gdf)} H3 cells from {grid_path}")

    # Ensure diagnostic breakdown columns exist and are cleanly rounded
    if "base_ramp_barrier" in gdf.columns:
        gdf["base_ramp_barrier"] = gdf["base_ramp_barrier"].round(1)
    else:
        gdf["base_ramp_barrier"] = ((1.0 - (gdf["ramp_count"].clip(upper=12.0) / 12.0)) * 70.0).round(1)

    if "bus_gap_penalty" not in gdf.columns:
        gdf["bus_gap_penalty"] = 0.0
    if "subway_desert_penalty" not in gdf.columns:
        gdf["subway_desert_penalty"] = 0.0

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
        print("[Warning] CARTO_API_KEY missing — falling back to keyless Esri Light Gray Canvas.")
        folium.TileLayer(
            tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
            attr="Tiles &copy; Esri &mdash; Esri, DeLorme, NAVTEQ",
            name="Esri Light Gray Canvas (Keyless)",
            show=True,
        ).add_to(m)

    # Continuous YlOrRd colormap (0 = Accessible, 100 = Severe Barrier)
    colormap = cm.linear.YlOrRd_09.scale(0, 100)
    colormap.caption = "Inaccessibility Score (0 = Accessible, 100 = Severe Barrier)"
    colormap.add_to(m)

    # Single styled GeoJson layer (supports hover tooltip + click-to-inspect diagnostics)
    h3_layer = folium.GeoJson(
        gdf,
        name="H3 Step-Free Barrier Grid (Click cell to inspect)",
        style_function=lambda feature: {
            "fillColor": colormap(feature["properties"].get("inaccessibility_score", 0)),
            "color": "#4b5563",
            "weight": 0.4,
            "fillOpacity": 0.65,
        },
        highlight_function=lambda feature: {
            "weight": 2.5,
            "color": "#111827",
            "fillOpacity": 0.85,
        },
        tooltip=folium.GeoJsonTooltip(
            fields=["h3_index", "inaccessibility_score", "access_category"],
            aliases=["H3 Cell:", "Score:", "Category:"],
            localize=True,
        ),
    ).add_to(m)

    # Optional: Overlay Lesson 6.3 Transit-Desert Non-ADA Stations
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

    folium.LayerControl(collapsed=True, position="topleft").add_to(m)

    # Inject Diagnostic Side Panel HTML + CSS
    panel_html = """
    <style>
      #diag-panel {
        position: fixed;
        top: 16px;
        right: 16px;
        width: 340px;
        max-height: calc(100vh - 32px);
        overflow-y: auto;
        background: rgba(255, 255, 255, 0.96);
        backdrop-filter: blur(8px);
        border: 1px solid #d1d5db;
        border-radius: 10px;
        box-shadow: 0 10px 25px rgba(0, 0, 0, 0.15);
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        color: #111827;
        z-index: 9999;
        padding: 16px;
        display: none;
      }
      #diag-panel.open { display: block; }
      .diag-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        border-bottom: 1px solid #e5e7eb;
        padding-bottom: 10px;
        margin-bottom: 12px;
      }
      .diag-title { font-size: 14px; font-weight: 700; margin: 0; }
      .diag-close {
        background: none; border: none; font-size: 18px; cursor: pointer;
        color: #6b7280; line-height: 1; padding: 2px 6px;
      }
      .diag-close:hover { color: #111827; }
      .diag-score-row {
        display: flex;
        justify-content: space-between;
        align-items: baseline;
        margin-bottom: 12px;
      }
      .diag-big-score { font-size: 32px; font-weight: 800; }
      .diag-badge {
        font-size: 11px; font-weight: 700; padding: 3px 8px;
        border-radius: 999px; text-transform: uppercase; letter-spacing: 0.03em;
      }
      .diag-section {
        background: #f9fafb;
        border: 1px solid #e5e7eb;
        border-radius: 8px;
        padding: 10px;
        margin-bottom: 10px;
      }
      .diag-row {
        display: flex; justify-content: space-between; font-size: 12px; margin-bottom: 4px;
      }
      .diag-sub { font-size: 11px; color: #6b7280; margin-top: 3px; }
      .diag-bar-bg {
        width: 100%; height: 6px; background: #e5e7eb; border-radius: 999px; overflow: hidden;
      }
      .diag-bar-fill { height: 100%; border-radius: 999px; }
      .diag-formula {
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: 11px;
        background: #f3f4f6;
        padding: 8px;
        border-radius: 6px;
        color: #374151;
      }
      #diag-hint {
        position: fixed;
        bottom: 16px;
        left: 16px;
        background: rgba(17, 24, 39, 0.85);
        color: #f9fafb;
        padding: 8px 12px;
        border-radius: 8px;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        font-size: 12px;
        z-index: 9998;
      }
    </style>

    <div id="diag-hint">Click any hexagon to inspect its score breakdown</div>

    <div id="diag-panel">
      <div class="diag-header">
        <div>
          <p class="diag-title">Cell Score Diagnostics</p>
          <div id="diag-h3-id" style="font-size:11px; color:#6b7280; font-family:monospace;"></div>
        </div>
        <button class="diag-close" onclick="document.getElementById('diag-panel').classList.remove('open')">&times;</button>
      </div>
      <div id="diag-body"></div>
    </div>
    """
    m.get_root().html.add_child(folium.Element(panel_html))

    # Bind Leaflet click events directly to the H3 GeoJson layer
    layer_var = h3_layer.get_name()
    panel_js = f"""
    window.addEventListener("load", function() {{
      var selectedLayer = null;
      var geoLayer = {layer_var};

      function badgeStyle(cat) {{
        if (cat === "Severe Barrier") return "background:#fee2e2;color:#991b1b;";
        if (cat === "High Barrier") return "background:#ffedd5;color:#9a3412;";
        if (cat === "Moderate Barrier") return "background:#fef9c3;color:#854d0e;";
        return "background:#dcfce7;color:#166534;";
      }}

      geoLayer.eachLayer(function(layer) {{
        layer.on("click", function(e) {{
          if (selectedLayer) {{
            geoLayer.resetStyle(selectedLayer);
          }}
          selectedLayer = e.target;
          selectedLayer.setStyle({{ weight: 3, color: "#111827", fillOpacity: 0.88 }});
          if (selectedLayer.bringToFront) selectedLayer.bringToFront();

          var p = e.target.feature.properties;
          var score = Number(p.inaccessibility_score || 0).toFixed(1);
          var ramps = Number(p.ramp_count || 0);
          var rampPts = Number(p.base_ramp_barrier || 0).toFixed(1);
          var busPts = Number(p.bus_gap_penalty || 0).toFixed(1);
          var subPts = Number(p.subway_desert_penalty || 0).toFixed(1);
          var cat = p.access_category || "Unknown";

          var rampPct = Math.min(100, (Number(rampPts) / 70) * 100);
          var busPct = Math.min(100, (Number(busPts) / 20) * 100);
          var subPct = Math.min(100, (Number(subPts) / 10) * 100);

          document.getElementById("diag-h3-id").textContent = "H3: " + p.h3_index;
          document.getElementById("diag-body").innerHTML = `
            <div class="diag-score-row">
              <div class="diag-big-score">${{score}} <span style="font-size:13px;font-weight:500;color:#6b7280;">/ 100</span></div>
              <span class="diag-badge" style="${{badgeStyle(cat)}}">${{cat}}</span>
            </div>

            <div class="diag-section">
              <div class="diag-row">
                <strong>1. Curb Ramp Scarcity</strong>
                <span>+${{rampPts}} / 70 pts</span>
              </div>
              <div class="diag-bar-bg">
                <div class="diag-bar-fill" style="width:${{rampPct}}%;background:#ea580c;"></div>
              </div>
              <div class="diag-sub">
                <strong>${{ramps}}</strong> pedestrian ramps detected (target cap: 12 ramps = 0 pts).
              </div>
            </div>

            <div class="diag-section">
              <div class="diag-row">
                <strong>2. 175m Bus Roll-Shed Gap</strong>
                <span>+${{busPts}} / 20 pts</span>
              </div>
              <div class="diag-bar-bg">
                <div class="diag-bar-fill" style="width:${{busPct}}%;background:#dc2626;"></div>
              </div>
              <div class="diag-sub">
                ${{Number(busPts) > 0
                  ? "Outside 175m MTA bus stop catchment (+20 penalty)."
                  : "Covered within 175m of an MTA bus stop (0 penalty)."}}
              </div>
            </div>

            <div class="diag-section">
              <div class="diag-row">
                <strong>3. Non-ADA Subway Desert</strong>
                <span>+${{subPts}} / 10 pts</span>
              </div>
              <div class="diag-bar-bg">
                <div class="diag-bar-fill" style="width:${{subPct}}%;background:#7c3aed;"></div>
              </div>
              <div class="diag-sub">
                ${{Number(subPts) > 0
                  ? "Contains a non-ADA subway station lacking 175m bus fallback (+10 penalty)."
                  : "No stranded non-ADA subway station inside this cell (0 penalty)."}}
              </div>
            </div>

            <div class="diag-formula">
              Total = ${{rampPts}} (ramps) + ${{busPts}} (bus) + ${{subPts}} (subway) = <strong>${{score}}</strong>
            </div>
          `;

          document.getElementById("diag-panel").classList.add("open");
        }});
      }});
    }});
    """
    m.get_root().script.add_child(folium.Element(panel_js))

    output_html = "notebooks/diagnostic_inaccessibility_map.html"
    m.save(output_html)
    print(f"--> Diagnostic map saved to {output_html}")


if __name__ == "__main__":
    generate_diagnostic_h3_map()
