# The Inaccessible Map: Technical and Implementation Strategy

Data processing, scoring logic and web mapping for NYC Open Data Week.

Revised 7 December 2026 to match what has been built. The app and repository are named **NYC Step-Free Score** (`NYC-StepFree-Score`). This revision still needs approval from both lead collaborators.

## What changed from the original brief

| Topic | Original plan | Now |
|---|---|---|
| Score direction | Inaccessibility score, higher is worse | Step-free score from 0 (worst) to 100 (best) |
| Score parts | Five: subway, bus, ramps, terrain, walk-up housing | Curb ramps and step-free transit, plus an optional subway part that is off by default |
| Unit of scoring | The hex cell, with min-max normalization | Each street crossing, then averaged into its hex cell |
| Subway | Distance to step-free access and elevator outages | Fixed ADA status per station. No outage data |
| Bus | Walking distance over 0.25 miles, plus headway | Straight-line distance within 574 ft, plus weekday frequency |
| Rail and ferry | Not included | Counted as step-free options |
| Ramps | Degraded or missing ramps per corner | Ramp count against an expected number. No condition data |
| Terrain | Slope from 1 m LiDAR | Not built |
| Walk-up housing | Buildings of 4+ floors without elevators | Not built |
| Census overlay | ACS S1810 disability prevalence | Not built |
| Web app | Static MapLibre and Deck.gl site with PMTiles | Leaflet front end with a Python (FastAPI) server, run locally |
| Hosting | GitHub or Cloudflare Pages and R2 | Not deployed. Open decision |
| Prototyping | Felt.com and Kepler.gl | Not started |

## 1. Summary and objective

The Inaccessible Map is an open data project for NYC Open Data Week by Dillon Chi and Medhaswi. City agencies publish ramp locations, station accessibility and street data separately. This project combines them into one accessibility score for each small area of the city, so a person can see where getting around without steps is hard and why.

Objectives:

- Combine municipal and transit datasets on an Uber H3 hexagonal grid. **Done** for ramps, streets, transit and land use.
- Define a scoring model that both collaborators can question and adjust. **Done**: every weight changes live in the app.
- Prototype collaborative mapping workflows. **Not started.**
- Publish an open-source web app at no hosting cost. **Not started.** The code is public; the app is not deployed.
- Connect the numbers to lived experience. **Not started.** No field checks or user stories yet.

## 2. Data and scoring

### Scoring model

A crossing earns points in three parts. The weights are rescaled to total 100.

| Part | Default weight | How it is earned |
|---|---|---|
| Curb ramps | 70 | Ramps recorded, divided by the number expected: 8, or 2 at a mid-block crossing |
| Step-free transit | 30 | The best single option nearby: mode share × service level × closeness |
| Clear of non-ADA subway | 0 | No non-ADA or partly ADA station within 492 ft |

- **Mode share:** bus, accessible subway and accessible commuter rail 100%, ferry 25%.
- **Service level:** departures per hour from 7 am to 7 pm on a typical weekday, in the busier direction. Six or more counts fully, three counts half.
- **Closeness:** full within 574 ft, falling evenly to zero at 1,148 ft.

The subway part is off by default because it rewards places that have no subway at all.

A cell's score is the mean of its crossings. The app can also show the worst crossing or the lower quartile.

| Score | Category |
|---|---|
| 75 to 100 | Low barrier |
| 50 to 75 | Moderate barrier |
| 25 to 50 | High barrier |
| 0 to 25 | Severe barrier |
| No value | Not scored |

### Datasets in use

