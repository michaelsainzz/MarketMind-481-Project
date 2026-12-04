"""Synthetic oracle and boundary tests for the MM-902-B calibration diagnostics.

Every number here comes from generated data. None of it describes real
NBA forecasting performance.
"""

from contextlib import redirect_stderr
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import io
import json
from math import comb, exp
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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
HOLDOUT = _season("2025-26", date(2025, 10, 21), 4)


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
    def test_perfect_calibration_reference_matches_the_binomial_oracle(self):
        # Constant 0.5 forecasts over n games: ECE = |k/n - 1/2| with k ~ Binomial(n, 1/2).
        n = 100
        expected = sum(comb(n, k) * abs(k / n - 0.5) for k in range(n + 1)) / 2 ** n
        reference = calibration.perfect_calibration_ece([0.5] * n, draws=4000)
        self.assertAlmostEqual(reference["mean"], expected, delta=0.002)
        self.assertGreaterEqual(reference["p95"], reference["mean"])
        self.assertEqual(reference, calibration.perfect_calibration_ece([0.5] * n, draws=4000))

    def test_known_ece_gap_with_identical_weeks_has_a_degenerate_interval(self):
        # Every week holds 11 home wins in 20 games (55%). The reference forecasts
        # 0.55 (ECE 0) and the candidate 0.65 (ECE 0.10), so every resample's gap is 0.10.
        labels = ([1] * 11 + [0] * 9) * 4
        weeks = [week for week in range(4) for _ in range(20)]
        rows = _scored({"candidate": [0.65] * 80, "reference": [0.55] * 80}, labels, weeks=weeks)
        errors = lambda sample: {"gap": calibration.ece([r.probabilities["candidate"] for r in sample],
                                                        [r.label for r in sample])
                                 - calibration.ece([r.probabilities["reference"] for r in sample],
                                                   [r.label for r in sample])}
        bounds = calibration.block_bootstrap(rows, errors, draws=100)
        self.assertAlmostEqual(bounds["gap"][0], 0.10, places=12)
        self.assertAlmostEqual(bounds["gap"][1], 0.10, places=12)

    def test_bootstrap_needs_two_weeks(self):
        rows = _scored({"a": [0.6] * 4}, [1, 0, 1, 0], weeks=[1, 1, 1, 1])
        with self.assertRaisesRegex(DataError, "two calendar weeks"):
            calibration.block_bootstrap(rows, lambda sample: {}, draws=5)

    def test_identical_models_have_zero_paired_delta_under_both_intervals(self):
        rng = Random(9)
        p = [rng.uniform(0.2, 0.8) for _ in range(120)]
        y = [int(rng.random() < v) for v in p]
        report = calibration.summarize(_scored({"a": p, "b": p}, y), ("a", "b"), (("a", "b"),),
                                       draws=40, perfect_draws=40)
        paired = report["paired"]["a-b"]
        self.assertEqual(paired["ece_delta"], 0.0)
        self.assertEqual(paired["ece_delta_ci_95_percentile"], [0.0, 0.0])
        self.assertEqual(paired["ece_delta_ci_95_basic"], [0.0, 0.0])
        model = report["models"]["a"]
        self.assertAlmostEqual(model["excess_ece"], model["ece"] - model["perfect_calibration_ece"]["mean"])

    def test_season_phases_recover_their_own_slopes(self):
        rng = Random(21)
        probabilities, labels, phases = [], [], []
        for phase, true_slope in enumerate((2.0, 1.0, 0.5)):
            for _ in range(6000):
                x = rng.uniform(-1.5, 1.5)
                probabilities.append(_sigmoid(x))
                labels.append(int(rng.random() < _sigmoid(true_slope * x)))
                phases.append(phase)
        report = calibration.summarize(_scored({"a": probabilities}, labels, phases=phases), ("a",), (),
                                       intervals=False, perfect_draws=5)
        slopes = [phase["slope"] for phase in report["models"]["a"]["season_phases"]]
        for slope, expected in zip(slopes, (2.0, 1.0, 0.5)):
            self.assertAlmostEqual(slope, expected, delta=0.12)

    def test_point_only_summary_has_no_intervals(self):
        p = [0.3, 0.7] * 30
        y = [0, 1, 1, 0] * 15
        report = calibration.summarize(_scored({"a": p}, y), ("a",), (), intervals=False, perfect_draws=10)
        self.assertIsNone(report["models"]["a"]["calibration_slope_ci_95"])
        self.assertIsNone(report["bootstrap"])


