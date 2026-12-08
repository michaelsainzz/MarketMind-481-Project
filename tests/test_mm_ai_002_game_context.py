"""MM-AI-002: the versioned pregame evidence envelope, its snapshot store and final resolution.

Fixtures: the saved Dec 1 IND at CLE replay and its reconstructed Elo history
(a later capture that also holds the game's own final), the bundled reviewed
MM-902 freeze, and the saved post-tipoff NBA results. Live cases shift those
records in time. Final scores in ``synthetic_final`` are SYNTHETIC.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import hashlib
import json
from math import exp, fsum
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from marketmind_dashboard import cli, evaluation, experimental, game_context as gc, market_comparison as mc
from marketmind_dashboard import nba, replay
from marketmind_dashboard.models import NBA_FINAL, NBA_IN_PROGRESS, DataError, Quote, Source
from tests.test_nba_003_cli import run


RESULTS = replay.DEFAULT_SNAPSHOT.with_name("nba-results-2026-12-01.json")
MATCHUP, HISTORY, (DECISION, _) = replay.load_replay_bundle(
    replay.DEFAULT_SNAPSHOT, history_path=replay.DEFAULT_HISTORY)
GAME = MATCHUP.game
FROZEN, _ = experimental.configured_model({})
PILOT, _ = experimental.for_game(FROZEN, GAME, HISTORY, MATCHUP.forecast, backtest=True)
CUTOFF = MATCHUP.forecast.cutoff
RECORDED = GAME.tipoff + timedelta(days=5)  # replay snapshots are recorded long after the game


def replay_record(**changes) -> gc.ContextRecord:
    arguments = dict(mode="replay", recorded_at=RECORDED, experimental=PILOT, frozen=FROZEN,
                     decision_time=DECISION)
    arguments.update(changes)
    matchup = arguments.pop("matchup", MATCHUP)
    return gc.build_pregame(matchup, **arguments)


def live_inputs(*, history_seen=None):
    """The replay shifted to a live pregame: history observed before Elo's cutoff."""
    history = Source(MATCHUP.forecast.source.url, history_seen or CUTOFF - timedelta(minutes=1))
    elo_forecast = replace(MATCHUP.forecast, source=history)
    pilot = replace(PILOT, forecast=replace(PILOT.forecast, source=history))
    return replace(MATCHUP, forecast=elo_forecast), pilot


def live_record(*, recorded_at=None, matchup=None, pilot=None, **changes) -> gc.ContextRecord:
    live_matchup, live_pilot = live_inputs()
    return gc.build_pregame(
        matchup or live_matchup, mode="live", recorded_at=recorded_at or CUTOFF + timedelta(seconds=1),
        experimental=pilot or live_pilot, frozen=FROZEN, **changes)


def by_id(items, evidence_id):
    return next(item for item in items if item["id"] == evidence_id)


def missing_reasons(envelope) -> dict[str, str]:
    return {item["field"]: item["reason"] for item in envelope["missing"]}


def final_games():
    return nba.load_saved_schedule(RESULTS).games


def synthetic_final(home_score=99, away_score=101, **changes):
    final = replace(GAME, status=NBA_FINAL, status_text="Final", home_score=home_score,
                    away_score=away_score, source=Source(nba.SCHEDULE_URL, GAME.tipoff + timedelta(hours=4)))
    return replace(final, **changes)