| Data | Source | Used for |
|---|---|---|
| Pedestrian ramp locations | NYC DOT, [`ufzp-rrqu`](https://data.cityofnewyork.us/d/ufzp-rrqu) | Ramp counts and crossing locations |
| Street centerline (CSCL) | NYC OTI, [`inkn-q76z`](https://data.cityofnewyork.us/d/inkn-q76z) | Crossings with no ramp record |
| Neighborhood Tabulation Areas 2020 | NYC DCP, [`9nt8-h7nd`](https://data.cityofnewyork.us/d/9nt8-h7nd) | Parks, cemeteries, airports, Rikers Island, place names |
| Borough boundaries | NYC DCP | Hex grid extent |
| Subway stations and ADA status | MTA, [`39hk-dx4f`](https://data.ny.gov/d/39hk-dx4f) | Accessible and non-accessible stations |
| Schedule feeds (GTFS) | MTA bus, subway, LIRR, Metro-North; NYC Ferry | Stop locations, frequency, map layers |

The ramp file used here has each ramp's location, corner and borough. It does not say whether a ramp is damaged or too steep.

### Datasets from the original plan that are not used

Accessible Pedestrian Signals, elevation points and LiDAR, subway platform availability and elevator outages, DOB elevator inspections, MapPLUTO, ACS S1810, Citywide Mobility Survey, pedestrian demand and the accessible parks directory. Each is a candidate for later work.

## 3. Processing

```
Raw files            Stage 1 (about 30 seconds)         Stage 2 (milliseconds)
ramps, streets,  ->  cluster ramps into crossings,  ->  apply weights per crossing,
transit, areas       measure distances,                 average into H3 cells,
                     build the hex grid                 draw the map
```

- **Crossings:** ramps within 92 ft of each other, chained together, form one crossing. A street crossing with no ramp within 131 ft is added with zero ramps.
- **Grid:** H3 resolution 9 cells covering borough land.
- **Land use:** crossings inside airports and Rikers Island are left out. Parks and cemeteries are scored only where public crossings exist.
- **Tools:** Python 3.12 with pandas, GeoPandas, Shapely, h3, scikit-learn and SciPy. Distances use UTM zone 18N (EPSG:32618). QGIS, PySAL and rasterio are not used.
- **Output:** a Parquet table of crossings and a GeoJSON grid. A second GeoJSON export feeds the notebook maps and keeps the "higher is worse" direction.

Current results at default settings: 41,025 crossings, 6,379 scored cells, 1,208 unscored cells, a city score of 70.8 and 382 severe cells.

## 4. Map and collaboration tools

The working map is a local web app with live weight sliders, saved profiles, a sensitivity sweep, per-cell explanations, three-word cell names, and layers for bus, subway, rail and ferry.

Felt and Kepler.gl remain useful and have not been tried. Felt suits comments and stakeholder review. Kepler.gl suits quick visual exploration of the hex data. Both can take the exported GeoJSON.

## 5. Development and version control

The code is at [github.com/dillonchi/NYC-StepFree-Score](https://github.com/dillonchi/NYC-StepFree-Score).

| Folder | Contents |
|---|---|
| `src/pipeline/` | Download, processing and scoring |
| `src/cleaning/` | Subway and bus cleanup |
| `src/app/` | Server and web page |
| `notebooks/` | Folium map experiments |
| `tests/` | Automated tests |
| `docs/` | This brief and the lesson plans |

There is no CI pipeline yet. Changes go on a branch and are reviewed in a pull request.

AI language models help write and review code. The people on the project check the output and make the decisions.

## 6. Deployment

The app is not deployed. It needs a running Python server because scores are recalculated when a slider moves. The original zero-cost static plan is still possible, with one of these choices:

1. Move the scoring math into the browser and host static files on GitHub Pages or Cloudflare Pages.
2. Publish a fixed map of the default scores only, with no sliders.
3. Host the Python server, which adds cost or maintenance.

Option 1 keeps the sliders and the zero-cost goal, and means rewriting the scoring engine in JavaScript.

## 7. Known limits

- Distances are straight lines, not walking routes.
- Ramp condition, slope and width are unknown.
- Elevator outages, delays, and night and weekend service are not counted.
- Bus feeds do not publish stop accessibility, so every bus stop counts.
- Some "no ramp record" crossings may be private lanes or gaps in the records. This has not been field checked, and it affects the severe count.
- The Staten Island Ferry is included only if its schedule file is added by hand.
- Park paths and entrances are not measured.

## 8. Milestones

| Milestone | Deliverables | Status | Lead | Target date |
|---|---|---|---|---|
| Data ingestion and cleaning | Ramps, streets, transit, land use | Done | Undecided | To set |
| Elevation, outages, housing | Remaining datasets | Not started | Undecided | To set |
| H3 scoring | Scores from 0 to 100 and live map | Done, open to review | Undecided | To set |
| Field checks and stories | Verify sample cells in person | Not started | Undecided | To set |
| Felt prototype | Map for stakeholder comments | Not started | Undecided | To set |
| Deployment | Public web build | Not started | Undecided | To set |

---

**Approval of this revision**

Dillon Chi, UX Researcher and Data Analyst: pending

Medhaswi, Design Engineer and Interactive Artist: pending
