"""Compare each team's model forecasts with its own Kalshi YES ask (MM-908-A).

This module is pure and read-only. It never changes a forecast, never feeds a
price into a model, and never suggests an order. All arithmetic uses
:class:`~decimal.Decimal` on the recorded probabilities and asks; rounding
happens only in the ``format_*`` display helpers, and signs are classified on
the unrounded values.

For a team with model probability ``p`` in [0, 1] and its own YES ask ``a`` in
cents:

* model disagreement is ``100 * (p_stat - p_elo)`` percentage points;
* each model's gross edge is ``100 * p - a`` percentage points;
* expected gross P&L for one contract with a $1 winner payout, assuming a fill
  at the observed ask, is ``p - a / 100`` dollars.

Gross edge and gross P&L are the same estimate in different units. Both are
before fees and slippage, which can erase an apparent edge.

Timing (proposed v1 window of 120 seconds): a quote qualifies when it was
observed at or before the comparison time, no more than 120 seconds before it,
strictly before tipoff, and within 120 seconds of the forecast cutoff. A
forecast qualifies when its cutoff is at or before the comparison time and
before tipoff, and the comparison time itself must be before tipoff.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable, Mapping

from .models import Forecast, Game, Quote, Team


WINDOW = timedelta(seconds=120)
ELO, EXPERIMENTAL = "elo", "experimental"
MODELS = (ELO, EXPERIMENTAL)
MODEL_LABELS = {ELO: "Elo", EXPERIMENTAL: "Experimental"}
FEE_SCHEDULE_URL = "https://kalshi.com/fee-schedule"
GROSS_LABEL = "Before fees and slippage"
NO_EDGE = "No positive estimated gross edge"
INCOMPLETE = "Comparison incomplete"
LIQUIDITY_UNVERIFIED = "Liquidity unverified"

_HUNDRED = Decimal(100)
_ONE = Decimal(1)


# --- Arithmetic -----------------------------------------------------------------

def gross_edge_pp(probability: Decimal, ask_cents: Decimal) -> Decimal:
    """``100 * p - a``: the model probability minus the YES ask, in percentage points."""
    return _HUNDRED * probability - ask_cents


def expected_gross_pnl(probability: Decimal, ask_cents: Decimal) -> Decimal:
    """``p * $1 - a / 100``: expected gross dollars per contract for a fill at the ask."""
    return probability - ask_cents / _HUNDRED


def model_gap_pp(statistical: Decimal, elo: Decimal) -> Decimal:
    """``100 * (p_stat - p_elo)``: signed statistical minus Elo, in percentage points."""
    return _HUNDRED * (statistical - elo)


# --- Records --------------------------------------------------------------------

@dataclass(frozen=True)
class ModelCell:
    """One model's view of one team's contract."""

    probability: Decimal | None
    edge_pp: Decimal | None = None
    pnl_dollars: Decimal | None = None
    issue: str | None = None


@dataclass(frozen=True)
class TeamRow:
    """One team: both forecasts, their gap, the team's own YES ask and the edges."""

    team: Team
    quote: Quote | None
    quote_age: timedelta | None
    quote_issue: str | None
    elo: ModelCell
    experimental: ModelCell
    gap_pp: Decimal | None
    gap_issue: str | None
    liquidity: str

    def cell(self, model: str) -> ModelCell:
        return self.elo if model == ELO else self.experimental


@dataclass(frozen=True)
class Comparison:
    """The comparison for one game at one comparison time (away row first)."""

    comparison_time: datetime | None
    historical: bool
    rows: tuple[TeamRow, TeamRow]
    verdicts: Mapping[str, str]
    shared_verdict: str | None
    issue: str | None

    @property
    def has_edges(self) -> bool:
        return any(row.cell(model).edge_pp is not None for row in self.rows for model in MODELS)


# --- Timing ---------------------------------------------------------------------

def _forecast_pregame(game: Game, forecast: Forecast | None) -> bool:
    return forecast is not None and forecast.game_id == game.game_id and forecast.cutoff < game.tipoff