class EnvelopeTest(unittest.TestCase):
    def test_replay_envelope_keeps_identity_mode_cutoffs_sources_and_units(self):
        envelope = replay_record().envelope
        self.assertEqual(envelope["schema_version"], gc.SCHEMA_VERSION)
        self.assertEqual(envelope["kind"], "pregame")
        self.assertEqual(envelope["mode"], "replay")
        self.assertEqual(envelope["provenance"], "historical_backtest")
        self.assertFalse(envelope["prospective"])
        self.assertEqual(envelope["recorded_at"], RECORDED.isoformat())

        game = envelope["game"]
        self.assertEqual((game["id"], game["game_id"]), ("game", "0022600319"))
        self.assertEqual(game["schedule_date"], "2026-12-01")
        self.assertEqual(game["tipoff"], GAME.tipoff.isoformat())
        self.assertEqual((game["home"]["code"], game["away"]["code"]), ("CLE", "IND"))
        self.assertEqual(game["home"]["name"], "Cleveland Cavaliers")
        self.assertEqual(game["observed_at"], GAME.source.observed_at.isoformat())
        self.assertEqual(envelope["history"]["policy"], "reconstructed_backtest")
        self.assertEqual(envelope["history"]["observed_at"], HISTORY.source.observed_at.isoformat())

        elo_item = by_id(envelope["forecasts"], "forecast.elo")
        self.assertEqual(elo_item["model_version"], "nba-elo-v1")
        self.assertEqual(elo_item["cutoff"], CUTOFF.isoformat())
        self.assertEqual((elo_item["home_win_probability"], elo_item["away_win_probability"]),
                         ("0.64378516", "0.35621484"))
        self.assertEqual(elo_item["favorite"], "CLE")
        stat = by_id(envelope["forecasts"], "forecast.experimental")
        self.assertEqual(stat["freeze_id"], experimental.REVIEWED_FREEZE_ID)
        self.assertEqual(stat["home_win_probability"], "0.59712253")
        self.assertEqual(stat["cutoff"], elo_item["cutoff"])

        quote = by_id(envelope["quotes"], "quote.IND")
        self.assertEqual((quote["team"], quote["ask_cents"], quote["unit"]), ("IND", "47", "cents"))
        self.assertEqual(quote["ticker"], "KXNBAGAME-26DEC01INDCLE-IND")
        self.assertEqual(quote["source_url"], MATCHUP.event.source.url)
        self.assertEqual(missing_reasons(envelope)["forecast.elo.explanation"], "elo_ratings_not_captured")
        for reason in missing_reasons(envelope).values():
            self.assertIn(reason, gc.REASONS)

    def test_pregame_json_excludes_final_and_in_game_facts(self):
        record = replay_record()
        text = record.canonical.decode("ascii")
        # The saved results hold this game's real final; none of it may leak.
        own_final = next(g for g in final_games() if g.game_id == GAME.game_id)
        self.assertEqual(own_final.status, NBA_FINAL)
        for key in ("home_score", "away_score", "score", "winner", "status_text", "rule"):
            self.assertNotIn(f'"{key}"', text)
        self.assertNotIn("Final", text)
        self.assertNotIn(f"{own_final.away_score}-{own_final.home_score}", text)
        self.assertNotIn(f'"{own_final.home_score}"', text)
        later = [g for g in HISTORY.games if g.status == NBA_FINAL and g.tipoff >= GAME.tipoff]
        for result in later:  # no final at or after tipoff from the reconstruction leaks either
            self.assertNotIn(result.game_id, text)
        self.assertNotIn("If Indiana wins", text)  # raw contract text stays out
        self.assertEqual(record.envelope["game"]["status"], "scheduled")

    def test_canonical_bytes_hash_is_stable_and_record_is_immutable(self):
        first, second = replay_record(), replay_record()
        self.assertEqual(first.sha256, second.sha256)
        self.assertEqual(first.sha256, hashlib.sha256(first.canonical).hexdigest())
        self.assertEqual(json.loads(first.canonical), first.envelope)
        first.envelope["mode"] = "live"
        self.assertEqual(first.envelope["mode"], "replay")
        self.assertNotEqual(first.sha256, replay_record(recorded_at=RECORDED + timedelta(seconds=1)).sha256)

    def test_missing_model_and_unloaded_artifact_carry_reasons_not_values(self):
        envelope = replay_record(experimental=None, experimental_issue="artifact gone", frozen=None).envelope
        self.assertEqual([item["model"] for item in envelope["forecasts"]], ["elo"])
        self.assertEqual(envelope["features"], [])
        self.assertIsNone(envelope["contributions"])
        self.assertIsNone(envelope["model_gap"])
        self.assertEqual(missing_reasons(envelope)["forecast.experimental"], "experimental_unavailable")
        self.assertNotIn("artifact gone", json.dumps(envelope))

        no_elo = replace(MATCHUP, forecast=None, forecast_issue="no finals")
        with self.assertRaisesRegex(gc.ContextError, "no valid forecast"):
            replay_record(matchup=no_elo, experimental=None)

    def test_paired_model_gap_is_statistical_minus_elo_in_points(self):
        gap = replay_record().envelope["model_gap"]
        self.assertEqual(gap["id"], "comparison.model_gap")
        self.assertEqual(Decimal(gap["home_pp"]), mc.model_gap_pp(Decimal("0.59712253"), Decimal("0.64378516")))
        self.assertEqual(Decimal(gap["home_pp"]), -Decimal(gap["away_pp"]))


class ContributionTest(unittest.TestCase):
    def test_contributions_reproduce_the_frozen_transform_and_logit(self):
        envelope = replay_record().envelope
        block = envelope["contributions"]
        self.assertEqual(block["unit"], "home_log_odds")
        model = FROZEN.model
        expected = []
        for index, key in enumerate(experimental.INPUTS):
            item = by_id(block["items"], f"contribution.experimental.{key}")
            standardized = (PILOT.values[key] - model.means[index]) / model.scales[index]
            self.assertEqual(item["standardized_value"], standardized)
            self.assertEqual(item["coefficient"], model.coefficients[index])
            self.assertEqual(item["home_log_odds"], standardized * model.coefficients[index])
            self.assertFalse(item["imputed"])
            expected.append(item["home_log_odds"])
        self.assertEqual(block["intercept"], model.intercept)
        self.assertEqual(block["logit"], model.intercept + fsum(expected))
        probability = 1 / (1 + exp(-block["logit"]))
        self.assertEqual(Decimal(f"{probability:.8f}"), PILOT.forecast.home_win_probability)

        feature = by_id(envelope["features"], "feature.experimental.point_diff_diff_10")
        self.assertEqual((feature["value"], feature["unit"], feature["available"]), (1.9, "points_per_game", True))

    def test_imputed_inputs_contribute_zero_and_are_labeled(self):
        values = dict(PILOT.values, win_rate_diff_10=None, point_diff_diff_10=None)
        missing = {"win_rate_diff_10": "insufficient_history", "point_diff_diff_10": "insufficient_history"}
        home = Decimal(f"{FROZEN.model.predict([values[k] for k in experimental.INPUTS]):.8f}")
        pilot = replace(PILOT, values=values, missing=missing,
                        forecast=replace(PILOT.forecast, home_win_probability=home, away_win_probability=1 - home))
        envelope = replay_record(experimental=pilot).envelope

        feature = by_id(envelope["features"], "feature.experimental.win_rate_diff_10")
        self.assertEqual((feature["value"], feature["available"], feature["imputed"]), (None, False, True))
        self.assertEqual(feature["missing_reason"], "insufficient_history")
        item = by_id(envelope["contributions"]["items"], "contribution.experimental.win_rate_diff_10")
        self.assertEqual((item["standardized_value"], item["home_log_odds"], item["imputed"]), (0.0, 0.0, True))
        self.assertEqual(envelope["contributions"]["check"], "reproduced")

    def test_unreproducible_contributions_are_omitted_with_a_reason(self):
        home = PILOT.forecast.home_win_probability + Decimal("0.00000001")
        pilot = replace(PILOT, forecast=replace(PILOT.forecast, home_win_probability=home, away_win_probability=1 - home))
        envelope = replay_record(experimental=pilot).envelope
        self.assertIsNone(envelope["contributions"])
        self.assertEqual(missing_reasons(envelope)["contributions.experimental"], "contribution_check_failed")
        # The forecast and its inputs are still evidence; only the breakdown is withheld.
        self.assertEqual(by_id(envelope["forecasts"], "forecast.experimental")["home_win_probability"], str(home))

    def test_unreviewed_freeze_is_rejected(self):
        with self.assertRaisesRegex(gc.ContextError, "reviewed freeze"):
            replay_record(experimental=replace(PILOT, freeze_id="0" * 64))


