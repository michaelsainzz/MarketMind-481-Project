from __future__ import annotations

import copy
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import unittest

from marketmind_dashboard import kalshi, matching, nba
from marketmind_dashboard.models import (
    DataError,
    Forecast,
    Game,
    MatchState,
    Source,
    Team,
)


EXAMPLE_PATH = (
    Path(__file__).resolve().parents[1]
    / "docs/examples/nba-kalshi-pregame-2026-12-01.json"
)


def _load_example() -> dict:
    return json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))


def _dec1_game_and_event():
    example = _load_example()
    sb = example["nba_scoreboard"]
    scoreboard_payload = {
        "scoreboard": {
            "gameDate": sb["game_date"],
            "games": [sb["game"]],
        }
    }
    scoreboard = nba.parse_scoreboard(
        scoreboard_payload,
        source_url=sb["source_url"],
        observed_at=datetime.fromisoformat(sb["observed_at"]),
    )
    ke = example["kalshi_event"]
    event = kalshi.parse_event(
        {"event": ke["event"], "markets": ke["markets"]},
        source_url=ke["source_url"],
        observed_at=datetime.fromisoformat(ke["observed_at"]),
    )
    return scoreboard.games[0], event


class Nba002ParsingTest(unittest.TestCase):
    def test_saved_dec1_observation_parses_and_matches(self):
        game, event = _dec1_game_and_event()
        forecast = Forecast(
            game_id=game.game_id,
            cutoff=datetime(2026, 12, 1, 23, 0, tzinfo=timezone.utc),
            home_win_probability=Decimal("0.58"),
            away_win_probability=Decimal("0.42"),
            model_version="elo-v0",
        )
        matchup = matching.match_game(game, event, forecast=forecast)

        self.assertEqual(matchup.state, MatchState.MATCHED)
        self.assertTrue(matchup.market_available)
        self.assertTrue(matchup.forecast_available)
        self.assertEqual(matchup.quote_for(game.away).ask_cents, Decimal("47.00"))
        self.assertEqual(matchup.quote_for(game.home).ask_cents, Decimal("55.00"))
        self.assertEqual(matchup.forecast.home_win_probability, Decimal("0.58"))

    def test_nba_scoreboard_and_schedule_adapters_with_mock_fetcher(self):
        example = _load_example()
        sb = example["nba_scoreboard"]
        observed = datetime.fromisoformat(sb["observed_at"])

        def fake_fetch(url: str, *, timeout: float = 20.0):
            if url == nba.SCOREBOARD_URL:
                return {
                    "scoreboard": {
                        "gameDate": sb["game_date"],
                        "games": [sb["game"]],
                    }
                }, observed
            if url == nba.SCHEDULE_URL:
                return {
                    "leagueSchedule": {
                        "seasonYear": "2026-27",
                        "gameDates": [
                            {
                                "gameDate": "11/30/2026 00:00:00",
                                "games": [
                                    {
                                        "gameId": "0022600300",
                                        "gameDateTimeUTC": "2026-12-01T00:00:00Z",
                                        "gameStatus": 3,
                                        "gameStatusText": "Final",
                                        "homeTeam": {
                                            "teamId": 1610612739,
                                            "teamName": "Cavaliers",
                                            "teamCity": "Cleveland",
                                            "teamTricode": "CLE",
                                            "score": 112,
                                        },
                                        "awayTeam": {
                                            "teamId": 1610612754,
                                            "teamName": "Pacers",
                                            "teamCity": "Indiana",
                                            "teamTricode": "IND",
                                            "score": 104,
                                        },
                                    },
                                    {
                                        "gameId": "0022600999",
                                        "gameDateTimeUTC": "2026-12-01T02:00:00Z",
                                        "gameStatus": 1,
                                        "gameStatusText": "TBD",
                                        "homeTeam": {"teamTricode": ""},
                                        "awayTeam": {"teamTricode": ""},
                                    },
                                ],
                            }
                        ],
                    }
                }, observed
            raise AssertionError(f"Unexpected URL {url}")

        scoreboard = nba.fetch_scoreboard(fetch=fake_fetch)
        self.assertEqual(scoreboard.schedule_date, date(2026, 12, 1))
        self.assertEqual(scoreboard.games[0].game_id, "0022600319")

        schedule = nba.fetch_schedule(fetch=fake_fetch)
        self.assertEqual(schedule.season, "2026-27")
        self.assertEqual(len(schedule.games), 1)
        self.assertEqual(schedule.games[0].home_score, 112)
        self.assertEqual(schedule.games[0].away_score, 104)
        self.assertEqual(schedule.skipped, ("0022600999",))

    def test_nba_parser_fails_visibly_on_malformed_required_fields(self):
        example = _load_example()
        sb = example["nba_scoreboard"]
        bad_game = copy.deepcopy(sb["game"])
        del bad_game["gameTimeUTC"]
        with self.assertRaises(DataError):
            nba.parse_scoreboard(
                {"scoreboard": {"gameDate": sb["game_date"], "games": [bad_game]}},
                source_url=sb["source_url"],
                observed_at=datetime.fromisoformat(sb["observed_at"]),
            )

    def test_kalshi_parser_labels_absent_and_inactive_asks_unavailable(self):
        example = _load_example()
        ke = copy.deepcopy(example["kalshi_event"])
        ke["markets"][0]["yes_ask_dollars"] = None
        ke["markets"][1]["status"] = "closed"

        def fake_fetch(url: str, *, timeout: float = 20.0):
            return {"event": ke["event"], "markets": ke["markets"]}, datetime.fromisoformat(
                ke["observed_at"]
            )

        event = kalshi.fetch_event(ke["event"]["event_ticker"], fetch=fake_fetch)
        ind = event.quotes["KXNBAGAME-26DEC01INDCLE-IND"]
        cle = event.quotes["KXNBAGAME-26DEC01INDCLE-CLE"]
        self.assertIsNone(ind.ask_cents)
        self.assertIsNone(cle.ask_cents)


    def test_duplicate_ticker_is_rejected_even_when_one_record_is_malformed(self):
        snapshot = _load_example()["kalshi_event"]
        duplicate = snapshot["markets"][0].copy()
        duplicate.pop("yes_sub_title")
        snapshot["markets"].insert(0, duplicate)
        with self.assertRaisesRegex(DataError, "Duplicate market ticker"):
            kalshi.parse_event(
                snapshot,
                source_url=snapshot["source_url"],
                observed_at=datetime.fromisoformat(snapshot["observed_at"]),
            )


