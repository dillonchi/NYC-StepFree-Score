"""Turn official GTFS schedule feeds into small GeoJSON map layers (display only).

Run from the project root, after clean_transit.py:
    python src/pipeline/build_transit_layers.py

Zips are cached in data/raw/gtfs/. A feed that cannot be downloaded can be saved there
by hand under the name shown in LAYERS and will be used on the next run.
"""
import csv
import io
import json
import shutil
import urllib.request
import zipfile
from collections import defaultdict
from pathlib import Path

from shapely import line_merge, union_all
from shapely.geometry import LineString, mapping

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data/raw/gtfs"
OUT = ROOT / "data/processed/transit_layers"
SUBWAY_STATIONS = ROOT / "data/processed/mta_subway_accessibility.geojson"
MTA = "https://rrgtfsfeeds.s3.amazonaws.com"
SIMPLIFY_DEGREES = 0.00005  # about 5 m

# layer -> feeds as (cache file name, URL or None for manual download), fallback color
LAYERS = {
    "subway": {"color": "#808183", "feeds": [("subway.zip", f"{MTA}/gtfs_subway.zip")]},
    "bus": {
        "color": "#0039a6",
        "feeds": [(f"bus_{b}.zip", f"{MTA}/gtfs_{b}.zip") for b in ["bx", "b", "m", "q", "si", "busco"]],
    },
    "lirr": {"color": "#0f61a9", "feeds": [("lirr.zip", f"{MTA}/gtfslirr.zip")]},
    "metro_north": {"color": "#009b3a", "feeds": [("metro_north.zip", f"{MTA}/gtfsmnr.zip")]},
    "nyc_ferry": {
        "color": "#00839c",
        "route_type": "4",  # the feed also carries shuttle buses
        "feeds": [("nyc_ferry.zip", "http://nycferry.connexionz.net/rtt/public/utility/gtfs.aspx")],
    },
    # nyc.gov refuses scripted downloads of this file, so it is manual only. Source:
    # https://www.nyc.gov/html/dot/downloads/misc/siferry-gtfs.zip
    "si_ferry": {"color": "#f58220", "feeds": [("si_ferry.zip", None)]},
}


def _rows(feed: zipfile.ZipFile, name: str):
    with feed.open(name) as member:
        for row in csv.DictReader(io.TextIOWrapper(member, encoding="utf-8-sig")):
            yield {k.strip(): (v or "").strip() for k, v in row.items() if k}


def _point(row: dict, prefix: str) -> list[float]:
    return [round(float(row[f"{prefix}_lon"]), 5), round(float(row[f"{prefix}_lat"]), 5)]


def gtfs_features(
    paths: list[Path], default_color: str, include_stops: bool = True, route_type: str | None = None
) -> list[dict]:
    """One line feature per route plus one point per stop, merged across feeds.

    route_type keeps only that GTFS mode and the stops its trips serve.
    """
    routes: dict[str, dict] = {}
    lines: dict[str, set] = defaultdict(set)
    stops: dict[str, dict] = {}

    for path in paths:
        with zipfile.ZipFile(path) as feed:
            names = {}
            for row in _rows(feed, "routes.txt"):
                if route_type and row.get("route_type") != route_type:
                    continue
                name = row.get("route_short_name") or row.get("route_long_name") or row["route_id"]
                names[row["route_id"]] = name
                color = row.get("route_color", "").lstrip("#")
                routes.setdefault(name, {
                    "color": f"#{color}" if color else default_color,
                    "title": row.get("route_long_name") or name,
                })

            trips = [row for row in _rows(feed, "trips.txt") if row["route_id"] in names]
            shape_route = {row["shape_id"]: names[row["route_id"]] for row in trips if row.get("shape_id")}
            shapes: dict[str, list] = defaultdict(list)
            for row in _rows(feed, "shapes.txt"):
                shapes[row["shape_id"]].append((int(row["shape_pt_sequence"]), _point(row, "shape_pt")))
            for shape_id, points in shapes.items():
                if shape_id in shape_route and len(points) > 1:
                    lines[shape_route[shape_id]].add(tuple(tuple(p) for _, p in sorted(points)))

            if include_stops:
                served = None
                if route_type:
                    trip_ids = {row["trip_id"] for row in trips}
                    served = {r["stop_id"] for r in _rows(feed, "stop_times.txt") if r["trip_id"] in trip_ids}
                for row in _rows(feed, "stops.txt"):
                    # Top-level stops and stations only: no platforms, entrances or boarding areas.
                    if row.get("parent_station") or row.get("location_type", "") not in ("", "0", "1"):
                        continue
                    if served is None or row["stop_id"] in served:
                        stop = {"name": row["stop_name"], "at": _point(row, "stop")}
                        # GTFS wheelchair_boarding: 1 = accessible, 2 = not, blank or 0 = unstated.
                        ada = {"1": "1", "2": "0"}.get(row.get("wheelchair_boarding", ""))
                        if ada:
                            stop["ada"] = ada
                        stops[row["stop_id"]] = stop

    features = []
    for name, parts in sorted(lines.items()):
        # union_all drops segments shared by a route's variants, which keeps bus files small.
        merged = union_all([LineString(p) for p in sorted(parts)])
        if merged.geom_type != "LineString":
            merged = line_merge(merged)
        geometry = mapping(merged.simplify(SIMPLIFY_DEGREES, preserve_topology=False))
        if geometry["type"] == "LineString":
            geometry = {"type": "MultiLineString", "coordinates": [geometry["coordinates"]]}
        features.append({
            "type": "Feature",
            "properties": {"kind": "route", "name": name, **routes[name]},
            "geometry": geometry,
        })
    for stop in stops.values():
        features.append({
            "type": "Feature",
            "properties": {"kind": "stop", **{k: v for k, v in stop.items() if k != "at"}},
            "geometry": {"type": "Point", "coordinates": stop["at"]},
        })
    return features


