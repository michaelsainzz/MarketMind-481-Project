"""Pregame observation log, outcome resolution and evaluation (NBA-003).

One :class:`Observation` is one CSV row: what the app saw for one game at one
time, with provenance. Outcomes come only from final NBA games.

Pregame evidence. ``collection_started_at`` is when a snapshot run began;
``nba_observed_at`` and ``market_observed_at`` are when each public response
arrived; ``logged_at`` is when the row was recorded, after both reads. A live
row counts only if the NBA status was scheduled, every required timestamp is
present, ordered (start <= observations <= recorded) and strictly before
tipoff. ``logged_at < tipoff`` is what proves the observation and any forecast
were available before the game. Replay rows are recorded later by design, so
only their observation timestamps are checked; they stay out of prospective
metrics unless explicitly included.

Each metric picks its own latest eligible row per game: the market metric
uses the latest pregame market row, the model metric the latest pregame
forecast row (with or without Kalshi coverage), and the head-to-head the
latest row holding both. A later row missing one side never erases an earlier
valid pair. Each game counts at most once per metric.

Experimental forecast (MM-908). Rows may also carry the MM-902 experimental
forecast in its own ``experimental_*`` columns with its model version, freeze
ID, cutoff and missing inputs. Elo-versus-experimental results use the
latest eligible pair per game with the reviewed freeze, the shared cutoff
and history provenance. Results are reported separately from market coverage.

Price basis: Kalshi YES ask in cents. The market favorite is the team with the
higher YES ask; equal asks are a tie and are excluded (and counted). For the
market Brier score the two asks are normalized to sum to one, removing the
overround. Prices and model probabilities stay in separate columns.
"""

from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, field, fields
from datetime import date, datetime
from decimal import Decimal
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Iterable, Mapping, Sequence

from . import elo
from .models import NBA_FINAL, NBA_SCHEDULED, DataError, Game, Matchup, MatchState, Source, _probability_pair


