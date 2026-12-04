"""Synthetic oracle and boundary tests for the MM-902-B calibration diagnostics.

Every number here comes from generated data. None of it describes real
NBA forecasting performance.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import io
from math import exp, log
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from contextlib import redirect_stderr

from marketmind_dashboard import statistical_calibration as calibration
from marketmind_dashboard import statistical_experiment as mm902
from marketmind_dashboard.evaluation import Outcome
from marketmind_dashboard.forecast_evaluation import evaluate_forecasts
from marketmind_dashboard.models import DataError, Forecast
from marketmind_dashboard.statistical_calibration import Scored


def _sigmoid(value):
    return 1 / (1 + exp(-value))


def _season(name, start, seed, games=70):
    """Deterministic synthetic season whose truth is logit P(home) = 0.2 + x."""
    rng = Random(seed)
    rows = []
    for index in range(games):
        day = start + timedelta(days=index)
        cutoff = datetime(day.year, day.month, day.day, 23, tzinfo=timezone.utc)
        x = rng.uniform(-1.5, 1.5)
        home_win = rng.random() < _sigmoid(0.2 + x)
        early = index < 8
        values = {
            "elo_home_win_probability": _sigmoid(x),
            "elo_home_log_odds": x,
            "point_diff_diff_5": None if early else 4 * x + rng.gauss(0, 2),
            "win_rate_diff_5": None if early else max(-1.0, min(1.0, x / 2 + rng.gauss(0, 0.2))),
            "point_diff_diff_10": None if early else 4 * x + rng.gauss(0, 1.5),
            "win_rate_diff_10": None if early else max(-1.0, min(1.0, x / 2 + rng.gauss(0, 0.15))),
        }
        rows.append(SimpleNamespace(
            game=SimpleNamespace(game_id=f"{name}:{index}", schedule_date=day),
            cutoff=cutoff, season=name, values=values,
            outcome=SimpleNamespace(home_code="BOS", winner_code="BOS" if home_win else "NYK"),
        ))
    return rows


SYNTHETIC = {
    "2021-22": _season("2021-22", date(2021, 10, 19), 1),
    "2023-24": _season("2023-24", date(2023, 10, 24), 2),
    "2024-25": _season("2024-25", date(2024, 10, 22), 3),
}


def _scored(probabilities, labels, *, weeks=None, phases=None):
    return [
        Scored((2024, weeks[i] if weeks else 40 + i % 5), phases[i] if phases else i % 3, label,
               {name: values[i] for name, values in probabilities.items()})
        for i, label in enumerate(labels)
    ]


class EceTest(unittest.TestCase):
    def test_hand_calculated_oracle(self):
        # Bins: [0.05] gap 0.05; [0.15, 0.15] mean 0.15 vs 0.5 gap 0.35 x2; [0.95] gap 0.05.
        self.assertAlmostEqual(calibration.ece([0.05, 0.15, 0.15, 0.95], [0, 1, 0, 1]), 0.2)

    def test_matches_mm_902_a_evaluator(self):
        rng = Random(7)
        probabilities = [round(rng.random(), 3) for _ in range(300)] + [0.0, 0.1, 0.3, 0.7, 1.0]
        labels = [int(rng.random() < p) for p in probabilities]
        cutoff = datetime(2025, 1, 1, tzinfo=timezone.utc)
        forecasts = [Forecast(str(i), cutoff, Decimal(str(p)), Decimal(1) - Decimal(str(p)), "synthetic")
                     for i, p in enumerate(probabilities)]
        outcomes = {str(i): Outcome(str(i), "NYK", "BOS", "BOS" if y else "NYK", 100 + (not y), 100 + y)
                    for i, y in enumerate(labels)}
        report = evaluate_forecasts(forecasts, outcomes, expected_games=list(outcomes),
                                    enforce_pregame_cutoff=False)
        self.assertAlmostEqual(calibration.ece(probabilities, labels), report.calibration.ece, places=12)

    def test_rejects_mismatched_input(self):
        with self.assertRaises(DataError):
            calibration.ece([0.5], [])


class RecalibrationTest(unittest.TestCase):
    def test_recovers_known_intercept_and_slope(self):
        rng = Random(11)
        logits = [rng.uniform(-2, 2) for _ in range(20000)]
        labels = [int(rng.random() < _sigmoid(0.3 + 1.5 * x)) for x in logits]
        intercept, slope = calibration.recalibration([_sigmoid(x) for x in logits], labels)
        self.assertAlmostEqual(intercept, 0.3, delta=0.06)
        self.assertAlmostEqual(slope, 1.5, delta=0.08)

    def test_calibrated_forecasts_give_zero_and_one(self):
        rng = Random(12)
        probabilities = [rng.uniform(0.2, 0.8) for _ in range(20000)]
        labels = [int(rng.random() < p) for p in probabilities]
        intercept, slope = calibration.recalibration(probabilities, labels)
        self.assertAlmostEqual(intercept, 0.0, delta=0.05)
        self.assertAlmostEqual(slope, 1.0, delta=0.1)

    def test_constant_forecasts_have_no_slope(self):
        with self.assertRaisesRegex(DataError, "vary"):
            calibration.recalibration([0.5] * 10, [0, 1] * 5)


class NoiseAndBootstrapTest(unittest.TestCase):
    def test_perfect_calibration_reference_is_deterministic_and_shrinks_with_n(self):
        rng = Random(5)
        small = [rng.uniform(0.3, 0.7) for _ in range(200)]
        large = [rng.uniform(0.3, 0.7) for _ in range(4000)]
        first = calibration.perfect_calibration_ece(small, draws=200)
        self.assertEqual(first, calibration.perfect_calibration_ece(small, draws=200))
        self.assertGreaterEqual(first["p95"], first["mean"])
        self.assertGreater(first["mean"], calibration.perfect_calibration_ece(large, draws=200)["mean"])

    def test_bootstrap_collapses_for_a_constant_statistic(self):
        rows = _scored({"a": [0.6] * 10}, [1, 0] * 5)
        bounds = calibration.block_bootstrap(rows, lambda sample: {"k": 0.25}, draws=50)
        self.assertEqual(bounds["k"], [0.25, 0.25])

    def test_bootstrap_needs_two_weeks(self):
        rows = _scored({"a": [0.6] * 4}, [1, 0, 1, 0], weeks=[1, 1, 1, 1])
        with self.assertRaisesRegex(DataError, "two calendar weeks"):
            calibration.block_bootstrap(rows, lambda sample: {}, draws=5)

    def test_identical_models_have_zero_paired_delta(self):
        rng = Random(9)
        p = [rng.uniform(0.2, 0.8) for _ in range(120)]
        y = [int(rng.random() < v) for v in p]
        report = calibration.summarize(_scored({"a": p, "b": p}, y), ("a", "b"), (("a", "b"),),
                                       draws=40, perfect_draws=40)
        self.assertEqual(report["paired"]["a-b"]["ece_delta"], 0.0)
        self.assertEqual(report["paired"]["a-b"]["ece_delta_ci_95"], [0.0, 0.0])
        self.assertEqual([phase["phase"] for phase in report["models"]["a"]["season_phases"]], [0, 1, 2])
        self.assertEqual(sum(phase["games"] for phase in report["models"]["a"]["season_phases"]), 120)

    def test_point_only_summary_has_no_intervals(self):
        p = [0.3, 0.7] * 30
        y = [0, 1, 1, 0] * 15
        report = calibration.summarize(_scored({"a": p}, y), ("a",), (), intervals=False, perfect_draws=10)
        self.assertIsNone(report["models"]["a"]["calibration_slope_ci_95"])
        self.assertIsNone(report["bootstrap"])


class DevelopmentBoundaryTest(unittest.TestCase):
    def _run(self, penalties=None):
        def loader(bundle, season, *, expected_dataset_id):
            self.assertEqual(expected_dataset_id, mm902.DATASET_ID)
            self.assertNotEqual(season, mm902.HOLDOUT, "development must not decode the holdout")
            return SYNTHETIC[season]

        frozen = {"freeze_id": calibration.MM902_FREEZE_ID}
        selected = penalties or dict.fromkeys(mm902.FEATURES, 0.001)
        with patch.object(calibration, "load_season", side_effect=loader) as load, \
                patch.object(calibration, "_frozen_penalties", return_value=(frozen, selected)), \
                patch.object(mm902, "PENALTIES", (0.001,)):
            report = calibration.development(Path("unused"), Path("unused"), draws=20, perfect_draws=20)
        return report, [call.args[1] for call in load.call_args_list]

    def test_reads_only_development_seasons_and_is_deterministic(self):
        first, seasons = self._run()
        second, _ = self._run()
        self.assertEqual(seasons, list(mm902.DEVELOPMENT))
        self.assertFalse(first["holdout_decoded"])
        self.assertEqual(calibration._encoded(first), calibration._encoded(second))
        self.assertEqual(first["pooled_out_of_sample"]["games"], 140)
        self.assertEqual(set(first["feature_ablations"]), set(calibration.ABLATIONS))
        self.assertEqual(first["imputed_rolling_rows"][calibration.FULL]["games"], 16)
        for result in first["season_phase_candidates"]["results"].values():
            self.assertEqual(result["justified"], all(result["rule"].values()))

    def test_rejects_a_penalty_that_differs_from_the_frozen_selection(self):
        with self.assertRaisesRegex(DataError, "did not reproduce"):
            self._run(dict.fromkeys(mm902.FEATURES, 0.1))


class ReanalysisBoundaryTest(unittest.TestCase):
    def test_wrong_forecast_bytes_are_rejected_before_the_holdout_loads(self):
        with TemporaryDirectory() as tmp:
            report, forecasts = Path(tmp) / "holdout.json", Path(tmp) / "forecasts.jsonl"
            report.write_text('{"freeze_id": "%s", "forecasts_sha256": "%s"}'
                              % (calibration.MM902_FREEZE_ID, calibration.MM902_FORECASTS_SHA256))
            forecasts.write_text('{"tampered": true}\n')
            frozen = ({"freeze_id": calibration.MM902_FREEZE_ID}, {})
            with patch.object(calibration, "_frozen_penalties", return_value=frozen), \
                    patch.object(calibration, "load_season") as load:
                with self.assertRaisesRegex(DataError, "published MM-902 holdout hash"):
                    calibration.reanalyze(Path("unused"), Path("unused"), report, forecasts)
                load.assert_not_called()

    def test_report_from_another_run_is_rejected(self):
        with TemporaryDirectory() as tmp:
            report = Path(tmp) / "holdout.json"
            report.write_text('{"freeze_id": "other", "forecasts_sha256": "other"}')
            frozen = ({"freeze_id": calibration.MM902_FREEZE_ID}, {})
            with patch.object(calibration, "_frozen_penalties", return_value=frozen), \
                    patch.object(calibration, "load_season") as load:
                with self.assertRaisesRegex(DataError, "does not belong"):
                    calibration.reanalyze(Path("unused"), Path("unused"), report, Path("unused"))
                load.assert_not_called()

    def test_frozen_artifact_must_be_the_published_freeze(self):
        with patch.object(mm902, "_read_frozen", return_value=({"freeze_id": "other"}, {})):
            with self.assertRaisesRegex(DataError, "published MM-902 freeze"):
                calibration._frozen_penalties(Path("unused"))


class CommandTest(unittest.TestCase):
    def test_refuses_an_existing_output_directory(self):
        with TemporaryDirectory() as tmp:
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = calibration.main(["development", "--bundle", tmp, "--frozen", tmp, "--output", tmp])
            self.assertEqual(code, 1)
            self.assertIn("new output directory", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
