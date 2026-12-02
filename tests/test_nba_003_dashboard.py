"""NBA-003 live dashboard mode, run offline with patched public reads.

Uses the real Dec 1 snapshot plus the SYNTHETIC PHX at DEN game from
test_nba_003_live for the missing-market case.
"""

from __future__ import annotations

from pathlib import Path
import unittest
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from marketmind_dashboard import live
from marketmind_dashboard.models import DataError

from tests.test_nba_003_live import (
    SYNTHETIC_GAME, fetch_with, scoreboard_payload, underway_payload,
)


APP = Path(__file__).resolve().parents[1] / "app.py"
REAL_LOAD = live.load_live_slate


def fake_slate():
    return REAL_LOAD(fetch=fetch_with(scoreboard_payload(SYNTHETIC_GAME)))


def underway_slate():
    return REAL_LOAD(fetch=fetch_with(underway_payload()))


def failing_slate():
    raise DataError("Could not fetch scoreboard: HTTP 403")


class LiveDashboardTest(unittest.TestCase):
    def setUp(self):
        st.cache_resource.clear()

    def open_live(self, loader):
        with patch.object(live, "load_live_slate", loader):
            app = AppTest.from_file(str(APP), default_timeout=10).run()
            app.radio[0].set_value("Live today").run()
        return app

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