class GateTest(unittest.TestCase):
    def test_gate_bands_include_their_edges(self):
        self.assertTrue(calibration.calibration_gates(0.20, 1.33)["passed"])
        self.assertTrue(calibration.calibration_gates(-0.20, 0.75)["passed"])
        self.assertEqual(calibration.calibration_gates(0.21, 1.0),
                         {"intercept": False, "slope": True, "passed": False})
        self.assertEqual(calibration.calibration_gates(0.0, 1.34),
                         {"intercept": True, "slope": False, "passed": False})

    def test_global_screen_can_pass_with_local_miscalibration(self):
        # The residuals (+0.05, -0.10, +0.10, -0.05) sum to zero and are
        # orthogonal to the logits (-2, -1, 1, 2) * log(2).
        probabilities = [0.2] * 300 + [1 / 3] * 300 + [2 / 3] * 300 + [0.8] * 300
        labels = [label for wins in (75, 70, 230, 225) for label in [1] * wins + [0] * (300 - wins)]
        intercept, slope = calibration.recalibration(probabilities, labels)

        self.assertAlmostEqual(intercept, 0.0)
        self.assertAlmostEqual(slope, 1.0)
        self.assertTrue(calibration.calibration_gates(intercept, slope)["passed"])
        self.assertAlmostEqual(calibration.ece(probabilities, labels), 0.075)

    def test_operating_characteristics_separate_calibrated_from_miscalibrated(self):
        rng = Random(31)
        probabilities = [_sigmoid(rng.uniform(-1.5, 1.5)) for _ in range(2000)]
        results = calibration.gate_operating_characteristics(
            probabilities, scenarios=((0.0, 1.0), (0.0, 2.0), (0.6, 1.0)), simulations=40)
        calibrated, steep, shifted = results
        self.assertGreaterEqual(calibrated["pass_rate_passed"], 0.9)
        self.assertLessEqual(steep["pass_rate_slope"], 0.1)
        self.assertLessEqual(shifted["pass_rate_intercept"], 0.1)
        self.assertEqual(results, calibration.gate_operating_characteristics(
            probabilities, scenarios=((0.0, 1.0), (0.0, 2.0), (0.6, 1.0)), simulations=40))


class ChangeRuleTest(unittest.TestCase):
    BASE = {"brier": 0.2100, "log_loss": 0.6100,
            "folds": {"a": {"brier": 0.2110}, "b": {"brier": 0.2090}}}

    def _candidate(self, brier, log_loss=0.6100, folds=(0.2100, 0.2080)):
        return {"brier": brier, "log_loss": log_loss, "folds": {"a": {"brier": folds[0]}, "b": {"brier": folds[1]}}}

    def test_exact_threshold_and_equal_log_loss_pass(self):
        result = calibration.change_justified(self.BASE, self._candidate(0.2090), minimum_gain=0.0010)
        self.assertAlmostEqual(result["pooled_brier_gain"], 0.0010)
        self.assertTrue(result["justified"])

    def test_gain_below_threshold_fails(self):
        result = calibration.change_justified(self.BASE, self._candidate(0.20905))
        self.assertEqual(result["rule"], {"brier_gain": False, "every_fold": True, "log_loss": True})
        self.assertFalse(result["justified"])

    def test_a_fold_that_only_ties_fails(self):
        result = calibration.change_justified(self.BASE, self._candidate(0.2080, folds=(0.2110, 0.2050)))
        self.assertFalse(result["rule"]["every_fold"])
        self.assertFalse(result["justified"])

    def test_worse_log_loss_fails(self):
        result = calibration.change_justified(self.BASE, self._candidate(0.2080, log_loss=0.6101))
        self.assertFalse(result["rule"]["log_loss"])


class PenaltySelectionTest(unittest.TestCase):
    def test_ties_select_the_stronger_penalty_and_empty_grids_fail(self):
        constant = SimpleNamespace(predict=lambda row: 0.5)
        with patch.object(calibration, "fit", return_value=constant):
            penalty, _ = calibration._out_of_sample(SYNTHETIC, lambda row: (0.0,), (0.001, 0.1, 0.01))
        self.assertEqual(penalty, 0.1)
        with self.assertRaisesRegex(DataError, "must not be empty"):
            calibration._out_of_sample(SYNTHETIC, lambda row: (0.0,), ())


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
            report = calibration.development(Path("unused"), Path("unused"), draws=20, perfect_draws=20,
                                             gate_simulations=10)
        return report, [call.args[1] for call in load.call_args_list]

    def test_reads_only_development_seasons_and_is_deterministic(self):
        first, seasons = self._run()
        second, _ = self._run()
        self.assertEqual(seasons, list(mm902.DEVELOPMENT))
        self.assertFalse(first["holdout_decoded"])
        self.assertEqual(first["protocol_version"], "mm-902-b-calibration-v2")
        self.assertEqual(calibration._encoded(first), calibration._encoded(second))
        self.assertEqual(first["pooled_out_of_sample"]["games"], 140)
        self.assertEqual(set(first["feature_ablations"]), set(calibration.ABLATIONS))
        self.assertEqual(first["imputed_rolling_rows"][calibration.FULL]["games"], 16)
        candidates = first["season_phase_candidates"]["results"]
        self.assertEqual({name: row["added_after_review"] for name, row in candidates.items()}, {
            "phase-early-elo": False, "phase-linear-elo": False,
            "missing-indicator": True, "elo-signed-square": True,
        })
        self.assertEqual(len(first["gate_operating_characteristics"]["results"]),
                         len(calibration.GATE_SCENARIOS))
        self.assertEqual(first["gate_operating_characteristics"]["results"][0]["games"], 70)

    def test_rejects_a_penalty_that_differs_from_the_frozen_selection(self):
        with self.assertRaisesRegex(DataError, "did not reproduce"):
            self._run(dict.fromkeys(mm902.FEATURES, 0.1))


