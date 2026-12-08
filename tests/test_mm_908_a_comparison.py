"""MM-908-A: compare Elo and experimental forecasts with each team's own Kalshi YES ask.

Unit tests use hand-built records. Dashboard tests use the saved Dec 1 replay and
time-controlled live reads. The frozen artifact in the dashboard tests is the
SYNTHETIC one from the MM-908 tests, so its probabilities say nothing about real
model quality; the real-freeze values are checked separately and only when the
private artifact is configured.
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from marketmind_dashboard import experimental, kalshi, live, market_comparison as mc, nba, replay
from marketmind_dashboard.models import DataError, Forecast, Game, Quote, Source, Team
from tests import test_mm_908_experimental as mm908_tests
from tests.test_mm_908_experimental import synthetic_frozen
from tests.test_nba_006_elo import CUTOFF
from tests.test_nba_003_dashboard import TIPOFF
from tests.test_nba_003_live import KALSHI_SEEN, NBA_SEEN, fetch_with, kalshi_payload, scoreboard_payload


APP = Path(__file__).resolve().parents[1] / "app.py"
URL = "https://example.com/source"
AWAY = Team("IND", "Indiana", "Pacers")
HOME = Team("CLE", "Cleveland", "Cavaliers")
SEEN = TIPOFF - timedelta(hours=1)
GAME = Game("G1", TIPOFF.date(), TIPOFF, 1, "7:00 pm ET", HOME, AWAY, source=Source(URL, SEEN))


def quote(code: str, ask: str | None, *, seen=SEEN, size=None, status="active") -> Quote:
    return Quote(f"KXNBAGAME-X-{code}", code, code, None if ask is None else Decimal(ask), seen,
                 status=status, ask_size=None if size is None else Decimal(size))


def forecast(home: str, *, cutoff=SEEN, version="nba-elo-v1", game_id="G1") -> Forecast:
    return Forecast(game_id, cutoff, Decimal(home), Decimal(1) - Decimal(home), version)


def run(quotes=None, elo=None, stat=None, *, when=SEEN, **kwargs) -> mc.Comparison:
    quotes = {"IND": quote("IND", "47"), "CLE": quote("CLE", "55")} if quotes is None else quotes
    elo = forecast("0.65") if elo is None else elo
    stat = forecast("0.6", version="nba-logistic-full-v1") if stat is None else stat
    return mc.compare(GAME, quotes, elo or None, stat or None, comparison_time=when, historical=False, **kwargs)


class ArithmeticTest(unittest.TestCase):
    def test_spec_example_65_percent_against_55_cents(self):
        self.assertEqual(mc.gross_edge_pp(Decimal("0.65"), Decimal("55")), Decimal("10"))
        self.assertEqual(mc.expected_gross_pnl(Decimal("0.65"), Decimal("55")), Decimal("0.10"))
        self.assertEqual(mc.format_pp(Decimal("10.00")), "+10.0 pp")
        self.assertEqual(mc.format_dollars(Decimal("0.10")), "+$0.10")

    def test_gap_is_statistical_minus_elo_and_signs_follow_units(self):
        self.assertEqual(mc.model_gap_pp(Decimal("0.40287747"), Decimal("0.35621484")), Decimal("4.66626300"))
        self.assertEqual(mc.gross_edge_pp(Decimal("0.4"), Decimal("47")), Decimal("-7.0"))
        self.assertEqual(mc.format_pp(Decimal("-7.0")), "−7.0 pp")
        self.assertEqual(mc.format_pp(Decimal(0)), "0.0 pp")
        self.assertEqual(mc.format_dollars(Decimal("-0.07")), "−$0.07")

    def test_fractional_cents_and_tiny_nonzero_values_stay_visible(self):
        edge = mc.gross_edge_pp(Decimal("0.55"), Decimal("54.97"))
        self.assertEqual(edge, Decimal("0.03"))
        self.assertEqual(mc.format_pp(edge), "+<0.1 pp")
        self.assertEqual(mc.format_pp(-edge), "−<0.1 pp")
        self.assertEqual(mc.format_dollars(Decimal("0.0003")), "+<$0.01")
        self.assertEqual(mc.format_cents(Decimal("54.97")), "54.97¢")

    def test_complementary_teams_have_opposite_gaps(self):
        result = run(elo=forecast("0.64378516"), stat=forecast("0.59712253", version="nba-logistic-full-v1"))
        away, home = result.rows
        self.assertEqual(away.gap_pp, -home.gap_pp)
        self.assertEqual(away.gap_pp, Decimal("4.66626300"))
        self.assertEqual(away.elo.edge_pp, Decimal("-11.37851600"))
        self.assertEqual(away.experimental.edge_pp, Decimal("-6.71225300"))
        self.assertEqual(home.elo.edge_pp, Decimal("9.37851600"))
        self.assertEqual(home.experimental.edge_pp, Decimal("4.71225300"))

    def test_results_are_deterministic(self):
        self.assertEqual(run(), run())


class MappingAndVerdictTest(unittest.TestCase):
    def test_each_team_uses_its_own_ask(self):
        result = run(quotes={"IND": quote("IND", "40"), "CLE": quote("CLE", "70")})
        away, home = result.rows
        self.assertEqual((away.team.code, away.quote.ask_cents), ("IND", Decimal("40")))
        self.assertEqual((home.team.code, home.quote.ask_cents), ("CLE", Decimal("70")))
        self.assertEqual(away.elo.edge_pp, Decimal("-5.00"))  # 35 − 40, not 100 − 70 − ...
        self.assertEqual(home.elo.edge_pp, Decimal("-5.00"))

    def test_two_nonpositive_edges_show_no_edge_per_model_and_shared(self):
        result = run(quotes={"IND": quote("IND", "35"), "CLE": quote("CLE", "66")},
                     stat=forecast("0.65", version="nba-logistic-full-v1"))
        self.assertEqual(result.rows[0].elo.edge_pp, Decimal(0))  # zero counts as nonpositive
        self.assertEqual(result.verdicts[mc.ELO], "No positive estimated gross edge.")
        self.assertEqual(result.verdicts[mc.EXPERIMENTAL], "No positive estimated gross edge.")
        self.assertEqual(result.shared_verdict, "No positive estimated gross edge for either model.")

    def test_positive_edge_is_named_without_a_shared_message(self):
        result = run()
        self.assertEqual(result.verdicts[mc.ELO], "Positive estimated gross edge on CLE YES.")
        self.assertIsNone(result.shared_verdict)

    def test_one_side_is_incomplete_and_describes_only_the_evaluated_contract(self):
        result = run(quotes={"CLE": quote("CLE", "70")})
        away, home = result.rows
        self.assertIsNone(away.quote)
        self.assertIsNone(away.elo.edge_pp)
        self.assertEqual(away.elo.probability, Decimal("0.35"))  # raw forecast still visible
        verdict = result.verdicts[mc.ELO]
        self.assertTrue(verdict.startswith("Comparison incomplete"))
        self.assertIn("CLE YES has a nonpositive estimated gross edge", verdict)
        self.assertIn("IND not compared", verdict)
        self.assertIsNone(result.shared_verdict)

    def test_no_side_and_market_reason(self):
        result = run(quotes={}, market_issue="No Kalshi event")
        self.assertEqual(result.verdicts[mc.ELO], "Comparison incomplete: no contract could be compared.")
        self.assertEqual(result.rows[0].quote_issue, "No Kalshi event")

    def test_unavailable_experiment_keeps_qualifying_elo_edges(self):
        result = run(stat=False, experimental_issue="The MM-902 model artifact is not loaded.")
        self.assertEqual(result.rows[1].elo.edge_pp, Decimal("10.00"))
        self.assertIsNone(result.rows[1].experimental.edge_pp)
        self.assertIsNone(result.rows[1].gap_pp)
        self.assertEqual(result.verdicts[mc.EXPERIMENTAL],
                         "Not compared: The MM-902 model artifact is not loaded.")
        self.assertIsNone(result.shared_verdict)

    def test_unavailable_elo_suppresses_everything_model_derived(self):
        result = run(elo=False, stat=False, elo_issue="insufficient history")
        self.assertFalse(result.has_edges)
        self.assertIn("insufficient history", result.verdicts[mc.ELO])

    def test_inactive_or_missing_ask_suppresses_price_cells(self):
        result = run(quotes={"IND": quote("IND", None), "CLE": quote("CLE", "55", status="closed")})
        self.assertFalse(result.has_edges)
        self.assertEqual(result.rows[0].quote_issue, "no active YES ask")
        self.assertEqual(result.rows[1].quote_issue, "no active YES ask")

    def test_mismatched_game_forecast_is_rejected(self):
        result = run(elo=forecast("0.65", game_id="OTHER"))
        self.assertEqual(result.verdicts[mc.ELO], "Not compared: forecast is for a different game.")


class LiquidityTest(unittest.TestCase):
    def test_unknown_size_is_unverified_and_pnl_is_conditional(self):
        row = run().rows[1]
        self.assertEqual(row.liquidity, mc.LIQUIDITY_UNVERIFIED)
        self.assertEqual(row.elo.pnl_dollars, Decimal("0.10"))

    def test_known_size_is_shown(self):
        row = run(quotes={"IND": quote("IND", "47"), "CLE": quote("CLE", "55", size="250.00")}).rows[1]
        self.assertEqual(row.liquidity, "250 contracts at the ask")
        self.assertEqual(row.elo.pnl_dollars, Decimal("0.10"))

    def test_size_below_one_contract_withholds_pnl_but_keeps_the_edge(self):
        row = run(quotes={"IND": quote("IND", "47"), "CLE": quote("CLE", "55", size="0.5")}).rows[1]
        self.assertEqual(row.elo.edge_pp, Decimal("10.00"))
        self.assertIsNone(row.elo.pnl_dollars)
        self.assertIn("below one", row.liquidity)

    def test_quote_rejects_nonpositive_size_and_older_records_default_to_none(self):
        with self.assertRaises(DataError):
            quote("CLE", "55", size="0")
        self.assertIsNone(Quote("T-CLE", "CLE", "Cleveland", Decimal("55"), SEEN).ask_size)

    def test_kalshi_parser_keeps_reported_size_and_omits_missing_size(self):
        payload = kalshi_payload()
        payload["markets"][1]["yes_ask_size_fp"] = "12.00"
        event = kalshi.parse_event(payload, source_url=URL, observed_at=SEEN)
        sizes = {q.team_code: q.ask_size for q in event.quotes.values()}
        self.assertEqual(sizes, {"IND": None, "CLE": Decimal("12.00")})
        payload["markets"][1]["yes_ask_size_fp"] = "0.00"  # known nonpositive size: existing validation
        event = kalshi.parse_event(payload, source_url=URL, observed_at=SEEN)
        cle = [q for q in event.quotes.values() if q.team_code == "CLE"][0]
        self.assertIsNone(cle.ask_cents)
        self.assertIsNone(cle.ask_size)


class TimingTest(unittest.TestCase):
    def test_quote_exactly_120_seconds_old_qualifies(self):
        when = SEEN + mc.WINDOW
        result = run(elo=forecast("0.65", cutoff=when), stat=forecast("0.6", cutoff=when, version="v"),
                     when=when)
        self.assertTrue(all(row.elo.edge_pp is not None for row in result.rows))
        self.assertEqual(result.rows[0].quote_age, timedelta(seconds=120))

    def test_quote_older_than_120_seconds_is_stale(self):
        when = SEEN + mc.WINDOW + timedelta(microseconds=1)
        result = run(elo=forecast("0.65", cutoff=when), stat=forecast("0.6", cutoff=when, version="v"),
                     when=when)
        self.assertFalse(result.has_edges)
        self.assertEqual(result.rows[0].quote_issue, "quote is more than 120 seconds old")
        self.assertEqual(result.rows[0].quote.ask_cents, Decimal("47"))  # raw ask stays visible

    def test_cutoff_exactly_120_seconds_from_quote_qualifies_and_121_does_not(self):
        cutoff = SEEN - mc.WINDOW
        ok = run(elo=forecast("0.65", cutoff=cutoff), stat=forecast("0.6", cutoff=cutoff, version="v"))
        self.assertTrue(ok.has_edges)
        cutoff -= timedelta(seconds=1)
        late = run(elo=forecast("0.65", cutoff=cutoff), stat=forecast("0.6", cutoff=cutoff, version="v"))
        self.assertFalse(late.has_edges)
        self.assertIn("120 seconds apart", late.rows[0].elo.issue)

    def test_future_quote_is_excluded(self):
        result = run(quotes={"IND": quote("IND", "47", seen=SEEN + timedelta(seconds=1)),
                             "CLE": quote("CLE", "55")})
        self.assertEqual(result.rows[0].quote_issue, "quote observed after the comparison time")
        self.assertIsNotNone(result.rows[1].elo.edge_pp)

    def test_forecast_after_comparison_time_invalidates_that_model(self):
        late = SEEN + timedelta(seconds=1)
        result = run(stat=forecast("0.6", cutoff=late, version="v"))
        self.assertIn("after the comparison time", result.verdicts[mc.EXPERIMENTAL])
        self.assertIsNone(result.rows[0].gap_pp)
        self.assertIsNotNone(result.rows[0].elo.edge_pp)

    def test_misaligned_cutoffs_suppress_only_the_gap(self):
        result = run(stat=forecast("0.6", cutoff=SEEN - timedelta(seconds=5), version="v"))
        self.assertIsNone(result.rows[0].gap_pp)
        self.assertEqual(result.rows[0].gap_issue, "the two forecasts do not share a cutoff")
        self.assertTrue(all(row.experimental.edge_pp is not None for row in result.rows))

    def test_comparison_at_or_after_tipoff_suppresses_everything(self):
        result = run(when=TIPOFF)
        self.assertFalse(result.has_edges)
        self.assertIn("at or after tipoff", result.issue)
        self.assertIsNone(result.rows[0].gap_pp)

    def test_confirmed_start_suppresses_even_before_scheduled_tipoff(self):
        started = replace(GAME, status=2, status_text="Q1")
        result = mc.compare(started, {"IND": quote("IND", "47")}, forecast("0.65"), None,
                            comparison_time=SEEN, historical=False)
        self.assertFalse(result.has_edges)

    def test_unknown_comparison_time_keeps_raw_data_and_suppresses_derived_values(self):
        result = run(when=None)
        self.assertFalse(result.has_edges)
        self.assertEqual(result.rows[1].elo.probability, Decimal("0.65"))
        self.assertEqual(result.rows[1].quote.ask_cents, Decimal("55"))

    def test_replay_clock_uses_saved_pregame_observations_only(self):
        later = SEEN + timedelta(seconds=30)
        quotes = [quote("IND", "47", seen=later), quote("CLE", "55", seen=TIPOFF)]  # post-tipoff ignored
        when = mc.replay_comparison_time(GAME, quotes, (forecast("0.65"), None))
        self.assertEqual(when, later)
        self.assertEqual(mc.replay_comparison_time(GAME, [], [], decision_time=SEEN), SEEN)
        bad = forecast("0.65", cutoff=TIPOFF)  # ineligible cutoff is not a clock input
        self.assertEqual(mc.replay_comparison_time(GAME, [], [bad]), SEEN)


def live_fetch(*, nba_seen=NBA_SEEN, quote_seen=KALSHI_SEEN, ask="0.5500", status=1):
    payload = scoreboard_payload()
    payload["scoreboard"]["games"][0]["gameStatus"] = status
    fetch = fetch_with(payload)
    fetch.responses[nba.SCOREBOARD_URL] = (payload, nba_seen)
    market = kalshi_payload()
    market["markets"][1]["yes_ask_dollars"] = ask
    fetch.responses[kalshi.event_url("KXNBAGAME-26DEC01INDCLE")] = (market, quote_seen)
    return fetch


def live_slate(*, nba_seen=NBA_SEEN, quote_seen=KALSHI_SEEN, ask="0.5500", status=1):
    fetch = live_fetch(nba_seen=nba_seen, quote_seen=quote_seen, ask=ask, status=status)

    def forecaster(game):
        return Forecast(game.game_id, nba_seen, Decimal("0.65"), Decimal("0.35"), "nba-elo-v1")

    return live.load_live_slate(fetch=fetch, forecaster=forecaster)


class DashboardComparisonTest(unittest.TestCase):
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

    def comparison(self, app):
        return [t.value for t in app.table if "Elo gross edge" in t.value.columns][0]

    def test_replay_is_historical_and_maps_each_ask_to_its_team(self):
        app = AppTest.from_file(str(APP), default_timeout=20).run()
        self.assertFalse(app.exception)
        headers = [h.value for h in app.header]
        # MM-AI-004 adds the insight and recap sections after the comparison.
        self.assertEqual(headers[-3:], ["Compare forecasts with Kalshi", "Game insight", "Final recap"])
        table = self.comparison(app)
        self.assertEqual(list(table["Team"]), ["IND", "CLE"])
        self.assertEqual(list(table["YES ask"]), ["47¢", "55¢"])
        self.assertEqual(list(table["Exp. gross edge"]), ["—", "—"])  # no artifact configured
        captions = " ".join(c.value for c in app.caption)
        self.assertIn("Historical comparison time · Dec 01, 2026 at 05:54 PM EST", captions)
        self.assertIn("Before fees and slippage", captions)
        self.assertIn("not a recommendation", captions)
        self.assertIn("missed the MM-902 holdout calibration gate", captions)
        markdown = " ".join(m.value for m in app.markdown)
        self.assertIn("**Experimental** · Not compared", markdown)

    def test_replay_with_synthetic_freeze_shows_both_models(self):
        with TemporaryDirectory() as directory:
            path, freeze_id = synthetic_frozen(Path(directory))
            with (patch.object(experimental, "REVIEWED_FREEZE_ID", freeze_id),
                  patch.dict(os.environ, {experimental.ARTIFACT_ENV: str(path)})):
                app = AppTest.from_file(str(APP), default_timeout=20).run()
        self.assertFalse(app.exception)
        table = self.comparison(app)
        self.assertNotIn("—", list(table["Exp. gross edge"]))
        self.assertNotIn("—", list(table["Exp. − Elo"]))

    def test_replay_without_history_keeps_asks_and_explains(self):
        with patch.object(replay, "DEFAULT_HISTORY", Path("/nonexistent/history.json")):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
        self.assertFalse(app.exception)
        table = self.comparison(app)
        self.assertEqual(list(table["YES ask"]), ["47¢", "55¢"])
        self.assertEqual(list(table["Elo gross edge"]), ["—", "—"])
        self.assertIn("**Elo** · Not compared", " ".join(m.value for m in app.markdown))

    def open_live(self, slate, clock):
        with (patch.object(live, "load_live_slate", lambda **_: slate),
              patch.object(live, "utc_now", lambda: clock)):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
            app.sidebar.radio[0].set_value("Live today").run()
        self.assertFalse(app.exception)
        return app

    def test_live_fresh_quote_is_compared_then_goes_stale(self):
        slate = live_slate()
        app = self.open_live(slate, KALSHI_SEEN + timedelta(seconds=60))
        table = self.comparison(app)
        self.assertEqual(list(table["Elo gross edge"]), ["−12.0 pp", "+10.0 pp"])
        self.assertIn("Compared at", " ".join(c.value for c in app.caption))

        st.cache_resource.clear()
        app = self.open_live(slate, KALSHI_SEEN + timedelta(seconds=121))
        table = self.comparison(app)
        self.assertEqual(list(table["Elo gross edge"]), ["—", "—"])
        self.assertEqual(list(table["YES ask"]), ["47¢", "55¢"])

    def test_live_comparison_withdraws_at_tipoff_and_confirmed_start(self):
        app = self.open_live(live_slate(), TIPOFF)
        self.assertFalse([t for t in app.table if "Elo gross edge" in t.value.columns])
        self.assertTrue(any("Withdrawn" in i.value for i in app.info))

        st.cache_resource.clear()
        started = live_slate(status=2)
        app = self.open_live(started, KALSHI_SEEN + timedelta(seconds=30))
        self.assertFalse([t for t in app.table if "Elo gross edge" in t.value.columns])
        self.assertTrue(any("Withdrawn" in i.value for i in app.info))

    def test_market_changes_leave_both_forecasts_unchanged(self):
        history = nba.Schedule("2026-27", tuple(mm908_tests.InputTest().history()), Source(nba.SCHEDULE_URL, CUTOFF))
        with TemporaryDirectory() as directory:
            path, freeze_id = synthetic_frozen(Path(directory))
            frozen = experimental.load_frozen(path, expected_freeze_id=freeze_id)
        slates = [live.load_live_slate(fetch=live_fetch(ask=ask), schedule_loader=lambda: history,
                                       experimental_model=frozen) for ask in ("0.4000", "0.7000")]
        game_id = slates[0].matchups[0].game.game_id
        elo_forecasts = [s.matchups[0].forecast for s in slates]
        stat_forecasts = [s.experimental[game_id].forecast for s in slates]
        self.assertIsNotNone(elo_forecasts[0])
        self.assertEqual(elo_forecasts[0], elo_forecasts[1])  # probabilities and cutoff
        self.assertEqual(stat_forecasts[0], stat_forecasts[1])
        comparisons = [
            mc.compare(s.matchups[0].game, s.matchups[0].quotes, elo, stat,
                       comparison_time=elo.cutoff, historical=False)
            for s, elo, stat in zip(slates, elo_forecasts, stat_forecasts)
        ]
        for model in mc.MODELS:
            edges = [c.rows[1].cell(model).edge_pp for c in comparisons]
            self.assertEqual(edges[0] - edges[1], Decimal(30))  # only the CLE ask moved, by 30¢

    def test_live_render_uses_one_clock_read_across_the_tipoff_boundary(self):
        seen = TIPOFF - timedelta(seconds=30)
        slate = live_slate(nba_seen=seen, quote_seen=seen)
        reads = iter([TIPOFF - timedelta(microseconds=1)] + [TIPOFF] * 20)
        with (patch.object(live, "load_live_slate", lambda **_: slate),
              patch.object(live, "utc_now", lambda: TIPOFF - timedelta(seconds=40))):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
            with patch.object(live, "utc_now", lambda: next(reads)):
                app.sidebar.radio[0].set_value("Live today").run()
        self.assertFalse(app.exception)
        table = self.comparison(app)  # the render's single read was pregame: edges, no tipoff warning
        self.assertEqual(list(table["Elo gross edge"]), ["−12.0 pp", "+10.0 pp"])
        self.assertFalse(any("at or after tipoff" in w.value for w in app.warning))


class ReplayDecisionTimeTest(unittest.TestCase):
    def setUp(self):
        st.cache_resource.clear()
        self.addCleanup(st.cache_resource.clear)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def open_with(self, value):
        snapshot = json.loads(replay.DEFAULT_SNAPSHOT.read_text(encoding="utf-8"))
        snapshot[replay.DECISION_TIME_KEY] = value
        path = self.directory / "snapshot.json"
        path.write_text(json.dumps(snapshot), encoding="utf-8")
        with (patch.object(replay, "DEFAULT_SNAPSHOT", path),
              patch.object(experimental, "BUNDLED_ARTIFACT", experimental.BUNDLED_ARTIFACT.with_name("absent-frozen.json")),
              patch.dict(os.environ, {}, clear=False)):
            os.environ.pop(experimental.ARTIFACT_ENV, None)
            app = AppTest.from_file(str(APP), default_timeout=20).run()
        self.assertFalse(app.exception)
        return app, [t.value for t in app.table if "Elo gross edge" in t.value.columns][0]

    def test_saved_decision_time_is_the_historical_clock(self):
        app, table = self.open_with("2026-12-01T22:56:00+00:00")
        self.assertIn("Historical comparison time · Dec 01, 2026 at 05:56 PM EST",
                      " ".join(c.value for c in app.caption))
        self.assertNotEqual(list(table["Elo gross edge"]), ["—", "—"])

    def test_saved_decision_time_at_tipoff_suppresses_the_comparison(self):
        app, table = self.open_with("2026-12-02T00:00:00+00:00")
        self.assertEqual(list(table["Elo gross edge"]), ["—", "—"])
        self.assertTrue(any("at or after tipoff" in w.value for w in app.warning))
        self.assertEqual(list(table["YES ask"]), ["47¢", "55¢"])

    def test_malformed_naive_or_out_of_range_decision_time_suppresses_with_a_reason(self):
        for value, reason in (("not a time", "not a valid timestamp"), ("2026-12-01T22:56:00", "no timezone"),
                              ("0001-01-01T00:00:00+00:00", "outside the supported range"),
                              ("9999-12-31T23:59:59-12:00", "outside the supported range")):
            st.cache_resource.clear()
            app, table = self.open_with(value)
            self.assertEqual(list(table["Elo gross edge"]), ["—", "—"])
            self.assertTrue(any(reason in w.value for w in app.warning))

    def test_absent_or_null_decision_time_uses_saved_observations(self):
        _, _, decision = replay.load_replay_bundle(replay.DEFAULT_SNAPSHOT)
        self.assertEqual(decision, (None, None))
        app, table = self.open_with(None)  # explicit null means no stored time
        self.assertIn("Historical comparison time · Dec 01, 2026 at 05:54 PM EST",
                      " ".join(c.value for c in app.caption))
        self.assertNotEqual(list(table["Elo gross edge"]), ["—", "—"])

    def test_snapshot_is_read_once_per_replay_render(self):
        real = Path.read_text
        reads = []

        def counting(path, *args, **kwargs):
            if path == replay.DEFAULT_SNAPSHOT:
                reads.append(path)
            return real(path, *args, **kwargs)

        with patch.object(Path, "read_text", counting):
            app = AppTest.from_file(str(APP), default_timeout=20).run()  # full dashboard render
        self.assertFalse(app.exception)
        self.assertEqual(len(reads), 1)


class ReviewedFreezeReplayTest(unittest.TestCase):
    """Acceptance 6 on the reviewed freeze bundled with the repository."""

    def test_dec1_values_match_the_task_record(self):
        frozen, issue = experimental.configured_model({})
        self.assertIsNone(issue)
        matchup, schedule = replay.load_replay_with_history(replay.DEFAULT_SNAPSHOT,
                                                           history_path=replay.DEFAULT_HISTORY)
        result, issue = experimental.for_game(frozen, matchup.game, schedule, matchup.forecast, backtest=True)
        self.assertIsNone(issue)
        when = mc.replay_comparison_time(matchup.game, matchup.quotes.values(),
                                         (matchup.forecast, result.forecast))
        comparison = mc.compare(matchup.game, matchup.quotes, matchup.forecast, result.forecast,
                                comparison_time=when, historical=True)
        ind, cle = comparison.rows
        self.assertEqual((ind.gap_pp, ind.elo.edge_pp, ind.experimental.edge_pp, ind.quote.ask_cents),
                         (Decimal("4.666263"), Decimal("-11.378516"), Decimal("-6.712253"), Decimal("47")))
        self.assertEqual((cle.gap_pp, cle.elo.edge_pp, cle.experimental.edge_pp, cle.quote.ask_cents),
                         (Decimal("-4.666263"), Decimal("9.378516"), Decimal("4.712253"), Decimal("55")))


if __name__ == "__main__":
    unittest.main()
