"""Offline acceptance checks for the Phase 1.5 quality report."""

from contextlib import redirect_stdout
from dataclasses import replace
from datetime import timedelta
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from marketmind_dashboard import dashboard_insights, game_context, insight_qa, insights


class QualityReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch("marketmind_dashboard.local_llm.http_transport",
                   side_effect=AssertionError("offline QA attempted Ollama HTTP")):
            cls.report = insight_qa.run_qa()

    def test_sample_and_adverse_dispositions(self):
        report = self.report
        self.assertTrue(report["passed"])
        self.assertEqual(report["counts"]["sample_size"], 8)
        for case in report["sample"]:
            with self.subTest(case=case["name"]):
                self.assertEqual(case["model"]["source"], "llm")
                self.assertEqual(case["template"]["source"], "fallback")
                self.assertLessEqual(case["model"]["statement_count"], case["template"]["statement_count"])
                self.assertTrue(all(f["supported"] for f in case["model"]["findings"]))
        outcomes = {case["name"]: case["outcome"] for case in report["adverse"]}
        self.assertTrue(set(outcomes.values()) <= {"rejected", "fallback", "abstained", "blocked", "cache_verified"})
        self.assertEqual(outcomes["cached final observed in the future"], "abstained")
        self.assertEqual(outcomes["wrong YES contract"], "rejected")
        late_input = next(case for case in report["adverse"] if case["name"] == "late input")
        self.assertEqual(late_input["outcome"], "rejected")
        self.assertEqual(late_input["reason"], "NBA history was observed after the forecast cutoff")
        self.assertEqual(outcomes["timeout"], "fallback")
        self.assertEqual(outcomes["second display rerun"], "cache_verified")

    def test_report_denominators(self):
        report = self.report
        counts = report["counts"]
        runs = [case[path] for case in report["sample"] for path in ("model", "template")]
        runs += [case["run"] for case in report["adverse"] if case["run"] is not None]
        self.assertEqual(counts["statements_checked"], sum(run["statement_count"] for run in runs))
        self.assertEqual(counts["supported"] + counts["unsupported"], counts["statements_checked"])
        self.assertEqual((counts["unsupported"], counts["other_failures"]), (0, 0))
        self.assertEqual(counts["fallbacks"], sum(run["source"] == "fallback" for run in runs))
        self.assertEqual(counts["sample_runs"], 2 * counts["sample_size"])
        self.assertEqual(counts["adverse_cases"], sum(counts[key] for key in (
            "rejections", "adverse_fallback_dispositions", "abstentions", "blocked",
            "cache_verified", "adverse_accepted")))
        cache_cases = [case for case in report["adverse"] if case["cache"] is not None]
        self.assertEqual(counts["cache_hits"] + counts["cache_misses"], len(cache_cases))
        self.assertEqual((counts["cache_hits"], counts["cache_misses"]), (2, 3))
        self.assertEqual((counts["blocked"], counts["cache_verified"]), (6, 5))
        self.assertTrue(all(case["outcome"] == "cache_verified" for case in cache_cases))
        self.assertTrue(all(run["latency_seconds"] >= 0 for run in runs))

    def test_readability_math(self):
        elo = insights.Claim("market_comparison", (), model="elo", team="CLE")
        logistic = replace(elo, model="experimental")
        missing = replace(elo, team="IND")
        first = insights.Statement(elo, "Cats nap. Dogs run.")
        second = insights.Statement(logistic, "Don't stop at 2.5.")
        result = insight_qa.readability_metrics(
            [first, second, first], [elo], [logistic, missing])
        # 4 + 5 + 4 words, 2 + 1 + 2 sentences, 4 + 3 + 4 vowel groups.
        self.assertEqual((result["statement_count"], result["word_count"],
                          result["sentence_count"], result["syllable_count"]), (3, 13, 5, 11))
        self.assertAlmostEqual(result["reading_seconds"], 3.9)
        self.assertAlmostEqual(result["flesch"], 132.6113846153846)
        self.assertEqual(result["core"], {"included": 1, "available": 1, "ratio": 1.0})
        self.assertEqual(result["extra"], {"included": 1, "available": 2, "ratio": 0.5})
        self.assertAlmostEqual(result["redundancy"], 1 / 3)

    def test_readability_summary_is_paired(self):
        rows = self.report["sample"]
        comparison = self.report["readability"]
        ratios = [row["model"]["word_count"] / row["template"]["word_count"] for row in rows]
        self.assertEqual(comparison["paired_cases"], 8)
        self.assertEqual([row["length_ratio"] for row in rows], ratios)
        stats = comparison["length_ratio"]
        self.assertEqual((stats["cases"], stats["min"], stats["max"]), (8, min(ratios), max(ratios)))
        self.assertAlmostEqual(stats["mean"], sum(ratios) / 8)

    def test_json_stdout_and_out_file(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(insight_qa.main(["--json"]), 0)
        self.assertTrue(json.loads(output.getvalue())["passed"])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "qa.json"
            self.assertEqual(insight_qa.main(["--json", "--out", str(path)]), 0)
            self.assertEqual(json.loads(path.read_text())["versions"], self.report["versions"])

    def test_unsupported_output_returns_failure(self):
        generate = insights.generate_insight

        def tamper(*args, **kwargs):
            insight = generate(*args, **kwargs)
            if insight.source != "llm":
                return insight
            first, *rest = insight.statements
            return replace(insight, statements=(replace(first, text=first.text + " 999%."), *rest))

        output = io.StringIO()
        with patch.object(insights, "generate_insight", side_effect=tamper), redirect_stdout(output):
            self.assertEqual(insight_qa.main(["--json"]), 1)
        report = json.loads(output.getvalue())
        self.assertGreater(report["counts"]["unsupported"], 0)
        table, separator, failures = insight_qa.render_markdown(report).partition("\n\n- Unsupported in ")
        self.assertTrue(separator)
        self.assertTrue(table.endswith("|"))
        self.assertIn("999%", failures)


class IndependentCheckerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = insight_qa.Fixtures()
        cls.snapshot = cls.fixtures.snapshot()
        cls.insight = insights.generate_insight(cls.snapshot)

    def test_rejects_tampered_number_sign_team_or_evidence(self):
        forecast = next(s for s in self.insight.statements if s.claim.type == "forecast")
        contribution = next(s for s in self.insight.statements if s.claim.type == "contribution")
        market = next(s for s in self.insight.statements if s.claim.type == "market_comparison")
        mutations = {
            "number": replace(forecast, text=forecast.text.replace(forecast.claim.value + "%", "99.9%")),
            "sign": replace(market, text=market.text.replace("above", "below") if "above" in market.text
                            else market.text.replace("below", "above")),
            "team name": replace(forecast, text=forecast.text.replace("Cleveland Cavaliers", "Boston Celtics")),
            "team code": replace(contribution, text=contribution.text.replace(
                "toward " + contribution.claim.team, "toward BOS")),
            "unknown evidence": replace(forecast, claim=replace(forecast.claim, evidence=("inexistent.id",))),
            "missing evidence": replace(forecast, claim=replace(forecast.claim, evidence=())),
            "irrelevant evidence": replace(forecast, claim=replace(forecast.claim, evidence=("game",))),
        }
        for name, statement in mutations.items():
            with self.subTest(name=name):
                candidate = replace(self.insight, statements=(statement,))
                with patch.object(insights, "build_catalog", side_effect=AssertionError("checker used catalog")):
                    findings = insight_qa.check_insight(candidate, self.snapshot)
                check = next(f for f in findings if f.kind == "statement")
                self.assertFalse(check.supported, statement)
                self.assertTrue(check.reason)

    def test_notice_must_match_provenance_and_missing_reason(self):
        notices = tuple(replace(notice, text="Live prospective forecast") if notice.code == "historical_backtest"
                        else notice for notice in self.insight.notices)
        findings = insight_qa.check_insight(replace(self.insight, notices=notices), self.snapshot)
        self.assertTrue(any(f.kind == "notice" and not f.supported for f in findings))

    def test_postgame_calculations_cite_raw_saved_forecast(self):
        final, _ = game_context.resolve_final(self.snapshot, self.fixtures.games, now=self.fixtures.final_time)
        recap = insights.generate_insight(self.snapshot, recap_type="postgame", final=final)
        graded = [s for s in recap.statements if s.claim.type in ("brier", "winner_probability")]
        self.assertEqual(len(graded), 4)
        for statement in graded:
            self.assertIn(f"forecast.{statement.claim.model}", statement.claim.evidence)
        tampered = next(s for s in graded if s.claim.type == "brier")
        claim = replace(tampered.claim, value="0.999")
        changed = replace(tampered, claim=claim, text=tampered.text.replace(tampered.claim.value, claim.value))
        altered = replace(recap, statements=(changed,))
        self.assertFalse(insight_qa.check_insight(altered, self.snapshot, final)[0].supported)

    def test_recap_withholds_previously_saved_future_final(self):
        fixture = self.fixtures
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = dashboard_insights.InsightStore(root / "cache")
            game_context.save_snapshot(root, self.snapshot)
            args = dict(context_root=root, store=store, game_id=self.snapshot.game_id, mode="replay",
                        client=insight_qa.ScriptedClient())
            recap = dashboard_insights.generate_recap_now(**args, games=fixture.games, now=fixture.final_time)
            self.assertEqual(recap.insight.source, "llm")
            before = fixture.result.source.observed_at - timedelta(seconds=1)
            withheld = dashboard_insights.generate_recap_now(**args, games=[], now=before)
            self.assertEqual(withheld.final_reason, "final_observed_in_future")
            self.assertIsNone(withheld.final)
            self.assertIsNone(withheld.insight)
            self.assertEqual(args["client"].generate_calls, 1)
