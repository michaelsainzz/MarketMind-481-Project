"""History-only fixtures and cutoff tests for the MM-901 data contract."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from marketmind_dashboard import elo, historical as history, nba
from marketmind_dashboard.historical_input import INPUT_VERSION, TEAM_CODES
from marketmind_dashboard.models import DataError


ATL, BOS, CLE = 1610612737, 1610612738, 1610612739
ORIGIN = "https://example.test/nba-history"
EVIDENCE = "https://example.test/nba-result-times"
BASE = datetime(2025, 11, 1, 20, tzinfo=timezone.utc)
GRAB = BASE + timedelta(days=60)


def game(number, day, *, hour=0, home=ATL, away=BOS, points=(100, 90), **extras):
    tipoff = BASE + timedelta(days=day, hours=hour)
    return {
        "game_id": f"00225{number:05d}",
        "schedule_date": tipoff.date().isoformat(),
        "tipoff_utc": tipoff.isoformat(),
        "home_team_id": home,
        "away_team_id": away,
        "home_score": points[0],
        "away_score": points[1],
        **extras,
    }


def archive(game, **changes):
    return {
        **{key: value for key, value in game.items() if key not in ("home_score", "away_score")},
        **changes,
    }


def read_rows(directory, artifact="features"):
    return {
        row["game_id"]: row
        for line in (directory / f"{artifact}.jsonl").read_text().splitlines()
        if (row := json.loads(line))
    }


class HistoricalPipelineTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.out = self.base / "dataset"

    def write(self, rows, *, basename="results.json", observed=GRAB, **extras):
        source = self.base / basename
        source.write_text(json.dumps({
            "schema_version": INPUT_VERSION,
            "source": {"url": ORIGIN, "observed_at": observed.isoformat()},
            "games": rows,
            **extras,
        }), encoding="utf-8")
        return source

    def schedule(self, basename, observed, rows, *, complete_through=None):
        complete_through = complete_through or observed.date()
        return self.write([], basename=basename, observed=observed, schedule={
            "season": "2025-26", "complete_through": complete_through.isoformat(), "games": rows,
        })

    def test_original_fixture_produces_reproducible_exploratory_dataset(self):
        fixture = Path("docs/examples/nba-elo-backtest-2026-12-01.json")
        normalized = history.normalize_nba(fixture)
        original = nba.load_saved_schedule(fixture)
        self.assertTrue(normalized["source"]["url"].startswith("https://"))
        self.assertEqual(normalized["source"]["url"], original.source.url)
        self.assertEqual(datetime.fromisoformat(normalized["source"]["observed_at"]), original.source.observed_at)
        source = self.base / "nba.json"
        source.write_text(json.dumps(normalized), encoding="utf-8")
        first = history.build_dataset([source], self.out)
        again = history.build_dataset([source], self.base / "again")
        self.assertEqual(first, again)
        self.assertEqual(len(read_rows(self.out)), 296)
        self.assertEqual(len(read_rows(self.out, "labels")), 296)
        self.assertEqual(first["coverage_status"], "exploratory")
        self.assertEqual(first["coverage"]["2026-27"]["teams"]["ATL"]["nba_team_id"], ATL)
        self.assertEqual(first["coverage"]["2026-27"]["expected_games"], 1230)
        self.assertEqual(first["missing_feature_counts"]["home_rest_days"], 296)
        for name, digest in first["artifacts_sha256"].items():
            self.assertEqual(sha256((self.out / name).read_bytes()).hexdigest(), digest)
        with self.assertRaisesRegex(DataError, "output already exists"):
            history.build_dataset([source], self.out)

    def test_rolls_only_available_past_results_and_never_uses_target_score(self):
        earlier = [game(day + 1, day) for day in range(10)]
        known_late = game(20, 10, points=(75, 130),
                          result_available_at=(BASE + timedelta(days=12)).isoformat(),
                          result_evidence_url=EVIDENCE)
        target = game(21, 11)
        future = game(22, 15, points=(40, 90))
        source = self.write([target, known_late, future, *reversed(earlier)])
        history.build_dataset([source], self.out)
        first = read_rows(self.out)[target["game_id"]]
        features = first["features"]
        self.assertEqual(features["win_rate_diff_5"], 1.0)
        self.assertEqual(features["point_diff_diff_10"], 20.0)
        self.assertEqual(first["result_eligibility_counts"], {"reconstructed": 10, "timestamped": 0})
        self.assertEqual(first["elo_history_count"], 10)
        self.assertNotIn(known_late["game_id"], first["home_rolling_history_ids"])
        self.assertNotIn("home_score", first)
        self.assertEqual(read_rows(self.out, "labels")[target["game_id"]]["home_win"], 1)
        source = self.write([dict(target, home_score=80), known_late, future, *earlier])
        alternate = self.base / "changed-label"
        history.build_dataset([source], alternate)
        self.assertEqual(read_rows(alternate)[target["game_id"]]["features"], features)
        self.assertEqual(read_rows(alternate, "labels")[target["game_id"]]["home_win"], 0)

    def test_exact_available_form_and_stricter_elo_replay_use_distinct_rules(self):
        prior = game(1, 0, hour=2, result_available_at=(BASE + timedelta(hours=5)).isoformat(),
                     result_evidence_url=EVIDENCE)
        target = game(2, 1)
        path = self.write([prior, target])
        history.build_dataset([path], self.out)
        row = read_rows(self.out)[target["game_id"]]
        self.assertEqual(row["result_eligibility_counts"], {"reconstructed": 0, "timestamped": 1})
        self.assertEqual(row["home_rolling_history_ids"], [prior["game_id"]])
        self.assertEqual(row["elo_history_count"], 0)
        self.assertIsNone(row["features"]["elo_home_log_odds"])

    def test_elo_matches_phase_zero_for_same_replay_population(self):
        earlier, target = game(1, 0, is_neutral=True), game(2, 2)
        source = self.write([earlier, target])
        history.build_dataset([source], self.out)
        row = read_rows(self.out)[target["game_id"]]
        from marketmind_dashboard.historical_input import load_inputs
        prior_final, target_final = load_inputs([source]).finals
        cutoff = datetime.fromisoformat(row["forecast_cutoff_utc"])
        forecast = elo.predict(
            history._game(target_final.match),
            nba.Schedule("2025-26", (history._game(prior_final.match, scores=(100, 90)),),
                         nba.Source(ORIGIN, GRAB)),
            cutoff=cutoff, backtest=True,
        )
        self.assertEqual(row["features"]["elo_home_win_probability"], float(forecast.home_win_probability))

    def test_rest_and_venue_need_as_of_schedule_and_detect_revisions(self):
        past = game(1, 0)
        target = game(2, 1, is_neutral=True)
        results = self.write([past, target])
        tip = datetime.fromisoformat(target["tipoff_utc"])
        old = self.schedule("old.json", tip - timedelta(hours=10),
                            [archive(past), archive(target, is_neutral=False)])
        later = self.schedule("late.json", tip - timedelta(minutes=20),
                              [archive(past), archive(target, is_neutral=True)])
        history.build_dataset([results, later, old], self.out)
        row = read_rows(self.out)[target["game_id"]]
        self.assertEqual(row["cutoff_basis"], "archived_schedule")
        self.assertIs(row["features"]["home_back_to_back"], True)
        self.assertEqual(row["features"]["away_rest_days"], 0)
        self.assertIs(row["features"]["venue_is_neutral"], False)

        revised = self.schedule("revised.json", tip - timedelta(hours=2), [
            archive(past), archive(target, tipoff_utc=(tip + timedelta(hours=1)).isoformat()),
        ])
        output = self.base / "revised"
        manifest = history.build_dataset([results, old, revised], output)
        self.assertNotIn(target["game_id"], read_rows(output))
        self.assertIn(target["game_id"], read_rows(output, "labels"))
        self.assertEqual(manifest["skipped_targets"], [
            {"game_id": target["game_id"], "reason": "target_schedule_revision"},
        ])

    def test_coverage_conflicts_strict_gate_and_reordered_inputs(self):
        past, target = game(1, 0), game(2, 4)
        first = self.write([past, target, target])
        second = self.write([dict(past, home_score=85), game(3, 2, home=True)],
                            basename="other.json")
        manifest = history.build_dataset([first, second], self.out)
        reversed_manifest = history.build_dataset([second, first], self.base / "reverse")
        self.assertEqual(manifest, reversed_manifest)
        self.assertEqual(manifest["coverage"]["2025-26"]["duplicate_rows_collapsed"], 1)
        self.assertEqual({issue["kind"] for issue in manifest["issues"]},
                         {"invalid_final", "conflicting_final"})
        self.assertEqual(set(read_rows(self.out)), {target["game_id"]})
        strict = self.base / "strict"
        with self.assertRaisesRegex(DataError, "at least two complete seasons"):
            history.build_dataset([first, second], strict, require_complete=True)
        self.assertFalse(strict.exists())

    def test_synthetic_dataset_cannot_be_mixed_with_historical_sources(self):
        synthetic = self.write([game(1, 0)], synthetic=True)
        manifest = history.build_dataset([synthetic], self.out)
        self.assertEqual(manifest["coverage_status"], "synthetic")
        self.assertEqual(next(iter(read_rows(self.out).values()))["sample_kind"], "synthetic")
        real = self.write([game(2, 1)], basename="real.json")
        with self.assertRaisesRegex(DataError, "cannot share a dataset"):
            history.build_dataset([synthetic, real], self.base / "mixed")

    def test_late_schedule_does_not_prove_rest_or_target_venue(self):
        target = game(1, 3, is_neutral=True)
        later = self.schedule("late.json", BASE + timedelta(days=3), [archive(target)])
        history.build_dataset([self.write([target]), later], self.out)
        row = read_rows(self.out)[target["game_id"]]
        self.assertEqual(row["cutoff_basis"], "reconstructed_tipoff")
        self.assertIsNone(row["features"]["venue_is_neutral"])
        self.assertIsNone(row["features"]["home_back_to_back"])
        self.assertEqual(row["missing"]["home_rest_days"], "no_archive_at_cutoff")

    def test_backfilled_tipoff_does_not_change_archived_schedule_rest(self):
        past = game(1, 0)
        target = game(2, 2)
        tip = datetime.fromisoformat(target["tipoff_utc"])
        snapshot = self.schedule("before.json", tip - timedelta(hours=2),
                                 [archive(past), archive(target)])
        base = self.write([past, target])
        history.build_dataset([base, snapshot], self.out)
        at_cutoff = read_rows(self.out)[target["game_id"]]["features"]
        self.assertEqual(at_cutoff["home_rest_days"], 1)

        revised = self.write([game(1, 0, hour=1), target], basename="revised-final.json")
        output = self.base / "reconstructed"
        history.build_dataset([revised, snapshot], output)
        changed_final = read_rows(output)[target["game_id"]]["features"]
        self.assertEqual(changed_final["home_rest_days"], at_cutoff["home_rest_days"])
        self.assertEqual(changed_final["away_back_to_back"], at_cutoff["away_back_to_back"])

    def test_absent_target_is_skipped_only_when_schedule_attests_coverage(self):
        past, target = game(1, 0), game(2, 2)
        results = self.write([past, target])
        observed_at = datetime.fromisoformat(target["tipoff_utc"]) - timedelta(hours=2)
        partial = self.schedule("partial.json", observed_at, [archive(past)],
                                complete_through=observed_at.date() - timedelta(days=1))
        history.build_dataset([results, partial], self.out)
        row = read_rows(self.out)[target["game_id"]]
        self.assertEqual(row["cutoff_basis"], "reconstructed_tipoff")
        self.assertEqual(row["missing"]["home_rest_days"], "target_missing_from_archive")

        complete = self.schedule("complete.json", observed_at, [archive(past)])
        output = self.base / "complete"
        manifest = history.build_dataset([results, complete], output)
        self.assertNotIn(target["game_id"], read_rows(output))
        self.assertIn(target["game_id"], read_rows(output, "labels"))
        self.assertEqual(manifest["skipped_targets"], [
            {"game_id": target["game_id"], "reason": "target_absent_from_complete_archive"},
        ])

    def test_simultaneous_same_team_finals_are_quarantined_from_strict_coverage(self):
        rows = []
        for year_offset in (0, 1):
            teams = list(TEAM_CODES)
            for game_day in range(82):
                for slot, (home, away) in enumerate(zip(teams[:15], reversed(teams[15:]))):
                    row = game(game_day * 15 + slot + 1, game_day * 2, home=home, away=away)
                    if year_offset:
                        shifted = datetime.fromisoformat(row["tipoff_utc"]) + timedelta(days=365)
                        row.update(schedule_date=shifted.date().isoformat(), tipoff_utc=shifted.isoformat(),
                                   game_id="00226" + row["game_id"][5:])
                    rows.append(row)
                teams = [teams[0], teams[-1], *teams[1:-1]]
        observed_at = BASE + timedelta(days=600)
        source = self.write(rows, observed=observed_at)
        valid = history.build_dataset([source], self.out, require_complete=True)
        self.assertEqual(valid["coverage_status"], "complete_seasons")
        self.assertTrue(all(season["usable_finals"] == 1230 for season in valid["coverage"].values()))

        original, moved = rows[0], rows[15]
        moved["schedule_date"] = original["schedule_date"]
        moved["tipoff_utc"] = original["tipoff_utc"]
        source = self.write(rows, observed=observed_at)
        strict = self.base / "strict-invalid"
        with self.assertRaisesRegex(DataError, "at least two complete seasons"):
            history.build_dataset([source], strict, require_complete=True)
        self.assertFalse(strict.exists())
        exploratory = self.base / "invalid-exploratory"
        audited = history.build_dataset([source], exploratory)
        atl_issue = next(issue for issue in audited["issues"] if issue["team_id"] == ATL)
        self.assertEqual(atl_issue["kind"], "simultaneous_team_games")
        self.assertEqual(atl_issue["game_ids"], [original["game_id"], moved["game_id"]])
        self.assertTrue(set(atl_issue["game_ids"]).isdisjoint(read_rows(exploratory, "labels")))
        self.assertEqual(audited["coverage_status"], "exploratory")

    def test_same_team_at_different_times_on_same_date_is_not_a_simultaneous_conflict(self):
        morning = game(1, 0, hour=-5)
        evening = game(2, 0, hour=2, away=CLE)
        manifest = history.build_dataset([self.write([morning, evening])], self.out)
        self.assertEqual(manifest["issues"], [])
        self.assertEqual(set(read_rows(self.out, "labels")), {morning["game_id"], evening["game_id"]})
