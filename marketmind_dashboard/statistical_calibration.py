"""MM-902-B calibration diagnostics for the frozen Phase 1 NBA experiment.

``development`` selects nothing from the 2025–26 holdout: it decodes only the
three development seasons and rebuilds MM-902's two expanding folds.
``reanalyze`` re-scores MM-902's published holdout forecasts to measure the
uncertainty of the published calibration result. That holdout was already
evaluated, so the reanalysis is post hoc and is never used to choose a model.
Neither command changes MM-902 artifacts, model versions or acceptance results.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from math import fsum, log
from pathlib import Path
from random import Random
import sys
from tempfile import TemporaryDirectory

from . import statistical_experiment as mm902
from .models import DataError
from .statistical_data import Example, load_season
from .statistical_model import _sigmoid, fit


# v1 (commit 602f12d) required whole intervals inside the bands. After seeing its
# post-hoc C2 result, v2 switched to point estimates for the global calibration screen.
PROTOCOL_VERSION = "mm-902-b-calibration-v2"
MM902_FREEZE_ID = "58b2c748765ce3b8c3a9698c566b2f69fc5de38a11af16b4e1217eafb2d8f9a7"
MM902_FORECASTS_SHA256 = "68386abba0c3858be122d2adf8fce408b01033393d9a278507db20ae3ed4ed70"
MM902_REPORT_SHA256 = "c14a9cb3a531ee9d72623366ea20c2a98a6c6f3b7e95665f4ee98d0299918adc"
CALIBRATION_GATES = {"intercept": (-0.20, 0.20), "slope": (0.75, 1.33)}
CALIBRATION_SCREEN_SCOPE = {
    "estimands": "global intercept and slope of a logit-linear calibration fit",
    "detects_local_miscalibration": False,
    "supports_model_promotion": False,
}
GATE_SCENARIOS = (
    (0.0, 1.0), (0.0, 1.1), (0.0, 1.2), (0.0, 1.5), (0.0, 0.8), (0.0, 0.67),
    (0.2, 1.0), (0.3, 1.0), (-0.3, 1.0),
)
GATE_SIMULATIONS = 500
ELO = "nba-elo-v1"
FITTED = "nba-fitted-elo-v1"
FIVE = "nba-logistic-five-v1"
FULL = mm902.FULL
ANALYZED = (ELO, FITTED, FIVE, FULL)
COMPARISONS = ((FULL, FITTED), (FULL, ELO), (FIVE, FITTED))
BINS = 10
DRAWS = 1000
SEED = 9022
PERFECT_DRAWS = 1000
# Recalibration fits use a negligible ridge so the Newton solver stays positive definite.
RECALIBRATION_PENALTY = 1e-12
WIDE_PENALTIES = (0.0001, 0.001, 0.01, 0.03, 0.1, 0.3, 1.0)
ABLATIONS = {
    **mm902.FEATURES,
    "ablation-ten": ("elo_home_log_odds", "point_diff_diff_10", "win_rate_diff_10"),
    "ablation-point-diff": ("elo_home_log_odds", "point_diff_diff_5", "point_diff_diff_10"),
    "ablation-point-diff-ten": ("elo_home_log_odds", "point_diff_diff_10"),
}
# Written before the season-phase test was run; see docs/tasks/MM-902-B.md.
# P1 adds elo_log_odds * max(0, 1 - days/60); P2 adds elo_log_odds * min(1, days/170),
# where days counts from the season's first scheduled game.
PHASE_EARLY_DAYS = 60
PHASE_SEASON_DAYS = 170
PHASE_RULE = {
    "minimum_pooled_brier_gain": 0.0010,
    "brier_gain_in_every_fold": True,
    "pooled_log_loss_not_worse": True,
}


@dataclass(frozen=True)
class Scored:
    """One game scored by several models at the same cutoff."""

    week: tuple[int, int]
    phase: int
    label: int
    probabilities: Mapping[str, float]


def _encoded(data: object) -> bytes:
    return (json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n").encode()


def _clip(probability: float) -> float:
    return min(1 - mm902.EPSILON, max(mm902.EPSILON, probability))


def _logit(probability: float) -> float:
    probability = _clip(probability)
    return log(probability / (1 - probability))


def ece(probabilities: Sequence[float], labels: Sequence[int], bins: int = BINS) -> float:
    """Expected calibration error with MM-902-A's equal-width, Decimal-indexed bins."""
    if not probabilities or len(probabilities) != len(labels):
        raise DataError("ECE requires matching, nonempty probabilities and labels")
    counts, predicted, observed = [0] * bins, [0.0] * bins, [0] * bins
    for probability, label in zip(probabilities, labels):
        index = min(int(Decimal(str(probability)) * bins), bins - 1)
        counts[index] += 1
        predicted[index] += probability
        observed[index] += label
    return fsum(abs(p - y) for n, p, y in zip(counts, predicted, observed) if n) / len(probabilities)


