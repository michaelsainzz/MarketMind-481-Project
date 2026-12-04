"""Chronological, NBA-only regular-season Elo baseline."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta
from decimal import Decimal

from .models import DataError, Forecast, Game, NBA_FINAL, _aware
from .nba import Schedule


MODEL_VERSION = "nba-elo-v1"
INITIAL_RATING = 1500.0
UPDATE_FACTOR = 20.0
HOME_ADVANTAGE = 65.0
REPLAY_RESULT_BUFFER = timedelta(hours=24)


def _expected_home(home: float, away: float, *, neutral: bool) -> float:
    advantage = 0.0 if neutral else HOME_ADVANTAGE
    return 1.0 / (1.0 + 10 ** ((away - home - advantage) / 400.0))


def _eligible_finals(
    schedule: Schedule, game: Game, cutoff: datetime, *, backtest: bool
) -> list[Game]:
    """Choose distinct usable finals and order their rating updates by tipoff."""
    records: dict[str, Game] = {}
    conflicts: set[str] = set()
    for result in schedule.games:
        if (
            result.game_id == game.game_id
            or not result.game_id.startswith(game.game_id[:5])
            or result.status != NBA_FINAL
            or result.home_score is None
            or result.away_score is None
            or result.home_score == result.away_score
            or result.tipoff >= min(cutoff, schedule.source.observed_at)
        ):
            continue
        # The newer capture cannot prove an exact final publication time.
        if backtest and (
            cutoff - result.tipoff < REPLAY_RESULT_BUFFER
            or result.schedule_date >= game.schedule_date
        ):
            continue
        previous = records.setdefault(result.game_id, result)
        if previous != result:
            conflicts.add(result.game_id)
    return sorted(
        (result for game_id, result in records.items() if game_id not in conflicts),
        key=lambda result: (result.tipoff, result.game_id),
    )


def _probabilities(game: Game, results: Iterable[Game], *, neutral: bool) -> tuple[Decimal, Decimal]:
    """Apply the common Elo math to already sorted and eligible finals."""
    ratings = defaultdict(lambda: INITIAL_RATING)
    for result in results:
        home, away = result.home.code, result.away.code
        expected = _expected_home(ratings[home], ratings[away], neutral=result.is_neutral is True)
        actual = int(result.home_score > result.away_score)
        change = UPDATE_FACTOR * (actual - expected)
        ratings[home] += change
        ratings[away] -= change

    probability = _expected_home(ratings[game.home.code], ratings[game.away.code],
                                 neutral=neutral)
    home_probability = Decimal(f"{probability:.8f}")
    return home_probability, Decimal(1) - home_probability


def predict(game: Game, schedule: Schedule, *, cutoff: datetime, backtest: bool = False) -> Forecast:
    """Estimate a scheduled game's win probabilities from a season snapshot.

    A live snapshot proves the finals were observed by the cutoff. An offline
    reconstruction can reference a later capture only under the backtest policy.
    """
    _aware(cutoff, "forecast cutoff")
    if not game.is_pregame(cutoff):
        raise DataError("the game is outside the pregame forecast window")
    if not (len(game.game_id) == 10 and game.game_id.isascii()
            and game.game_id.isdigit() and game.game_id.startswith("002")):
        raise DataError("Elo supports NBA regular-season games")
    if game.source is not None and game.source.observed_at > cutoff:
        raise DataError("the NBA matchup was observed after the forecast cutoff")
    if not backtest and schedule.source.observed_at > cutoff:
        raise DataError("NBA final-score history was observed after the forecast cutoff")

    neutral = game.is_neutral
    if not backtest:
        # A newer schedule can establish that a lagging scoreboard is stale.
        for entry in schedule.games:
            if entry.game_id != game.game_id:
                continue
            if (
                not entry.is_scheduled
                or entry.tipoff != game.tipoff
                or entry.schedule_date != game.schedule_date
                or (entry.home.code, entry.away.code) != (game.home.code, game.away.code)
            ):
                raise DataError("NBA schedule and scoreboard disagree on the pregame matchup")
            if neutral is None:
                neutral = entry.is_neutral

    results = _eligible_finals(schedule, game, cutoff, backtest=backtest)
    if not results:
        raise DataError("no eligible NBA regular-season finals in the schedule snapshot")

    home_probability, away_probability = _probabilities(game, results, neutral=neutral is True)
    return Forecast(game.game_id, cutoff, home_probability, away_probability,
                    MODEL_VERSION, schedule.source)
