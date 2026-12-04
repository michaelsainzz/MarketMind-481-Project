"""Develop and score the frozen Phase 1 NBA logistic experiment offline."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import asdict
from decimal import Decimal
from hashlib import sha256
import json
from math import fsum, log, log1p
from pathlib import Path
from random import Random
import sys
from tempfile import TemporaryDirectory

from .forecast_evaluation import compare_formal_experiments, evaluate_formal_experiment
from .models import DataError, Forecast
from .statistical_data import Example, load_season
from .statistical_model import LogisticModel, fit


DATASET_ID = "096306e32368d17183e193916c0961a2399bcf3dd7e017bdd46786af6f738d09"
PROTOCOL_VERSION = "mm-902-historical-v1"
DEVELOPMENT = ("2021-22", "2023-24", "2024-25")
HOLDOUT = "2025-26"
PENALTIES = (0.001, 0.01, 0.1, 1.0)
FEATURES = {
    "nba-fitted-elo-v1": ("elo_home_log_odds",),
    "nba-logistic-five-v1": ("elo_home_log_odds", "point_diff_diff_5", "win_rate_diff_5"),
    "nba-logistic-full-v1": (
        "elo_home_log_odds", "point_diff_diff_5", "win_rate_diff_5",
        "point_diff_diff_10", "win_rate_diff_10",
    ),
}
FULL = "nba-logistic-full-v1"
REFERENCES = ("nba-elo-v1", "nba-fitted-elo-v1")
EPSILON = 1e-6
BOOTSTRAP_DRAWS = 4000
BOOTSTRAP_SEED = 902
POLICY = {
    "minimum_brier_gain": 0.002,
    "minimum_coverage": 0.98,
    "maximum_log_loss_increase": 0.005,
    "maximum_ece_increase": 0.01,
}


def _encoded(data: object) -> bytes:
    return (json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n").encode()


def _digest(data: object) -> str:
    return sha256(_encoded(data)).hexdigest()


def _label(example: Example) -> int:
    return int(example.outcome.winner_code == example.outcome.home_code)


def _eligible(examples: list[Example]) -> list[Example]:
    return [example for example in examples if example.values["elo_home_win_probability"] is not None]


def _values(example: Example, version: str) -> tuple:
    return tuple(example.values[name] for name in FEATURES[version])


def _fit(examples: list[Example], version: str, penalty: float) -> LogisticModel:
    return fit([_values(row, version) for row in examples], [_label(row) for row in examples], penalty)


def _specification() -> dict:
    return {
        "protocol_version": PROTOCOL_VERSION,
        "dataset_id": DATASET_ID,
        "development": list(DEVELOPMENT),
        "holdout": HOLDOUT,
        "penalty_grid": list(PENALTIES),
        "features": {key: list(values) for key, values in FEATURES.items()},
        "promotion": POLICY,
        "log_loss_epsilon": EPSILON,
        "bootstrap": {"draws": BOOTSTRAP_DRAWS, "seed": BOOTSTRAP_SEED, "block": "ISO calendar week"},
    }


def develop(bundle: Path) -> dict:
    seasons = [_eligible(load_season(bundle, season, expected_dataset_id=DATASET_ID)) for season in DEVELOPMENT]
    frozen = {
        "specification": _specification(),
        "development_eligible_games": dict(zip(DEVELOPMENT, map(len, seasons))),
        "models": {},
    }
    for version in FEATURES:
        grid = []
        for penalty in PENALTIES:
            folds = []
            for end in (1, 2):
                training = [row for season in seasons[:end] for row in season]
                validation = seasons[end]
                model = _fit(training, version, penalty)
                loss_sum = fsum((model.predict(_values(row, version)) - _label(row)) ** 2 for row in validation)
                folds.append({
                    "training": list(DEVELOPMENT[:end]),
                    "validation": DEVELOPMENT[end],
                    "training_games": len(training),
                    "games": len(validation),
                    "brier_sum": loss_sum,
                })
            total_loss = fsum(result["brier_sum"] for result in folds)
            grid.append({
                "penalty": penalty,
                "validation_brier": total_loss / sum(result["games"] for result in folds),
                "folds": folds,
            })
        selected = min(grid, key=lambda entry: (entry["validation_brier"], -entry["penalty"]))
        model = _fit([row for season in seasons for row in season], version, selected["penalty"])
        frozen["models"][version] = {"validation_grid": grid, "selected": selected, "fit": model.to_dict()}
    return {**frozen, "freeze_id": _digest(frozen)}


def _read_frozen(path: Path) -> tuple[dict, dict[str, LogisticModel]]:
    frozen = json.loads(path.read_bytes())
    if not isinstance(frozen, dict):
        raise DataError("invalid frozen model artifact")
    saved_id = frozen.pop("freeze_id", None)
    if saved_id != _digest(frozen) or frozen.get("specification") != _specification():
        raise DataError("frozen model hash or protocol mismatch")
    records = frozen.get("models")
    if not isinstance(records, dict) or set(records) != set(FEATURES):
        raise DataError("frozen model variants do not match the protocol")
    models = {version: LogisticModel.from_dict(records[version]["fit"]) for version in FEATURES}
    return {**frozen, "freeze_id": saved_id}, models


def _forecasts(examples: list[Example], models: dict[str, LogisticModel]) -> dict[str, list[Forecast]]:
    predictions = {version: [] for version in (*FEATURES, "nba-elo-v1", "nba-half-v1")}
    for row in examples:
        probabilities = {version: model.predict(_values(row, version)) for version, model in models.items()}
        probabilities["nba-elo-v1"] = row.values["elo_home_win_probability"]
        probabilities["nba-half-v1"] = 0.5
        for version, value in probabilities.items():
            home = Decimal(str(value))
            predictions[version].append(Forecast(row.game.game_id, row.cutoff, home, Decimal(1) - home, version))
    return predictions


def _log_loss(probability: float, label: int) -> float:
    probability = min(1 - EPSILON, max(EPSILON, probability))
    return -log(probability) if label else -log1p(-probability)


def _quantile(values: list[float], probability: float) -> float:
    position = (len(values) - 1) * probability
    base = int(position)
    return values[base] + (position - base) * (values[min(base + 1, len(values) - 1)] - values[base])


def _blocked_uncertainty(examples: list[Example], candidate: list[Forecast], reference: list[Forecast]) -> dict:
    blocks = defaultdict(list)
    for row, a, b in zip(examples, candidate, reference, strict=True):
        if (a.game_id, a.cutoff) != (row.game.game_id, row.cutoff) or (b.game_id, b.cutoff) != (a.game_id, a.cutoff):
            raise DataError("paired forecasts must match game and cutoff")
        y = _label(row)
        p, q = float(a.home_win_probability), float(b.home_win_probability)
        year, week, _ = row.game.schedule_date.isocalendar()
        blocks[year, week].append(((p - y) ** 2 - (q - y) ** 2, _log_loss(p, y) - _log_loss(q, y)))
    if len(blocks) < 2:
        raise DataError("paired bootstrap requires at least two calendar weeks")
    groups = [
        (len(block), fsum(row[0] for row in block), fsum(row[1] for row in block))
        for _, block in sorted(blocks.items())
    ]
    brier, log_loss = [], []
    rng = Random(BOOTSTRAP_SEED)
    for _ in range(BOOTSTRAP_DRAWS):
        sample = rng.choices(groups, k=len(groups))
        count = sum(group[0] for group in sample)
        brier.append(fsum(group[1] for group in sample) / count)
        log_loss.append(fsum(group[2] for group in sample) / count)
    return {
        "games": len(examples),
        "blocks": len(groups),
        "brier_ci_95": [_quantile(sorted(brier), q) for q in (0.025, 0.975)],
        "log_loss_ci_95": [_quantile(sorted(log_loss), q) for q in (0.025, 0.975)],
    }


def holdout(bundle: Path, frozen_path: Path) -> tuple[dict, bytes]:
    frozen, models = _read_frozen(frozen_path)
    season = load_season(bundle, HOLDOUT, expected_dataset_id=DATASET_ID)
    examples = _eligible(season)
    games = [row.game for row in examples]
    outcomes = {row.game.game_id: row.outcome for row in examples}
    forecasts = _forecasts(examples, models)
    reports = {
        version: asdict(evaluate_formal_experiment(rows, outcomes, expected_games=games, eps=EPSILON))
        for version, rows in forecasts.items()
    }
    comparisons = {}
    for version in forecasts:
        if version == FULL:
            continue
        # MM-902-A reports B minus A. Put the full model in B for every delta.
        result = compare_formal_experiments(
            forecasts[version], forecasts[FULL], outcomes, expected_games=games, eps=EPSILON,
        )
        if len(result.alignment.paired_games) != len(games) or result.alignment.cutoff_mismatches:
            raise DataError("formal evaluation did not preserve the common holdout cohort")
        interval = _blocked_uncertainty(examples, forecasts[FULL], forecasts[version])
        comparisons[version] = {
            **interval,
            "brier_delta": result.brier_delta,
            "log_loss_delta": result.log_loss_delta,
            "accuracy_delta": result.accuracy_delta,
            "accuracy_games": result.mcnemar_games,
            "ece_delta": reports[FULL]["calibration"]["ece"] - reports[version]["calibration"]["ece"],
        }
    coverage = len(examples) / len(season)
    criteria = {
        "coverage": coverage >= POLICY["minimum_coverage"]
        and all(report["coverage"]["evaluated_games"] == len(examples) for report in reports.values()),
        "brier": all(comparisons[k]["brier_delta"] <= -POLICY["minimum_brier_gain"]
                     and comparisons[k]["brier_ci_95"][1] < 0 for k in REFERENCES),
        "log_loss": all(comparisons[k]["log_loss_delta"] <= POLICY["maximum_log_loss_increase"] for k in REFERENCES),
        "calibration": all(comparisons[k]["ece_delta"] <= POLICY["maximum_ece_increase"] for k in REFERENCES),
    }
    serialized = b"".join(
        _encoded({
            "game_id": row.game_id,
            "cutoff": row.cutoff.isoformat(),
            "model_version": row.model_version,
            "home_win_probability": str(row.home_win_probability),
            "away_win_probability": str(row.away_win_probability),
        })
        for version in sorted(forecasts)
        for row in forecasts[version]
    )
    return {
        "specification": _specification(),
        "freeze_id": frozen["freeze_id"],
        "historical_reconstruction": True,
        "expected_games": len(season),
        "eligible_games": len(examples),
        "common_coverage": coverage,
        "cold_start_exclusions": len(season) - len(examples),
        "reports": reports,
        "full_vs": comparisons,
        "promotion_criteria_met": criteria,
        "pilot_gate_passed": all(criteria.values()),
        "forecasts_sha256": sha256(serialized).hexdigest(),
    }, serialized


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("develop", "holdout"):
        command = commands.add_parser(name)
        command.add_argument("--bundle", type=Path, required=True)
        command.add_argument("--output", type=Path, required=True)
        if name == "holdout":
            command.add_argument("--frozen", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.output.exists() or args.output.is_symlink():
            raise DataError("choose a new output directory")
        with TemporaryDirectory(dir=args.output.parent, prefix=".mm-902-") as temporary:
            staging = Path(temporary) / "bundle"
            staging.mkdir(mode=0o700)
            if args.command == "develop":
                (staging / "frozen.json").write_bytes(_encoded(develop(args.bundle)))
            else:
                report, forecasts = holdout(args.bundle, args.frozen)
                (staging / "holdout.json").write_bytes(_encoded(report))
                (staging / "forecasts.jsonl").write_bytes(forecasts)
            staging.rename(args.output)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
