# Lesson plans: joining NYC Step-Free Score

For Medha. Work through these in order. Each lesson says what you will be able to do, what to do, and how to tell you are done. Times are estimates. Background is in the [project brief](PROJECT_BRIEF.md).

| # | Lesson | About |
|---|---|---|
| 1 | Run the project on your computer | 45 min |
| 2 | Get a map key and keep it private | 20 min |
| 3 | Explore the map | 45 min |
| 4 | Understand the score | 60 min |
| 5 | Make your first change | 60 min |
| 6 | Check the data against the real street | Half a day |
| 7 | Choose what to build next | 30 min |

## Lesson 1: Run the project on your computer

**Goal:** the map opens in your browser.

**You need**

- A GitHub account. Send Dillon your username so you can be added to the repository with permission to push.
- [Git](https://git-scm.com/downloads) and [Python 3.12](https://www.python.org/downloads/).
- A code editor. VS Code works well.

**macOS**

```bash
git clone https://github.com/dillonchi/NYC-StepFree-Score.git
```

```bash
cd NYC-StepFree-Score
```

```bash
./start.sh
```

The first run creates a `.venv` folder, installs packages, downloads the data (allow for 200 MB) and builds it. It then opens `http://127.0.0.1:8000`. Later runs start in seconds. Double-clicking `start.command` does the same thing. Press Ctrl+C to stop.

If you already have an older copy of the project, run `git pull` in it first. The pull removes an old `venv` folder and data files that are no longer stored in Git.

**Windows**

`start.sh` is written for macOS and has not been tried on Windows. In PowerShell, run the same steps by hand:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install fastapi uvicorn scipy pyarrow geopandas shapely h3 scikit-learn pandas python-dotenv
python src/pipeline/fetch_raw_data.py
python src/cleaning/clean_transit.py
python src/pipeline/precompute_intersections.py
python src/pipeline/build_transit_layers.py
python -m uvicorn src.app.server:app --port 8000
```

**If something goes wrong**

- "Service unavailable" or error 503 during a download: the city's data portal is often busy. Run the command again later.
- "Port 8000 is already in use": run `PORT=8001 ./start.sh`.
- "Land grid is out of date": run `./start.sh --rebuild`.

**Done when:** the map shows colored hexagons and the left panel shows a city score near 70.

## Lesson 2: Get a map key and keep it private

**Goal:** the map uses the CARTO Voyager background, and your key stays off GitHub.

The key is optional. Without it the app uses a plain gray Esri background. No other key is needed: the city and transit downloads work without an account.

1. Open [carto.com/basemaps/apikey](https://carto.com/basemaps/apikey/) and request a key. No account is needed, and the key arrives by email.
2. Read the terms on that page first, since requesting a key accepts them. The page lists non-commercial use, such as personal projects, research and non-profits, as free up to 5 million tile requests a month. Check that this project still fits.
3. In the project folder, copy the example settings file:

```bash
cp .env.example .env
```

4. Open `.env` and replace the placeholder after `CARTO_API_KEY=` with your key.
5. Stop the app and start it again.

**Rules for keys**

- Get your own. Do not send keys by chat or email.
- Never commit `.env`. Git already ignores it. Check with `git status`: `.env` should not be listed.
- Never commit the `.html` maps from `notebooks/`. They contain your key in plain text.
- The browser can see the key while the app runs. Before the site goes public, add a domain restriction in the CARTO dashboard.
- If a key reaches GitHub, delete it in the CARTO dashboard and make a new one. Removing the line in a later commit is not enough.

**Done when:** street names appear on the map background and `git status` does not list `.env`.

## Lesson 3: Explore the map

**Goal:** you can find a place, read why it scores as it does, and compare settings.

1. Type `lemon-breeze-honey` in the search box and press Go. This Queens cell scores about 99.8.
2. Try `hazel-saddle-river`, also in Queens. It scores about 8.8. Read the panel: it has two crossings with one ramp each on average, and no transit points.
3. Zoom to level 15 or closer and turn on "Show intersection dots". Hover over a few dots.
4. Open the transit layers one at a time. Turning a layer on does not change scores.
5. Move the Ferry slider from 25 to 100. Notice how few cells change. Then set "Service frequency matters" to 0 and watch the city score.
6. Click "Run full sensitivity sweep" and read which profiles change the most cells.
7. Save your own profile under your name. It is stored on your computer only.

**Write down:** three places you know well. For each, does the score match your experience? Keep these notes for Lesson 6.

**Done when:** you can explain one high score and one low score to someone else.

## Lesson 4: Understand the score

**Goal:** you can work out a cell's score by hand and find the code that does it.

Each crossing earns ramp points (up to 70) and transit points (up to 30). The cell takes the average.

**Work an example.** `paddle-fiddle-mitten` in Brooklyn has 10 crossings and scores 83.9. The panel shows 62.1 of 70 for ramps and 21.8 of 30 for transit. Add them. Then use the dots to find which crossings pull the average down.

**Read the code in this order**

| File | What to look for |
|---|---|
| `src/pipeline/precompute_intersections.py` | How ramps become crossings, and which distances are saved |
| `src/pipeline/service_frequency.py` | How "how often does it come" is counted |
| `src/pipeline/scoring_engine.py` | `ScoreParams`, `transit_credit`, `score_intersections` |
| `src/app/server.py` | How the web page asks for scores |
| `src/app/static/app.js` | How the map and sliders work |

**Run the tests** (on Windows, use `.venv\Scripts\python` here and in Lesson 7)

```bash
.venv/bin/python -m unittest discover -s tests
```

Open `tests/test_scoring_engine.py`. Each test is a small worked example of one rule.

**Questions to discuss with Dillon**

- Should ramps be worth 70 and transit 30?
- Is 8 the right number of expected ramps?
- Should a ferry count for a quarter of a bus?

**Done when:** all tests pass and you have an opinion on at least one question.

## Lesson 5: Make your first change

**Goal:** a reviewed change of yours is merged.

**A good first task:** the top of `README.md` and its "Data Sources Inventory" table still describe the original plan, including terrain, housing and census data that are not used yet. Update them to match the [project brief](PROJECT_BRIEF.md).

1. Start from the latest code and make a branch:

```bash
git switch main
```

```bash
git pull
```

```bash
git switch -c readme-matches-brief
```

2. Edit the file.
3. Check what changed, then commit and push:

```bash
git diff
```

```bash
git add README.md
```

```bash
git commit -m "Describe the data the project uses today"
```

```bash
git push -u origin readme-matches-brief
```

4. On GitHub, open a pull request and ask Dillon to review it.

**Working habits**

- One topic per branch.
- Run the tests before you push.
- Pull `main` before starting something new.
- Say what you changed and why in the pull request.

**If you want a visual task instead:** colors, type and layout are in `src/app/static/app.css`; the hexagon colors are the `COLORS` list near the top of `app.js`. Check any new palette for color-blind readers before proposing it.

**Done when:** your pull request is merged.

## Lesson 6: Check the data against the real street

**Goal:** find where the map is wrong. This is the most useful research the project still lacks.

2,557 crossings have no ramp record, so they score zero for ramps. Some are probably real missing ramps. Others may be private lanes, streets without sidewalks, or gaps in the city's records. This matters because it changes how many cells are "severe".

1. Pick 20 crossings marked "no ramp record" from the dots, spread over at least three boroughs. Include some in Staten Island and Queens.
2. Check each one in person where you can, otherwise with recent street imagery.
3. Record them in a shared sheet:

| Cell name | Street corner | Public street? | Sidewalk? | Ramps present? | Notes | Date checked |
|---|---|---|---|---|---|---|

4. Add your three familiar places from Lesson 3.
5. If you go in person, stay on public land and ask before photographing people.

**A second small job:** the Staten Island Ferry is missing. Download [siferry-gtfs.zip](https://www.nyc.gov/html/dot/downloads/misc/siferry-gtfs.zip) in a browser, save it as `data/raw/gtfs/si_ferry.zip`, and run `./start.sh --rebuild`.

**Done when:** the sheet has 20 rows and you can say how often "no ramp record" was right.

## Lesson 7: Choose what to build next

**Goal:** agree on one track each and a first date.

| Track | What it involves | Size |
|---|---|---|
| Field research and stories | Extend Lesson 6, interview people who use mobility aids, add stories to places | Medium |
| Story map and design | Try Felt or Kepler.gl with the exported GeoJSON, design the public view | Medium |
| Public website | Move scoring into the browser, host for free | Large |
| Elevator outages | Add MTA availability data so broken elevators count | Medium |
| Slope | Add elevation data and street grade | Large |
| Walk-up housing | Add building and elevator records | Medium |
| Walking routes | Replace straight-line distance with street routes | Large |

To get the GeoJSON for Felt or Kepler.gl:

```bash
.venv/bin/python -m src.pipeline.etl_workflow
```

It writes `data/processed/nyc_wheelchair_inaccessibility_res9.geojson`. In that file a **higher** number means worse, the reverse of the app. Label legends accordingly.

**Done when:** each of you has a track, a first deliverable and a date, written into the milestones table in the project brief.
