"""Versioned, immutable game evidence for the Phase 1.5 recap generator (MM-AI-002).

A :class:`ContextRecord` is one game's pregame evidence envelope: a whitelisted
JSON object with stable evidence IDs, serialized to canonical bytes and named by
their SHA-256. The envelope holds only what was available at each model's
cutoff: official NBA identity and tipoff, mode and provenance, the Elo and
experimental forecasts with their cutoffs and history source, the experimental
inputs and (when they reproduce the model's logit) their signed contributions,
each team's validated YES ask in cents, and coded reasons for anything missing.
It never holds scores, in-game status, raw contract text or provider prose.

Rules (``docs/product/PHASE-1-5.md``, contract step 1):

* A live envelope is built only for a scheduled game strictly before tipoff,
  with every timestamp ordered: forecast cutoff and matchup observation at or
  before ``recorded_at``, and NBA history observed at or before the cutoff.
* A replay envelope is a labeled historical backtest. Its history may be the
  documented later reconstruction; it is never prospective.
* Quote eligibility is :func:`market_comparison.compare`. A visible ask that
  fails it is kept as ``historical_only`` with its reason and no edge.
* Contributions are ``coefficient * (value - mean) / scale`` on the frozen
  model's own transform, so an imputed (missing) input contributes exactly 0.
  They are signed home log-odds, not causal effects or percentage points, and
  are omitted unless ``sigmoid(intercept + sum)`` reproduces the forecast.
  Elo ratings are not captured, so Elo has no breakdown.
* Observation-log rows (:func:`from_observation`) give limited summaries: no
  features or contributions, and asks are never compared because quote status
  was not logged.

Snapshots live in an ignored local directory, ``<root>/<game>/<mode>/<sha>.json``,
written atomically; a final resolution sits beside it as ``<sha>.final.json``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from math import fsum
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from typing import Iterable, Mapping, Sequence
from urllib.parse import urlsplit, urlunsplit

from . import elo, evaluation, experimental as stat, kalshi, market_comparison as mc, nba
from .models import NBA_FINAL, DataError, Forecast, Game, Matchup, MatchState
from .statistical_model import _prepare, _sigmoid


SCHEMA_VERSION = "mm-ai-002.game-context.v1"
FINAL_SCHEMA_VERSION = "mm-ai-002.game-final.v1"
DEFAULT_CONTEXT_DIR = Path("data/private/game-context")
MODES = evaluation.MODES
ELO, EXPERIMENTAL = mc.ELO, mc.EXPERIMENTAL

REASONS = {
    "elo_unavailable": "The Elo forecast is unavailable for this game.",
    "experimental_unavailable": "The experimental forecast is unavailable for this game.",
    "experimental_model_not_loaded": "The reviewed MM-902 model was not loaded, so contributions cannot be checked.",
    "elo_ratings_not_captured": "Elo ratings were not captured, so the Elo forecast has no input breakdown.",
    "insufficient_history": "Fewer finals than the window; the model applied the training mean.",
    "contribution_check_failed": "Input contributions did not reproduce the forecast, so they are withheld.",
    "not_in_observation_log": "The observation log does not record model inputs.",
    "forecast_source_time_missing": "The forecast's NBA history observation time was not recorded.",
    "market_not_matched": "No validated Kalshi team-winner market matched this game.",
    "no_validated_ask": "No validated YES ask was observed for this team.",
    "no_active_ask": "The YES contract had no active ask.",
    "quote_after_tipoff": "The ask was observed at or after tipoff.",
    "quote_after_decision_time": "The ask was observed after the decision time.",
    "quote_stale": "The ask is more than 120 seconds older than the decision time.",
    "quote_cutoff_gap": "The ask and the forecast cutoff are more than 120 seconds apart.",
    "decision_time_unavailable": "No decision time is available, so no comparison is computed.",
    "decision_time_not_pregame": "The decision time is at or after tipoff.",
    "forecast_not_comparable": "No forecast qualified for comparison with this ask.",
    "quote_status_not_logged": "The observation log does not record quote status, so eligibility is unprovable.",
    "decision_time_invalid": "The saved decision time is invalid, so no comparison is computed.",
    "not_eligible": "The ask failed a comparison check.",
}

# Labels come from this table keyed by the validated tricode, never from feed text.
TEAM_NAMES = {
    "ATL": "Atlanta Hawks", "BOS": "Boston Celtics", "BKN": "Brooklyn Nets", "CHA": "Charlotte Hornets",
    "CHI": "Chicago Bulls", "CLE": "Cleveland Cavaliers", "DAL": "Dallas Mavericks", "DEN": "Denver Nuggets",
    "DET": "Detroit Pistons", "GSW": "Golden State Warriors", "HOU": "Houston Rockets", "IND": "Indiana Pacers",
    "LAC": "LA Clippers", "LAL": "Los Angeles Lakers", "MEM": "Memphis Grizzlies", "MIA": "Miami Heat",
    "MIL": "Milwaukee Bucks", "MIN": "Minnesota Timberwolves", "NOP": "New Orleans Pelicans",
    "NYK": "New York Knicks", "OKC": "Oklahoma City Thunder", "ORL": "Orlando Magic",
    "PHI": "Philadelphia 76ers", "PHX": "Phoenix Suns", "POR": "Portland Trail Blazers",
    "SAC": "Sacramento Kings", "SAS": "San Antonio Spurs", "TOR": "Toronto Raptors", "UTA": "Utah Jazz",
    "WAS": "Washington Wizards",
}
NBA_HOSTS = frozenset({urlsplit(nba.SCOREBOARD_URL).hostname, urlsplit(nba.SCHEDULE_URL).hostname})
KALSHI_HOSTS = frozenset({urlsplit(kalshi.EVENT_URL_TEMPLATE).hostname})

ISSUE_CODES = {
    "no validated YES ask for this team": "no_validated_ask",
    "no active YES ask": "no_active_ask",
    "quote observed at or after tipoff": "quote_after_tipoff",
    "quote observed after the comparison time": "quote_after_decision_time",
    "quote is more than 120 seconds old": "quote_stale",
    "quote and forecast cutoff are more than 120 seconds apart": "quote_cutoff_gap",
    "The comparison time is unavailable, so no comparison is computed.": "decision_time_unavailable",
    "The comparison time is at or after tipoff, so no pregame comparison is computed.": "decision_time_not_pregame",
}

UNITS = {
    "elo_home_log_odds": "home_log_odds",
    "point_diff_diff_5": "points_per_game",
    "win_rate_diff_5": "win_rate_fraction",
    "point_diff_diff_10": "points_per_game",
    "win_rate_diff_10": "win_rate_fraction",
}

_HEX64 = re.compile(r"[0-9a-f]{64}")
_STATUS = re.compile(r"[a-z_]{1,24}")
_GAME_ID = re.compile(r"[0-9A-Za-z]{1,20}")
_TOP_LEVEL = {"schema_version", "kind", "mode", "provenance", "prospective", "record_source", "recorded_at",
              "decision_time", "game", "history", "market", "forecasts", "features", "contributions",
              "model_gap", "quotes", "edges", "missing"}
_FINAL_LEVEL = {"schema_version", "kind", "mode", "game_id", "pregame_sha256", "final", "results"}


class ContextError(DataError):
    """Evidence cannot form a valid game context."""


def reason_code(issue: str | None) -> str:
    """Map a market-comparison issue string to a closed reason code."""
    return ISSUE_CODES.get(issue or "", "not_eligible")


# --- Canonical records ----------------------------------------------------------

def canonical_bytes(payload: Mapping) -> bytes:
    """Sorted-key, compact, ASCII JSON; NaN and infinity are rejected."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


