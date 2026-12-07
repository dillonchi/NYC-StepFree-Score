# NYC-StepFree-Score

```
# The Inaccessible Map (`data-nyc-26-inaccessability`)

An open-source spatial ETL pipeline and composite scoring engine built for NYC Open Data Week 2027. This project maps physical and structural barriers to mobility across New York City by synthesizing municipal datasets on sidewalk infrastructure, transit accessibility, building architecture, terrain slope, and ambulatory disability demographics into a unified Uber H3 spatial hex grid.

Project by Medha and Dillon
---

## Project Intention & Scope

Navigating New York City with a physical disability, mobility aid, stroller, or luggage often reveals significant infrastructure failures: broken subway elevators, missing curb ramps, unnavigable terrain inclines, and unannounced construction blockages. While individual city agencies publish spatial datasets for specific assets, there is no unified metric that aggregates these physical barriers to evaluate overall street-level reachability.

**The Inaccessible Map** addresses this gap by:
1. **Aggregating disparate city datasets** across transit (MTA), right-of-way infrastructure (NYC DOT), building permits (DOB), basemap elevation (OTI/DCP), and demographics (US Census Bureau).
2. **Standardizing spatial layers** onto a uniform Uber H3 Hexagonal Grid (Resolutions 8, 9, and 10) to eliminate administrative boundary distortions (like zip codes or community districts).
3. **Computing a composite Wheelchair Inaccessibility Score (0–100)** to quantify micro-level transit deserts, severe terrain gradients, missing curb cuts, and non-accessible public infrastructure across all five boroughs.
4. **Providing an interactive, crowdsource-ready visual tool** for residents, urban planners, and disability advocates to identify structural neglect and demand targeted municipal intervention.

---

## Data Sources Inventory

| Layer / Source | Agency / Origin | SODA ID / Source URL | Scope & Analytical Value |
| :--- | :--- | :--- | :--- |
| **Pedestrian Ramp Locations** | NYC DOT | [`u7ws-2dus`](https://data.cityofnewyork.us/Transportation/Pedestrian-Ramp-Locations-Map-/u7ws-2dus) | Sidewalk corner curb cut inventory, conditions, and missing ramp quadrants. |
| **Accessible Pedestrian Signals (APS)** | NYC DOT | [`umfn-twbz`](https://data.cityofnewyork.us/Transportation/Accessible-Pedestrian-Signal-Locations-Map-/umfn-twbz) | Intersections with audible and vibrotactile street crossing indicators. |
| **Planimetric Elevation Points** | NYC OTI | [`szwg-xci6`](https://data.cityofnewyork.us/Transportation/NYC-Planimetric-Database-Elevation-Points/szwg-xci6) | Spot elevation data used to derive street terrain slope percentages (`rise / run * 100`). |
| **Subway Accessible Station Availability** | MTA / NYS | [`thh2-syn7`](https://data.ny.gov/Transportation/MTA-Subway-Accessible-Station-Platform-Availabilit/thh2-syn7) | Monthly elevator reliability, step-free access status, and station entry points. |
| **DOB Elevator Inspections** | NYC DOB | [`dedp-nh8d`](https://data.cityofnewyork.us/Housing-Development/Elevator-Inspections-by-date/dedp-nh8d) | Device filings and passenger elevator counts for multi-story residential buildings. |
| **Directory of Accessible Parks** | NYC DPR | [`e4ej-j6hn`](https://data.cityofnewyork.us/Recreation/Directory-of-Accessible-Parks-Facilities-and-Progr/e4ej-j6hn) | Park entries and recreational sites with adaptive accessibility features. |
| **ACS 5-Year Subject Table S1810** | US Census Bureau | [`Table S1810`](https://data.census.gov/table/ACSST5Y2022.S1810) | Census tract-level estimates of civilian noninstitutionalized residents living with ambulatory disabilities. |
| **Citywide Mobility Survey (CMS) 2022** | NYC DOT | [`7qdz-u9hr`](https://data.cityofnewyork.us/d/7qdz-u9hr), [`5mb3-padx`](https://data.cityofnewyork.us/d/5mb3-padx) | Travel behavior, mode preferences, and demographic profiles of NYC residents. |
| **Pedestrian Mobility Plan Demand** | NYC DOT | [`fwpa-qxaf`](https://data.cityofnewyork.us/d/fwpa-qxaf) | Street category framework ranking pedestrian volume and foot traffic demand. |
| **MapPLUTO** | NYC DCP | [Planning Portal](https://www.nyc.gov/site/planning/data-maps/open-data/dcp-quota-pluto.page) | Tax lot footprints used to identify multi-story (4+ floor) residential walk-up buildings. |

---

## Repository Architecture

```text
data-nyc-26-inaccessability/
├── .github/
│   └── workflows/
│       └── ci_pipeline.yml         # Automated testing & ingestion validation
├── data/
│   ├── raw/                        # Raw API snapshots (git-ignored)
│   ├── processed/                  # Cleaned GeoJSON, GeoParquet, and H3 outputs
│   └── metadata/                   # Data dictionaries & schema definitions
├── src/
│   ├── ingestion/
│   │   ├── fetch_data.py           # SODA API chunking & HTTPS fallback ingestion
│   │   ├── fetch_census.py         # US Census ACS Table S1810 API handler
│   │   └── fetch_cms.py            # NYC DOT Mobility Survey dataset parser
│   ├── cleaning/
│   │   ├── clean_layers.py         # CRS reprojector (EPSG:4326 <-> EPSG:2263) & geometry repair
│   │   └── clean_transit.py        # MTA subway and surface transit point extractor
│   ├── indexing/
│   │   └── h3_hex_engine.py        # Uber H3 spatial grid generator (Res 8 / 9 / 10)
│   └── pipeline/
│       ├── etl_workflow.py         # Master multi-criteria composite scoring engine
│       └── export_artifacts.py     # GeoParquet & web-optimized artifact builder
├── notebooks/
│   ├── 01_exploratory_analysis.ipynb
│   └── render_map.py               # Folium interactive map builder
├── pyproject.toml                  # Python package configuration
└── README.md
```