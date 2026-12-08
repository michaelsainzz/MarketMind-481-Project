"""MM-908-B: paper budget and payout preview for one hypothetical position.

Unit tests use hand-built quotes. Dashboard tests use the saved Dec 1 replay and
time-controlled live reads; nothing here saves a position or touches the ledger.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
import copy
import sys
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from marketmind_dashboard import experimental, kalshi, live, nba, paper, paper_preview as pp
from marketmind_dashboard.models import Forecast, Quote, Team
from tests.test_nba_003_dashboard import TIPOFF
from tests.test_nba_003_live import SYNTHETIC_GAME, fetch_with, kalshi_payload, scoreboard_payload


APP = Path(__file__).resolve().parents[1] / "app.py"
CLE = Team("CLE", "Cleveland", "Cavaliers")
SEEN = TIPOFF - timedelta(hours=1)


def headings_in_order(app) -> list[str]:
    """Header and subheader text in page order, walking the rendered element tree."""
    found: list[str] = []

    def walk(node):
        children = getattr(node, "children", None) or {}
        for child in (children.values() if isinstance(children, dict) else children):
            if type(child).__name__ in ("Header", "Subheader"):
                found.append(child.value)
            walk(child)

    walk(app.main)
    return found


def default_int_digit_limit(test: unittest.TestCase) -> None:
    """Pin Python's 4,300-digit int-to-text limit for a test, whatever the environment sets."""
    previous = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(4300)
    test.addCleanup(sys.set_int_max_str_digits, previous)


def quote(ask: str, size: str | None = None) -> Quote:
    return Quote("KXNBAGAME-X-CLE", "CLE", "Cleveland", Decimal(ask), SEEN,
                 status="active", ask_size=None if size is None else Decimal(size))


def preview(budget: str, ask: str, size: str | None = None) -> pp.Scenario:
    return pp.scenario(pp.parse_budget(budget), CLE, quote(ask, size))


class BudgetTest(unittest.TestCase):
    def test_accepts_dollars_with_at_most_two_decimals_including_zero(self):
        self.assertEqual(pp.parse_budget("100.00"), Decimal("100.00"))
        self.assertEqual(pp.parse_budget(" $25.5 "), Decimal("25.5"))
        self.assertEqual(pp.parse_budget("0"), Decimal("0"))
        self.assertEqual(pp.parse_budget(".50"), Decimal("0.50"))
        self.assertEqual(pp.parse_budget("1000000.01"), Decimal("1000000.01"))  # no cap beyond the task's rules

    def test_rejects_blank_negative_nonfinite_malformed_and_sub_cent(self):
        cases = {
            "": "Enter a paper budget", "   ": "Enter a paper budget",
            "-5": "cannot be negative", "-0": "cannot be negative",
            "NaN": "finite", "Infinity": "finite",
            "ten dollars": "dollar amount", "1,000": "dollar amount",
            "1__0.00": "plain dollar amount", "1.234E2": "plain dollar amount", "1e2": "plain dollar amount",
            "+5": "plain dollar amount", "5.": "plain dollar amount", ".": "plain dollar amount",
            "10.001": "two decimal places", ".505": "two decimal places",
        }
        for text, message in cases.items():
            with self.subTest(text=text), self.assertRaises(pp.BudgetError) as caught:
                pp.parse_budget(text)
            self.assertIn(message, str(caught.exception))


