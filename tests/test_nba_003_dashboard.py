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

from marketmind_dashboard import live
from marketmind_dashboard.models import DataError, Forecast

from tests.test_nba_003_live import (
    SYNTHETIC_GAME, fetch_with, scoreboard_payload, underway_payload,
)


APP = Path(__file__).resolve().parents[1] / "app.py"
REAL_LOAD = live.load_live_slate
TIPOFF = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)  # Dec 1 IND at CLE
PREGAME = TIPOFF - timedelta(seconds=15)


def fake_slate():
    return REAL_LOAD(fetch=fetch_with(scoreboard_payload(SYNTHETIC_GAME)))


def forecast_slate():
    def forecaster(game):
        return Forecast(game.game_id, TIPOFF - timedelta(hours=2),
                        Decimal("0.6"), Decimal("0.4"), "test-model")
    return REAL_LOAD(fetch=fetch_with(scoreboard_payload()), forecaster=forecaster)


def underway_slate():
    return REAL_LOAD(fetch=fetch_with(underway_payload()))


def failing_slate():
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
            app.radio[0].set_value("Live today").run()
        return app

    def test_cached_matchup_stops_being_pregame_at_tipoff(self):
        # Issue #5: same cached slate rendered before, at and after tipoff.
        calls = []

        def counted():
            calls.append(1)
            return forecast_slate()

        with patch.object(live, "load_live_slate", counted):
            app = AppTest.from_file(str(APP), default_timeout=10).run()
            app.radio[0].set_value("Live today").run()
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
                    self.assertTrue(any("read before tipoff" in c.value for c in app.caption))
        self.assertEqual(len(calls), 1)  # one cached fetch throughout

    def test_replay_keeps_its_historical_data_after_tipoff(self):
        with patch.object(live, "utc_now", lambda: TIPOFF + timedelta(days=1)):
            app = AppTest.from_file(str(APP), default_timeout=10).run()
        self.assertEqual({m.label: m.value for m in app.metric},
                         {"Indiana Pacers": "47¢", "Cleveland Cavaliers": "55¢"})

    def test_live_mode_shows_gated_asks_and_unavailable_markets(self):
        with patch.object(live, "load_live_slate", fake_slate):
            app = AppTest.from_file(str(APP), default_timeout=10).run()
            app.radio[0].set_value("Live today").run()
            self.assertFalse(app.exception)
            self.assertTrue(any("Live · NBA Dec 01, 2026" in item.value for item in app.markdown))
            self.assertEqual(app.selectbox[0].options,
                             ["Indiana Pacers at Cleveland Cavaliers", "Phoenix Suns at Denver Nuggets"])
            self.assertEqual({m.label: m.value for m in app.metric},
                             {"Indiana Pacers": "47¢", "Cleveland Cavaliers": "55¢"})
            self.assertIn("Elo model (NBA-006) is not connected", app.info[0].value)

            app.selectbox[0].set_value("Phoenix Suns at Denver Nuggets").run()
            self.assertFalse(app.exception)
            self.assertEqual([m.value for m in app.metric], ["Unavailable", "Unavailable"])
            self.assertIn("No pregame market comparison", app.warning[0].value)
            self.assertTrue(any("KXNBAGAME-26DEC01PHXDEN unavailable" in c.value for c in app.caption))

    def test_game_underway_shows_current_asks_labeled_in_game(self):
        app = self.open_live(underway_slate)
        self.assertFalse(app.exception)
        self.assertIn("No pregame market comparison", app.warning[0].value)
        self.assertTrue(any(h.value == "Current Kalshi YES prices" for h in app.subheader))
        self.assertTrue(any("Not a pregame comparison" in c.value for c in app.caption))
        self.assertEqual({m.label: m.value for m in app.metric},
                         {"Indiana Pacers": "47¢", "Cleveland Cavaliers": "55¢"})
        self.assertFalse(app.dataframe)  # no all-games table

    def test_live_failure_is_readable_and_replay_is_default(self):
        app = self.open_live(failing_slate)
        self.assertFalse(app.exception)
        self.assertIn("Live NBA data is unavailable", app.error[0].value)

        default = AppTest.from_file(str(APP), default_timeout=10).run()
        self.assertEqual(default.radio[0].value, "Replay")
        self.assertTrue(any("Replay · Dec 01, 2026" in item.value for item in default.markdown))


if __name__ == "__main__":
    unittest.main()
