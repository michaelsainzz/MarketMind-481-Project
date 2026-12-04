"""NBA-006 calculation and dashboard/CLI integration with offline inputs."""

from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from marketmind_dashboard import cli, elo, evaluation, live, nba, replay
from marketmind_dashboard.models import DataError, NBA_FINAL, NBA_IN_PROGRESS, Source
from tests.test_nba_003_cli import run
from tests.test_nba_003_live import fetch_with, scoreboard_payload


TARGET = replay.load_replay(replay.DEFAULT_SNAPSHOT).game
CUTOFF = TARGET.source.observed_at
SOURCE = Source(nba.SCHEDULE_URL, CUTOFF)
APP = Path(__file__).resolve().parents[1] / "app.py"


def final(game_id="0022600001", *, days=3, home_score=110, away_score=100):
    return replace(
        TARGET, game_id=game_id, schedule_date=TARGET.schedule_date - timedelta(days=days),
        tipoff=TARGET.tipoff - timedelta(days=days), status=NBA_FINAL, status_text="Final",
        home_score=home_score, away_score=away_score, source=SOURCE, is_neutral=False,
    )


def schedule(*games, observed_at=CUTOFF):
    return nba.Schedule("2026-27", games, Source(nba.SCHEDULE_URL, observed_at))


class EloTest(unittest.TestCase):
    def test_known_ratings_neutral_game_and_exact_probability_complement(self):
        # A neutral 1500 vs 1500 final gives the winner +10 and the loser -10.
        history = schedule(replace(final(), is_neutral=True))
        ordinary = elo.predict(TARGET, history, cutoff=CUTOFF)
        neutral = elo.predict(replace(TARGET, is_neutral=True), history, cutoff=CUTOFF)

        self.assertEqual(ordinary.home_win_probability, Decimal("0.61994136"))
        self.assertEqual(neutral.home_win_probability, Decimal("0.52875056"))
        for forecast in (ordinary, neutral):
            self.assertEqual(forecast.home_win_probability + forecast.away_win_probability, 1)
            self.assertEqual(forecast.source, SOURCE)

    def test_same_day_future_target_ties_missing_and_nonregular_results_do_not_leak(self):
        history = final()
        prediction = elo.predict(TARGET, schedule(history), cutoff=CUTOFF, backtest=True)
        excluded = (
            replace(final("0022600002", days=0), tipoff=CUTOFF - timedelta(hours=8)),
            replace(final("0022600003"), tipoff=CUTOFF),
            replace(final("0022600004"), status=NBA_IN_PROGRESS),
            replace(final("0022600005"), home_score=None),
            replace(final("0022600006"), home_score=100),
            final(TARGET.game_id),
            final("0012600007"),
            final("0022500008"),
        )
        self.assertEqual(
            elo.predict(TARGET, schedule(*excluded, history), cutoff=CUTOFF, backtest=True),
            prediction,
        )

    def test_sorted_updates_deduplicate_and_discard_conflicting_finals(self):
        win = final(days=4)
        loss = final("0022600002", days=2, home_score=91)
        expected = elo.predict(TARGET, schedule(win, loss), cutoff=CUTOFF)
        reverse_outcomes = elo.predict(
            TARGET, schedule(replace(win, tipoff=loss.tipoff), replace(loss, tipoff=win.tipoff)),
            cutoff=CUTOFF,
        )
        self.assertNotEqual(expected.home_win_probability, reverse_outcomes.home_win_probability)
        conflict = final("0022600003")
        self.assertEqual(
            elo.predict(TARGET, schedule(loss, conflict, win, replace(conflict, home_score=99), win),
                        cutoff=CUTOFF),
            expected,
        )

    def test_cutoff_and_source_errors_are_explicit(self):
        with self.assertRaisesRegex(DataError, "outside the pregame"):
            elo.predict(TARGET, schedule(final()), cutoff=TARGET.tipoff)
        with self.assertRaisesRegex(DataError, "timezone"):
            elo.predict(TARGET, schedule(final()), cutoff=CUTOFF.replace(tzinfo=None))
        with self.assertRaisesRegex(DataError, "history was observed after"):
            elo.predict(TARGET, schedule(final(), observed_at=CUTOFF + timedelta(seconds=1)),
                        cutoff=CUTOFF)
        with self.assertRaisesRegex(DataError, "no eligible"):
            elo.predict(TARGET, schedule(), cutoff=CUTOFF)
        with self.assertRaisesRegex(DataError, "disagree"):
            elo.predict(TARGET, schedule(final(), replace(TARGET, status=NBA_IN_PROGRESS)),
                        cutoff=CUTOFF)

    def test_nominal_home_cold_start_when_neither_team_has_played(self):
        unrelated = replace(
            final(), home=replace(TARGET.home, code="NYK"), away=replace(TARGET.away, code="BOS"),
        )
        neutral = elo.predict(replace(TARGET, is_neutral=True), schedule(unrelated), cutoff=CUTOFF)
        self.assertEqual(neutral.home_win_probability, Decimal("0.5"))