class ScenarioTest(unittest.TestCase):
    def test_acceptance_example_100_dollars_at_55_cents(self):
        result = preview("100.00", "55", size="500")
        self.assertEqual(result.contracts, 181)
        self.assertEqual(pp.format_money(result.cost), "$99.55")
        self.assertEqual(pp.format_money(result.payout_if_win), "$181.00")
        self.assertEqual(pp.format_money(result.profit_if_win, signed=True), "+$81.45")
        self.assertEqual(pp.format_money(result.loss_if_lose), "−$99.55")
        self.assertEqual(pp.format_money(result.unspent), "$0.45")
        self.assertEqual(pp.format_percent(result.break_even_percent), "55%")
        self.assertFalse(result.size_limited)

    def test_known_size_caps_whole_contracts_and_explains(self):
        result = preview("100.00", "55", size="40.7")
        self.assertEqual((result.contracts, result.affordable), (40, 181))
        self.assertTrue(result.size_limited)
        self.assertEqual(result.cost, Decimal("22.00"))
        self.assertEqual(result.unspent, Decimal("78.00"))
        self.assertIn("limits the illustration to 40 of the 181", result.note())

    def test_unknown_size_is_conditional_on_a_full_fill(self):
        result = preview("100.00", "55")
        self.assertEqual(result.contracts, 181)
        self.assertIn("assumes all 181 contracts fill at this one ask", result.note())

    def test_known_size_below_one_contract_shows_zero_and_leaves_budget_unspent(self):
        result = preview("100.00", "55", size="0.6")
        self.assertEqual(result.contracts, 0)
        self.assertEqual(result.unspent, Decimal("100.00"))
        self.assertIn("below one contract", result.note())

    def test_fractional_cent_ask_keeps_precision_until_display(self):
        result = preview("100.00", "54.97")
        self.assertEqual(result.contracts, 181)  # 100 / 0.5497 = 181.9...
        self.assertEqual(result.cost, Decimal("99.4957"))
        self.assertEqual(result.profit_if_win, Decimal("81.5043"))
        self.assertEqual(result.unspent, Decimal("0.5043"))
        self.assertEqual(pp.format_money(result.cost), "$99.50")
        self.assertEqual(pp.format_percent(result.break_even_percent), "54.97%")

    def test_exact_multiple_spends_the_whole_budget(self):
        result = preview("55.00", "55")
        self.assertEqual((result.contracts, result.unspent), (100, Decimal("0")))

    def test_zero_budget_and_insufficient_funds_buy_nothing(self):
        for budget in ("0", "0.54"):
            with self.subTest(budget=budget):
                result = preview(budget, "55")
                self.assertEqual(result.contracts, 0)
                self.assertEqual(result.cost, Decimal(0))
                self.assertEqual(result.unspent, Decimal(budget))
                self.assertIn("cannot cover one contract", result.note())

    def test_profit_and_loss_are_complementary_outcomes(self):
        result = preview("250.00", "30")
        self.assertEqual(result.payout_if_win - result.cost, result.profit_if_win)
        self.assertEqual(result.loss_if_lose, -result.cost)
        self.assertEqual(result.cost + result.unspent, result.budget)

    def test_floor_is_exact_for_any_accepted_budget(self):
        asks = ("55", "54.97", "33.33", "0.0001", "99.99", "1", "100", "54.9700000000000000000000000001")
        budgets = ("0.01", "0.54", "1.00", "99.99", "12345.67", "1000000.01",
                   "60499999999999999999999999.99", "9" * 60 + ".99")
        for ask in asks:
            for budget in budgets:
                with self.subTest(ask=ask, budget=budget):
                    result = preview(budget, ask)
                    exact = Fraction(Decimal(budget)) / (Fraction(Decimal(ask)) / 100)
                    self.assertEqual(result.contracts, int(exact))  # floor of the exact ratio
                    self.assertEqual(Fraction(result.cost), Fraction(Decimal(ask)) / 100 * result.contracts)
                    self.assertEqual(Fraction(result.unspent), Fraction(Decimal(budget)) - Fraction(result.cost))
                    self.assertGreaterEqual(result.unspent, 0)
                    self.assertLess(Fraction(result.unspent), Fraction(Decimal(ask)) / 100)

    def test_extreme_accepted_quotes_stay_exact(self):
        huge_size = preview("100.00", "55", size="1E50")
        self.assertEqual((huge_size.contracts, huge_size.unspent), (181, Decimal("0.45")))
        tiny_ask = preview("100.00", "1E-50", size="40")
        self.assertEqual(tiny_ask.contracts, 40)
        self.assertTrue(tiny_ask.size_limited)
        self.assertEqual(Fraction(tiny_ask.cost), Fraction(40, 10 ** 52))
        self.assertEqual(Fraction(tiny_ask.unspent), 100 - Fraction(40, 10 ** 52))
        self.assertEqual(pp.format_money(tiny_ask.cost), "$0.00")
        self.assertEqual(pp.format_money(tiny_ask.unspent), "$100.00")
        unsized = preview("100.00", "1E-50")
        self.assertEqual(unsized.contracts, 10 ** 54)
        self.assertEqual(unsized.unspent, 0)
        self.assertEqual(pp.format_money(Decimal("9" * 60 + ".995")), "$" + f"{10 ** 60:,}" + ".00")

    def test_card_text_withholds_inputs_beyond_the_conversion_limit(self):
        default_int_digit_limit(self)
        normal = pp.card_text(pp.parse_budget("100.00"), CLE, quote("55"))
        self.assertEqual((normal.contracts, normal.at_risk, normal.profit_if_win, normal.break_even),
                         ("181", "$99.55", "+$81.45", "55%"))
        huge_budget = pp.parse_budget("9" * 4301 + ".00")  # accepted: the task sets no upper bound
        self.assertIsNone(pp.card_text(huge_budget, CLE, quote("55")))
        self.assertIsNone(pp.card_text(pp.parse_budget("100.00"), CLE, quote("1E-4300", size="40")))

    def test_large_amounts_display_with_separators(self):
        self.assertEqual(pp.format_money(Decimal("12345.678")), "$12,345.68")


