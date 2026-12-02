"""NBA-003 live slate: scoreboard + Kalshi events through the shared matcher.

Fixtures come from the real Dec 1 observation in docs/examples. The second game
(PHX at DEN) is SYNTHETIC and exists only to exercise failure handling.
"""

from __future__ import annotations

import copy
import dataclasses
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import unittest

from marketmind_dashboard import kalshi, live, nba
from marketmind_dashboard.matching import current_quotes
from marketmind_dashboard.models import DataError, Forecast, Game, MatchState


EXAMPLE = json.loads(
    (Path(__file__).resolve().parents[1] / "docs/examples/nba-kalshi-pregame-2026-12-01.json")
    .read_text(encoding="utf-8")
)
NBA_SEEN = datetime.fromisoformat(EXAMPLE["nba_scoreboard"]["observed_at"])
KALSHI_SEEN = datetime.fromisoformat(EXAMPLE["kalshi_event"]["observed_at"])

SYNTHETIC_GAME = {
    "gameId": "SYNTHETIC-0001",
    "gameTimeUTC": "2026-12-02T02:00:00Z",
    "gameStatus": 1,
    "gameStatusText": "9:00 pm ET",
    "homeTeam": {"teamId": 1610612743, "teamName": "Nuggets", "teamCity": "Denver", "teamTricode": "DEN"},
    "awayTeam": {"teamId": 1610612756, "teamName": "Suns", "teamCity": "Phoenix", "teamTricode": "PHX"},
}


def scoreboard_payload(*extra_games: dict) -> dict:
    games = [copy.deepcopy(EXAMPLE["nba_scoreboard"]["game"]), *extra_games]
    return {"scoreboard": {"gameDate": EXAMPLE["nba_scoreboard"]["game_date"], "games": games}}


def kalshi_payload() -> dict:
    event = EXAMPLE["kalshi_event"]
    return {"event": copy.deepcopy(event["event"]), "markets": copy.deepcopy(event["markets"])}


class FakeFetch:
    """Maps URLs to (payload, observed_at); unknown URLs fail like a 404."""

    def __init__(self, responses: dict[str, tuple[dict, datetime]]):
        self.responses = responses
        self.calls: list[str] = []

    def __call__(self, url: str, *, timeout: float = 20.0):
        self.calls.append(url)
        if url not in self.responses:
            raise DataError(f"Could not fetch {url}: HTTP 404")
        payload, seen = self.responses[url]
        return copy.deepcopy(payload), seen


def underway_payload() -> dict:
    started = copy.deepcopy(EXAMPLE["nba_scoreboard"]["game"])
    started.update(gameStatus=2, gameStatusText="Q1 10:00")
    return {"scoreboard": {"gameDate": "2026-12-01", "games": [started]}}


def fetch_with(scoreboard: dict) -> FakeFetch:
    return FakeFetch({
        nba.SCOREBOARD_URL: (scoreboard, NBA_SEEN),
        kalshi.event_url("KXNBAGAME-26DEC01INDCLE"): (kalshi_payload(), KALSHI_SEEN),
    })


