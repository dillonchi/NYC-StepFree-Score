"""Run from the project root: python -m unittest discover -s tests"""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from src.pipeline.scoring_engine import (
    CATEGORIES,
    MODES,
    SERVICE_TIERS,
    ScoreParams,
    ScoringData,
    run_sensitivity_loop,
    score_intersections,
    score_intersections_and_aggregate,
    summarize,
    transit_credit,
)

# Most expectations below are written for a 70 / 20 / 10 split with every mode counted fully.
SPLIT = {"w_ramp": 70, "w_bus": 20, "w_subway": 10, "m_ferry": 100}
NEAREST = {
    "bus": "nearest_bus_m", "subway": "nearest_ada_subway_m",
    "rail": "nearest_accessible_rail_m", "ferry": "nearest_ferry_m",
}


def with_service(frame: pd.DataFrame) -> pd.DataFrame:
    """Give every stop full service, so each tier's distance is the mode's nearest stop."""
    for mode in MODES:
        for tier in range(len(SERVICE_TIERS)):
            frame[f"{mode}_t{tier}_m"] = frame[NEAREST[mode]]
    return frame


def set_bus(data: ScoringData, meters) -> None:
    data.service["bus"] = [np.asarray(meters, dtype=float)] * len(SERVICE_TIERS)


def toy_data() -> ScoringData:
    """Cell A holds three intersections, cell B holds none."""
    frame = pd.DataFrame({
        "h3_index": ["A", "A", "A"],
        "ramp_count": [8, 4, 2],
        "corner_count": [4, 4, 4],
        "nearest_intersection_m": [90.0, 90.0, 90.0],
        "nearest_bus_m": [50.0, 200.0, 500.0],
        "nearest_non_ada_subway_m": [1000.0, 1000.0, 100.0],
        "nearest_ada_subway_m": [9000.0] * 3,
        "nearest_accessible_rail_m": [9000.0] * 3,
        "nearest_ferry_m": [9000.0] * 3,
        "lat": [40.7, 40.7, 40.7],
        "lon": [-74.0, -74.0, -74.0],
    })
    return ScoringData(with_service(frame), ["A", "B"], ["Manhattan", "Queens"])


