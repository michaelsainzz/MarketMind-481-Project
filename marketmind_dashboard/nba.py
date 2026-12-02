"""NBA public reads and payload parsers for the shared records.

Pinned origins are the ones verified in ``docs/tasks/NBA-001.md``. The ordinary
CDN/stats hosts returned 403/timeouts on the tested connection, so they are not
used here. Parsing is separated from fetching so tests and replays never need
the network.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from .fetching import Fetcher, fetch_json
from .models import (
    DataError,
    NBA_FINAL,
    NBA_IN_PROGRESS,
    Source,
    Team,
    Game,
    _aware,
    _date,
    _text,
)


SCOREBOARD_URL = (
    "https://nba-prod-us-east-1-mediaops-stats.s3.amazonaws.com"
    "/NBA/liveData/scoreboard/todaysScoreboard_00.json"
)
SCHEDULE_URL = (
    "https://nba-prod-us-east-1-mediaops-stats.s3.amazonaws.com"
    "/NBA/staticData/scheduleLeagueV2.json"
)


@dataclass(frozen=True)
class ScoreboardScore:
    away: int | None
    home: int | None


@dataclass(frozen=True)
class Scoreboard:
    """One day of NBA games plus the observation that produced it."""

    schedule_date: date
    games: tuple[Game, ...]
    source: Source
    scores: Mapping[str, ScoreboardScore] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _date(self.schedule_date, "schedule_date")


@dataclass(frozen=True)
class Schedule:
    """The season schedule, including final scores for completed games.

    ``skipped`` lists game IDs omitted because the feed had no canonical teams
    yet (for example TBD Emirates NBA Cup slots). Those games carry no identity
    to match or train on and are never invented.
    """

    season: str
    games: tuple[Game, ...]
    source: Source
    skipped: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _text(self.season, "season")


def _mapping(value: object, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise DataError(f"{field_name} must be a JSON object")
    return value


def _sequence(value: object, field_name: str) -> Sequence[Any]:
    if not isinstance(value, list):
        raise DataError(f"{field_name} must be a JSON array")
    return value


def _utc(value: object, field_name: str) -> datetime:
    text = _text(value, field_name)
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError as exc:
        raise DataError(f"{field_name} must be an ISO timestamp") from exc
    return _aware(stamp, field_name)


def _status(value: object, field_name: str = "gameStatus") -> int:
    if isinstance(value, bool):
        raise DataError(f"{field_name} must be an NBA game status")
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise DataError(f"{field_name} must be an NBA game status (1, 2 or 3)")


def _score(record: Mapping[str, Any], field_name: str) -> int | None:
    value = record.get("score")
    if value is None:
        return None
    if isinstance(value, bool):
        raise DataError(f"{field_name} must be a nonnegative integer")
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    if isinstance(value, int) and value >= 0:
        return value
    raise DataError(f"{field_name} must be a nonnegative integer")


def _team(record: object, side: str) -> Team:
    data = _mapping(record, f"{side} team")
    team_id = data.get("teamId")
    if team_id is not None and (not isinstance(team_id, int) or isinstance(team_id, bool)):
        raise DataError(f"{side} teamId must be an integer")
    return Team(
        code=_text(data.get("teamTricode"), f"{side} teamTricode"),
        city=_text(data.get("teamCity"), f"{side} teamCity"),
        name=_text(data.get("teamName"), f"{side} teamName"),
        team_id=team_id,
    )


def _has_canonical_teams(record: Mapping[str, Any]) -> bool:
    for side in ("homeTeam", "awayTeam"):
        team = record.get(side)
        if not isinstance(team, Mapping):
            return False
        code = team.get("teamTricode")
        if not isinstance(code, str) or not code.strip():
            return False
    return True


def _scores(record: Mapping[str, Any], status: int) -> tuple[int | None, int | None]:
    """Return final scores only; live/partial scores must not look final."""
    if status != NBA_FINAL:
        return None, None
    home = _mapping(record.get("homeTeam"), "homeTeam")
    away = _mapping(record.get("awayTeam"), "awayTeam")
    return _score(home, "home score"), _score(away, "away score")


def _live_score(team: Mapping[str, Any], field_name: str) -> int | None:
    try:
        return _score(team, field_name)
    except DataError:
        return None


def _scoreboard_game(raw: Mapping[str, Any], schedule_date: date, source: Source) -> Game:
    game_id = _text(raw.get("gameId"), "gameId")
    status = _status(raw.get("gameStatus"))
    home_score, away_score = _scores(raw, status)
    return Game(
        game_id=game_id,
        schedule_date=schedule_date,
        tipoff=_utc(raw.get("gameTimeUTC"), "gameTimeUTC"),
        status=status,
        status_text=_text(raw.get("gameStatusText"), "gameStatusText"),
        home=_team(raw.get("homeTeam"), "home"),
        away=_team(raw.get("awayTeam"), "away"),
        home_score=home_score,
        away_score=away_score,
        source=source,
        is_neutral=raw.get("isNeutral") if isinstance(raw.get("isNeutral"), bool) else None,
    )


def parse_scoreboard(
    payload: Mapping[str, Any], *, source_url: str, observed_at: datetime
) -> Scoreboard:
    """Parse the live scoreboard document into game records."""
    document = _mapping(payload, "payload")
    scoreboard = _mapping(document.get("scoreboard"), "scoreboard")
    schedule_date = _date_from_iso(
        _text(scoreboard.get("gameDate"), "scoreboard gameDate")
    )
    source = Source(source_url, observed_at)
    games: list[Game] = []
    scores: dict[str, ScoreboardScore] = {}
    for record in _sequence(scoreboard.get("games"), "scoreboard games"):
        raw = _mapping(record, "scoreboard game")
        game = _scoreboard_game(raw, schedule_date, source)
        games.append(game)
        if game.status == NBA_IN_PROGRESS:
            scores[game.game_id] = ScoreboardScore(
                away=_live_score(raw["awayTeam"], "away score"),
                home=_live_score(raw["homeTeam"], "home score"),
            )
        elif game.status == NBA_FINAL:
            scores[game.game_id] = ScoreboardScore(away=game.away_score, home=game.home_score)
    return Scoreboard(schedule_date, tuple(games), source, scores)


def _date_from_iso(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise DataError(f"Expected an ISO date, got {value!r}") from exc


def _schedule_date(value: object) -> date:
    text = _text(value, "schedule gameDate")
    for layout in ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, layout).date()
        except ValueError:
            continue
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise DataError(f"Unrecognized schedule gameDate {text!r}") from exc


def _schedule_game(record: object, schedule_date: date, source: Source) -> Game:
    raw = _mapping(record, "schedule game")
    game_id = _text(raw.get("gameId"), "gameId")
    status = _status(raw.get("gameStatus"))
    home_score, away_score = _scores(raw, status)
    return Game(
        game_id=game_id,
        schedule_date=schedule_date,
        tipoff=_utc(raw.get("gameDateTimeUTC"), "gameDateTimeUTC"),
        status=status,
        status_text=_text(raw.get("gameStatusText"), "gameStatusText"),
        home=_team(raw.get("homeTeam"), "home"),
        away=_team(raw.get("awayTeam"), "away"),
        home_score=home_score,
        away_score=away_score,
        source=source,
        is_neutral=raw.get("isNeutral") if isinstance(raw.get("isNeutral"), bool) else None,
    )


def parse_schedule(
    payload: Mapping[str, Any], *, source_url: str, observed_at: datetime
) -> Schedule:
    """Parse the season schedule into games with final scores where available."""
    document = _mapping(payload, "payload")
    league = _mapping(document.get("leagueSchedule"), "leagueSchedule")
    source = Source(source_url, observed_at)
    games: list[Game] = []
    skipped: list[str] = []
    for group in _sequence(league.get("gameDates"), "leagueSchedule gameDates"):
        entry = _mapping(group, "schedule game date")
        schedule_date = _schedule_date(entry.get("gameDate"))
        for record in _sequence(entry.get("games"), "schedule games"):
            raw = _mapping(record, "schedule game")
            game_id = raw.get("gameId")
            if not _has_canonical_teams(raw):
                skipped.append(str(game_id or "unknown"))
                continue
            games.append(_schedule_game(raw, schedule_date, source))
    return Schedule(
        season=_text(league.get("seasonYear"), "seasonYear"),
        games=tuple(games),
        source=source,
        skipped=tuple(skipped),
    )


def fetch_scoreboard(
    *, timeout: float = 20.0, fetch: Fetcher = fetch_json
) -> Scoreboard:
    payload, observed_at = fetch(SCOREBOARD_URL, timeout=timeout)
    return parse_scoreboard(payload, source_url=SCOREBOARD_URL, observed_at=observed_at)


def fetch_schedule(*, timeout: float = 40.0, fetch: Fetcher = fetch_json) -> Schedule:
    payload, observed_at = fetch(SCHEDULE_URL, timeout=timeout)
    return parse_schedule(payload, source_url=SCHEDULE_URL, observed_at=observed_at)


def load_saved_schedule(path: Path) -> Schedule:
    """Read a saved NBA schedule and preserve the original observation time."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return parse_schedule(
            saved["payload"], source_url=saved["source_url"],
            observed_at=datetime.fromisoformat(saved["observed_at"]),
        )
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise DataError(f"Could not read schedule file {path}: {exc}") from exc
