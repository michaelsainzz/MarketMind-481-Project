import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from marketmind_dashboard import replay


APP = Path(__file__).resolve().parents[1] / "app.py"


class DashboardTest(unittest.TestCase):
    def test_saved_matchup_displays_historical_asks_and_elo_backtest(self):
        app = AppTest.from_file(str(APP)).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox[0].value, "Indiana Pacers at Cleveland Cavaliers")
        self.assertTrue(any("Replay · Dec 01, 2026" in item.value for item in app.markdown))
        self.assertIn("Tipoff · Dec 01, 2026 at 07:00 PM EST", [c.value for c in app.caption])
        self.assertIn("Kalshi observation · Dec 01, 2026 at 05:54 PM EST", [c.value for c in app.caption])
        self.assertEqual(
            {metric.label: metric.value for metric in app.metric if not metric.label.endswith((" · model", " · experimental"))},
            {"Indiana Pacers": "47¢", "Cleveland Cavaliers": "55¢"},
        )
        model = [metric.value for metric in app.metric if metric.label.endswith(" · model")]
        self.assertEqual(len(model), 2)
        self.assertTrue(any("Historical Elo backtest" in item.value for item in app.caption))
        self.assertTrue(any("Model favorite" in item.value for item in app.caption))
        for ticker in ("KXNBAGAME-26DEC01INDCLE-IND", "KXNBAGAME-26DEC01INDCLE-CLE"):
            link = f"[{ticker}](https://external-api.kalshi.com/trade-api/v2/markets/{ticker})"
            self.assertIn(link, [item.value for item in app.markdown])

    def test_invalid_one_team_quote_does_not_hide_the_other(self):
        snapshot = json.loads(replay.DEFAULT_SNAPSHOT.read_text(encoding="utf-8"))
        cases = (
            ("yes_sub_title", "Cleveland"),
            ("yes_sub_title", None),
            ("close_time", "invalid timestamp"),
            ("event_ticker", "KXNBAGAME-26DEC02INDCLE"),
            ("yes_ask_dollars", "NaN"),
            ("yes_ask_size_fp", "0.00"),
            ("status", "closed"),
            ("rules_primary", "Total points over 220.5."),
        )
        for field, invalid_value in cases:
            with self.subTest(field=field), TemporaryDirectory() as directory:
                fixture = Path(directory) / "missing_quote.json"
                market = snapshot["kalshi_event"]["markets"][0]
                original_market = market.copy()
                market[field] = invalid_value
                fixture.write_text(json.dumps(snapshot), encoding="utf-8")
                snapshot["kalshi_event"]["markets"][0] = original_market
                with patch.object(replay, "DEFAULT_SNAPSHOT", fixture):
                    app = AppTest.from_file(str(APP)).run()
                self.assertFalse(app.exception)
                self.assertEqual(app.selectbox[0].value, "Indiana Pacers at Cleveland Cavaliers")
                self.assertEqual([metric.value for metric in app.metric if not metric.label.endswith((" · model", " · experimental"))], ["Unavailable", "55¢"])
                self.assertFalse(any("KXNBAGAME-26DEC01INDCLE-IND" in item.value for item in app.markdown))

    def test_same_teams_on_another_market_date_are_not_displayed(self):
        snapshot = json.loads(replay.DEFAULT_SNAPSHOT.read_text(encoding="utf-8"))
        event = snapshot["kalshi_event"]
        wrong_event = event["event"]["event_ticker"].replace("DEC01", "DEC02")
        event["event"]["event_ticker"] = wrong_event
        for market in event["markets"]:
            market["event_ticker"] = wrong_event
            market["ticker"] = market["ticker"].replace("DEC01", "DEC02")

        with TemporaryDirectory() as directory:
            fixture = Path(directory) / "wrong_market_date.json"
            fixture.write_text(json.dumps(snapshot), encoding="utf-8")
            with patch.object(replay, "DEFAULT_SNAPSHOT", fixture):
                app = AppTest.from_file(str(APP)).run()

        self.assertFalse(app.exception)
        self.assertEqual([metric.value for metric in app.metric if not metric.label.endswith((" · model", " · experimental"))], ["Unavailable", "Unavailable"])

    def test_missing_and_invalid_snapshot_show_readable_errors(self):
        with TemporaryDirectory() as directory:
            fixture = Path(directory) / "replay.json"
            for contents, message in (
                (None, "could not be read"),
                ("{", "could not be read"),
                ("{}", "missing valid pregame NBA matchup data"),
            ):
                with self.subTest(contents=contents):
                    if contents is not None:
                        fixture.write_text(contents, encoding="utf-8")
                    with patch.object(replay, "DEFAULT_SNAPSHOT", fixture):
                        app = AppTest.from_file(str(APP)).run()
                    self.assertFalse(app.exception)
                    self.assertIn(message, app.error[0].value)


if __name__ == "__main__":
    unittest.main()