class LiveSlateTest(unittest.TestCase):
    def test_real_dec1_game_matches_and_missing_market_stays_isolated(self):
        fetch = fetch_with(scoreboard_payload(SYNTHETIC_GAME))
        slate = live.load_live_slate(fetch=fetch)

        real, synthetic = slate.matchups
        self.assertIs(real.state, MatchState.MATCHED)
        self.assertEqual(real.quote_for(real.game.away).ask_cents, Decimal("47"))
        self.assertEqual(real.quote_for(real.game.home).ask_cents, Decimal("55"))
        self.assertIs(synthetic.state, MatchState.NO_MARKET)
        self.assertFalse(synthetic.market_available)
        self.assertIn("KXNBAGAME-26DEC01PHXDEN", slate.errors["SYNTHETIC-0001"])
        self.assertNotIn(real.game.game_id, slate.errors)
        self.assertIn(kalshi.event_url("KXNBAGAME-26DEC01PHXDEN"), fetch.calls)

    def test_scoreboard_failure_is_reported(self):
        with self.assertRaises(DataError):
            live.load_live_slate(fetch=FakeFetch({}))

    def test_game_underway_is_not_pregame_even_with_a_market(self):
        slate = live.load_live_slate(fetch=fetch_with(underway_payload()))
        self.assertIs(slate.matchups[0].state, MatchState.NOT_PREGAME)
        self.assertFalse(slate.matchups[0].quotes)

    def test_scoreboard_keeps_partial_scores_out_of_game_results(self):
        payload = underway_payload()
        raw = payload["scoreboard"]["games"][0]
        raw["awayTeam"]["score"], raw["homeTeam"]["score"] = "0", "unavailable"
        scoreboard = nba.fetch_scoreboard(fetch=fetch_with(payload))
        (game,) = scoreboard.games
        self.assertEqual(scoreboard.scores[game.game_id], nba.ScoreboardScore(away=0, home=None))
        self.assertIsNone(game.away_score)
        self.assertIsNone(game.home_score)

        raw.update(gameStatus=3, gameStatusText="Final")
        raw["homeTeam"]["score"] = 101
        scoreboard = nba.fetch_scoreboard(fetch=fetch_with(payload))
        (game,) = scoreboard.games
        self.assertEqual(scoreboard.scores[game.game_id], nba.ScoreboardScore(away=0, home=101))
        self.assertEqual((game.away_score, game.home_score), (0, 101))

    def test_game_underway_keeps_event_for_validated_current_asks(self):
        slate = live.load_live_slate(fetch=fetch_with(underway_payload()))
        game = slate.matchups[0].game
        current = current_quotes(game, slate.events[game.game_id])
        self.assertEqual({code: q.ask_cents for code, q in current.items()},
                         {"IND": Decimal("47"), "CLE": Decimal("55")})

    def test_current_quotes_rejects_wrong_event_and_wrong_yes_team(self):
        slate = live.load_live_slate(fetch=fetch_with(underway_payload()))
        game = slate.matchups[0].game
        event = slate.events[game.game_id]
        other_event = dataclasses.replace(event, event_ticker="KXNBAGAME-26DEC02INDCLE")
        self.assertEqual(current_quotes(game, other_event), {})
        self.assertEqual(current_quotes(game, None), {})

        payload = kalshi_payload()
        for market in payload["markets"]:
            market["yes_sub_title"] = "Cleveland"  # both contracts claim CLE
        bad = kalshi.parse_event(payload, source_url=event.source.url, observed_at=KALSHI_SEEN)
        self.assertEqual(set(current_quotes(game, bad)), {"CLE"})

    def test_forecaster_sees_only_the_game_and_is_attached_before_tipoff(self):
        seen: list[object] = []

        def forecaster(game):
            seen.append(game)
            return Forecast(game.game_id, datetime(2026, 12, 1, 20, tzinfo=timezone.utc),
                            Decimal("0.6"), Decimal("0.4"), "test-model")

        slate = live.load_live_slate(fetch=fetch_with(scoreboard_payload()), forecaster=forecaster)
        self.assertEqual(len(seen), 1)
        self.assertIsInstance(seen[0], Game)
        self.assertEqual(slate.matchups[0].forecast.model_version, "test-model")

    def test_failing_forecaster_keeps_the_market_comparison(self):
        def forecaster(game):
            raise DataError("not enough completed games")

        slate = live.load_live_slate(fetch=fetch_with(scoreboard_payload()), forecaster=forecaster)
        matchup = slate.matchups[0]
        self.assertIs(matchup.state, MatchState.MATCHED)
        self.assertIsNone(matchup.forecast)
        self.assertIn("not enough completed games", slate.errors[matchup.game.game_id])


if __name__ == "__main__":
    unittest.main()
