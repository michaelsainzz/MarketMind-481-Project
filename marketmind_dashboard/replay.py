"""Adapt the saved NBA-001 observation to the shared matchup pipeline."""

from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path

from . import elo
from .kalshi import parse_event
from .matching import match_game
from .models import DataError, Matchup
from .nba import Schedule, load_saved_schedule, parse_scoreboard


DEFAULT_SNAPSHOT = (
    Path(__file__).resolve().parents[1]
    / "docs/examples/nba-kalshi-pregame-2026-12-01.json"
)

DEFAULT_HISTORY = DEFAULT_SNAPSHOT.with_name("nba-elo-backtest-2026-12-01.json")


DECISION_TIME_KEY = "pregame_decision_time"


class ReplayError(ValueError):
    """The saved matchup cannot be replayed."""


def saved_decision_time(path: Path) -> datetime | None:
    """The snapshot's stored pregame decision time (MM-908-A), or ``None`` if it has none.

    Raises :class:`ReplayError` when the field is present but is not a
    timezone-aware ISO timestamp, so the comparison is suppressed rather than
    silently falling back to another clock.
    """
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ReplayError("The saved replay could not be read.") from exc
    raw = snapshot.get(DECISION_TIME_KEY) if isinstance(snapshot, dict) else None
    if raw is None:
        return None
    try:
        stamp = datetime.fromisoformat(raw)
    except (TypeError, ValueError) as exc:
        raise ReplayError("The saved pregame decision time is not a valid timestamp.") from exc
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ReplayError("The saved pregame decision time has no timezone.")
    return stamp


def load_replay(path: Path, *, history_path: Path | None = None) -> Matchup:
    """Load the saved matchup and optionally its Elo backtest."""
    matchup, _ = load_replay_with_history(path, history_path=history_path)
    return matchup


def load_replay_with_history(
    path: Path, *, history_path: Path | None = None,
) -> tuple[Matchup, Schedule | None]:
    """Return the matchup and the schedule snapshot if it could be loaded."""
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ReplayError("The saved replay could not be read. Check that the snapshot is present and valid JSON.") from exc

    try:
        scoreboard = snapshot["nba_scoreboard"]
        parsed = parse_scoreboard(
            {"scoreboard": {"gameDate": scoreboard["game_date"], "games": [scoreboard["game"]]}},
            source_url=scoreboard["source_url"],
            observed_at=datetime.fromisoformat(scoreboard["observed_at"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ReplayError("The saved replay is missing valid pregame NBA matchup data.") from exc

    game = parsed.games[0]
    if not game.is_pregame(parsed.source.observed_at):
        raise ReplayError("The saved replay is missing valid pregame NBA matchup data.")

    event = None
    try:
        market = snapshot["kalshi_event"]
        event = parse_event(
            market,
            source_url=market["source_url"],
            observed_at=datetime.fromisoformat(market["observed_at"]),
        )
    except (KeyError, TypeError, ValueError):
        # The NBA game can still be replayed without a usable market observation.
        pass

    if history_path is None:
        return match_game(game, event), None
    schedule = None
    try:
        schedule = load_saved_schedule(history_path)
        forecast = elo.predict(game, schedule, cutoff=parsed.source.observed_at, backtest=True)
    except DataError as exc:
        return replace(match_game(game, event), forecast_issue=str(exc)), schedule
    return match_game(game, event, forecast=forecast), schedule
