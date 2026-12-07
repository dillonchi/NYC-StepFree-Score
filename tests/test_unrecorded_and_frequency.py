import tempfile
import unittest
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import box

from src.pipeline.precompute_intersections import (
    NOT_PUBLIC, _metric_xy, area_at, street_crossings, unrecorded_intersections,
)
from src.pipeline.service_frequency import departures_per_hour


def street(name, *points):
    return {
        "thegeom": "MULTILINESTRING ((" + ", ".join(f"{lon} {lat}" for lon, lat in points) + "))",
        "fullstreetname": name, "boroughcode": 4, "fromlevelcode": 13, "tolevelcode": 13,
    }


class StreetCrossingTest(unittest.TestCase):
    def test_crossing_needs_three_ends_from_two_streets_and_no_nearby_ramp(self):
        corner = (-73.9, 40.7)
        streets = pd.DataFrame([
            street("MAIN ST", (-73.901, 40.7), corner),
            street("MAIN ST", corner, (-73.899, 40.7)),
            street("SIDE AV", corner, (-73.9, 40.701)),
            street("LONE RD", (-73.95, 40.75), (-73.95, 40.751)),
        ])
        nodes = street_crossings(streets)
        self.assertEqual(len(nodes), 1)
        beside = _metric_xy([-73.9001], [40.70005])  # about 10 m away
        self.assertTrue(unrecorded_intersections(nodes, beside).empty)
        far = _metric_xy([-73.92], [40.72])
        missing = unrecorded_intersections(nodes, far)
        self.assertEqual(missing["ramp_count"].tolist(), [0])
        self.assertEqual(missing["borough"].tolist(), ["Queens"])


class LandAreaTest(unittest.TestCase):
    def test_points_take_the_area_under_them(self):
        areas = gpd.GeoDataFrame(
            {"place": ["Test Airport"], "land_type": ["airport"]},
            geometry=[box(-73.9, 40.7, -73.8, 40.8)], crs="EPSG:4326",
        )
        found = area_at([-73.85, -74.5], [40.75, 40.75], areas)
        self.assertEqual(found["land_type"].tolist(), ["airport", ""])
        self.assertEqual(found["place"].tolist(), ["Test Airport", ""])
        self.assertIn("airport", NOT_PUBLIC)


class FrequencyTest(unittest.TestCase):
    def test_counts_busier_direction_on_a_typical_weekday_by_station(self):
        trips = "route_id,service_id,trip_id,direction_id\n" + "".join(
            f"R,weekday,t{i},0\n" for i in range(24)
        ) + "R,weekday,back,1\nR,holiday,h,0\n"
        times = "trip_id,departure_time,stop_id\n" + "".join(
            f"t{i},{7 + i // 2:02d}:00:00,p1\n" for i in range(24)
        ) + "back,08:00:00,p2\nh,08:00:00,p1\n"
        files = {
            "trips.txt": trips,
            "stop_times.txt": times,
            "stops.txt": "stop_id,parent_station\np1,S\np2,S\n",
            # Wednesdays 2, 9 and 16 December run weekday service; the 23rd is a holiday.
            "calendar_dates.txt": "service_id,date,exception_type\n"
            "weekday,20261202,1\nweekday,20261209,1\nweekday,20261216,1\nholiday,20261223,1\n",
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "feed.zip"
            with zipfile.ZipFile(path, "w") as z:
                for name, text in files.items():
                    z.writestr(name, text)
            self.assertEqual(departures_per_hour([path]), {"S": 2.0})


if __name__ == "__main__":
    unittest.main()