def replay_comparison_time(
    game: Game,
    quotes: Iterable[Quote],
    forecasts: Iterable[Forecast | None],
    *,
    decision_time: datetime | None = None,
) -> datetime | None:
    """The historical comparison clock for a saved replay.

    A stored pregame decision time wins. Otherwise use the latest of the archived
    pregame matchup observation, the matched pregame quote observations and the
    eligible forecast cutoffs. The later schedule-history capture and the wall
    clock are deliberately not inputs.
    """
    if decision_time is not None:
        return decision_time
    stamps = []
    if game.source is not None and game.source.observed_at < game.tipoff:
        stamps.append(game.source.observed_at)
    stamps.extend(q.observed_at for q in quotes if q.observed_at < game.tipoff)
    stamps.extend(f.cutoff for f in forecasts if _forecast_pregame(game, f))
    return max(stamps) if stamps else None


def _forecast_issue(
    game: Game, forecast: Forecast | None, unavailable: str | None, when: datetime | None,
) -> str | None:
    if forecast is None:
        return unavailable or "forecast unavailable"
    if forecast.game_id != game.game_id:
        return "forecast is for a different game"
    if forecast.cutoff >= game.tipoff:
        return "forecast cutoff is not before tipoff"
    if when is not None and forecast.cutoff > when:
        return "forecast cutoff is after the comparison time"
    return None


def _quote_issue(game: Game, quote: Quote | None, when: datetime | None, market_issue: str | None) -> str | None:
    if quote is None:
        return market_issue or "no validated YES ask for this team"
    if quote.ask_cents is None or quote.status.lower() != "active":
        return "no active YES ask"
    if quote.observed_at >= game.tipoff:
        return "quote observed at or after tipoff"
    if when is None:
        return None
    if quote.observed_at > when:
        return "quote observed after the comparison time"
    if when - quote.observed_at > WINDOW:
        return "quote is more than 120 seconds old"
    return None


def _liquidity(quote: Quote | None) -> str:
    size = None if quote is None else quote.ask_size
    if size is None:
        return LIQUIDITY_UNVERIFIED
    if size < _ONE:
        return f"{size.normalize():f} contracts at the ask (below one; one-contract P&L withheld)"
    return f"{size.normalize():f} contracts at the ask"


# --- Comparison -----------------------------------------------------------------

def compare(
    game: Game,
    quotes: Mapping[str, Quote],
    elo: Forecast | None,
    experimental: Forecast | None,
    *,
    comparison_time: datetime | None,
    historical: bool,
    elo_issue: str | None = None,
    experimental_issue: str | None = None,
    market_issue: str | None = None,
) -> Comparison:
    """Compare both models with each team's own validated YES ask.

    ``quotes`` must be the matcher's validated contracts keyed by canonical team
    code. Raw probabilities and asks stay visible where eligible; any comparison
    that fails a check is suppressed and carries its reason.
    """
    issue = None
    if comparison_time is None:
        issue = "The comparison time is unavailable, so no comparison is computed."
    elif not game.is_scheduled or comparison_time >= game.tipoff:
        issue = "The comparison time is at or after tipoff, so no pregame comparison is computed."

    forecasts = {ELO: elo, EXPERIMENTAL: experimental}
    unavailable = {ELO: elo_issue, EXPERIMENTAL: experimental_issue}
    model_issues = {
        model: _forecast_issue(game, forecasts[model], unavailable[model], comparison_time)
        for model in MODELS
    }

    rows = []
    for team, is_home in ((game.away, False), (game.home, True)):
        quote = quotes.get(team.code)
        quote_issue = _quote_issue(game, quote, comparison_time, market_issue)
        quote_visible = quote is not None and quote.ask_cents is not None and quote.observed_at < game.tipoff
        age = (comparison_time - quote.observed_at
               if quote_visible and comparison_time is not None and quote.observed_at <= comparison_time
               else None)
        cells = {}
        for model in MODELS:
            forecast = forecasts[model]
            model_issue = model_issues[model]
            probability = None
            if model_issue is None:
                probability = forecast.home_win_probability if is_home else forecast.away_win_probability
            cell_issue = issue or model_issue or quote_issue
            if cell_issue is None and abs(quote.observed_at - forecast.cutoff) > WINDOW:
                cell_issue = "quote and forecast cutoff are more than 120 seconds apart"
            if cell_issue is not None:
                cells[model] = ModelCell(probability, issue=cell_issue)
                continue
            edge = gross_edge_pp(probability, quote.ask_cents)
            pnl = None
            if quote.ask_size is None or quote.ask_size >= _ONE:
                pnl = expected_gross_pnl(probability, quote.ask_cents)
            cells[model] = ModelCell(probability, edge, pnl)

        gap, gap_issue = None, None
        if issue is not None:
            gap_issue = issue
        elif model_issues[ELO] or model_issues[EXPERIMENTAL]:
            gap_issue = model_issues[EXPERIMENTAL] or model_issues[ELO]
        elif elo.cutoff != experimental.cutoff:
            gap_issue = "the two forecasts do not share a cutoff"
        else:
            gap = model_gap_pp(cells[EXPERIMENTAL].probability, cells[ELO].probability)

        rows.append(TeamRow(
            team=team,
            quote=quote if quote_visible else None,
            quote_age=age,
            quote_issue=quote_issue,
            elo=cells[ELO],
            experimental=cells[EXPERIMENTAL],
            gap_pp=gap,
            gap_issue=gap_issue,
            liquidity=_liquidity(quote if quote_visible else None),
        ))

    pair = (rows[0], rows[1])
    verdicts = {model: _verdict(pair, model, model_issues[model]) for model in MODELS}
    complete = all(row.cell(model).edge_pp is not None for row in pair for model in MODELS)
    shared = None
    if complete and all(row.cell(model).edge_pp <= 0 for row in pair for model in MODELS):
        shared = f"{NO_EDGE} for either model."
    return Comparison(comparison_time, historical, pair, verdicts, shared, issue)


