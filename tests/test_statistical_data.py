"""Synthetic regression tests for the frozen dataset reader."""

from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from math import log
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from marketmind_dashboard.historical_input import TEAM_CODES
from marketmind_dashboard.models import DataError, NBA_SCHEDULED
from marketmind_dashboard.statistical_data import FEATURE_KEYS, load_season


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


class FrozenSeasonTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.bundle = Path(folder.name)
        self.features = []
        self.labels = []
        self.season = "2024-25"
        self.source_id = "1" * 64
        selection = tuple(TEAM_CODES)
        for round_no in range(82):
            day = date(2024, 10, 1) + timedelta(days=round_no)
            tipoff = datetime(day.year, day.month, day.day, 18, tzinfo=timezone.utc)
            for pairing, (home, away) in enumerate(zip(selection[::2], selection[1::2]), 1):
                match = {
                    "game_id": f"balldontlie:{round_no * 15 + pairing}",
                    "season": self.season,
                    "schedule_date": day.isoformat(),
                    "tipoff_utc": tipoff.isoformat(),
                    "home_team_id": home,
                    "away_team_id": away,
                }
                values = dict.fromkeys(FEATURE_KEYS)
                values.update(elo_home_win_probability=0.6, elo_away_win_probability=0.4,
                              elo_home_log_odds=log(0.6 / 0.4))
                self.features.append({
                    **match,
                    "forecast_cutoff_utc": (tipoff - timedelta(hours=1)).isoformat(),
                    "cutoff_basis": "reconstructed_tipoff",
                    "sample_kind": "historical_reconstruction",
                    "target_source_ids": [self.source_id],
                    "schedule_source_id": None,
                    "features": values,
                    "missing": {key: "unavailable" for key, value in values.items() if value is None},
                })
                home_win = pairing % 2
                self.labels.append({
                    **match, "source_ids": [self.source_id],
                    "home_score": 100 + home_win, "away_score": 101 - home_win, "home_win": home_win,
                })
        self.manifest = {
            "dataset_schema_version": "nba-history-dataset-v2",
            "input_schema_version": "nba-history-input-v2",
            "game_id_namespace": "balldontlie",
            "feature_version": "nba-pregame-features-v1",
            "elo_model_version": "nba-elo-v1",
            "sample_kind": "historical_reconstruction",
            "coverage_status": "complete_seasons",
            "forecast_lead_minutes": 60,
            "reconstruction_result_minimum_age_hours": 24,
            "rolling_windows": [5, 10],
            "elo_logit_clip": 1e-6,
            "sources": {self.source_id: {}},
            "issues": [],
            "skipped_targets": [],
            "coverage": {
                self.season: {
                    "complete": True,
                    "expected_games": 1230,
                    "usable_finals": 1230,
                    "feature_rows": 1230,
                    "teams": {
                        code: {"nba_team_id": team_id, "expected_games": 82, "usable_finals": 82}
                        for team_id, code in TEAM_CODES.items()
                    },
                },
            },
        }

    def _write_bundle(self):
        digests = {}
        for filename, rows in (("features.jsonl", self.features), ("labels.jsonl", self.labels)):
            content = b"".join(_canonical(row) + b"\n" for row in rows)
            (self.bundle / filename).write_bytes(content)
            digests[filename] = sha256(content).hexdigest()
        manifest = {**self.manifest, "artifacts_sha256": digests}
        dataset_id = sha256(_canonical(manifest)).hexdigest()
        (self.bundle / "manifest.json").write_bytes(_canonical({**manifest, "dataset_id": dataset_id}) + b"\n")
        return dataset_id

    def _load(self):
        return load_season(self.bundle, self.season, expected_dataset_id=self._write_bundle())

    def test_selected_season_joins_and_never_parses_other_season_outcomes(self):
        # Nonfinite holdout data would trigger the strict decoder if read.
        self.labels.append({"season": "2025-26", "home_score": float("nan")})
        examples = self._load()
        self.assertEqual(len(examples), 1230)
        first = examples[0]
        self.assertEqual(first.season, self.season)
        self.assertEqual(first.game.game_id, first.outcome.game_id)
        self.assertEqual(first.game.status, NBA_SCHEDULED)
        self.assertIsNone(first.game.home_score)
        self.assertIsNone(first.game.away_score)
        self.assertEqual(first.game.tipoff - first.cutoff, timedelta(hours=1))
        self.assertEqual(first.outcome.winner_code, first.game.home.code)
        self.assertEqual(set(first.values), FEATURE_KEYS)
        self.assertEqual(first.values["elo_home_win_probability"], 0.6)
        self.assertTrue(all(example.season == self.season for example in examples))

    def test_pinned_manifest_and_artifact_integrity(self):
        dataset_id = self._write_bundle()
        with self.assertRaisesRegex(DataError, "expected manifest digest"):
            load_season(self.bundle, self.season, expected_dataset_id="0" * 64)
        path = self.bundle / "labels.jsonl"
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaisesRegex(DataError, "labels.jsonl.*digest"):
            load_season(self.bundle, self.season, expected_dataset_id=dataset_id)

    def test_game_identity_must_match(self):
        first = self.labels[0]
        first["home_team_id"], first["away_team_id"] = first["away_team_id"], first["home_team_id"]
        with self.assertRaisesRegex(DataError, "matchup identities"):
            self._load()

    def test_scores_and_win_label_must_agree(self):
        self.labels[0]["home_win"] = 0
        with self.assertRaisesRegex(DataError, "contradicts final scores"):
            self._load()

    def test_duplicate_game_is_rejected(self):
        self.labels.append(self.labels[0])
        with self.assertRaisesRegex(DataError, "duplicate game ID"):
            self._load()

    def test_incorrect_cutoff_is_rejected(self):
        self.features[0]["forecast_cutoff_utc"] = self.features[0]["tipoff_utc"]
        with self.assertRaisesRegex(DataError, "60 minutes before tipoff"):
            self._load()

    def test_model_inputs_reject_unknown_keys_and_nonfinite_values(self):
        values = self.features[0]["features"]
        values["winner"] = 1
        with self.assertRaisesRegex(DataError, "allowlist"):
            self._load()
        del values["winner"]
        values["elo_home_log_odds"] = float("nan")
        with self.assertRaisesRegex(DataError, "invalid features"):
            self._load()

    def test_cohort_must_cover_the_complete_season(self):
        self.labels.pop()
        self.features.pop()
        with self.assertRaisesRegex(DataError, "complete regular-season coverage"):
            self._load()


if __name__ == "__main__":
    unittest.main()
