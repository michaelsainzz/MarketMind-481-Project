"""NBA-003 simulated paper trading. Forecasts and outcomes are SYNTHETIC."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from marketmind_dashboard import paper

from tests.test_nba_003_evaluation import forecast, outcome, real_row


class PaperTradingTest(unittest.TestCase):
    def test_buys_the_side_with_enough_edge_and_settles_on_the_final(self):
        row = real_row(**forecast("0.35"))  # IND 0.65 vs 47¢ ask: edge 0.18
        summary, trades = paper.simulate([row], outcome(row, "IND"))
        (trade,) = trades
        self.assertEqual((trade.team_code, trade.ask_cents, trade.edge), ("IND", Decimal("47"), Decimal("0.18")))
        self.assertEqual(trade.ticker, "KXNBAGAME-26DEC01INDCLE-IND")
        self.assertEqual((trade.payout_cents, trade.pnl_cents), (Decimal(100), Decimal(53)))
        self.assertEqual((summary.trades, summary.settled, summary.wins), (1, 1, 1))
        self.assertEqual(summary.pnl_cents, Decimal(53))

        _, losing = paper.simulate([row], outcome(row, "CLE"))
        self.assertEqual(losing[0].pnl_cents, Decimal(-47))

    def test_no_trade_below_threshold_or_without_a_forecast(self):
        fair = real_row(**forecast("0.55"))  # CLE edge 0.00, IND edge -0.02
        summary, trades = paper.simulate([fair, replace(real_row(), game_id="X")], {})
        self.assertEqual(trades, [])
        self.assertEqual(summary.games_considered, 1)

    def test_unresolved_trade_stays_open_and_out_of_pnl(self):
        row = real_row(**forecast("0.35"))
        summary, trades = paper.simulate([row], {})
        self.assertIsNone(trades[0].pnl_cents)
        self.assertEqual((summary.open, summary.settled, summary.cost_cents), (1, 0, Decimal(0)))

    def test_uses_only_the_latest_pregame_observation(self):
        row = real_row(**forecast("0.35"))
        after_tipoff = replace(row, market_observed_at=row.tipoff, away_ask_cents=Decimal("5"))
        _, trades = paper.simulate([row, after_tipoff], outcome(row, "IND"))
        self.assertEqual(trades[0].ask_cents, Decimal("47"))
        self.assertLess(trades[0].observed_at, row.tipoff)

    def test_later_market_only_row_keeps_the_earlier_paired_trade(self):
        row = real_row(**forecast("0.35"))
        market_only = replace(real_row(), market_observed_at=row.tipoff - timedelta(minutes=10),
                              nba_observed_at=row.tipoff - timedelta(minutes=10),
                              logged_at=row.tipoff - timedelta(minutes=9),
                              away_ask_cents=Decimal("90"))
        _, trades = paper.simulate([row, market_only], outcome(row, "IND"))
        self.assertEqual(trades[0].ask_cents, Decimal("47"))

    def test_replay_rows_and_negative_edge_are_rejected_by_default(self):
        replayed = real_row(mode="replay", **forecast("0.35"))
        self.assertEqual(paper.simulate([replayed], {})[1], [])
        with self.assertRaises(ValueError):
            paper.simulate([], {}, edge=Decimal("-0.01"))

    def test_ledger_csv_and_label(self):
        row = real_row(**forecast("0.35"))
        summary, trades = paper.simulate([row], outcome(row, "IND"))
        self.assertIn("no orders placed", summary.lines()[0])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.csv"
            paper.write_ledger(path, trades)
            lines = path.read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].startswith("game_id,team_code,ticker"))
        self.assertIn("KXNBAGAME-26DEC01INDCLE-IND", lines[1])


if __name__ == "__main__":
    unittest.main()