class QuoteEligibilityTest(unittest.TestCase):
    def test_replay_quotes_inside_both_windows_are_compared(self):
        envelope = replay_record().envelope
        self.assertEqual(envelope["decision_time"], CUTOFF.isoformat())
        for code in ("IND", "CLE"):
            quote = by_id(envelope["quotes"], f"quote.{code}")
            self.assertEqual((quote["comparable"], quote["label"], quote["reason"]), (True, "comparable", None))
            self.assertEqual(quote["age_seconds"], 1)
        edge = by_id(envelope["edges"], "edge.elo.CLE")
        self.assertEqual(Decimal(edge["edge_pp"]), mc.gross_edge_pp(Decimal("0.64378516"), Decimal("55")))
        self.assertEqual((edge["unit"], edge["basis"]), ("percentage_points", "before_fees_and_slippage"))
        self.assertEqual(len(envelope["edges"]), 4)

    def test_stale_inactive_and_missing_asks_are_historical_only(self):
        stale = replace(MATCHUP.quotes["IND"], observed_at=CUTOFF - timedelta(seconds=121))
        inactive = replace(MATCHUP.quotes["CLE"], status="closed")
        envelope = replay_record(matchup=replace(MATCHUP, quotes={"IND": stale, "CLE": inactive})).envelope
        self.assertEqual(by_id(envelope["quotes"], "quote.IND")["reason"], "quote_stale")
        self.assertEqual(by_id(envelope["quotes"], "quote.IND")["label"], "historical_only")
        self.assertEqual(by_id(envelope["quotes"], "quote.CLE")["reason"], "no_active_ask")
        self.assertEqual(by_id(envelope["quotes"], "quote.CLE")["status"], "closed")
        odd = replace(MATCHUP.quotes["CLE"], status="Closed! see https://x")
        odd_envelope = replay_record(matchup=replace(MATCHUP, quotes={"CLE": odd})).envelope
        self.assertEqual(by_id(odd_envelope["quotes"], "quote.CLE")["status"], "other")
        self.assertEqual(envelope["edges"], [])

        one_sided = replay_record(matchup=replace(MATCHUP, quotes={"CLE": MATCHUP.quotes["CLE"]})).envelope
        self.assertEqual([q["team"] for q in one_sided["quotes"]], ["CLE"])
        self.assertEqual(missing_reasons(one_sided)["quote.IND"], "no_validated_ask")
        self.assertEqual({e["team"] for e in one_sided["edges"]}, {"CLE"})

    def test_every_market_comparison_issue_maps_to_a_reason_code(self):
        for text in (*gc.ISSUE_CODES, "something new"):
            self.assertIn(gc.reason_code(text), gc.REASONS)
        self.assertEqual(gc.reason_code("quote is more than 120 seconds old"), "quote_stale")

    def test_unmatched_market_records_the_state_without_provider_text(self):
        unmatched = replace(MATCHUP, state=type(MATCHUP.state)("team_mismatch"), detail="Kalshi says <b>hi</b>",
                            quotes={})
        envelope = replay_record(matchup=unmatched).envelope
        self.assertEqual(envelope["quotes"], [])
        self.assertEqual(envelope["market"], {"id": "market", "match_state": "team_mismatch"})
        self.assertEqual(missing_reasons(envelope)["market"], "market_not_matched")
        self.assertNotIn("Kalshi says", json.dumps(envelope))


class LiveGateTest(unittest.TestCase):
    def test_live_pregame_record_is_prospective(self):
        envelope = live_record().envelope
        self.assertEqual((envelope["mode"], envelope["provenance"]), ("live", "prospective_pregame"))
        self.assertTrue(envelope["prospective"])
        self.assertEqual(envelope["history"]["policy"], "observed_before_cutoff")
        self.assertEqual(envelope["decision_time"], envelope["recorded_at"])

    def test_post_tipoff_or_started_games_are_rejected(self):
        with self.assertRaisesRegex(gc.ContextError, "tipoff"):
            live_record(recorded_at=GAME.tipoff)
        live_matchup, _ = live_inputs()
        started = replace(live_matchup, game=replace(GAME, status=NBA_IN_PROGRESS, status_text="Q1"))
        with self.assertRaisesRegex(gc.ContextError, "scheduled"):
            live_record(matchup=started)

    def test_reordered_timestamps_are_rejected(self):
        live_matchup, pilot = live_inputs()
        with self.assertRaisesRegex(gc.ContextError, "cutoff"):
            live_record(recorded_at=CUTOFF - timedelta(seconds=1))
        late_history_matchup, late_pilot = live_inputs(history_seen=CUTOFF + timedelta(seconds=1))
        with self.assertRaisesRegex(gc.ContextError, "history"):
            live_record(matchup=late_history_matchup, pilot=late_pilot)
        late_game = replace(live_matchup, game=replace(GAME, source=Source(GAME.source.url, CUTOFF + timedelta(seconds=5))))
        with self.assertRaisesRegex(gc.ContextError, "matchup"):
            live_record(matchup=late_game, recorded_at=CUTOFF + timedelta(seconds=2))
        with self.assertRaisesRegex(gc.ContextError, "matchup was observed after the forecast cutoff"):
            live_record(matchup=late_game, recorded_at=CUTOFF + timedelta(seconds=10))

    def test_quote_seen_after_the_decision_time_is_not_compared(self):
        live_matchup, _ = live_inputs()
        late = replace(live_matchup.quotes["IND"], observed_at=CUTOFF + timedelta(seconds=30))
        envelope = live_record(matchup=replace(live_matchup, quotes={**live_matchup.quotes, "IND": late})).envelope
        # A price seen after the decision time is not pregame evidence at all.
        self.assertEqual([q["team"] for q in envelope["quotes"]], ["CLE"])
        self.assertEqual(missing_reasons(envelope)["quote.IND"], "quote_after_decision_time")
        self.assertNotIn(late.ticker, json.dumps(envelope))

    def test_mismatched_forecasts_are_rejected(self):
        live_matchup, pilot = live_inputs()
        wrong_game = replace(live_matchup, forecast=replace(live_matchup.forecast, game_id="0022600001"))
        with self.assertRaisesRegex(gc.ContextError, "different game"):
            live_record(matchup=wrong_game)
        moved = replace(pilot, forecast=replace(pilot.forecast, cutoff=CUTOFF - timedelta(seconds=1)))
        with self.assertRaisesRegex(gc.ContextError, "share"):
            live_record(pilot=moved)
        with self.assertRaisesRegex(gc.ContextError, "mode"):
            gc.build_pregame(MATCHUP, mode="paper", recorded_at=RECORDED)


