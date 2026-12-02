"""Pregame observation log, outcome resolution and evaluation (NBA-003).

One :class:`Observation` is one CSV row: what the app saw for one game at one
time, with provenance. Outcomes come only from final NBA games. Evaluation
uses, per game, the latest matched observation taken strictly before tipoff.

Price basis: Kalshi YES ask in cents. The market favorite is the team with the
higher YES ask; equal asks are a tie and are excluded (and counted). For the
market Brier score the two asks are normalized to sum to one, removing the
overround. Prices and model probabilities stay in separate columns.
"""

from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, fields
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .models import NBA_FINAL, DataError, Game, Matchup, MatchState


MODES = ("live", "replay")
HALF = Decimal("0.5")


@dataclass(frozen=True)
class Observation:
    """One logged pregame view of a game. Missing values are ``None``, not zero."""

    logged_at: datetime
    mode: str
    game_id: str
    schedule_date: date
    tipoff: datetime
    away_code: str
    home_code: str
    game_status: int
    match_state: str
    match_detail: str
    event_ticker: str | None = None
    away_ticker: str | None = None
    home_ticker: str | None = None
    away_ask_cents: Decimal | None = None
    home_ask_cents: Decimal | None = None
    market_observed_at: datetime | None = None
    market_source_url: str | None = None
    nba_observed_at: datetime | None = None
    nba_source_url: str | None = None
    model_version: str | None = None
    forecast_cutoff: datetime | None = None
    away_win_probability: Decimal | None = None
    home_win_probability: Decimal | None = None

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise DataError(f"mode must be one of {MODES}")
        for stamp in (self.logged_at, self.tipoff, self.market_observed_at,
                      self.nba_observed_at, self.forecast_cutoff):
            if stamp is not None and (stamp.tzinfo is None or stamp.utcoffset() is None):
                raise DataError("observation timestamps need a timezone")

    @property
    def has_forecast(self) -> bool:
        return (
            self.home_win_probability is not None
            and self.away_win_probability is not None
            and self.forecast_cutoff is not None
            and self.forecast_cutoff < self.tipoff
        )

    @property
    def is_pregame_market(self) -> bool:
        """Matched, both asks present, and observed strictly before tipoff."""
        return (
            self.match_state == MatchState.MATCHED.value
            and self.away_ask_cents is not None
            and self.home_ask_cents is not None
            and self.market_observed_at is not None
            and self.market_observed_at < self.tipoff
        )


def observation_from_matchup(matchup: Matchup, *, logged_at: datetime, mode: str) -> Observation:
    """Convert a gated matchup into one log row without inventing values."""
    game = matchup.game
    away_quote = matchup.quote_for(game.away)
    home_quote = matchup.quote_for(game.home)
    event = matchup.event if matchup.state is MatchState.MATCHED else None
    forecast = matchup.forecast
    return Observation(
        logged_at=logged_at,
        mode=mode,
        game_id=game.game_id,
        schedule_date=game.schedule_date,
        tipoff=game.tipoff,
        away_code=game.away.code,
        home_code=game.home.code,
        game_status=game.status,
        match_state=matchup.state.value,
        match_detail=matchup.detail,
        event_ticker=event.event_ticker if event else None,
        away_ticker=away_quote.ticker if away_quote else None,
        home_ticker=home_quote.ticker if home_quote else None,
        away_ask_cents=away_quote.ask_cents if away_quote else None,
        home_ask_cents=home_quote.ask_cents if home_quote else None,
        market_observed_at=event.source.observed_at if event else None,
        market_source_url=event.source.url if event else None,
        nba_observed_at=game.source.observed_at if game.source else None,
        nba_source_url=game.source.url if game.source else None,
        model_version=forecast.model_version if forecast else None,
        forecast_cutoff=forecast.cutoff if forecast else None,
        away_win_probability=forecast.away_win_probability if forecast else None,
        home_win_probability=forecast.home_win_probability if forecast else None,
    )


# --- CSV -----------------------------------------------------------------

COLUMNS = tuple(f.name for f in fields(Observation))
_DATETIMES = {"logged_at", "tipoff", "market_observed_at", "nba_observed_at", "forecast_cutoff"}
_DECIMALS = {"away_ask_cents", "home_ask_cents", "away_win_probability", "home_win_probability"}


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return str(value)


