"""Regression checks for the experiment boundary and paired scoring."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from marketmind_dashboard import statistical_experiment as experiment
from marketmind_dashboard.models import DataError, Forecast


class StatisticalExperimentTest(unittest.TestCase):
    def test_development_uses_only_earlier_seasons(self):
        def selected_season(bundle, season, *, expected_dataset_id):
            self.assertEqual(expected_dataset_id, experiment.DATASET_ID)
            self.assertNotEqual(season, experiment.HOLDOUT)
            return [
                SimpleNamespace(
                    outcome=SimpleNamespace(home_code="BOS", winner_code="BOS" if x > 0 else "NYK"),
                    values={name: x for names in experiment.FEATURES.values() for name in names}
                    | {"elo_home_win_probability": 0.5},
                )
                for x in (-2.0, -1.0, 1.0, 2.0)
            ]

        with patch.object(experiment, "load_season", side_effect=selected_season) as loader:
            frozen = experiment.develop(Path("unused"))
        self.assertEqual([call.args[1] for call in loader.call_args_list], list(experiment.DEVELOPMENT))
        for variant in frozen["models"].values():
            folds = variant["selected"]["folds"]
            self.assertEqual(folds[0]["training"], ["2021-22"])
            self.assertEqual(folds[1]["training"], ["2021-22", "2023-24"])
            self.assertEqual([fold["validation"] for fold in folds], ["2023-24", "2024-25"])

    def test_invalid_frozen_input_rejected_before_loading_holdout(self):
        with TemporaryDirectory() as tmp:
            frozen = Path(tmp) / "frozen.json"
            frozen.write_text('{"freeze_id":"tampered"}', encoding="utf-8")
            with patch.object(experiment, "load_season") as loader:
                with self.assertRaisesRegex(DataError, "hash or protocol mismatch"):
                    experiment.holdout(Path("unused"), frozen)
                loader.assert_not_called()

    def test_paired_uncertainty_retains_identical_games_and_cutoffs(self):
        start = datetime(2025, 11, 3, 20, tzinfo=timezone.utc)
        examples, candidate, reference = [], [], []
        for index in range(2):
            cutoff = start + timedelta(days=7 * index)
            game = SimpleNamespace(game_id=str(index), schedule_date=cutoff.date())
            outcome = SimpleNamespace(home_code="BOS", winner_code="BOS")
            examples.append(SimpleNamespace(game=game, cutoff=cutoff, outcome=outcome))
            candidate.append(Forecast(game.game_id, cutoff, Decimal("0.8"), Decimal("0.2"), "candidate"))
            reference.append(Forecast(game.game_id, cutoff, Decimal("0.5"), Decimal("0.5"), "reference"))

        scores = experiment._blocked_uncertainty(examples, candidate, reference)
        self.assertEqual(scores["blocks"], 2)
        self.assertAlmostEqual(scores["brier_ci_95"][0], -0.21)
        self.assertAlmostEqual(scores["brier_ci_95"][1], -0.21)
        with self.assertRaisesRegex(DataError, "match game and cutoff"):
            experiment._blocked_uncertainty(examples, candidate, reference[::-1])
