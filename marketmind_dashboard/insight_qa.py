"""Offline Phase 1.5 QA over the bundled Dec 1 replay and declared variants.

The checker deliberately owns its arithmetic and sentence expectations. It
does not use the catalog, renderer, response validator, or cached result math.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import re
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from . import dashboard_insights as dashboard
from . import experimental, game_context as context, insights, local_llm, nba, replay
from .models import NBA_IN_PROGRESS, Source


def _rounded(value, places):
    return str(value.quantize(Decimal(places), rounding=ROUND_HALF_UP))


def _time(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _points(delta, higher, lower):
    if delta == 0:
        return "0.0", None
    magnitude = _rounded(abs(delta), "0.1")
    signed = ("+" if delta > 0 else "-") + magnitude
    display = "less than 0.1" if magnitude == "0.0" else magnitude
    return signed, f"{display} percentage points {higher if delta > 0 else lower}"


def _ids(node):
    if isinstance(node, dict):
        if "id" in node:
            yield node["id"]
        for value in node.values():
            yield from _ids(value)
    elif isinstance(node, list):
        for value in node:
            yield from _ids(value)


@dataclass(frozen=True)
class Finding:
    kind: str
    text: str
    supported: bool
    reason: str | None = None


class ClaimChecker:
    """Trace typed claims to exact envelope rows and verify their visible prose.

    A runtime freeze outage is external to the saved evidence. Pass its
    independently known reason when checking a run with the freeze unavailable.
    """

    def __init__(self, snapshot, final=None, *, contribution_withheld_reason=None):
        self.body = snapshot.envelope
        self.final = final.envelope if final is not None else None
        self.snapshot_hash = snapshot.sha256
        self.final_hash = final.sha256 if final is not None else None
        self.ids = set(_ids(self.body)) | set(_ids(self.final))
        self.home = self.body["game"]["home"]["code"]
        self.away = self.body["game"]["away"]["code"]
        self.teams = {self.body["game"][side]["code"]: self.body["game"][side]["name"]
                      for side in ("home", "away")}
        self.forecasts = {row["model"]: row for row in self.body["forecasts"]}
        self.withheld = contribution_withheld_reason

    def _p(self, model, team):
        side = "home" if team == self.home else "away"
        return Decimal(self.forecasts[model][f"{side}_win_probability"])

    def _pick(self, model):
        home_p = self._p(model, self.home)
        if home_p == Decimal("0.5"):
            return None
        return self.home if home_p > Decimal("0.5") else self.away

    def _team(self, code):
        return f"{self.teams[code]} ({code})"

    def _forecast(self, claim):
        row = self.forecasts[claim.model]
        subject = "Elo" if claim.model == "elo" else "The experimental model"
        pick = self._pick(claim.model)
        cutoff = _time(row["cutoff"])
        percent = _rounded(100 * self._p(claim.model, pick or self.home), "0.1")
        if pick is None:
            text = f"{subject} rated the game even, {percent}% for each team, as of its {cutoff} cutoff."
        else:
            other = self.away if pick == self.home else self.home
            text = (f"{subject} gave the {self._team(pick)} a {percent}% chance to beat "
                    f"the {self._team(other)}, as of its {cutoff} cutoff.")
        return text, [row["id"]], pick, percent, "percent"

    def _agreement(self):
        elo, experimental_pick = self._pick("elo"), self._pick("experimental")
        team = elo if elo == experimental_pick and elo else self.home
        difference = (self._p("experimental", team) - self._p("elo", team)) * 100
        value, phrase = _points(difference, "more", "less")
        compare = (f"{phrase} than Elo" if phrase else "the same probability as Elo")
        if elo == experimental_pick:
            start = f"Both models favored {team}" if elo else "Both models rated the game even"
        else:
            elo_lean = f"favored {elo}" if elo else "rated the game even"
            exp_lean = f"favored {experimental_pick}" if experimental_pick else "rated the game even"
            start = f"The models disagreed: Elo {elo_lean} and the experimental model {exp_lean}"
        text = f"{start}; the experimental model gave {team} {compare}."
        return text, [self.body["model_gap"]["id"], *(row["id"] for row in self.forecasts.values())], team, value, "percentage_points"

    def _input(self, claim):
        feature = next(row for row in self.body["features"] if row["input"] == claim.input)
        label, unit = feature["label"], feature["unit"]
        ids = [feature["id"]]
        if claim.model != "experimental":
            raise ValueError("input claims require the experimental model")
        if claim.type == "imputed_input":
            if not feature["imputed"] or feature["available"] or feature["value"] is not None:
                raise ValueError("the input was not imputed")
            reason = context.REASONS.get(feature["missing_reason"])
            why = f" {reason}" if reason else ""
            text = f"{label} was unavailable.{why} The experimental model used the training average for this input."
            return text, ids, None, None, None
        if not feature["available"] or feature["imputed"]:
            raise ValueError("input is unavailable")
        precision, suffix = {"points_per_game": (1, " points per game"),
                             "win_rate_fraction": (2, " as a fraction of games"),
                             "home_log_odds": (3, "")}[unit]
        raw = format(feature["value"], f"+.{precision}f")
        shown = raw + suffix
        if claim.type == "feature":
            return f"{label} was {shown} at the experimental model's cutoff.", ids, None, raw, unit
        if self.withheld:
            raise ValueError("contributions were withheld")
        term = next(row for row in self.body["contributions"]["items"] if row["input"] == claim.input)
        amount = term["standardized_value"] * term["coefficient"]
        if term["imputed"] or amount != term["home_log_odds"]:
            raise ValueError("the contribution does not follow from its coefficient and standardized input")
        value = f"{amount:+.3f}"
        team = self.home if amount > 0 else self.away if amount < 0 else None
        if team is None:
            effect = "it contributed 0 home log-odds"
        else:
            magnitude = "less than 0.001" if abs(amount) < 0.0005 else f"{abs(amount):.3f}"
            effect = f"it moved the forecast toward {team} by {magnitude} home log-odds"
        text = f"{label} was {shown}; in the experimental model, compared with the training average, {effect}."
        return text, [*ids, term["id"]], team, value, "home_log_odds"

    def _market(self, claim):
        team = claim.team
        if team not in self.teams:
            raise ValueError("YES team is outside this matchup")
        quote = next(row for row in self.body["quotes"] if row["team"] == team)
        ask = quote["ask_cents"]
        text = f"The {team} YES ask was {ask} cents."
        if claim.type == "quote":
            if not quote["comparable"]:
                why = context.REASONS[quote["reason"]]
                text = (f"A {team} YES ask of {ask} cents was observed but is historical only and not compared with "
                        f"the forecasts. {why}")
            return text, [quote["id"]], team, ask, "cents"
        row = self.forecasts[claim.model]
        edge = next(edge for edge in self.body["edges"] if (edge["model"], edge["team"]) == (claim.model, team))
        seen = datetime.fromisoformat(quote["observed_at"])
        decision = datetime.fromisoformat(self.body["decision_time"])
        cutoff = datetime.fromisoformat(row["cutoff"])
        tipoff = datetime.fromisoformat(self.body["game"]["tipoff"])
        window = timedelta(seconds=120)
        if (not quote["comparable"] or quote["status"] != "active"
                or not seen <= decision < tipoff or decision - seen > window or abs(cutoff - seen) > window
                or not 0 < Decimal(ask) <= 100):
            raise ValueError("the saved ask is ineligible for comparison")
        probability = self._p(claim.model, team) * 100
        value, phrase = _points(probability - Decimal(ask), "above", "below")
        relation = f"{phrase} that ask" if phrase else "equal to that ask"
        owner = "Elo's" if claim.model == "elo" else "The experimental model's"
        text += f" {owner} {_rounded(probability, '0.1')}% for {team} is {relation}, before fees and slippage."
        return text, [quote["id"], row["id"], edge["id"]], team, value, "percentage_points"

    def _postgame(self, claim):
        result = self.final["final"]
        home_score, away_score = result["home_score"], result["away_score"]
        if home_score == away_score:
            raise ValueError("a tied score cannot determine an NBA winner")
        winner = self.home if home_score > away_score else self.away
        ids = [result["id"]]
        if claim.type == "final_result":
            text = f"Final: {self._team(self.away)} {away_score}, {self._team(self.home)} {home_score}. {winner} won."
            return text, [*ids, self.body["game"]["id"]], winner, f"{max(home_score, away_score)}-{min(home_score, away_score)}", "points"
        row = self.forecasts[claim.model]
        grade = next(row for row in self.final["results"] if row["model"] == claim.model)
        ids.append(grade["id"])
        subject = "Elo" if claim.model == "elo" else "The experimental model"
        owner = "Elo's" if claim.model == "elo" else "The experimental model's"
        if claim.type == "favorite_result":
            pick = self._pick(claim.model)
            if pick is None:
                text = f"{subject} had no favorite (exactly 50%), so there is no pick to grade."
                value = "no_favorite"
            else:
                correct = pick == winner
                text = f"{owner} saved pick, {pick}, {'won' if correct else 'did not win'}."
                value = "correct" if correct else "incorrect"
            return text, [*ids, row["id"]], pick, value, None
        if claim.type == "winner_probability":
            value = _rounded(100 * self._p(claim.model, winner), "0.1")
            text = (f"{subject} had given the winner, {winner}, a {value}% chance "
                    f"as of its {_time(row['cutoff'])} cutoff.")
            return text, [*ids, row["id"]], winner, value, "percent"
        value = _rounded((self._p(claim.model, self.home) - int(winner == self.home)) ** 2, "0.001")
        text = (f"{owner} Brier error for this game was {value} (0 is perfect and 1 is the worst possible; "
                "one game says nothing about accuracy).")
        return text, [*ids, row["id"]], None, value, "brier"

    def _check_statement(self, statement):
        claim = statement.claim
        unknown = set(claim.evidence) - self.ids
        if unknown:
            raise ValueError(f"unknown evidence IDs: {', '.join(sorted(unknown))}")
        if claim.type == "forecast":
            expected = self._forecast(claim)
        elif claim.type == "model_agreement":
            expected = self._agreement()
        elif claim.type in ("imputed_input", "feature", "contribution") and self.final is None:
            expected = self._input(claim)
        elif claim.type in ("quote", "market_comparison") and self.final is None:
            expected = self._market(claim)
        elif claim.type in ("final_result", "favorite_result", "winner_probability", "brier") and self.final is not None:
            expected = self._postgame(claim)
        else:
            raise ValueError("unsupported claim type for this envelope")
        text, ids, team, value, unit = expected
        if sorted(claim.evidence) != sorted(ids):
            raise ValueError(f"evidence must identify the supporting rows: {', '.join(sorted(ids))}")
        if (claim.team, claim.value, claim.unit) != (team, value, unit):
            raise ValueError(f"expected team, value and unit {(team, value, unit)}")
        if statement.text != text:
            raise ValueError(f"sentence differs from the evidence-backed wording: {text}")

    def _notices(self):
        """Derive the full set, including missing labels that must be visible."""
        game = self.body["game"]
        if self.body["provenance"] == "prospective_pregame" and self.body["prospective"]:
            saved, tipoff = self.body["recorded_at"], game["tipoff"]
            if self.body["mode"] == "live" and datetime.fromisoformat(saved) < datetime.fromisoformat(tipoff):
                yield "saved_pregame", (game["id"],), f"Pregame forecast saved at {_time(saved)}, before tipoff at {_time(tipoff)}."
        elif self.body["provenance"] == "historical_backtest" and not self.body["prospective"] and self.body["mode"] == "replay":
            yield "historical_backtest", (game["id"],), (
                "Replay: a labeled historical backtest from saved data, not a prospective forecast.")
        if "experimental" in self.forecasts:
            yield "experimental_model", (self.forecasts["experimental"]["id"],), (
                "The experimental model (MM-902 logistic) missed its calibration gate on the 2025-26 holdout, "
                "so it stays experimental.")
        block = self.body["contributions"]
        if self.final is None and block and not self.withheld and any(not term["imputed"] for term in block["items"]):
            yield "contributions_not_causal", (self.body["contributions"]["id"],), (
                "Input contributions are signed home log-odds inside the experimental model, not causal effects "
                "or percentage-point changes.")
        if self.final is None and self.body["quotes"]:
            yield "market_not_advice", (self.body["market"]["id"],), (
                "YES asks are market prices in cents, not probabilities. Differences are before fees and slippage "
                "and are not trading advice.")
        for row in self.body["missing"]:
            reason = context.REASONS[row["reason"]]
            prefix = row["field"].removeprefix("quote.") + ": " if row["field"].startswith("quote.") else ""
            yield f"missing.{row['reason']}", (row["id"],), prefix + reason
        if self.withheld and self.body["contributions"] is not None:
            yield f"withheld.{self.withheld}", (self.body["contributions"]["id"],), context.REASONS[self.withheld]
        if self.final is not None:
            yield "no_outcome_explanation", (self.final["final"]["id"],), (
                "This recap compares the result with the saved pregame forecast. It does not say why "
                "the game ended as it did.")

    def check(self, insight):
        findings = []
        expected_type = "postgame" if self.final else "pregame"
        if (insight.evidence_sha256, insight.final_sha256, insight.recap_type) != (
                self.snapshot_hash, self.final_hash, expected_type):
            findings.append(Finding("binding", expected_type, False, "insight does not name these envelopes"))
        if self.final and (self.final["pregame_sha256"], self.final["game_id"], self.final["mode"]) != (
                self.snapshot_hash, self.body["game"]["game_id"], self.body["mode"]):
            findings.append(Finding("binding", expected_type, False, "final does not belong to this snapshot"))
        for statement in insight.statements:
            try:
                self._check_statement(statement)
            except (ValueError, KeyError, StopIteration, TypeError) as exc:
                findings.append(Finding("statement", statement.text, False, str(exc) or "supporting row missing"))
            else:
                findings.append(Finding("statement", statement.text, True))
        expected = set(self._notices())
        for notice in insight.notices:
            key = (notice.code, tuple(sorted(notice.evidence)), notice.text)
            supported = set(notice.evidence) <= self.ids and key in expected
            findings.append(Finding("notice", notice.text, supported,
                                    None if supported else "notice does not match the provenance or missing evidence"))
            expected.discard(key)
        for code, _, text in sorted(expected):
            findings.append(Finding("missing_notice", text, False, f"required notice absent: {code}"))
        return findings


def check_insight(insight, snapshot, final=None, *, contribution_withheld_reason=None):
    return ClaimChecker(snapshot, final, contribution_withheld_reason=contribution_withheld_reason).check(insight)


class Fixtures:
    """Public replay plus synthetic variants, with a fixed clock for each path."""

    def __init__(self):
        self.matchup, history, self.decision = replay.load_replay_bundle(
            replay.DEFAULT_SNAPSHOT, history_path=replay.DEFAULT_HISTORY)
        self.game = self.matchup.game
        self.cutoff = self.matchup.forecast.cutoff
        self.replay_time = self.game.tipoff + timedelta(days=5)
        self.live_time = self.cutoff + timedelta(seconds=1)
        self.frozen, issue = experimental.configured_model({})
        if self.frozen is None:
            raise RuntimeError(f"bundled experimental model unavailable: {issue}")
        self.pilot, issue = experimental.for_game(
            self.frozen, self.game, history, self.matchup.forecast, backtest=True)
        if self.pilot is None:
            raise RuntimeError(f"bundled experimental forecast unavailable: {issue}")
        result_path = replay.DEFAULT_SNAPSHOT.with_name("nba-results-2026-12-01.json")
        self.games = nba.load_saved_schedule(result_path).games
        self.result = next(game for game in self.games if game.game_id == self.game.game_id)
        self.final_time = self.result.source.observed_at + timedelta(seconds=1)
        source = Source(self.matchup.forecast.source.url, self.cutoff - timedelta(minutes=1))
        self.live_matchup = replace(self.matchup, forecast=replace(self.matchup.forecast, source=source))
        self.live_pilot = replace(self.pilot, forecast=replace(self.pilot.forecast, source=source))

    def snapshot(self, **changes):
        arguments = dict(matchup=self.matchup, mode="replay", recorded_at=self.replay_time,
                         experimental=self.pilot, frozen=self.frozen, decision_time=self.decision[0])
        return context.build_pregame(**(arguments | changes))

    @staticmethod
    def probability(forecast, home):
        p = Decimal(home)
        return replace(forecast, home_win_probability=p, away_win_probability=1 - p)

    def sample(self):
        base = self.snapshot()
        final, reason = context.resolve_final(base, self.games, now=self.final_time)
        if final is None:
            raise RuntimeError(f"bundled final unavailable: {reason}")
        disagreement = replace(self.matchup, forecast=self.probability(self.matchup.forecast, "0.35"))
        tied = replace(self.matchup, forecast=self.probability(self.matchup.forecast, "0.5"))
        tied_pilot = replace(self.pilot, forecast=self.probability(self.pilot.forecast, "0.5"))
        missing = {"win_rate_diff_10": "insufficient_history", "point_diff_diff_10": "insufficient_history"}
        values = self.pilot.values | dict.fromkeys(missing)
        home = f"{self.frozen.model.predict([values[key] for key in experimental.INPUTS]):.8f}"
        imputed = replace(self.pilot, values=values, missing=missing,
                          forecast=self.probability(self.pilot.forecast, home))
        return [
            ("replay pregame IND at CLE", base, None),
            ("replay final IND at CLE", base, final),
            ("live-shifted pregame", self.snapshot(matchup=self.live_matchup, experimental=self.live_pilot,
                                                 mode="live", recorded_at=self.live_time), None),
            ("model disagreement", self.snapshot(matchup=disagreement), None),
            ("exact tie", self.snapshot(matchup=tied, experimental=tied_pilot), None),
            ("experimental forecast missing", self.snapshot(experimental=None), None),
            ("contributions withheld", self.snapshot(frozen=None), None),
            ("imputed inputs", self.snapshot(experimental=imputed), None),
        ]


class ScriptedClient:
    """Select offered claims or inject a fault through an offline Ollama transport."""

    def __init__(self, transform=lambda claims: claims[:2], *, missing=False):
        self.config = local_llm.LocalLLMConfig(enabled=True)
        self.generate_calls = 0
        self.requests = []
        self.transform = transform
        self.missing = missing
        self.client = local_llm.OllamaClient(self.config, transport=self._transport)

    def _transport(self, request):
        self.requests.append(request.path)
        if request.path == "/api/tags":
            body = {"models": [] if self.missing else [{"name": self.config.model, "digest": "a" * 64}]}
        elif request.path == "/api/chat":
            prompt = json.loads(request.body)["messages"][-1]["content"]
            claims = [json.loads(line.split(". ", 1)[1]) for line in prompt.splitlines()
                      if re.match(r"^\d+\. \{", line)]
            response = self.transform(claims)
            content = response if isinstance(response, str) else json.dumps(
                response if isinstance(response, dict) else
                {"schema_version": insights.RESPONSE_SCHEMA_VERSION, "claims": response})
            body = {"done": True, "done_reason": "stop", "model": self.config.model,
                    "message": {"role": "assistant", "content": content}}
        else:
            raise AssertionError(f"unexpected offline request: {request.path}")
        return local_llm.HttpResponse(200, json.dumps(body).encode())

    def installed_models(self):
        return self.client.installed_models()

    def generate(self, *args, **kwargs):
        self.generate_calls += 1
        return self.client.generate(*args, **kwargs)


def _timed(action):
    started = perf_counter()
    result = action()
    return result, perf_counter() - started


WORDS = re.compile(r"\b[\w']+\b")
SENTENCE_END = re.compile(r"[.!?]+(?=\s|$)")
VOWEL_GROUP = re.compile(r"[aeiouy]+", re.IGNORECASE)
READING_WPM = 200
READABILITY_METHOD = (
    "Count words with the regex `\\b[\\w']+\\b` on statement text and estimate reading time at 200 wpm. "
    "Exclude notices. The length ratio divides model words by template words. Flesch Reading Ease is "
    "206.835 − 1.015 × (words / sentences) − 84.6 × (syllables / words). Count sentence endings "
    "from punctuation before whitespace or end of text, with at least one sentence per nonempty statement. "
    "Approximate syllables by counting case-insensitive vowel groups [aeiouy] within each word. "
    "Coverage counts distinct included core and optional slots against their respective catalog totals. "
    "Redundancy is (statements − unique slots) / statements, keyed by claim type, model, team and input."
)
READABILITY_LIMITATIONS = (
    "Tiny sample, one local model, and no human-subject data. The wording is identical for shared statements. "
    "Only selection, length and order differ. Flesch is a surface proxy whose score here moves only with "
    "which sentences are kept. These results establish neither statistical significance nor better "
    "comprehension or clearer LLM prose."
)


def _slot(claim):
    return claim.type, claim.model, claim.team, claim.input


def readability_metrics(statements, core, optional):
    words = [word for statement in statements for word in WORDS.findall(statement.text)]
    sentences = sum(max(1, len(SENTENCE_END.findall(s.text))) for s in statements if s.text.strip())
    syllables = sum(len(VOWEL_GROUP.findall(word)) for word in words)
    n, w = len(statements), len(words)
    slots = {_slot(s.claim) for s in statements}

    def coverage(claims):
        available = set(map(_slot, claims))
        included = len(slots & available)
        return {"included": included, "available": len(available),
                "ratio": included / len(available) if available else None}

    return {
        "statement_count": n, "word_count": w, "sentence_count": sentences, "syllable_count": syllables,
        "reading_seconds": 60 * w / READING_WPM,
        "flesch": 206.835 - 1.015 * (w / sentences) - 84.6 * (syllables / w) if w else None,
        "core": coverage(core), "extra": coverage(optional),
        "redundancy": (n - len(slots)) / n if n else None,
    }


def _readability_values(run):
    metrics = run["readability"]
    return (metrics["statement_count"], metrics["word_count"], metrics["reading_seconds"],
            metrics["flesch"], metrics["core"]["ratio"], metrics["extra"]["ratio"], metrics["redundancy"])


READABILITY_COLUMNS = ("Statements", "Words", "Seconds", "Flesch", "Core", "Extra", "Redundancy")
READABILITY_KEYS = ("statement_count", "word_count", "reading_seconds", "flesch",
                    "core_coverage", "extra_coverage", "redundancy")


def _add_readability_summary(report):
    def summarize(values):
        defined = [value for value in values if value is not None]
        return {"cases": len(defined), "mean": mean(defined) if defined else None,
                "min": min(defined) if defined else None, "max": max(defined) if defined else None}

    # Compare paired cases with accepted selections only. Fallback runs still
    # have output metrics, but are not evidence about model selection.
    paired = []
    for row in report["sample"]:
        template_words = row["template"]["readability"]["word_count"]
        row["length_ratio"] = None
        if row["model"]["source"] == "llm" and template_words:
            row["length_ratio"] = row["model"]["readability"]["word_count"] / template_words
            paired.append(row)
    report["readability"] = {
        "reading_wpm": READING_WPM, "method": READABILITY_METHOD, "limitations": READABILITY_LIMITATIONS,
        "paired_cases": len(paired),
        "summary": {
            path: {key: summarize([_readability_values(row[path])[index] for row in paired])
                   for index, key in enumerate(READABILITY_KEYS)}
            for path in ("model", "template")
        },
        "length_ratio": summarize([row["length_ratio"] for row in paired]),
    }
    return report


def _restore_readability(report):
    """Identify legacy statements against the same versioned fixture catalogs."""
    expected = {"prompt": insights.PROMPT_VERSION, "schema": insights.RESPONSE_SCHEMA_VERSION,
                "insight": insights.INSIGHT_VERSION}
    if report["versions"] != expected:
        raise ValueError("saved report versions do not match this QA harness")
    fixtures = Fixtures()
    with patch.object(context, "reviewed_frozen", return_value=fixtures.frozen):
        sample = fixtures.sample()
        for row, (name, snapshot, final) in zip(report["sample"], sample, strict=True):
            if row["name"] != name:
                raise ValueError(f"saved sample does not match fixture {name}")
            catalog = insights.build_catalog(snapshot, final)
            by_text = {catalog.text[claim]: claim for claim in catalog.claims}
            if len(by_text) != len(catalog.claims):
                raise ValueError(f"ambiguous statement text in fixture {name}")
            for path in ("model", "template"):
                run = row[path]
                texts = [item["text"] for item in run["findings"] if item["kind"] == "statement"]
                claims = [by_text[text] for text in texts]
                selected = [claim.as_response() for claim in claims if claim in catalog.optional]
                if len(claims) != run["statement_count"] or selected != run["optional_claims"]:
                    raise ValueError(f"saved statements or optional claims differ in {name} ({path})")
                statements = [insights.Statement(claim, text) for claim, text in zip(claims, texts)]
                run["readability"] = readability_metrics(statements, catalog.core, catalog.optional)
                run["word_count"] = run["readability"]["word_count"]
    return _add_readability_summary(report)


def _run_summary(insight, snapshot, final, catalog, elapsed, latency_kind):
    findings = check_insight(insight, snapshot, final)
    optional = set(catalog.optional)
    metrics = readability_metrics(insight.statements, catalog.core, catalog.optional)
    return {
        "source": insight.source, "reason": insight.reason,
        "latency_seconds": elapsed, "latency_kind": latency_kind,
        "model_request_latency_seconds": insight.latency_seconds,
        "statement_count": len(insight.statements),
        "word_count": metrics["word_count"], "readability": metrics,
        "optional_claims": [s.claim.as_response() for s in insight.statements if s.claim in optional],
        "findings": [asdict(finding) for finding in findings],
    }


def _adverse(fixtures, root):
    """Run the offline dashboard paths, recording actual disposition and reason."""
    cases = []
    f = fixtures
    snapshot = f.snapshot()
    store = dashboard.InsightStore(root / "insights", clock=lambda: f.replay_time)
    contexts = root / "contexts"

    def record(name, outcome, reason, elapsed, *, passed, cache=None, report=None):
        cases.append({"name": name, "outcome": outcome if passed else "accepted",
                      "reason": reason, "latency_seconds": elapsed, "latency_kind": "mock",
                      "cache": cache, "run": report})

    def generate(client, record=snapshot):
        return dashboard.retry(record, store=store, client=client, now=lambda: f.replay_time)

    def verify_fallback(name, client, expected):
        result, elapsed = _timed(lambda: generate(client))
        insight = result.insight
        summary = _run_summary(insight, snapshot, None, insights.build_catalog(snapshot), elapsed, "mock")
        passed = (insight.source, insight.reason) == ("fallback", expected)
        passed &= client.generate_calls == (0 if client.missing else 1)
        record(name, "rejected" if expected.startswith("rejected.") or expected == "invalid_json" else "fallback",
               insight.reason, elapsed, passed=passed, report=summary)

    def change(field, value):
        def mutate(claims):
            target = next(claim for claim in claims if claim["type"] == "contribution" and claim["team"])
            return [target | {field: value(target[field])}]
        return mutate

    mutations = [
        ("malformed JSON", lambda claims: "{", "invalid_json"),
        ("fabricated claim", change("input", lambda _: "invented_input"), "rejected.unsupported_claim"),
        ("wrong value", change("value", lambda _: "+999.999"), "rejected.value_mismatch"),
        ("wrong sign", change("value", lambda v: ("-" if v.startswith("+") else "+") + v[1:]),
         "rejected.value_mismatch"),
        ("wrong team", change("team", lambda team: f.game.away.code if team == f.game.home.code else f.game.home.code),
         "rejected.team_mismatch"),
        ("unknown evidence ID", change("evidence", lambda _: ["fabricated.evidence"]), "rejected.unknown_evidence_id"),
        ("extra free text", lambda claims: {"schema_version": insights.RESPONSE_SCHEMA_VERSION,
                                           "claims": claims[:1], "text": "An unsupported sentence."},
         "rejected.unexpected_fields"),
        ("duplicate claim", lambda claims: [claims[0], claims[0]], "rejected.duplicate_claim"),
        ("too many claims", lambda claims: claims[:5], "rejected.claim_count"),
    ]
    for name, mutate, expected in mutations:
        verify_fallback(name, ScriptedClient(mutate), expected)

    def timeout(_):
        raise local_llm.TransportTimeout("scripted timeout")

    verify_fallback("timeout", ScriptedClient(timeout), "timeout")
    verify_fallback("configured local model missing", ScriptedClient(missing=True), "model_missing")

    context.save_snapshot(contexts, snapshot)
    guard = ScriptedClient()

    def recap(games, *, game_id=f.game.game_id, now=f.final_time):
        return dashboard.generate_recap_now(context_root=contexts, store=store, game_id=game_id,
                                             mode="replay", games=games, client=guard, now=now)

    other = replace(f.result, game_id="0022600999")
    for name, games, game_id, now, expected in [
        ("wrong-game NBA result", [other], f.game.game_id, f.final_time, "final_not_available"),
        ("missing saved snapshot", f.games, other.game_id, f.final_time, None),
        ("unavailable final", [], f.game.game_id, f.final_time, "final_not_available"),
        ("future final", [f.result], f.game.game_id,
         f.result.source.observed_at - timedelta(seconds=1), "final_observed_in_future"),
    ]:
        outcome, elapsed = _timed(lambda: recap(games, game_id=game_id, now=now))
        passed = outcome.insight is None and outcome.final is None and outcome.final_reason == expected
        if expected is None:
            passed &= outcome.record is None and "No valid saved pregame evidence" in (outcome.message or "")
        record(name, "abstained", outcome.message, elapsed, passed=passed and not guard.requests)

    foreign = replace(f.matchup, game=replace(f.game, game_id=other.game_id), quotes={},
                      forecast=replace(f.matchup.forecast, game_id=other.game_id))
    foreign_snapshot = f.snapshot(matchup=foreign, experimental=None)
    foreign_final, _ = context.resolve_final(foreign_snapshot, [other], now=f.final_time)

    def expect_error(name, action, error, message, outcome):
        started = perf_counter()
        requests = list(guard.requests)
        try:
            action()
        except error as exc:
            record(name, outcome, str(exc), perf_counter() - started, passed=message in str(exc) and guard.requests == requests)
        else:
            record(name, outcome, "expected guard did not raise", perf_counter() - started, passed=False)

    expect_error("cross-game final envelope", lambda: insights.generate_insight(
        snapshot, recap_type="postgame", final=foreign_final, client=guard), insights.InsightError,
        "does not belong to this snapshot", "rejected")

    live = f.snapshot(matchup=f.live_matchup, experimental=f.live_pilot, mode="live", recorded_at=f.live_time)
    forecast = f.live_matchup.forecast
    late_source = replace(forecast.source, observed_at=f.live_time)
    late_matchup = replace(f.live_matchup, forecast=replace(forecast, source=late_source))
    late_pilot = replace(f.live_pilot, forecast=replace(f.live_pilot.forecast, source=late_source))
    expect_error("late input", lambda: f.snapshot(
        matchup=late_matchup, experimental=late_pilot, mode="live", recorded_at=f.live_time),
        context.ContextError, "NBA history was observed after the forecast cutoff", "rejected")

    for name, stamp in [("save at tipoff", f.game.tipoff),
                        ("save after tipoff", f.game.tipoff + timedelta(seconds=1))]:
        expect_error(name, lambda: context.save_snapshot(contexts, live, now=stamp, current_game=f.game),
                     context.ContextError, "at or after tipoff", "blocked")
    started = replace(f.game, status=NBA_IN_PROGRESS, status_text="In Progress")
    expect_error("wrong game at live save", lambda: context.save_snapshot(
        contexts, live, now=f.live_time, current_game=replace(f.game, game_id=other.game_id)),
        context.ContextError, "does not match the snapshot", "blocked")
    outcome, elapsed = _timed(lambda: dashboard.generate_pregame(
        f.live_matchup, mode="live", pilot=(f.live_pilot, None), frozen=f.frozen,
        context_root=contexts, store=store, client=guard, now=lambda: f.live_time, status=lambda: started))
    record("NBA status started", "blocked", outcome.message, elapsed,
           passed=outcome.record is None and outcome.insight is None and not guard.requests
           and "no longer scheduled" in (outcome.message or ""))

    for name, quotes, expected in [
        ("stale quote", {code: replace(quote, observed_at=f.cutoff - timedelta(seconds=121))
                         for code, quote in f.matchup.quotes.items()}, "quote_stale"),
        ("inactive quote", {code: replace(quote, status="closed") for code, quote in f.matchup.quotes.items()},
         "no_active_ask"),
    ]:
        variant = f.snapshot(matchup=replace(f.matchup, quotes=quotes))
        result, elapsed = _timed(lambda: generate(guard, variant))
        body = variant.envelope
        summary = _run_summary(result.insight, variant, None, insights.build_catalog(variant), elapsed, "mock")
        blocked = (not body["edges"] and bool(body["quotes"])
                   and all(not q["comparable"] and q["reason"] == expected for q in body["quotes"])
                   and not any(s.claim.type == "market_comparison" for s in result.insight.statements))
        record(name, "blocked", expected, elapsed, passed=blocked, report=summary)

    store = dashboard.InsightStore(root / "cache-checks", clock=lambda: f.replay_time)
    invalid_quotes = dict(f.matchup.quotes)
    code = f.game.away.code
    invalid_quotes[code] = replace(invalid_quotes[code], ticker=f.matchup.quotes[f.game.home.code].ticker)
    expect_error("wrong YES contract", lambda: f.snapshot(matchup=replace(f.matchup, quotes=invalid_quotes)),
                 context.ContextError, "does not belong", "rejected")

    client = ScriptedClient()
    generated = generate(client)
    identity, _ = dashboard.model_identity(client)
    requests = list(client.requests)

    def display():
        return dashboard.pregame_display(context_root=contexts, store=store, game=f.game,
                                         mode="replay", identity=identity, now=f.replay_time)

    for name in ("cache hit", "second display rerun"):
        shown, elapsed = _timed(display)
        hit = shown.insight is not None and shown.insight == generated.insight and shown.insight.source == "llm"
        record(name, "cache_verified", "cached LLM insight reused without a request", elapsed,
               passed=hit and client.requests == requests, cache="hit" if hit else "miss")
    changed = f.snapshot(recorded_at=f.replay_time + timedelta(seconds=1))
    for name, variant, model in [
        ("evidence cache invalidation", changed, identity),
        ("model cache invalidation", snapshot, identity.split("@")[0] + "@" + "b" * 64),
        ("prompt-version cache invalidation", snapshot, identity),
    ]:
        version = insights.PROMPT_VERSION + ".qa" if name.startswith("prompt") else insights.PROMPT_VERSION
        with patch.object(insights, "PROMPT_VERSION", version):
            found, elapsed = _timed(lambda: dashboard.lookup(store, variant, None, model))
        reason = "lookup missed for changed key" if found is None else f"stale {found.source} insight returned"
        record(name, "cache_verified", reason, elapsed, passed=found is None, cache="miss" if found is None else "hit")
    postgame = recap(f.games)
    earlier = f.result.source.observed_at - timedelta(seconds=1)
    requests = list(guard.requests)
    cached_future, elapsed = _timed(lambda: recap([], now=earlier))
    record("cached final observed in the future", "abstained", cached_future.message, elapsed,
           passed=postgame.insight is not None and cached_future.insight is None and cached_future.final is None
           and cached_future.final_reason == "final_observed_in_future" and guard.requests == requests)
    return cases


def run_qa(*, llm=False):
    fixtures = Fixtures()
    model = local_llm.OllamaClient.from_env() if llm else ScriptedClient()
    identity, failure = dashboard.model_identity(model)
    tag, _, digest = identity.partition("@") if identity else (None, None, None)
    sample = []
    # Verify against the bundled freeze even when a dashboard environment
    # points its artifact override at another location.
    with (TemporaryDirectory(prefix="marketmind-insight-qa-") as directory,
          patch.object(context, "reviewed_frozen", return_value=fixtures.frozen)):
        root = Path(directory)
        for index, (name, snapshot, final) in enumerate(fixtures.sample()):
            case_root = root / str(index)
            clock = fixtures.live_time if snapshot.mode == "live" else fixtures.replay_time
            context.save_snapshot(case_root, snapshot, now=clock, current_game=fixtures.game)
            catalog = insights.build_catalog(snapshot, final)
            runs = {}
            for path, client in (("model", model), ("template", None)):
                store = dashboard.InsightStore(case_root / path, clock=lambda: clock)
                if final is None:
                    outcome, elapsed = _timed(lambda: dashboard.retry(
                        snapshot, store=store, client=client, now=lambda: clock, game=fixtures.game))
                else:
                    outcome, elapsed = _timed(lambda: dashboard.generate_recap_now(
                        context_root=case_root, store=store, game_id=snapshot.game_id, mode=snapshot.mode,
                        games=fixtures.games, client=client, now=fixtures.final_time))
                label = ("ollama" if llm else "mock") if path == "model" else "template"
                runs[path] = _run_summary(outcome.insight, snapshot, final, catalog, elapsed, label)
            sample.append({"name": name, **runs})
        adverse = _adverse(fixtures, root / "adverse")

    sample_runs = [row[path] for row in sample for path in ("model", "template")]
    outputs = sample_runs + [case["run"] for case in adverse if case["run"] is not None]
    findings = [finding for run in outputs for finding in run["findings"]]
    statements = [finding for finding in findings if finding["kind"] == "statement"]
    unsupported = sum(not finding["supported"] for finding in statements)
    adverse_accepted = sum(case["outcome"] == "accepted" for case in adverse)
    return _add_readability_summary({
        "mode": "ollama" if llm else "mock",
        "model": {"tag": tag, "digest": digest, "unavailable_reason": failure.kind.value if failure else None},
        "versions": {"prompt": insights.PROMPT_VERSION, "schema": insights.RESPONSE_SCHEMA_VERSION,
                     "insight": insights.INSIGHT_VERSION},
        "counts": {
            "sample_size": len(sample),
            "sample_runs": len(sample_runs),
            "llm_outputs": sum(run["source"] == "llm" for run in sample_runs),
            "statements_checked": len(statements),
            "supported": len(statements) - unsupported,
            "unsupported": unsupported,
            "notices_checked": sum(f["kind"] == "notice" for f in findings),
            "other_failures": sum(not f["supported"] and f["kind"] != "statement" for f in findings),
            "adverse_cases": len(adverse),
            "adverse_accepted": adverse_accepted,
            "rejections": sum(case["outcome"] == "rejected" for case in adverse),
            "sample_fallbacks": sum(run["source"] == "fallback" for run in sample_runs),
            "fallbacks": sum(run["source"] == "fallback" for run in outputs),
            "adverse_fallback_dispositions": sum(case["outcome"] == "fallback" for case in adverse),
            "abstentions": sum(case["outcome"] == "abstained" for case in adverse),
            "blocked": sum(case["outcome"] == "blocked" for case in adverse),
            "cache_verified": sum(case["outcome"] == "cache_verified" for case in adverse),
            "cache_hits": sum(case["cache"] == "hit" for case in adverse),
            "cache_misses": sum(case["cache"] == "miss" for case in adverse),
        },
        "sample": sample, "adverse": adverse,
        "passed": not adverse_accepted and all(finding["supported"] for finding in findings),
    })


def _claim_label(claim):
    dimensions = "/".join(str(claim[key]) for key in ("model", "team", "input") if claim[key] is not None)
    return f"{claim['type']} ({dimensions})" if dimensions else claim["type"]


def _metric_text(value):
    return "—" if value is None else f"{value:.2f}"


def _readability_markdown(report):
    comparison = report["readability"]
    lines = ["## Readability", "", comparison["method"], "", comparison["limitations"], "",
             f"Paired summary across {comparison['paired_cases']} accepted selections. "
             "Each summary cell shows the mean [min–max]. A dash indicates an undefined metric.", "",
             "| Case | Path | " + " | ".join(READABILITY_COLUMNS) + " | Length ratio |",
             "| --- | --- | " + " | ".join(["---:"] * (len(READABILITY_COLUMNS) + 1)) + " |"]

    def append(case, path, values, ratio):
        lines.append("| " + " | ".join([case, path, *values, ratio]) + " |")

    def summary(stats):
        if stats["mean"] is None:
            return "—"
        average, low, high = (_metric_text(stats[key]) for key in ("mean", "min", "max"))
        return f"{average} [{low}–{high}]"

    for row in report["sample"]:
        for path in ("model", "template"):
            run = row[path]
            values = list(map(_metric_text, _readability_values(run)))
            values[:2] = list(map(str, _readability_values(run)[:2]))
            for index, label in ((4, "core"), (5, "extra")):
                coverage = run["readability"][label]
                values[index] = f"{coverage['included']}/{coverage['available']}"
            label = "template" if path == "template" else run["source"]
            append(row["name"], label, values, _metric_text(row["length_ratio"] if path == "model" else None))
    for path, stats in comparison["summary"].items():
        append("Summary", path, list(map(summary, stats.values())),
               summary(comparison["length_ratio"]) if path == "model" else "—")
    return lines


def render_markdown(report, *, include_latency=True):
    mock = report["mode"] == "mock"
    lines = ["# MarketMind insight quality assurance", "",
             f"- Mode: {report['mode']} ({'passed' if report['passed'] else 'failed'})",
             "- Versions: " + ", ".join(report["versions"].values()),
             f"- Model tag and digest: {report['model']['tag'] or 'unavailable'} / "
             f"{report['model']['digest'] or 'unavailable'}"]
    if mock:
        lines.append("- Model selections and digest are scripted fixtures.")
    if report["model"]["unavailable_reason"]:
        lines.append(f"- Model unavailable: {report['model']['unavailable_reason']}")
    for label, count in report["counts"].items():
        title = ("Scripted selections" if mock else "LLM outputs") if label == "llm_outputs" else label.replace("_", " ").capitalize()
        lines.append(f"- {title}: {count}")
    lines += ["", "## Declared sample", "",
              "Model-path fallbacks list all available optional claims when no model selection was accepted.", ""]
    for row in report["sample"]:
        lines += [f"### {row['name']}", ""]
        for path in ("model", "template"):
            run = row[path]
            reason = f" ({run['reason']})" if run["reason"] else ""
            optional = ", ".join(map(_claim_label, run["optional_claims"])) or "none"
            timing = ""
            if include_latency:
                timing = f", {run['latency_seconds']:.6f} s ({run['latency_kind']} dashboard)"
                if run["latency_kind"] == "ollama" and run["model_request_latency_seconds"] is not None:
                    timing += f", {run['model_request_latency_seconds']:.2f} s (model request)"
            lines.append(f"- {path}: {run['source']}{reason}{timing}. Optional claims: {optional}.")
        lines.append("")
    lines.extend(_readability_markdown(report))
    time_header = " Mock seconds |" if include_latency else ""
    time_alignment = " ---: |" if include_latency else ""
    lines.extend(["", "## Adverse cases", "", "| Case | Outcome | Reason |" + time_header,
                  "| --- | --- | --- |" + time_alignment])
    for case in report["adverse"]:
        reason = (case["reason"] or "unspecified").replace("|", "\\|")
        timing = f" {case['latency_seconds']:.6f} |" if include_latency else ""
        lines.append(f"| {case['name']} | {case['outcome']} | {reason} |" + timing)
    failures = []
    for row in report["sample"] + report["adverse"]:
        runs = (row["model"], row["template"]) if "model" in row else (row["run"],)
        for run in filter(None, runs):
            for check in run["findings"]:
                if not check["supported"]:
                    failures.append(f"- Unsupported in {row['name']}: {check['text']} — {check['reason']}")
    if failures:
        lines.extend(["", *failures])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--llm", action="store_true", help="use the configured local Ollama model for the sample")
    parser.add_argument("--out", type=Path, help="write the report to this path")
    parser.add_argument("--json", action="store_true", help="render JSON instead of Markdown")
    parser.add_argument("--from-json", type=Path, help="render a saved QA report without calling the model")
    parser.add_argument("--omit-latency", action="store_true", help="omit measured timings from Markdown")
    args = parser.parse_args(argv)
    if args.from_json and args.llm:
        parser.error("--from-json and --llm are mutually exclusive")
    if args.from_json:
        try:
            report = json.loads(args.from_json.read_text(encoding="utf-8"))
            if "readability" not in report:
                report = _restore_readability(report)
        except (OSError, KeyError, ValueError) as exc:
            parser.error(f"cannot load saved report: {exc}")
    else:
        report = run_qa(llm=args.llm)
    rendered = (json.dumps(report, indent=2, allow_nan=False) if args.json
                else render_markdown(report, include_latency=not args.omit_latency))
    if args.out:
        args.out.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