@dataclass(frozen=True)
class ContextRecord:
    """Canonical envelope bytes and their hash. ``envelope`` returns a fresh copy."""

    canonical: bytes
    sha256: str

    @classmethod
    def from_envelope(cls, envelope: Mapping) -> ContextRecord:
        data = canonical_bytes(envelope)
        return cls(data, hashlib.sha256(data).hexdigest())

    @property
    def envelope(self) -> dict:
        return json.loads(self.canonical)

    @property
    def kind(self) -> str:
        return self.envelope["kind"]

    @property
    def game_id(self) -> str:
        envelope = self.envelope
        return envelope["game_id"] if envelope["kind"] == "final" else envelope["game"]["game_id"]

    @property
    def mode(self) -> str:
        return self.envelope["mode"]


def _number(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _stamp(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _favorite(home_code: str, away_code: str, home_probability: Decimal) -> str | None:
    if home_probability == Decimal("0.5"):
        return None
    return home_code if home_probability > Decimal("0.5") else away_code


def _missing(field: str, reason: str) -> dict:
    return {"id": f"missing.{field}", "field": field, "reason": reason}


def _forecast_item(model: str, forecast: Forecast, home_code: str, away_code: str, *,
                   freeze_id: str | None, explanation: str) -> dict:
    return {
        "id": f"forecast.{model}",
        "model": model,
        "label": mc.MODEL_LABELS[model],
        "model_version": forecast.model_version,
        "freeze_id": freeze_id,
        "cutoff": _stamp(forecast.cutoff),
        "home_win_probability": _number(forecast.home_win_probability),
        "away_win_probability": _number(forecast.away_win_probability),
        "unit": "probability",
        "favorite": _favorite(home_code, away_code, forecast.home_win_probability),
        "explanation": explanation,
    }


def _team(code: str) -> dict:
    return {"code": code, "name": TEAM_NAMES.get(code)}


def approved_url(url: str | None, hosts: frozenset[str]) -> str | None:
    """``https://host/path`` for an approved public host, without credentials, port, query or fragment."""
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if (parts.scheme != "https" or parts.hostname not in hosts or parts.username or parts.password
            or port is not None or not parts.path.isascii()):
        return None
    return urlunsplit(("https", parts.hostname, parts.path, "", ""))


def _source_url(url: str | None, hosts: frozenset[str], what: str) -> str:
    approved = approved_url(url, hosts)
    if approved is None:
        raise ContextError(f"the {what} source is not an approved public URL")
    return approved


# --- Contributions --------------------------------------------------------------

def feature_contributions(frozen: stat.FrozenModel, values: Mapping[str, float | None],
                          home_probability: Decimal) -> dict | None:
    """Signed home-log-odds contributions on the frozen transform, or ``None`` if they do not reproduce."""
    model = frozen.model
    row = [values.get(key) for key in stat.INPUTS]
    standardized = _prepare(row, model.means, model.scales)
    items, terms = [], []
    for key, raw, value, coefficient in zip(stat.INPUTS, row, standardized, model.coefficients):
        contribution = value * coefficient
        terms.append(contribution)
        items.append({
            "id": f"contribution.{EXPERIMENTAL}.{key}",
            "input": key,
            "standardized_value": value,
            "coefficient": coefficient,
            "home_log_odds": contribution,
            "imputed": raw is None,
        })
    logit = model.intercept + fsum(terms)
    if Decimal(f"{_sigmoid(logit):.8f}") != home_probability:
        return None
    return {"id": f"contributions.{EXPERIMENTAL}", "model": EXPERIMENTAL, "unit": "home_log_odds",
            "intercept": model.intercept, "logit": logit, "check": "reproduced", "items": items}


def _features(result: stat.ExperimentalForecast) -> list[dict]:
    return [{
        "id": f"feature.{EXPERIMENTAL}.{key}",
        "input": key,
        "label": stat.INPUT_LABELS[key],
        "unit": UNITS[key],
        "value": result.values.get(key),
        "available": result.values.get(key) is not None,
        "imputed": result.values.get(key) is None,
        "missing_reason": result.missing.get(key),
    } for key in stat.INPUTS]


# --- Pregame builder ------------------------------------------------------------

def _check_timing(game: Game, forecasts: Sequence[Forecast], *, mode: str, recorded_at: datetime) -> None:
    if mode not in MODES:
        raise ContextError(f"mode must be one of {MODES}")
    if not game.is_scheduled:
        raise ContextError("the game is not scheduled, so no pregame context is built")
    if game.source is None or game.source.observed_at >= game.tipoff:
        raise ContextError("the NBA matchup was not observed before tipoff")
    if mode == "live" and recorded_at >= game.tipoff:
        raise ContextError("recorded at or after tipoff; no new pregame context is built")
    for forecast in forecasts:
        if forecast.game_id != game.game_id:
            raise ContextError("a forecast belongs to a different game")
        if forecast.cutoff >= game.tipoff:
            raise ContextError("a forecast cutoff is not before tipoff")
        if mode == "live" and forecast.cutoff > recorded_at:
            raise ContextError("a forecast cutoff is after the recorded time")
    if mode == "live" and game.source.observed_at > recorded_at:
        raise ContextError("the NBA matchup was observed after the recorded time")
    if mode == "live" and any(game.source.observed_at > forecast.cutoff for forecast in forecasts):
        raise ContextError("the NBA matchup was observed after the forecast cutoff")
    for forecast in forecasts:
        if forecast.source is None:
            raise ContextError("a forecast has no NBA history source")
        if mode == "live" and forecast.source.observed_at > forecast.cutoff:
            raise ContextError("NBA history was observed after the forecast cutoff")


def _status(text: str) -> str | None:
    """Kalshi's market status as a short lowercase token; anything else is ``other``."""
    token = text.strip().lower()
    return None if not token else token if _STATUS.fullmatch(token) else "other"


_AFTER_DECISION = "quote observed after the comparison time"


def _quotes_and_edges(game: Game, comparison: mc.Comparison, event_url: str | None,
                      forecasts_present: bool, comparison_reason: str | None = None,
                      ) -> tuple[list[dict], list[dict], list[dict]]:
    quotes, edges, missing = [], [], []
    for row in comparison.rows:
        code = row.team.code
        compared = [model for model in mc.MODELS if row.cell(model).edge_pp is not None]
        for model in compared:
            edges.append({"id": f"edge.{model}.{code}", "model": model, "team": code,
                          "edge_pp": _number(row.cell(model).edge_pp), "unit": "percentage_points",
                          "basis": "before_fees_and_slippage"})
        quote = row.quote
        if quote is None or row.quote_issue == _AFTER_DECISION:
            # A price seen after the decision time is not pregame evidence, so it is not kept.
            missing.append(_missing(f"quote.{code}", reason_code(row.quote_issue)))
            continue
        if compared:
            reason = None
        elif comparison.issue:
            reason = comparison_reason or reason_code(comparison.issue)
        elif row.quote_issue:
            reason = reason_code(row.quote_issue)
        else:
            reason = "quote_cutoff_gap" if forecasts_present else "forecast_not_comparable"
        quotes.append({
            "id": f"quote.{code}",
            "team": code,
            "ticker": quote.ticker,
            "ask_cents": _number(quote.ask_cents),
            "unit": "cents",
            "observed_at": _stamp(quote.observed_at),
            "source_url": event_url,
            "status": _status(quote.status),
            "comparable": reason is None,
            "label": "comparable" if reason is None else "historical_only",
            "reason": reason,
            "age_seconds": None if row.quote_age is None else int(row.quote_age.total_seconds()),
        })
    return quotes, edges, missing


def build_pregame(
    matchup: Matchup,
    *,
    mode: str,
    recorded_at: datetime,
    experimental: stat.ExperimentalForecast | None = None,
    experimental_issue: str | None = None,
    frozen: stat.FrozenModel | None = None,
    decision_time: datetime | None = None,
    decision_issue: str | None = None,
) -> ContextRecord:
    """Build the pregame envelope for one matchup, or raise :class:`ContextError`.

    ``recorded_at`` is when the evidence is saved (after every read). A live
    decision time is ``recorded_at``; a replay uses the stored decision time or
    :func:`market_comparison.replay_comparison_time`. ``decision_issue`` marks
    a stored replay decision time as unusable: no comparison is computed then.
    """
    game = matchup.game
    elo_forecast = matchup.forecast
    if elo_forecast is not None and elo_forecast.model_version != elo.MODEL_VERSION:
        raise ContextError("the Elo forecast has an unexpected model version")
    pilot = experimental.forecast if experimental is not None else None
    if pilot is not None:
        if experimental.freeze_id != stat.REVIEWED_FREEZE_ID or pilot.model_version != stat.MODEL_VERSION:
            raise ContextError("the experimental forecast is not the reviewed freeze")
        if pilot.game_id != game.game_id:
            raise ContextError("the experimental forecast belongs to a different game")
        if elo_forecast is None or pilot.cutoff != elo_forecast.cutoff or pilot.source != elo_forecast.source:
            raise ContextError("the experimental forecast must share Elo's cutoff and history")
    forecasts = [f for f in (elo_forecast, pilot) if f is not None]
    if mode not in MODES:
        raise ContextError(f"mode must be one of {MODES}")
    if not forecasts:
        raise ContextError("no valid forecast is available for this game")
    _check_timing(game, forecasts, mode=mode, recorded_at=recorded_at)
    game_url = _source_url(game.source.url, NBA_HOSTS, "NBA matchup")
    history = elo_forecast.source
    history_url = _source_url(history.url, NBA_HOSTS, "NBA history")

    home, away = game.home.code, game.away.code
    missing: list[dict] = []
    items = [_forecast_item(ELO, elo_forecast, home, away, freeze_id=None, explanation="not_captured")]
    missing.append(_missing("forecast.elo.explanation", "elo_ratings_not_captured"))
    features, contributions = [], None
    if experimental is None:
        missing.append(_missing("forecast.experimental", "experimental_unavailable"))
    else:
        features = _features(experimental)
        if frozen is None or frozen.freeze_id != experimental.freeze_id:
            missing.append(_missing("contributions.experimental", "experimental_model_not_loaded"))
        else:
            contributions = feature_contributions(frozen, experimental.values, pilot.home_win_probability)
            if contributions is None:
                missing.append(_missing("contributions.experimental", "contribution_check_failed"))
        items.append(_forecast_item(EXPERIMENTAL, pilot, home, away, freeze_id=experimental.freeze_id,
                                    explanation="contributions" if contributions else "inputs_only"))

    matched = matchup.state is MatchState.MATCHED
    quotes = dict(matchup.quotes) if matched else {}
    invalid_clock = mode == "replay" and decision_issue is not None
    if mode == "live":
        when = recorded_at
    elif invalid_clock:
        when = None
        missing.append(_missing("decision_time", "decision_time_invalid"))
    else:
        when = mc.replay_comparison_time(game, quotes.values(), forecasts, decision_time=decision_time)
    comparison = mc.compare(game, quotes, elo_forecast, pilot, comparison_time=when,
                            historical=mode == "replay")
    model_gap = None
    if pilot is not None:
        model_gap = {"id": "comparison.model_gap", "unit": "percentage_points",
                     "home_pp": _number(mc.model_gap_pp(pilot.home_win_probability, elo_forecast.home_win_probability)),
                     "away_pp": _number(mc.model_gap_pp(pilot.away_win_probability, elo_forecast.away_win_probability))}
    if matched:
        event_url = (_source_url(matchup.event.source.url, KALSHI_HOSTS, "Kalshi event")
                     if matchup.event is not None else None)
        quote_items, edges, quote_missing = _quotes_and_edges(
            game, comparison, event_url, True, "decision_time_invalid" if invalid_clock else None)
        missing.extend(quote_missing)
    else:
        quote_items, edges = [], []
        missing.append(_missing("market", "market_not_matched"))

    envelope = {
        "schema_version": SCHEMA_VERSION,
        "kind": "pregame",
        "mode": mode,
        "provenance": "prospective_pregame" if mode == "live" else "historical_backtest",
        "prospective": mode == "live",
        "record_source": "matchup",
        "recorded_at": _stamp(recorded_at),
        "decision_time": _stamp(when),
        "game": {
            "id": "game",
            "game_id": game.game_id,
            "schedule_date": game.schedule_date.isoformat(),
            "tipoff": _stamp(game.tipoff),
            "status": "scheduled",
            "home": _team(home),
            "away": _team(away),
            "source_url": game_url,
            "observed_at": _stamp(game.source.observed_at),
        },
        "history": {"id": "history", "source_url": history_url, "observed_at": _stamp(history.observed_at),
                    "policy": "observed_before_cutoff" if mode == "live" else "reconstructed_backtest"},
        "market": {"id": "market", "match_state": matchup.state.value},
        "forecasts": items,
        "features": features,
        "contributions": contributions,
        "model_gap": model_gap,
        "quotes": quote_items,
        "edges": edges,
        "missing": missing,
    }
    return ContextRecord.from_envelope(envelope)


# --- Legacy observation rows ----------------------------------------------------

def from_observation(row: evaluation.Observation) -> ContextRecord:
    """A limited envelope from one observation-log row; only independently proven fields."""
    if row.pregame_issue is not None:
        raise ContextError(f"the logged row is not pregame evidence: {row.pregame_issue}")
    missing: list[dict] = []
    forecasts: list[dict] = []
    history = None
    if not row.has_forecast:
        missing.append(_missing("forecast.elo", "elo_unavailable"))
    elif row.forecast_source_observed_at is None or not row.forecast_source_url:
        missing.append(_missing("forecast.elo", "forecast_source_time_missing"))
    else:
        elo_forecast = Forecast(row.game_id, row.forecast_cutoff, row.home_win_probability,
                                row.away_win_probability, row.model_version)
        forecasts.append(_forecast_item(ELO, elo_forecast, row.home_code, row.away_code,
                                        freeze_id=None, explanation="not_captured"))
        missing.append(_missing("forecast.elo.explanation", "elo_ratings_not_captured"))
        history = {"id": "history", "source_url": _source_url(row.forecast_source_url, NBA_HOSTS, "NBA history"),
                   "observed_at": _stamp(row.forecast_source_observed_at),
                   "policy": "observed_before_cutoff" if row.mode == "live" else "reconstructed_backtest"}
        if row.has_experimental:
            pilot = Forecast(row.game_id, row.experimental_cutoff, row.experimental_home_win_probability,
                             row.experimental_away_win_probability, row.experimental_model_version)
            forecasts.append(_forecast_item(EXPERIMENTAL, pilot, row.home_code, row.away_code,
                                            freeze_id=row.experimental_freeze_id, explanation="inputs_only"))
            missing.append(_missing("features.experimental", "not_in_observation_log"))
        else:
            missing.append(_missing("forecast.experimental", "experimental_unavailable"))
    if not forecasts:
        reason = missing[0]["reason"]
        raise ContextError(f"no valid forecast is available in the logged row: {REASONS[reason]}")

    quotes = []
    if row.match_state == MatchState.MATCHED.value:
        for code, ticker, ask in ((row.away_code, row.away_ticker, row.away_ask_cents),
                                  (row.home_code, row.home_ticker, row.home_ask_cents)):
            if ask is None or ticker is None or not row.is_pregame_market:
                missing.append(_missing(f"quote.{code}", "no_validated_ask"))
                continue
            quotes.append({"id": f"quote.{code}", "team": code, "ticker": ticker, "ask_cents": _number(ask),
                           "unit": "cents", "observed_at": _stamp(row.market_observed_at),
                           "source_url": approved_url(row.market_source_url, KALSHI_HOSTS),
                           "status": None, "comparable": False,
                           "label": "historical_only", "reason": "quote_status_not_logged", "age_seconds": None})
    else:
        missing.append(_missing("market", "market_not_matched"))
    try:
        state = MatchState(row.match_state).value
    except ValueError:
        state = "unknown"
    envelope = {
        "schema_version": SCHEMA_VERSION,
        "kind": "pregame",
        "mode": row.mode,
        "provenance": "prospective_pregame" if row.mode == "live" else "historical_backtest",
        "prospective": row.mode == "live",
        "record_source": "observation_log",
        "recorded_at": _stamp(row.logged_at),
        "decision_time": _stamp(row.logged_at) if row.mode == "live" else None,
        "game": {"id": "game", "game_id": row.game_id, "schedule_date": row.schedule_date.isoformat(),
                 "tipoff": _stamp(row.tipoff), "status": "scheduled",
                 "home": _team(row.home_code), "away": _team(row.away_code),
                 "source_url": _source_url(row.nba_source_url, NBA_HOSTS, "NBA matchup"),
                 "observed_at": _stamp(row.nba_observed_at)},
        "history": history,
        "market": {"id": "market", "match_state": state},
        "forecasts": forecasts,
        "features": [],
        "contributions": None,
        "model_gap": None,
        "quotes": quotes,
        "edges": [],
        "missing": missing,
    }
    return ContextRecord.from_envelope(envelope)


# --- Validation and persistence -------------------------------------------------

def _parse_stamp(text: object, name: str) -> datetime:
    try:
        stamp = datetime.fromisoformat(text)
    except (TypeError, ValueError) as exc:
        raise ContextError(f"{name} is not a timestamp") from exc
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ContextError(f"{name} needs a timezone")
    return stamp


_KEYS = {
    "game": {"id", "game_id", "schedule_date", "tipoff", "status", "home", "away", "source_url", "observed_at"},
    "team": {"code", "name"},
    "history": {"id", "source_url", "observed_at", "policy"},
    "market": {"id", "match_state"},
    "forecast": {"id", "model", "label", "model_version", "freeze_id", "cutoff", "home_win_probability",
                 "away_win_probability", "unit", "favorite", "explanation"},
    "feature": {"id", "input", "label", "unit", "value", "available", "imputed", "missing_reason"},
    "contributions": {"id", "model", "unit", "intercept", "logit", "check", "items"},
    "contribution": {"id", "input", "standardized_value", "coefficient", "home_log_odds", "imputed"},
    "model_gap": {"id", "unit", "home_pp", "away_pp"},
    "quote": {"id", "team", "ticker", "ask_cents", "unit", "observed_at", "source_url", "status", "comparable",
              "label", "reason", "age_seconds"},
    "edge": {"id", "model", "team", "edge_pp", "unit", "basis"},
    "missing": {"id", "field", "reason"},
    "final": {"id", "status", "winner", "home_score", "away_score", "source_url", "observed_at"},
    "result": {"id", "model", "forecast_id", "cutoff", "favorite", "favorite_correct", "winner_probability",
               "brier"},
}
_TICKER = re.compile(r"[A-Z0-9][A-Z0-9.-]{0,63}")
_TEAM_CODE = re.compile(r"[A-Z]{3}")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ContextError(f"the snapshot is invalid: {message}")


def _shape(value: object, kind: str) -> dict:
    _require(isinstance(value, dict) and set(value) == _KEYS[kind], f"unexpected {kind} fields")
    return value


def _items(value: object, kind: str) -> list[dict]:
    _require(isinstance(value, list), f"{kind} must be a list")
    return [_shape(item, kind) for item in value]


def _decimal(text: object, low: Decimal | None, high: Decimal | None, what: str) -> Decimal:
    try:
        number = Decimal(text) if isinstance(text, str) else None
    except ArithmeticError:
        number = None
    _require(number is not None and number.is_finite(), f"{what} is not a decimal string")
    _require((low is None or number >= low) and (high is None or number <= high), f"{what} is out of range")
    return number


def _flag(value: object) -> bool:
    return isinstance(value, bool)


def _reason(value: object, *, optional: bool = False) -> None:
    _require((optional and value is None) or value in REASONS, "unknown reason code")


def _validate_pregame(envelope: dict) -> None:
    mode = envelope["mode"]
    _require(envelope["kind"] == "pregame" and mode in MODES, "unexpected kind or mode")
    _require(envelope["prospective"] is (mode == "live"), "prospective flag does not match the mode")
    _require(envelope["provenance"] == ("prospective_pregame" if mode == "live" else "historical_backtest"),
             "provenance does not match the mode")
    _require(envelope["record_source"] in ("matchup", "observation_log"), "unexpected record source")
    recorded_at = _parse_stamp(envelope["recorded_at"], "recorded_at")
    if envelope["decision_time"] is not None:
        _parse_stamp(envelope["decision_time"], "decision_time")

    game = _shape(envelope["game"], "game")
    _require(game["id"] == "game" and isinstance(game["game_id"], str) and _GAME_ID.fullmatch(game["game_id"]),
             "no valid game identity")
    _require(game["status"] == "scheduled", "the game is not marked scheduled")
    tipoff = _parse_stamp(game["tipoff"], "tipoff")
    _require(_parse_stamp(game["observed_at"], "observed_at") < tipoff, "matchup observed at or after tipoff")
    _require(approved_url(game["source_url"], NBA_HOSTS) == game["source_url"], "unapproved NBA source")
    try:
        datetime.strptime(game["schedule_date"], "%Y-%m-%d")
    except (TypeError, ValueError):
        _require(False, "invalid schedule date")
    codes = []
    for side in ("home", "away"):
        team = _shape(game[side], "team")
        _require(isinstance(team["code"], str) and bool(_TEAM_CODE.fullmatch(team["code"])), "invalid team code")
        _require(team["name"] == TEAM_NAMES.get(team["code"]), "team name is not canonical")
        codes.append(team["code"])
    _require(codes[0] != codes[1], "home and away teams are the same")
    if mode == "live":
        _require(recorded_at < tipoff, "the live snapshot was recorded at or after tipoff")

    if envelope["history"] is not None:
        history = _shape(envelope["history"], "history")
        _require(approved_url(history["source_url"], NBA_HOSTS) == history["source_url"], "unapproved history source")
        _require(history["policy"] in ("observed_before_cutoff", "reconstructed_backtest"), "unknown history policy")
        _parse_stamp(history["observed_at"], "history observed_at")
    market = _shape(envelope["market"], "market")
    _require(market["match_state"] in {state.value for state in MatchState} | {"unknown"}, "unknown match state")

    forecasts = _items(envelope["forecasts"], "forecast")
    _require(bool(forecasts), "the snapshot holds no forecast")
    for item in forecasts:
        _require(item["model"] in mc.MODELS and item["id"] == f"forecast.{item['model']}", "unknown forecast model")
        _require(_parse_stamp(item["cutoff"], "cutoff") < tipoff, "a forecast cutoff is not before tipoff")
        home = _decimal(item["home_win_probability"], Decimal(0), Decimal(1), "probability")
        away = _decimal(item["away_win_probability"], Decimal(0), Decimal(1), "probability")
        _require(abs(home + away - 1) <= Decimal("0.000001"), "probabilities do not sum to one")
        _require(item["favorite"] in (None, *codes), "favorite is not one of the teams")
        _require(item["unit"] == "probability", "unexpected forecast unit")
    for item in _items(envelope["features"], "feature"):
        _require(item["input"] in stat.INPUTS and item["unit"] == UNITS[item["input"]], "unknown feature")
        _require(item["value"] is None or isinstance(item["value"], (int, float)), "feature value is not a number")
        _reason(item["missing_reason"], optional=True)
    if envelope["contributions"] is not None:
        block = _shape(envelope["contributions"], "contributions")
        _require(block["check"] == "reproduced" and block["unit"] == "home_log_odds", "unverified contributions")
        for item in _items(block["items"], "contribution"):
            _require(item["input"] in stat.INPUTS and _flag(item["imputed"]), "unknown contribution")
    if envelope["model_gap"] is not None:
        gap = _shape(envelope["model_gap"], "model_gap")
        _decimal(gap["home_pp"], Decimal(-100), Decimal(100), "model gap")
        _decimal(gap["away_pp"], Decimal(-100), Decimal(100), "model gap")
    for quote in _items(envelope["quotes"], "quote"):
        _require(quote["team"] in codes and quote["id"] == f"quote.{quote['team']}", "quote for an unknown team")
        _require(isinstance(quote["ticker"], str) and bool(_TICKER.fullmatch(quote["ticker"])), "invalid ticker")
        _decimal(quote["ask_cents"], Decimal("0.0001"), Decimal(100), "ask")
        _require(quote["source_url"] is None or approved_url(quote["source_url"], KALSHI_HOSTS) == quote["source_url"],
                 "unapproved market source")
        _require(_parse_stamp(quote["observed_at"], "quote observed_at") < tipoff, "ask observed at or after tipoff")
        _require(_flag(quote["comparable"]) and quote["comparable"] is (quote["reason"] is None), "inconsistent ask")
        _reason(quote["reason"], optional=True)
        _require(quote["status"] is None or (isinstance(quote["status"], str) and bool(_STATUS.fullmatch(quote["status"]))),
                 "invalid quote status")
    for edge in _items(envelope["edges"], "edge"):
        _require(edge["team"] in codes and edge["model"] in mc.MODELS, "edge for an unknown team or model")
        _decimal(edge["edge_pp"], Decimal(-100), Decimal(100), "edge")
    for item in _items(envelope["missing"], "missing"):
        _reason(item["reason"])
    ids = [item["id"] for key in ("forecasts", "features", "quotes", "edges", "missing") for item in envelope[key]]
    _require(len(ids) == len(set(ids)), "duplicate evidence IDs")


def _validate_final(envelope: dict) -> None:
    _require(envelope["mode"] in MODES, "unexpected mode")
    _require(isinstance(envelope["game_id"], str) and bool(_GAME_ID.fullmatch(envelope["game_id"])), "invalid game ID")
    _require(isinstance(envelope["pregame_sha256"], str) and bool(_HEX64.fullmatch(envelope["pregame_sha256"])),
             "invalid pregame hash")
    final = _shape(envelope["final"], "final")
    _require(final["status"] == "final" and isinstance(final["winner"], str) and _TEAM_CODE.fullmatch(final["winner"]),
             "invalid final")
    for score in (final["home_score"], final["away_score"]):
        _require(type(score) is int and score >= 0, "invalid score")
    _require(approved_url(final["source_url"], NBA_HOSTS) == final["source_url"], "unapproved final source")
    for item in _items(envelope["results"], "result"):
        _require(item["model"] in mc.MODELS, "unknown model")
        _decimal(item["brier"], Decimal(0), Decimal(1), "Brier error")


def validate(record: ContextRecord) -> ContextRecord:
    """Check the hash, schema, every nested field whitelist and the pregame invariants."""
    if hashlib.sha256(record.canonical).hexdigest() != record.sha256:
        raise ContextError("the snapshot hash does not match its evidence")
    try:
        envelope = json.loads(record.canonical)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ContextError("the snapshot is not valid JSON") from exc
    _require(isinstance(envelope, dict), "not a JSON object")
    if envelope.get("kind") == "final":
        _require(envelope.get("schema_version") == FINAL_SCHEMA_VERSION and set(envelope) == _FINAL_LEVEL,
                 "unexpected final schema")
        _validate_final(envelope)
    else:
        _require(envelope.get("schema_version") == SCHEMA_VERSION and set(envelope) == _TOP_LEVEL,
                 "unexpected schema")
        _validate_pregame(envelope)
    return record


def _directory(root: Path, game_id: str, mode: str) -> Path:
    if not _GAME_ID.fullmatch(game_id) or mode not in MODES:
        raise ContextError("invalid game ID or mode for the snapshot store")
    return Path(root) / game_id / mode


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _stored(record: ContextRecord) -> bytes:
    payload = {"sha256": record.sha256, "envelope": record.envelope}
    return (json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False) + "\n").encode("ascii")


def _read(path: Path) -> ContextRecord:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ContextError(f"the snapshot {Path(path).name} could not be read") from exc
    if not isinstance(payload, dict) or set(payload) != {"sha256", "envelope"} or not isinstance(payload["envelope"], dict):
        raise ContextError(f"the snapshot {Path(path).name} has an unexpected layout")
    try:
        data = canonical_bytes(payload["envelope"])
    except (TypeError, ValueError) as exc:
        raise ContextError(f"the snapshot {Path(path).name} is not canonical JSON") from exc
    return validate(ContextRecord(data, str(payload["sha256"])))


def still_pregame(record: ContextRecord, now: datetime, current_game: Game | None = None) -> None:
    """Raise unless a live snapshot can still be saved as pregame evidence at ``now``."""
    envelope = record.envelope
    if envelope["mode"] != "live":
        return
    if now >= _parse_stamp(envelope["game"]["tipoff"], "tipoff"):
        raise ContextError("it is now at or after tipoff; no new pregame snapshot is saved")
    if current_game is not None:
        if current_game.game_id != envelope["game"]["game_id"]:
            raise ContextError("the current game does not match the snapshot")
        if not current_game.is_pregame(now):
            raise ContextError("the game is no longer scheduled; no new pregame snapshot is saved")


def save_snapshot(root: Path, record: ContextRecord, *, now: datetime | None = None,
                  current_game: Game | None = None) -> Path:
    """Atomically save a pregame snapshot; a live one is first rechecked against ``now`` (default: the clock)."""
    validate(record)
    if record.kind != "pregame":
        raise ContextError("only pregame records are saved as snapshots")
    if record.mode == "live":
        still_pregame(record, now or datetime.now(timezone.utc), current_game)
    path = _directory(root, record.game_id, record.mode) / f"{record.sha256}.json"
    if path.is_file():
        try:
            if _read(path) == record:
                return path
        except ContextError:
            pass
    _write_atomic(path, _stored(record))
    return path


def load_snapshot(path: Path) -> ContextRecord:
    record = _read(path)
    if record.kind != "pregame" or Path(path).stem != record.sha256:
        raise ContextError("the snapshot file name does not match its hash")
    return record


def saved_snapshots(root: Path, game_id: str, mode: str) -> tuple[list[ContextRecord], int]:
    """Valid snapshots for one game and mode, plus how many unreadable files were skipped."""
    directory = _directory(root, game_id, mode)
    records, skipped = [], 0
    if not directory.is_dir():
        return records, skipped
    for path in sorted(directory.glob("*.json")):
        if not _HEX64.fullmatch(path.stem):
            continue  # finals and temporary files
        try:
            record = load_snapshot(path)
        except ContextError:
            skipped += 1
            continue
        if record.game_id == game_id and record.mode == mode:
            records.append(record)
        else:
            skipped += 1
    return records, skipped


def _selection_key(record: ContextRecord) -> tuple:
    envelope = record.envelope
    cutoff = max(_parse_stamp(item["cutoff"], "cutoff") for item in envelope["forecasts"])
    completeness = (len(envelope["forecasts"]), envelope["contributions"] is not None,
                    sum(quote["comparable"] for quote in envelope["quotes"]), len(envelope["quotes"]))
    return cutoff, completeness


def select_snapshot(records: Iterable[ContextRecord], *, game_id: str, mode: str) -> ContextRecord | None:
    """The latest-cutoff snapshot, preferring complete evidence, ties broken by lowest hash."""
    eligible = [r for r in records if r.kind == "pregame" and r.game_id == game_id and r.mode == mode]
    if not eligible:
        return None
    best = max(_selection_key(r) for r in eligible)
    return min((r for r in eligible if _selection_key(r) == best), key=lambda r: r.sha256)


# --- Final resolution -----------------------------------------------------------

def resolve_final(record: ContextRecord, games: Iterable[Game], *,
                  now: datetime | None = None) -> tuple[ContextRecord | None, str | None]:
    """Join a verified NBA final to a saved pregame snapshot; ``(None, reason)`` if it cannot."""
    envelope = validate(record).envelope
    game = envelope["game"]
    candidates = {g for g in games if g.game_id == game["game_id"] and g.status == NBA_FINAL}
    if not candidates:
        return None, "final_not_available"
    if len(candidates) > 1:
        return None, "final_ambiguous"
    final = candidates.pop()
    if (final.home.code, final.away.code) != (game["home"]["code"], game["away"]["code"]):
        return None, "final_teams_mismatch"
    if final.schedule_date.isoformat() != game["schedule_date"]:
        return None, "final_date_mismatch"
    if final.home_score is None or final.away_score is None or final.home_score == final.away_score:
        return None, "final_invalid_score"
    tipoff = _parse_stamp(game["tipoff"], "tipoff")
    if final.source is None or final.source.observed_at <= tipoff:
        return None, "final_observed_before_tipoff"
    final_url = approved_url(final.source.url, NBA_HOSTS)
    if final_url is None:
        return None, "final_source_not_approved"
    if final.source.observed_at > (now or datetime.now(timezone.utc)):
        return None, "final_observed_in_future"

    home_won = final.home_score > final.away_score
    winner = final.home.code if home_won else final.away.code
    outcome = Decimal(1 if home_won else 0)
    results = []
    for item in envelope["forecasts"]:
        home_probability = Decimal(item["home_win_probability"])
        favorite = item["favorite"]
        results.append({
            "id": f"result.{item['model']}",
            "model": item["model"],
            "forecast_id": item["id"],
            "cutoff": item["cutoff"],
            "favorite": favorite,
            "favorite_correct": None if favorite is None else favorite == winner,
            "winner_probability": _number(home_probability if home_won else Decimal(1) - home_probability),
            "brier": _number((home_probability - outcome) ** 2),
        })
    body = {
        "schema_version": FINAL_SCHEMA_VERSION,
        "kind": "final",
        "mode": envelope["mode"],
        "game_id": game["game_id"],
        "pregame_sha256": record.sha256,
        "final": {"id": "final", "status": "final", "winner": winner,
                  "home_score": final.home_score, "away_score": final.away_score,
                  "source_url": final_url, "observed_at": _stamp(final.source.observed_at)},
        "results": results,
    }
    return ContextRecord.from_envelope(body), None


def save_final(root: Path, final: ContextRecord) -> Path:
    """Save a final beside the saved snapshot it resolves; that snapshot must exist and match."""
    validate(final)
    envelope = final.envelope
    if envelope["kind"] != "final":
        raise ContextError("only final records are saved as finals")
    directory = _directory(root, envelope["game_id"], envelope["mode"])
    snapshot = load_snapshot(directory / f"{envelope['pregame_sha256']}.json")
    if snapshot.game_id != envelope["game_id"] or snapshot.mode != envelope["mode"]:
        raise ContextError("the final does not match its saved snapshot")
    path = directory / f"{envelope['pregame_sha256']}.final.json"
    _write_atomic(path, _stored(final))
    return path


def load_final(path: Path) -> ContextRecord:
    record = _read(path)
    if record.kind != "final":
        raise ContextError("the file is not a final record")
    if Path(path).name != f"{record.envelope['pregame_sha256']}.final.json":
        raise ContextError("the final file name does not match its snapshot hash")
    return record