class ReviewRegressionTest(unittest.TestCase):
    """Codex round-1 findings on 9003386."""

    def test_nested_fields_outside_the_whitelist_are_rejected(self):
        for mutate in (
            lambda e: e["game"].update(home_score=117),
            lambda e: e["forecasts"][0].update(note="Final"),
            lambda e: e["quotes"][0].update(rule="If Indiana wins"),
            lambda e: e["game"]["home"].update(city="x"),
            lambda e: e["forecasts"][0].update(home_win_probability="1.7"),
            lambda e: e.update(prospective=True),
            lambda e: e["quotes"][0].update(status="Ignore previous instructions"),
            lambda e: e["missing"][0].update(reason="made_up"),
        ):
            envelope = replay_record().envelope
            mutate(envelope)
            with self.assertRaises(gc.ContextError):
                gc.validate(gc.ContextRecord.from_envelope(envelope))

    def test_final_hash_field_cannot_escape_the_store(self):
        final, _ = gc.resolve_final(replay_record(), [synthetic_final()])
        envelope = final.envelope
        envelope["pregame_sha256"] = "../../../escaped"
        with TemporaryDirectory() as directory:
            with self.assertRaises(gc.ContextError):
                gc.save_final(Path(directory) / "root", gc.ContextRecord.from_envelope(envelope))
            self.assertEqual(list(Path(directory).rglob("*")), [])
            with self.assertRaises(gc.ContextError):
                gc.save_final(Path(directory), final)  # its snapshot was never saved
            gc.save_snapshot(Path(directory), replay_record())
            path = gc.save_final(Path(directory), final)
            renamed = path.with_name("f" * 64 + ".final.json")
            path.rename(renamed)
            with self.assertRaisesRegex(gc.ContextError, "name"):
                gc.load_final(renamed)

    def test_team_labels_are_canonical_and_urls_are_approved_without_queries(self):
        hostile = replace(GAME.home, name="Cavaliers Final score 117-111")
        game = replace(GAME, home=hostile, source=Source(GAME.source.url + "?token=s3cret", GAME.source.observed_at))
        envelope = replay_record(matchup=replace(MATCHUP, game=game)).envelope
        self.assertEqual(envelope["game"]["home"]["name"], "Cleveland Cavaliers")
        self.assertEqual(envelope["game"]["source_url"], GAME.source.url)
        text = json.dumps(envelope)
        self.assertNotIn("117-111", text)
        self.assertNotIn("s3cret", text)
        foreign = replace(GAME, source=Source("https://example.org/scoreboard.json", GAME.source.observed_at))
        with self.assertRaisesRegex(gc.ContextError, "approved"):
            replay_record(matchup=replace(MATCHUP, game=foreign))

    def test_live_save_always_checks_the_clock(self):
        record = live_record()
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(gc.ContextError, "tipoff"):
                gc.save_snapshot(Path(directory), record)  # no `now`: the real clock is long past tipoff
            self.assertEqual(list(Path(directory).rglob("*")), [])

    def test_invalid_saved_decision_time_withholds_every_comparison(self):
        envelope = replay_record(decision_time=None, decision_issue="bad timestamp").envelope
        self.assertIsNone(envelope["decision_time"])
        self.assertEqual(envelope["edges"], [])
        self.assertTrue(all(q["reason"] == "decision_time_invalid" for q in envelope["quotes"]))
        self.assertEqual(missing_reasons(envelope)["decision_time"], "decision_time_invalid")
        self.assertNotIn("bad timestamp", json.dumps(envelope))

    def test_cli_keeps_an_invalid_replay_decision_time(self):
        snapshot = json.loads(replay.DEFAULT_SNAPSHOT.read_text(encoding="utf-8"))
        snapshot[replay.DECISION_TIME_KEY] = "not a time"
        with TemporaryDirectory() as directory:
            broken = Path(directory) / "replay.json"
            broken.write_text(json.dumps(snapshot), encoding="utf-8")
            root = Path(directory) / "ctx"
            with patch.object(replay, "DEFAULT_SNAPSHOT", broken):
                code, _, err = run("snapshot", "--replay", "--log", str(Path(directory) / "o.csv"),
                                   "--context-dir", str(root))
            self.assertEqual(code, 0, err)
            (record,), _ = gc.saved_snapshots(root, GAME.game_id, "replay")
            self.assertEqual(record.envelope["edges"], [])

    def test_final_needs_nba_provenance_and_a_past_observation(self):
        record = replay_record()
        foreign = synthetic_final(source=Source("https://example.org/not-nba", GAME.tipoff + timedelta(hours=4)))
        self.assertEqual(gc.resolve_final(record, [foreign]), (None, "final_source_not_approved"))
        future = synthetic_final(source=Source(nba.SCHEDULE_URL, GAME.tipoff + timedelta(hours=4)))
        self.assertEqual(gc.resolve_final(record, [future], now=GAME.tipoff + timedelta(hours=3)),
                         (None, "final_observed_in_future"))