if TYPE_CHECKING:
    from .experimental import ExperimentalForecast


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
    collection_started_at: datetime | None = None
    forecast_source_url: str | None = None
    forecast_source_observed_at: datetime | None = None
    experimental_model_version: str | None = None
    experimental_freeze_id: str | None = None
    experimental_cutoff: datetime | None = None
    experimental_away_win_probability: Decimal | None = None
    experimental_home_win_probability: Decimal | None = None
    experimental_missing_inputs: str | None = None

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise DataError(f"mode must be one of {MODES}")
        if self.logged_at is None or self.tipoff is None:
            raise DataError("logged_at and tipoff are required")
        for stamp in (self.logged_at, self.tipoff, self.market_observed_at,
                      self.nba_observed_at, self.forecast_cutoff, self.collection_started_at,
                      self.forecast_source_observed_at, self.experimental_cutoff):
            if stamp is not None and (stamp.tzinfo is None or stamp.utcoffset() is None):
                raise DataError("observation timestamps need a timezone")

    def _ordered(self, observed: datetime) -> bool:
        """For live rows: collection start <= observation <= recorded time."""
        if self.mode != "live":
            return True
        if self.collection_started_at is not None and observed < self.collection_started_at:
            return False
        return observed <= self.logged_at

    @property
    def pregame_issue(self) -> str | None:
        """Why the row's NBA evidence cannot count as pregame, or ``None`` if it can."""
        if self.game_status != NBA_SCHEDULED:
            return f"NBA status {self.game_status} is not scheduled"
        if self.nba_observed_at is None:
            return "missing NBA observation time"
        if self.nba_observed_at >= self.tipoff:
            return "NBA observation at or after tipoff"
        if self.mode == "live":
            if self.logged_at >= self.tipoff:
                return "recorded at or after tipoff"
            if self.collection_started_at is not None and self.collection_started_at > self.logged_at:
                return "collection start after the recorded time"
            if not self._ordered(self.nba_observed_at):
                return "NBA observation outside the collection window"
        return None

    @property
    def has_forecast(self) -> bool:
        """A complete forecast on a valid pregame row, cut off before tipoff.

        The cutoff is the model's data boundary, so it may precede the
        collection run; for live rows it must not follow the recorded time.
        """
        if (self.home_win_probability is None or self.away_win_probability is None
                or self.forecast_cutoff is None or self.forecast_cutoff >= self.tipoff):
            return False
        if self.mode == "live":
            if self.forecast_cutoff > self.logged_at:
                return False
            if (self.forecast_source_observed_at is not None
                    and self.forecast_source_observed_at > self.forecast_cutoff):
                return False
        return self.pregame_issue is None

    @property
    def has_experimental(self) -> bool:
        """The reviewed experimental forecast qualifies as a pair with this row's Elo forecast."""
        if self.experimental_model_version is None or not self.has_forecast:
            return False

        # The MM-902 experiment imports the Phase 0 evaluator through forecast_evaluation.
        from .experimental import MODEL_VERSION, REVIEWED_FREEZE_ID

        cutoff = self.forecast_cutoff
        source_time = self.forecast_source_observed_at
        if (self.model_version != elo.MODEL_VERSION or self.experimental_model_version != MODEL_VERSION
                or self.experimental_freeze_id != REVIEWED_FREEZE_ID or self.experimental_cutoff != cutoff
                or not self.nba_observed_at <= cutoff <= self.logged_at
                or source_time is None or source_time > self.logged_at):
            return False
        try:
            Source(self.forecast_source_url, source_time)
            _probability_pair(self.home_win_probability, self.away_win_probability)
            _probability_pair(self.experimental_home_win_probability, self.experimental_away_win_probability)
        except ValueError:
            return False
        return True

    @property
    def is_pregame_market(self) -> bool:
        """Matched, both asks present, observed strictly before tipoff on a valid pregame row."""
        return (
            self.match_state == MatchState.MATCHED.value
            and self.away_ask_cents is not None
            and self.home_ask_cents is not None
            and self.market_observed_at is not None
            and self.market_observed_at < self.tipoff
            and self._ordered(self.market_observed_at)
            and self.pregame_issue is None
        )


def observation_from_matchup(
    matchup: Matchup,
    *,
    logged_at: datetime,
    mode: str,
    collection_started_at: datetime | None = None,
    experimental: "ExperimentalForecast | None" = None,
) -> Observation:
    """Convert a gated matchup into one log row without inventing values.

    ``logged_at`` must be taken after the reads, ``collection_started_at`` before.
    ``experimental`` is the MM-908 forecast for the same game, if any.
    """
    game = matchup.game
    away_quote = matchup.quote_for(game.away)
    home_quote = matchup.quote_for(game.home)
    event = matchup.event if matchup.state is MatchState.MATCHED else None
    forecast = matchup.forecast
    if mode == "live" and not game.is_pregame(logged_at):
        forecast = None
        experimental = None
    pilot = experimental.forecast if experimental else None
    history_source = forecast.source if forecast else None
    if pilot is not None:
        if pilot.game_id != game.game_id:
            raise DataError("the experimental forecast belongs to a different game")
        if forecast is None or pilot.cutoff != forecast.cutoff or pilot.source != history_source:
            raise DataError("the experimental forecast must share Elo's cutoff and history")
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
        collection_started_at=collection_started_at,
        forecast_source_url=history_source.url if history_source else None,
        forecast_source_observed_at=history_source.observed_at if history_source else None,
        experimental_model_version=pilot.model_version if pilot else None,
        experimental_freeze_id=experimental.freeze_id if experimental else None,
        experimental_cutoff=pilot.cutoff if pilot else None,
        experimental_away_win_probability=pilot.away_win_probability if pilot else None,
        experimental_home_win_probability=pilot.home_win_probability if pilot else None,
        experimental_missing_inputs=(
            ";".join(f"{key}={reason}" for key, reason in sorted(experimental.missing.items()))
            if experimental else None),
    )


# --- CSV -----------------------------------------------------------------

