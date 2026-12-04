"""MM-908 experimental forecast: frozen-model loading, MM-901 inputs and the dashboard pilot.

The frozen artifact here is SYNTHETIC: hand-set coefficients wrapped in the real
MM-902 specification and hash so it passes the same validation as the private
reviewed artifact. Its probabilities say nothing about real model quality.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import json
from math import exp, log
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from marketmind_dashboard import elo, experimental, live, nba, replay
from marketmind_dashboard import statistical_experiment as mm902
from marketmind_dashboard.models import DataError, Forecast, Source
from marketmind_dashboard.statistical_model import LogisticModel
from tests.test_nba_003_dashboard import PREGAME, TIPOFF
from tests.test_nba_003_live import fetch_with, scoreboard_payload
from tests.test_nba_006_elo import CUTOFF, TARGET, final, schedule


APP = Path(__file__).resolve().parents[1] / "app.py"
FULL_COEFFICIENTS = (1.0, 0.02, 0.5, 0.01, 0.3)  # order of experimental.INPUTS
INTERCEPT = 0.1


def synthetic_frozen(directory: Path) -> tuple[Path, str]:
    """Write a SYNTHETIC frozen.json that passes MM-902's hash and protocol checks."""
    models = {}
    for version, names in mm902.FEATURES.items():
        width = len(names)
        coefficients = FULL_COEFFICIENTS if version == mm902.FULL else (0.5,) * width
        fit = LogisticModel((0.0,) * width, (1.0,) * width, coefficients, INTERCEPT, 0.001, 5)
        models[version] = {"fit": fit.to_dict(), "validation_grid": [], "selected": {}}
    frozen = {"specification": mm902._specification(), "development_eligible_games": {}, "models": models}
    freeze_id = mm902._digest(frozen)
    path = directory / "frozen.json"
    path.write_bytes(mm902._encoded({**frozen, "freeze_id": freeze_id}))
    return path, freeze_id


def expected_probability(values: dict[str, float | None]) -> float:
    logit = INTERCEPT + sum(
        coefficient * (0.0 if values[key] is None else values[key])
        for key, coefficient in zip(experimental.INPUTS, FULL_COEFFICIENTS)
    )
    return 1 / (1 + exp(-logit))


class FrozenArtifactTest(unittest.TestCase):
    def test_only_the_pinned_valid_freeze_loads(self):
        with TemporaryDirectory() as directory:
            path, freeze_id = synthetic_frozen(Path(directory))
            loaded = experimental.load_frozen(path, expected_freeze_id=freeze_id)
            self.assertEqual(loaded.freeze_id, freeze_id)
            self.assertEqual(len(loaded.model.coefficients), len(experimental.INPUTS))

            with self.assertRaisesRegex(DataError, "not the reviewed freeze"):
                experimental.load_frozen(path)  # default pin is the real reviewed freeze

            tampered = json.loads(path.read_text(encoding="utf-8"))
            tampered["models"][mm902.FULL]["fit"]["intercept"] = 9.0
            path.write_text(json.dumps(tampered), encoding="utf-8")
            with self.assertRaisesRegex(DataError, "invalid"):
                experimental.load_frozen(path, expected_freeze_id=freeze_id)

            with self.assertRaisesRegex(DataError, "could not be read"):
                experimental.load_frozen(Path(directory) / "missing.json", expected_freeze_id=freeze_id)

    def test_bundled_reviewed_artifact_loads_without_configuration(self):
        model, reason = experimental.configured_model({})
        self.assertIsNone(reason)
        self.assertEqual(model.freeze_id, experimental.REVIEWED_FREEZE_ID)
        self.assertEqual(model.path, experimental.BUNDLED_ARTIFACT)

    def test_bundled_artifact_holds_coefficients_only(self):
        frozen = json.loads(experimental.BUNDLED_ARTIFACT.read_text(encoding="utf-8"))
        self.assertEqual(set(frozen), {"development_eligible_games", "freeze_id", "models", "specification"})
        self.assertLess(experimental.BUNDLED_ARTIFACT.stat().st_size, 16_000)

    def test_environment_overrides_and_missing_artifact_explains_how_to_enable_it(self):
        with patch.object(experimental, "BUNDLED_ARTIFACT", experimental.BUNDLED_ARTIFACT.with_name("absent-frozen.json")):
            model, reason = experimental.configured_model({})
        self.assertIsNone(model)
        self.assertIn(experimental.ARTIFACT_ENV, reason)
        self.assertIn("missing from this copy", reason)
        model, reason = experimental.configured_model({experimental.ARTIFACT_ENV: "nowhere/frozen.json"})
        self.assertIsNone(model)
        self.assertIn("Model unavailable", reason)


