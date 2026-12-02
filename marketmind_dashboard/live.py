"""Join today's live NBA scoreboard with Kalshi team-winner events (NBA-003).

Every game goes through the shared :func:`match_game`, so live data gets the
same team, date, winner-rule and tipoff gating as replay. Fetches are
injectable for offline tests. The forecaster (for the NBA-006 Elo model)
receives only the NBA ``Game``; Kalshi data is never passed to it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from .fetching import Fetcher, fetch_json
from .kalshi import event_ticker_for_game, fetch_event_for_game
from .matching import match_game
from .models import DataError, Forecast, Game, MarketEvent, Matchup
from .nba import Scoreboard, fetch_scoreboard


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


def _forecast_for(game: Game, forecaster: Forecaster | None) -> tuple[Forecast | None, str | None]:
    if forecaster is None:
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
) -> LiveSlate:
    """Read today's NBA scoreboard and its Kalshi events.

    Raises :class:`DataError` when the NBA scoreboard itself cannot be read.
    """
    scoreboard = fetch_scoreboard(timeout=timeout, fetch=fetch)
    return build_slate(scoreboard, fetch=fetch, forecaster=forecaster, timeout=timeout)
