import tempfile
import unittest
import zipfile
from pathlib import Path

from src.pipeline.build_transit_layers import gtfs_features

FEED = {
    "routes.txt": "route_id,route_short_name,route_long_name,route_color\nB1,B1,Test Av,00AEEF\nX,,Harbor Line,\n",
    "trips.txt": "route_id,trip_id,shape_id\nB1,t1,s1\nB1,t2,s1\nX,t3,s2\n",
    "shapes.txt": (
        "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n"
        "s1,40.70,-74.00,1\ns1,40.72,-74.00,10\ns1,40.71,-74.00,2\n"
        "s2,40.60,-74.05,1\ns2,40.65,-74.02,2\n"
    ),
    "stops.txt": "stop_id,stop_name,stop_lat,stop_lon,wheelchair_boarding\n1,Main St,40.70,-74.00,1\n2,Side St,40.71,-74.00,2\n3,Old St,40.72,-74.00,\n",
}


class TransitLayerTest(unittest.TestCase):
    def build(self, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "feed.zip"
            with zipfile.ZipFile(path, "w") as z:
                for name, text in FEED.items():
                    z.writestr(name, text)
            return gtfs_features([path], default_color="#123456", **kwargs)

    def test_routes_use_published_color_and_ordered_points(self):
        features = self.build()
        lines = {f["properties"]["name"]: f for f in features if f["properties"]["kind"] == "route"}
        self.assertEqual(lines["B1"]["properties"]["color"], "#00AEEF")
        self.assertEqual(lines["Harbor Line"]["properties"]["color"], "#123456")
        lats = [lat for part in lines["B1"]["geometry"]["coordinates"] for _, lat in part]
        self.assertTrue(lats == sorted(lats) or lats == sorted(lats, reverse=True))

    def test_stops_carry_accessibility_when_the_feed_states_it(self):
        ada = {f["properties"]["name"]: f["properties"].get("ada") for f in self.build() if f["properties"]["kind"] == "stop"}
        self.assertEqual(ada, {"Main St": "1", "Side St": "0", "Old St": None})

    def test_stops_included_unless_turned_off(self):
        stops = [f for f in self.build() if f["properties"]["kind"] == "stop"]
        self.assertEqual(stops[0]["properties"]["name"], "Main St")
        self.assertEqual(stops[0]["geometry"]["coordinates"], [-74.0, 40.7])
        self.assertFalse([f for f in self.build(include_stops=False) if f["properties"]["kind"] == "stop"])


if __name__ == "__main__":
    unittest.main()