def brier(probabilities: Sequence[float], labels: Sequence[int]) -> float:
    return fsum((p - y) ** 2 for p, y in zip(probabilities, labels)) / len(labels)


def log_loss(probabilities: Sequence[float], labels: Sequence[int]) -> float:
    return fsum(-log(_clip(p)) if y else -log(1 - _clip(p)) for p, y in zip(probabilities, labels)) / len(labels)


def recalibration(probabilities: Sequence[float], labels: Sequence[int]) -> tuple[float, float]:
    """Return (intercept, slope) of logit P(y=1) = a + b * logit(p).

    A slope above 1 means the forecasts are underconfident (too close to 50%),
    below 1 overconfident. An intercept away from 0 is a systematic home bias.
    """
    logits = [_logit(p) for p in probabilities]
    if max(logits) - min(logits) <= 1e-12:
        raise DataError("calibration slope requires forecasts that vary")
    model = fit([(value,) for value in logits], list(labels), RECALIBRATION_PENALTY)
    slope = model.coefficients[0] / model.scales[0]
    return model.intercept - slope * model.means[0], slope


def perfect_calibration_ece(probabilities: Sequence[float], *, draws: int = PERFECT_DRAWS,
                            seed: int = SEED) -> dict:
    """Simulated ECE conditional on fixed predictions and independent Bernoulli outcomes."""
    rng = Random(seed)
    values = sorted(ece(probabilities, [int(rng.random() < p) for p in probabilities]) for _ in range(draws))
    return {
        "draws": draws,
        "seed": seed,
        "assumptions": "fixed predictions and independent Bernoulli(p) outcomes",
        "mean": fsum(values) / draws,
        "p95": mm902._quantile(values, 0.95),
    }


def _weeks(rows: Sequence[Scored]) -> list[list[Scored]]:
    blocks: dict[tuple[int, int], list[Scored]] = defaultdict(list)
    for row in rows:
        blocks[row.week].append(row)
    if len(blocks) < 2:
        raise DataError("block bootstrap requires at least two calendar weeks")
    return [blocks[key] for key in sorted(blocks)]


def block_bootstrap(rows: Sequence[Scored], statistics: Callable[[list[Scored]], dict[str, float]],
                    *, draws: int = DRAWS, seed: int = SEED) -> dict[str, list[float]]:
    """95% percentile intervals from resampling whole ISO calendar weeks."""
    blocks = _weeks(rows)
    rng = Random(seed)
    samples: dict[str, list[float]] = defaultdict(list)
    for _ in range(draws):
        sample = [row for block in rng.choices(blocks, k=len(blocks)) for row in block]
        for key, value in statistics(sample).items():
            samples[key].append(value)
    return {key: [mm902._quantile(sorted(values), q) for q in (0.025, 0.975)] for key, values in samples.items()}


def _columns(rows: Sequence[Scored], model: str) -> tuple[list[float], list[int]]:
    return [row.probabilities[model] for row in rows], [row.label for row in rows]


def _calibration_statistics(models: Sequence[str], comparisons: Sequence[tuple[str, str]]):
    def statistics(rows: list[Scored]) -> dict[str, float]:
        result, errors = {}, {}
        for model in models:
            probabilities, labels = _columns(rows, model)
            errors[model] = ece(probabilities, labels)
            result[f"{model}:intercept"], result[f"{model}:slope"] = recalibration(probabilities, labels)
        for candidate, reference in comparisons:
            result[f"{candidate}-{reference}:ece_delta"] = errors[candidate] - errors[reference]
        return result
    return statistics