class InputTest(unittest.TestCase):
    """Formulas follow marketmind_dashboard/historical.py (MM-901 contract)."""

    def history(self):
        # Home team CLE: five prior finals as home side; IND (away) appears in each as away side.
        margins = (10, -4, 6, 3, -1)  # CLE margin in each game, most recent last
        return [
            final(f"00226000{index:02d}", days=10 - index,
                  home_score=100 + max(margin, 0), away_score=100 + max(-margin, 0))
            for index, margin in enumerate(margins)
        ]

    def elo_forecast(self, games, **changes):
        return elo.predict(TARGET, schedule(*games), cutoff=CUTOFF, **changes)

    def test_rolling_differences_and_insufficient_history(self):
        games = self.history()
        forecast = self.elo_forecast(games)
        values, missing, counts = experimental.build_inputs(TARGET, games, forecast)
        # CLE won 3 of 5 (+14 total); IND is the opponent in the same games: 2 wins, -14.
        self.assertEqual(values["win_rate_diff_5"], (3 - 2) / 5)
        self.assertEqual(values["point_diff_diff_5"], (14 - (-14)) / 5)
        self.assertIsNone(values["win_rate_diff_10"])
        self.assertEqual(missing, {"win_rate_diff_10": "insufficient_history",
                                   "point_diff_diff_10": "insufficient_history"})
        self.assertEqual(counts, {"CLE": 5, "IND": 5})
        home = float(forecast.home_win_probability)
        self.assertAlmostEqual(values["elo_home_log_odds"], log(home / (1 - home)))

    def test_elo_log_odds_are_clipped_like_training(self):
        certain = Forecast(TARGET.game_id, CUTOFF, Decimal(1), Decimal(0), elo.MODEL_VERSION)
        values, _, _ = experimental.build_inputs(TARGET, [], certain)
        clip = 1 - 1e-6
        self.assertAlmostEqual(values["elo_home_log_odds"], log(clip / (1 - clip)))


class PredictTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path, freeze_id = synthetic_frozen(Path(directory.name))
        self.frozen = experimental.load_frozen(path, expected_freeze_id=freeze_id)
        self.games = InputTest().history()
        self.history = schedule(*self.games)
        self.elo = elo.predict(TARGET, self.history, cutoff=CUTOFF)

    def test_probability_cutoff_and_provenance_follow_elo(self):
        result = experimental.predict(self.frozen, TARGET, self.history, self.elo)
        forecast = result.forecast
        self.assertEqual(forecast.model_version, "nba-logistic-full-v1")
        self.assertEqual(forecast.cutoff, self.elo.cutoff)
        self.assertEqual(forecast.source, self.history.source)
        self.assertEqual(forecast.home_win_probability + forecast.away_win_probability, 1)
        self.assertAlmostEqual(float(forecast.home_win_probability),
                               expected_probability(result.values), places=7)
        self.assertEqual(result.freeze_id, self.frozen.freeze_id)

    def test_requires_a_pregame_elo_forecast(self):
        with self.assertRaisesRegex(DataError, "requires an eligible Elo forecast"):
            experimental.predict(self.frozen, TARGET, self.history, None)
        other = replace(self.elo, model_version="test-model")
        with self.assertRaisesRegex(DataError, "requires an eligible Elo forecast"):
            experimental.predict(self.frozen, TARGET, self.history, other)
        late = replace(self.elo, cutoff=TARGET.tipoff)
        with self.assertRaisesRegex(DataError, "outside the pregame"):
            experimental.predict(self.frozen, TARGET, self.history, late)
        result, issue = experimental.for_game(self.frozen, TARGET, self.history, None)
        self.assertIsNone(result)
        self.assertIn("Elo", issue)

    def test_results_at_or_after_cutoff_never_enter_the_inputs(self):
        leaked = replace(final("0022600099", days=0, home_score=150, away_score=80),
                         tipoff=CUTOFF + timedelta(minutes=1))
        baseline = experimental.predict(self.frozen, TARGET, self.history, self.elo)
        with_leak = experimental.predict(self.frozen, TARGET, schedule(*self.games, leaked), self.elo)
        self.assertEqual(baseline.values, with_leak.values)
        self.assertEqual(baseline.forecast, with_leak.forecast)

    def test_saved_replay_uses_the_elo_backtest_history(self):
        matchup = replay.load_replay(replay.DEFAULT_SNAPSHOT, history_path=replay.DEFAULT_HISTORY)
        saved = nba.load_saved_schedule(replay.DEFAULT_HISTORY)
        result, issue = experimental.for_game(self.frozen, matchup.game, saved, matchup.forecast, backtest=True)
        self.assertIsNone(issue)
        self.assertEqual(result.forecast.cutoff, matchup.forecast.cutoff)
        self.assertEqual(result.missing, {})  # both teams have 10+ finals by Dec 1
        self.assertTrue(all(count >= 10 for count in result.history_counts.values()))


class LiveSlateTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path, freeze_id = synthetic_frozen(Path(directory.name))
        self.frozen = experimental.load_frozen(path, expected_freeze_id=freeze_id)

    def test_experimental_forecast_shares_the_elo_schedule(self):
        games = InputTest().history()
        history = nba.Schedule("2026-27", tuple(games), Source(nba.SCHEDULE_URL, CUTOFF))
        slate = live.load_live_slate(fetch=fetch_with(scoreboard_payload()),
                                     schedule_loader=lambda: history, experimental_model=self.frozen)
        (matchup,) = slate.matchups
        result = slate.experimental[matchup.game.game_id]
        self.assertEqual(result.forecast.cutoff, matchup.forecast.cutoff)
        self.assertEqual(result.forecast.source, matchup.forecast.source)

    def test_failed_history_gives_a_reason_and_keeps_the_market(self):
        def broken():
            raise DataError("HTTP 403")

        slate = live.load_live_slate(fetch=fetch_with(scoreboard_payload()),
                                     schedule_loader=broken, experimental_model=self.frozen)
        (matchup,) = slate.matchups
        self.assertEqual(slate.experimental, {})
        self.assertIn("unavailable", slate.experimental_issues[matchup.game.game_id])
        self.assertTrue(matchup.market_available)