class ScoringTest(unittest.TestCase):
    # 100 is best. The three intersections lose 0, 70*0.5 + 20/7 (200 m is 25 m past a
    # 175 m reach) and 70*0.75 + 20 + 10 = 82.5 points.
    def test_mean_max_and_p75(self):
        data = toy_data()
        for mode, expected in [("mean", 59.881), ("max", 17.5), ("p75", 39.821)]:
            result = score_intersections_and_aggregate(ScoreParams(**SPLIT, agg_mode=mode), data)
            self.assertAlmostEqual(result["score"][0], expected, places=2, msg=mode)
            parts = result["ramp_pts"][0] + result["transit_pts"][0] + result["subway_pts"][0]
            self.assertAlmostEqual(parts, result["score"][0], places=6, msg=mode)
            self.assertEqual(result["worst_score"][0], 17.5)

    def test_empty_cell_is_not_scored(self):
        result = score_intersections_and_aggregate(ScoreParams(**SPLIT), toy_data())
        self.assertEqual(result["count"][1], 0)
        self.assertEqual(CATEGORIES[result["category"][1]], "Not Scored")
        self.assertTrue(np.isfinite(result["score"]).all())

    def test_weights_normalise_to_100(self):
        data = toy_data()
        small = score_intersections_and_aggregate(ScoreParams(w_ramp=7, w_bus=2, w_subway=1), data)
        base = score_intersections_and_aggregate(ScoreParams(**SPLIT), data)
        np.testing.assert_allclose(small["score"], base["score"])

    def test_all_zero_weights_take_nothing_away(self):
        result = score_intersections_and_aggregate(ScoreParams(w_ramp=0, w_bus=0, w_subway=0), toy_data())
        self.assertEqual(result["score"][0], 100.0)

    def test_best_cell_scores_100_and_is_low_barrier(self):
        data = toy_data()
        data.ramps = np.full_like(data.ramps, 8)
        set_bus(data, [10.0] * 3)
        data.subway_m = np.full_like(data.subway_m, 5000.0)
        result = score_intersections_and_aggregate(ScoreParams(**SPLIT), data)
        self.assertEqual(result["score"][0], 100.0)
        self.assertEqual(CATEGORIES[result["category"][0]], "Low Barrier")

    def test_radius_changes_bus_points(self):
        result = score_intersections_and_aggregate(ScoreParams(**SPLIT, bus_radius_m=400), toy_data())
        self.assertAlmostEqual(result["transit_pts"][0], 20 - 20 * 0.25 / 3, places=6)

    def test_transit_penalty_grows_from_reach_to_twice_reach(self):
        data = toy_data()
        set_bus(data, [175.0, 262.5, 900.0])
        points = score_intersections(ScoreParams(**SPLIT), data)[2]
        np.testing.assert_allclose(points, [0.0, 10.0, 20.0])

    def test_cell_distances_report_closest_and_farthest(self):
        distances = toy_data().cell_distances(0)
        self.assertEqual(distances["bus"], [50.0, 500.0])
        self.assertEqual(distances["non_ada_subway"], [100.0, 1000.0])
        self.assertIsNone(toy_data().cell_distances(1))

    def test_any_step_free_option_in_reach_removes_the_penalty(self):
        # Intersections two and three are beyond 175 m of a bus stop.
        for column in ["nearest_ada_subway_m", "nearest_accessible_rail_m", "nearest_ferry_m"]:
            data_frame = pd.DataFrame({
                "h3_index": ["A"] * 3,
                "ramp_count": [8] * 3,
                "corner_count": [4] * 3,
                "nearest_intersection_m": [90.0] * 3,
                "nearest_bus_m": [50.0, 200.0, 500.0],
                "nearest_non_ada_subway_m": [1000.0] * 3,
                "nearest_ada_subway_m": [9000.0] * 3,
                "nearest_accessible_rail_m": [9000.0] * 3,
                "nearest_ferry_m": [9000.0] * 3,
                "lat": [40.7] * 3,
                "lon": [-74.0] * 3,
            })
            data_frame[column] = [9000.0, 175.0, 9000.0]  # exactly at the limit counts
            data = ScoringData(with_service(data_frame), ["A"], ["Queens"])
            result = score_intersections_and_aggregate(ScoreParams(**SPLIT), data)
            self.assertEqual(result["no_transit_count"].tolist(), [1], msg=column)
            self.assertAlmostEqual(result["transit_pts"][0], 20 - 20 / 3, places=6, msg=column)

    def test_isolated_two_corner_crossing_expects_two_ramps(self):
        frame = pd.DataFrame({
            "h3_index": ["A", "B", "C", "D"],
            "ramp_count": [2, 2, 2, 4],
            "corner_count": [2, 2, 1, 2],
            "nearest_intersection_m": [80.0, 35.0, 80.0, 80.0],  # B has a close neighbour
            "nearest_bus_m": [50.0] * 4,
            "nearest_non_ada_subway_m": [1000.0] * 4,
            "nearest_ada_subway_m": [9000.0] * 4,
            "nearest_accessible_rail_m": [9000.0] * 4,
            "nearest_ferry_m": [9000.0] * 4,
            "lat": [40.7] * 4,
            "lon": [-74.0] * 4,
        })
        data = ScoringData(with_service(frame), list("ABCD"), ["Queens"] * 4)
        result = score_intersections_and_aggregate(ScoreParams(**SPLIT), data)
        np.testing.assert_allclose(result["ramp_pts"], [70.0, 17.5, 17.5, 35.0])
        self.assertEqual(result["midblock_count"].tolist(), [1, 0, 0, 0])
        one = score_intersections_and_aggregate(ScoreParams(**SPLIT, target_ramps=1), data)
        self.assertEqual(one["ramp_pts"][0], 70.0)

    def test_counts_intersections_behind_each_penalty(self):
        result = score_intersections_and_aggregate(ScoreParams(**SPLIT), toy_data())
        self.assertEqual(result["short_transit_count"].tolist(), [2, 0])
        self.assertEqual(result["no_transit_count"].tolist(), [1, 0])
        self.assertEqual(result["subway_near_count"].tolist(), [1, 0])

    def test_each_mode_counts_for_its_share(self):
        data = toy_data()
        set_bus(data, [9000.0] * 3)
        data.service["ferry"] = [np.array([10.0] * 3)] * len(SERVICE_TIERS)
        params = {"w_ramp": 0, "w_bus": 100, "w_subway": 0}
        self.assertEqual(score_intersections_and_aggregate(ScoreParams(**params), data)["score"][0], 25.0)
        off = score_intersections_and_aggregate(ScoreParams(**params, m_ferry=0), data)
        self.assertEqual(off["score"][0], 0.0)
        self.assertEqual(off["no_transit_count"][0], 3)

    def test_best_single_option_wins_rather_than_adding_up(self):
        data = toy_data()  # bus within reach of the first intersection
        data.service["ferry"] = [np.array([10.0] * 3)] * len(SERVICE_TIERS)
        credit = transit_credit(ScoreParams(), data)
        self.assertEqual(credit[0], 1.0)

    def test_rare_service_earns_less_and_a_farther_frequent_stop_can_win(self):
        data = toy_data()
        near, far = np.full(3, 10.0), np.full(3, 200.0)
        # An hourly stop next door, and a stop every 10 minutes just past reach.
        data.service["bus"] = [far] * 5 + [near, near]
        self.assertAlmostEqual(transit_credit(ScoreParams(), data)[0], 1 - 25 / 175)
        data.service["bus"] = [np.full(3, 9000.0)] * 5 + [near, near]
        self.assertAlmostEqual(transit_credit(ScoreParams(), data)[0], 1 / 6)
        self.assertEqual(transit_credit(ScoreParams(freq_weight=0), data)[0], 1.0)

    def test_every_weight_can_be_zero(self):
        zero = {k: 0 for k in ["w_ramp", "w_bus", "w_subway", "m_bus", "m_subway", "m_rail", "m_ferry", "freq_weight"]}
        self.assertEqual(score_intersections_and_aggregate(ScoreParams(**zero), toy_data())["score"][0], 100.0)

    def test_thresholds_can_be_zero(self):
        data = toy_data()
        no_reach = score_intersections_and_aggregate(ScoreParams(**SPLIT, bus_radius_m=0, subway_radius_m=0), data)
        self.assertEqual(no_reach["transit_pts"][0], 0.0)
        self.assertEqual(no_reach["subway_pts"][0], 10.0)
        none_expected = score_intersections_and_aggregate(ScoreParams(**SPLIT, target_ramps=0), data)
        self.assertEqual(none_expected["ramp_pts"][0], 70.0)

    def test_hidden_places_leave_the_totals(self):
        data = toy_data()
        data.shares["park"] = np.array([40.0, 0.0])
        data.shares["cemetery"] = np.array([20.0, 0.0])
        hidden = lambda **k: score_intersections_and_aggregate(ScoreParams(**k), data)["hidden"].tolist()
        self.assertEqual(hidden(), [0, 0])  # nothing ticked
        self.assertEqual(hidden(hide_park=True), [0, 0])  # 40% is under the default 50%
        self.assertEqual(hidden(hide_park=True, hide_cemetery=True), [1, 0])  # together 60%
        self.assertEqual(hidden(hide_park=True, hide_share=0), [1, 0])  # untouched cells stay
        totals = summarize(score_intersections_and_aggregate(ScoreParams(hide_park=True, hide_share=40), data))
        self.assertEqual((totals["scored_cell_count"], totals["intersection_count"], totals["hidden_cell_count"]), (0, 0, 1))

    def test_sweep_writes_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "sweep.json"
            report = run_sensitivity_loop(data=toy_data(), out_path=out)
            self.assertEqual(len(report["iterations"]), 6)
            self.assertEqual(json.loads(out.read_text())["iterations"][1]["flipped_cell_count"], 0)
            self.assertTrue(out.with_suffix(".csv").exists())


if __name__ == "__main__":
    unittest.main()
