"""Unit and integration tests for MM-902-A statistical forecast evaluation.

All scenarios and game records in this module are synthetic test fixtures used
to verify deterministic validation, scoring, coverage accounting, and paired
comparison mechanics; they make no claim of predictive or market superiority.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import math
import random
import statistics
import unittest

from marketmind_dashboard import elo, nba
from marketmind_dashboard.evaluation import Outcome, outcomes_from_games
from marketmind_dashboard.forecast_evaluation import (
    DEFAULT_BOOTSTRAP_SEED,
    DEFAULT_CONFIDENCE_LEVEL,
    DEFAULT_LOG_LOSS_EPS,
    DEFAULT_MIN_BIN_COUNT,
    DEFAULT_N_BINS,
    PROB_SUM_TOLERANCE,
    UNCERTAINTY_ASSUMPTIONS,
    align_paired_forecasts,
    compare_forecasts,
    compare_formal_experiments,
    evaluate_forecasts,
    evaluate_formal_experiment,
    validate_forecast,
    validate_probability,
)
from marketmind_dashboard.models import (
    DataError,
    Forecast,
    Game,
    NBA_FINAL,
    NBA_SCHEDULED,
    Source,
    Team,
)


UTC = timezone.utc
BASE_DATE = date(2026, 12, 1)
BASE_TIPOFF = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
BASE_CUTOFF = BASE_TIPOFF - timedelta(hours=2)
SRC = Source("https://example.invalid/nba/schedule.json", BASE_CUTOFF)


def _team(code: str, city: str = "City", name: str = "Team") -> Team:
    return Team(code=code, city=city, name=name)


def _game(
    game_id: str,
    away: str = "BOS",
    home: str = "LAL",
    *,
    tipoff: datetime = BASE_TIPOFF,
    schedule_date: date = BASE_DATE,
    status: int = NBA_SCHEDULED,
    away_score: int | None = None,
    home_score: int | None = None,
) -> Game:
    return Game(
        game_id=game_id,
        schedule_date=schedule_date,
        tipoff=tipoff,
        status=status,
        status_text="Scheduled" if status == NBA_SCHEDULED else "Final",
        home=_team(home, "HomeCity", home),
        away=_team(away, "AwayCity", away),
        home_score=home_score,
        away_score=away_score,
        source=SRC,
    )


def _forecast(
    game_id: str,
    p_home: str | Decimal,
    *,
    p_away: str | Decimal | None = None,
    cutoff: datetime = BASE_CUTOFF,
    model_version: str = "model-a",
) -> Forecast:
    home = Decimal(p_home) if not isinstance(p_home, Decimal) else p_home
    away = (Decimal(1) - home) if p_away is None else (
        Decimal(p_away) if not isinstance(p_away, Decimal) else p_away
    )
    return Forecast(
        game_id=game_id,
        cutoff=cutoff,
        home_win_probability=home,
        away_win_probability=away,
        model_version=model_version,
        source=SRC,
    )


def _outcome(
    game_id: str,
    away: str = "BOS",
    home: str = "LAL",
    *,
    home_won: bool = True,
) -> Outcome:
    away_score, home_score = (100, 110) if home_won else (112, 104)
    winner = home if home_won else away
    return Outcome(
        game_id=game_id,
        away_code=away,
        home_code=home,
        winner_code=winner,
        away_score=away_score,
        home_score=home_score,
    )


class OracleEvaluationTests(unittest.TestCase):
    def test_case_1_perfect_forecasts(self):
        forecasts = [
            _forecast("G1", "1.0"),
            _forecast("G2", "0.0"),
        ]
        outcomes = {
            "G1": _outcome("G1", home_won=True),
            "G2": _outcome("G2", home_won=False),
        }
        report = evaluate_forecasts(forecasts, outcomes)

        self.assertEqual(report.model_version, "model-a")
        self.assertEqual(report.coverage.evaluated_games, 2)
        self.assertEqual(report.accuracy, 1.0)
        self.assertEqual(report.accuracy_correct, 2)
        self.assertEqual(report.accuracy_games, 2)
        self.assertEqual(report.ties_excluded, 0)
        self.assertAlmostEqual(report.brier_score, 0.0, places=15)
        self.assertAlmostEqual(report.log_loss, -math.log(1.0 - DEFAULT_LOG_LOSS_EPS), places=15)
        self.assertAlmostEqual(report.calibration.ece, 0.0, places=15)
        self.assertAlmostEqual(report.calibration.mce, 0.0, places=15)
        self.assertAlmostEqual(report.calibration.calibration_bias, 0.0, places=15)
        self.assertEqual(report.calibration.non_empty_bins, 2)
        self.assertEqual(report.calibration.sparse_bins, 2)

        bin0 = report.calibration.bins[0]
        self.assertEqual((bin0.lower, bin0.upper, bin0.upper_inclusive, bin0.count), (0.0, 0.1, False, 1))
        self.assertAlmostEqual(bin0.mean_predicted, 0.0, places=15)
        self.assertAlmostEqual(bin0.empirical_rate, 0.0, places=15)

        bin9 = report.calibration.bins[9]
        self.assertEqual((bin9.lower, bin9.upper, bin9.upper_inclusive, bin9.count), (0.9, 1.0, True, 1))
        self.assertAlmostEqual(bin9.mean_predicted, 1.0, places=15)
        self.assertAlmostEqual(bin9.empirical_rate, 1.0, places=15)

    def test_case_2_incorrect_forecasts(self):
        forecasts = [
            _forecast("G1", "0.2"),
            _forecast("G2", "0.8"),
        ]
        outcomes = {
            "G1": _outcome("G1", home_won=True),
            "G2": _outcome("G2", home_won=False),
        }
        report = evaluate_forecasts(forecasts, outcomes)

        self.assertEqual(report.accuracy, 0.0)
        self.assertEqual(report.accuracy_correct, 0)
        self.assertEqual(report.accuracy_games, 2)
        self.assertAlmostEqual(report.brier_score, 0.64, places=15)
        self.assertAlmostEqual(report.log_loss, -math.log(0.2), places=15)
        self.assertAlmostEqual(report.calibration.calibration_bias, 0.0, places=15)
        self.assertAlmostEqual(report.calibration.ece, 0.8, places=15)
        self.assertAlmostEqual(report.calibration.mce, 0.8, places=15)
        self.assertAlmostEqual(report.calibration.bins[2].signed_bias, -0.8, places=15)
        self.assertAlmostEqual(report.calibration.bins[8].signed_bias, 0.8, places=15)

    def test_case_3_extreme_clipping(self):
        forecasts = [
            _forecast("G1", "0.0"),
            _forecast("G2", "1.0"),
        ]
        outcomes = {
            "G1": _outcome("G1", home_won=True),
            "G2": _outcome("G2", home_won=False),
        }
        default_report = evaluate_forecasts(forecasts, outcomes)
        custom_report = evaluate_forecasts(forecasts, outcomes, eps=1e-3)

        self.assertAlmostEqual(default_report.brier_score, 1.0, places=15)
        self.assertAlmostEqual(default_report.log_loss, -math.log(1e-6), places=15)
        self.assertAlmostEqual(custom_report.log_loss, -math.log(1e-3), places=15)
        self.assertEqual(custom_report.log_loss_eps, 1e-3)

    def test_case_4_ties_exclusions_and_coverage_identities(self):
        expected = [
            _game("G_VALID_1", "BOS", "LAL"),
            _game("G_TIE", "NYK", "MIA"),
            _game("G_MISSING", "CHI", "DET"),
            _game("G_DUP", "PHX", "DEN"),
            _game("G_BAD_CUTOFF", "GSW", "SAC"),
            _game("G_BAD_MAP", "DAL", "HOU"),
            _game("G_UNRESOLVED", "SAS", "OKC"),
            _game("G_SWAP", "ATL", "ORL"),
            _game("G_BAD_OUTCOME", "MIL", "CLE"),
        ]
        forecasts = [
            _forecast("G_VALID_1", "0.75"),
            _forecast("G_TIE", "0.5"),
            _forecast("G_DUP", "0.6"),
            _forecast("G_DUP", "0.65"),
            _forecast("G_BAD_CUTOFF", "0.7", cutoff=BASE_TIPOFF),
            {"game_id": "G_BAD_MAP", "cutoff": BASE_CUTOFF, "home_win_probability": "1.2",
             "away_win_probability": "-0.2", "model_version": "model-a"},
            _forecast("G_UNRESOLVED", "0.7"),
            _forecast("G_SWAP", "0.7"),
            _forecast("G_BAD_OUTCOME", "0.7"),
            _forecast("G_UNEXPECTED", "0.7"),
            None,
            {"cutoff": BASE_CUTOFF, "home_win_probability": "0.5", "away_win_probability": "0.5"},
        ]
        outcomes = {
            "G_VALID_1": _outcome("G_VALID_1", "BOS", "LAL", home_won=True),
            "G_TIE": _outcome("G_TIE", "NYK", "MIA", home_won=False),
            "G_SWAP": _outcome("G_SWAP", "ORL", "ATL", home_won=True),
            "G_BAD_OUTCOME": Outcome("G_BAD_OUTCOME", "MIL", "CLE", "MIL", 100, 100),
            "G_UNEXPECTED": _outcome("G_UNEXPECTED", "BOS", "LAL", home_won=True),
        }

        report = evaluate_forecasts(forecasts, outcomes, expected_games=expected, strict=False)
        cov = report.coverage

        self.assertTrue(cov.cohort_defined)
        self.assertEqual(cov.expected_games, 9)
        self.assertEqual(cov.submitted_rows, 12)
        self.assertEqual(cov.missing_predictions, 1)
        self.assertEqual(cov.duplicate_game_ids, 1)
        self.assertEqual(cov.duplicate_rows, 2)
        self.assertEqual(cov.invalid_predictions, 2)
        self.assertEqual(cov.unkeyed_invalid_rows, 2)
        self.assertEqual(cov.unexpected_predictions, 1)
        self.assertEqual(cov.valid_predictions, 5)
        self.assertEqual(cov.unresolved_outcomes, 1)
        self.assertEqual(cov.invalid_outcomes, 1)
        self.assertEqual(cov.team_mismatches, 1)
        self.assertEqual(cov.evaluated_games, 2)
        self.assertEqual(cov.accuracy_games, 1)
        self.assertEqual(cov.ties_excluded, 1)

        # Coverage accounting identities
        self.assertEqual(
            cov.expected_games,
            cov.valid_predictions + cov.missing_predictions + cov.duplicate_game_ids + cov.invalid_predictions,
        )
        self.assertEqual(
            cov.valid_predictions,
            cov.evaluated_games + cov.unresolved_outcomes + cov.invalid_outcomes + cov.team_mismatches,
        )
        self.assertEqual(cov.evaluated_games, cov.accuracy_games + cov.ties_excluded)
        self.assertAlmostEqual(cov.prediction_coverage, 5 / 9, places=15)
        self.assertAlmostEqual(cov.evaluated_coverage, 2 / 9, places=15)

        reasons = {(e.game_id, e.reason) for e in cov.exclusions}
        self.assertIn(("G_BAD_CUTOFF", "not_pregame_cutoff"), reasons)
        self.assertIn(("G_DUP", "duplicate_game_id"), reasons)
        self.assertIn(("G_MISSING", "missing_prediction"), reasons)
        self.assertIn(("G_SWAP", "team_mismatch"), reasons)
        self.assertIn(("G_BAD_OUTCOME", "invalid_outcome"), reasons)
        self.assertIn(("G_UNRESOLVED", "unresolved_outcome"), reasons)
        self.assertIn(("G_UNEXPECTED", "unexpected_prediction"), reasons)

        # Score checks: G_VALID_1 (p=0.75, y=1) and G_TIE (p=0.5, y=0)
        self.assertEqual(report.accuracy_correct, 1)
        self.assertEqual(report.accuracy, 1.0)
        expected_brier = ((0.75 - 1.0) ** 2 + (0.5 - 0.0) ** 2) / 2
        expected_ll = (-math.log(0.75) - math.log(0.5)) / 2
        self.assertAlmostEqual(report.brier_score, expected_brier, places=15)
        self.assertAlmostEqual(report.log_loss, expected_ll, places=15)
        self.assertEqual(report.calibration.bins[5].count, 1)
        self.assertEqual(report.calibration.bins[7].count, 1)

        # strict=True rejects exclusions; strict=True, require_resolved=False rejects only non-unresolved issues.
        with self.assertRaises(DataError):
            evaluate_forecasts(forecasts, outcomes, expected_games=expected, strict=True)
        unresolved_only = evaluate_forecasts(
            [_forecast("G_UNRESOLVED", "0.7")],
            {},
            strict=True,
            require_resolved=False,
        )
        self.assertEqual(unresolved_only.coverage.unresolved_outcomes, 1)
        with self.assertRaises(DataError):
            evaluate_forecasts([_forecast("G_UNRESOLVED", "0.7")], {}, strict=True)

    def test_case_5_paired_comparison_bootstrap_and_small_n(self):
        other_cutoff = BASE_CUTOFF - timedelta(minutes=30)
        forecasts_a = {
            "G1": _forecast("G1", "0.8", model_version="model-a"),
            "G2": _forecast("G2", "0.3", model_version="model-a"),
            "G3": _forecast("G3", "0.4", model_version="model-a"),
            "G4": _forecast("G4", "0.7", model_version="model-a"),
            "G_ONLY_A": _forecast("G_ONLY_A", "0.9", model_version="model-a"),
            "G_CUTOFF": _forecast("G_CUTOFF", "0.6", cutoff=BASE_CUTOFF, model_version="model-a"),
        }
        forecasts_b = {
            "G1": _forecast("G1", "0.9", model_version="model-b"),
            "G2": _forecast("G2", "0.6", model_version="model-b"),
            "G3": _forecast("G3", "0.7", model_version="model-b"),
            "G4": _forecast("G4", "0.8", model_version="model-b"),
            "G_ONLY_B": _forecast("G_ONLY_B", "0.2", model_version="model-b"),
            "G_CUTOFF": _forecast("G_CUTOFF", "0.7", cutoff=other_cutoff, model_version="model-b"),
        }
        outcomes = {
            "G1": _outcome("G1", home_won=True),
            "G2": _outcome("G2", home_won=False),
            "G3": _outcome("G3", home_won=True),
            "G4": _outcome("G4", home_won=False),
            "G_ONLY_A": _outcome("G_ONLY_A", home_won=True),
            "G_ONLY_B": _outcome("G_ONLY_B", home_won=False),
            "G_CUTOFF": _outcome("G_CUTOFF", home_won=True),
        }

        rep1 = compare_forecasts(
            forecasts_a,
            forecasts_b,
            outcomes,
            bootstrap_samples=200,
            bootstrap_seed=DEFAULT_BOOTSTRAP_SEED,
        )
        rep2 = compare_forecasts(
            forecasts_a,
            forecasts_b,
            outcomes,
            bootstrap_samples=200,
            bootstrap_seed=DEFAULT_BOOTSTRAP_SEED,
        )
        self.assertEqual(rep1, rep2)

        align = rep1.alignment
        self.assertEqual(align.paired_games, ("G1", "G2", "G3", "G4"))
        self.assertEqual(align.only_in_a, ("G_ONLY_A",))
        self.assertEqual(align.only_in_b, ("G_ONLY_B",))
        self.assertEqual(len(align.cutoff_mismatches), 1)
        self.assertEqual(align.cutoff_mismatches[0].game_id, "G_CUTOFF")
        self.assertEqual(rep1.standalone_a.coverage.evaluated_games, 6)
        self.assertEqual(rep1.standalone_b.coverage.evaluated_games, 6)
        self.assertEqual(rep1.paired_a.coverage.evaluated_games, 4)
        self.assertEqual(rep1.paired_b.coverage.evaluated_games, 4)

        self.assertAlmostEqual(rep1.paired_a.brier_score, 0.245, places=15)
        self.assertAlmostEqual(rep1.paired_b.brier_score, 0.275, places=15)
        self.assertAlmostEqual(rep1.brier_delta, 0.03, places=15)
        self.assertEqual(rep1.accuracy_delta, 0.0)
        self.assertEqual(
            (rep1.both_correct, rep1.both_wrong, rep1.a_only_correct, rep1.b_only_correct,
             rep1.mcnemar_games, rep1.paired_accuracy_ties_excluded),
            (1, 1, 1, 1, 4, 0),
        )

        brier_diffs = [-0.03, 0.27, -0.27, 0.15]
        expected_se = statistics.stdev(brier_diffs) / math.sqrt(4)
        z = statistics.NormalDist().inv_cdf((1 + DEFAULT_CONFIDENCE_LEVEL) / 2)
        self.assertEqual(rep1.brier_uncertainty.n, 4)
        self.assertAlmostEqual(rep1.brier_uncertainty.mean_diff, 0.03, places=15)
        self.assertAlmostEqual(rep1.brier_uncertainty.se, expected_se, places=15)
        self.assertAlmostEqual(rep1.brier_uncertainty.ci_lower, 0.03 - z * expected_se, places=15)
        self.assertAlmostEqual(rep1.brier_uncertainty.ci_upper, 0.03 + z * expected_se, places=15)
        self.assertIsNotNone(rep1.brier_uncertainty.bootstrap_ci_lower)
        self.assertIsNotNone(rep1.brier_uncertainty.bootstrap_ci_upper)
        self.assertLessEqual(
            rep1.brier_uncertainty.bootstrap_ci_lower,
            rep1.brier_uncertainty.bootstrap_ci_upper,
        )

        # Strict paired alignment rejects mismatches.
        with self.assertRaises(DataError):
            align_paired_forecasts(forecasts_a, forecasts_b, outcomes, strict=True)

        # n=1 uncertainty fields except mean_diff must be None.
        one_game = compare_forecasts(
            [_forecast("G1", "0.8")],
            [_forecast("G1", "0.9")],
            {"G1": _outcome("G1", home_won=True)},
            bootstrap_samples=50,
        )
        self.assertEqual(one_game.brier_uncertainty.n, 1)
        self.assertAlmostEqual(one_game.brier_uncertainty.mean_diff, -0.03, places=15)
        self.assertIsNone(one_game.brier_uncertainty.se)
        self.assertIsNone(one_game.brier_uncertainty.ci_lower)
        self.assertIsNone(one_game.brier_uncertainty.ci_upper)
        self.assertIsNone(one_game.brier_uncertainty.bootstrap_ci_lower)
        self.assertIsNone(one_game.brier_uncertainty.bootstrap_ci_upper)
        self.assertEqual(one_game.log_loss_uncertainty.n, 1)
        self.assertIsNone(one_game.log_loss_uncertainty.se)

        # n=0 paired comparison and bootstrap_samples=None behavior.
        zero_paired = compare_forecasts(
            [_forecast("G_A", "0.7")],
            [_forecast("G_B", "0.6")],
            {"G_A": _outcome("G_A"), "G_B": _outcome("G_B")},
            bootstrap_samples=None,
        )
        self.assertEqual(zero_paired.alignment.paired_games, ())
        self.assertIsNone(zero_paired.brier_delta)
        self.assertIsNone(zero_paired.log_loss_delta)
        self.assertIsNone(zero_paired.accuracy_delta)
        self.assertEqual(zero_paired.brier_uncertainty.n, 0)
        self.assertIsNone(zero_paired.brier_uncertainty.mean_diff)
        self.assertIsNone(zero_paired.brier_uncertainty.bootstrap_samples)
        self.assertIsNone(zero_paired.brier_uncertainty.bootstrap_seed)

        # Paired McNemar excludes games where either model predicts 0.5.
        tie_pair = compare_forecasts(
            [_forecast("G1", "0.5"), _forecast("G2", "0.8")],
            [_forecast("G1", "0.9"), _forecast("G2", "0.7")],
            {"G1": _outcome("G1", home_won=True), "G2": _outcome("G2", home_won=True)},
            bootstrap_samples=None,
        )
        self.assertEqual(tie_pair.mcnemar_games, 1)
        self.assertEqual(tie_pair.paired_accuracy_ties_excluded, 1)
        self.assertEqual(tie_pair.both_correct, 1)
        self.assertIsNone(tie_pair.brier_uncertainty.bootstrap_samples)
        self.assertIsNone(tie_pair.brier_uncertainty.bootstrap_seed)


class EdgeCasesAndContractsTests(unittest.TestCase):
    def test_empty_cohort_and_all_ties(self):
        empty = evaluate_forecasts([], {})
        self.assertEqual(empty.coverage.expected_games, 0)
        self.assertIsNone(empty.coverage.prediction_coverage)
        self.assertIsNone(empty.coverage.evaluated_coverage)
        self.assertIsNone(empty.accuracy)
        self.assertIsNone(empty.brier_score)
        self.assertIsNone(empty.log_loss)
        self.assertIsNone(empty.calibration.ece)
        self.assertIsNone(empty.calibration.mce)
        self.assertIsNone(empty.calibration.calibration_bias)
        self.assertEqual(len(empty.calibration.bins), DEFAULT_N_BINS)
        self.assertTrue(all(b.count == 0 and not b.is_sparse for b in empty.calibration.bins))

        ties = evaluate_forecasts(
            [_forecast("G1", "0.5"), _forecast("G2", "0.5")],
            {"G1": _outcome("G1", home_won=True), "G2": _outcome("G2", home_won=False)},
        )
        self.assertIsNone(ties.accuracy)
        self.assertEqual(ties.accuracy_games, 0)
        self.assertEqual(ties.ties_excluded, 2)
        self.assertAlmostEqual(ties.brier_score, 0.25, places=15)
        self.assertAlmostEqual(ties.log_loss, math.log(2), places=15)
        self.assertEqual(ties.calibration.bins[5].count, 2)

    def test_invalid_config_parameters_raise_data_error(self):
        valid_f = [_forecast("G1", "0.6")]
        valid_o = {"G1": _outcome("G1", home_won=True)}

        for bad_eps in (0.0, -0.1, 0.5, 0.9, float("nan"), float("inf"), True):
            with self.assertRaises(DataError):
                evaluate_forecasts(valid_f, valid_o, eps=bad_eps)  # type: ignore[arg-type]

        for bad_bins in (0, -1, True, 1.5):
            with self.assertRaises(DataError):
                evaluate_forecasts(valid_f, valid_o, n_bins=bad_bins)  # type: ignore[arg-type]
            with self.assertRaises(DataError):
                evaluate_forecasts(valid_f, valid_o, min_bin_count=bad_bins)  # type: ignore[arg-type]

        for bad_conf in (0.0, 1.0, -0.5, 1.2, float("nan"), True):
            with self.assertRaises(DataError):
                compare_forecasts(valid_f, valid_f, valid_o, confidence_level=bad_conf)  # type: ignore[arg-type]

        for bad_boot in (0, 1, -5, True, "100"):
            with self.assertRaises(DataError):
                compare_forecasts(valid_f, valid_f, valid_o, bootstrap_samples=bad_boot)  # type: ignore[arg-type]

        with self.assertRaises(DataError):
            compare_forecasts(valid_f, valid_f, valid_o, bootstrap_seed=True)  # type: ignore[arg-type]

        with self.assertRaises(DataError):
            evaluate_forecasts(valid_f, {"G1": _outcome("G2")})

        with self.assertRaises(DataError):
            evaluate_forecasts(valid_f, valid_o, expected_games="G1")

        with self.assertRaises(DataError):
            evaluate_forecasts(valid_f, valid_o, expected_games=["G1", "G1"])

        with self.assertRaises(DataError):
            evaluate_forecasts(
                valid_f,
                valid_o,
                expected_games=[_game("G1", "BOS", "LAL")],
                forecast_teams={"G1": ("LAL", "BOS")},
            )

    def test_invalid_forecast_and_outcome_payloads(self):
        for bad_prob in (True, False, None, "abc", "", float("nan"), float("inf"),
                         float("-inf"), Decimal("sNaN"), Decimal("-0.01"), Decimal("1.01")):
            with self.assertRaises(DataError):
                validate_probability(bad_prob, "p")

        # Sum outside tolerance
        with self.assertRaises(DataError):
            validate_forecast({
                "game_id": "G1",
                "cutoff": BASE_CUTOFF,
                "home_win_probability": Decimal("0.5") + PROB_SUM_TOLERANCE + Decimal("0.000001"),
                "away_win_probability": Decimal("0.5"),
                "model_version": "m",
            })

        # Naive cutoff (datetime and ISO string)
        for bad_cutoff in (BASE_CUTOFF.replace(tzinfo=None), "2026-12-01T22:00:00", "2026-12-01"):
            with self.assertRaises(DataError):
                validate_forecast({
                    "game_id": "G1",
                    "cutoff": bad_cutoff,
                    "home_win_probability": "0.6",
                    "away_win_probability": "0.4",
                    "model_version": "m",
                })

        # Invalid Outcome shapes recorded cleanly in non-strict mode
        bad_outcomes = {
            "G_TIE_SCORE": Outcome("G_TIE_SCORE", "BOS", "LAL", "BOS", 100, 100),
            "G_NEG_SCORE": Outcome("G_NEG_SCORE", "BOS", "LAL", "LAL", -1, 100),
            "G_BAD_WINNER": Outcome("G_BAD_WINNER", "BOS", "LAL", "BOS", 95, 105),
            "G_LOWER_CODE": Outcome("G_LOWER_CODE", "bos", "LAL", "LAL", 95, 105),
            "G_SAME_TEAM": Outcome("G_SAME_TEAM", "BOS", "BOS", "BOS", 95, 105),
        }
        rep = evaluate_forecasts([_forecast(gid, "0.6") for gid in bad_outcomes], bad_outcomes)
        self.assertEqual(rep.coverage.invalid_outcomes, len(bad_outcomes))
        self.assertEqual(rep.coverage.evaluated_games, 0)

        # Mapping key mismatch
        mismatched_map = evaluate_forecasts({"G1": _forecast("G2", "0.6")}, {"G1": _outcome("G1")})
        self.assertEqual(mismatched_map.coverage.invalid_predictions, 1)
        self.assertEqual(mismatched_map.coverage.valid_predictions, 0)

    def test_inferred_cohort_forecast_teams_cutoff_toggle_and_decimal_bins(self):
        # expected_games=None preserves identity even with None in Mapping
        map_rep = evaluate_forecasts(
            {"G1": _forecast("G1", "0.3"), "G2": None},
            {"G1": _outcome("G1", home_won=False)},
        )
        self.assertFalse(map_rep.coverage.cohort_defined)
        self.assertEqual(map_rep.coverage.expected_games, 2)
        self.assertEqual(map_rep.coverage.valid_predictions, 1)
        self.assertEqual(map_rep.coverage.missing_predictions, 1)
        self.assertEqual(map_rep.calibration.bins[3].count, 1)

        # Decimal bin boundary precision: 0.299999 -> bin 2, 0.3 -> bin 3
        bin_rep = evaluate_forecasts(
            [_forecast("G1", "0.299999"), _forecast("G2", "0.3")],
            {"G1": _outcome("G1"), "G2": _outcome("G2")},
        )
        self.assertEqual(bin_rep.calibration.bins[2].count, 1)
        self.assertEqual(bin_rep.calibration.bins[3].count, 1)

        # forecast_teams catches ordered swap
        swap_rep = evaluate_forecasts(
            [_forecast("G1", "0.7")],
            {"G1": _outcome("G1", "BOS", "LAL", home_won=True)},
            forecast_teams={"G1": ("LAL", "BOS")},
        )
        self.assertEqual(swap_rep.coverage.team_mismatches, 1)
        self.assertEqual(swap_rep.coverage.evaluated_games, 0)

        # enforce_pregame_cutoff=False permits cutoff >= tipoff
        late_rep = evaluate_forecasts(
            [_forecast("G1", "0.7", cutoff=BASE_TIPOFF)],
            {"G1": _outcome("G1", home_won=True)},
            expected_games=[_game("G1")],
            enforce_pregame_cutoff=False,
        )
        self.assertEqual(late_rep.coverage.evaluated_games, 1)

    def test_whitespace_padded_game_id_normalization_and_duplicate_detection(self):
        row_clean = {
            "game_id": "G1",
            "cutoff": BASE_CUTOFF,
            "home_win_probability": "0.7",
            "away_win_probability": "0.3",
            "model_version": "model-a",
        }
        row_padded = {
            "game_id": " G1 ",
            "cutoff": BASE_CUTOFF,
            "home_win_probability": "0.6",
            "away_win_probability": "0.4",
            "model_version": "model-a",
        }
        outcomes = {"G1": _outcome("G1", home_won=True)}

        # Single whitespace-padded mapping matches expected_games=["G1"] cleanly.
        single_rep = evaluate_forecasts([row_padded], outcomes, expected_games=["G1"], strict=True)
        self.assertEqual(single_rep.coverage.valid_predictions, 1)
        self.assertEqual(single_rep.coverage.evaluated_games, 1)
        self.assertAlmostEqual(single_rep.brier_score, 0.16, places=15)

        # Duplicate detection catches clean + whitespace-padded rows for both defined and inferred cohorts.
        for cohort_arg in (["G1"], None):
            dup_rep = evaluate_forecasts(
                [row_clean, row_padded],
                outcomes,
                expected_games=cohort_arg,
                strict=False,
            )
            self.assertEqual(dup_rep.coverage.expected_games, 1)
            self.assertEqual(dup_rep.coverage.valid_predictions, 0)
            self.assertEqual(dup_rep.coverage.duplicate_game_ids, 1)
            self.assertEqual(dup_rep.coverage.duplicate_rows, 2)
            self.assertEqual(dup_rep.coverage.evaluated_games, 0)
            with self.assertRaises(DataError):
                evaluate_forecasts(
                    [row_clean, row_padded],
                    outcomes,
                    expected_games=cohort_arg,
                    strict=True,
                )

    def test_order_invariance_single_and_paired(self):
        games = [f"G{i:02d}" for i in range(1, 9)]
        forecasts_a = [_forecast(g, Decimal("0.1") * Decimal((i % 9) + 1), model_version="a") for i, g in enumerate(games)]
        forecasts_b = [_forecast(g, Decimal("0.15") * Decimal((i % 5) + 1), model_version="b") for i, g in enumerate(games)]
        outcomes = {g: _outcome(g, home_won=(i % 2 == 0)) for i, g in enumerate(games)}

        ref_single = evaluate_forecasts(forecasts_a, outcomes, expected_games=games)
        ref_pair = compare_forecasts(forecasts_a, forecasts_b, outcomes, expected_games=games, bootstrap_samples=100)

        rng = random.Random(481)
        shuffled_a = list(forecasts_a)
        shuffled_b = list(forecasts_b)
        shuffled_expected = list(games)
        rng.shuffle(shuffled_a)
        rng.shuffle(shuffled_b)
        rng.shuffle(shuffled_expected)
        shuffled_outcomes = {k: outcomes[k] for k in reversed(list(outcomes))}

        shuf_single = evaluate_forecasts(shuffled_a, shuffled_outcomes, expected_games=shuffled_expected)
        shuf_pair = compare_forecasts(
            shuffled_a, shuffled_b, shuffled_outcomes, expected_games=shuffled_expected, bootstrap_samples=100
        )
        self.assertEqual(ref_single, shuf_single)
        self.assertEqual(ref_pair, shuf_pair)

    def test_compatibility_with_elo_and_outcomes_from_games(self):
        # Synthetic regular-season schedule fixture compatible with nba.Schedule + elo.predict
        history_games = (
            _game(
                "0022600001",
                "BOS",
                "LAL",
                tipoff=BASE_TIPOFF - timedelta(days=4),
                schedule_date=BASE_DATE - timedelta(days=4),
                status=NBA_FINAL,
                away_score=98,
                home_score=106,
            ),
            _game(
                "0022600002",
                "NYK",
                "MIA",
                tipoff=BASE_TIPOFF - timedelta(days=3),
                schedule_date=BASE_DATE - timedelta(days=3),
                status=NBA_FINAL,
                away_score=111,
                home_score=104,
            ),
        )
        target_scheduled_1 = _game("0022600010", "BOS", "LAL", tipoff=BASE_TIPOFF, schedule_date=BASE_DATE)
        target_scheduled_2 = _game(
            "0022600011",
            "NYK",
            "MIA",
            tipoff=BASE_TIPOFF + timedelta(hours=1),
            schedule_date=BASE_DATE,
        )
        schedule = nba.Schedule(
            season="2026-27",
            games=history_games + (target_scheduled_1, target_scheduled_2),
            source=Source("https://example.invalid/nba/schedule.json", BASE_CUTOFF),
        )

        elo_forecasts = [
            elo.predict(target_scheduled_1, schedule, cutoff=BASE_CUTOFF),
            elo.predict(target_scheduled_2, schedule, cutoff=BASE_CUTOFF),
        ]
        constant_forecasts = [
            _forecast("0022600010", "0.5", cutoff=BASE_CUTOFF, model_version="const-50"),
            _forecast("0022600011", "0.5", cutoff=BASE_CUTOFF, model_version="const-50"),
        ]
        final_games = (
            _game(
                "0022600010",
                "BOS",
                "LAL",
                tipoff=BASE_TIPOFF,
                schedule_date=BASE_DATE,
                status=NBA_FINAL,
                away_score=102,
                home_score=110,
            ),
            _game(
                "0022600011",
                "NYK",
                "MIA",
                tipoff=BASE_TIPOFF + timedelta(hours=1),
                schedule_date=BASE_DATE,
                status=NBA_FINAL,
                away_score=109,
                home_score=101,
            ),
        )
        outcomes = outcomes_from_games(final_games)

        comp = compare_forecasts(
            constant_forecasts,
            elo_forecasts,
            outcomes,
            expected_games=[target_scheduled_1, target_scheduled_2],
            strict=True,
            bootstrap_samples=50,
        )
        self.assertEqual(comp.paired_a.model_version, "const-50")
        self.assertEqual(comp.paired_b.model_version, elo.MODEL_VERSION)
        self.assertEqual(comp.alignment.paired_games, ("0022600010", "0022600011"))
        self.assertEqual(comp.paired_accuracy_ties_excluded, 2)
        self.assertEqual(comp.mcnemar_games, 0)
        self.assertEqual(comp.paired_b.accuracy_games, 2)


class ReviewFindingsRegressionTests(unittest.TestCase):
    def test_finding_1_paired_accuracy_on_identical_non_tied_cohort(self):
        # Case 1A: 5 paired games with disjoint 0.5 ties.
        # paired_a.accuracy = 2/3, paired_b.accuracy = 3/4 (old delta would be +1/12),
        # while the identical non-tied McNemar cohort (G1, G2) gives 1.0 vs 0.5 (delta -0.5).
        forecasts_a = [
            _forecast("G1", "0.8", model_version="model-a"),
            _forecast("G2", "0.8", model_version="model-a"),
            _forecast("G3", "0.5", model_version="model-a"),
            _forecast("G4", "0.5", model_version="model-a"),
            _forecast("G5", "0.2", model_version="model-a"),
        ]
        forecasts_b = [
            _forecast("G1", "0.7", model_version="model-b"),
            _forecast("G2", "0.3", model_version="model-b"),
            _forecast("G3", "0.8", model_version="model-b"),
            _forecast("G4", "0.8", model_version="model-b"),
            _forecast("G5", "0.5", model_version="model-b"),
        ]
        outcomes = {f"G{i}": _outcome(f"G{i}", home_won=True) for i in range(1, 6)}

        ab = compare_forecasts(forecasts_a, forecasts_b, outcomes)
        self.assertAlmostEqual(ab.paired_a.accuracy, 2 / 3, places=15)
        self.assertAlmostEqual(ab.paired_b.accuracy, 3 / 4, places=15)
        self.assertEqual(ab.mcnemar_games, 2)
        self.assertEqual(ab.paired_accuracy_ties_excluded, 3)
        self.assertAlmostEqual(ab.paired_accuracy_a, 1.0, places=15)
        self.assertAlmostEqual(ab.paired_accuracy_b, 0.5, places=15)
        self.assertAlmostEqual(ab.accuracy_delta, -0.5, places=15)

        ba = compare_forecasts(forecasts_b, forecasts_a, outcomes)
        self.assertAlmostEqual(ba.paired_accuracy_a, 0.5, places=15)
        self.assertAlmostEqual(ba.paired_accuracy_b, 1.0, places=15)
        self.assertAlmostEqual(ba.accuracy_delta, 0.5, places=15)

        # Case 1B: 2 paired games with disjoint 0.5 ties -> mcnemar_games == 0.
        disjoint = compare_forecasts(
            [_forecast("G1", "0.5", model_version="a"), _forecast("G2", "0.8", model_version="a")],
            [_forecast("G1", "0.8", model_version="b"), _forecast("G2", "0.5", model_version="b")],
            {"G1": _outcome("G1", home_won=True), "G2": _outcome("G2", home_won=True)},
        )
        self.assertEqual(disjoint.mcnemar_games, 0)
        self.assertEqual(disjoint.paired_accuracy_ties_excluded, 2)
        self.assertIsNone(disjoint.paired_accuracy_a)
        self.assertIsNone(disjoint.paired_accuracy_b)
        self.assertIsNone(disjoint.accuracy_delta)

    def test_finding_2_strict_pregame_tipoff_and_formal_experiment_guards(self):
        # Case 2A: guards on require_pregame_tipoff and formal experiment entry points.
        g1 = _game("G1", "BOS", "LAL")
        g2 = _game("G2", "NYK", "MIA")
        f_a = [_forecast("G1", "0.7", model_version="model-a"), _forecast("G2", "0.4", model_version="model-a")]
        f_b = [_forecast("G1", "0.6", model_version="model-b"), _forecast("G2", "0.3", model_version="model-b")]
        outcomes = {
            "G1": _outcome("G1", "BOS", "LAL", home_won=True),
            "G2": _outcome("G2", "NYK", "MIA", home_won=False),
        }

        for bad_flag in (1, "yes"):
            with self.assertRaises(DataError):
                evaluate_forecasts(f_a, outcomes, expected_games=[g1, g2], require_pregame_tipoff=bad_flag)  # type: ignore[arg-type]
            with self.assertRaises(DataError):
                align_paired_forecasts(f_a, f_b, outcomes, expected_games=[g1, g2], require_pregame_tipoff=bad_flag)  # type: ignore[arg-type]
            with self.assertRaises(DataError):
                compare_forecasts(f_a, f_b, outcomes, expected_games=[g1, g2], require_pregame_tipoff=bad_flag)  # type: ignore[arg-type]

        for bad_cohort in (None, [], {}, ["G1", "G2"], [g1, "G2"]):
            with self.assertRaises(DataError):
                evaluate_forecasts(f_a, outcomes, expected_games=bad_cohort, require_pregame_tipoff=True)
            with self.assertRaises(DataError):
                align_paired_forecasts(f_a, f_b, outcomes, expected_games=bad_cohort, require_pregame_tipoff=True)
            with self.assertRaises(DataError):
                compare_forecasts(f_a, f_b, outcomes, expected_games=bad_cohort, require_pregame_tipoff=True)
            with self.assertRaises(DataError):
                evaluate_formal_experiment(f_a, outcomes, expected_games=bad_cohort)  # type: ignore[arg-type]
            with self.assertRaises(DataError):
                compare_formal_experiments(f_a, f_b, outcomes, expected_games=bad_cohort)  # type: ignore[arg-type]

        with self.assertRaises(DataError):
            evaluate_forecasts(
                f_a,
                outcomes,
                expected_games=[g1, g2],
                enforce_pregame_cutoff=False,
                require_pregame_tipoff=True,
            )
        with self.assertRaises(DataError):
            compare_forecasts(
                f_a,
                f_b,
                outcomes,
                expected_games=[g1, g2],
                enforce_pregame_cutoff=False,
                require_pregame_tipoff=True,
            )

        # cutoff == tipoff and cutoff > tipoff rejected in formal experiment; recorded as not_pregame_cutoff when strict=False.
        for bad_cutoff in (BASE_TIPOFF, BASE_TIPOFF + timedelta(minutes=5)):
            late_forecasts = [_forecast("G1", "0.7", cutoff=bad_cutoff, model_version="model-a")]
            with self.assertRaises(DataError):
                evaluate_formal_experiment(late_forecasts, {"G1": outcomes["G1"]}, expected_games=[g1])
            with self.assertRaises(DataError):
                compare_formal_experiments(
                    late_forecasts,
                    [_forecast("G1", "0.6", model_version="model-b")],
                    {"G1": outcomes["G1"]},
                    expected_games=[g1],
                )
            non_strict = evaluate_forecasts(
                late_forecasts,
                {"G1": outcomes["G1"]},
                expected_games=[g1],
                strict=False,
                require_pregame_tipoff=True,
            )
            self.assertEqual(non_strict.coverage.invalid_predictions, 1)
            self.assertEqual(non_strict.coverage.evaluated_games, 0)
            self.assertEqual(
                {(e.game_id, e.reason) for e in non_strict.coverage.exclusions},
                {("G1", "not_pregame_cutoff")},
            )

        # Mixed versions, unresolved outcomes, and alignment mismatches rejected in formal experiments.
        with self.assertRaises(DataError):
            evaluate_formal_experiment(
                [_forecast("G1", "0.7", model_version="v1"), _forecast("G2", "0.4", model_version="v2")],
                outcomes,
                expected_games=[g1, g2],
            )
        with self.assertRaises(DataError):
            evaluate_formal_experiment(f_a, {"G1": outcomes["G1"]}, expected_games=[g1, g2])
        with self.assertRaises(DataError):
            compare_formal_experiments(
                [_forecast("G1", "0.7", model_version="a")],
                f_b,
                outcomes,
                expected_games=[g1, g2],
            )
        with self.assertRaises(DataError):
            compare_formal_experiments(
                f_a,
                [
                    _forecast("G1", "0.6", cutoff=BASE_CUTOFF - timedelta(minutes=10), model_version="model-b"),
                    _forecast("G2", "0.3", model_version="model-b"),
                ],
                outcomes,
                expected_games=[g1, g2],
            )

    def test_finding_2_formal_experiment_oracle(self):
        # Case 2B: 2-game valid formal experiment oracle with zero-SE constant differences.
        g1 = _game("G1", "BOS", "LAL")
        g2 = _game("G2", "NYK", "MIA")
        forecasts_a = [
            _forecast("G1", "0.8", model_version="model-a"),
            _forecast("G2", "0.2", model_version="model-a"),
        ]
        forecasts_b = [
            _forecast("G1", "0.6", model_version="model-b"),
            _forecast("G2", "0.4", model_version="model-b"),
        ]
        outcomes = {
            "G1": _outcome("G1", "BOS", "LAL", home_won=True),
            "G2": _outcome("G2", "NYK", "MIA", home_won=False),
        }

        single = evaluate_formal_experiment(forecasts_a, outcomes, expected_games=[g1, g2])
        self.assertEqual(single.model_version, "model-a")
        self.assertEqual(single.coverage.evaluated_games, 2)
        self.assertEqual(single.accuracy, 1.0)
        self.assertAlmostEqual(single.brier_score, 0.04, places=15)
        self.assertAlmostEqual(single.log_loss, -math.log(0.8), places=15)
        self.assertAlmostEqual(single.calibration.ece, 0.2, places=15)
        self.assertAlmostEqual(single.calibration.mce, 0.2, places=15)
        self.assertAlmostEqual(single.calibration.calibration_bias, 0.0, places=15)

        comp = compare_formal_experiments(
            forecasts_a,
            forecasts_b,
            outcomes,
            expected_games=[g1, g2],
            bootstrap_samples=50,
            bootstrap_seed=DEFAULT_BOOTSTRAP_SEED,
        )
        self.assertEqual(comp.alignment.paired_games, ("G1", "G2"))
        self.assertAlmostEqual(comp.paired_a.brier_score, 0.04, places=15)
        self.assertAlmostEqual(comp.paired_b.brier_score, 0.16, places=15)
        self.assertAlmostEqual(comp.brier_delta, 0.12, places=15)
        expected_ll_delta = -math.log(0.6) - (-math.log(0.8))
        self.assertAlmostEqual(comp.log_loss_delta, expected_ll_delta, places=15)
        self.assertEqual(
            (comp.both_correct, comp.both_wrong, comp.a_only_correct, comp.b_only_correct,
             comp.mcnemar_games, comp.paired_accuracy_ties_excluded),
            (2, 0, 0, 0, 2, 0),
        )
        self.assertAlmostEqual(comp.paired_accuracy_a, 1.0, places=15)
        self.assertAlmostEqual(comp.paired_accuracy_b, 1.0, places=15)
        self.assertAlmostEqual(comp.accuracy_delta, 0.0, places=15)

        self.assertAlmostEqual(comp.brier_uncertainty.mean_diff, 0.12, places=15)
        self.assertAlmostEqual(comp.brier_uncertainty.se, 0.0, places=15)
        self.assertAlmostEqual(comp.brier_uncertainty.ci_lower, 0.12, places=15)
        self.assertAlmostEqual(comp.brier_uncertainty.ci_upper, 0.12, places=15)
        self.assertAlmostEqual(comp.brier_uncertainty.bootstrap_ci_lower, 0.12, places=15)
        self.assertAlmostEqual(comp.brier_uncertainty.bootstrap_ci_upper, 0.12, places=15)

        self.assertAlmostEqual(comp.log_loss_uncertainty.mean_diff, expected_ll_delta, places=15)
        self.assertAlmostEqual(comp.log_loss_uncertainty.se, 0.0, places=15)
        self.assertAlmostEqual(comp.log_loss_uncertainty.ci_lower, expected_ll_delta, places=15)
        self.assertAlmostEqual(comp.log_loss_uncertainty.ci_upper, expected_ll_delta, places=15)

    def test_finding_3_mixed_model_versions_guard_and_opt_in(self):
        # Case 3A: mixed model_version raises DataError by default even with strict=False and unresolved second version.
        mixed_with_unresolved = [
            _forecast("G1", "0.7", model_version="v1"),
            _forecast("G2", "0.6", model_version="v2"),
        ]
        outcomes_partial = {"G1": _outcome("G1", home_won=True)}
        outcomes_full = {"G1": _outcome("G1", home_won=True), "G2": _outcome("G2", home_won=False)}
        clean_b = [
            _forecast("G1", "0.6", model_version="b"),
            _forecast("G2", "0.5", model_version="b"),
        ]

        with self.assertRaises(DataError):
            evaluate_forecasts(mixed_with_unresolved, outcomes_partial, strict=False)
        with self.assertRaises(DataError):
            align_paired_forecasts(mixed_with_unresolved, clean_b, outcomes_partial, strict=False)
        with self.assertRaises(DataError):
            compare_forecasts(mixed_with_unresolved, clean_b, outcomes_partial, strict=False)
        with self.assertRaises(DataError):
            compare_forecasts(clean_b, mixed_with_unresolved, outcomes_full, strict=False)

        for bad_bool in (1, "true"):
            with self.assertRaises(DataError):
                evaluate_forecasts(mixed_with_unresolved, outcomes_full, allow_mixed_versions=bad_bool)  # type: ignore[arg-type]
            with self.assertRaises(DataError):
                align_paired_forecasts(mixed_with_unresolved, clean_b, outcomes_full, allow_mixed_versions=bad_bool)  # type: ignore[arg-type]
            with self.assertRaises(DataError):
                compare_forecasts(mixed_with_unresolved, clean_b, outcomes_full, allow_mixed_versions=bad_bool)  # type: ignore[arg-type]

        # Case 3B: excluded unexpected/invalid/duplicate rows with different versions do not fail under strict=False.
        g1 = _game("G1", "BOS", "LAL")
        g2 = _game("G2", "NYK", "MIA")
        g3 = _game("G3", "CHI", "DET")
        rows_with_excluded = [
            _forecast("G1", "0.7", model_version="v1"),
            _forecast("G2", "0.6", cutoff=BASE_TIPOFF, model_version="v2"),
            _forecast("G3", "0.6", model_version="v1"),
            _forecast("G3", "0.65", model_version="v2"),
            _forecast("G_UNEXPECTED", "0.8", model_version="v3"),
        ]
        rep_clean = evaluate_forecasts(
            rows_with_excluded,
            {
                "G1": _outcome("G1", "BOS", "LAL", home_won=True),
                "G2": _outcome("G2", "NYK", "MIA", home_won=True),
                "G3": _outcome("G3", "CHI", "DET", home_won=True),
            },
            expected_games=[g1, g2, g3],
            strict=False,
        )
        self.assertEqual(rep_clean.model_version, "v1")
        self.assertEqual(rep_clean.coverage.duplicate_game_ids, 1)
        self.assertEqual(rep_clean.coverage.invalid_predictions, 1)
        self.assertEqual(rep_clean.coverage.unexpected_predictions, 1)
        self.assertEqual(rep_clean.coverage.evaluated_games, 1)

        # Case 3C: allow_mixed_versions=True scores combined predictions with model_version=None.
        rep_mixed = evaluate_forecasts(
            mixed_with_unresolved,
            outcomes_full,
            allow_mixed_versions=True,
        )
        self.assertIsNone(rep_mixed.model_version)
        self.assertEqual(rep_mixed.accuracy, 0.5)
        self.assertAlmostEqual(rep_mixed.brier_score, 0.225, places=15)
        self.assertAlmostEqual(rep_mixed.log_loss, (-math.log(0.7) - math.log(0.4)) / 2, places=15)

    def test_finding_4_uncertainty_assumptions_documented_and_attached(self):
        self.assertIsInstance(UNCERTAINTY_ASSUMPTIONS, tuple)
        self.assertGreaterEqual(len(UNCERTAINTY_ASSUMPTIONS), 5)
        joined = " ".join(UNCERTAINTY_ASSUMPTIONS).lower()
        self.assertIn("i.i.d.", joined)
        self.assertIn("student-t", joined)
        self.assertIn("bootstrap", joined)
        self.assertIn("team", joined)
        self.assertIn("nba-elo-v1", joined)

        f_a = [_forecast("G1", "0.8", model_version="a"), _forecast("G2", "0.3", model_version="a")]
        f_b = [_forecast("G1", "0.7", model_version="b"), _forecast("G2", "0.4", model_version="b")]
        outcomes = {"G1": _outcome("G1", home_won=True), "G2": _outcome("G2", home_won=False)}

        rep1 = compare_forecasts(f_a, f_b, outcomes, bootstrap_samples=40)
        rep2 = compare_forecasts(f_a, f_b, outcomes, bootstrap_samples=40)
        self.assertEqual(rep1, rep2)
        self.assertEqual(rep1.brier_uncertainty.assumptions, UNCERTAINTY_ASSUMPTIONS)
        self.assertEqual(rep1.log_loss_uncertainty.assumptions, UNCERTAINTY_ASSUMPTIONS)

        zero_rep = compare_forecasts([], [], {})
        self.assertEqual(zero_rep.brier_uncertainty.assumptions, UNCERTAINTY_ASSUMPTIONS)
        self.assertEqual(zero_rep.log_loss_uncertainty.assumptions, UNCERTAINTY_ASSUMPTIONS)


if __name__ == "__main__":
    unittest.main()
