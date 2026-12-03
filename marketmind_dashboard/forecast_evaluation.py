"""Statistical evaluation and paired comparison for pregame NBA forecasts.

This module extends the Phase 0 evaluation foundation without altering
``evaluation.py`` or ``models.py``. All computations use the Python standard
library, separate model probabilities from market prices, enforce pregame
cutoffs when schedule tipoffs are provided, and preserve explicit cohort
coverage accounting.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
import math
import random
import statistics
from typing import Iterable, Mapping, Sequence

from .evaluation import HALF, Outcome, outcomes_from_games
from .models import DataError, Forecast, Game, Source, _aware, _text

__all__ = [
    "DEFAULT_BOOTSTRAP_SEED",
    "DEFAULT_CONFIDENCE_LEVEL",
    "DEFAULT_LOG_LOSS_EPS",
    "DEFAULT_MIN_BIN_COUNT",
    "DEFAULT_N_BINS",
    "PROB_SUM_TOLERANCE",
    "UNCERTAINTY_ASSUMPTIONS",
    "CalibrationBin",
    "CalibrationSummary",
    "CoverageReport",
    "CutoffMismatch",
    "EvaluationReport",
    "ExclusionRecord",
    "PairedAlignment",
    "PairedComparisonReport",
    "PairedUncertainty",
    "align_paired_forecasts",
    "compare_forecasts",
    "compare_formal_experiments",
    "evaluate_forecasts",
    "evaluate_formal_experiment",
    "outcomes_from_games",
    "validate_forecast",
    "validate_probability",
]

DEFAULT_LOG_LOSS_EPS: float = 1e-6
PROB_SUM_TOLERANCE: Decimal = Decimal("0.000001")
DEFAULT_N_BINS: int = 10
DEFAULT_MIN_BIN_COUNT: int = 10
DEFAULT_CONFIDENCE_LEVEL: float = 0.95
DEFAULT_BOOTSTRAP_SEED: int = 481

UNCERTAINTY_ASSUMPTIONS: tuple[str, ...] = (
    "Assumes game-level paired score differences are independent and identically distributed (i.i.d.).",
    (
        "Analytic confidence intervals use normal z-quantiles rather than Student-t quantiles, "
        "which understates small-sample uncertainty and ignores skewness in clipped log-loss differences."
    ),
    "Unweighted game-level bootstrap resampling ignores within-slate and same-day correlation.",
    "Repeated team appearances across a season induce cross-game team-level dependence.",
    (
        "Overlapping prior-game histories in Elo (nba-elo-v1) and expanding/walk-forward "
        "supervised models make effective sample size smaller than nominal n."
    ),
)

_ZERO = Decimal(0)
_ONE = Decimal(1)


@dataclass(frozen=True)
class ExclusionRecord:
    """One excluded submission, expected game, or paired alignment conflict."""

    game_id: str | None
    reason: str
    detail: str
    model_version: str | None = None


@dataclass(frozen=True)
class CoverageReport:
    """Cohort coverage accounting for a single forecast evaluation run."""

    cohort_defined: bool
    expected_games: int
    submitted_rows: int
    valid_predictions: int
    evaluated_games: int
    missing_predictions: int
    invalid_predictions: int
    unkeyed_invalid_rows: int
    duplicate_game_ids: int
    duplicate_rows: int
    unexpected_predictions: int
    unresolved_outcomes: int
    invalid_outcomes: int
    team_mismatches: int
    accuracy_games: int
    ties_excluded: int
    prediction_coverage: float | None
    evaluated_coverage: float | None
    exclusions: tuple[ExclusionRecord, ...]


@dataclass(frozen=True)
class CalibrationBin:
    """One fixed probability bin for reliability and calibration diagnostics."""

    bin_index: int
    lower: float
    upper: float
    upper_inclusive: bool
    count: int
    mean_predicted: float | None
    empirical_rate: float | None
    abs_gap: float | None
    signed_bias: float | None
    is_sparse: bool


@dataclass(frozen=True)
class CalibrationSummary:
    """Aggregate reliability metrics across all probability bins."""

    n_bins: int
    min_bin_count: int
    non_empty_bins: int
    sparse_bins: int
    ece: float | None
    mce: float | None
    calibration_bias: float | None
    bins: tuple[CalibrationBin, ...]


@dataclass(frozen=True)
class EvaluationReport:
    """Complete single-model evaluation result with coverage and calibration."""

    model_version: str | None
    coverage: CoverageReport
    accuracy: float | None
    accuracy_correct: int
    accuracy_games: int
    ties_excluded: int
    brier_score: float | None
    log_loss: float | None
    log_loss_eps: float
    calibration: CalibrationSummary


@dataclass(frozen=True)
class PairedUncertainty:
    """Paired mean difference and uncertainty intervals across shared games.

    Limitations:
        Intervals treat game-level score differences as i.i.d. and use normal
        ``z``-quantiles instead of Student-``t`` quantiles (understating small-``n``
        uncertainty and ignoring skewness in clipped log-loss differences).
        Unweighted game-level bootstrap ignores within-slate / same-day
        correlation, repeated team appearances across a season induce team-level
        dependence, and overlapping prior-game histories in Elo (``nba-elo-v1``)
        and expanding/walk-forward supervised models make effective sample size
        smaller than nominal ``n``. See ``UNCERTAINTY_ASSUMPTIONS``.
    """

    n: int
    mean_diff: float | None
    se: float | None
    confidence_level: float
    ci_lower: float | None
    ci_upper: float | None
    bootstrap_ci_lower: float | None
    bootstrap_ci_upper: float | None
    bootstrap_samples: int | None
    bootstrap_seed: int | None
    assumptions: tuple[str, ...] = UNCERTAINTY_ASSUMPTIONS


@dataclass(frozen=True)
class CutoffMismatch:
    """A shared game whose two forecasts were generated at different cutoffs."""

    game_id: str
    cutoff_a: datetime
    cutoff_b: datetime


@dataclass(frozen=True)
class PairedAlignment:
    """Alignment of two forecast sets on shared resolved games and cutoffs."""

    paired_games: tuple[str, ...]
    only_in_a: tuple[str, ...]
    only_in_b: tuple[str, ...]
    cutoff_mismatches: tuple[CutoffMismatch, ...]
    coverage_a: CoverageReport
    coverage_b: CoverageReport
    paired_exclusions: tuple[ExclusionRecord, ...]


@dataclass(frozen=True)
class PairedComparisonReport:
    """Head-to-head and standalone comparison between two forecast models.

    ``paired_accuracy_a``, ``paired_accuracy_b``, and ``accuracy_delta`` are
    computed strictly on the shared non-tied McNemar cohort (``mcnemar_games``),
    whereas ``paired_a`` and ``paired_b`` report per-model summaries over all
    ``alignment.paired_games``.
    """

    alignment: PairedAlignment
    paired_a: EvaluationReport
    paired_b: EvaluationReport
    standalone_a: EvaluationReport
    standalone_b: EvaluationReport
    brier_delta: float | None
    log_loss_delta: float | None
    accuracy_delta: float | None
    both_correct: int
    both_wrong: int
    a_only_correct: int
    b_only_correct: int
    mcnemar_games: int
    paired_accuracy_ties_excluded: int
    brier_uncertainty: PairedUncertainty
    log_loss_uncertainty: PairedUncertainty
    paired_accuracy_a: float | None = None
    paired_accuracy_b: float | None = None


def _require_nonempty_str(value: object, field_name: str) -> str:
    return _text(value, field_name)


def _require_int(value: object, field_name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DataError(f"{field_name} must be an integer")
    if minimum is not None and value < minimum:
        raise DataError(f"{field_name} must be at least {minimum}")
    return value


def _require_bool(value: object, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise DataError(f"{field_name} must be a boolean")
    return value


def _validate_team_code(value: object, field_name: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 3
        or not value.isascii()
        or not value.isalpha()
        or not value.isupper()
    ):
        raise DataError(f"{field_name} must be a three-letter uppercase NBA tricode")
    return value


def _parse_datetime(value: object, field_name: str) -> datetime:
    if isinstance(value, datetime):
        return _aware(value, field_name)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip())
        except ValueError as exc:
            raise DataError(f"{field_name} must be an ISO timestamp") from exc
        return _aware(parsed, field_name)
    raise DataError(f"{field_name} must be a timezone-aware datetime")


def _validate_source(value: object) -> Source | None:
    if value is None:
        return None
    if isinstance(value, Source):
        Source(value.url, value.observed_at)
        return value
    if isinstance(value, Mapping):
        if "url" not in value or "observed_at" not in value:
            raise DataError("source mapping must contain url and observed_at")
        observed_at = _parse_datetime(value["observed_at"], "observed_at")
        return Source(value["url"], observed_at)
    raise DataError("source must be a Source, mapping, or None")


def validate_probability(value: object, field_name: str) -> Decimal:
    """Validate a probability as a finite Decimal in [0, 1], rejecting bools."""
    if isinstance(value, bool):
        raise DataError(f"{field_name} must not be a boolean")
    if value is None:
        raise DataError(f"{field_name} must not be None")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise DataError(f"{field_name} must be a finite probability in [0, 1]")
        number = Decimal(str(value))
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise DataError(f"{field_name} must be a number")
        try:
            number = Decimal(stripped)
        except InvalidOperation as exc:
            raise DataError(f"{field_name} must be a number") from exc
    else:
        raise DataError(f"{field_name} must be a number")

    if not number.is_finite() or not _ZERO <= number <= _ONE:
        raise DataError(f"{field_name} must be a finite probability in [0, 1]")
    return number


def validate_forecast(item: Forecast | Mapping[str, object]) -> Forecast:
    """Validate a Forecast instance defensively or parse a forecast mapping."""
    if isinstance(item, Forecast):
        _require_nonempty_str(item.game_id, "forecast game_id")
        _aware(item.cutoff, "forecast cutoff")
        _require_nonempty_str(item.model_version, "model_version")
        home = validate_probability(item.home_win_probability, "home_win_probability")
        away = validate_probability(item.away_win_probability, "away_win_probability")
        if abs(home + away - _ONE) > PROB_SUM_TOLERANCE:
            raise DataError("forecast probabilities must sum to one")
        _validate_source(item.source)
        return item

    if isinstance(item, Mapping):
        required = (
            "game_id",
            "cutoff",
            "home_win_probability",
            "away_win_probability",
            "model_version",
        )
        for key in required:
            if key not in item:
                raise DataError(f"missing required forecast field: {key}")
        game_id = _require_nonempty_str(item["game_id"], "forecast game_id")
        cutoff = _parse_datetime(item["cutoff"], "forecast cutoff")
        home = validate_probability(item["home_win_probability"], "home_win_probability")
        away = validate_probability(item["away_win_probability"], "away_win_probability")
        if abs(home + away - _ONE) > PROB_SUM_TOLERANCE:
            raise DataError("forecast probabilities must sum to one")
        model_version = _require_nonempty_str(item["model_version"], "model_version")
        source = _validate_source(item.get("source"))
        return Forecast(
            game_id=game_id,
            cutoff=cutoff,
            home_win_probability=home,
            away_win_probability=away,
            model_version=model_version,
            source=source,
        )

    raise DataError(f"forecast entry must be Forecast or Mapping, got {type(item).__name__}")


def _validate_eps(eps: object) -> float:
    if isinstance(eps, bool) or not isinstance(eps, (int, float, Decimal)):
        raise DataError("eps must be a finite number in (0, 0.5)")
    value = float(eps)
    if not math.isfinite(value) or not (0.0 < value < 0.5):
        raise DataError("eps must be in (0, 0.5)")
    return value


def _validate_outcomes_contract(outcomes: object) -> Mapping[str, Outcome]:
    if not isinstance(outcomes, Mapping):
        raise DataError("outcomes must be a mapping keyed by game_id")
    for key, outcome in outcomes.items():
        _require_nonempty_str(key, "outcomes key")
        if not isinstance(outcome, Outcome):
            raise DataError("outcomes values must be Outcome instances")
        if key != outcome.game_id:
            raise DataError(
                f"outcomes key {key!r} does not match outcome.game_id {outcome.game_id!r}"
            )
    return outcomes


def _validate_outcome_data(outcome: Outcome) -> str | None:
    """Return an error reason string if Outcome violates data rules, else None."""
    if not isinstance(outcome.game_id, str) or not outcome.game_id.strip():
        return "outcome.game_id must be nonempty text"
    try:
        away = _validate_team_code(outcome.away_code, "outcome.away_code")
        home = _validate_team_code(outcome.home_code, "outcome.home_code")
        winner = _validate_team_code(outcome.winner_code, "outcome.winner_code")
    except DataError as exc:
        return str(exc)
    if away == home:
        return "outcome away_code and home_code must differ"
    for score, label in (
        (outcome.away_score, "outcome.away_score"),
        (outcome.home_score, "outcome.home_score"),
    ):
        if isinstance(score, bool) or not isinstance(score, int) or score < 0:
            return f"{label} must be a nonnegative integer"
    if outcome.away_score == outcome.home_score:
        return "outcome away_score and home_score must not be tied"
    expected_winner = home if outcome.home_score > outcome.away_score else away
    if winner != expected_winner:
        return f"outcome.winner_code {winner!r} disagrees with scores ({expected_winner!r})"
    return None


@dataclass(frozen=True)
class _CohortSpec:
    defined: bool
    expected_ids: tuple[str, ...]
    expected_set: frozenset[str]
    game_objects: Mapping[str, Game]
    expected_teams: Mapping[str, tuple[str, str]]


def _build_cohort_spec(
    expected_games: Iterable[str | Game] | Mapping[str, Game] | None,
    forecast_teams: Mapping[str, tuple[str, str]] | None,
) -> _CohortSpec:
    expected_ids: list[str] = []
    seen: set[str] = set()
    game_objects: dict[str, Game] = {}
    game_teams: dict[str, tuple[str, str]] = {}

    if expected_games is not None:
        if isinstance(expected_games, (str, bytes, bytearray)):
            raise DataError("expected_games must be an iterable of game IDs or Games, not str/bytes")
        if isinstance(expected_games, Mapping):
            items: Iterable[str | Game] = expected_games.values()
            for key, value in expected_games.items():
                _require_nonempty_str(key, "expected_games key")
                if not isinstance(value, Game):
                    raise DataError("expected_games mapping values must be Game instances")
                if key != value.game_id:
                    raise DataError(
                        f"expected_games key {key!r} does not match game.game_id {value.game_id!r}"
                    )
        else:
            items = expected_games

        for item in items:
            if isinstance(item, Game):
                gid = _require_nonempty_str(item.game_id, "expected game_id")
                _aware(item.tipoff, "game tipoff")
                away_code = _validate_team_code(item.away.code, "game away.code")
                home_code = _validate_team_code(item.home.code, "game home.code")
                if away_code == home_code:
                    raise DataError("game away and home teams must differ")
                if gid in seen:
                    raise DataError(f"duplicate game_id in expected_games: {gid!r}")
                seen.add(gid)
                expected_ids.append(gid)
                game_objects[gid] = item
                game_teams[gid] = (away_code, home_code)
            elif isinstance(item, str):
                gid = _require_nonempty_str(item, "expected game_id")
                if gid in seen:
                    raise DataError(f"duplicate game_id in expected_games: {gid!r}")
                seen.add(gid)
                expected_ids.append(gid)
            else:
                raise DataError(
                    f"expected_games entries must be str or Game, got {type(item).__name__}"
                )

    merged_teams: dict[str, tuple[str, str]] = dict(game_teams)
    if forecast_teams is not None:
        if not isinstance(forecast_teams, Mapping):
            raise DataError("forecast_teams must be a mapping")
        for gid, pair in forecast_teams.items():
            _require_nonempty_str(gid, "forecast_teams key")
            if isinstance(pair, (str, bytes, bytearray)) or not isinstance(pair, Sequence) or len(pair) != 2:
                raise DataError(f"forecast_teams[{gid!r}] must be an (away_code, home_code) pair")
            away_code = _validate_team_code(pair[0], f"forecast_teams[{gid!r}] away_code")
            home_code = _validate_team_code(pair[1], f"forecast_teams[{gid!r}] home_code")
            if away_code == home_code:
                raise DataError(f"forecast_teams[{gid!r}] away_code and home_code must differ")
            if gid in game_teams and game_teams[gid] != (away_code, home_code):
                raise DataError(
                    f"forecast_teams[{gid!r}] disagrees with expected_games teams"
                )
            merged_teams[gid] = (away_code, home_code)

    return _CohortSpec(
        defined=expected_games is not None,
        expected_ids=tuple(sorted(expected_ids)),
        expected_set=frozenset(expected_ids),
        game_objects=game_objects,
        expected_teams=merged_teams,
    )


def _validate_cohort_tipoff_requirement(
    cohort: _CohortSpec,
    *,
    require_pregame_tipoff: bool,
    enforce_pregame_cutoff: bool,
) -> None:
    if not require_pregame_tipoff:
        return
    if not enforce_pregame_cutoff:
        raise DataError("require_pregame_tipoff=True requires enforce_pregame_cutoff=True")
    if not cohort.defined:
        raise DataError("require_pregame_tipoff=True requires expected_games with Game objects")
    if not cohort.expected_ids:
        raise DataError("require_pregame_tipoff=True requires a non-empty expected_games cohort")
    missing_tipoffs = [gid for gid in cohort.expected_ids if gid not in cohort.game_objects]
    if missing_tipoffs:
        raise DataError(
            "require_pregame_tipoff=True requires Game objects with verified tipoffs for all expected_games; "
            f"missing Game for {missing_tipoffs[0]!r}"
        )


@dataclass(frozen=True)
class _SubmittedItem:
    item: object
    from_mapping: bool
    mapping_key: str | None


def _extract_game_id(item: object) -> str | None:
    if isinstance(item, Forecast):
        return item.game_id.strip() if isinstance(item.game_id, str) and item.game_id.strip() else None
    if isinstance(item, Mapping):
        gid = item.get("game_id")
        return gid.strip() if isinstance(gid, str) and gid.strip() else None
    return None


def _extract_model_version(item: object) -> str | None:
    if isinstance(item, Forecast):
        mv = item.model_version
        return mv if isinstance(mv, str) and mv.strip() else None
    if isinstance(item, Mapping):
        mv = item.get("model_version")
        return mv if isinstance(mv, str) and mv.strip() else None
    return None


def _validate_and_resolve_cohort(
    forecasts: Mapping[str, Forecast | Mapping[str, object] | None] | Iterable[Forecast | Mapping[str, object] | None],
    outcomes: Mapping[str, Outcome],
    cohort: _CohortSpec,
    *,
    strict: bool,
    require_resolved: bool,
    enforce_pregame_cutoff: bool,
    require_pregame_tipoff: bool = False,
    allow_mixed_versions: bool = False,
) -> tuple[CoverageReport, dict[str, Forecast]]:
    if isinstance(forecasts, (str, bytes, bytearray)):
        raise DataError("forecasts must be a mapping or iterable, not str/bytes")

    submitted_rows = 0
    unkeyed_invalid_rows = 0
    unexpected_predictions = 0
    by_game: dict[str, list[_SubmittedItem]] = defaultdict(list)
    exclusions: list[ExclusionRecord] = []

    def record_exclusion(
        game_id: str | None,
        reason: str,
        detail: str,
        model_version: str | None = None,
        *,
        fatal: bool = True,
    ) -> None:
        if strict and fatal:
            raise DataError(detail)
        exclusions.append(ExclusionRecord(game_id=game_id, reason=reason, detail=detail, model_version=model_version))

    if isinstance(forecasts, Mapping):
        for raw_key, item in forecasts.items():
            submitted_rows += 1
            if not isinstance(raw_key, str) or not raw_key.strip():
                unkeyed_invalid_rows += 1
                record_exclusion(
                    None,
                    "invalid_prediction",
                    "forecast mapping key must be a nonempty string",
                    _extract_model_version(item),
                )
                continue
            if cohort.defined and raw_key not in cohort.expected_set:
                unexpected_predictions += 1
                record_exclusion(
                    raw_key,
                    "unexpected_prediction",
                    f"unexpected prediction for non-cohort game {raw_key!r}",
                    _extract_model_version(item),
                )
                continue
            by_game[raw_key].append(_SubmittedItem(item=item, from_mapping=True, mapping_key=raw_key))
    else:
        for item in forecasts:
            submitted_rows += 1
            if item is None:
                unkeyed_invalid_rows += 1
                record_exclusion(None, "missing_prediction", "forecast entry is None")
                continue
            gid = _extract_game_id(item)
            if gid is None:
                unkeyed_invalid_rows += 1
                record_exclusion(
                    None,
                    "invalid_prediction",
                    f"unable to extract valid game_id from {type(item).__name__}",
                    _extract_model_version(item),
                )
                continue
            if cohort.defined and gid not in cohort.expected_set:
                unexpected_predictions += 1
                record_exclusion(
                    gid,
                    "unexpected_prediction",
                    f"unexpected prediction for non-cohort game {gid!r}",
                    _extract_model_version(item),
                )
                continue
            by_game[gid].append(_SubmittedItem(item=item, from_mapping=False, mapping_key=None))

    cohort_ids = cohort.expected_ids if cohort.defined else tuple(sorted(by_game))
    valid_forecasts: dict[str, Forecast] = {}
    missing_predictions = 0
    invalid_predictions = 0
    duplicate_game_ids = 0
    duplicate_rows = 0

    for gid in cohort_ids:
        entries = by_game.get(gid)
        if not entries:
            missing_predictions += 1
            record_exclusion(gid, "missing_prediction", f"no prediction submitted for {gid!r}")
            continue
        if len(entries) > 1:
            duplicate_game_ids += 1
            duplicate_rows += len(entries)
            versions = {v for entry in entries if (v := _extract_model_version(entry.item)) is not None}
            mv = next(iter(versions)) if len(versions) == 1 else None
            record_exclusion(
                gid,
                "duplicate_game_id",
                f"excluded all {len(entries)} rows for duplicate game_id {gid!r}",
                mv,
            )
            continue

        entry = entries[0]
        if entry.from_mapping and entry.item is None:
            missing_predictions += 1
            record_exclusion(gid, "missing_prediction", f"prediction mapping value for {gid!r} is None")
            continue

        try:
            forecast = validate_forecast(entry.item)  # type: ignore[arg-type]
        except DataError as exc:
            invalid_predictions += 1
            record_exclusion(
                gid,
                "invalid_prediction",
                str(exc),
                _extract_model_version(entry.item),
            )
            continue

        if entry.from_mapping and forecast.game_id != entry.mapping_key:
            invalid_predictions += 1
            record_exclusion(
                gid,
                "invalid_prediction",
                f"mapping key {entry.mapping_key!r} does not match forecast game_id {forecast.game_id!r}",
                forecast.model_version,
            )
            continue

        game = cohort.game_objects.get(gid)
        if require_pregame_tipoff and game is None:
            raise DataError(f"missing Game tipoff metadata for {gid!r}")
        if enforce_pregame_cutoff and game is not None and forecast.cutoff >= game.tipoff:
            invalid_predictions += 1
            record_exclusion(
                gid,
                "not_pregame_cutoff",
                f"forecast cutoff {forecast.cutoff.isoformat()} is at or after tipoff {game.tipoff.isoformat()}",
                forecast.model_version,
            )
            continue

        valid_forecasts[gid] = forecast

    valid_predictions = len(valid_forecasts)
    if not allow_mixed_versions:
        valid_versions = sorted({f.model_version for f in valid_forecasts.values()})
        if len(valid_versions) > 1:
            raise DataError(
                f"mixed model_version values in single-model evaluation: {valid_versions!r}; "
                "set allow_mixed_versions=True to combine versions"
            )

    evaluated_forecasts: dict[str, Forecast] = {}
    unresolved_outcomes = 0
    invalid_outcomes = 0
    team_mismatches = 0
    accuracy_games = 0
    ties_excluded = 0

    for gid in sorted(valid_forecasts):
        forecast = valid_forecasts[gid]
        outcome = outcomes.get(gid)
        if outcome is None:
            unresolved_outcomes += 1
            record_exclusion(
                gid,
                "unresolved_outcome",
                f"no resolved outcome for {gid!r}",
                forecast.model_version,
                fatal=require_resolved,
            )
            continue

        outcome_issue = _validate_outcome_data(outcome)
        if outcome_issue is not None:
            invalid_outcomes += 1
            record_exclusion(gid, "invalid_outcome", outcome_issue, forecast.model_version)
            continue

        expected_pair = cohort.expected_teams.get(gid)
        actual_pair = (outcome.away_code, outcome.home_code)
        if expected_pair is not None and actual_pair != expected_pair:
            team_mismatches += 1
            record_exclusion(
                gid,
                "team_mismatch",
                f"outcome teams {actual_pair} do not match expected {expected_pair}",
                forecast.model_version,
            )
            continue

        evaluated_forecasts[gid] = forecast
        if forecast.home_win_probability == HALF:
            ties_excluded += 1
        else:
            accuracy_games += 1

    expected_count = len(cohort_ids)
    evaluated_games = len(evaluated_forecasts)
    sorted_exclusions = tuple(
        sorted(exclusions, key=lambda rec: (rec.game_id is None, rec.game_id or "", rec.reason, rec.detail))
    )

    coverage = CoverageReport(
        cohort_defined=cohort.defined,
        expected_games=expected_count,
        submitted_rows=submitted_rows,
        valid_predictions=valid_predictions,
        evaluated_games=evaluated_games,
        missing_predictions=missing_predictions,
        invalid_predictions=invalid_predictions,
        unkeyed_invalid_rows=unkeyed_invalid_rows,
        duplicate_game_ids=duplicate_game_ids,
        duplicate_rows=duplicate_rows,
        unexpected_predictions=unexpected_predictions,
        unresolved_outcomes=unresolved_outcomes,
        invalid_outcomes=invalid_outcomes,
        team_mismatches=team_mismatches,
        accuracy_games=accuracy_games,
        ties_excluded=ties_excluded,
        prediction_coverage=(valid_predictions / expected_count) if expected_count > 0 else None,
        evaluated_coverage=(evaluated_games / expected_count) if expected_count > 0 else None,
        exclusions=sorted_exclusions,
    )
    return coverage, evaluated_forecasts


def _bin_index(probability: Decimal, n_bins: int) -> int:
    if probability == _ONE:
        return n_bins - 1
    return min(int(probability * Decimal(n_bins)), n_bins - 1)


def _score_evaluated_forecasts(
    evaluated: Mapping[str, Forecast],
    outcomes: Mapping[str, Outcome],
    coverage: CoverageReport,
    *,
    eps: float,
    n_bins: int,
    min_bin_count: int,
) -> EvaluationReport:
    ordered_ids = sorted(evaluated)
    n_eval = len(ordered_ids)

    bin_counts = [0] * n_bins
    bin_p_sums = [_ZERO] * n_bins
    bin_y_sums = [_ZERO] * n_bins

    brier_terms: list[Decimal] = []
    log_loss_terms: list[float] = []
    total_p_home = _ZERO
    total_home_won = _ZERO
    accuracy_correct = 0

    for gid in ordered_ids:
        forecast = evaluated[gid]
        outcome = outcomes[gid]
        home_won_bool = outcome.winner_code == outcome.home_code
        home_won_dec = _ONE if home_won_bool else _ZERO
        p_home = forecast.home_win_probability
        p_away = forecast.away_win_probability

        brier_terms.append((p_home - home_won_dec) ** 2)

        p_winner = float(p_home if home_won_bool else p_away)
        p_clipped = min(max(p_winner, eps), 1.0 - eps)
        log_loss_terms.append(-math.log(p_clipped))

        if p_home != HALF:
            picked = outcome.home_code if p_home > HALF else outcome.away_code
            if picked == outcome.winner_code:
                accuracy_correct += 1

        idx = _bin_index(p_home, n_bins)
        bin_counts[idx] += 1
        bin_p_sums[idx] += p_home
        bin_y_sums[idx] += home_won_dec
        total_p_home += p_home
        total_home_won += home_won_dec

    bins: list[CalibrationBin] = []
    n_bins_dec = Decimal(n_bins)
    for i in range(n_bins):
        count = bin_counts[i]
        lower = float(Decimal(i) / n_bins_dec)
        upper = float(Decimal(i + 1) / n_bins_dec)
        upper_inclusive = i == n_bins - 1
        if count == 0:
            bins.append(
                CalibrationBin(
                    bin_index=i,
                    lower=lower,
                    upper=upper,
                    upper_inclusive=upper_inclusive,
                    count=0,
                    mean_predicted=None,
                    empirical_rate=None,
                    abs_gap=None,
                    signed_bias=None,
                    is_sparse=False,
                )
            )
        else:
            count_dec = Decimal(count)
            mean_pred = float(bin_p_sums[i] / count_dec)
            emp_rate = float(bin_y_sums[i] / count_dec)
            signed_bias = float((bin_p_sums[i] - bin_y_sums[i]) / count_dec)
            abs_gap = abs(signed_bias)
            bins.append(
                CalibrationBin(
                    bin_index=i,
                    lower=lower,
                    upper=upper,
                    upper_inclusive=upper_inclusive,
                    count=count,
                    mean_predicted=mean_pred,
                    empirical_rate=emp_rate,
                    abs_gap=abs_gap,
                    signed_bias=signed_bias,
                    is_sparse=0 < count < min_bin_count,
                )
            )

    non_empty_bins = sum(1 for b in bins if b.count > 0)
    sparse_bins = sum(1 for b in bins if b.is_sparse)

    if n_eval == 0:
        brier_score = None
        log_loss = None
        ece = None
        mce = None
        calibration_bias = None
    else:
        n_eval_dec = Decimal(n_eval)
        brier_score = float(sum(brier_terms, _ZERO) / n_eval_dec)
        log_loss = math.fsum(log_loss_terms) / n_eval
        ece = math.fsum(b.count * b.abs_gap for b in bins if b.count > 0 and b.abs_gap is not None) / n_eval
        mce = max(b.abs_gap for b in bins if b.count > 0 and b.abs_gap is not None)
        calibration_bias = float((total_p_home - total_home_won) / n_eval_dec)

    accuracy = (accuracy_correct / coverage.accuracy_games) if coverage.accuracy_games > 0 else None

    versions = {evaluated[gid].model_version for gid in ordered_ids}
    model_version = next(iter(versions)) if len(versions) == 1 else None

    calibration = CalibrationSummary(
        n_bins=n_bins,
        min_bin_count=min_bin_count,
        non_empty_bins=non_empty_bins,
        sparse_bins=sparse_bins,
        ece=ece,
        mce=mce,
        calibration_bias=calibration_bias,
        bins=tuple(bins),
    )

    return EvaluationReport(
        model_version=model_version,
        coverage=coverage,
        accuracy=accuracy,
        accuracy_correct=accuracy_correct,
        accuracy_games=coverage.accuracy_games,
        ties_excluded=coverage.ties_excluded,
        brier_score=brier_score,
        log_loss=log_loss,
        log_loss_eps=eps,
        calibration=calibration,
    )


def evaluate_forecasts(
    forecasts: Mapping[str, Forecast | Mapping[str, object] | None] | Iterable[Forecast | Mapping[str, object] | None],
    outcomes: Mapping[str, Outcome],
    *,
    expected_games: Iterable[str | Game] | Mapping[str, Game] | None = None,
    forecast_teams: Mapping[str, tuple[str, str]] | None = None,
    eps: float = DEFAULT_LOG_LOSS_EPS,
    n_bins: int = DEFAULT_N_BINS,
    min_bin_count: int = DEFAULT_MIN_BIN_COUNT,
    strict: bool = False,
    require_resolved: bool | None = None,
    enforce_pregame_cutoff: bool = True,
    require_pregame_tipoff: bool = False,
    allow_mixed_versions: bool = False,
) -> EvaluationReport:
    """Validate and score a forecast set against resolved NBA outcomes."""
    eps_value = _validate_eps(eps)
    n_bins_value = _require_int(n_bins, "n_bins", minimum=1)
    min_bin_value = _require_int(min_bin_count, "min_bin_count", minimum=1)
    strict_value = _require_bool(strict, "strict")
    resolved_required = (
        strict_value if require_resolved is None else _require_bool(require_resolved, "require_resolved")
    )
    enforce_cutoff = _require_bool(enforce_pregame_cutoff, "enforce_pregame_cutoff")
    require_tipoff = _require_bool(require_pregame_tipoff, "require_pregame_tipoff")
    mixed_versions_allowed = _require_bool(allow_mixed_versions, "allow_mixed_versions")
    outcomes_map = _validate_outcomes_contract(outcomes)
    cohort = _build_cohort_spec(expected_games, forecast_teams)
    _validate_cohort_tipoff_requirement(
        cohort,
        require_pregame_tipoff=require_tipoff,
        enforce_pregame_cutoff=enforce_cutoff,
    )

    coverage, evaluated = _validate_and_resolve_cohort(
        forecasts,
        outcomes_map,
        cohort,
        strict=strict_value,
        require_resolved=resolved_required,
        enforce_pregame_cutoff=enforce_cutoff,
        require_pregame_tipoff=require_tipoff,
        allow_mixed_versions=mixed_versions_allowed,
    )
    return _score_evaluated_forecasts(
        evaluated,
        outcomes_map,
        coverage,
        eps=eps_value,
        n_bins=n_bins_value,
        min_bin_count=min_bin_value,
    )


def evaluate_formal_experiment(
    forecasts: Mapping[str, Forecast | Mapping[str, object] | None] | Iterable[Forecast | Mapping[str, object] | None],
    outcomes: Mapping[str, Outcome],
    *,
    expected_games: Iterable[Game] | Mapping[str, Game],
    forecast_teams: Mapping[str, tuple[str, str]] | None = None,
    eps: float = DEFAULT_LOG_LOSS_EPS,
    n_bins: int = DEFAULT_N_BINS,
    min_bin_count: int = DEFAULT_MIN_BIN_COUNT,
) -> EvaluationReport:
    """Evaluate a formal MM-902 experiment with strict cohort, tipoff, cutoff, and version gates."""
    return evaluate_forecasts(
        forecasts,
        outcomes,
        expected_games=expected_games,
        forecast_teams=forecast_teams,
        eps=eps,
        n_bins=n_bins,
        min_bin_count=min_bin_count,
        strict=True,
        require_resolved=True,
        enforce_pregame_cutoff=True,
        require_pregame_tipoff=True,
        allow_mixed_versions=False,
    )


def _align_internal(
    forecasts_a: Mapping[str, Forecast | Mapping[str, object] | None] | Iterable[Forecast | Mapping[str, object] | None],
    forecasts_b: Mapping[str, Forecast | Mapping[str, object] | None] | Iterable[Forecast | Mapping[str, object] | None],
    outcomes_map: Mapping[str, Outcome],
    cohort: _CohortSpec,
    *,
    strict: bool,
    require_resolved: bool,
    enforce_pregame_cutoff: bool,
    require_pregame_tipoff: bool = False,
    allow_mixed_versions: bool = False,
) -> tuple[PairedAlignment, dict[str, Forecast], dict[str, Forecast]]:
    coverage_a, evaluated_a = _validate_and_resolve_cohort(
        forecasts_a,
        outcomes_map,
        cohort,
        strict=strict,
        require_resolved=require_resolved,
        enforce_pregame_cutoff=enforce_pregame_cutoff,
        require_pregame_tipoff=require_pregame_tipoff,
        allow_mixed_versions=allow_mixed_versions,
    )
    coverage_b, evaluated_b = _validate_and_resolve_cohort(
        forecasts_b,
        outcomes_map,
        cohort,
        strict=strict,
        require_resolved=require_resolved,
        enforce_pregame_cutoff=enforce_pregame_cutoff,
        require_pregame_tipoff=require_pregame_tipoff,
        allow_mixed_versions=allow_mixed_versions,
    )

    keys_a = set(evaluated_a)
    keys_b = set(evaluated_b)
    only_in_a = tuple(sorted(keys_a - keys_b))
    only_in_b = tuple(sorted(keys_b - keys_a))
    common = sorted(keys_a & keys_b)

    paired_games: list[str] = []
    cutoff_mismatches: list[CutoffMismatch] = []
    paired_exclusions: list[ExclusionRecord] = []

    for gid in only_in_a:
        paired_exclusions.append(
            ExclusionRecord(
                game_id=gid,
                reason="only_in_a",
                detail=f"game {gid!r} evaluated in model A only",
                model_version=evaluated_a[gid].model_version,
            )
        )
    for gid in only_in_b:
        paired_exclusions.append(
            ExclusionRecord(
                game_id=gid,
                reason="only_in_b",
                detail=f"game {gid!r} evaluated in model B only",
                model_version=evaluated_b[gid].model_version,
            )
        )

    for gid in common:
        fa = evaluated_a[gid]
        fb = evaluated_b[gid]
        if fa.cutoff != fb.cutoff:
            cutoff_mismatches.append(CutoffMismatch(game_id=gid, cutoff_a=fa.cutoff, cutoff_b=fb.cutoff))
            paired_exclusions.append(
                ExclusionRecord(
                    game_id=gid,
                    reason="cutoff_mismatch",
                    detail=(
                        f"cutoffs differ for {gid!r}: "
                        f"{fa.cutoff.isoformat()} vs {fb.cutoff.isoformat()}"
                    ),
                )
            )
        else:
            paired_games.append(gid)

    if strict and (only_in_a or only_in_b or cutoff_mismatches):
        raise DataError(
            "paired alignment failed in strict mode: "
            f"only_in_a={len(only_in_a)}, only_in_b={len(only_in_b)}, "
            f"cutoff_mismatches={len(cutoff_mismatches)}"
        )

    alignment = PairedAlignment(
        paired_games=tuple(paired_games),
        only_in_a=only_in_a,
        only_in_b=only_in_b,
        cutoff_mismatches=tuple(cutoff_mismatches),
        coverage_a=coverage_a,
        coverage_b=coverage_b,
        paired_exclusions=tuple(
            sorted(paired_exclusions, key=lambda rec: (rec.game_id or "", rec.reason, rec.detail))
        ),
    )
    return alignment, evaluated_a, evaluated_b


def align_paired_forecasts(
    forecasts_a: Mapping[str, Forecast | Mapping[str, object] | None] | Iterable[Forecast | Mapping[str, object] | None],
    forecasts_b: Mapping[str, Forecast | Mapping[str, object] | None] | Iterable[Forecast | Mapping[str, object] | None],
    outcomes: Mapping[str, Outcome],
    *,
    expected_games: Iterable[str | Game] | Mapping[str, Game] | None = None,
    forecast_teams: Mapping[str, tuple[str, str]] | None = None,
    strict: bool = False,
    require_resolved: bool | None = None,
    enforce_pregame_cutoff: bool = True,
    require_pregame_tipoff: bool = False,
    allow_mixed_versions: bool = False,
) -> PairedAlignment:
    """Align two forecast sets on common resolved games with matching cutoffs."""
    strict_value = _require_bool(strict, "strict")
    resolved_required = (
        strict_value if require_resolved is None else _require_bool(require_resolved, "require_resolved")
    )
    enforce_cutoff = _require_bool(enforce_pregame_cutoff, "enforce_pregame_cutoff")
    require_tipoff = _require_bool(require_pregame_tipoff, "require_pregame_tipoff")
    mixed_versions_allowed = _require_bool(allow_mixed_versions, "allow_mixed_versions")
    outcomes_map = _validate_outcomes_contract(outcomes)
    cohort = _build_cohort_spec(expected_games, forecast_teams)
    _validate_cohort_tipoff_requirement(
        cohort,
        require_pregame_tipoff=require_tipoff,
        enforce_pregame_cutoff=enforce_cutoff,
    )
    alignment, _, _ = _align_internal(
        forecasts_a,
        forecasts_b,
        outcomes_map,
        cohort,
        strict=strict_value,
        require_resolved=resolved_required,
        enforce_pregame_cutoff=enforce_cutoff,
        require_pregame_tipoff=require_tipoff,
        allow_mixed_versions=mixed_versions_allowed,
    )
    return alignment


def _quantile_type7(sorted_values: Sequence[float], prob: float) -> float:
    m = len(sorted_values)
    h = (m - 1) * prob
    lo = math.floor(h)
    hi = math.ceil(h)
    if lo == hi:
        return sorted_values[lo]
    return sorted_values[lo] + (h - lo) * (sorted_values[hi] - sorted_values[lo])


def _paired_uncertainty(
    diffs: Sequence[float],
    *,
    confidence_level: float,
    bootstrap_samples: int | None,
    bootstrap_seed: int,
) -> PairedUncertainty:
    """Compute paired mean difference, normal-z CI, and optional game-level bootstrap CI.

    Limitations:
        Treats game-level differences as i.i.d., uses normal ``z``-quantiles
        instead of Student-``t`` (understating small-``n`` uncertainty and
        ignoring skewness in clipped log-loss differences), and uses an
        unweighted game-level bootstrap that ignores within-slate / same-day
        correlation, repeated team appearances, and overlapping prior-game
        histories in Elo (``nba-elo-v1``) or expanding/walk-forward models.
    """
    n = len(diffs)
    used_seed = bootstrap_seed if bootstrap_samples is not None else None

    if n == 0:
        return PairedUncertainty(
            n=0,
            mean_diff=None,
            se=None,
            confidence_level=confidence_level,
            ci_lower=None,
            ci_upper=None,
            bootstrap_ci_lower=None,
            bootstrap_ci_upper=None,
            bootstrap_samples=bootstrap_samples,
            bootstrap_seed=used_seed,
            assumptions=UNCERTAINTY_ASSUMPTIONS,
        )

    mean_diff = math.fsum(diffs) / n
    if n < 2:
        return PairedUncertainty(
            n=n,
            mean_diff=mean_diff,
            se=None,
            confidence_level=confidence_level,
            ci_lower=None,
            ci_upper=None,
            bootstrap_ci_lower=None,
            bootstrap_ci_upper=None,
            bootstrap_samples=bootstrap_samples,
            bootstrap_seed=used_seed,
            assumptions=UNCERTAINTY_ASSUMPTIONS,
        )

    se = statistics.stdev(diffs) / math.sqrt(n)
    z = statistics.NormalDist().inv_cdf((1.0 + confidence_level) / 2.0)
    ci_lower = mean_diff - z * se
    ci_upper = mean_diff + z * se

    boot_lower: float | None = None
    boot_upper: float | None = None
    if bootstrap_samples is not None:
        rng = random.Random(bootstrap_seed)
        boot_means = sorted(
            math.fsum(rng.choices(diffs, k=n)) / n for _ in range(bootstrap_samples)
        )
        alpha_half = (1.0 - confidence_level) / 2.0
        boot_lower = _quantile_type7(boot_means, alpha_half)
        boot_upper = _quantile_type7(boot_means, 1.0 - alpha_half)

    return PairedUncertainty(
        n=n,
        mean_diff=mean_diff,
        se=se,
        confidence_level=confidence_level,
        ci_lower=ci_lower,
        ci_upper=ci_upper,
        bootstrap_ci_lower=boot_lower,
        bootstrap_ci_upper=boot_upper,
        bootstrap_samples=bootstrap_samples,
        bootstrap_seed=used_seed,
        assumptions=UNCERTAINTY_ASSUMPTIONS,
    )


def _paired_coverage(paired_subset: Mapping[str, Forecast]) -> CoverageReport:
    n = len(paired_subset)
    accuracy_games = sum(1 for f in paired_subset.values() if f.home_win_probability != HALF)
    ties_excluded = n - accuracy_games
    cov = 1.0 if n > 0 else None
    return CoverageReport(
        cohort_defined=True,
        expected_games=n,
        submitted_rows=n,
        valid_predictions=n,
        evaluated_games=n,
        missing_predictions=0,
        invalid_predictions=0,
        unkeyed_invalid_rows=0,
        duplicate_game_ids=0,
        duplicate_rows=0,
        unexpected_predictions=0,
        unresolved_outcomes=0,
        invalid_outcomes=0,
        team_mismatches=0,
        accuracy_games=accuracy_games,
        ties_excluded=ties_excluded,
        prediction_coverage=cov,
        evaluated_coverage=cov,
        exclusions=(),
    )


def _validate_confidence_level(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise DataError("confidence_level must be a finite number in (0, 1)")
    conf = float(value)
    if not math.isfinite(conf) or not (0.0 < conf < 1.0):
        raise DataError("confidence_level must be in (0, 1)")
    return conf


def compare_forecasts(
    forecasts_a: Mapping[str, Forecast | Mapping[str, object] | None] | Iterable[Forecast | Mapping[str, object] | None],
    forecasts_b: Mapping[str, Forecast | Mapping[str, object] | None] | Iterable[Forecast | Mapping[str, object] | None],
    outcomes: Mapping[str, Outcome],
    *,
    expected_games: Iterable[str | Game] | Mapping[str, Game] | None = None,
    forecast_teams: Mapping[str, tuple[str, str]] | None = None,
    eps: float = DEFAULT_LOG_LOSS_EPS,
    n_bins: int = DEFAULT_N_BINS,
    min_bin_count: int = DEFAULT_MIN_BIN_COUNT,
    confidence_level: float = DEFAULT_CONFIDENCE_LEVEL,
    bootstrap_samples: int | None = None,
    bootstrap_seed: int = DEFAULT_BOOTSTRAP_SEED,
    strict: bool = False,
    require_resolved: bool | None = None,
    enforce_pregame_cutoff: bool = True,
    require_pregame_tipoff: bool = False,
    allow_mixed_versions: bool = False,
) -> PairedComparisonReport:
    """Compare two forecast models head-to-head on aligned games and standalone.

    Notes:
        ``paired_accuracy_a``, ``paired_accuracy_b``, and ``accuracy_delta`` are
        computed strictly over the identical non-tied McNemar cohort where
        neither model predicts ``0.5`` (``mcnemar_games``).

    Limitations:
        Uncertainty intervals assume i.i.d. game-level score differences and
        use normal ``z``-quantiles instead of Student-``t`` (understating
        small-``n`` uncertainty and ignoring skewness in clipped log-loss
        differences). Unweighted game-level bootstrap ignores within-slate /
        same-day correlation, repeated team appearances induce team-level
        dependence, and overlapping histories in Elo (``nba-elo-v1``) or
        expanding/walk-forward supervised models make effective sample size
        smaller than nominal ``n``. See ``UNCERTAINTY_ASSUMPTIONS``.
    """
    eps_value = _validate_eps(eps)
    n_bins_value = _require_int(n_bins, "n_bins", minimum=1)
    min_bin_value = _require_int(min_bin_count, "min_bin_count", minimum=1)
    conf_value = _validate_confidence_level(confidence_level)
    boot_samples_value = (
        None
        if bootstrap_samples is None
        else _require_int(bootstrap_samples, "bootstrap_samples", minimum=2)
    )
    boot_seed_value = _require_int(bootstrap_seed, "bootstrap_seed")
    strict_value = _require_bool(strict, "strict")
    resolved_required = (
        strict_value if require_resolved is None else _require_bool(require_resolved, "require_resolved")
    )
    enforce_cutoff = _require_bool(enforce_pregame_cutoff, "enforce_pregame_cutoff")
    require_tipoff = _require_bool(require_pregame_tipoff, "require_pregame_tipoff")
    mixed_versions_allowed = _require_bool(allow_mixed_versions, "allow_mixed_versions")
    outcomes_map = _validate_outcomes_contract(outcomes)
    cohort = _build_cohort_spec(expected_games, forecast_teams)
    _validate_cohort_tipoff_requirement(
        cohort,
        require_pregame_tipoff=require_tipoff,
        enforce_pregame_cutoff=enforce_cutoff,
    )

    alignment, evaluated_a, evaluated_b = _align_internal(
        forecasts_a,
        forecasts_b,
        outcomes_map,
        cohort,
        strict=strict_value,
        require_resolved=resolved_required,
        enforce_pregame_cutoff=enforce_cutoff,
        require_pregame_tipoff=require_tipoff,
        allow_mixed_versions=mixed_versions_allowed,
    )

    standalone_a = _score_evaluated_forecasts(
        evaluated_a,
        outcomes_map,
        alignment.coverage_a,
        eps=eps_value,
        n_bins=n_bins_value,
        min_bin_count=min_bin_value,
    )
    standalone_b = _score_evaluated_forecasts(
        evaluated_b,
        outcomes_map,
        alignment.coverage_b,
        eps=eps_value,
        n_bins=n_bins_value,
        min_bin_count=min_bin_value,
    )

    paired_dict_a = {gid: evaluated_a[gid] for gid in alignment.paired_games}
    paired_dict_b = {gid: evaluated_b[gid] for gid in alignment.paired_games}

    paired_a = _score_evaluated_forecasts(
        paired_dict_a,
        outcomes_map,
        _paired_coverage(paired_dict_a),
        eps=eps_value,
        n_bins=n_bins_value,
        min_bin_count=min_bin_value,
    )
    paired_b = _score_evaluated_forecasts(
        paired_dict_b,
        outcomes_map,
        _paired_coverage(paired_dict_b),
        eps=eps_value,
        n_bins=n_bins_value,
        min_bin_count=min_bin_value,
    )

    brier_delta = (
        paired_b.brier_score - paired_a.brier_score
        if paired_a.brier_score is not None and paired_b.brier_score is not None
        else None
    )
    log_loss_delta = (
        paired_b.log_loss - paired_a.log_loss
        if paired_a.log_loss is not None and paired_b.log_loss is not None
        else None
    )

    both_correct = 0
    both_wrong = 0
    a_only_correct = 0
    b_only_correct = 0
    paired_accuracy_ties_excluded = 0
    brier_diffs: list[float] = []
    log_loss_diffs: list[float] = []

    for gid in alignment.paired_games:
        fa = paired_dict_a[gid]
        fb = paired_dict_b[gid]
        outcome = outcomes_map[gid]
        home_won = outcome.winner_code == outcome.home_code
        home_won_dec = _ONE if home_won else _ZERO

        brier_a_i = (fa.home_win_probability - home_won_dec) ** 2
        brier_b_i = (fb.home_win_probability - home_won_dec) ** 2
        brier_diffs.append(float(brier_b_i - brier_a_i))

        pa_win = float(fa.home_win_probability if home_won else fa.away_win_probability)
        pb_win = float(fb.home_win_probability if home_won else fb.away_win_probability)
        lla_i = -math.log(min(max(pa_win, eps_value), 1.0 - eps_value))
        llb_i = -math.log(min(max(pb_win, eps_value), 1.0 - eps_value))
        log_loss_diffs.append(llb_i - lla_i)

        if fa.home_win_probability == HALF or fb.home_win_probability == HALF:
            paired_accuracy_ties_excluded += 1
            continue

        a_pick = outcome.home_code if fa.home_win_probability > HALF else outcome.away_code
        b_pick = outcome.home_code if fb.home_win_probability > HALF else outcome.away_code
        a_ok = a_pick == outcome.winner_code
        b_ok = b_pick == outcome.winner_code
        if a_ok and b_ok:
            both_correct += 1
        elif not a_ok and not b_ok:
            both_wrong += 1
        elif a_ok:
            a_only_correct += 1
        else:
            b_only_correct += 1

    mcnemar_games = both_correct + both_wrong + a_only_correct + b_only_correct
    if mcnemar_games > 0:
        paired_accuracy_a: float | None = (both_correct + a_only_correct) / mcnemar_games
        paired_accuracy_b: float | None = (both_correct + b_only_correct) / mcnemar_games
        accuracy_delta: float | None = paired_accuracy_b - paired_accuracy_a
    else:
        paired_accuracy_a = None
        paired_accuracy_b = None
        accuracy_delta = None

    brier_uncertainty = _paired_uncertainty(
        brier_diffs,
        confidence_level=conf_value,
        bootstrap_samples=boot_samples_value,
        bootstrap_seed=boot_seed_value,
    )
    log_loss_uncertainty = _paired_uncertainty(
        log_loss_diffs,
        confidence_level=conf_value,
        bootstrap_samples=boot_samples_value,
        bootstrap_seed=boot_seed_value,
    )

    return PairedComparisonReport(
        alignment=alignment,
        paired_a=paired_a,
        paired_b=paired_b,
        standalone_a=standalone_a,
        standalone_b=standalone_b,
        brier_delta=brier_delta,
        log_loss_delta=log_loss_delta,
        accuracy_delta=accuracy_delta,
        both_correct=both_correct,
        both_wrong=both_wrong,
        a_only_correct=a_only_correct,
        b_only_correct=b_only_correct,
        mcnemar_games=mcnemar_games,
        paired_accuracy_ties_excluded=paired_accuracy_ties_excluded,
        brier_uncertainty=brier_uncertainty,
        log_loss_uncertainty=log_loss_uncertainty,
        paired_accuracy_a=paired_accuracy_a,
        paired_accuracy_b=paired_accuracy_b,
    )


def compare_formal_experiments(
    forecasts_a: Mapping[str, Forecast | Mapping[str, object] | None] | Iterable[Forecast | Mapping[str, object] | None],
    forecasts_b: Mapping[str, Forecast | Mapping[str, object] | None] | Iterable[Forecast | Mapping[str, object] | None],
    outcomes: Mapping[str, Outcome],
    *,
    expected_games: Iterable[Game] | Mapping[str, Game],
    forecast_teams: Mapping[str, tuple[str, str]] | None = None,
    eps: float = DEFAULT_LOG_LOSS_EPS,
    n_bins: int = DEFAULT_N_BINS,
    min_bin_count: int = DEFAULT_MIN_BIN_COUNT,
    confidence_level: float = DEFAULT_CONFIDENCE_LEVEL,
    bootstrap_samples: int | None = None,
    bootstrap_seed: int = DEFAULT_BOOTSTRAP_SEED,
) -> PairedComparisonReport:
    """Compare two models in a formal MM-902 experiment with strict alignment and tipoff gates.

    Limitations:
        Uncertainty intervals assume i.i.d. game-level score differences and
        use normal ``z``-quantiles instead of Student-``t`` (understating
        small-``n`` uncertainty and ignoring skewness in clipped log-loss
        differences). Unweighted game-level bootstrap ignores within-slate /
        same-day correlation, repeated team appearances induce team-level
        dependence, and overlapping histories in Elo (``nba-elo-v1``) or
        expanding/walk-forward supervised models make effective sample size
        smaller than nominal ``n``. See ``UNCERTAINTY_ASSUMPTIONS``.
    """
    return compare_forecasts(
        forecasts_a,
        forecasts_b,
        outcomes,
        expected_games=expected_games,
        forecast_teams=forecast_teams,
        eps=eps,
        n_bins=n_bins,
        min_bin_count=min_bin_count,
        confidence_level=confidence_level,
        bootstrap_samples=bootstrap_samples,
        bootstrap_seed=bootstrap_seed,
        strict=True,
        require_resolved=True,
        enforce_pregame_cutoff=True,
        require_pregame_tipoff=True,
        allow_mixed_versions=False,
    )