def _parse(name: str, text: str) -> object:
    if text == "":
        return None
    if name in _DATETIMES:
        return datetime.fromisoformat(text)
    if name == "schedule_date":
        return date.fromisoformat(text)
    if name in _DECIMALS:
        return Decimal(text)
    if name == "game_status":
        return int(text)
    return text


def append_observations(path: Path, observations: Iterable[Observation]) -> int:
    """Append rows to ``path``, writing the header only for a new file."""
    rows = list(observations)
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists() or path.stat().st_size == 0
    if not new_file:
        with path.open(newline="", encoding="utf-8") as handle:
            header = next(csv.reader(handle), [])
        if tuple(header) != COLUMNS:
            raise DataError(f"{path} has a different header; write to a new file")
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if new_file:
            writer.writerow(COLUMNS)
        for row in rows:
            data = asdict(row)
            writer.writerow([_cell(data[name]) for name in COLUMNS])
    return len(rows)


def read_observations(path: Path) -> list[Observation]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise DataError(f"{path} is not a MarketMind observation log")
        try:
            return [
                Observation(**{name: _parse(name, row[name]) for name in COLUMNS})
                for row in reader
            ]
        except (ValueError, ArithmeticError) as exc:
            raise DataError(f"{path} has a malformed row: {exc}") from exc


# --- Outcomes -------------------------------------------------------------

@dataclass(frozen=True)
class Outcome:
    game_id: str
    away_code: str
    home_code: str
    winner_code: str
    away_score: int
    home_score: int


def outcomes_from_games(games: Iterable[Game]) -> dict[str, Outcome]:
    """Final NBA games with both scores only; anything else stays unresolved."""
    results: dict[str, Outcome] = {}
    for game in games:
        if game.status != NBA_FINAL or game.home_score is None or game.away_score is None:
            continue
        if game.home_score == game.away_score:
            continue  # NBA games cannot end tied; treat as unusable data.
        winner = game.home.code if game.home_score > game.away_score else game.away.code
        results[game.game_id] = Outcome(
            game.game_id, game.away.code, game.home.code, winner, game.away_score, game.home_score
        )
    return results


# --- Evaluation -----------------------------------------------------------

def select_pregame(
    observations: Sequence[Observation], *, include_replay: bool = False
) -> tuple[dict[str, Observation], int]:
    """Latest eligible pregame observation per game, and replay rows skipped."""
    chosen: dict[str, Observation] = {}
    replay_skipped = 0
    for row in observations:
        if row.mode == "replay" and not include_replay:
            replay_skipped += 1
            continue
        if not row.is_pregame_market:
            continue
        current = chosen.get(row.game_id)
        if current is None or row.market_observed_at > current.market_observed_at:
            chosen[row.game_id] = row
    return chosen, replay_skipped


def market_favorite(row: Observation) -> str | None:
    if row.away_ask_cents == row.home_ask_cents:
        return None
    return row.home_code if row.home_ask_cents > row.away_ask_cents else row.away_code


def model_favorite(row: Observation) -> str | None:
    if not row.has_forecast or row.home_win_probability == HALF:
        return None
    return row.home_code if row.home_win_probability > HALF else row.away_code


def market_home_probability(row: Observation) -> Decimal:
    return row.home_ask_cents / (row.home_ask_cents + row.away_ask_cents)


@dataclass(frozen=True)
class GameResult:
    """One evaluated game; used for the per-game CSV and the summary."""

    game_id: str
    schedule_date: date
    away_code: str
    home_code: str
    market_observed_at: datetime
    away_ask_cents: Decimal
    home_ask_cents: Decimal
    market_favorite: str | None
    model_version: str | None
    home_win_probability: Decimal | None
    model_favorite: str | None
    winner_code: str | None


