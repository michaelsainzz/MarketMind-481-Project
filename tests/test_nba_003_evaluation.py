"""NBA-003 observation log, outcome resolution and evaluation.

The base row comes from the real Dec 1 IND at CLE replay. Every final score,
forecast and extra game below is SYNTHETIC test data, not a recorded result.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from marketmind_dashboard import evaluation, replay
from marketmind_dashboard.evaluation import Observation, Outcome
from marketmind_dashboard.models import DataError, Game, MatchState, Team


LOGGED = datetime(2026, 12, 1, 23, 0, tzinfo=timezone.utc)


def real_row(**changes) -> Observation:
    row = evaluation.observation_from_matchup(
        replay.load_replay(replay.DEFAULT_SNAPSHOT), logged_at=LOGGED, mode="live"
    )
    return replace(row, **changes)


def forecast(home: str, cutoff_offset_hours: int = -2) -> dict:
    base = real_row()
    return {
        "model_version": "synthetic",
        "forecast_cutoff": base.tipoff + timedelta(hours=cutoff_offset_hours),
        "home_win_probability": Decimal(home),
        "away_win_probability": Decimal(1) - Decimal(home),
    }


def outcome(row: Observation, winner: str) -> dict[str, Outcome]:
    home_score, away_score = (110, 100) if winner == row.home_code else (100, 110)
    return {row.game_id: Outcome(row.game_id, row.away_code, row.home_code, winner, away_score, home_score)}


class ObservationLogTest(unittest.TestCase):
    def test_real_matchup_row_keeps_provenance_and_blank_forecast(self):
        row = real_row()
        self.assertEqual((row.away_code, row.home_code), ("IND", "CLE"))
        self.assertEqual((row.away_ask_cents, row.home_ask_cents), (Decimal("47"), Decimal("55")))
        self.assertEqual(row.home_ticker, "KXNBAGAME-26DEC01INDCLE-CLE")
        self.assertEqual(row.match_state, "matched")
        self.assertTrue(row.market_source_url.startswith("https://external-api.kalshi.com/"))
        self.assertLess(row.market_observed_at, row.tipoff)
        self.assertIsNone(row.home_win_probability)
        self.assertFalse(row.has_forecast)
        self.assertTrue(row.is_pregame_market)

    def test_csv_round_trip_appends_with_one_header_and_blanks_for_missing(self):
        rows = [real_row(), real_row(mode="replay", **forecast("0.6"))]
        missing = replace(real_row(), away_ask_cents=None, away_ticker=None)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "log" / "observations.csv"
            evaluation.append_observations(path, rows)
            evaluation.append_observations(path, [missing])
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count("logged_at,mode,game_id"), 1)
            self.assertEqual(evaluation.read_observations(path), [*rows, missing])
            self.assertIsNone(evaluation.read_observations(path)[2].away_ask_cents)

    def test_foreign_csv_is_rejected(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "other.csv"
            path.write_text("a,b\n1,2\n", encoding="utf-8")
            with self.assertRaises(DataError):
                evaluation.append_observations(path, [real_row()])
            with self.assertRaises(DataError):
                evaluation.read_observations(path)


class OutcomeTest(unittest.TestCase):
    def _game(self, status: int, home: int | None, away: int | None) -> Game:
        return Game("G1", date(2026, 12, 1), datetime(2026, 12, 2, tzinfo=timezone.utc), status,
                    "x", Team("CLE", "Cleveland", "Cavaliers"), Team("IND", "Indiana", "Pacers"),
                    home, away)

    def test_only_final_games_with_scores_resolve(self):
        results = evaluation.outcomes_from_games([
            self._game(3, 101, 99),
            replace(self._game(2, None, None), game_id="G2"),
            replace(self._game(1, None, None), game_id="G3"),
        ])
        self.assertEqual(list(results), ["G1"])
        self.assertEqual(results["G1"].winner_code, "CLE")


class EvaluateTest(unittest.TestCase):
    def test_latest_pregame_row_wins_and_post_tipoff_rows_never_count(self):
        early = real_row(**forecast("0.40"))
        later = replace(early, market_observed_at=early.tipoff - timedelta(minutes=5),
                        nba_observed_at=early.tipoff - timedelta(minutes=5),
                        logged_at=early.tipoff - timedelta(minutes=4),
                        home_ask_cents=Decimal("60"), **forecast("0.70"))
        leaked = replace(later, market_observed_at=later.tipoff,
                         home_ask_cents=Decimal("99"), away_ask_cents=Decimal("2"))
        samples = evaluation.select_samples([early, leaked, later])
        self.assertEqual(samples.market[early.game_id], later)
        self.assertEqual(samples.paired[early.game_id], later)

    def test_unmatched_or_one_sided_rows_are_not_evaluated(self):
        rows = [
            real_row(match_state=MatchState.NO_MARKET.value),
            real_row(away_ask_cents=None),
        ]
        summary, results = evaluation.evaluate(rows, outcome(rows[0], "CLE"))
        self.assertEqual(summary.games_with_pregame_market, 0)
        self.assertEqual(results, [])

    def test_forecast_without_kalshi_coverage_still_counts_for_the_model(self):
        # Issue #6, first example: a valid pregame forecast and no Kalshi market.
        row = real_row(match_state=MatchState.NO_MARKET.value, event_ticker=None,
                       away_ticker=None, home_ticker=None, away_ask_cents=None,
                       home_ask_cents=None, market_observed_at=None, market_source_url=None,
                       **forecast("0.70"))
        summary, results = evaluation.evaluate([row], outcome(row, "CLE"))
        self.assertEqual((summary.model_games, summary.model_correct), (1, 1))
        self.assertEqual(summary.model_brier_games, 1)
        self.assertEqual((summary.market_games, summary.head_to_head_games), (0, 0))
        self.assertEqual(summary.games_with_pregame_forecast, 1)
        self.assertIsNone(results[0].market_observed_at)
        self.assertEqual(results[0].model_favorite, "CLE")

    def test_later_market_only_row_does_not_erase_an_earlier_pair(self):
        # Issue #6, second example.
        paired = real_row(**forecast("0.30"))  # model IND, market CLE
        later_market = replace(real_row(), market_observed_at=paired.tipoff - timedelta(minutes=10),
                               nba_observed_at=paired.tipoff - timedelta(minutes=10),
                               logged_at=paired.tipoff - timedelta(minutes=9),
                               away_ask_cents=Decimal("60"), home_ask_cents=Decimal("42"))
        summary, results = evaluation.evaluate([paired, later_market], outcome(paired, "IND"))
        self.assertEqual(summary.head_to_head_games, 1)
        self.assertEqual((summary.head_to_head_model_correct, summary.head_to_head_market_correct), (1, 0))
        # Market metric uses the later market row (IND favored at 60 vs 42).
        self.assertEqual((summary.market_games, summary.market_correct), (1, 1))
        self.assertEqual((summary.model_games, summary.model_brier_games), (1, 1))
        (result,) = results
        self.assertEqual(result.market_observed_at, later_market.market_observed_at)
        self.assertEqual(result.paired_observed_at, paired.market_observed_at)

    def test_each_game_counts_once_per_metric(self):
        first = real_row(**forecast("0.60"))
        second = replace(first, logged_at=first.logged_at + timedelta(minutes=1), **forecast("0.80"))
        summary, results = evaluation.evaluate([first, second], outcome(first, "CLE"))
        self.assertEqual(len(results), 1)
        self.assertEqual((summary.model_games, summary.model_brier_games), (1, 1))
        self.assertEqual(summary.model_brier, Decimal("0.04"))  # latest forecast, 0.80
        self.assertEqual((summary.market_games, summary.head_to_head_games), (1, 1))

    def test_market_and_model_scored_on_the_same_resolved_game(self):
        row = real_row(**forecast("0.30"))  # model favors IND; market (55 vs 47) favors CLE
        summary, results = evaluation.evaluate([row], outcome(row, "CLE"))
        self.assertEqual((summary.market_games, summary.market_correct), (1, 1))
        self.assertEqual((summary.model_games, summary.model_correct), (1, 0))
        self.assertEqual(summary.head_to_head_games, 1)
        self.assertEqual((summary.head_to_head_model_correct, summary.head_to_head_market_correct), (0, 1))
        self.assertEqual(summary.model_brier, Decimal("0.49"))
        market_home = Decimal(55) / Decimal(102)
        self.assertEqual(summary.market_brier, (market_home - 1) ** 2)
        self.assertEqual(results[0].winner_code, "CLE")

    def test_ties_unresolved_replay_and_mismatched_outcomes(self):
        tie = real_row(away_ask_cents=Decimal("50"), home_ask_cents=Decimal("50"), **forecast("0.5"))
        summary, _ = evaluation.evaluate([tie], outcome(tie, "IND"))
        self.assertEqual((summary.market_ties, summary.market_games), (1, 0))
        self.assertEqual((summary.model_ties, summary.model_games), (1, 0))

        unresolved, _ = evaluation.evaluate([real_row()], {})
        self.assertEqual((unresolved.games_resolved, unresolved.games_unresolved), (0, 1))

        replay_only, _ = evaluation.evaluate([real_row(mode="replay")], outcome(real_row(), "CLE"))
        self.assertEqual((replay_only.replay_rows_skipped, replay_only.games_with_pregame_market), (1, 0))
        included, _ = evaluation.evaluate([real_row(mode="replay")], outcome(real_row(), "CLE"),
                                          include_replay=True)
        self.assertEqual(included.games_resolved, 1)

        row = real_row()
        wrong_teams = {row.game_id: Outcome(row.game_id, "BOS", "NYK", "BOS", 100, 90)}
        mismatched, _ = evaluation.evaluate([row], wrong_teams)
        self.assertEqual(mismatched.games_resolved, 0)

    def test_forecast_cut_off_at_or_after_tipoff_is_ignored(self):
        row = real_row(**forecast("0.9", cutoff_offset_hours=0))
        summary, results = evaluation.evaluate([row], outcome(row, "CLE"))
        self.assertEqual(summary.model_games, 0)
        self.assertIsNone(results[0].home_win_probability)
        self.assertEqual(summary.market_games, 1)


class PregameEvidenceTest(unittest.TestCase):
    """Issue #7: saved rows must prove they were observed and recorded before tipoff."""

    def round_trip(self, *rows: Observation) -> list[Observation]:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "observations.csv"
            evaluation.append_observations(path, rows)
            return evaluation.read_observations(path)

    def counted(self, row: Observation, **kwargs) -> tuple[int, int]:
        (loaded,) = self.round_trip(row)
        summary, _ = evaluation.evaluate([loaded], outcome(loaded, "CLE"), **kwargs)
        return summary.market_games, summary.model_games

    def test_valid_pregame_evidence_counts_after_a_csv_round_trip(self):
        row = real_row(collection_started_at=LOGGED - timedelta(minutes=6), **forecast("0.6"))
        self.assertIsNone(row.pregame_issue)
        self.assertEqual(self.counted(row), (1, 1))

    def test_nba_observation_at_or_after_tipoff_never_counts(self):
        base = real_row(**forecast("0.6"))
        at_tipoff = replace(base, nba_observed_at=base.tipoff)
        # The reported case: Kalshi before tipoff, NBA 1s after, logged 30 minutes after.
        reported = replace(base, nba_observed_at=base.tipoff + timedelta(seconds=1),
                           logged_at=base.tipoff + timedelta(minutes=30))
        for row in (at_tipoff, reported):
            self.assertEqual(self.counted(row), (0, 0))
            self.assertIsNotNone(row.pregame_issue)

    def test_late_record_does_not_count_but_replay_keeps_its_own_mode(self):
        late = real_row(logged_at=real_row().tipoff + timedelta(minutes=1), **forecast("0.6"))
        self.assertEqual(late.pregame_issue, "recorded at or after tipoff")
        self.assertEqual(self.counted(late), (0, 0))
        replayed = replace(late, mode="replay")
        self.assertEqual(self.counted(replayed), (0, 0))  # excluded by default
        self.assertEqual(self.counted(replayed, include_replay=True), (1, 1))

    def test_inconsistent_or_missing_evidence_is_rejected(self):
        base = real_row(**forecast("0.6"))
        # Expected (market games, model games) for each bad row.
        cases = {
            "in progress": (replace(base, game_status=2), (0, 0)),
            "missing NBA time": (replace(base, nba_observed_at=None), (0, 0)),
            "observed before collection": (replace(
                base, collection_started_at=base.nba_observed_at + timedelta(seconds=1)), (0, 0)),
            # Only the inconsistent side drops out.
            "Kalshi after record": (replace(
                base, market_observed_at=base.logged_at + timedelta(seconds=1)), (0, 1)),
            "forecast after record": (replace(
                base, forecast_cutoff=base.logged_at + timedelta(seconds=1)), (1, 0)),
        }
        for name, (row, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.counted(row), expected)

    def test_legacy_log_without_collection_start_still_reads(self):
        row = real_row()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.csv"
            cells = [evaluation._cell(getattr(row, name)) for name in evaluation.LEGACY_COLUMNS]
            path.write_text(",".join(evaluation.LEGACY_COLUMNS) + "\n" + ",".join(cells) + "\n",
                            encoding="utf-8")
            (loaded,) = evaluation.read_observations(path)
            self.assertIsNone(loaded.collection_started_at)
            self.assertTrue(loaded.is_pregame_market)
            current = replace(row, collection_started_at=row.logged_at - timedelta(minutes=6))
            self.assertEqual(evaluation.append_observations(path, [current]), 1)
            self.assertEqual(evaluation.read_observations(path), [loaded, current])
            self.assertEqual(path.read_text(encoding="utf-8").splitlines()[0],
                             ",".join(evaluation.COLUMNS))


    def test_failed_legacy_upgrade_preserves_original_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.csv"
            original = ",".join(evaluation.LEGACY_COLUMNS) + "\ntruncated,row\n"
            path.write_text(original, encoding="utf-8")
            with self.assertRaisesRegex(evaluation.DataError, "malformed legacy row"):
                evaluation.append_observations(path, [real_row()])
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            self.assertEqual(
                set(path.parent.iterdir()), {path, path.with_name(".legacy.csv.marketmind.lock")}
            )


    def test_concurrent_appends_keep_both_rows_during_legacy_upgrade(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch

        row = real_row()
        first = replace(row, game_id="first")
        second = replace(row, game_id="second")
        entered_upgrade = Event()
        release_upgrade = Event()
        second_started = Event()
        upgrade = evaluation._upgrade_and_append

        def pause_upgrade(path, rows):
            entered_upgrade.set()
            if not release_upgrade.wait(timeout=5):
                raise TimeoutError("test did not release the first writer")
            upgrade(path, rows)

        def append_second(path):
            second_started.set()
            return evaluation.append_observations(path, [second])

        with TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.csv"
            cells = [evaluation._cell(getattr(row, name)) for name in evaluation.LEGACY_COLUMNS]
            path.write_text(",".join(evaluation.LEGACY_COLUMNS) + "\n" + ",".join(cells) + "\n",
                            encoding="utf-8")
            with patch.object(evaluation, "_upgrade_and_append", side_effect=pause_upgrade) as migrate:
                with ThreadPoolExecutor(max_workers=2) as writers:
                    initial = writers.submit(evaluation.append_observations, path, [first])
                    try:
                        self.assertTrue(entered_upgrade.wait(timeout=5))
                        following = writers.submit(append_second, path)
                        self.assertTrue(second_started.wait(timeout=5))
                    finally:
                        release_upgrade.set()
                    self.assertEqual(initial.result(timeout=5), 1)
                    self.assertEqual(following.result(timeout=5), 1)
                self.assertEqual(migrate.call_count, 1)
            self.assertEqual(evaluation.read_observations(path), [row, first, second])


if __name__ == "__main__":
    unittest.main()