def _sign_word(edge: Decimal) -> str:
    return "positive" if edge > 0 else "nonpositive"


def _verdict(rows: tuple[TeamRow, TeamRow], model: str, model_issue: str | None) -> str:
    if model_issue is not None:
        return f"Not compared: {model_issue.rstrip('.')}."
    edges = [(row.team.code, row.cell(model).edge_pp) for row in rows]
    evaluated = [(code, edge) for code, edge in edges if edge is not None]
    if len(evaluated) == len(rows):
        positive = [code for code, edge in evaluated if edge > 0]
        if not positive:
            return f"{NO_EDGE}."
        return "Positive estimated gross edge on " + " and ".join(f"{code} YES" for code in positive) + "."
    if not evaluated:
        return f"{INCOMPLETE}: no contract could be compared."
    missing = [row for row in rows if row.cell(model).edge_pp is None]
    observed = "; ".join(f"{code} YES has a {_sign_word(edge)} estimated gross edge" for code, edge in evaluated)
    skipped = "; ".join(f"{row.team.code} not compared ({row.cell(model).issue})" for row in missing)
    return f"{INCOMPLETE}: {observed}; {skipped}."


# --- Display (rounding happens only here) ---------------------------------------

def _signed(value: Decimal, places: Decimal, prefix: str, suffix: str) -> str:
    if value == 0:
        return f"{prefix}{Decimal(0).quantize(places)}{suffix}"
    sign = "+" if value > 0 else "−"
    rounded = abs(value).quantize(places, rounding=ROUND_HALF_UP)
    if rounded == 0:
        return f"{sign}<{prefix}{places}{suffix}"
    return f"{sign}{prefix}{rounded}{suffix}"


def format_pp(value: Decimal | None) -> str:
    """Signed percentage points to one decimal; tiny nonzero values stay visibly nonzero."""
    return "—" if value is None else _signed(value, Decimal("0.1"), "", " pp")


def format_dollars(value: Decimal | None) -> str:
    """Signed dollars per contract to the cent; tiny nonzero values stay visibly nonzero."""
    return "—" if value is None else _signed(value, Decimal("0.01"), "$", "")


def format_probability(value: Decimal | None) -> str:
    if value is None:
        return "—"
    return f"{(value * _HUNDRED).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}%"


def format_cents(value: Decimal | None) -> str:
    return "—" if value is None else f"{value.normalize():f}¢"
