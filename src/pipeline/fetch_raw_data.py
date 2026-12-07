import os
import csv
import io
import time
import json
import urllib.request
import urllib.parse
import urllib.error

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


def fetch_all_pedestrian_ramps(out_path: str = "data/raw/pedestrian_ramps.csv", page_size: int = 15000):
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


if __name__ == "__main__":
    fetch_nyc_boroughs()
    fetch_all_pedestrian_ramps()