class Nba002MatchingTest(unittest.TestCase):
    def test_no_market(self):
        game, _ = _dec1_game_and_event()
        matchup = matching.match_game(game, None)
        self.assertEqual(matchup.state, MatchState.NO_MARKET)
        self.assertFalse(matchup.market_available)

    def test_wrong_date_in_event_and_rule(self):
        game, _ = _dec1_game_and_event()
        example = _load_example()
        ke = copy.deepcopy(example["kalshi_event"])
        wrong_ticker = "KXNBAGAME-26DEC02INDCLE"
        ke["event"]["event_ticker"] = wrong_ticker
        for m in ke["markets"]:
            m["event_ticker"] = wrong_ticker
            m["ticker"] = m["ticker"].replace("DEC01", "DEC02")
        bad_date_event = kalshi.parse_event(
            {"event": ke["event"], "markets": ke["markets"]},
            source_url=ke["source_url"],
            observed_at=datetime.fromisoformat(ke["observed_at"]),
        )
        self.assertEqual(
            matching.match_game(game, bad_date_event).state, MatchState.DATE_MISMATCH
        )

        # Matching event ticker date, but wrong date inside WinnerRule
        ke2 = copy.deepcopy(example["kalshi_event"])
        ke2["markets"][0]["rules_primary"] = ke2["markets"][0]["rules_primary"].replace(
            "Dec 1, 2026", "Dec 2, 2026"
        )
        ke2["markets"] = ke2["markets"][:1]
        bad_rule_date_event = kalshi.parse_event(
            {"event": ke2["event"], "markets": ke2["markets"]},
            source_url=ke2["source_url"],
            observed_at=datetime.fromisoformat(ke2["observed_at"]),
        )
        self.assertEqual(
            matching.match_game(game, bad_rule_date_event).state, MatchState.DATE_MISMATCH
        )

    def test_wrong_team(self):
        game, _ = _dec1_game_and_event()
        example = _load_example()
        ke = copy.deepcopy(example["kalshi_event"])
        ke["event"]["event_ticker"] = "KXNBAGAME-26DEC01BOSCLE"
        for m in ke["markets"]:
            m["event_ticker"] = "KXNBAGAME-26DEC01BOSCLE"
            m["ticker"] = m["ticker"].replace("INDCLE", "BOSCLE")
        wrong_team_event = kalshi.parse_event(
            {"event": ke["event"], "markets": ke["markets"]},
            source_url=ke["source_url"],
            observed_at=datetime.fromisoformat(ke["observed_at"]),
        )
        self.assertEqual(
            matching.match_game(game, wrong_team_event).state, MatchState.TEAM_MISMATCH
        )

    def test_accepts_distinct_kalshi_aliases_for_clippers_and_lakers(self):
        game, _ = _dec1_game_and_event()
        game = replace(
            game,
            away=Team("LAC", "LA", "Clippers"),
            home=Team("LAL", "Los Angeles", "Lakers"),
        )
        snapshot = _load_example()["kalshi_event"]
        original_ticker = snapshot["event"]["event_ticker"]
        ticker = kalshi.event_ticker_for_game(game)
        snapshot["event"]["event_ticker"] = ticker
        for market, (team_code, kalshi_name) in zip(
            snapshot["markets"], (("LAC", "Los Angeles C"), ("LAL", "Los Angeles L"))
        ):
            market["event_ticker"] = ticker
            market["ticker"] = f"{ticker}-{team_code}"
            market["yes_sub_title"] = kalshi_name
            market["rules_primary"] = (
                f"If {kalshi_name} wins the Los Angeles C vs Los Angeles L Pro Basketball "
                "game originally scheduled for Dec 1, 2026, then the market resolves to Yes."
            )

        observed_at = datetime.fromisoformat(snapshot["observed_at"])
        source_url = snapshot["source_url"].replace(original_ticker, ticker)
        event = kalshi.parse_event(snapshot, source_url=source_url, observed_at=observed_at)
        result = matching.match_game(game, event)
        self.assertEqual(set(result.quotes), {"LAC", "LAL"})

        snapshot["markets"][0]["yes_sub_title"] = "Los Angeles L"
        event = kalshi.parse_event(snapshot, source_url=source_url, observed_at=observed_at)
        result = matching.match_game(game, event)
        self.assertEqual(set(result.quotes), {"LAL"})
        self.assertIn("Excluded contract", result.detail)

    def test_nba_observation_must_precede_tipoff_even_with_scheduled_status(self):
        game, event = _dec1_game_and_event()
        for offset, state in ((-1, MatchState.MATCHED), (0, MatchState.NOT_PREGAME), (1, MatchState.NOT_PREGAME)):
            with self.subTest(offset=offset):
                observed = game.tipoff + timedelta(seconds=offset)
                observed_game = replace(game, source=replace(game.source, observed_at=observed))
                result = matching.match_game(observed_game, event)
                self.assertEqual(result.state, state)
                if state is MatchState.NOT_PREGAME:
                    self.assertFalse(result.quotes)
                    self.assertIn("NBA game observation", result.detail)

    def test_ambiguous_events(self):
        game, event = _dec1_game_and_event()
        matchup = matching.match_game(game, [event, event])
        self.assertEqual(matchup.state, MatchState.AMBIGUOUS_MARKET)

    def test_reversed_teams_or_wrong_series_do_not_make_valid_event_ambiguous(self):
        game, event = _dec1_game_and_event()
        reversed_teams = replace(event, event_ticker="KXNBAGAME-26DEC01CLEIND")
        wrong_series = replace(event, series_ticker="KXNBASPREAD")

        result = matching.match_game(game, [reversed_teams, wrong_series, event])

        self.assertEqual(result.state, MatchState.MATCHED)
        self.assertIs(result.event, event)
        self.assertEqual(set(result.quotes), {"IND", "CLE"})

    def test_stale_observation_and_in_play_excluded_and_close_time_ignored(self):
        game, _ = _dec1_game_and_event()
        example = _load_example()
        ke = copy.deepcopy(example["kalshi_event"])

        # Observation exactly at tipoff is excluded even when NBA status is 1
        stale_event = kalshi.parse_event(
            {"event": ke["event"], "markets": ke["markets"]},
            source_url=ke["source_url"],
            observed_at=game.tipoff,
        )
        self.assertEqual(
            matching.match_game(game, stale_event).state, MatchState.NOT_PREGAME
        )

        # In-play NBA game (status 2) is excluded even with pregame observation
        in_play_game = Game(
            game_id=game.game_id,
            schedule_date=game.schedule_date,
            tipoff=game.tipoff,
            status=2,
            status_text="Q1 10:00",
            home=game.home,
            away=game.away,
            source=game.source,
        )
        pregame_event = kalshi.parse_event(
            {"event": ke["event"], "markets": ke["markets"]},
            source_url=ke["source_url"],
            observed_at=datetime.fromisoformat(ke["observed_at"]),
        )
        self.assertEqual(
            matching.match_game(in_play_game, pregame_event).state, MatchState.NOT_PREGAME
        )

        # Kalshi close_time after tipoff does not block a valid pregame observation
        for m in ke["markets"]:
            m["close_time"] = "2026-12-02T05:00:00Z"
        late_close_event = kalshi.parse_event(
            {"event": ke["event"], "markets": ke["markets"]},
            source_url=ke["source_url"],
            observed_at=datetime.fromisoformat(ke["observed_at"]),
        )
        self.assertEqual(
            matching.match_game(game, late_close_event).state, MatchState.MATCHED
        )

    def test_missing_quote_one_side_vs_both_sides(self):
        game, _ = _dec1_game_and_event()
        example = _load_example()

        # One side missing ask -> still matched for the available side
        ke_one = copy.deepcopy(example["kalshi_event"])
        ke_one["markets"][0]["yes_ask_dollars"] = None
        event_one = kalshi.parse_event(
            {"event": ke_one["event"], "markets": ke_one["markets"]},
            source_url=ke_one["source_url"],
            observed_at=datetime.fromisoformat(ke_one["observed_at"]),
        )
        matchup_one = matching.match_game(game, event_one)
        self.assertEqual(matchup_one.state, MatchState.MATCHED)
        self.assertIsNone(matchup_one.quote_for(game.away))
        self.assertEqual(matchup_one.quote_for(game.home).ask_cents, Decimal("55.00"))

        # Both sides missing ask -> NO_MARKET
        ke_none = copy.deepcopy(example["kalshi_event"])
        ke_none["markets"][0]["yes_ask_dollars"] = None
        ke_none["markets"][1]["yes_ask_dollars"] = None
        event_none = kalshi.parse_event(
            {"event": ke_none["event"], "markets": ke_none["markets"]},
            source_url=ke_none["source_url"],
            observed_at=datetime.fromisoformat(ke_none["observed_at"]),
        )
        self.assertEqual(
            matching.match_game(game, event_none).state, MatchState.NO_MARKET
        )

    def test_invalid_rule_rejected(self):
        game, _ = _dec1_game_and_event()
        example = _load_example()
        ke = copy.deepcopy(example["kalshi_event"])
        ke["markets"][0]["rules_primary"] = "Total points over 220.5."
        ke["markets"] = ke["markets"][:1]
        bad_rule_event = kalshi.parse_event(
            {"event": ke["event"], "markets": ke["markets"]},
            source_url=ke["source_url"],
            observed_at=datetime.fromisoformat(ke["observed_at"]),
        )
        self.assertEqual(
            matching.match_game(game, bad_rule_event).state, MatchState.INVALID_CONTRACT
        )

    def test_swapped_yes_team_rejected(self):
        game, _ = _dec1_game_and_event()
        example = _load_example()

        # Swapped yes_sub_title on IND contract
        ke1 = copy.deepcopy(example["kalshi_event"])
        ke1["markets"][0]["yes_sub_title"] = "Cleveland"
        ke1["markets"] = ke1["markets"][:1]
        swapped_sub = kalshi.parse_event(
            {"event": ke1["event"], "markets": ke1["markets"]},
            source_url=ke1["source_url"],
            observed_at=datetime.fromisoformat(ke1["observed_at"]),
        )
        self.assertEqual(
            matching.match_game(game, swapped_sub).state, MatchState.INVALID_CONTRACT
        )

        # Swapped YES team inside rules_primary on IND contract
        ke2 = copy.deepcopy(example["kalshi_event"])
        ke2["markets"][0]["rules_primary"] = ke2["markets"][1]["rules_primary"]
        ke2["markets"] = ke2["markets"][:1]
        swapped_rule = kalshi.parse_event(
            {"event": ke2["event"], "markets": ke2["markets"]},
            source_url=ke2["source_url"],
            observed_at=datetime.fromisoformat(ke2["observed_at"]),
        )
        self.assertEqual(
            matching.match_game(game, swapped_rule).state, MatchState.INVALID_CONTRACT
        )

    def test_post_tipoff_forecast_is_excluded(self):
        game, event = _dec1_game_and_event()
        late_forecast = Forecast(
            game_id=game.game_id,
            cutoff=game.tipoff,
            home_win_probability=Decimal("0.60"),
            away_win_probability=Decimal("0.40"),
            model_version="elo-v0",
        )
        matchup = matching.match_game(game, event, forecast=late_forecast)
        self.assertEqual(matchup.state, MatchState.MATCHED)
        self.assertFalse(matchup.forecast_available)


if __name__ == "__main__":
    unittest.main()
