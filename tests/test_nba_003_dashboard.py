"""NBA-003 live dashboard mode, run offline with patched public reads.

Uses the real Dec 1 snapshot plus the SYNTHETIC PHX at DEN game from
test_nba_003_live for the missing-market case.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import unittest
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from marketmind_dashboard import kalshi, live, nba
from marketmind_dashboard.models import DataError, Forecast

from tests.test_nba_003_live import (
    SYNTHETIC_GAME, fetch_with, kalshi_payload, scoreboard_payload, underway_payload,
)


APP = Path(__file__).resolve().parents[1] / "app.py"
REAL_LOAD = live.load_live_slate
TIPOFF = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)  # Dec 1 IND at CLE
PREGAME = TIPOFF - timedelta(seconds=15)


def fake_slate(**_kwargs):
    return REAL_LOAD(fetch=fetch_with(scoreboard_payload(SYNTHETIC_GAME)))


def forecast_slate():
    def forecaster(game):
        return Forecast(game.game_id, TIPOFF - timedelta(hours=2),
                        Decimal("0.6"), Decimal("0.4"), "test-model")
    return REAL_LOAD(fetch=fetch_with(scoreboard_payload()), forecaster=forecaster)


def underway_slate(*, away=0, home=12, seen=TIPOFF + timedelta(seconds=10), quote_time=None):
    payload = underway_payload()
    game = payload["scoreboard"]["games"][0]
    game["awayTeam"]["score"], game["homeTeam"]["score"] = away, home
    fetch = fetch_with(payload)
    fetch.responses[nba.SCOREBOARD_URL] = (payload, seen)
    ticker = kalshi.event_url("KXNBAGAME-26DEC01INDCLE")
    fetch.responses[ticker] = (kalshi_payload(), quote_time or seen + timedelta(seconds=1))

    def forecaster(game):
        return Forecast(game.game_id, TIPOFF - timedelta(hours=2),
                        Decimal("0.6"), Decimal("0.4"), "test-model")

    return REAL_LOAD(fetch=fetch, forecaster=forecaster)


def failing_slate(**_kwargs):
    raise DataError("Could not fetch scoreboard: HTTP 403")


class LiveDashboardTest(unittest.TestCase):
    def setUp(self):
        st.cache_resource.clear()
        # Pin the clock just before the fixture game's tipoff.
        clock = patch.object(live, "utc_now", lambda: PREGAME)
        clock.start()
        self.addCleanup(clock.stop)

    def open_live(self, loader):
        with patch.object(live, "load_live_slate", loader):
            app = AppTest.from_file(str(APP), default_timeout=10).run()
            app.sidebar.radio[0].set_value("Live today").run()
        return app

    def test_cached_matchup_stops_being_pregame_at_tipoff(self):
        # Issue #5: same cached slate rendered before, at and after tipoff.
        calls = []

        def counted(**_kwargs):
            calls.append(1)
            return forecast_slate()

        with patch.object(live, "load_live_slate", counted):
            app = AppTest.from_file(str(APP), default_timeout=10).run()
            app.sidebar.radio[0].set_value("Live today").run()
            self.assertEqual({m.label: m.value for m in app.metric}, {
                "Indiana Pacers · model": "40%", "Cleveland Cavaliers · model": "60%",
                "Indiana Pacers": "47¢", "Cleveland Cavaliers": "55¢"})

            for moment in (TIPOFF, TIPOFF + timedelta(seconds=15)):
                with self.subTest(moment=moment), patch.object(live, "utc_now", lambda: moment):
                    app.run()
                    self.assertFalse(app.exception)
                    values = {m.label: m.value for m in app.metric}
                    self.assertEqual(values, {"Indiana Pacers": "Unavailable",
                                              "Cleveland Cavaliers": "Unavailable"})
                    self.assertIn("pregame forecast is no longer shown", app.info[0].value)
                    self.assertIn("has passed since these prices were read", app.warning[0].value)
                    self.assertTrue(any("predate the confirmed start" in c.value for c in app.caption))
        self.assertEqual(len(calls), 1)  # one cached fetch throughout

    def test_replay_keeps_its_historical_data_after_tipoff(self):
        with patch.object(live, "utc_now", lambda: TIPOFF + timedelta(days=1)):
            app = AppTest.from_file(str(APP), default_timeout=10).run()
        self.assertEqual({m.label: m.value for m in app.metric if not m.label.endswith((" · model", " · experimental"))},
                         {"Indiana Pacers": "47¢", "Cleveland Cavaliers": "55¢"})

    def test_live_mode_shows_gated_asks_and_unavailable_markets(self):
        with patch.object(live, "load_live_slate", fake_slate):
            app = AppTest.from_file(str(APP), default_timeout=10).run()
            app.sidebar.radio[0].set_value("Live today").run()
            self.assertFalse(app.exception)
            self.assertTrue(any("Live · NBA Dec 01, 2026" in item.value for item in app.markdown))
            self.assertEqual(app.selectbox[0].options,
                             ["Indiana Pacers at Cleveland Cavaliers", "Phoenix Suns at Denver Nuggets"])
            self.assertEqual({m.label: m.value for m in app.metric},
                             {"Indiana Pacers": "47¢", "Cleveland Cavaliers": "55¢"})
            self.assertIn("No eligible NBA final-score forecast", app.info[0].value)

            app.selectbox[0].set_value("Phoenix Suns at Denver Nuggets").run()
            self.assertFalse(app.exception)
            self.assertEqual([m.value for m in app.metric], ["Unavailable", "Unavailable"])
            self.assertIn("No pregame market comparison", app.warning[0].value)
            self.assertTrue(any("KXNBAGAME-26DEC01PHXDEN unavailable" in c.value for c in app.caption))

    def test_live_scores_and_current_asks_update_on_refresh(self):
        before = underway_slate()
        after = underway_slate(away=7, home=16, seen=TIPOFF + timedelta(seconds=35))
        with (
            patch.object(live, "load_live_slate", side_effect=[before, after]) as fetch,
            patch.object(live, "utc_now", lambda: TIPOFF + timedelta(seconds=40)),
        ):
            app = AppTest.from_file(str(APP)).run()
            app.sidebar.radio[0].set_value("Live today").run()
            self.assertFalse(app.exception)
            self.assertIn("No pregame market comparison", app.warning[0].value)
            self.assertTrue(any("at or after scheduled tipoff" in c.value for c in app.caption))
            self.assertEqual({m.label: m.value for m in app.metric}, {
                "Indiana Pacers · score": "0", "Cleveland Cavaliers · score": "12",
                "Indiana Pacers": "47¢", "Cleveland Cavaliers": "55¢",
            })

            next(button for button in app.button if button.label == "Refresh live data").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.selectbox[0].value, "Indiana Pacers at Cleveland Cavaliers")
            self.assertEqual({m.label: m.value for m in app.metric}, {
                "Indiana Pacers · score": "7", "Cleveland Cavaliers · score": "16",
                "Indiana Pacers": "47¢", "Cleveland Cavaliers": "55¢",
            })
            self.assertEqual(fetch.call_count, 2)

    def test_nba_status_hides_forecast_and_stale_asks_before_scheduled_tipoff(self):
        seen = PREGAME - timedelta(seconds=1)
        stale = underway_slate(seen=seen, quote_time=seen - timedelta(seconds=2))
        app = self.open_live(lambda **_kwargs: stale)
        self.assertFalse(app.exception)
        self.assertTrue(any("pregame forecast is no longer shown" in item.value for item in app.info))
        self.assertEqual({m.label: m.value for m in app.metric}, {
            "Indiana Pacers · score": "0", "Cleveland Cavaliers · score": "12",
            "Indiana Pacers": "Unavailable", "Cleveland Cavaliers": "Unavailable",
        })
        self.assertTrue(any("predate the confirmed start" in item.value for item in app.caption))

    def test_reports_early_live_ask_using_nba_status_without_claiming_after_tipoff(self):
        early = underway_slate(seen=PREGAME - timedelta(seconds=2))
        app = self.open_live(lambda **_kwargs: early)
        captions = [item.value for item in app.caption]
        self.assertIn("Asks observed after the NBA reported the game had started.", captions)
        self.assertFalse(any("at or after scheduled tipoff" in item for item in captions))
        self.assertEqual([m.value for m in app.metric][-2:], ["47¢", "55¢"])

    def test_live_failure_is_readable_and_replay_is_default(self):
        app = self.open_live(failing_slate)
        self.assertFalse(app.exception)
        self.assertIn("Live NBA data is unavailable", app.error[0].value)

        default = AppTest.from_file(str(APP), default_timeout=10).run()
        self.assertEqual(default.sidebar.radio[0].value, "Replay")
        self.assertTrue(any("Replay · Dec 01, 2026" in item.value for item in default.markdown))


if __name__ == "__main__":
    unittest.main()