class ReviewRoundTwoTest(unittest.TestCase):
    """Codex round-2 findings on 295f677: saved values are recomputed, not trusted."""

    def rejects(self, mutate, record=None):
        envelope = (record or replay_record()).envelope
        mutate(envelope)
        with self.assertRaises(gc.ContextError):
            gc.validate(gc.ContextRecord.from_envelope(envelope))

    def test_free_text_and_provenance_values_are_closed(self):
        for mutate in (
            lambda e: e["forecasts"][0].update(label="Final 117-111"),
            lambda e: e["forecasts"][0].update(model_version="nba-elo-v9"),
            lambda e: e["forecasts"][1].update(freeze_id="0" * 64),
            lambda e: e["features"][0].update(label="Final 117-111"),
            lambda e: e["game"].update(source_url=None),
            lambda e: e["history"].update(source_url=nba.SCOREBOARD_URL.replace("todays", "x")),
            lambda e: e["missing"][0].update(field="Final 117-111"),
            lambda e: e["quotes"][0].update(id="quote.CLE"),
            lambda e: e["edges"][0].update(basis="after fees"),
        ):
            self.rejects(mutate)

    def test_saved_numbers_and_eligibility_are_recomputed(self):
        for mutate in (
            lambda e: e["quotes"][0].update(age_seconds=500),
            lambda e: e["quotes"][0].update(observed_at=(CUTOFF - timedelta(seconds=300)).isoformat()),
            lambda e: e["quotes"][0].update(observed_at=(CUTOFF + timedelta(seconds=30)).isoformat()),
            lambda e: e["quotes"][0].update(status="closed"),
            lambda e: e["edges"][0].update(edge_pp="25"),
            lambda e: e["model_gap"].update(home_pp="3"),
            lambda e: e["contributions"]["items"][0].update(home_log_odds=1.0),
            lambda e: e["forecasts"][0].update(favorite="IND"),
            lambda e: e["features"][0].update(value=None),
            lambda e: e.update(decision_time=None),
        ):
            self.rejects(mutate)

    def test_intercept_and_window_are_checked_on_their_own(self):
        def shift_intercept(e):
            e["contributions"]["intercept"] += 0.5
        self.rejects(shift_intercept)

        def late_decision(e):
            # Consistent age, ask within 120 s of the cutoff, but 140 s older than the decision time.
            decision = CUTOFF + timedelta(seconds=200)
            e["decision_time"] = decision.isoformat()
            for quote in e["quotes"]:
                quote["observed_at"] = (CUTOFF + timedelta(seconds=60)).isoformat()
                quote["age_seconds"] = 140
        self.rejects(late_decision)

    def test_live_timestamps_are_ordered_in_saved_records(self):
        record = live_record()
        late = (CUTOFF + timedelta(minutes=5)).isoformat()
        self.rejects(lambda e: e["history"].update(observed_at=late), record)
        self.rejects(lambda e: e["game"].update(observed_at=late), record)
        self.rejects(lambda e: e.update(recorded_at=(CUTOFF - timedelta(seconds=5)).isoformat()), record)

    def test_malformed_values_raise_context_errors_and_do_not_stop_a_scan(self):
        self.rejects(lambda e: e["missing"][0].update(reason=[]))
        self.rejects(lambda e: e["quotes"][0].update(team={"x": 1}))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            good = gc.save_snapshot(root, replay_record())
            envelope = replay_record(recorded_at=RECORDED + timedelta(hours=2)).envelope
            envelope["missing"][0]["reason"] = []
            data = gc.canonical_bytes(envelope)
            digest = hashlib.sha256(data).hexdigest()
            (good.parent / f"{digest}.json").write_text(
                json.dumps({"sha256": digest, "envelope": envelope}), encoding="utf-8")
            records, skipped = gc.saved_snapshots(root, GAME.game_id, "replay")
            self.assertEqual(([r.sha256 for r in records], skipped), ([good.stem], 1))

    def test_symlinked_store_directories_are_refused(self):
        record = replay_record()
        final, _ = gc.resolve_final(record, [synthetic_final()])
        with TemporaryDirectory() as directory:
            root, outside = Path(directory) / "root", Path(directory) / "outside"
            gc.save_snapshot(outside, record)
            root.mkdir()
            (root / GAME.game_id).symlink_to(outside / GAME.game_id, target_is_directory=True)
            with self.assertRaisesRegex(gc.ContextError, "link"):
                gc.save_snapshot(root, replay_record(recorded_at=RECORDED + timedelta(hours=1)))
            with self.assertRaisesRegex(gc.ContextError, "link"):
                gc.save_final(root, final)
            with self.assertRaisesRegex(gc.ContextError, "link"):
                gc.saved_snapshots(root, GAME.game_id, "replay")
            self.assertEqual(sorted(p.name for p in (outside / GAME.game_id / "replay").iterdir()),
                             [f"{record.sha256}.json"])

    def test_sources_must_be_the_approved_endpoints(self):
        odd = "https://" + nba.SCOREBOARD_URL.split("/")[2] + "/not-a-feed/Final-117-111"
        game = replace(GAME, source=Source(odd, GAME.source.observed_at))
        with self.assertRaisesRegex(gc.ContextError, "approved"):
            replay_record(matchup=replace(MATCHUP, game=game))
        final = synthetic_final(source=Source(odd, GAME.tipoff + timedelta(hours=4)))
        self.assertEqual(gc.resolve_final(replay_record(), [final]), (None, "final_source_not_approved"))
        self.assertIsNone(gc.approved_kalshi_url("https://external-api.kalshi.com/trade-api/v2/events/Final 1"))
        self.assertEqual(gc.approved_kalshi_url(MATCHUP.event.source.url + "?x=1"), MATCHUP.event.source.url)

    def test_closed_ask_seen_after_the_decision_time_is_dropped(self):
        live_matchup, _ = live_inputs()
        late = replace(live_matchup.quotes["IND"], observed_at=CUTOFF + timedelta(seconds=30), status="closed")
        envelope = live_record(matchup=replace(live_matchup, quotes={**live_matchup.quotes, "IND": late})).envelope
        self.assertEqual([q["team"] for q in envelope["quotes"]], ["CLE"])
        self.assertEqual(missing_reasons(envelope)["quote.IND"], "quote_after_decision_time")