class ReanalysisTest(unittest.TestCase):
    """End-to-end reanalysis against a synthetic stand-in for the published MM-902 run."""

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.models = {
            calibration.ELO: lambda row: row.values["elo_home_win_probability"],
            calibration.FITTED: lambda row: _sigmoid(0.2 + 0.9 * row.values["elo_home_log_odds"]),
            calibration.FIVE: lambda row: _sigmoid(0.15 + 1.0 * row.values["elo_home_log_odds"]),
            calibration.FULL: lambda row: _sigmoid(0.1 + 1.1 * row.values["elo_home_log_odds"]),
        }

    def _write(self, *, ece_offset=0.0, cutoff_shift=timedelta(0), drop=None):
        lines = []
        for model, predict in self.models.items():
            if model == drop:
                continue
            for index, row in enumerate(HOLDOUT):
                cutoff = row.cutoff + (cutoff_shift if index == 0 else timedelta(0))
                lines.append(json.dumps({"game_id": row.game.game_id, "cutoff": cutoff.isoformat(),
                                         "model_version": model,
                                         "home_win_probability": str(predict(row))}).encode())
        forecasts = b"\n".join(lines) + b"\n"
        labels = [mm902._label(row) for row in HOLDOUT]
        reports = {model: {"calibration": {"ece": calibration.ece([predict(r) for r in HOLDOUT], labels)
                                           + (ece_offset if model == calibration.FULL else 0.0)}}
                   for model, predict in self.models.items()}
        report = json.dumps({"freeze_id": calibration.MM902_FREEZE_ID,
                             "forecasts_sha256": sha256(forecasts).hexdigest(), "reports": reports,
                             "promotion_criteria_met": {"calibration": False}, "pilot_gate_passed": False}).encode()
        (self.folder / "forecasts.jsonl").write_bytes(forecasts)
        (self.folder / "holdout.json").write_bytes(report)
        return sha256(forecasts).hexdigest(), sha256(report).hexdigest()

    def _reanalyze(self, forecast_hash, report_hash):
        def loader(bundle, season, *, expected_dataset_id):
            self.assertEqual(season, mm902.HOLDOUT)
            return HOLDOUT

        with patch.object(calibration, "MM902_FORECASTS_SHA256", forecast_hash), \
                patch.object(calibration, "MM902_REPORT_SHA256", report_hash), \
                patch.object(calibration, "_frozen_penalties",
                             return_value=({"freeze_id": calibration.MM902_FREEZE_ID}, {})), \
                patch.object(calibration, "load_season", side_effect=loader):
            return calibration.reanalyze(Path("unused"), Path("unused"), self.folder / "holdout.json",
                                         self.folder / "forecasts.jsonl", draws=20, perfect_draws=20)

    def test_reproduces_the_published_run_and_labels_the_result_post_hoc(self):
        report = self._reanalyze(*self._write())
        self.assertTrue(report["post_hoc"])
        self.assertFalse(report["used_for_model_selection"])
        self.assertTrue(report["published_ece_reproduced"])
        self.assertEqual(report["published_promotion_criteria_unchanged"], {"calibration": False})
        self.assertEqual(report["summary"]["games"], len(HOLDOUT))
        self.assertEqual(set(report["v2_gates_applied_post_hoc"]), set(calibration.ANALYZED))

    def test_refuses_when_the_published_ece_does_not_reproduce(self):
        with self.assertRaisesRegex(DataError, "does not reproduce"):
            self._reanalyze(*self._write(ece_offset=1e-9))

    def test_refuses_a_forecast_with_a_different_cutoff(self):
        with self.assertRaisesRegex(DataError, "cutoff does not match"):
            self._reanalyze(*self._write(cutoff_shift=timedelta(minutes=1)))

    def test_refuses_when_a_model_is_missing(self):
        with self.assertRaisesRegex(DataError, "lack nba-logistic-five-v1"):
            self._reanalyze(*self._write(drop=calibration.FIVE))

    def test_refuses_an_edited_report_before_loading_the_holdout(self):
        forecast_hash, _ = self._write()
        with patch.object(calibration, "load_season") as load:
            with self.assertRaisesRegex(DataError, "published MM-902 report hash"):
                self._reanalyze(forecast_hash, "0" * 64)
            load.assert_not_called()

    def test_refuses_edited_forecast_bytes_before_loading_the_holdout(self):
        hashes = self._write()
        path = self.folder / "forecasts.jsonl"
        path.write_bytes(path.read_bytes().replace(b"0.", b"0.9", 1))
        with patch.object(calibration, "load_season") as load:
            with self.assertRaisesRegex(DataError, "published MM-902 holdout hash"):
                self._reanalyze(*hashes)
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