COLUMNS = tuple(f.name for f in fields(Observation))
# Older formats remain readable and are upgraded on append. New columns are blank for old rows.
EXPERIMENTAL_COLUMNS = tuple(name for name in COLUMNS if name.startswith("experimental_"))
SOURCE_COLUMNS = COLUMNS[:-len(EXPERIMENTAL_COLUMNS)]
COLLECTION_COLUMNS = SOURCE_COLUMNS[:-2]
LEGACY_COLUMNS = COLLECTION_COLUMNS[:-1]
_OLDER_HEADERS = (LEGACY_COLUMNS, COLLECTION_COLUMNS, SOURCE_COLUMNS)
_SUPPORTED_HEADERS = (*_OLDER_HEADERS, COLUMNS)
_DATETIMES = {"logged_at", "tipoff", "market_observed_at", "nba_observed_at", "forecast_cutoff",
              "collection_started_at", "forecast_source_observed_at", "experimental_cutoff"}
_DECIMALS = {"away_ask_cents", "home_ask_cents", "away_win_probability", "home_win_probability",
             "experimental_away_win_probability", "experimental_home_win_probability"}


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


def _append_rows(writer, observations: Iterable[Observation]) -> None:
    for row in observations:
        data = asdict(row)
        writer.writerow([_cell(data[name]) for name in COLUMNS])


def _upgrade_and_append(path: Path, observations: Iterable[Observation]) -> None:
    """Extend a legacy header and its rows before replacing the observation log."""
    temporary_path = None
    try:
        with (
            path.open(newline="", encoding="utf-8") as original,
            NamedTemporaryFile(mode="w", dir=path.parent, newline="", encoding="utf-8",
                               delete=False) as upgraded,
        ):
            temporary_path = Path(upgraded.name)
            reader = csv.reader(original)
            previous_header = tuple(next(reader, []))
            if previous_header not in _OLDER_HEADERS:
                raise DataError(f"{path} changed while opening it for migration")
            writer = csv.writer(upgraded)
            writer.writerow(COLUMNS)
            for values in reader:
                if not values:
                    continue
                if len(values) != len(previous_header):
                    raise DataError(f"{path}:{reader.line_num} has a malformed legacy row")
                writer.writerow(values + [""] * (len(COLUMNS) - len(previous_header)))
            _append_rows(writer, observations)
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _lock_observation_writer(fd: int) -> None:
    """Hold an exclusive advisory lock until the sidecar descriptor closes."""
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX)


