import os
import csv
import io
import time
import json
import urllib.request
import urllib.parse
import urllib.error
import shutil
import tempfile
import zipfile

os.makedirs("data/raw", exist_ok=True)
RETRYABLE_CODES = {429, 500, 502, 503, 504}


def _urlopen_with_retry(url: str, timeout: int = 90, max_retries: int = 6) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "nyc-stepfree-score/1.0"})
    for attempt in range(1, max_retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code in RETRYABLE_CODES and attempt < max_retries:
                wait = min(30, 2 ** attempt)
                print(f"[Retry {attempt}/{max_retries}] HTTP {e.code} — waiting {wait}s...")
                time.sleep(wait)
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < max_retries:
                wait = min(30, 2 ** attempt)
                print(f"[Retry {attempt}/{max_retries}] Network error ({e}) — waiting {wait}s...")
                time.sleep(wait)
                continue
            raise
    raise RuntimeError(f"Exhausted retries for {url}")


def fetch_nyc_boroughs(out_path: str = "data/raw/nyc_boroughs.geojson"):
    # Primary: NYC DCP official ArcGIS FeatureServer (bypasses Socrata 503s)
    arcgis_url = (
        "https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/"
        "NYC_Borough_Boundary/FeatureServer/0/query"
        "?where=1%3D1&outFields=BoroCode,BoroName&outSR=4326&f=geojson"
    )
    fallback_url = "https://data.cityofnewyork.us/resource/gthc-hcne.geojson"

    for label, url in [("NYC DCP ArcGIS", arcgis_url), ("NYC Open Data", fallback_url)]:
        try:
            raw = _urlopen_with_retry(url, timeout=60, max_retries=3)
            parsed = json.loads(raw)
            features = parsed.get("features", [])
            if len(features) >= 5:
                with open(out_path, "wb") as f:
                    f.write(raw)
                print(f"--> Saved {len(features)} NYC boroughs from {label} to {out_path} ({len(raw):,} bytes)")
                return
        except Exception as e:
            print(f"[Notice] {label} borough endpoint failed: {e}")

    raise RuntimeError("Failed to download NYC Borough Boundaries GeoJSON.")


RAMP_EXPORT_URL = "https://data.cityofnewyork.us/api/views/ufzp-rrqu/rows.csv?accessType=DOWNLOAD"
RAMP_COLUMNS = ["the_geom", "cornerid", "rampid", "borough"]
MIN_EXPECTED_RAMPS = 200_000  # dataset holds 217,679 rows; fewer means a truncated download
SUBWAY_URL = "https://data.ny.gov/resource/39hk-dx4f.json?$limit=5000"
BUS_GTFS_FEEDS = ["bx", "b", "m", "q", "si", "busco"]


def _download_to_file(url: str, path: str, timeout: int = 300):
    req = urllib.request.Request(url, headers={"User-Agent": "nyc-stepfree-score/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(path, "wb") as f:
        shutil.copyfileobj(resp, f)


def fetch_ramps_bulk_export(out_path: str = "data/raw/pedestrian_ramps.csv"):
    """One-request full export. Skips the SODA query engine, which returns 503 for most paged queries."""
    tmp_path = out_path + ".download"
    try:
        _download_to_file(RAMP_EXPORT_URL, tmp_path)
        total = 0
        with open(tmp_path, "r", encoding="utf-8-sig", newline="") as src, \
                open(out_path + ".new", "w", encoding="utf-8", newline="") as dst:
            writer = csv.DictWriter(dst, fieldnames=RAMP_COLUMNS)
            writer.writeheader()
            for row in csv.DictReader(src):
                row = {k.lower(): v for k, v in row.items()}
                writer.writerow({c: row[c] for c in RAMP_COLUMNS})
                total += 1
        if total < MIN_EXPECTED_RAMPS:
            raise RuntimeError(f"Bulk export returned only {total:,} rows")
        os.replace(out_path + ".new", out_path)
        print(f"--> Saved {total:,} pedestrian ramps to {out_path} (bulk export)")
    finally:
        for p in (tmp_path, out_path + ".new"):
            if os.path.exists(p):
                os.remove(p)


def fetch_all_pedestrian_ramps(out_path: str = "data/raw/pedestrian_ramps.csv", page_size: int = 15000):
    try:
        fetch_ramps_bulk_export(out_path)
    except Exception as e:
        print(f"[Notice] Bulk export failed ({e}); falling back to paged queries.")
        fetch_ramps_paged(out_path, page_size)


def fetch_ramps_paged(out_path: str, page_size: int = 15000):
    base_url = "https://data.cityofnewyork.us/resource/ufzp-rrqu.csv"
    part_path = out_path + ".part"
    last_rampid = -1
    total_rows = 0

    # Resume automatically if a partial download exists
    if os.path.exists(part_path) and os.path.getsize(part_path) > 0:
        with open(part_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                total_rows += 1
                try:
                    rid = int(float(row["rampid"]))
                    if rid > last_rampid:
                        last_rampid = rid
                except (KeyError, ValueError):
                    pass
        print(f"--> Resuming ramps download from rampid > {last_rampid} ({total_rows:,} rows already saved)")

    mode = "a" if total_rows > 0 else "w"
    with open(part_path, mode, encoding="utf-8", newline="") as out_f:
        while True:
            query = {
                "$select": "the_geom,cornerid,rampid,borough",
                "$where": f"rampid > {last_rampid}",
                "$order": "rampid ASC",
                "$limit": page_size,
            }
            url = f"{base_url}?{urllib.parse.urlencode(query)}"
            raw = _urlopen_with_retry(url, timeout=90, max_retries=6).decode("utf-8")

            lines = raw.splitlines(keepends=True)
            if len(lines) <= 1:
                break

            if total_rows == 0:
                out_f.writelines(lines)
            else:
                out_f.writelines(lines[1:])
            out_f.flush()

            # Parse last rampid from returned CSV chunk for keyset pagination
            reader = csv.DictReader(io.StringIO(raw))
            batch_rows = 0
            for row in reader:
                batch_rows += 1
                try:
                    rid = int(float(row["rampid"]))
                    if rid > last_rampid:
                        last_rampid = rid
                except (KeyError, ValueError):
                    pass

            total_rows += batch_rows
            print(f"--> Fetched {batch_rows:,} ramps (last rampid={last_rampid}, total={total_rows:,})")

            if batch_rows < page_size:
                break
            time.sleep(0.4)

    if total_rows == 0:
        raise RuntimeError("Downloaded 0 pedestrian ramp rows.")

    os.replace(part_path, out_path)
    print(f"--> Completed! Saved {total_rows:,} pedestrian ramps to {out_path}")


def fetch_subway_stations(out_path: str = "data/raw/mta_subway_stations.json"):
    raw = _urlopen_with_retry(SUBWAY_URL)
    if len(json.loads(raw)) < 400:
        raise RuntimeError("Subway station download looks truncated.")
    with open(out_path, "wb") as f:
        f.write(raw)
    print(f"--> Saved subway stations to {out_path}")


def fetch_bus_stops(out_path: str = "data/raw/stops.txt"):
    """Merge stops.txt from all six MTA bus GTFS feeds (five NYCT boroughs plus MTA Bus Company)."""
    stops = {}
    with tempfile.TemporaryDirectory() as tmp:
        for feed in BUS_GTFS_FEEDS:
            zip_path = os.path.join(tmp, f"{feed}.zip")
            _download_to_file(f"https://rrgtfsfeeds.s3.amazonaws.com/gtfs_{feed}.zip", zip_path)
            with zipfile.ZipFile(zip_path) as z, z.open("stops.txt") as member:
                for row in csv.DictReader(io.TextIOWrapper(member, encoding="utf-8-sig")):
                    stops[row["stop_id"]] = row
    fields = ["stop_id", "stop_name", "stop_lat", "stop_lon"]
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(stops.values())
    print(f"--> Saved {len(stops):,} bus stops to {out_path}")


LAND_AREAS_URL = (  # 2020 Neighborhood Tabulation Areas, from NYC DCP
    "https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/"
    "NYC_Neighborhood_Tabulation_Areas_2020/FeatureServer/0/query"
    "?where=1%3D1&outFields=NTAName,NTAType&outSR=4326&f=geojson"
)


def fetch_land_areas(out_path: str = "data/raw/nta_2020.geojson"):
    raw = _urlopen_with_retry(LAND_AREAS_URL)
    if len(json.loads(raw).get("features", [])) < 250:
        raise RuntimeError("Neighborhood boundary download looks truncated.")
    with open(out_path, "wb") as f:
        f.write(raw)
    print(f"--> Saved neighborhood boundaries to {out_path}")


CENTERLINE_URL = "https://data.cityofnewyork.us/api/views/inkn-q76z/rows.csv?accessType=DOWNLOAD"
CENTERLINE_COLUMNS = ["thegeom", "fullstreetname", "boroughcode", "fromlevelcode", "tolevelcode"]
MIN_EXPECTED_STREETS = 80_000  # about 96,000 walkable street segments


def trim_street_centerline(source: str, out_path: str):
    """Keep constructed streets that allow pedestrians (no highways, ramps, paths or tunnels)."""
    total = 0
    with open(source, "r", encoding="utf-8-sig", newline="") as src, \
            open(out_path + ".new", "w", encoding="utf-8", newline="") as dst:
        writer = csv.DictWriter(dst, fieldnames=CENTERLINE_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in csv.DictReader(src):
            # The export uses display names such as "Borough Code".
            row = {"".join(c for c in k.lower() if c.isalnum()): v for k, v in row.items()}
            if row["rwtype"] == "1" and row["nonped"] != "V" and row["status"] == "2":
                writer.writerow(row)
                total += 1
    if total < MIN_EXPECTED_STREETS:
        os.remove(out_path + ".new")
        raise RuntimeError(f"Street centerline export returned only {total:,} street segments")
    os.replace(out_path + ".new", out_path)
    print(f"--> Saved {total:,} street segments to {out_path}")


def fetch_street_centerline(out_path: str = "data/raw/street_centerline.csv"):
    tmp_path = out_path + ".download"
    try:
        _download_to_file(CENTERLINE_URL, tmp_path)
        trim_street_centerline(tmp_path, out_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def fetch_missing():
    """Download only the raw inputs that are absent or empty."""
    def missing(path):
        return not os.path.exists(path) or os.path.getsize(path) == 0

    if missing("data/raw/nyc_boroughs.geojson"):
        fetch_nyc_boroughs()
    if missing("data/raw/pedestrian_ramps.csv"):
        fetch_all_pedestrian_ramps()
    if missing("data/raw/street_centerline.csv"):
        fetch_street_centerline()
    if missing("data/raw/nta_2020.geojson"):
        fetch_land_areas()
    if missing("data/raw/mta_subway_stations.json"):
        fetch_subway_stations()
    if missing("data/raw/stops.txt") and missing("data/raw/mta_bus_stops.json"):
        fetch_bus_stops()


if __name__ == "__main__":
    fetch_missing()