def feed_paths(layer: str) -> list[Path]:
    """The layer's GTFS zips, downloading missing ones. Unsaved manual feeds are left out."""
    return [path for name, url in LAYERS[layer]["feeds"] if (path := _cached(name, url))]


def stops_of(layer: str, accessible_only: bool = True) -> list[tuple[str, float, float]]:
    """(station id, lon, lat) of the layer's stops; platforms report their parent station."""
    config = LAYERS[layer]
    points = []
    for path in feed_paths(layer):
        with zipfile.ZipFile(path) as feed:
            served = None
            if config.get("route_type"):
                routes = {r["route_id"] for r in _rows(feed, "routes.txt") if r["route_type"] == config["route_type"]}
                trips = {r["trip_id"] for r in _rows(feed, "trips.txt") if r["route_id"] in routes}
                served = {r["stop_id"] for r in _rows(feed, "stop_times.txt") if r["trip_id"] in trips}
            for row in _rows(feed, "stops.txt"):
                # GTFS wheelchair_boarding: 1 = accessible, 2 = not, 0 = unknown
                if accessible_only and row.get("wheelchair_boarding") != "1":
                    continue
                if served is None or row["stop_id"] in served:
                    points.append((row.get("parent_station") or row["stop_id"], *_point(row, "stop")))
    return points


def subway_station_features() -> list[dict]:
    """Stations come from the accessibility dataset so each one carries its ADA status."""
    stations = json.loads(SUBWAY_STATIONS.read_text())["features"]
    return [
        {
            "type": "Feature",
            "properties": {
                "kind": "stop",
                "name": s["properties"]["stop_name"],
                "routes": s["properties"].get("daytime_routes", ""),
                "ada": str(s["properties"]["ada"]),  # 0 = no, 1 = full, 2 = partial
            },
            "geometry": s["geometry"],
        }
        for s in stations
    ]


def _cached(name: str, url: str | None) -> Path | None:
    path = CACHE / name
    if path.exists() and zipfile.is_zipfile(path):
        return path
    if url is None:
        return None
    CACHE.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".download")
    request = urllib.request.Request(url, headers={"User-Agent": "gtfs-fetch/1.0"})
    with urllib.request.urlopen(request, timeout=300) as response, open(partial, "wb") as out:
        shutil.copyfileobj(response, out)
    if not zipfile.is_zipfile(partial):
        partial.unlink()
        raise RuntimeError(f"{url} did not return a zip file")
    partial.replace(path)
    return path


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for layer, config in LAYERS.items():
        try:
            paths = [_cached(name, url) for name, url in config["feeds"]]
            if not all(paths):
                print(f"--> Skipped {layer}: save its GTFS zip as data/raw/gtfs/{config['feeds'][0][0]}")
                continue
            # Subway stops come with ADA status; bus stops use the file the score reads.
            features = gtfs_features(
                paths, config["color"], include_stops=layer != "subway", route_type=config.get("route_type")
            )
            if layer == "subway":
                features += subway_station_features()
            collection = {"type": "FeatureCollection", "features": features}
            target = OUT / f"{layer}.geojson"
            target.write_text(json.dumps(collection, separators=(",", ":")))
            routes = sum(f["properties"]["kind"] == "route" for f in features)
            print(f"--> {layer}: {routes} routes, {len(features) - routes} stops, "
                  f"{target.stat().st_size / 1e6:.1f} MB")
        except Exception as error:  # one bad feed must not block the others or the app
            print(f"[Warning] {layer} layer not built: {error}")


if __name__ == "__main__":
    main()
