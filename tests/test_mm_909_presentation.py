"""MM-909: the matchup header follows the pregame gate and escapes its inputs."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import re
import unittest
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from marketmind_dashboard import live, presentation, replay
from marketmind_dashboard.models import Forecast

from tests.test_dashboard import APP
from tests.test_nba_003_dashboard import PREGAME, TIPOFF, forecast_slate, underway_slate


def header_html(app: AppTest) -> str:
    headers = [h.proto.body for h in app.html if h.proto.body.startswith("<section class=\"mm-header\"")]
    assert len(headers) == 1, headers
    return headers[0]


def percents(html: str) -> list[str]:
    return re.findall(r"\d+(?:\.\d)?%", html)


class MatchupHeaderTest(unittest.TestCase):
    def setUp(self):
        self.matchup, _, _ = replay.load_replay_bundle(replay.DEFAULT_SNAPSHOT, history_path=replay.DEFAULT_HISTORY)
        self.game = self.matchup.game

    def experimental(self, home: str) -> Forecast:
        home_p = Decimal(home)
        return replace(self.matchup.forecast, model_version="exp",
                       home_win_probability=home_p, away_win_probability=1 - home_p)

    def test_marks_sit_at_home_probability_for_each_model(self):
        html = presentation.matchup_header(self.game, self.matchup.forecast, self.experimental("0.597"))
        elo_home = float(self.matchup.forecast.home_win_probability)
        self.assertIn(f'mm-mark--elo" style="left:{elo_home * 100:.2f}%"', html)
        self.assertIn('mm-mark--exp" style="left:59.70%"', html)
        self.assertIn("Experimental · Cleveland Cavaliers 59.7%", html)
        self.assertIn("Model probabilities, not prices", html)

    def test_no_forecast_shows_teams_and_note_without_numbers(self):
        html = presentation.matchup_header(self.game, None, note="Withheld.")
        self.assertIn("Indiana Pacers", html)
        self.assertIn("Cleveland Cavaliers", html)
        self.assertIn("Withheld.", html)
        self.assertEqual(percents(html), [])
        self.assertNotIn("mm-mark", html)

    def test_team_names_and_note_are_escaped(self):
        game = replace(self.game, home=replace(self.game.home, name='<img src=x onerror="alert(1)">'))
        html = presentation.matchup_header(game, self.matchup.forecast, note="<b>note</b>")
        self.assertNotIn("<img", html)
        self.assertNotIn("<b>", html)
        self.assertIn("&lt;img", html)

    def test_extreme_probability_stays_on_the_scale(self):
        self.assertEqual(presentation._position(Decimal("1")), "100.00%")
        self.assertEqual(presentation._position(Decimal("0")), "0.00%")


class DashboardHeaderGateTest(unittest.TestCase):
    def setUp(self):
        st.cache_resource.clear()

    def test_replay_header_shows_elo_probabilities(self):
        app = AppTest.from_file(str(APP), default_timeout=20).run()
        self.assertFalse(app.exception)
        html = header_html(app)
        model = [m.value for m in app.metric if m.label.endswith(" · model")]
        self.assertEqual(percents(html)[:2], model)
        self.assertNotIn("¢", html)  # prices stay in the Kalshi panel

    def test_live_header_withdraws_numbers_at_tipoff(self):
        with patch.object(live, "load_live_slate", lambda **_: forecast_slate()):
            with patch.object(live, "utc_now", lambda: PREGAME):
                app = AppTest.from_file(str(APP), default_timeout=10).run()
                app.sidebar.radio[0].set_value("Live today").run()
                self.assertEqual(percents(header_html(app))[:2], ["40%", "60%"])
            for moment in (TIPOFF, TIPOFF + timedelta(seconds=15)):
                with self.subTest(moment=moment), patch.object(live, "utc_now", lambda: moment):
                    app.run()
                    self.assertFalse(app.exception)
                    html = header_html(app)
                    self.assertEqual(percents(html), [])
                    self.assertIn("withheld because the game has started", html)

    def test_live_header_withdraws_numbers_when_nba_reports_start_before_tipoff(self):
        # NBA status says the game is underway while the clock is still before scheduled tipoff.
        slate = underway_slate(seen=PREGAME - timedelta(seconds=5))
        self.assertFalse(slate.matchups[0].game.is_scheduled)
        with (patch.object(live, "load_live_slate", lambda **_: slate),
              patch.object(live, "utc_now", lambda: PREGAME)):
            app = AppTest.from_file(str(APP), default_timeout=10).run()
            app.sidebar.radio[0].set_value("Live today").run()
        self.assertFalse(app.exception)
        html = header_html(app)
        self.assertEqual(percents(html), [])
        self.assertNotIn("mm-mark", html)
        self.assertIn("withheld because the game has started", html)


if __name__ == "__main__":
    unittest.main()
