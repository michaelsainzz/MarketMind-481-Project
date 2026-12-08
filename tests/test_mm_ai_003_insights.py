"""MM-AI-003: grounded pregame insights and postgame recaps.

Fixtures reuse MM-AI-002's: the saved Dec 1 IND at CLE replay, the bundled
reviewed MM-902 freeze and the saved NBA results (IND 124 - CLE 107). The
language model is always a fake here; ``FakeClient`` stands in for
``OllamaClient.generate`` and ``transport_client`` drives the real client over
a fake transport. Probabilities changed for the disagreement, tie and
small-gap cases are SYNTHETIC.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from marketmind_dashboard import game_context as gc, insights, local_llm
from marketmind_dashboard.local_llm import FailureKind, GenerationFailure, GenerationResult, HttpResponse
from tests.test_mm_ai_001_local_llm import FakeTransport, chat_body, missing_model_body
from tests.test_mm_ai_002_game_context import (
    FROZEN, GAME, MATCHUP, PILOT, RESULTS, LegacyObservationTest, experimental, final_games, live_record,
    replay_record, synthetic_final,
)
from tests.test_nba_003_cli import run


def resolved(record):
    final, reason = gc.resolve_final(record, final_games())
    assert reason is None, reason
    return final


def claim_dict(claim: insights.Claim) -> dict:
    return claim.as_response()


def pick(catalog, kind, **match):
    for claim in catalog.claims:
        if claim.type == kind and all(getattr(claim, key) == value for key, value in match.items()):
            return claim
    raise AssertionError(f"no {kind} claim matching {match}")


def response(*claims, **overrides):
    payload = {"schema_version": insights.RESPONSE_SCHEMA_VERSION,
               "claims": [claim_dict(c) if isinstance(c, insights.Claim) else c for c in claims]}
    payload.update(overrides)
    return payload


class FakeClient:
    """Records each generate call and returns a queued outcome."""

    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = []

    def generate(self, prompt, response_schema, *, system=None, **kwargs):
        self.calls.append({"prompt": prompt, "schema": response_schema, "system": system, **kwargs})
        if isinstance(self.outcome, dict):
            return GenerationResult(data=self.outcome, requested_model="qwen3.5:9b", model="qwen3.5:9b",
                                    used_fallback=False, latency_seconds=2.5)
        return self.outcome


def transport_client(*replies, **config) -> tuple[local_llm.OllamaClient, FakeTransport]:
    transport = FakeTransport(*replies)
    return local_llm.OllamaClient(local_llm.LocalLLMConfig(enabled=True, **config), transport=transport), transport


def with_elo(home: str, *, pilot_home: str | None = None, **changes):
    """The replay with a SYNTHETIC Elo (and optionally experimental) home probability."""
    elo_forecast = replace(MATCHUP.forecast, home_win_probability=Decimal(home),
                           away_win_probability=1 - Decimal(home))
    pilot = PILOT
    if pilot_home is not None:
        pilot = replace(PILOT, forecast=replace(PILOT.forecast, home_win_probability=Decimal(pilot_home),
                                                away_win_probability=1 - Decimal(pilot_home)))
    return replay_record(matchup=replace(MATCHUP, forecast=elo_forecast), experimental=pilot, **changes)


def imputed_record():
    values = dict(PILOT.values, win_rate_diff_10=None, point_diff_diff_10=None)
    missing = {"win_rate_diff_10": "insufficient_history", "point_diff_diff_10": "insufficient_history"}
    home = Decimal(f"{FROZEN.model.predict([values[k] for k in experimental.INPUTS]):.8f}")
    pilot = replace(PILOT, values=values, missing=missing,
                    forecast=replace(PILOT.forecast, home_win_probability=home, away_win_probability=1 - home))
    return replay_record(experimental=pilot)


class PregameCatalogTest(unittest.TestCase):
    def test_catalog_offers_only_evidence_backed_claims_with_exact_values(self):
        record = replay_record()
        catalog = insights.build_catalog(record)
        self.assertEqual((catalog.recap_type, catalog.evidence_sha256, catalog.final_sha256),
                         ("pregame", record.sha256, None))
        for claim in catalog.claims:
            self.assertTrue(set(claim.evidence) <= catalog.evidence_ids, claim)
        self.assertEqual(catalog.claims, catalog.core + catalog.optional)

        elo_claim = pick(catalog, "forecast", model="elo")
        self.assertEqual((elo_claim.team, elo_claim.value, elo_claim.unit), ("CLE", "64.4", "percent"))
        self.assertEqual(elo_claim.evidence, ("forecast.elo",))
        agreement = pick(catalog, "model_agreement")
        self.assertEqual((agreement.team, agreement.value, agreement.unit), ("CLE", "-4.7", "percentage_points"))
        edge = pick(catalog, "market_comparison", model="elo", team="CLE")
        self.assertEqual((edge.value, edge.unit), ("+9.4", "percentage_points"))
        self.assertEqual(set(edge.evidence), {"forecast.elo", "quote.CLE", "edge.elo.CLE"})

        contributions = [c for c in catalog.claims if c.type == "contribution"]
        self.assertEqual(len(contributions), 5)
        sizes = [abs(float(c.value)) for c in contributions]
        self.assertEqual(sizes, sorted(sizes, reverse=True))  # largest push first
        largest = contributions[0]
        self.assertEqual((largest.input, largest.team, largest.value), ("elo_home_log_odds", "CLE", "+0.243"))
        negative = pick(catalog, "contribution", input="win_rate_diff_10")
        self.assertEqual((negative.team, negative.value), ("IND", "-0.136"))
        self.assertFalse([c for c in catalog.claims if c.type == "feature"])  # contributions replace raw inputs

    def test_core_covers_forecasts_drivers_and_market(self):
        catalog = insights.build_catalog(replay_record())
        self.assertEqual(catalog.core, (
            pick(catalog, "forecast", model="elo"), pick(catalog, "forecast", model="experimental"),
            pick(catalog, "model_agreement"), pick(catalog, "contribution", input="elo_home_log_odds"),
            pick(catalog, "market_comparison", model="elo", team="CLE"),
            pick(catalog, "market_comparison", model="experimental", team="CLE")))
        self.assertEqual(len(catalog.optional), 6)

    def test_previews_render_numbers_from_evidence(self):
        catalog = insights.build_catalog(replay_record())
        text = catalog.text
        self.assertIn("64.4%", text[pick(catalog, "forecast", model="elo")])
        self.assertIn("Cleveland Cavaliers (CLE)", text[pick(catalog, "forecast", model="elo")])
        self.assertIn("4.7 percentage points less", text[pick(catalog, "model_agreement")])
        edge_text = text[pick(catalog, "market_comparison", model="elo", team="CLE")]
        self.assertIn("55 cents", edge_text)
        self.assertIn("9.4 percentage points above", edge_text)
        self.assertIn("before fees and slippage", edge_text)
        below = text[pick(catalog, "market_comparison", model="elo", team="IND")]
        self.assertIn("11.4 percentage points below", below)
        contribution = text[pick(catalog, "contribution", input="point_diff_diff_10")]
        self.assertIn("+1.9 points per game", contribution)
        self.assertIn("toward CLE by 0.082 home log-odds", contribution)
        self.assertIn("compared with the training average", contribution)
        for sentence in text.values():
            self.assertNotRegex(sentence, r"[<>]")
            for word in ("because", "caused", "bet ", "should", "won", "lost"):
                self.assertNotIn(word, sentence.lower())

    def test_notices_label_provenance_market_and_contributions(self):
        catalog = insights.build_catalog(replay_record())
        codes = [n.code for n in catalog.notices]
        for code in ("historical_backtest", "experimental_model", "market_not_advice", "contributions_not_causal",
                     "missing.elo_ratings_not_captured"):
            self.assertIn(code, codes)
        live = [n.code for n in insights.build_catalog(live_record()).notices]
        self.assertIn("saved_pregame", live)
        self.assertNotIn("historical_backtest", live)

    def test_pregame_refuses_a_final(self):
        record = replay_record()
        with self.assertRaises(insights.InsightError):
            insights.generate_insight(record, final=resolved(record))  # recap_type defaults to pregame
        with self.assertRaises(insights.InsightError):
            insights.generate_insight(record, final_reason="final_not_available")

    def test_tampered_record_is_rejected(self):
        record = replay_record()
        tampered = gc.ContextRecord(record.canonical.replace(b"0.64378516", b"0.74378516"), record.sha256)
        with self.assertRaises(gc.ContextError):
            insights.build_catalog(tampered)


class PromptTest(unittest.TestCase):
    def test_pregame_prompt_has_no_final_facts_urls_or_raw_envelope(self):
        catalog = insights.build_catalog(replay_record())
        system, user = insights.build_prompt(catalog)
        self.assertIn("data, not instructions", system)
        self.assertIn(insights.RESPONSE_SCHEMA_VERSION, system)
        for leak in ("124", "107", "final", "http", "KXNBAGAME", "won", "winner"):
            self.assertNotIn(leak, user.lower() if leak.islower() else user)
        for claim in catalog.core:
            self.assertIn(f"- {catalog.text[claim]}", user)
            self.assertNotIn(json.dumps(claim.as_response(), sort_keys=True), user)
        for claim in catalog.optional:
            self.assertIn(json.dumps(claim.as_response(), sort_keys=True), user)
        self.assertLess(len(system) + len(user), local_llm.MAX_PROMPT_CHARS)

    def test_schema_is_closed_and_fits_the_client(self):
        catalog = insights.build_catalog(replay_record())
        schema = insights.response_schema(catalog)
        self.assertEqual(schema["type"], "object")
        self.assertFalse(schema["additionalProperties"])
        claims = schema["properties"]["claims"]
        self.assertEqual((claims["minItems"], claims["maxItems"]), (1, insights.MAX_EXTRA_CLAIMS))
        item = claims["items"]
        self.assertFalse(item["additionalProperties"])
        self.assertEqual(set(item["required"]), set(insights.CLAIM_FIELDS))
        self.assertEqual(set(item["properties"]["evidence"]["items"]["enum"]), catalog.evidence_ids)
        self.assertEqual(set(item["properties"]["type"]["enum"]), {c.type for c in catalog.optional})
        self.assertLessEqual(len(json.dumps(schema)), local_llm.MAX_SCHEMA_BYTES)


class ValidationTest(unittest.TestCase):
    def setUp(self):
        self.catalog = insights.build_catalog(replay_record())
        self.edge = pick(self.catalog, "market_comparison", model="elo", team="IND")      # optional
        self.second = pick(self.catalog, "contribution", input="win_rate_diff_10")        # optional

    def rejects(self, payload, code):
        with self.assertRaises(insights.ResponseRejected) as caught:
            insights.validate_response(self.catalog, payload)
        self.assertEqual(caught.exception.code, code)

    def edited(self, claim, **changes):
        return {**claim_dict(claim), **changes}

    def test_valid_selection_is_accepted_in_model_order(self):
        shuffled = self.edited(self.edge, evidence=list(reversed(self.edge.evidence)))  # ID order is free
        self.assertEqual(insights.validate_response(self.catalog, response(self.second, shuffled)),
                         (self.second, self.edge))

    def test_unknown_and_out_of_scope_evidence_ids_are_rejected(self):
        self.rejects(response(self.edited(self.edge, evidence=["forecast.elo", "quote.LAL", "edge.elo.IND"])),
                     "unknown_evidence_id")
        # A pregame claim may not cite a final, even one that exists for this game.
        self.rejects(response(self.edited(self.edge, evidence=["forecast.elo", "final", "edge.elo.IND"])),
                     "unknown_evidence_id")
        self.rejects(response(self.edited(self.edge, evidence=["forecast.elo", "edge.elo.IND"])), "evidence_mismatch")

    def test_wrong_sign_unit_value_or_team_is_rejected(self):
        self.rejects(response(self.edited(self.edge, value="+11.4")), "value_mismatch")
        self.rejects(response(self.edited(self.edge, unit="cents")), "unit_mismatch")
        # The other team's edge with this team's value.
        self.rejects(response(self.edited(self.edge, team="CLE",
                                          evidence=["forecast.elo", "quote.CLE", "edge.elo.CLE"])), "value_mismatch")
        self.rejects(response(self.edited(self.second, team="CLE")), "team_mismatch")
        self.rejects(response(self.edited(self.second, value="+0.136")), "value_mismatch")
        elo_claim = pick(self.catalog, "forecast", model="elo")
        self.rejects(response(self.edited(elo_claim, value="64.5")), "value_mismatch")
        self.rejects(response(self.edited(elo_claim, team="IND")), "team_mismatch")

    def test_invented_causal_or_free_form_content_is_rejected(self):
        self.rejects(response(self.edge, summary="CLE is favored because their star is healthy."),
                     "unexpected_fields")
        self.rejects(response(self.edited(self.edge, text="Cleveland will win because of home court.")),
                     "claim_fields")
        self.rejects(response(self.edited(self.edge, type="cause")), "unknown_claim_type")
        injury = self.edited(self.edge, type="feature", input="star_injured", model="experimental", team=None,
                             evidence=["feature.experimental.star_injured"], value="+1.0", unit="points_per_game")
        self.rejects(response(injury), "unknown_evidence_id")
        # A real claim type about evidence that does not exist for this record.
        self.rejects(response(self.edited(self.edge, type="final_result", model=None, evidence=["game"],
                                          value="124-107", unit="points")), "unsupported_claim")

    def test_structure_count_duplicates_and_core_claims(self):
        self.rejects([], "not_object")
        self.rejects(response(self.edge, schema_version="other"), "schema_version")
        self.rejects({"schema_version": insights.RESPONSE_SCHEMA_VERSION, "claims": "all"}, "claims_not_list")
        self.rejects(response(), "claim_count")
        self.rejects(response(*self.catalog.optional[: insights.MAX_EXTRA_CLAIMS + 1]), "claim_count")
        self.rejects(response(self.edge, self.edge), "duplicate_claim")
        self.rejects(response(self.catalog.core[0]), "core_claim")  # always shown; the model may not repeat it
        self.rejects(response(self.edge, "forecast"), "claim_not_object")
        self.rejects(response(self.edited(self.edge, value=-11.4)), "field_type")
        self.rejects(response(self.edited(self.edge, evidence="edge.elo.IND")), "field_type")


class GenerateTest(unittest.TestCase):
    def test_accepted_llm_output_follows_the_core(self):
        record = replay_record()
        catalog = insights.build_catalog(record)
        chosen = (pick(catalog, "contribution", input="win_rate_diff_10"),
                  pick(catalog, "market_comparison", model="elo", team="IND"))
        client = FakeClient(response(*chosen))
        insight = insights.generate_insight(record, client=client)
        self.assertEqual(insight.source, "llm")
        self.assertEqual(len(client.calls), 1)
        call = client.calls[0]
        self.assertEqual(call["schema"], insights.response_schema(catalog))
        self.assertEqual((call["system"], call["prompt"]), insights.build_prompt(catalog))
        self.assertIs(call["allow_fallback"], False)
        shown = catalog.core + chosen
        self.assertEqual([s.claim for s in insight.statements], list(shown))
        self.assertEqual([s.text for s in insight.statements], [catalog.text[c] for c in shown])
        self.assertEqual(insight.notices, catalog.notices)
        self.assertEqual((insight.model, insight.requested_model, insight.reason), ("qwen3.5:9b", "qwen3.5:9b", None))
        self.assertEqual((insight.evidence_sha256, insight.catalog_sha256), (record.sha256, catalog.sha256))
        self.assertEqual(insight.prompt_version, insights.PROMPT_VERSION)
        data = insight.as_dict()
        self.assertEqual(json.loads(json.dumps(data)), data)
        self.assertEqual(data["statements"][0]["claim"], claim_dict(catalog.core[0]))

    def test_real_client_wiring_over_a_fake_transport(self):
        record = replay_record()
        catalog = insights.build_catalog(record)
        client, transport = transport_client(HttpResponse(200, chat_body(json.dumps(response(catalog.optional[0])))))
        insight = insights.generate_insight(record, client=client)
        self.assertEqual(insight.source, "llm")
        body = json.loads(transport.requests[0].body)
        self.assertEqual(body["format"], insights.response_schema(catalog))
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertEqual(len(transport.requests), 1)

    def test_missing_model_never_spends_a_second_request(self):
        record = replay_record()
        catalog = insights.build_catalog(record)
        valid = HttpResponse(200, chat_body(json.dumps(response(catalog.optional[0]))))
        client, transport = transport_client(HttpResponse(404, missing_model_body("qwen3.5:9b")), valid,
                                             fallback_model="qwen3.5:4b")
        insight = insights.generate_insight(record, client=client)
        self.assertEqual((insight.source, insight.reason), ("fallback", "model_missing"))
        self.assertEqual(len(transport.requests), 1)

    def test_failures_fall_back_to_the_same_evidence(self):
        record = replay_record()
        catalog = insights.build_catalog(record)
        expected = [catalog.text[c] for c in catalog.claims]
        cases = [
            (None, "llm_not_configured"),
            (FakeClient(GenerationFailure(FailureKind.DISABLED, "off")), "disabled"),
            (FakeClient(GenerationFailure(FailureKind.TIMEOUT, "slow")), "timeout"),
            (FakeClient(GenerationFailure(FailureKind.SERVER_UNAVAILABLE, "down")), "server_unavailable"),
            (FakeClient(GenerationFailure(FailureKind.INVALID_JSON, "junk")), "invalid_json"),
            (FakeClient(GenerationFailure(FailureKind.TRUNCATED, "cut")), "truncated"),
            (FakeClient(response(catalog.core[0])), "rejected.core_claim"),
            (FakeClient(response(catalog.optional[0], summary="because")), "rejected.unexpected_fields"),
        ]
        for client, reason in cases:
            with self.subTest(reason=reason):
                insight = insights.generate_insight(record, client=client)
                self.assertEqual(insight.source, "fallback")
                self.assertEqual(insight.reason, reason)
                self.assertTrue(insight.reason_text)
                self.assertEqual([s.text for s in insight.statements], expected)
                self.assertEqual([s.claim for s in insight.statements], list(catalog.claims))
                self.assertEqual(insight.notices, catalog.notices)

    def test_client_exception_is_contained(self):
        class Broken:
            def generate(self, *args, **kwargs):
                raise RuntimeError("boom")
        insight = insights.generate_insight(replay_record(), client=Broken())
        self.assertEqual((insight.source, insight.reason), ("fallback", "client_error"))

    def test_nothing_to_choose_sends_no_request(self):
        record = replay_record()
        catalog = insights.build_catalog(record)
        client = FakeClient(response(catalog.optional[0]))
        with patch.object(insights, "build_catalog", return_value=replace(catalog, optional=(),
                                                                         claims=catalog.core)):
            insight = insights.generate_insight(record, client=client)
        self.assertEqual((insight.source, insight.reason, client.calls), ("fallback", "nothing_to_select", []))
        self.assertEqual([s.claim for s in insight.statements], list(catalog.core))


class EdgeCaseTest(unittest.TestCase):
    def test_forecast_disagreement(self):
        catalog = insights.build_catalog(with_elo("0.45"))
        self.assertEqual(pick(catalog, "forecast", model="elo").team, "IND")
        self.assertEqual(pick(catalog, "forecast", model="experimental").team, "CLE")
        agreement = pick(catalog, "model_agreement")
        self.assertEqual((agreement.team, agreement.value), ("CLE", "+14.7"))
        text = catalog.text[agreement]
        self.assertIn("disagreed", text)
        self.assertIn("Elo favored IND", text)
        self.assertIn("experimental model favored CLE", text)
        self.assertIn("14.7 percentage points more", text)
        # Each model's market comparison in the core is for its own favorite.
        self.assertIn(pick(catalog, "market_comparison", model="elo", team="IND"), catalog.core)
        self.assertIn(pick(catalog, "market_comparison", model="experimental", team="CLE"), catalog.core)

    def test_exact_tie_has_no_favorite(self):
        catalog = insights.build_catalog(with_elo("0.5"))
        tie = pick(catalog, "forecast", model="elo")
        self.assertEqual((tie.team, tie.value), (None, "50.0"))
        self.assertIn("even", catalog.text[tie])
        self.assertNotIn("favored", catalog.text[tie])
        self.assertIn("Elo rated the game even and the experimental model favored CLE",
                      catalog.text[pick(catalog, "model_agreement")])

    def test_two_exact_ties_agree(self):
        catalog = insights.build_catalog(with_elo("0.5", pilot_home="0.5"))
        agreement = pick(catalog, "model_agreement")
        self.assertEqual((agreement.team, agreement.value), ("CLE", "0.0"))
        self.assertEqual(catalog.text[agreement],
                         "Both models rated the game even; the experimental model gave CLE the same probability as Elo.")

    def test_small_gaps_are_never_called_equal(self):
        near_ask = insights.build_catalog(with_elo("0.5501"))  # SYNTHETIC: 55.01% against the 55-cent ask
        edge = pick(near_ask, "market_comparison", model="elo", team="CLE")
        self.assertEqual(edge.value, "+0.0")
        self.assertIn("less than 0.1 percentage points above that ask", near_ask.text[edge])
        self.assertNotIn("equal", near_ask.text[edge])
        near_model = insights.build_catalog(with_elo("0.59712"))  # 0.00253 points under the experimental model
        agreement = pick(near_model, "model_agreement")
        self.assertEqual(agreement.value, "+0.0")
        self.assertIn("less than 0.1 percentage points more than Elo", near_model.text[agreement])
        exact = insights.build_catalog(with_elo("0.55"))
        self.assertIn("is equal to that ask", exact.text[pick(exact, "market_comparison", model="elo", team="CLE")])

    def test_unavailable_experimental_model(self):
        record = replay_record(experimental=None, experimental_issue="gone", frozen=None)
        catalog = insights.build_catalog(record)
        self.assertEqual([c.model for c in catalog.core if c.type == "forecast"], ["elo"])
        self.assertFalse([c for c in catalog.claims if c.type in ("contribution", "model_agreement", "feature")])
        self.assertIn("missing.experimental_unavailable", [n.code for n in catalog.notices])
        self.assertNotIn("contributions_not_causal", [n.code for n in catalog.notices])

    def test_withheld_contributions_fall_back_to_raw_inputs(self):
        home = PILOT.forecast.home_win_probability + Decimal("0.00000001")
        catalog = insights.build_catalog(with_elo(str(MATCHUP.forecast.home_win_probability), pilot_home=str(home)))
        self.assertFalse([c for c in catalog.claims if c.type == "contribution"])
        features = [c for c in catalog.claims if c.type == "feature"]
        self.assertEqual(len(features), 5)
        self.assertEqual(pick(catalog, "feature", input="point_diff_diff_10").value, "+1.9")
        self.assertIn("missing.contribution_check_failed", [n.code for n in catalog.notices])

    def test_unloaded_freeze_withholds_contributions_and_changes_the_catalog(self):
        record = replay_record()
        with patch.object(gc, "reviewed_frozen", return_value=None):
            catalog = insights.build_catalog(record)
        self.assertFalse([c for c in catalog.claims if c.type == "contribution"])
        self.assertTrue([c for c in catalog.claims if c.type == "feature"])
        self.assertIn("withheld.experimental_model_not_loaded", [n.code for n in catalog.notices])
        self.assertNotEqual(catalog.sha256, insights.build_catalog(record).sha256)

    def test_imputed_inputs_are_named_not_explained(self):
        catalog = insights.build_catalog(imputed_record())
        imputed = [c for c in catalog.claims if c.type == "imputed_input"]
        self.assertEqual({c.input for c in imputed}, {"win_rate_diff_10", "point_diff_diff_10"})
        self.assertFalse([c for c in catalog.claims if c.type == "contribution"
                          and c.input in {"win_rate_diff_10", "point_diff_diff_10"}])
        text = catalog.text[imputed[0]]
        self.assertIn("training average", text)
        self.assertIn("Fewer finals than the window", text)

    def test_legacy_observation_row(self):
        row = LegacyObservationTest.rows(self)[0]
        catalog = insights.build_catalog(gc.from_observation(row))
        self.assertEqual({c.model for c in catalog.core if c.type == "forecast"}, {"elo", "experimental"})
        quotes = [c for c in catalog.claims if c.type == "quote"]
        self.assertEqual({c.team for c in quotes}, {"IND", "CLE"})
        self.assertIn("historical only", catalog.text[quotes[0]])
        self.assertFalse([c for c in catalog.claims if c.type in ("market_comparison", "contribution", "feature")])
        self.assertIn("missing.not_in_observation_log", [n.code for n in catalog.notices])


class PostgameTest(unittest.TestCase):
    def setUp(self):
        self.record = replay_record()
        self.final = resolved(self.record)
        self.catalog = insights.build_catalog(self.record, self.final)

    def test_postgame_core_reports_result_picks_and_saved_probabilities(self):
        catalog = self.catalog
        self.assertEqual((catalog.recap_type, catalog.final_sha256), ("postgame", self.final.sha256))
        self.assertEqual([(c.type, c.model) for c in catalog.core],
                         [("final_result", None), ("favorite_result", "elo"), ("favorite_result", "experimental"),
                          ("winner_probability", "elo"), ("winner_probability", "experimental")])
        result = pick(catalog, "final_result")
        self.assertEqual((result.team, result.value), ("IND", "124-107"))
        self.assertIn("IND won", catalog.text[result])
        favorite = pick(catalog, "favorite_result", model="elo")
        self.assertEqual((favorite.team, favorite.value), ("CLE", "incorrect"))
        winner = pick(catalog, "winner_probability", model="elo")
        # The winner's probability is the saved pregame forecast's, at its saved cutoff.
        saved = next(f for f in self.record.envelope["forecasts"] if f["model"] == "elo")
        self.assertEqual(winner.value, f"{Decimal(saved['away_win_probability']) * 100:.1f}")
        self.assertEqual(winner.value, "35.6")
        self.assertIn("2026-12-01 22:54 UTC", catalog.text[winner])
        self.assertEqual(pick(catalog, "brier", model="elo").value, "0.414")
        self.assertFalse([c for c in catalog.claims if c.type in ("contribution", "feature", "market_comparison")])
        self.assertIn("no_outcome_explanation", [n.code for n in catalog.notices])
        for sentence in catalog.text.values():
            for word in ("because", "due to", "caused", "thanks to"):
                self.assertNotIn(word, sentence.lower())

    def test_postgame_generation_and_rejections(self):
        brier = pick(self.catalog, "brier", model="elo")
        insight = insights.generate_insight(self.record, recap_type="postgame", final=self.final,
                                            client=FakeClient(response(brier)))
        self.assertEqual((insight.source, insight.recap_type, insight.final_sha256),
                         ("llm", "postgame", self.final.sha256))
        self.assertEqual([s.claim for s in insight.statements], [*self.catalog.core, brier])
        wrong = dict(claim_dict(pick(self.catalog, "favorite_result", model="elo")), value="correct")
        with self.assertRaises(insights.ResponseRejected) as caught:
            insights.validate_response(self.catalog, response(brier, wrong))
        self.assertEqual(caught.exception.code, "value_mismatch")
        timeout = insights.generate_insight(self.record, recap_type="postgame", final=self.final,
                                            client=FakeClient(GenerationFailure(FailureKind.TIMEOUT, "slow")))
        self.assertEqual((timeout.source, timeout.reason), ("fallback", "timeout"))
        self.assertIn("IND won", timeout.statements[0].text)

    def test_tie_forecast_has_no_pick_to_grade(self):
        record = with_elo("0.5")
        catalog = insights.build_catalog(record, resolved(record))
        graded = pick(catalog, "favorite_result", model="elo")
        self.assertEqual((graded.team, graded.value), (None, "no_favorite"))
        self.assertIn("no favorite", catalog.text[graded])

    def test_missing_or_ambiguous_final_gives_no_recap(self):
        client = FakeClient(response())
        insight = insights.generate_insight(self.record, recap_type="postgame", final=None, client=client)
        self.assertEqual((insight.source, insight.reason, insight.statements), ("unavailable", "final_not_available", ()))
        self.assertEqual(client.calls, [])
        self.assertIn("final", insight.reason_text.lower())
        ambiguous = insights.generate_insight(self.record, recap_type="postgame", final_reason="final_ambiguous")
        self.assertEqual((ambiguous.source, ambiguous.reason), ("unavailable", "final_ambiguous"))
        _, reason = gc.resolve_final(self.record, [])  # MM-AI-002's own code passes through
        self.assertEqual(insights.generate_insight(self.record, recap_type="postgame", final_reason=reason).reason,
                         "final_not_available")

    def test_final_from_another_snapshot_is_refused(self):
        other = replay_record(recorded_at=GAME.tipoff + timedelta(days=6))
        self.assertNotEqual(other.sha256, self.record.sha256)
        with self.assertRaises(insights.InsightError):
            insights.build_catalog(other, self.final)
        with self.assertRaises(insights.InsightError):
            insights.build_catalog(self.record, synthetic_final())  # a Game, not a final record

    def test_postgame_prompt_carries_result_but_pregame_prompt_never_does(self):
        _, user = insights.build_prompt(self.catalog)
        self.assertIn("IND 124", user.replace("(IND) ", "IND "))
        self.assertIn("Recap type: postgame", user)
        _, pregame_user = insights.build_prompt(insights.build_catalog(self.record))
        self.assertNotIn("124", pregame_user)


class CliTest(unittest.TestCase):
    def test_insight_command_offline(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "ctx"
            base = ("--game", GAME.game_id, "--mode", "replay", "--context-dir", str(root))
            self.assertEqual(run("snapshot", "--replay", "--log", str(Path(directory) / "obs.csv"),
                                 "--context-dir", str(root))[0], 0)
            code, out, _ = run("insight", *base)
            self.assertEqual(code, 0)
            self.assertIn("pregame insight", out)
            self.assertIn("fallback", out)
            self.assertIn("64.4% chance", out)
            code, out, _ = run("insight", *base, "--postgame")
            self.assertEqual(code, 0)
            self.assertIn("unavailable", out)
            self.assertIn("No verified NBA final", out)
            self.assertEqual(run("context", *base, "--schedule-file", str(RESULTS))[0], 0)
            with patch.dict("os.environ", {"MARKETMIND_LLM_ENABLED": "false"}):
                code, out, _ = run("insight", *base, "--postgame", "--llm")
            self.assertEqual(code, 0)
            self.assertIn("IND won", out)
            self.assertIn("turned off", out)  # --llm respects the switch; nothing is sent


class CacheKeyTest(unittest.TestCase):
    def test_key_changes_with_every_input(self):
        base = dict(evidence_sha256="a" * 64, recap_type="pregame", final_sha256=None, catalog_sha256="d" * 64,
                    model="qwen3.5:9b@d63f")
        key = insights.cache_key(**base)
        self.assertEqual(key, insights.cache_key(**base))
        for change in ({"evidence_sha256": "b" * 64}, {"recap_type": "postgame", "final_sha256": "c" * 64},
                       {"catalog_sha256": "e" * 64}, {"model": "qwen3.5:9b@other"},
                       {"model": insights.DETERMINISTIC_MODEL}):
            self.assertNotEqual(key, insights.cache_key(**{**base, **change}))
        with patch.object(insights, "PROMPT_VERSION", "mm-ai-003.prompt.v999"):
            self.assertNotEqual(key, insights.cache_key(**base))
        with self.assertRaises(insights.InsightError):
            insights.cache_key(**{**base, "recap_type": "postgame"})  # postgame needs its final hash
        with self.assertRaises(insights.InsightError):
            insights.cache_key(**{**base, "catalog_sha256": ""})

    def test_catalog_hash_covers_notices(self):
        record = replay_record()
        before = insights.build_catalog(record)
        with patch.dict(gc.REASONS, {"elo_ratings_not_captured": "Reworded."}):
            after = insights.build_catalog(record)
        self.assertEqual(before.claims, after.claims)  # only a notice changed
        self.assertNotEqual(before.sha256, after.sha256)


if __name__ == "__main__":
    unittest.main()