class DashboardPilotTest(unittest.TestCase):
    def setUp(self):
        st.cache_resource.clear()
        self.addCleanup(st.cache_resource.clear)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path, self.freeze_id = synthetic_frozen(Path(directory.name))
        clock = patch.object(live, "utc_now", lambda: PREGAME)
        clock.start()
        self.addCleanup(clock.stop)

    def open_replay(self, environ):
        with (patch.dict(os.environ, environ, clear=False),
              patch.object(experimental, "BUNDLED_ARTIFACT", experimental.BUNDLED_ARTIFACT.with_name("absent-frozen.json"))):
            if not environ:
                os.environ.pop(experimental.ARTIFACT_ENV, None)
            return AppTest.from_file(str(APP), default_timeout=20).run()

    def test_replay_shows_both_forecasts_separately_from_prices(self):
        with (patch.object(experimental, "REVIEWED_FREEZE_ID", self.freeze_id),
              patch.object(replay, "load_saved_schedule", wraps=nba.load_saved_schedule) as read_history):
            app = self.open_replay({experimental.ARTIFACT_ENV: str(self.path)})
        read_history.assert_called_once_with(replay.DEFAULT_HISTORY)
        self.assertFalse(app.exception)
        headers = [item.value for item in app.header]
        self.assertEqual(headers[:3], ["Elo Win Forecast", experimental.PANEL_TITLE, "Kalshi prices"])
        metrics = {m.label: m.value for m in app.metric}
        self.assertIn("Cleveland Cavaliers · model", metrics)
        self.assertIn("Cleveland Cavaliers · experimental", metrics)
        self.assertEqual(metrics["Cleveland Cavaliers"], "55¢")
        captions = " ".join(c.value for c in app.caption)
        self.assertIn("nba-logistic-full-v1 · freeze " + self.freeze_id[:16], captions)
        self.assertIn("missed the calibration gate", captions)
        self.assertIn("Not model inputs", captions)
        inputs = app.table[0].value
        self.assertEqual(list(inputs["Status"]), ["available"] * 5)

    def test_missing_replay_history_keeps_the_market(self):
        with (patch.object(experimental, "REVIEWED_FREEZE_ID", self.freeze_id),
              patch.object(replay, "DEFAULT_HISTORY", self.path.with_name("missing.json"))):
            app = self.open_replay({experimental.ARTIFACT_ENV: str(self.path)})
        self.assertFalse(app.exception)
        info = " ".join(item.value for item in app.info)
        self.assertIn("Could not read schedule file", info)
        self.assertIn("NBA final-score history is unavailable", info)
        self.assertEqual({item.label: item.value for item in app.metric},
                         {"Indiana Pacers": "47¢", "Cleveland Cavaliers": "55¢"})

    def test_unconfigured_or_unreviewed_artifact_shows_a_reason_and_keeps_elo(self):
        app = self.open_replay({})
        self.assertFalse(app.exception)
        self.assertTrue(any(experimental.ARTIFACT_ENV in item.value for item in app.info))
        self.assertIn("Cleveland Cavaliers · model", {m.label for m in app.metric})
        self.assertNotIn("Cleveland Cavaliers · experimental", {m.label for m in app.metric})

        st.cache_resource.clear()
        app = self.open_replay({experimental.ARTIFACT_ENV: str(self.path)})  # synthetic, not reviewed
        self.assertTrue(any("not the reviewed freeze" in item.value for item in app.info))

    def test_live_pilot_keeps_the_pregame_gate(self):
        games = InputTest().history()
        history = nba.Schedule("2026-27", tuple(games), Source(nba.SCHEDULE_URL, CUTOFF))
        frozen = experimental.load_frozen(self.path, expected_freeze_id=self.freeze_id)

        real_load = live.load_live_slate

        def slate(**_kwargs):
            return real_load(fetch=fetch_with(scoreboard_payload()),
                                        schedule_loader=lambda: history, experimental_model=frozen)

        with (patch.object(experimental, "REVIEWED_FREEZE_ID", self.freeze_id),
              patch.dict(os.environ, {experimental.ARTIFACT_ENV: str(self.path)}),
              patch.object(live, "load_live_slate", slate)):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
            app.sidebar.radio[0].set_value("Live today").run()
            self.assertFalse(app.exception)
            labels = {m.label for m in app.metric}
            self.assertIn("Cleveland Cavaliers · experimental", labels)
            self.assertIn("Cleveland Cavaliers · model", labels)

            with patch.object(live, "utc_now", lambda: TIPOFF):
                app.run()
            labels = {m.label for m in app.metric}
            self.assertNotIn("Cleveland Cavaliers · experimental", labels)
            self.assertNotIn("Cleveland Cavaliers · model", labels)
            withdrawn = [item.value for item in app.info if "game has started" in item.value]
            self.assertEqual(len(withdrawn), 4)  # Elo, experimental, MM-908-B preview, MM-908-A comparison