@dataclass(frozen=True)
class Summary:
    rows_read: int
    replay_rows_skipped: int
    games_with_pregame_market: int
    games_resolved: int
    games_unresolved: int
    market_games: int
    market_correct: int
    market_ties: int
    market_brier: Decimal | None
    model_games: int
    model_correct: int
    model_ties: int
    model_brier: Decimal | None
    head_to_head_games: int
    head_to_head_model_correct: int
    head_to_head_market_correct: int

    def lines(self) -> list[str]:
        def rate(correct: int, total: int) -> str:
            return f"{correct}/{total} ({correct / total:.1%})" if total else "0/0 (n/a)"

        def brier(value: Decimal | None) -> str:
            return f"{value:.4f}" if value is not None else "n/a"

        return [
            f"Observation rows read: {self.rows_read} (replay rows skipped: {self.replay_rows_skipped})",
            f"Games with a pregame market observation: {self.games_with_pregame_market}",
            f"Resolved: {self.games_resolved}; awaiting a final result: {self.games_unresolved}",
            f"Market favorite (higher YES ask) won: {rate(self.market_correct, self.market_games)}; "
            f"ties excluded: {self.market_ties}; Brier (normalized asks): {brier(self.market_brier)}",
            f"Model favorite won: {rate(self.model_correct, self.model_games)}; "
            f"ties excluded: {self.model_ties}; Brier: {brier(self.model_brier)}",
            f"Head-to-head on the same {self.head_to_head_games} games: model "
            f"{self.head_to_head_model_correct}, market {self.head_to_head_market_correct}",
            "Small samples cannot establish accuracy or superiority over the market.",
        ]


def evaluate(
    observations: Sequence[Observation],
    outcomes: Mapping[str, Outcome],
    *,
    include_replay: bool = False,
) -> tuple[Summary, list[GameResult]]:
    chosen, replay_skipped = select_pregame(observations, include_replay=include_replay)
    results: list[GameResult] = []
    market_n = market_ok = market_ties = 0
    model_n = model_ok = model_ties = 0
    h2h_n = h2h_model = h2h_market = 0
    market_sq: list[Decimal] = []
    model_sq: list[Decimal] = []

    for game_id in sorted(chosen, key=lambda g: (chosen[g].tipoff, g)):
        row = chosen[game_id]
        outcome = outcomes.get(game_id)
        if outcome and {outcome.away_code, outcome.home_code} != {row.away_code, row.home_code}:
            outcome = None  # Same ID, different teams: never score against it.
        winner = outcome.winner_code if outcome else None
        mkt = market_favorite(row)
        mdl = model_favorite(row)
        results.append(GameResult(
            game_id, row.schedule_date, row.away_code, row.home_code, row.market_observed_at,
            row.away_ask_cents, row.home_ask_cents, mkt, row.model_version,
            row.home_win_probability if row.has_forecast else None, mdl, winner,
        ))
        if winner is None:
            continue
        home_won = Decimal(1) if winner == row.home_code else Decimal(0)
        market_sq.append((market_home_probability(row) - home_won) ** 2)
        if mkt is None:
            market_ties += 1
        else:
            market_n += 1
            market_ok += mkt == winner
        if row.has_forecast:
            model_sq.append((row.home_win_probability - home_won) ** 2)
            if mdl is None:
                model_ties += 1
            else:
                model_n += 1
                model_ok += mdl == winner
        if mkt is not None and mdl is not None:
            h2h_n += 1
            h2h_model += mdl == winner
            h2h_market += mkt == winner

    resolved = sum(1 for r in results if r.winner_code is not None)
    summary = Summary(
        rows_read=len(observations),
        replay_rows_skipped=replay_skipped,
        games_with_pregame_market=len(results),
        games_resolved=resolved,
        games_unresolved=len(results) - resolved,
        market_games=market_n,
        market_correct=market_ok,
        market_ties=market_ties,
        market_brier=sum(market_sq) / len(market_sq) if market_sq else None,
        model_games=model_n,
        model_correct=model_ok,
        model_ties=model_ties,
        model_brier=sum(model_sq) / len(model_sq) if model_sq else None,
        head_to_head_games=h2h_n,
        head_to_head_model_correct=h2h_model,
        head_to_head_market_correct=h2h_market,
    )
    return summary, results


def write_results(path: Path, results: Iterable[GameResult]) -> None:
    columns = tuple(f.name for f in fields(GameResult))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for result in results:
            data = asdict(result)
            writer.writerow([_cell(data[name]) for name in columns])
