"""Join today's live NBA scoreboard with Kalshi team-winner events (NBA-003).

Every game goes through the shared :func:`match_game`, so live data gets the
same team, date, winner-rule and tipoff gating as replay. Fetches are
injectable for offline tests. The forecaster (for the NBA-006 Elo model)
receives only the NBA ``Game``; Kalshi data is never passed to it. When a
frozen MM-902 model is supplied, the experimental forecast (MM-908) is computed
from the same schedule snapshot and cutoff as Elo, only where Elo qualifies.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Callable

from . import elo, experimental
from .fetching import Fetcher, fetch_json
from .kalshi import event_ticker_for_game, fetch_event_for_game
from .matching import match_game
from .models import DataError, Forecast, Game, MarketEvent, Matchup
from .nba import Schedule, Scoreboard, fetch_scoreboard


Forecaster = Callable[[Game], "Forecast | None"]


def utc_now() -> datetime:
    """The current time; the dashboard checks tipoff against it on every render."""
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class LiveSlate:
    """Matchups for one NBA scoreboard day plus per-game read/forecast errors.

    ``events`` keeps each game's fetched Kalshi event by game ID, including
    games the pregame gate rejected, so the dashboard can show current asks.
    """

    scoreboard: Scoreboard
    matchups: tuple[Matchup, ...]
    errors: dict[str, str]
    events: dict[str, MarketEvent] = field(default_factory=dict)
    experimental: dict[str, experimental.ExperimentalForecast] = field(default_factory=dict)
    experimental_issues: dict[str, str] = field(default_factory=dict)


def _forecast_for(game: Game, forecaster: Forecaster | None) -> tuple[Forecast | None, str | None]:
    if (forecaster is None or not game.is_scheduled
            or (game.source is not None and not game.is_pregame(game.source.observed_at))):
        return None, None
    try:
        return forecaster(game), None
    except (DataError, ValueError) as exc:
        return None, f"forecast unavailable: {exc}"


def build_slate(
    scoreboard: Scoreboard,
    *,
    fetch: Fetcher = fetch_json,
    forecaster: Forecaster | None = None,
    timeout: float = 20.0,
) -> LiveSlate:
    """Fetch each game's expected Kalshi event and gate it with ``match_game``.

    A failed or malformed Kalshi read affects only that game, which is matched
    with no market and keeps its reason in ``errors``.
    """
    matchups: list[Matchup] = []
    errors: dict[str, str] = {}
    events: dict[str, MarketEvent] = {}
    for game in scoreboard.games:
        notes: list[str] = []
        forecast, forecast_error = _forecast_for(game, forecaster)
        if forecast_error:
            notes.append(forecast_error)
        try:
            event = fetch_event_for_game(game, timeout=timeout, fetch=fetch)
        except DataError as exc:
            event = None
            notes.append(f"Kalshi {event_ticker_for_game(game)} unavailable: {exc}")
        if event is not None:
            events[game.game_id] = event
        if notes:
            errors[game.game_id] = "; ".join(notes)
        matchups.append(match_game(game, event, forecast=forecast))
    return LiveSlate(scoreboard, tuple(matchups), errors, events)


def load_live_slate(
    *,
    fetch: Fetcher = fetch_json,
    forecaster: Forecaster | None = None,
    timeout: float = 20.0,
    schedule_loader: Callable[[], Schedule] | None = None,
    experimental_model: experimental.FrozenModel | None = None,
) -> LiveSlate:
    """Read today's NBA scoreboard, Kalshi events, and optional Elo history.

    Raises :class:`DataError` when the NBA scoreboard itself cannot be read.
    """
    scoreboard = fetch_scoreboard(timeout=timeout, fetch=fetch)
    schedule = None
    if (forecaster is None and schedule_loader is not None
            and any(game.is_pregame(scoreboard.source.observed_at) for game in scoreboard.games)):
        scoreboard, forecaster, schedule = _elo_for_slate(scoreboard, schedule_loader)
    slate = build_slate(scoreboard, fetch=fetch, forecaster=forecaster, timeout=timeout)
    if experimental_model is None:
        return slate
    return attach_experimental(slate, experimental_model, schedule)


def attach_experimental(
    slate: LiveSlate, frozen: experimental.FrozenModel, schedule: Schedule | None,
) -> LiveSlate:
    """Add an experimental forecast, or its reason, for every pregame matchup."""
    forecasts: dict[str, experimental.ExperimentalForecast] = {}
    issues: dict[str, str] = {}
    for matchup in slate.matchups:
        game = matchup.game
        if not game.is_scheduled:
            continue  # The dashboard already withdraws forecasts for started games.
        result, issue = experimental.for_game(frozen, game, schedule, matchup.forecast)
        if result is not None:
            forecasts[game.game_id] = result
        elif issue:
            issues[game.game_id] = issue
    return replace(slate, experimental=forecasts, experimental_issues=issues)


def _elo_for_slate(
    scoreboard: Scoreboard, schedule_loader: Callable[[], Schedule],
) -> tuple[Scoreboard, Forecaster, Schedule | None]:
    try:
        schedule = schedule_loader()
    except DataError as error:
        reason = f"NBA final-score history could not be loaded: {error}"

        def unavailable(_game: Game) -> Forecast:
            raise DataError(reason)

        return scoreboard, unavailable, None

    cutoff = max(scoreboard.source.observed_at, schedule.source.observed_at)

    def predict(game: Game) -> Forecast:
        return elo.predict(game, schedule, cutoff=cutoff)

    if schedule.source.observed_at >= scoreboard.source.observed_at:
        scoreboard = _apply_confirmed_starts(scoreboard, schedule)
    return scoreboard, predict, schedule


def _apply_confirmed_starts(scoreboard: Scoreboard, schedule: Schedule) -> Scoreboard:
    """Fail closed when newer NBA history confirms a scheduled matchup started."""
    started = {
        (game.game_id, game.schedule_date, game.home.code, game.away.code): game
        for game in schedule.games if not game.is_scheduled
    }
    games = []
    for game in scoreboard.games:
        confirmation = started.get((game.game_id, game.schedule_date, game.home.code, game.away.code))
        if game.is_scheduled and confirmation is not None:
            game = replace(game, status=confirmation.status, status_text=confirmation.status_text,
                           source=schedule.source)
        games.append(game)
    return replace(scoreboard, games=tuple(games))