def append_observations(path: Path, observations: Iterable[Observation]) -> int:
    """Append rows, upgrading a legacy header without discarding observations."""
    rows = list(observations)
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    # The sidecar remains stable even when an atomic upgrade replaces the CSV.
    lock_path = path.with_name(f".{path.name}.marketmind.lock")
    with lock_path.open("a+b") as lock:
        lock.seek(0)
        _lock_observation_writer(lock.fileno())
        new_file = not path.exists() or path.stat().st_size == 0
        if not new_file:
            with path.open(newline="", encoding="utf-8") as handle:
                header = tuple(next(csv.reader(handle), []))
            if header in _OLDER_HEADERS:
                _upgrade_and_append(path, rows)
                return len(rows)
            if header != COLUMNS:
                raise DataError(f"{path} has a different header; write to a new file")
        with path.open("a", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            if new_file:
                writer.writerow(COLUMNS)
            _append_rows(writer, rows)
    return len(rows)


def read_observations(path: Path) -> list[Observation]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        header = tuple(reader.fieldnames or ())
        if header not in _SUPPORTED_HEADERS:
            raise DataError(f"{path} is not a MarketMind observation log")
        observations = []
        for row in reader:
            try:
                observations.append(Observation(**{name: _parse(name, row[name]) for name in header}))
            except (ValueError, ArithmeticError, TypeError) as exc:
                raise DataError(f"{path}:{reader.line_num} has a malformed row: {exc}") from exc
        return observations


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

@dataclass(frozen=True)
class Samples:
    """Per-metric latest eligible observation for each game (keyed by game ID)."""

    market: dict[str, Observation]
    forecast: dict[str, Observation]
    paired: dict[str, Observation]
    replay_rows_skipped: int
    models: dict[str, Observation] = field(default_factory=dict)  # Elo and experimental together

    @property
    def game_ids(self) -> set[str]:
        return set(self.market) | set(self.forecast) | set(self.paired)


def _keep_latest(chosen: dict[str, Observation], row: Observation, key) -> None:
    current = chosen.get(row.game_id)
    if current is None or key(row) > key(current):
        chosen[row.game_id] = row


def _market_key(row: Observation) -> tuple[datetime, datetime]:
    return row.market_observed_at, row.logged_at


def _forecast_key(row: Observation) -> tuple[datetime, datetime]:
    return row.logged_at, row.forecast_cutoff


def select_samples(observations: Sequence[Observation], *, include_replay: bool = False) -> Samples:
    """Pick, per game and per metric, the latest row eligible for that metric."""
    market: dict[str, Observation] = {}
    forecast: dict[str, Observation] = {}
    paired: dict[str, Observation] = {}
    models: dict[str, Observation] = {}
    replay_skipped = 0
    for row in observations:
        if row.mode == "replay" and not include_replay:
            replay_skipped += 1
            continue
        has_market, has_forecast = row.is_pregame_market, row.has_forecast
        if has_market:
            _keep_latest(market, row, _market_key)
        if has_forecast:
            _keep_latest(forecast, row, _forecast_key)
        if has_market and has_forecast:
            _keep_latest(paired, row, _market_key)
        if row.has_experimental:
            _keep_latest(models, row, _forecast_key)
    return Samples(market, forecast, paired, replay_skipped, models)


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
    """One evaluated game; used for the per-game CSV and the summary.

    Market columns come from the latest pregame market row, forecast columns
    from the latest pregame forecast row. ``paired_observed_at`` names the row
    scored head-to-head; blank means the game is not in that sample.
    """

    game_id: str
    schedule_date: date
    away_code: str
    home_code: str
    market_observed_at: datetime | None
    away_ask_cents: Decimal | None
    home_ask_cents: Decimal | None
    market_favorite: str | None
    forecast_logged_at: datetime | None
    model_version: str | None
    forecast_cutoff: datetime | None
    home_win_probability: Decimal | None
    model_favorite: str | None
    paired_observed_at: datetime | None
    winner_code: str | None
    away_win_probability: Decimal | None
    forecast_source_url: str | None
    forecast_source_observed_at: datetime | None


@dataclass(frozen=True)
class Summary:
    rows_read: int
    replay_rows_skipped: int
    games_with_pregame_market: int
    games_with_pregame_forecast: int
    games_paired: int
    games_resolved: int
    games_unresolved: int
    market_games: int
    market_correct: int
    market_ties: int
    market_brier_games: int
    market_brier: Decimal | None
    model_games: int
    model_correct: int
    model_ties: int
    model_brier_games: int
    model_brier: Decimal | None
    head_to_head_games: int
    head_to_head_model_correct: int
    head_to_head_market_correct: int

    def lines(self) -> list[str]:
        def rate(correct: int, total: int) -> str:
            return f"{correct}/{total} ({correct / total:.1%})" if total else "0/0 (n/a)"

        def brier(value: Decimal | None, n: int) -> str:
            return f"{value:.4f} (n={n})" if value is not None else "n/a (n=0)"

        return [
            f"Observation rows read: {self.rows_read} (replay rows skipped: {self.replay_rows_skipped})",
            f"Games with a pregame market observation: {self.games_with_pregame_market}; "
            f"with a pregame forecast: {self.games_with_pregame_forecast}; "
            f"with both in one observation: {self.games_paired}",
            f"Resolved: {self.games_resolved}; awaiting a final result: {self.games_unresolved}",
            f"Market favorite (higher YES ask) won: {rate(self.market_correct, self.market_games)}; "
            f"ties excluded: {self.market_ties}; Brier (normalized asks): "
            f"{brier(self.market_brier, self.market_brier_games)}",
            f"Model favorite won: {rate(self.model_correct, self.model_games)}; "
            f"ties excluded: {self.model_ties}; Brier: {brier(self.model_brier, self.model_brier_games)}",
            f"Head-to-head on the same {self.head_to_head_games} games: model "
            f"{self.head_to_head_model_correct}, market {self.head_to_head_market_correct}",
            "Small samples cannot establish accuracy or superiority over the market.",
        ]


def _winner(outcomes: Mapping[str, Outcome], row: Observation) -> str | None:
    outcome = outcomes.get(row.game_id)
    if outcome is None or {outcome.away_code, outcome.home_code} != {row.away_code, row.home_code}:
        return None  # Same ID, different teams: never score against it.
    return outcome.winner_code


def evaluate(
    observations: Sequence[Observation],
    outcomes: Mapping[str, Outcome],
    *,
    include_replay: bool = False,
) -> tuple[Summary, list[GameResult]]:
    samples = select_samples(observations, include_replay=include_replay)
    results: list[GameResult] = []
    market_n = market_ok = market_ties = 0
    model_n = model_ok = model_ties = 0
    h2h_n = h2h_model = h2h_market = 0
    market_sq: list[Decimal] = []
    model_sq: list[Decimal] = []

    def base_row(game_id: str) -> Observation:
        for chosen in (samples.paired, samples.market, samples.forecast):
            if game_id in chosen:
                return chosen[game_id]
        raise KeyError(game_id)

    for game_id in sorted(samples.game_ids, key=lambda g: (base_row(g).tipoff, g)):
        base = base_row(game_id)
        winner = _winner(outcomes, base)
        mrow = samples.market.get(game_id)
        frow = samples.forecast.get(game_id)
        prow = samples.paired.get(game_id)
        results.append(GameResult(
            game_id, base.schedule_date, base.away_code, base.home_code,
            mrow.market_observed_at if mrow else None,
            mrow.away_ask_cents if mrow else None,
            mrow.home_ask_cents if mrow else None,
            market_favorite(mrow) if mrow else None,
            frow.logged_at if frow else None,
            frow.model_version if frow else None,
            frow.forecast_cutoff if frow else None,
            frow.home_win_probability if frow else None,
            model_favorite(frow) if frow else None,
            prow.market_observed_at if prow else None,
            winner,
            frow.away_win_probability if frow else None,
            frow.forecast_source_url if frow else None,
            frow.forecast_source_observed_at if frow else None,
        ))
        if winner is None:
            continue
        if mrow:
            home_won = Decimal(1) if winner == mrow.home_code else Decimal(0)
            market_sq.append((market_home_probability(mrow) - home_won) ** 2)
            mkt = market_favorite(mrow)
            if mkt is None:
                market_ties += 1
            else:
                market_n += 1
                market_ok += mkt == winner
        if frow:
            home_won = Decimal(1) if winner == frow.home_code else Decimal(0)
            model_sq.append((frow.home_win_probability - home_won) ** 2)
            mdl = model_favorite(frow)
            if mdl is None:
                model_ties += 1
            else:
                model_n += 1
                model_ok += mdl == winner
        if prow:
            mkt, mdl = market_favorite(prow), model_favorite(prow)
            if mkt is not None and mdl is not None:
                h2h_n += 1
                h2h_model += mdl == winner
                h2h_market += mkt == winner

    resolved = sum(1 for r in results if r.winner_code is not None)
    summary = Summary(
        rows_read=len(observations),
        replay_rows_skipped=samples.replay_rows_skipped,
        games_with_pregame_market=len(samples.market),
        games_with_pregame_forecast=len(samples.forecast),
        games_paired=len(samples.paired),
        games_resolved=resolved,
        games_unresolved=len(results) - resolved,
        market_games=market_n,
        market_correct=market_ok,
        market_ties=market_ties,
        market_brier_games=len(market_sq),
        market_brier=sum(market_sq) / len(market_sq) if market_sq else None,
        model_games=model_n,
        model_correct=model_ok,
        model_ties=model_ties,
        model_brier_games=len(model_sq),
        model_brier=sum(model_sq) / len(model_sq) if model_sq else None,
        head_to_head_games=h2h_n,
        head_to_head_model_correct=h2h_model,
        head_to_head_market_correct=h2h_market,
    )
    return summary, results


@dataclass(frozen=True)
class ModelComparison:
    """Elo versus the experimental forecast on identical rows, games and cutoffs."""

    games_with_both: int
    resolved: int
    elo_correct: int
    elo_ties: int
    experimental_correct: int
    experimental_ties: int
    elo_brier: Decimal | None
    experimental_brier: Decimal | None
    experimental_versions: tuple[str, ...]

    def lines(self) -> list[str]:
        def rate(correct: int, ties: int) -> str:
            picks = self.resolved - ties
            return f"{correct}/{picks}" if picks else "n/a"

        def brier(value: Decimal | None) -> str:
            return f"{value:.4f}" if value is not None else "n/a"

        versions = ", ".join(self.experimental_versions) or "none"
        return [
            f"Elo vs experimental ({versions}): {self.games_with_both} games with both forecasts "
            f"in one pregame observation; resolved {self.resolved}",
            f"  Favorite won: Elo {rate(self.elo_correct, self.elo_ties)} (ties {self.elo_ties}), experimental "
            f"{rate(self.experimental_correct, self.experimental_ties)} (ties {self.experimental_ties}); Brier: Elo "
            f"{brier(self.elo_brier)}, experimental {brier(self.experimental_brier)} (n={self.resolved})",
            "  Reported separately from market coverage. The experimental model is not promoted.",
        ]


def _favorite(home_code: str, away_code: str, home_probability: Decimal) -> str | None:
    if home_probability == HALF:
        return None
    return home_code if home_probability > HALF else away_code


def compare_models(
    observations: Sequence[Observation],
    outcomes: Mapping[str, Outcome],
    *,
    include_replay: bool = False,
) -> ModelComparison:
    """Score Elo and the experimental forecast on the latest row holding both, per game."""
    chosen = select_samples(observations, include_replay=include_replay).models
    resolved = elo_ok = elo_ties = exp_ok = exp_ties = 0
    elo_sq: list[Decimal] = []
    exp_sq: list[Decimal] = []
    for game_id, row in chosen.items():
        winner = _winner(outcomes, row)
        if winner is None:
            continue
        resolved += 1
        home_won = Decimal(1) if winner == row.home_code else Decimal(0)
        for probability, squares in ((row.home_win_probability, elo_sq),
                                     (row.experimental_home_win_probability, exp_sq)):
            squares.append((probability - home_won) ** 2)
        elo_pick = _favorite(row.home_code, row.away_code, row.home_win_probability)
        exp_pick = _favorite(row.home_code, row.away_code, row.experimental_home_win_probability)
        elo_ties += elo_pick is None
        exp_ties += exp_pick is None
        elo_ok += elo_pick == winner
        exp_ok += exp_pick == winner
    return ModelComparison(
        games_with_both=len(chosen),
        resolved=resolved,
        elo_correct=elo_ok,
        elo_ties=elo_ties,
        experimental_correct=exp_ok,
        experimental_ties=exp_ties,
        elo_brier=sum(elo_sq) / len(elo_sq) if elo_sq else None,
        experimental_brier=sum(exp_sq) / len(exp_sq) if exp_sq else None,
        experimental_versions=tuple(sorted({row.experimental_model_version for row in chosen.values()})),
    )


def write_results(path: Path, results: Iterable[GameResult]) -> None:
    columns = tuple(f.name for f in fields(GameResult))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for result in results:
            data = asdict(result)
            writer.writerow([_cell(data[name]) for name in columns])