class PairedExportTest(unittest.TestCase):
    """Observation-log export with distinct model IDs and row-level provenance."""

    def experimental_row(self, home="0.7", **changes):
        from tests.test_nba_003_evaluation import real_row

        base = real_row()
        fields = {
            "model_version": elo.MODEL_VERSION,
            "forecast_cutoff": base.nba_observed_at,
            "home_win_probability": Decimal("0.6"),
            "away_win_probability": Decimal("0.4"),
            "forecast_source_url": nba.SCHEDULE_URL,
            "forecast_source_observed_at": base.nba_observed_at - timedelta(seconds=1),
            "experimental_model_version": experimental.MODEL_VERSION,
            "experimental_freeze_id": experimental.REVIEWED_FREEZE_ID,
            "experimental_cutoff": base.nba_observed_at,
            "experimental_home_win_probability": Decimal(home),
            "experimental_away_win_probability": Decimal(1) - Decimal(home),
            "experimental_missing_inputs": "win_rate_diff_10=insufficient_history",
        }
        return replace(base, **{**fields, **changes})

    def test_round_trip_keeps_both_models_and_upgrades_older_logs(self):
        from marketmind_dashboard import evaluation
        from tests.test_nba_003_evaluation import real_row

        row = self.experimental_row()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "observations.csv"
            # An existing log in the previous (pre-MM-908) format.
            old = real_row()
            header = evaluation.SOURCE_COLUMNS
            values = [evaluation._cell(getattr(old, name)) for name in header]
            path.write_text(",".join(header) + "\n" + ",".join(values) + "\n", encoding="utf-8")

            evaluation.append_observations(path, [row])
            loaded = evaluation.read_observations(path)
            text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(",".join(evaluation.COLUMNS)))
        self.assertEqual(loaded, [old, row])
        self.assertFalse(loaded[0].has_experimental)
        self.assertTrue(loaded[1].has_experimental)
        self.assertEqual((loaded[1].model_version, loaded[1].experimental_model_version),
                         (loaded[1].model_version, "nba-logistic-full-v1"))
        self.assertNotEqual(loaded[1].model_version, loaded[1].experimental_model_version)

    def test_experimental_uses_the_same_pregame_rules(self):
        late = self.experimental_row(experimental_cutoff=self.experimental_row().tipoff)
        self.assertFalse(late.has_experimental)
        unversioned = self.experimental_row(experimental_freeze_id=None)
        self.assertFalse(unversioned.has_experimental)
        recorded_late = self.experimental_row(logged_at=self.experimental_row().tipoff)
        self.assertFalse(recorded_late.has_experimental)

    def test_imported_invalid_pairs_leave_the_older_valid_pair_eligible(self):
        from marketmind_dashboard import evaluation

        row = self.experimental_row()
        other_cutoff = row.forecast_cutoff + timedelta(minutes=1)
        variants = (
            {"experimental_cutoff": other_cutoff},
            {"model_version": "not-elo"},
            {"experimental_model_version": mm902.REFERENCES[1]},
            {"experimental_freeze_id": "f" * 64},
            {"forecast_source_url": "missing"},
            {"forecast_source_observed_at": None},
            {"forecast_source_observed_at": other_cutoff},
            {"forecast_cutoff": row.forecast_cutoff - timedelta(minutes=1),
             "experimental_cutoff": row.forecast_cutoff - timedelta(minutes=1),
             "forecast_source_observed_at": row.forecast_cutoff - timedelta(minutes=2)},
            {"experimental_home_win_probability": Decimal("NaN")},
            {"experimental_away_win_probability": Decimal("1.2")},
            {"experimental_home_win_probability": Decimal("0.9")},
            {"away_win_probability": Decimal("0")},
        )
        later = replace(row, logged_at=row.logged_at + timedelta(seconds=1))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "observations.csv"
            evaluation.append_observations(path, [row, *(replace(later, **fields) for fields in variants)])
            valid, *invalid = evaluation.read_observations(path)
        for fields, candidate in zip(variants, invalid):
            with self.subTest(fields=fields):
                self.assertFalse(candidate.has_experimental)
                samples = evaluation.select_samples([candidate, valid])
                self.assertEqual(samples.models[row.game_id], valid)
                self.assertEqual(samples.market[row.game_id], candidate)

    def test_live_row_drops_both_forecasts_after_tipoff(self):
        from marketmind_dashboard import evaluation

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path, freeze_id = synthetic_frozen(Path(directory.name))
        frozen = experimental.load_frozen(path, expected_freeze_id=freeze_id)
        matchup = replay.load_replay(replay.DEFAULT_SNAPSHOT, history_path=replay.DEFAULT_HISTORY)
        saved = nba.load_saved_schedule(replay.DEFAULT_HISTORY)
        pilot, _ = experimental.for_game(frozen, matchup.game, saved, matchup.forecast, backtest=True)

        before = evaluation.observation_from_matchup(
            matchup, logged_at=matchup.game.tipoff - timedelta(minutes=5), mode="live", experimental=pilot)
        after = evaluation.observation_from_matchup(
            matchup, logged_at=matchup.game.tipoff, mode="live", experimental=pilot)
        self.assertEqual(before.experimental_freeze_id, freeze_id)
        self.assertEqual(before.experimental_cutoff, before.forecast_cutoff)
        self.assertIsNone(after.experimental_home_win_probability)
        self.assertIsNone(after.home_win_probability)
        other_history = replace(pilot.forecast.source, url="https://example.com/other")
        different_source = replace(pilot, forecast=replace(pilot.forecast, source=other_history))
        with self.assertRaisesRegex(DataError, "must share Elo's cutoff and history"):
            evaluation.observation_from_matchup(
                matchup, logged_at=matchup.game.tipoff - timedelta(minutes=5), mode="live",
                experimental=different_source)

    def test_model_comparison_is_paired_and_separate_from_market(self):
        from marketmind_dashboard import evaluation
        from tests.test_nba_003_evaluation import outcome

        row = self.experimental_row("0.7")  # Elo 0.6 and experimental 0.7 both favor CLE
        no_market = replace(self.experimental_row("0.3"), game_id="0022600999",
                            match_state="no_market", away_ask_cents=None, home_ask_cents=None)
        outcomes = {**outcome(row, "CLE"), **outcome(no_market, "CLE")}
        comparison = evaluation.compare_models([row, no_market], outcomes)
        self.assertEqual((comparison.games_with_both, comparison.resolved), (2, 2))
        self.assertEqual((comparison.elo_correct, comparison.experimental_correct), (2, 1))
        self.assertEqual(comparison.elo_brier, Decimal("0.16"))  # (0.4² + 0.4²) / 2
        self.assertEqual(comparison.experimental_brier, (Decimal("0.09") + Decimal("0.49")) / 2)
        self.assertIn("separately from market coverage", " ".join(comparison.lines()))

    def test_favorite_denominators_exclude_each_models_ties(self):
        from marketmind_dashboard import evaluation
        from tests.test_nba_003_evaluation import outcome

        row = self.experimental_row("0.5")
        other = self.experimental_row("0.7", game_id="0022600999",
                                      home_win_probability=Decimal("0.5"), away_win_probability=Decimal("0.5"))
        outcomes = {**outcome(row, "CLE"), **outcome(other, "CLE")}
        result = evaluation.compare_models([row, other], outcomes)
        self.assertIn("Elo 1/1 (ties 1), experimental 1/1 (ties 1)",
                      " ".join(result.lines()))
        self.assertEqual(result.elo_brier, (Decimal("0.16") + Decimal("0.25")) / 2)
        self.assertEqual(result.experimental_brier, (Decimal("0.25") + Decimal("0.09")) / 2)
        single = evaluation.compare_models([row], outcomes)
        self.assertIn("experimental n/a (ties 1)", " ".join(single.lines()))

    def test_replay_snapshot_logs_the_experimental_forecast(self):
        from marketmind_dashboard import evaluation
        from tests.test_nba_003_cli import run

        with TemporaryDirectory() as directory:
            path, freeze_id = synthetic_frozen(Path(directory))
            log = Path(directory) / "observations.csv"
            with (patch.object(experimental, "REVIEWED_FREEZE_ID", freeze_id),
                  patch.dict(os.environ, {experimental.ARTIFACT_ENV: str(path)}),
                  patch.object(replay, "load_saved_schedule", wraps=nba.load_saved_schedule) as read_history):
                code, out, _ = run("snapshot", "--replay", "--log", str(log))
                (row,) = evaluation.read_observations(log)
                self.assertTrue(row.has_experimental)
                read_history.assert_called_once_with(replay.DEFAULT_HISTORY)
        self.assertEqual(code, 0)
        self.assertIn("Experimental:", out)
        self.assertEqual(row.experimental_model_version, "nba-logistic-full-v1")
        self.assertEqual(row.experimental_cutoff, row.forecast_cutoff)

        with (TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=False),
              patch.object(experimental, "BUNDLED_ARTIFACT", experimental.BUNDLED_ARTIFACT.with_name("absent-frozen.json"))):
            os.environ.pop(experimental.ARTIFACT_ENV, None)
            code, out, _ = run("snapshot", "--replay", "--log", str(Path(directory) / "o.csv"))
        self.assertIn("Experimental forecast not logged", out)

    def test_replay_snapshot_keeps_prices_on_missing_or_malformed_history(self):
        from marketmind_dashboard import evaluation
        from tests.test_nba_003_cli import run

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            path, freeze_id = synthetic_frozen(folder)
            malformed = folder / "malformed.json"
            malformed.write_text("{", encoding="utf-8")
            for history in (folder / "missing.json", malformed):
                with (self.subTest(history=history.name),
                      patch.object(experimental, "REVIEWED_FREEZE_ID", freeze_id),
                      patch.dict(os.environ, {experimental.ARTIFACT_ENV: str(path)}),
                      patch.object(replay, "DEFAULT_HISTORY", history)):
                    log_path = folder / f"{history.stem}.csv"
                    code, out, err = run("snapshot", "--replay", "--log", str(log_path))
                    self.assertEqual(code, 0, err)
                    self.assertIn("Could not read schedule file", out)
                    self.assertIn("NBA final-score history is unavailable", out)
                    row, = evaluation.read_observations(log_path)
                    self.assertFalse(row.has_forecast)
                    self.assertFalse(row.has_experimental)
                    self.assertTrue(row.is_pregame_market)
                    self.assertEqual((row.away_ask_cents, row.home_ask_cents), (Decimal("47"), Decimal("55")))


if __name__ == "__main__":
    unittest.main()