def summarize(rows: Sequence[Scored], models: Sequence[str] = ANALYZED,
              comparisons: Sequence[tuple[str, str]] = COMPARISONS, *, intervals: bool = True,
              draws: int = DRAWS, perfect_draws: int = PERFECT_DRAWS) -> dict:
    """Accuracy and calibration for each model, plus paired ECE deltas."""
    if not rows:
        raise DataError("calibration summary requires scored games")
    point = _calibration_statistics(models, comparisons)(list(rows))
    bounds = block_bootstrap(rows, _calibration_statistics(models, comparisons), draws=draws) if intervals else {}
    report: dict = {"games": len(rows), "weeks": len({row.week for row in rows}), "models": {}, "paired": {}}
    for model in models:
        probabilities, labels = _columns(rows, model)
        phases = []
        for phase in sorted({row.phase for row in rows}):
            subset = [row for row in rows if row.phase == phase]
            p, y = _columns(subset, model)
            try:
                intercept, slope = recalibration(p, y)
            except DataError:
                intercept = slope = None
            phases.append({"phase": phase, "games": len(subset), "brier": brier(p, y),
                           "intercept": intercept, "slope": slope})
        error = ece(probabilities, labels)
        reference = perfect_calibration_ece(probabilities, draws=perfect_draws)
        report["models"][model] = {
            "brier": brier(probabilities, labels),
            "log_loss": log_loss(probabilities, labels),
            "ece": error,
            "perfect_calibration_ece": reference,
            # The excess is descriptive and conditional on the simulation reference.
            "excess_ece": error - reference["mean"],
            "mean_probability": fsum(probabilities) / len(probabilities),
            "observed_home_rate": sum(labels) / len(labels),
            "calibration_intercept": point[f"{model}:intercept"],
            "calibration_slope": point[f"{model}:slope"],
            "calibration_intercept_ci_95": bounds.get(f"{model}:intercept"),
            "calibration_slope_ci_95": bounds.get(f"{model}:slope"),
            "season_phases": phases,
        }
    for candidate, reference in comparisons:
        key = f"{candidate}-{reference}"
        delta, percentile = point[f"{key}:ece_delta"], bounds.get(f"{key}:ece_delta")
        report["paired"][key] = {
            "brier_delta": report["models"][candidate]["brier"] - report["models"][reference]["brier"],
            "ece_delta": delta,
            # Neither interval has reliable coverage for a binned-ECE difference
            # (the statistic is biased and its bootstrap distribution shifted), so
            # both are reported and neither is used as a gate.
            "ece_delta_ci_95_percentile": percentile,
            "ece_delta_ci_95_basic": None if percentile is None else [2 * delta - percentile[1],
                                                                       2 * delta - percentile[0]],
        }
    report["bootstrap"] = {"draws": draws, "seed": SEED, "block": "ISO calendar week"} if intervals else None
    return report


def calibration_gates(intercept: float, slope: float) -> dict:
    """Screen for departures in global logit-linear intercept and slope."""
    low, high = CALIBRATION_GATES["intercept"]
    floor, ceiling = CALIBRATION_GATES["slope"]
    result = {"intercept": low <= intercept <= high, "slope": floor <= slope <= ceiling}
    return {**result, "passed": all(result.values())}


def gate_operating_characteristics(probabilities: Sequence[float], *,
                                   scenarios: Sequence[tuple[float, float]] = GATE_SCENARIOS,
                                   simulations: int = GATE_SIMULATIONS, seed: int = SEED) -> list[dict]:
    """Estimate v2 pass rates conditional on fixed predictions and independent labels.

    Labels are independent Bernoulli draws from logit P(y=1) = a + b * logit(p).
    The scenarios characterize departures within this logit-linear family.
    """
    logits = [_logit(p) for p in probabilities]
    rng = Random(seed)
    results = []
    for intercept, slope in scenarios:
        passes = {"intercept": 0, "slope": 0, "passed": 0}
        for _ in range(simulations):
            labels = [int(rng.random() < _sigmoid(intercept + slope * value)) for value in logits]
            gates = calibration_gates(*recalibration(probabilities, labels))
            for key in passes:
                passes[key] += gates[key]
        results.append({"true_intercept": intercept, "true_slope": slope, "games": len(logits),
                        "simulations": simulations,
                        **{f"pass_rate_{key}": count / simulations for key, count in passes.items()}})
    return results