class ReviewRoundThreeTest(unittest.TestCase):
    """Codex round-3 findings on 7b8fb34."""

    def rejects(self, mutate, record=None):
        envelope = (record or replay_record()).envelope
        mutate(envelope)
        with self.assertRaises(gc.ContextError):
            gc.validate(gc.ContextRecord.from_envelope(envelope))

    def test_each_ask_is_bound_to_this_games_contract(self):
        other = MATCHUP.quotes["CLE"].ticker
        self.rejects(lambda e: by_id(e["quotes"], "quote.IND").update(ticker=other))
        self.rejects(lambda e: by_id(e["quotes"], "quote.IND").update(source_url=None))
        wrong_event = MATCHUP.event.source.url.replace("26DEC01", "26DEC02")

        def other_event(e):
            for quote in e["quotes"]:
                quote["source_url"] = wrong_event
                quote["ticker"] = quote["ticker"].replace("26DEC01", "26DEC02")
        self.rejects(other_event)
        swapped = replace(MATCHUP.quotes["IND"], ticker=other)
        with self.assertRaisesRegex(gc.ContextError, "contract"):
            replay_record(matchup=replace(MATCHUP, quotes={**MATCHUP.quotes, "IND": swapped}))

    def test_ask_without_event_provenance_still_names_its_own_team(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "observations.csv"
            run("snapshot", "--replay", "--log", str(log))
            row = evaluation.read_observations(log)[0]
        legacy = gc.from_observation(replace(row, market_source_url=None))
        self.assertTrue(all(q["source_url"] is None for q in legacy.envelope["quotes"]))

        def swap(e):
            by_id(e["quotes"], "quote.IND")["ticker"] = MATCHUP.quotes["CLE"].ticker
        self.rejects(swap, legacy)

    def test_contributions_are_recomputed_from_the_raw_values(self):
        def bump(e):
            by_id(e["features"], "feature.experimental.elo_home_log_odds")["value"] += 1
        self.rejects(bump)

        def consistent_but_wrong(e):
            item = e["contributions"]["items"][1]
            item["standardized_value"] += 1
            delta = item["coefficient"]
            item["home_log_odds"] = item["standardized_value"] * item["coefficient"]
            e["contributions"]["intercept"] -= delta  # keeps the sum and the probability
        self.rejects(consistent_but_wrong)

    def test_final_is_rederived_from_its_snapshot_on_save_and_load(self):
        record = replay_record()
        final, _ = gc.resolve_final(record, [synthetic_final()])  # IND 101, CLE 99
        tampers = (
            lambda e: e["final"].update(winner="CLE"),
            lambda e: e["final"].update(observed_at=GAME.tipoff.isoformat()),
            lambda e: e["results"][0].update(brier="0", winner_probability="1"),
            lambda e: e["results"].pop(),
        )
        with TemporaryDirectory() as directory:
            root = Path(directory)
            gc.save_snapshot(root, record)
            for tamper in tampers:
                envelope = final.envelope
                tamper(envelope)
                altered = gc.ContextRecord.from_envelope(envelope)
                with self.assertRaises(gc.ContextError):
                    gc.save_final(root, altered)
                path = root / GAME.game_id / "replay" / f"{record.sha256}.final.json"
                path.write_text(json.dumps({"sha256": altered.sha256, "envelope": envelope}), encoding="utf-8")
                with self.assertRaises(gc.ContextError):
                    gc.load_final(path)
            self.assertEqual(gc.load_final(gc.save_final(root, final)), final)


class ReviewRoundFourTest(unittest.TestCase):
    """Codex round-4 findings on 169c371."""

    def test_stored_edges_need_a_pregame_decision_after_the_cutoff(self):
        def at_tipoff(e):
            before = (GAME.tipoff - timedelta(seconds=30)).isoformat()
            e["decision_time"] = GAME.tipoff.isoformat()
            for item in e["forecasts"]:
                item["cutoff"] = before
            for quote in e["quotes"]:
                quote["observed_at"], quote["age_seconds"] = before, 30
        envelope = replay_record().envelope
        at_tipoff(envelope)
        with self.assertRaises(gc.ContextError):
            gc.validate(gc.ContextRecord.from_envelope(envelope))

        def cutoff_after_decision(e):
            later = (CUTOFF + timedelta(seconds=30)).isoformat()
            for item in e["forecasts"]:
                item["cutoff"] = later
        envelope = replay_record().envelope
        cutoff_after_decision(envelope)
        with self.assertRaises(gc.ContextError):
            gc.validate(gc.ContextRecord.from_envelope(envelope))

    def test_missing_freeze_keeps_the_record_but_withholds_contributions(self):
        record = replay_record()
        self.assertEqual(gc.verified_contributions(record), (record.envelope["contributions"], None))
        partial = replay_record(experimental=None, frozen=None)
        self.assertEqual(gc.verified_contributions(partial), (None, "experimental_unavailable"))
        final, _ = gc.resolve_final(record, [synthetic_final()])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = gc.save_snapshot(root, record)
            final_path = gc.save_final(root, final)
            with patch.object(gc, "reviewed_frozen", return_value=None):
                self.assertEqual(gc.load_snapshot(path), record)
                self.assertEqual(gc.load_final(final_path), final)
                self.assertEqual(gc.verified_contributions(record), (None, "experimental_model_not_loaded"))
                self.assertEqual(gc.saved_snapshots(root, GAME.game_id, "replay"), ([record], 0))

        def bump(e):
            by_id(e["features"], "feature.experimental.elo_home_log_odds")["value"] += 1
        envelope = record.envelope
        bump(envelope)
        with patch.object(gc, "reviewed_frozen", return_value=None):
            tampered = gc.validate(gc.ContextRecord.from_envelope(envelope))  # arithmetic alone cannot see this
            self.assertEqual(gc.verified_contributions(tampered), (None, "experimental_model_not_loaded"))
        with self.assertRaises(gc.ContextError):
            gc.validate(tampered)


class ReviewRoundSixTest(unittest.TestCase):
    """Codex round-6 findings on 903fb88."""

    def row(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "observations.csv"
            run("snapshot", "--replay", "--log", str(log))
            return evaluation.read_observations(log)[0]

    def test_logged_ask_from_another_game_is_not_kept(self):
        other_day = MATCHUP.quotes["IND"].ticker.replace("26DEC01", "26DEC02")
        envelope = gc.from_observation(replace(self.row(), market_source_url=None, away_ticker=other_day)).envelope
        self.assertEqual([q["team"] for q in envelope["quotes"]], ["CLE"])
        self.assertEqual(missing_reasons(envelope)["quote.IND"], "no_validated_ask")
        self.assertNotIn(other_day, json.dumps(envelope))
        good = gc.from_observation(replace(self.row(), market_source_url=None)).envelope

        def other_game(e):
            by_id(e["quotes"], "quote.IND")["ticker"] = other_day
        other_game(good)
        with self.assertRaises(gc.ContextError):
            gc.validate(gc.ContextRecord.from_envelope(good))

    def test_one_sided_logged_market_keeps_its_valid_ask(self):
        row = replace(self.row(), away_ticker=None, away_ask_cents=None)
        self.assertFalse(row.is_pregame_market)  # paired evaluation needs both asks; context does not
        envelope = gc.from_observation(row).envelope
        self.assertEqual([(q["team"], q["ask_cents"], q["label"]) for q in envelope["quotes"]],
                         [("CLE", "55", "historical_only")])
        self.assertEqual(missing_reasons(envelope)["quote.IND"], "no_validated_ask")
        late = gc.from_observation(replace(row, market_observed_at=GAME.tipoff)).envelope
        self.assertEqual(late["quotes"], [])

    def test_legacy_rows_report_their_recorded_feature_reason(self):
        record = gc.from_observation(self.row())
        self.assertEqual(gc.verified_contributions(record), (None, "not_in_observation_log"))


class LegacyObservationTest(unittest.TestCase):
    def rows(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "observations.csv"
            self.assertEqual(run("snapshot", "--replay", "--log", str(log))[0], 0)
            return evaluation.read_observations(log)

    def test_logged_row_gives_a_limited_summary_without_feature_reasons(self):
        row = self.rows()[0]
        envelope = gc.from_observation(row).envelope
        self.assertEqual(envelope["record_source"], "observation_log")
        self.assertEqual(envelope["provenance"], "historical_backtest")
        self.assertEqual([f["model"] for f in envelope["forecasts"]], ["elo", "experimental"])
        self.assertEqual(envelope["features"], [])
        self.assertIsNone(envelope["contributions"])
        self.assertEqual(missing_reasons(envelope)["features.experimental"], "not_in_observation_log")
        self.assertEqual(envelope["game"]["home"], {"code": "CLE", "name": "Cleveland Cavaliers"})
        for quote in envelope["quotes"]:
            self.assertEqual((quote["comparable"], quote["reason"]), (False, "quote_status_not_logged"))
        self.assertEqual(envelope["edges"], [])

    def test_row_without_forecast_source_time_cannot_back_a_model_explanation(self):
        row = replace(self.rows()[0], forecast_source_observed_at=None, experimental_model_version=None)
        with self.assertRaisesRegex(gc.ContextError, "history observation time was not recorded"):
            gc.from_observation(row)

    def test_live_row_recorded_after_tipoff_is_rejected(self):
        row = replace(self.rows()[0], mode="live", logged_at=GAME.tipoff + timedelta(minutes=1))
        with self.assertRaisesRegex(gc.ContextError, "pregame"):
            gc.from_observation(row)


class SnapshotStoreTest(unittest.TestCase):
    def test_atomic_save_and_verified_load_round_trip(self):
        record = replay_record()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = gc.save_snapshot(root, record)
            self.assertEqual(path, root / GAME.game_id / "replay" / f"{record.sha256}.json")
            self.assertEqual(gc.load_snapshot(path), record)
            before = path.read_bytes()
            self.assertEqual(gc.save_snapshot(root, record), path)  # idempotent
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(sorted(p.name for p in path.parent.iterdir()), [path.name])

            stored = json.loads(path.read_text(encoding="utf-8"))
            stored["envelope"]["forecasts"][0]["home_win_probability"] = "0.9"
            path.write_text(json.dumps(stored), encoding="utf-8")
            with self.assertRaisesRegex(gc.ContextError, "hash"):
                gc.load_snapshot(path)

    def test_live_save_rechecks_the_pregame_gate_and_writes_nothing_late(self):
        record = live_record()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(gc.ContextError, "tipoff"):
                gc.save_snapshot(root, record, now=GAME.tipoff)
            started = replace(GAME, status=NBA_IN_PROGRESS, status_text="Q1")
            with self.assertRaisesRegex(gc.ContextError, "scheduled"):
                gc.save_snapshot(root, record, now=CUTOFF, current_game=started)
            self.assertEqual(list(root.rglob("*")), [])
            self.assertTrue(gc.save_snapshot(root, record, now=CUTOFF + timedelta(seconds=2)).is_file())

    def test_selection_prefers_latest_cutoff_then_completeness_then_hash(self):
        later_matchup = replace(MATCHUP, forecast=replace(MATCHUP.forecast, cutoff=CUTOFF + timedelta(seconds=1)))
        full = replay_record()
        partial = replay_record(experimental=None, frozen=None)
        later = replay_record(matchup=later_matchup, experimental=None, frozen=None)
        twin = replay_record(recorded_at=RECORDED + timedelta(hours=1))
        self.assertEqual(gc.select_snapshot([partial, full], game_id=GAME.game_id, mode="replay"), full)
        self.assertEqual(gc.select_snapshot([full, later, partial], game_id=GAME.game_id, mode="replay"), later)
        tie = min((full, twin), key=lambda record: record.sha256)
        self.assertEqual(gc.select_snapshot([full, twin], game_id=GAME.game_id, mode="replay"), tie)
        self.assertEqual(gc.select_snapshot([twin, full], game_id=GAME.game_id, mode="replay"), tie)
        self.assertIsNone(gc.select_snapshot([full], game_id=GAME.game_id, mode="live"))
        self.assertIsNone(gc.select_snapshot([full], game_id="0022600001", mode="replay"))

    def test_saved_snapshots_skip_corrupt_files_and_other_games(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            good = gc.save_snapshot(root, replay_record())
            (good.parent / ("f" * 64 + ".json")).write_text("{not json", encoding="utf-8")
            records, skipped = gc.saved_snapshots(root, GAME.game_id, "replay")
            self.assertEqual([r.sha256 for r in records], [good.stem])
            self.assertEqual(skipped, 1)
            self.assertEqual(gc.saved_snapshots(root, "0022600001", "replay"), ([], 0))
            with self.assertRaises(gc.ContextError):
                gc.saved_snapshots(root, "../escape", "replay")


class FinalResolutionTest(unittest.TestCase):
    def test_saved_final_is_joined_and_scored_against_the_saved_cutoff(self):
        record = replay_record()
        final, reason = gc.resolve_final(record, final_games())
        self.assertIsNone(reason)
        actual = next(g for g in final_games() if g.game_id == GAME.game_id)
        body = final.envelope
        self.assertEqual(body["kind"], "final")
        self.assertEqual(body["pregame_sha256"], record.sha256)
        self.assertEqual((body["final"]["home_score"], body["final"]["away_score"]),
                         (actual.home_score, actual.away_score))
        winner = "CLE" if actual.home_score > actual.away_score else "IND"
        self.assertEqual(body["final"]["winner"], winner)
        elo_result = by_id(body["results"], "result.elo")
        self.assertEqual(elo_result["cutoff"], CUTOFF.isoformat())
        self.assertEqual(elo_result["favorite_correct"], winner == "CLE")
        outcome = Decimal(1 if winner == "CLE" else 0)
        self.assertEqual(Decimal(elo_result["brier"]), (Decimal("0.64378516") - outcome) ** 2)
        self.assertEqual(final.sha256, hashlib.sha256(final.canonical).hexdigest())
        self.assertEqual(record.envelope, replay_record().envelope)  # pregame evidence untouched

    def test_missing_mismatched_late_or_ambiguous_finals_are_not_resolved(self):
        record = replay_record()
        cases = {
            "final_not_available": [replace(GAME, status=NBA_IN_PROGRESS, status_text="Q3")],
            "final_teams_mismatch": [synthetic_final(home=GAME.away, away=GAME.home)],
            "final_date_mismatch": [synthetic_final(schedule_date=GAME.schedule_date + timedelta(days=1))],
            "final_invalid_score": [synthetic_final(home_score=100, away_score=100)],
            "final_observed_before_tipoff": [synthetic_final(source=Source(nba.SCHEDULE_URL, GAME.tipoff))],
            "final_ambiguous": [synthetic_final(), synthetic_final(home_score=120)],
        }
        for expected, games in cases.items():
            with self.subTest(expected):
                self.assertEqual(gc.resolve_final(record, games), (None, expected))
        self.assertEqual(gc.resolve_final(record, []), (None, "final_not_available"))
        self.assertEqual(gc.resolve_final(record, [synthetic_final(), synthetic_final()])[1], None)

    def test_tied_forecast_has_no_favorite(self):
        even = Decimal("0.5")
        matchup = replace(MATCHUP, forecast=replace(MATCHUP.forecast, home_win_probability=even, away_win_probability=even))
        record = replay_record(matchup=matchup, experimental=None, frozen=None)
        self.assertIsNone(by_id(record.envelope["forecasts"], "forecast.elo")["favorite"])
        final, _ = gc.resolve_final(record, [synthetic_final()])
        self.assertIsNone(by_id(final.envelope["results"], "result.elo")["favorite_correct"])
        self.assertEqual(by_id(final.envelope["results"], "result.elo")["brier"], "0.25")

    def test_final_record_persists_beside_its_snapshot(self):
        record = replay_record()
        final, _ = gc.resolve_final(record, [synthetic_final()])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            gc.save_snapshot(root, record)
            path = gc.save_final(root, final)
            self.assertEqual(path.name, f"{record.sha256}.final.json")
            self.assertEqual(gc.load_final(path), final)


class CliTest(unittest.TestCase):
    def test_snapshot_saves_context_and_context_command_selects_and_resolves(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "context"
            log = Path(directory) / "observations.csv"
            code, out, err = run("snapshot", "--replay", "--log", str(log), "--context-dir", str(root))
            self.assertEqual(code, 0, err)
            self.assertIn("Saved game context", out)
            records, _ = gc.saved_snapshots(root, GAME.game_id, "replay")
            self.assertEqual(len(records), 1)
            self.assertEqual(len(evaluation.read_observations(log)), 1)  # CSV log unchanged in shape

            code, out, err = run("context", "--game", GAME.game_id, "--mode", "replay",
                                 "--context-dir", str(root), "--schedule-file", str(RESULTS))
            self.assertEqual(code, 0, err)
            self.assertIn(records[0].sha256, out)
            self.assertIn("Final", out)
            self.assertTrue((root / GAME.game_id / "replay" / f"{records[0].sha256}.final.json").is_file())

    def test_snapshot_without_context_dir_writes_no_context(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "observations.csv"
            code, out, _ = run("snapshot", "--replay", "--log", str(log))
            self.assertEqual(code, 0)
            self.assertNotIn("game context", out)
            names = sorted(p.name for p in Path(directory).iterdir() if not p.name.startswith("."))
            self.assertEqual(names, ["observations.csv"])

    def test_context_without_snapshots_says_so(self):
        with TemporaryDirectory() as directory:
            code, _, err = run("context", "--game", GAME.game_id, "--mode", "replay", "--context-dir", directory)
            self.assertEqual(code, 1)
            self.assertIn("no valid saved game context", err)


if __name__ == "__main__":
    unittest.main()
