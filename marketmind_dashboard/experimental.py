"""Serve the frozen MM-902 statistical forecast beside Elo (MM-908 pilot).

The **Statistical Win Forecast (Experimental)** is the MM-902 full logistic
model (``nba-logistic-full-v1``). The reviewed freeze's fitted coefficients
ship in :data:`BUNDLED_ARTIFACT`; ``MARKETMIND_MM902_FROZEN`` may point at
another copy instead. Either way only the reviewed freeze ID is accepted.
Without a valid artifact, the panel shows why and Elo keeps working.

Serving contract, matching the MM-901 feature formulas the model was trained on:

* The forecast exists only when the unchanged Elo forecast exists for the same
  game and qualifies as pregame. It uses Elo's cutoff, schedule snapshot and
  eligible finals, so both forecasts share one information boundary.
* ``elo_home_log_odds`` is Elo's home probability clipped to
  ``[LOGIT_CLIP, 1 - LOGIT_CLIP]`` and converted to log-odds.
* For each window N in (5, 10), ``win_rate_diff_N`` is (home wins minus away
  wins) / N and ``point_diff_diff_N`` is (home margin sum minus away margin
  sum) / N over each team's last N eligible finals. With fewer than N finals
  for either team both values are missing (``insufficient_history``) and the
  model applies the training mean, exactly as in MM-902.
* Rest, back-to-back and neutral-venue inputs were unavailable in the MM-901
  cohort and are not model inputs.

Kalshi data is never an input. The model is experimental: on the 2025-26
holdout it improved Brier score over both Elo references but missed the
calibration gate (MM-902).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from math import log
import os
from pathlib import Path

from . import elo
from .historical import LOGIT_CLIP, WINDOWS
from .models import DataError, Forecast, Game
from .nba import Schedule
from .statistical_experiment import FEATURES, FULL, PROTOCOL_VERSION, _read_frozen
from .statistical_model import LogisticModel


MODEL_VERSION = FULL
PANEL_TITLE = "Statistical Win Forecast (Experimental)"
ARTIFACT_ENV = "MARKETMIND_MM902_FROZEN"
# The reviewed freeze's fitted coefficients, committed so a fresh clone can show
# the panel. Row-level forecasts and holdout results stay private.
BUNDLED_ARTIFACT = Path(__file__).resolve().parent / "models" / "mm902-58b2c748765ce3b8-frozen.json"
# Freeze recorded in docs/tasks/MM-902.md after independent pre-holdout review.
REVIEWED_FREEZE_ID = "58b2c748765ce3b8c3a9698c566b2f69fc5de38a11af16b4e1217eafb2d8f9a7"
INPUTS = FEATURES[FULL]
INPUT_LABELS = {
    "elo_home_log_odds": "Elo home log-odds",
    "point_diff_diff_5": "Point differential, last 5 (home − away)",
    "win_rate_diff_5": "Win rate, last 5 (home − away)",
    "point_diff_diff_10": "Point differential, last 10 (home − away)",
    "win_rate_diff_10": "Win rate, last 10 (home − away)",
}
EXCLUDED_INPUTS = "Rest, back-to-back and neutral venue (unavailable in the MM-901 training cohort)"


@dataclass(frozen=True)
class FrozenModel:
    """The reviewed full model and the provenance needed to cite it."""

    model: LogisticModel
    freeze_id: str
    protocol_version: str
    path: Path


@dataclass(frozen=True)
class ExperimentalForecast:
    """One experimental forecast with its inputs and their availability."""

    forecast: Forecast
    freeze_id: str
    values: dict[str, float | None]
    missing: dict[str, str]
    history_counts: dict[str, int]

    @property
    def short_freeze_id(self) -> str:
        return self.freeze_id[:16]


def load_frozen(path: Path, *, expected_freeze_id: str | None = None) -> FrozenModel:
    """Read a frozen MM-902 artifact, verify its hash and protocol, and pin the freeze.

    ``expected_freeze_id`` defaults to :data:`REVIEWED_FREEZE_ID`, read at call time.
    """
    expected_freeze_id = expected_freeze_id or REVIEWED_FREEZE_ID
    try:
        frozen, models = _read_frozen(Path(path))
    except OSError as exc:
        raise DataError(f"the MM-902 model artifact could not be read: {exc}") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise DataError(f"the MM-902 model artifact is invalid: {exc}") from exc
    if frozen["freeze_id"] != expected_freeze_id:
        raise DataError("the MM-902 model artifact is not the reviewed freeze "
                        f"({frozen['freeze_id'][:16]}… instead of {expected_freeze_id[:16]}…)")
    return FrozenModel(models[FULL], frozen["freeze_id"], PROTOCOL_VERSION, Path(path))


def artifact_location(environ: dict[str, str] | None = None) -> str:
    """``MARKETMIND_MM902_FROZEN`` if set, else the bundled artifact if present, else ``""``.

    :data:`BUNDLED_ARTIFACT` is read at call time.
    """
    environ = os.environ if environ is None else environ
    location = environ.get(ARTIFACT_ENV, "").strip()
    if location:
        return location
    return str(BUNDLED_ARTIFACT) if BUNDLED_ARTIFACT.is_file() else ""


def configured_model(environ: dict[str, str] | None = None) -> tuple[FrozenModel | None, str | None]:
    """Load the artifact from ``MARKETMIND_MM902_FROZEN`` or the bundled copy, or explain why not."""
    location = artifact_location(environ)
    if not location:
        return None, (f"The MM-902 model artifact is missing from this copy of the repository "
                      f"({BUNDLED_ARTIFACT.name}). Restore it, or set {ARTIFACT_ENV} to the "
                      "reviewed frozen.json, to enable this panel.")
    try:
        return load_frozen(Path(location)), None
    except DataError as exc:
        return None, f"Model unavailable: {exc}."


def _margin(result: Game, team_code: str) -> int:
    margin = result.home_score - result.away_score
    return margin if result.home.code == team_code else -margin


def build_inputs(
    game: Game, finals: list[Game], elo_forecast: Forecast,
) -> tuple[dict[str, float | None], dict[str, str], dict[str, int]]:
    """Compute the five MM-902 inputs from Elo and the eligible finals (sorted by tipoff)."""
    histories: dict[str, list[Game]] = defaultdict(list)
    for result in finals:
        histories[result.home.code].append(result)
        histories[result.away.code].append(result)
    home_history, away_history = histories[game.home.code], histories[game.away.code]

    home = float(elo_forecast.home_win_probability)
    clipped = min(1 - LOGIT_CLIP, max(LOGIT_CLIP, home))
    values: dict[str, float | None] = {"elo_home_log_odds": log(clipped / (1 - clipped))}
    missing: dict[str, str] = {}
    for window in WINDOWS:
        rate_key, points_key = f"win_rate_diff_{window}", f"point_diff_diff_{window}"
        recent_home, recent_away = home_history[-window:], away_history[-window:]
        if min(len(recent_home), len(recent_away)) < window:
            values[rate_key] = values[points_key] = None
            missing[rate_key] = missing[points_key] = "insufficient_history"
            continue
        home_margins = [_margin(item, game.home.code) for item in recent_home]
        away_margins = [_margin(item, game.away.code) for item in recent_away]
        values[rate_key] = (sum(m > 0 for m in home_margins) - sum(m > 0 for m in away_margins)) / window
        values[points_key] = (sum(home_margins) - sum(away_margins)) / window
    counts = {game.home.code: len(home_history), game.away.code: len(away_history)}
    return {key: values[key] for key in INPUTS}, missing, counts


def predict(
    frozen: FrozenModel, game: Game, schedule: Schedule, elo_forecast: Forecast | None,
    *, backtest: bool = False,
) -> ExperimentalForecast:
    """Forecast one scheduled game at Elo's cutoff from the same eligible finals."""
    if elo_forecast is None or elo_forecast.model_version != elo.MODEL_VERSION:
        raise DataError("the experimental forecast requires an eligible Elo forecast for this game")
    if not elo_forecast.is_pregame(game) or not game.is_pregame(elo_forecast.cutoff):
        raise DataError("the game is outside the pregame forecast window")
    finals = elo._eligible_finals(schedule, game, elo_forecast.cutoff, backtest=backtest)
    values, missing, counts = build_inputs(game, finals, elo_forecast)
    home = Decimal(f"{frozen.model.predict([values[key] for key in INPUTS]):.8f}")
    forecast = Forecast(game.game_id, elo_forecast.cutoff, home, Decimal(1) - home,
                        MODEL_VERSION, schedule.source)
    return ExperimentalForecast(forecast, frozen.freeze_id, values, missing, counts)


def for_game(
    frozen: FrozenModel | None, game: Game, schedule: Schedule | None, elo_forecast: Forecast | None,
    *, backtest: bool = False,
) -> tuple[ExperimentalForecast | None, str | None]:
    """Return the experimental forecast or the reason it is unavailable; never raises DataError."""
    if frozen is None:
        return None, "The MM-902 model artifact is not loaded."
    if schedule is None:
        return None, "NBA final-score history is unavailable."
    try:
        return predict(frozen, game, schedule, elo_forecast, backtest=backtest), None
    except DataError as exc:
        return None, f"Forecast unavailable: {exc}."