def _phases(examples: Sequence[Example]) -> list[int]:
    """Season thirds by game order (examples arrive sorted by cutoff)."""
    return [min(3 * index // len(examples), 2) for index in range(len(examples))]


def _scored(examples: Sequence[Example], probabilities: Mapping[str, Sequence[float]]) -> list[Scored]:
    return [
        Scored(tuple(row.game.schedule_date.isocalendar()[:2]), phase, mm902._label(row),
               {model: values[index] for model, values in probabilities.items()})
        for index, (row, phase) in enumerate(zip(examples, _phases(examples)))
    ]


Featurizer = Callable[[Example], tuple]


def _features(names: Sequence[str]) -> Featurizer:
    return lambda row: tuple(row.values[name] for name in names)


def _out_of_sample(seasons: Mapping[str, list[Example]], featurize: Featurizer,
                   penalties: Sequence[float] | None = None) -> tuple[float, dict[str, list[float]]]:
    """Select the penalty as MM-902 did, returning fold predictions at that penalty."""
    best = None
    grid = mm902.PENALTIES if penalties is None else tuple(penalties)
    if not grid:
        raise DataError("penalty grid must not be empty")
    for penalty in grid:
        predictions, loss, games = {}, [], 0
        for end in (1, 2):
            training = [row for season in mm902.DEVELOPMENT[:end] for row in seasons[season]]
            validation = seasons[mm902.DEVELOPMENT[end]]
            model = fit([featurize(row) for row in training], [mm902._label(row) for row in training], penalty)
            predictions[mm902.DEVELOPMENT[end]] = [model.predict(featurize(row)) for row in validation]
            loss.append(fsum((p - mm902._label(row)) ** 2
                             for p, row in zip(predictions[mm902.DEVELOPMENT[end]], validation)))
            games += len(validation)
        pooled = fsum(loss) / games
        if best is None or (pooled, -penalty) < (best[0], -best[1]):
            best = (pooled, penalty, predictions)
    return best[1], best[2]


def _validation_rows(seasons: Mapping[str, list[Example]]) -> list[Example]:
    return [row for season in mm902.DEVELOPMENT[1:] for row in seasons[season]]


def _pooled(predictions: Mapping[str, list[float]]) -> list[float]:
    return [p for season in mm902.DEVELOPMENT[1:] for p in predictions[season]]


def _score(seasons: Mapping[str, list[Example]], predictions: Mapping[str, list[float]]) -> dict:
    result = {}
    for season in mm902.DEVELOPMENT[1:]:
        labels = [mm902._label(row) for row in seasons[season]]
        result[season] = {"brier": brier(predictions[season], labels),
                          "log_loss": log_loss(predictions[season], labels)}
    labels = [mm902._label(row) for row in _validation_rows(seasons)]
    probabilities = _pooled(predictions)
    intercept, slope = recalibration(probabilities, labels)
    return {"folds": result, "brier": brier(probabilities, labels), "log_loss": log_loss(probabilities, labels),
            "ece": ece(probabilities, labels), "calibration_intercept": intercept, "calibration_slope": slope}


def change_justified(baseline: Mapping, candidate: Mapping,
                     minimum_gain: float = PHASE_RULE["minimum_pooled_brier_gain"]) -> dict:
    """Apply the predeclared model-change rule to two development scores."""
    gain = baseline["brier"] - candidate["brier"]
    rule = {
        "brier_gain": gain >= minimum_gain,
        "every_fold": all(candidate["folds"][season]["brier"] < baseline["folds"][season]["brier"]
                          for season in baseline["folds"]),
        "log_loss": candidate["log_loss"] <= baseline["log_loss"],
    }
    return {"pooled_brier_gain": gain, "rule": rule, "justified": all(rule.values())}


def _phase_candidates(seasons: Mapping[str, list[Example]], opens: Mapping[str, date],
                      baseline: dict) -> dict:
    full = _features(mm902.FEATURES[FULL])

    def days(row: Example) -> int:
        return (row.game.schedule_date - opens[row.season]).days

    def elo(row: Example) -> float:
        return row.values["elo_home_log_odds"]

    candidates = {
        # Predeclared before testing (P1, P2).
        "phase-early-elo": (False, lambda row: full(row) + (
            elo(row) * max(0.0, 1 - days(row) / PHASE_EARLY_DAYS),)),
        "phase-linear-elo": (False, lambda row: full(row) + (elo(row) * min(1.0, days(row) / PHASE_SEASON_DAYS),)),
        # Added after independent review, judged by the same rule.
        "missing-indicator": (True, lambda row: full(row) + (float(row.values["point_diff_diff_10"] is None),)),
        "elo-signed-square": (True, lambda row: full(row) + (elo(row) * abs(elo(row)),)),
    }
    results = {}
    for name, (after_review, featurize) in candidates.items():
        penalty, predictions = _out_of_sample(seasons, featurize)
        score = _score(seasons, predictions)
        results[name] = {"added_after_review": after_review, "selected_penalty": penalty, **score,
                         **change_justified(baseline, score)}
    return results


def _nested_recalibration(seasons: Mapping[str, list[Example]], penalties: Mapping[str, float]) -> dict:
    """Map fit on 2023–24 out-of-sample predictions, applied to the next fold's 2024–25 predictions."""
    first, second, third = (seasons[name] for name in mm902.DEVELOPMENT)
    results = {}
    for version in (FITTED, FULL):
        featurize = _features(mm902.FEATURES[version])
        early = fit([featurize(r) for r in first], [mm902._label(r) for r in first], penalties[version])
        intercept, slope = recalibration([early.predict(featurize(r)) for r in second],
                                         [mm902._label(r) for r in second])
        training = first + second
        later = fit([featurize(r) for r in training], [mm902._label(r) for r in training], penalties[version])
        raw = [later.predict(featurize(r)) for r in third]
        adjusted = [_sigmoid(intercept + slope * _logit(p)) for p in raw]
        labels = [mm902._label(r) for r in third]
        results[version] = {
            "map_intercept": intercept, "map_slope": slope,
            "raw": {"brier": brier(raw, labels), "log_loss": log_loss(raw, labels), "ece": ece(raw, labels)},
            "recalibrated": {"brier": brier(adjusted, labels), "log_loss": log_loss(adjusted, labels),
                             "ece": ece(adjusted, labels)},
        }
    return results


def _frozen_penalties(frozen_path: Path) -> tuple[dict, dict[str, float]]:
    frozen, _ = mm902._read_frozen(frozen_path)
    if frozen["freeze_id"] != MM902_FREEZE_ID:
        raise DataError("expected the published MM-902 freeze")
    return frozen, {version: frozen["models"][version]["selected"]["penalty"] for version in mm902.FEATURES}


def development(bundle: Path, frozen_path: Path, *, draws: int = DRAWS, perfect_draws: int = PERFECT_DRAWS,
                gate_simulations: int = GATE_SIMULATIONS) -> dict:
    """Out-of-sample calibration evidence from MM-902's development folds only."""
    frozen, penalties = _frozen_penalties(frozen_path)
    loaded = {season: load_season(bundle, season, expected_dataset_id=mm902.DATASET_ID)
              for season in mm902.DEVELOPMENT}
    opens = {season: min(row.game.schedule_date for row in rows) for season, rows in loaded.items()}
    seasons = {season: mm902._eligible(rows) for season, rows in loaded.items()}
    validation = _validation_rows(seasons)

    predictions = {ELO: [row.values["elo_home_win_probability"] for row in validation]}
    ablations = {}
    for name, names in ABLATIONS.items():
        penalty, folds = _out_of_sample(seasons, _features(names))
        if name in penalties and penalty != penalties[name]:
            raise DataError(f"{name} did not reproduce the frozen MM-902 penalty")
        ablations[name] = {"features": list(names), "selected_penalty": penalty, **_score(seasons, folds)}
        if name in mm902.FEATURES:
            predictions[name] = _pooled(folds)

    rows = [Scored(tuple(row.game.schedule_date.isocalendar()[:2]), phase, mm902._label(row),
                   {model: predictions[model][index] for model in ANALYZED})
            for index, (row, phase) in enumerate(zip(validation, [
                phase for season in mm902.DEVELOPMENT[1:] for phase in _phases(seasons[season])]))]
    fold_reports = {}
    offset = 0
    for season in mm902.DEVELOPMENT[1:]:
        count = len(seasons[season])
        fold_reports[season] = summarize(rows[offset:offset + count], intervals=False, perfect_draws=perfect_draws)
        offset += count

    imputed = [index for index, row in enumerate(validation) if row.values["point_diff_diff_10"] is None]
    missing = {}
    for model in (FITTED, FULL):
        p = [predictions[model][i] for i in imputed]
        y = [mm902._label(validation[i]) for i in imputed]
        missing[model] = {"games": len(imputed), "brier": brier(p, y) if p else None,
                          "mean_probability": fsum(p) / len(p) if p else None,
                          "observed_home_rate": sum(y) / len(y) if y else None}

    drift = {}
    for season, rows_in_season in seasons.items():
        labels = [mm902._label(row) for row in rows_in_season]
        intercept, slope = recalibration([row.values["elo_home_win_probability"] for row in rows_in_season], labels)
        drift[season] = {"games": len(labels), "home_rate": sum(labels) / len(labels),
                         "elo_recalibration_intercept": intercept, "elo_recalibration_slope": slope}

    curve = {}
    for version in mm902.FEATURES:
        curve[version] = {}
        for penalty in WIDE_PENALTIES:
            _, folds = _out_of_sample(seasons, _features(mm902.FEATURES[version]), (penalty,))
            curve[version][str(penalty)] = _score(seasons, folds)["brier"]

    single_season = predictions[FULL][-len(seasons[mm902.DEVELOPMENT[-1]]):]
    report = {
        "protocol_version": PROTOCOL_VERSION,
        "dataset_id": mm902.DATASET_ID,
        "mm902_freeze_id": frozen["freeze_id"],
        "seasons_decoded": list(mm902.DEVELOPMENT),
        "holdout_decoded": False,
        "development_folds": [
            {"training": list(mm902.DEVELOPMENT[:end]), "validation": mm902.DEVELOPMENT[end]} for end in (1, 2)],
        "pooled_out_of_sample": summarize(rows, draws=draws, perfect_draws=perfect_draws),
        "per_fold": fold_reports,
        "season_drift": drift,
        "penalty_curve_pooled_brier": curve,
        "feature_ablations": ablations,
        "imputed_rolling_rows": missing,
        "nested_recalibration": _nested_recalibration(seasons, penalties),
        "season_phase_candidates": {
            "rule": PHASE_RULE, "early_days": PHASE_EARLY_DAYS, "season_days": PHASE_SEASON_DAYS,
            "baseline": FULL, "results": _phase_candidates(seasons, opens, ablations[FULL]),
        },
        "calibration_gates": CALIBRATION_GATES,
        "calibration_screen_scope": CALIBRATION_SCREEN_SCOPE,
        "gate_operating_characteristics": {
            "basis": f"fixed {FULL} out-of-sample predictions for {mm902.DEVELOPMENT[-1]}",
            "outcome_model": "independent Bernoulli draws with logit P(Y=1) = intercept + slope * logit(p)",
            "seed": SEED,
            "results": gate_operating_characteristics(single_season, simulations=gate_simulations),
        },
    }
    return {**report, "report_id": sha256(_encoded(report)).hexdigest()}


def _published_forecasts(path: Path) -> dict[str, dict[str, tuple[str, float]]]:
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != MM902_FORECASTS_SHA256:
        raise DataError("forecasts do not match the published MM-902 holdout hash")
    forecasts: dict[str, dict[str, tuple[str, float]]] = defaultdict(dict)
    for line in raw.splitlines():
        row = json.loads(line)
        forecasts[row["model_version"]][row["game_id"]] = (row["cutoff"], float(row["home_win_probability"]))
    return forecasts


def reanalyze(bundle: Path, frozen_path: Path, report_path: Path, forecasts_path: Path, *,
              draws: int = DRAWS, perfect_draws: int = PERFECT_DRAWS) -> dict:
    """Post-hoc uncertainty for MM-902's published holdout calibration result."""
    frozen, _ = _frozen_penalties(frozen_path)
    raw_report = report_path.read_bytes()
    if sha256(raw_report).hexdigest() != MM902_REPORT_SHA256:
        raise DataError("holdout report does not match the published MM-902 report hash")
    published = json.loads(raw_report)
    if (published.get("freeze_id") != frozen["freeze_id"]
            or published.get("forecasts_sha256") != MM902_FORECASTS_SHA256):
        raise DataError("holdout report does not belong to the published MM-902 run")
    forecasts = _published_forecasts(forecasts_path)
    examples = mm902._eligible(load_season(bundle, mm902.HOLDOUT, expected_dataset_id=mm902.DATASET_ID))
    probabilities: dict[str, list[float]] = {model: [] for model in ANALYZED}
    for row in examples:
        for model in ANALYZED:
            if row.game.game_id not in forecasts.get(model, {}):
                raise DataError(f"published forecasts lack {model} for {row.game.game_id}")
            cutoff, value = forecasts[model][row.game.game_id]
            if datetime.fromisoformat(cutoff) != row.cutoff:
                raise DataError("published forecast cutoff does not match the holdout game")
            probabilities[model].append(value)
    summary = summarize(_scored(examples, probabilities), draws=draws, perfect_draws=perfect_draws)
    for model in ANALYZED:
        expected = published["reports"][model]["calibration"]["ece"]
        if abs(summary["models"][model]["ece"] - expected) > 1e-12:
            raise DataError(f"{model} ECE does not reproduce the published MM-902 value")
    report = {
        "protocol_version": PROTOCOL_VERSION,
        "mm902_freeze_id": frozen["freeze_id"],
        "mm902_forecasts_sha256": MM902_FORECASTS_SHA256,
        "cohort": mm902.HOLDOUT,
        "post_hoc": True,
        "used_for_model_selection": False,
        "published_ece_reproduced": True,
        "published_report_sha256": MM902_REPORT_SHA256,
        "published_promotion_criteria_unchanged": published["promotion_criteria_met"],
        "published_pilot_gate_passed": published["pilot_gate_passed"],
        "summary": summary,
        "calibration_screen_scope": CALIBRATION_SCREEN_SCOPE,
        # Descriptive only: protocol v2 was revised after this cohort's v1 result was known.
        "v2_gates_applied_post_hoc": {
            model: calibration_gates(summary["models"][model]["calibration_intercept"],
                                     summary["models"][model]["calibration_slope"])
            for model in ANALYZED
        },
    }
    return {**report, "report_id": sha256(_encoded(report)).hexdigest()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("development", "reanalyze"):
        command = commands.add_parser(name)
        command.add_argument("--bundle", type=Path, required=True)
        command.add_argument("--frozen", type=Path, required=True)
        command.add_argument("--output", type=Path, required=True)
        if name == "reanalyze":
            command.add_argument("--report", type=Path, required=True)
            command.add_argument("--forecasts", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.output.exists() or args.output.is_symlink():
            raise DataError("choose a new output directory")
        if args.command == "development":
            name, report = "development.json", development(args.bundle, args.frozen)
        else:
            name, report = "reanalysis.json", reanalyze(args.bundle, args.frozen, args.report, args.forecasts)
        with TemporaryDirectory(dir=args.output.parent, prefix=".mm-902-b-") as temporary:
            staging = Path(temporary) / "report"
            staging.mkdir(mode=0o700)
            (staging / name).write_bytes(_encoded(report))
            staging.rename(args.output)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