SHARED_CLE_GAME = {
    "gameId": "SYNTHETIC-0002",
    "gameTimeUTC": "2026-12-02T02:00:00Z",
    "gameStatus": 1,
    "gameStatusText": "9:00 pm ET",
    "homeTeam": {"teamId": 1610612739, "teamName": "Cavaliers", "teamCity": "Cleveland", "teamTricode": "CLE"},
    "awayTeam": {"teamId": 1610612756, "teamName": "Suns", "teamCity": "Phoenix", "teamTricode": "PHX"},
}


def shared_cle_market() -> dict:
    """A SYNTHETIC validated PHX at CLE event: a second eligible game that also has a CLE contract."""
    market = kalshi_payload()
    market["event"].update(event_ticker="KXNBAGAME-26DEC01PHXCLE", title="Phoenix vs Cleveland",
                           sub_title="PHX vs CLE (Dec 1)")
    for item in market["markets"]:
        item["event_ticker"] = "KXNBAGAME-26DEC01PHXCLE"
        item["ticker"] = item["ticker"].replace("INDCLE-IND", "PHXCLE-PHX").replace("INDCLE", "PHXCLE")
        item["rules_primary"] = item["rules_primary"].replace("Indiana", "Phoenix")
        if item["yes_sub_title"] == "Indiana":
            item["yes_sub_title"] = "Phoenix"
    return market


def live_slate(*, seen=TIPOFF - timedelta(seconds=30), status=1, close_ind=False, extra=(), shared_cle=False,
               market_changes=None):
    payload = scoreboard_payload(*extra, *((SHARED_CLE_GAME,) if shared_cle else ()))
    payload["scoreboard"]["games"][0]["gameStatus"] = status
    fetch = fetch_with(payload)
    fetch.responses[nba.SCOREBOARD_URL] = (payload, seen)
    market = kalshi_payload()
    if close_ind:
        market["markets"][0]["status"] = "closed"
    for index, changes in (market_changes or {}).items():
        market["markets"][index].update(changes)
    fetch.responses[kalshi.event_url("KXNBAGAME-26DEC01INDCLE")] = (market, seen)
    if shared_cle:
        fetch.responses[kalshi.event_url("KXNBAGAME-26DEC01PHXCLE")] = (shared_cle_market(), seen)

    def forecaster(game):
        return Forecast(game.game_id, seen, Decimal("0.65"), Decimal("0.35"), "nba-elo-v1")

    return live.load_live_slate(fetch=fetch, forecaster=forecaster)


