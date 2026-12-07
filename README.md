# NYC-StepFree-Score



An open-source spatial ETL pipeline and composite scoring engine built for NYC Open Data Week 2027. This project maps physical and structural barriers to mobility across New York City by synthesizing municipal datasets on sidewalk infrastructure, transit accessibility, building architecture, terrain slope, and ambulatory disability demographics into a unified Uber H3 spatial hex grid.

Project by Medha and Dillon
---

## 

New to the project? Start with the [lesson plans](docs/LESSON_PLANS.md). The [project brief](docs/PROJECT_BRIEF.md) covers what is built and what is planned.

## Run the live map

Double-click `start.command`, or run:

```bash
./start.sh
```

The first start downloads any missing raw files, builds the intersection features, and opens `http://127.0.0.1:8000` in Chrome. Later starts skip the build. Use `./start.sh --rebuild` after changing raw data.

Put `CARTO_API_KEY` in `.env` for the CARTO Voyager basemap (see `.env.example`). Without a key the map uses Esri Light Gray Canvas.

Each intersection gets a step-free score from 0 (worst) to 100 (best):

- **Curb ramps (70 points by default).** Ramps present against an expected count: 8, or 2 for a mid-block crossing.
- **Step-free transit (30 points).** The best single option nearby, from a bus stop, a fully accessible subway station, an accessible LIRR or Metro-North station, or a ferry landing. An option is worth its mode share (ferry 25%, the others 100%) times its service level times how close it is. Service level is weekday departures from 7 am to 7 pm in the busier direction: every 10 minutes or better counts fully, every 20 minutes counts half. Closeness is full within reach (574 ft by default) and falls evenly to zero at twice that distance.
- **Clear of non-ADA subway (0 points by default).** Optional: points for having no non-ADA or partly ADA station nearby. It is off because it also rewards areas with no subway at all.

Every weight, mode share and the frequency effect can be set to zero in the left panel. The three main weights are rescaled to total 100. Scores roll up to H3 resolution-9 cells. The app shows distances in feet and miles; the code and data files use meters.

Read the scores with these limits in mind:

- Intersections come from curb ramp records, plus street crossings from the city's street centerline with no ramp record within 131 ft. Those score zero for ramps. Some may be gaps in the records and not missing ramps. A cell with neither shows as "Not Scored".
- Airports and Rikers Island are not scored, because their roads are not public streets. Parks and cemeteries are scored where public crossings fall in the cell; the rest are labelled "paths not measured". Nothing here measures park paths, entrances or slopes. Land types come from the 2020 Neighborhood Tabulation Areas.
- Ramps within 92 ft of each other, chained together, count as one intersection. Dense or divided streets can merge into one large cluster.
- A "mid-block crossing" is inferred, not recorded: exactly 2 ramps on 2 corners with no other cluster within 164 ft. Some may be real intersections that lack ramps.

The left panel can also draw subway and Staten Island Railway, bus, LIRR, Metro-North and NYC Ferry routes in the colors published in each operator's schedule feed. Turning a layer on or off does not change scores. Zoom in to see stops, which turn into icons for each mode at close range. Blue means accessible, white with a blue ring partly accessible, and white with a slash not accessible. Bus stops are dark gray because the bus feeds do not publish accessibility.

Accessibility for rail and ferry stops comes from the `wheelchair_boarding` field in their schedule feeds. The bus feeds have no such field, so every bus stop counts. Distances are straight lines, not walking routes. Service levels come from the schedule, so delays, elevator outages and weekend or night service are not counted.