class EloIntegrationTest(unittest.TestCase):
    def setUp(self):
        st.cache_resource.clear()

    def test_live_elo_survives_market_failure_and_keeps_history_timestamp(self):
        fetch = fetch_with(scoreboard_payload())
        fetch.responses = {nba.SCOREBOARD_URL: fetch.responses[nba.SCOREBOARD_URL]}
        observed = CUTOFF + timedelta(seconds=2)
        history = schedule(final(), observed_at=observed)
        slate = live.load_live_slate(fetch=fetch, schedule_loader=lambda: history)
        matchup = slate.matchups[0]
        self.assertFalse(matchup.market_available)
        self.assertEqual(matchup.forecast, elo.predict(TARGET, history, cutoff=observed))

    def test_newer_nba_schedule_start_blocks_both_pregame_forecast_and_market(self):
        fetch = fetch_with(scoreboard_payload())
        seen = CUTOFF + timedelta(seconds=2)
        started = replace(TARGET, status=NBA_IN_PROGRESS, status_text="In progress")
        slate = live.load_live_slate(
            fetch=fetch, schedule_loader=lambda: schedule(final(), started, observed_at=seen),
        )
        matchup = slate.matchups[0]
        self.assertEqual(matchup.game.source.observed_at, seen)
        self.assertEqual(matchup.game.status, NBA_IN_PROGRESS)
        self.assertFalse(matchup.market_available)
        self.assertIsNone(matchup.forecast)
        row = evaluation.observation_from_matchup(
            matchup, logged_at=seen + timedelta(seconds=1), mode="live",
        )
        self.assertFalse(row.is_pregame_market)
        self.assertFalse(row.has_forecast)

    def test_schedule_failure_keeps_live_quotes(self):
        def fail():
            raise DataError("feed unavailable")

        slate = live.load_live_slate(fetch=fetch_with(scoreboard_payload()), schedule_loader=fail)
        self.assertTrue(slate.matchups[0].market_available)
        self.assertIsNone(slate.matchups[0].forecast)
        self.assertIn("forecast unavailable", slate.errors[TARGET.game_id])

    def test_streamlit_uses_real_elo_and_separates_market_prices(self):
        history = schedule(final())
        fetch = fetch_with(scoreboard_payload())
        with (
            patch.object(live, "fetch_scoreboard", return_value=nba.fetch_scoreboard(fetch=fetch)),
            patch.object(live, "fetch_event_for_game", wraps=lambda game, **_: live_event(game, fetch)),
            patch.object(nba, "fetch_schedule", return_value=history),
            patch.object(live, "utc_now", return_value=CUTOFF),
        ):
            app = AppTest.from_file(str(APP)).run()
            app.sidebar.radio[0].set_value("Live today").run()
        self.assertFalse(app.exception)
        metrics = {metric.label: metric.value for metric in app.metric}
        self.assertEqual(metrics["Cleveland Cavaliers"], "55¢")
        expected = elo.predict(TARGET, history, cutoff=CUTOFF)
        self.assertEqual(metrics["Cleveland Cavaliers · model"], f"{expected.home_win_probability:.1%}")
        self.assertTrue(any("Model favorite" in item.value for item in app.caption))

    def test_normal_snapshot_logs_live_forecast_and_history_within_cutoff(self):
        history = schedule(final())
        fetch = fetch_with(scoreboard_payload())
        with (
            TemporaryDirectory() as directory,
            patch.object(live, "fetch_scoreboard", return_value=nba.fetch_scoreboard(fetch=fetch)),
            patch.object(live, "fetch_event_for_game", wraps=lambda game, **_: live_event(game, fetch)),
            patch.object(cli, "fetch_schedule", return_value=history),
            patch.object(cli, "datetime") as clock,
        ):
            path = Path(directory) / "forecast.csv"
            clock.now.side_effect = [CUTOFF - timedelta(minutes=1), CUTOFF + timedelta(seconds=10)]
            code, out, err = run("snapshot", "--log", str(path))
            (row,) = evaluation.read_observations(path)
        self.assertEqual(code, 0, err)
        self.assertIn("Elo:", out)
        self.assertTrue(row.has_forecast)
        self.assertEqual(row.model_version, elo.MODEL_VERSION)
        self.assertEqual(row.forecast_source_url, SOURCE.url)
        self.assertEqual(row.forecast_source_observed_at, SOURCE.observed_at)
        late = replace(row, forecast_source_observed_at=row.forecast_cutoff + timedelta(seconds=1))
        self.assertFalse(late.has_forecast)

    def test_replay_is_reproducible_and_a_missing_history_file_does_not_hide_quotes(self):
        match = replay.load_replay(replay.DEFAULT_SNAPSHOT, history_path=replay.DEFAULT_HISTORY)
        with TemporaryDirectory() as directory:
            unavailable = replay.load_replay(
                replay.DEFAULT_SNAPSHOT, history_path=Path(directory) / "missing.json",
            )
        self.assertTrue(unavailable.market_available)
        self.assertIsNone(unavailable.forecast)
        self.assertIn("Could not read schedule file", unavailable.forecast_issue)
        self.assertEqual(match.forecast.home_win_probability, Decimal("0.64378516"))
        self.assertGreater(match.forecast.source.observed_at, match.forecast.cutoff)

    def test_post_tipoff_live_log_cannot_export_a_pregame_forecast(self):
        match = replay.load_replay(replay.DEFAULT_SNAPSHOT, history_path=replay.DEFAULT_HISTORY)
        row = evaluation.observation_from_matchup(match, mode="live", logged_at=TARGET.tipoff)
        self.assertIsNone(row.model_version)
        self.assertIsNone(row.forecast_source_url)

    def test_migrates_existing_collection_header_and_keeps_the_old_row(self):
        matchup = replay.load_replay(replay.DEFAULT_SNAPSHOT, history_path=replay.DEFAULT_HISTORY)
        row = evaluation.observation_from_matchup(matchup, mode="replay", logged_at=TARGET.tipoff)
        columns = evaluation.COLLECTION_COLUMNS
        legacy = ",".join(columns) + "\n" + ",".join(
            evaluation._cell(getattr(row, key)) for key in columns
        ) + "\n"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "observations.csv"
            path.write_text(legacy)
            self.assertEqual(len(evaluation.read_observations(path)), 1)
            self.assertEqual(evaluation.append_observations(path, [row]), 1)
            old, new = evaluation.read_observations(path)
        self.assertEqual(old, replace(row, forecast_source_url=None, forecast_source_observed_at=None))
        self.assertEqual(new, row)


def live_event(game, fetch):
    from marketmind_dashboard.kalshi import fetch_event_for_game

    return fetch_event_for_game(game, fetch=fetch)