class DashboardPreviewTest(unittest.TestCase):
    def setUp(self):
        st.cache_resource.clear()
        self.addCleanup(st.cache_resource.clear)
        environ = patch.dict(os.environ, {}, clear=False)
        environ.start()
        self.addCleanup(environ.stop)
        os.environ.pop(experimental.ARTIFACT_ENV, None)
        no_bundle = patch.object(experimental, "BUNDLED_ARTIFACT", experimental.BUNDLED_ARTIFACT.with_name("absent-frozen.json"))
        no_bundle.start()
        self.addCleanup(no_bundle.stop)

    def cards(self, app):
        """The preview card text, one string per team card shown."""
        text = [m.value for m in app.markdown]
        return [line for line in text if line.startswith("**Whole contracts**")], " ".join(text)

    def contracts(self, app):
        return [line.split(" · ")[1] for line in self.cards(app)[0]]

    def selection(self, app):
        return next(r for r in app.radio if r.label == "Preview selection")

    def test_replay_shows_both_cards_with_the_100_dollar_example(self):
        app = AppTest.from_file(str(APP), default_timeout=20).run()
        self.assertFalse(app.exception)
        self.assertEqual(headings_in_order(app), [  # MM-909 header order, preview between prices and comparison
            "Elo Win Forecast", "Statistical Win Forecast (Experimental)", "Kalshi prices",
            "Paper budget preview", "Compare forecasts with Kalshi", "Game insight", "Final recap",  # MM-AI-004
        ])
        self.assertIn("Paper budget preview", [h.value for h in app.subheader])  # a subheader, not a header
        self.assertEqual(self.contracts(app), ["212", "181"])  # IND at its own 47¢, CLE at 55¢
        _, text = self.cards(app)
        for figure in ("**Amount at risk** (before fees) · $99.55", "Payout if they win · **$181.00**",
                       "Profit if they win · **+$81.45**", "Payout if they lose · **$0.00**",
                       "Loss if they lose · **−$99.55**", "**Cash left unspent** · $0.45",
                       "**Amount at risk** (before fees) · $99.64", "Profit if they win · **+$112.36**"):
            self.assertIn(figure, text)
        markdown = " ".join(m.value for m in app.markdown)
        self.assertIn("break even before fees: **55%**", markdown)
        self.assertIn("break even before fees: **47%**", markdown)
        self.assertIn("Experimental unavailable", markdown)  # missing model hides only its probability
        captions = " ".join(c.value for c in app.caption)
        self.assertIn("assumes all 181 contracts fill at this one ask", captions)
        self.assertIn("missed the MM-902 holdout calibration gate", captions)
        self.assertIn("not a recommendation", captions)
        selection = self.selection(app)
        self.assertEqual((selection.options, selection.value), (["Neither", "IND", "CLE"], "Neither"))

    def test_budget_changes_and_invalid_budgets(self):
        app = AppTest.from_file(str(APP), default_timeout=20).run()
        app.text_input(key="paper_budget").set_value("1.00").run()
        self.assertEqual(self.contracts(app), ["2", "1"])  # IND 47¢ ×2, CLE 55¢ ×1
        self.assertIn("**Cash left unspent** · $0.45", self.cards(app)[1])
        app.text_input(key="paper_budget").set_value("abc").run()
        self.assertFalse(app.exception)
        self.assertTrue(any("dollar amount" in e.value for e in app.error))
        self.assertEqual(self.contracts(app), [])
        app.text_input(key="paper_budget").set_value("0").run()
        self.assertEqual(self.contracts(app), ["0", "0"])

    def test_selecting_a_team_has_no_side_effect(self):
        app = AppTest.from_file(str(APP), default_timeout=20).run()
        before_tables = [t.value.to_dict() for t in app.table]
        before_cards = self.cards(app)[0]
        with (patch.object(paper, "simulate", side_effect=AssertionError("ledger touched")),
              patch.object(paper, "write_ledger", side_effect=AssertionError("ledger touched"))):
            self.selection(app).set_value("CLE").run()
        self.assertFalse(app.exception)
        self.assertEqual(self.selection(app).value, "CLE")
        self.assertEqual([t.value.to_dict() for t in app.table], before_tables)
        self.assertEqual(self.cards(app)[0], before_cards)
        self.assertIn("Selected for preview", " ".join(m.value for m in app.markdown))

    def open_live(self, slate, clock):
        patches = (patch.object(live, "load_live_slate", lambda **_: slate),
                   patch.object(live, "utc_now", lambda: clock))
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        app = AppTest.from_file(str(APP), default_timeout=20).run()
        app.sidebar.radio[0].set_value("Live today").run()
        self.assertFalse(app.exception)
        return app

    def test_live_before_tipoff_previews_and_withdraws_at_tipoff(self):
        clock = {"now": TIPOFF - timedelta(seconds=10)}
        slate = live_slate()
        with (patch.object(live, "load_live_slate", lambda **_: slate),
              patch.object(live, "utc_now", lambda: clock["now"])):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
            app.sidebar.radio[0].set_value("Live today").run()
            self.assertEqual(self.contracts(app), ["212", "181"])
            self.selection(app).set_value("CLE").run()
            clock["now"] = TIPOFF
            app.run()
        self.assertFalse(app.exception)
        self.assertEqual(self.contracts(app), [])
        self.assertTrue(any("paper preview is pregame only" in i.value for i in app.info))

    def test_confirmed_start_suppresses_the_preview(self):
        app = self.open_live(live_slate(status=2), TIPOFF - timedelta(seconds=10))
        self.assertTrue(any("paper preview is pregame only" in i.value for i in app.info))
        self.assertEqual(self.contracts(app), [])

    def test_stale_ask_hides_the_preview(self):
        seen = TIPOFF - timedelta(minutes=10)
        app = self.open_live(live_slate(seen=seen), seen + timedelta(seconds=121))  # still pregame
        self.assertEqual(self.contracts(app), [])
        self.assertTrue(any("No paper preview" in i.value and "more than 120 seconds old" in i.value
                            for i in app.info))

    def test_missing_ask_hides_only_that_team(self):
        app = self.open_live(live_slate(close_ind=True), TIPOFF - timedelta(seconds=10))
        self.assertEqual(self.selection(app).options, ["Neither", "CLE"])
        self.assertEqual(self.contracts(app), ["181"])
        self.assertTrue(any("Scenario unavailable" in c.value for c in app.caption))

    def test_matchup_change_and_eligibility_loss_clear_the_selection(self):
        seen = TIPOFF - timedelta(minutes=10)
        clock = {"now": seen + timedelta(seconds=10)}
        slate = live_slate(seen=seen, extra=(SYNTHETIC_GAME,))
        with (patch.object(live, "load_live_slate", lambda **_: slate),
              patch.object(live, "utc_now", lambda: clock["now"])):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
            app.sidebar.radio[0].set_value("Live today").run()
            real, other = app.selectbox[0].options
            self.selection(app).set_value("CLE").run()
            self.assertEqual(self.selection(app).value, "CLE")

            app.selectbox[0].set_value(other).run()  # no market: no preview controls
            app.selectbox[0].set_value(real).run()
            self.assertEqual(self.selection(app).value, "Neither")

            self.selection(app).set_value("CLE").run()
            clock["now"] = seen + timedelta(seconds=121)  # ask goes stale, still pregame
            app.run()
            self.assertTrue(any("No paper preview" in i.value for i in app.info))
            clock["now"] = seen + timedelta(seconds=10)  # eligible again
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(self.selection(app).value, "Neither")

    def test_switching_between_eligible_games_that_share_a_team_resets_to_neither(self):
        seen = TIPOFF - timedelta(minutes=10)
        slate = live_slate(seen=seen, shared_cle=True)
        self.assertEqual([len(m.quotes) for m in slate.matchups], [2, 2])  # both games eligible
        with (patch.object(live, "load_live_slate", lambda **_: slate),
              patch.object(live, "utc_now", lambda: seen + timedelta(seconds=10))):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
            app.sidebar.radio[0].set_value("Live today").run()
            first, second = app.selectbox[0].options
            self.selection(app).set_value("CLE").run()
            app.selectbox[0].set_value(second).run()
            self.assertFalse(app.exception)
            self.assertEqual(self.selection(app).options, ["Neither", "PHX", "CLE"])  # CLE still valid
            self.assertEqual(self.selection(app).value, "Neither")  # but the game changed

    def test_only_the_selected_team_losing_eligibility_clears_the_selection(self):
        seen = TIPOFF - timedelta(minutes=10)
        closed = live_slate(seen=seen, close_ind=True)  # built before patching the loader
        slates = {"current": live_slate(seen=seen)}
        with (patch.object(live, "load_live_slate", lambda **_: slates["current"]),
              patch.object(live, "utc_now", lambda: seen + timedelta(seconds=10))):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
            app.sidebar.radio[0].set_value("Live today").run()
            self.selection(app).set_value("IND").run()
            slates["current"] = closed  # IND ask withdrawn; CLE still eligible
            next(b for b in app.button if b.label == "Refresh live data").click().run()
            app.run()  # AppTest does not follow st.rerun(); render the refreshed slate
            self.assertFalse(app.exception)
            self.assertEqual(self.selection(app).options, ["Neither", "CLE"])
            self.assertEqual(self.selection(app).value, "Neither")
            self.assertEqual(self.contracts(app), ["181"])

    def test_extreme_accepted_quotes_render_without_breaking_the_page(self):
        seen = TIPOFF - timedelta(minutes=10)
        slate = live_slate(seen=seen, market_changes={
            0: {"yes_ask_dollars": "1E-52", "yes_ask_size_fp": "40"},  # IND: 1E-50¢, 40 contracts
            1: {"yes_ask_size_fp": "1E50"},                             # CLE: 55¢, enormous size
        })
        self.assertEqual(slate.matchups[0].quotes["CLE"].ask_size, Decimal("1E50"))
        app = self.open_live(slate, seen + timedelta(seconds=10))
        self.assertEqual(self.contracts(app), ["40", "181"])
        self.assertIn("Compare forecasts with Kalshi", [h.value for h in app.header])
        self.assertTrue([t for t in app.table if "Elo gross edge" in t.value.columns])

    def test_out_of_range_inputs_withhold_only_that_card(self):
        default_int_digit_limit(self)
        app = AppTest.from_file(str(APP), default_timeout=20).run()
        app.text_input(key="paper_budget").set_value("9" * 4301 + ".00").run()
        self.assertFalse(app.exception)
        self.assertEqual(self.contracts(app), [])
        self.assertEqual(sum("outside the range the preview can illustrate" in c.value for c in app.caption), 2)
        self.assertTrue([t for t in app.table if "Elo gross edge" in t.value.columns])  # comparison still renders

        seen = TIPOFF - timedelta(minutes=10)
        slate = live_slate(seen=seen, market_changes={0: {"yes_ask_dollars": "1E-4302", "yes_ask_size_fp": "40"}})
        st.cache_resource.clear()
        app = self.open_live(slate, seen + timedelta(seconds=10))
        self.assertEqual(self.contracts(app), ["181"])  # IND withheld, CLE unaffected
        self.assertTrue(any("outside the range the preview can illustrate" in c.value for c in app.caption))
        self.assertTrue([t for t in app.table if "Elo gross edge" in t.value.columns])


if __name__ == "__main__":
    unittest.main()
