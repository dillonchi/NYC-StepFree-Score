"""How often each transit stop is served on a typical weekday, read from GTFS schedules."""
import csv
import io
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

WINDOW_HOURS = (7, 19)  # daytime departures counted, 7:00 up to 19:00
WEEKDAY_COLUMNS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _rows(feed: zipfile.ZipFile, name: str):
    if name not in feed.namelist():
        return
    with feed.open(name) as member:
        for row in csv.DictReader(io.TextIOWrapper(member, encoding="utf-8-sig")):
            yield {k.strip(): (v or "").strip() for k, v in row.items() if k}


def _day(text: str) -> date:
    return datetime.strptime(text, "%Y%m%d").date()


def typical_weekday_services(feed: zipfile.ZipFile, trips_per_service: Counter) -> set[str]:
    """Services running on the Tuesday-Thursday with the median number of trips.

    The median skips holidays and one-off schedules. Feeds may describe dates in
    calendar.txt, calendar_dates.txt or both.
    """
    running: dict[date, set] = defaultdict(set)
    for row in _rows(feed, "calendar.txt"):
        day, end = _day(row["start_date"]), _day(row["end_date"])
        while day <= end:
            if row[WEEKDAY_COLUMNS[day.weekday()]] == "1":
                running[day].add(row["service_id"])
            day += timedelta(days=1)
    for row in _rows(feed, "calendar_dates.txt"):
        day = _day(row["date"])
        if row["exception_type"] == "1":
            running[day].add(row["service_id"])
        else:
            running[day].discard(row["service_id"])

    totals = sorted(
        (sum(trips_per_service[s] for s in services), day)
        for day, services in running.items()
        if day.weekday() in (1, 2, 3)
    )
    totals = [t for t in totals if t[0] > 0]
    return running[totals[len(totals) // 2][1]] if totals else set()


def departures_per_hour(paths: list[Path], route_type: str | None = None) -> dict[str, float]:
    """Daytime departures per hour in the busier direction, keyed by station or stop id.

    Platforms are rolled up to their parent station. route_type keeps one GTFS mode.
    """
    first, last = WINDOW_HOURS
    counts: Counter = Counter()  # (station, direction) -> departures
    for path in paths:
        with zipfile.ZipFile(path) as feed:
            routes = None
            if route_type:
                routes = {r["route_id"] for r in _rows(feed, "routes.txt") if r.get("route_type") == route_type}
            trips = {
                r["trip_id"]: (r["service_id"], r.get("direction_id", ""))
                for r in _rows(feed, "trips.txt")
                if routes is None or r["route_id"] in routes
            }
            services = typical_weekday_services(feed, Counter(service for service, _ in trips.values()))
            parents = {r["stop_id"]: r.get("parent_station") or r["stop_id"] for r in _rows(feed, "stops.txt")}
            for row in _rows(feed, "stop_times.txt"):
                trip = trips.get(row["trip_id"])
                if trip is None or trip[0] not in services or not row["departure_time"]:
                    continue
                if first <= int(row["departure_time"].split(":")[0]) < last:
                    counts[(parents.get(row["stop_id"], row["stop_id"]), trip[1])] += 1

    rates: dict[str, float] = {}
    for (station, _), n in counts.items():
        rates[station] = max(rates.get(station, 0.0), n / (last - first))
    return rates