For the Staten Island Ferry, download [siferry-gtfs.zip](https://www.nyc.gov/html/dot/downloads/misc/siferry-gtfs.zip) in a browser, save it as `data/raw/gtfs/si_ferry.zip`, and run `./start.sh --rebuild`.

**Hiding places.** Tick parks, cemeteries, airports, Rikers Island or other special-use land, and set the share of a cell's land they must cover for the cell to be hidden. Shares add up across ticked types, and water is not counted. Hidden cells leave the map, the city score and the severe count. At 0%, any cell touching a ticked place is hidden. Profiles do not change these choices; "Use current settings at startup" saves them.

**Saved settings.** Save the current sliders as a named profile, or make them the startup settings. Both are stored in `data/user/settings.json` on the machine running the app, so every browser using that server sees them. Git ignores the file, so profiles are not shared with other copies of the project.

**Cell names.** Each cell has a three-word name such as `maple-otter-lantern`, shown in the diagnostics panel and accepted in the search box. The names come from this project's own word list and are unrelated to what3words.

Tests: `.venv/bin/python -m unittest discover -s tests`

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

| Layer / Source                             | Agency / Origin  | SODA ID / Source URL                                                                                                 | Scope & Analytical Value                                                                                     |
|:------------------------------------------ |:---------------- |:-------------------------------------------------------------------------------------------------------------------- |:------------------------------------------------------------------------------------------------------------ |
| **Pedestrian Ramp Locations**              | NYC DOT          | [`u7ws-2dus`](https://data.cityofnewyork.us/Transportation/Pedestrian-Ramp-Locations-Map-/u7ws-2dus)                 | Sidewalk corner curb cut inventory, conditions, and missing ramp quadrants.                                  |
| **Street Centerline (CSCL)**               | NYC OTI          | [`inkn-q76z`](https://data.cityofnewyork.us/d/inkn-q76z)                                                             | Street segments used to find crossings that have no curb ramp record.                                        |
| **Neighborhood Tabulation Areas 2020**     | NYC DCP          | [`9nt8-h7nd`](https://data.cityofnewyork.us/d/9nt8-h7nd)                                                             | Marks airports, Rikers Island, parks and cemeteries, and names each cell's neighborhood.                     |
| **Accessible Pedestrian Signals (APS)**    | NYC DOT          | [`umfn-twbz`](https://data.cityofnewyork.us/Transportation/Accessible-Pedestrian-Signal-Locations-Map-/umfn-twbz)    | Intersections with audible and vibrotactile street crossing indicators.                                      |
| **Planimetric Elevation Points**           | NYC OTI          | [`szwg-xci6`](https://data.cityofnewyork.us/Transportation/NYC-Planimetric-Database-Elevation-Points/szwg-xci6)      | Spot elevation data used to derive street terrain slope percentages (`rise / run * 100`).                    |
| **Subway Accessible Station Availability** | MTA / NYS        | [`thh2-syn7`](https://data.ny.gov/Transportation/MTA-Subway-Accessible-Station-Platform-Availabilit/thh2-syn7)       | Monthly elevator reliability, step-free access status, and station entry points.                             |
| **DOB Elevator Inspections**               | NYC DOB          | [`dedp-nh8d`](https://data.cityofnewyork.us/Housing-Development/Elevator-Inspections-by-date/dedp-nh8d)              | Device filings and passenger elevator counts for multi-story residential buildings.                          |
| **Directory of Accessible Parks**          | NYC DPR          | [`e4ej-j6hn`](https://data.cityofnewyork.us/Recreation/Directory-of-Accessible-Parks-Facilities-and-Progr/e4ej-j6hn) | Park entries and recreational sites with adaptive accessibility features.                                    |
| **ACS 5-Year Subject Table S1810**         | US Census Bureau | [`Table S1810`](https://data.census.gov/table/ACSST5Y2022.S1810)                                                     | Census tract-level estimates of civilian noninstitutionalized residents living with ambulatory disabilities. |
| **Citywide Mobility Survey (CMS) 2022**    | NYC DOT          | [`7qdz-u9hr`](https://data.cityofnewyork.us/d/7qdz-u9hr), [`5mb3-padx`](https://data.cityofnewyork.us/d/5mb3-padx)   | Travel behavior, mode preferences, and demographic profiles of NYC residents.                                |
| **Pedestrian Mobility Plan Demand**        | NYC DOT          | [`fwpa-qxaf`](https://data.cityofnewyork.us/d/fwpa-qxaf)                                                             | Street category framework ranking pedestrian volume and foot traffic demand.                                 |
| **MapPLUTO**                               | NYC DCP          | [Planning Portal](https://www.nyc.gov/site/planning/data-maps/open-data/dcp-quota-pluto.page)                        | Tax lot footprints used to identify multi-story (4+ floor) residential walk-up buildings.                    |