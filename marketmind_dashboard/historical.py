"""Build a reproducible, as-of NBA feature dataset from frozen local snapshots."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
import json
from math import log
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

from . import elo
from .historical_balldontlie import normalize_balldontlie
from .historical_input import (
    Final, HistoricalInput, INPUT_VERSION, Match, PROVIDER_GAME_IDS, PROVIDER_INPUT_VERSION,
    ScheduleEvidence, TEAM_CODES, load_inputs, normalize_nba, season_name,
)
from .models import DataError, Game, NBA_FINAL, NBA_SCHEDULED, Source, Team
from .nba import Schedule


DATASET_VERSION = "nba-history-dataset-v1"
PROVIDER_DATASET_VERSION = "nba-history-dataset-v2"
FEATURE_VERSION = "nba-pregame-features-v1"
FORECAST_LEAD = timedelta(minutes=60)
WINDOWS = (5, 10)
LOGIT_CLIP = 1e-6
TEAMS = {
    team_id: Team(code, code, code, team_id)
    for team_id, code in TEAM_CODES.items()
}


def _same_schedule(left: Match, right: Match) -> bool:
    return replace(left, is_neutral=None) == replace(right, is_neutral=None)


def _availability(prior: Final, target: Match, cutoff: datetime) -> str | None:
    if prior.match.tipoff_utc >= cutoff:
        return None
    if prior.result_available_at is not None:
        return "timestamped" if prior.result_available_at <= cutoff else None
    if (prior.match.schedule_date < target.schedule_date
            and cutoff - prior.match.tipoff_utc >= elo.REPLAY_RESULT_BUFFER):
        return "reconstructed"
    return None


def _archived_schedule(
    snapshots: list[ScheduleEvidence], target: Match, cutoff: datetime,
) -> tuple[ScheduleEvidence | None, str]:
    eligible = [snapshot for snapshot in snapshots if snapshot.observed_at <= cutoff]
    if not eligible:
        return None, "no_archive_at_cutoff"
    latest = eligible[-1]
    if any(
        item.complete_through != latest.complete_through or item.matches != latest.matches
        for item in eligible
        if item.observed_at == latest.observed_at
    ):
        return None, "conflicting_schedule_snapshots"
    scheduled = latest.matches.get(target.game_id)
    if scheduled is None:
        if latest.complete_through >= target.schedule_date:
            return None, "target_absent_from_complete_archive"
        return None, "target_missing_from_archive"
    if not _same_schedule(scheduled, target):
        return None, "target_schedule_revision"
    return latest, "verified_snapshot"


def _rest(
    snapshot: ScheduleEvidence | None, schedule_reason: str, target: Match,
    team_id: int, cutoff: datetime,
) -> tuple[int | None, str | None]:
    if snapshot is None:
        return None, schedule_reason
    matches = [
        item for item in snapshot.matches.values()
        if item.schedule_date < target.schedule_date and item.tipoff_utc < cutoff
        and team_id in (item.home_team_id, item.away_team_id)
    ]
    if snapshot.complete_through < target.schedule_date - timedelta(days=1):
        return None, "schedule_coverage_ends_before_previous_date"
    if not matches:
        return None, "no_prior_scheduled_game"
    previous = max(matches, key=lambda item: item.tipoff_utc)
    if previous.tipoff_utc >= snapshot.observed_at:
        return None, "prior_game_after_archive_observation"
    return (target.schedule_date - previous.schedule_date).days - 1, None


def _game(match: Match, *, scores: tuple[int, int] | None = None) -> Game:
    return Game(
        game_id=match.game_id,
        schedule_date=match.schedule_date,
        tipoff=match.tipoff_utc,
        status=NBA_FINAL if scores is not None else NBA_SCHEDULED,
        status_text="Final" if scores is not None else "Scheduled",
        home=TEAMS[match.home_team_id],
        away=TEAMS[match.away_team_id],
        home_score=scores[0] if scores else None,
        away_score=scores[1] if scores else None,
        is_neutral=match.is_neutral,
    )


def _team_margin(result: Final, team_id: int) -> int:
    margin = result.home_score - result.away_score
    return margin if result.match.home_team_id == team_id else -margin


def _rolling(features: dict, missing: dict, histories: dict, target: Match) -> None:
    for window in WINDOWS:
        home = histories[target.home_team_id][-window:]
        away = histories[target.away_team_id][-window:]
        rate_key = f"win_rate_diff_{window}"
        points_key = f"point_diff_diff_{window}"
        if min(len(home), len(away)) < window:
            missing[rate_key] = missing[points_key] = "insufficient_history"
            features[rate_key] = features[points_key] = None
            continue
        home_margins = [_team_margin(item, target.home_team_id) for item in home]
        away_margins = [_team_margin(item, target.away_team_id) for item in away]
        features[rate_key] = (sum(margin > 0 for margin in home_margins)
                              - sum(margin > 0 for margin in away_margins)) / window
        features[points_key] = (sum(home_margins) - sum(away_margins)) / window


def _feature_row(
    item: Final, prior: list[Final], games: dict[str, Game], snapshots: list[ScheduleEvidence],
    publication: Source, sample_kind: str, namespace: str,
) -> tuple[dict | None, str]:
    target = item.match
    cutoff = target.tipoff_utc - FORECAST_LEAD
    snapshot, schedule_reason = _archived_schedule(snapshots, target, cutoff)
    if schedule_reason in {
        "target_schedule_revision", "target_absent_from_complete_archive", "conflicting_schedule_snapshots",
    }:
        return None, schedule_reason
    neutral = snapshot.matches[target.game_id].is_neutral if snapshot else None
    eligibility = Counter()
    eligible = []
    histories = defaultdict(list)
    for earlier in prior:
        method = _availability(earlier, target, cutoff)
        if method is not None:
            eligibility[method] += 1
            eligible.append(earlier)
            histories[earlier.match.home_team_id].append(earlier)
            histories[earlier.match.away_team_id].append(earlier)
    home_history, away_history = histories[target.home_team_id], histories[target.away_team_id]
    missing = {}
    features = {"venue_is_neutral": neutral}
    if neutral is None:
        missing["venue_is_neutral"] = "archive_venue_missing" if snapshot else schedule_reason
    for side, team_id in (("home", target.home_team_id), ("away", target.away_team_id)):
        rest, reason = _rest(snapshot, schedule_reason, target, team_id, cutoff)
        features[f"{side}_rest_days"] = rest
        features[f"{side}_back_to_back"] = (rest == 0) if rest is not None else None
        if reason:
            missing[f"{side}_rest_days"] = missing[f"{side}_back_to_back"] = reason
    _rolling(features, missing, histories, target)

    # Exclude reported late finals before handing the same population and the
    # established stricter replay rule to the unchanged Phase 0 Elo.
    rating_history = tuple(
        games[earlier.match.game_id] for earlier in eligible
        if earlier.match.schedule_date < target.schedule_date
        and cutoff - earlier.match.tipoff_utc >= elo.REPLAY_RESULT_BUFFER
    )
    if rating_history:
        matchup = _game(replace(target, is_neutral=neutral))
        if namespace == PROVIDER_GAME_IDS:
            # These finals were already validated and sorted within one season.
            home_probability, away_probability = elo._probabilities(
                matchup, rating_history, neutral=neutral is True,
            )
        else:
            forecast = elo.predict(
                matchup, Schedule(target.season, rating_history, publication),
                cutoff=cutoff, backtest=True,
            )
            home_probability, away_probability = forecast.home_win_probability, forecast.away_win_probability
        home = float(home_probability)
        clipped = min(1 - LOGIT_CLIP, max(LOGIT_CLIP, home))
        features.update(
            elo_home_win_probability=home,
            elo_away_win_probability=float(away_probability),
            elo_home_log_odds=log(clipped / (1 - clipped)),
        )
    else:
        for key in ("elo_home_win_probability", "elo_away_win_probability", "elo_home_log_odds"):
            features[key] = None
            missing[key] = "no_eligible_elo_history"

    return {
        "game_id": target.game_id,
        "season": target.season,
        "schedule_date": target.schedule_date.isoformat(),
        "tipoff_utc": target.tipoff_utc.isoformat(),
        "forecast_cutoff_utc": cutoff.isoformat(),
        "cutoff_basis": "archived_schedule" if snapshot else "reconstructed_tipoff",
        "sample_kind": sample_kind,
        "home_team_id": target.home_team_id,
        "away_team_id": target.away_team_id,
        "target_source_ids": item.source_ids,
        "schedule_source_id": snapshot.source_id if snapshot else None,
        "result_eligibility_counts": {kind: eligibility[kind] for kind in ("timestamped", "reconstructed")},
        "elo_history_count": len(rating_history),
        "home_rolling_history_ids": [result.match.game_id for result in home_history[-max(WINDOWS):]],
        "away_rolling_history_ids": [result.match.game_id for result in away_history[-max(WINDOWS):]],
        "features": features,
        "missing": missing,
    }, ""


def _label(item: Final) -> dict:
    match = item.match
    return {
        "game_id": match.game_id,
        "season": match.season,
        "schedule_date": match.schedule_date.isoformat(),
        "tipoff_utc": match.tipoff_utc.isoformat(),
        "home_team_id": match.home_team_id,
        "away_team_id": match.away_team_id,
        "archived_is_neutral": match.is_neutral,
        "home_score": item.home_score,
        "away_score": item.away_score,
        "home_win": int(item.home_score > item.away_score),
        "source_ids": item.source_ids,
        "earliest_input_observation_utc": item.observed_at.isoformat(),
        "result_available_at": item.result_available_at.isoformat() if item.result_available_at else None,
        "result_evidence_url": item.result_evidence_url,
    }


def _coverage(season: str, finals: list[Final], duplicates: int, features: int) -> dict:
    counts = Counter(team_id for item in finals for team_id in (item.match.home_team_id, item.match.away_team_id))
    expected = 72 if season == "2020-21" else 82
    return {
        "expected_games": expected * len(TEAM_CODES) // 2,
        "usable_finals": len(finals),
        "feature_rows": features,
        "duplicate_rows_collapsed": duplicates,
        "complete": all(counts[team_id] == expected for team_id in TEAM_CODES),
        "teams": {
            code: {"nba_team_id": team_id, "expected_games": expected, "usable_finals": counts[team_id]}
            for team_id, code in TEAM_CODES.items()
        },
    }


def _render_rows(data: HistoricalInput, seasons: list[str], sample_kind: str) -> tuple[list[dict], list[dict], dict, list[dict]]:
    features, labels, coverage, skipped = [], [], {}, []
    for season in sorted(seasons):
        finals = [item for item in data.finals if item.match.season == season]
        snapshots = [item for item in data.schedules if item.season == season]
        emitted = 0
        if finals:
            games = {
                item.match.game_id: _game(item.match, scores=(item.home_score, item.away_score))
                for item in finals
            }
            newest_id = max({sid for item in finals for sid in item.source_ids},
                            key=lambda sid: (data.sources[sid]["observed_at"], sid))
            origin = data.sources[newest_id]
            publication = Source(origin["url"], datetime.fromisoformat(origin["observed_at"]))
            for index, item in enumerate(finals):
                row, reason = _feature_row(item, finals[:index], games, snapshots, publication, sample_kind, data.namespace)
                if row is None:
                    skipped.append({"game_id": item.match.game_id, "reason": reason})
                else:
                    features.append(row)
                    emitted += 1
                labels.append(_label(item))
        coverage[season] = _coverage(season, finals, data.duplicate_counts[season], emitted)
    return features, labels, coverage, skipped


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _json_lines(rows: list[dict]) -> bytes:
    return "".join(_json(row) + "\n" for row in rows).encode("utf-8")


def build_dataset(
    paths: list[Path], output: Path, seasons: list[str] | None = None, *,
    require_complete: bool = False,
) -> dict:
    if output.exists() or output.is_symlink():
        raise DataError(f"output already exists: {output}")
    data = load_inputs(paths)
    requested = sorted({season_name(season) for season in seasons}) if seasons else sorted({
        item.match.season for item in data.finals
    })
    if not requested:
        raise DataError(f"no usable regular-season finals exist ({len(data.issues)} input issues)")
    sample_kind = "synthetic" if data.synthetic else "historical_reconstruction"
    features, labels, coverage, skipped = _render_rows(data, requested, sample_kind)
    if not features:
        reasons = Counter(item["reason"] for item in skipped)
        detail = ", ".join(f"{reason}={count}" for reason, count in sorted(reasons.items()))
        raise DataError(
            f"no historical feature rows qualify ({len(data.issues)} input issues"
            + (f"; {detail}" if detail else "") + ")"
        )
    clean_finals = not any(issue["kind"] != "invalid_schedule" for issue in data.issues)
    complete = (
        not data.synthetic and len(coverage) >= 2 and clean_finals
        and all(row["complete"] for row in coverage.values())
    )
    if require_complete and not complete:
        detail = ", ".join(f"{season} {row['usable_finals']}/{row['expected_games']}"
                           for season, row in sorted(coverage.items()))
        raise DataError(f"need at least two complete seasons and clean finals ({detail}; {len(data.issues)} issues)")

    artifacts = {"features.jsonl": _json_lines(features), "labels.jsonl": _json_lines(labels)}
    artifact_digests = {name: sha256(content).hexdigest() for name, content in artifacts.items()}
    coverage_status = "complete_seasons" if complete else "exploratory"
    provider_ids = data.namespace == PROVIDER_GAME_IDS
    manifest = {
        "dataset_schema_version": PROVIDER_DATASET_VERSION if provider_ids else DATASET_VERSION,
        "input_schema_version": PROVIDER_INPUT_VERSION if provider_ids else INPUT_VERSION,
        "feature_version": FEATURE_VERSION,
        "elo_model_version": elo.MODEL_VERSION,
        "forecast_lead_minutes": int(FORECAST_LEAD.total_seconds() / 60),
        "reconstruction_result_minimum_age_hours": int(elo.REPLAY_RESULT_BUFFER.total_seconds() / 3600),
        "rolling_windows": WINDOWS,
        "elo_logit_clip": LOGIT_CLIP,
        "sample_kind": sample_kind,
        "coverage_status": "synthetic" if data.synthetic else coverage_status,
        "coverage": coverage,
        "sources": data.sources,
        "issues": data.issues,
        "skipped_targets": skipped,
        "missing_feature_counts": dict(Counter(key for row in features for key in row["missing"])),
        "artifacts_sha256": artifact_digests,
    }
    if provider_ids:
        manifest["game_id_namespace"] = data.namespace
    manifest["dataset_id"] = sha256(_json(manifest).encode("utf-8")).hexdigest()

    # Build the entire immutable bundle on the same filesystem then publish it
    # with one rename. An existing populated bundle is never overwritten.
    with TemporaryDirectory(dir=output.parent, prefix=".nba-history-") as temporary:
        bundle = Path(temporary) / "dataset"
        bundle.mkdir()
        for name, content in artifacts.items():
            (bundle / name).write_bytes(content)
        (bundle / "manifest.json").write_text(_json(manifest) + "\n", encoding="utf-8")
        bundle.rename(output)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="validate and build immutable local artifacts")
    build.add_argument("--input", type=Path, required=True, action="append")
    build.add_argument("--output", type=Path, required=True)
    build.add_argument("--season", action="append")
    build.add_argument("--require-complete", action="store_true")
    normalize = commands.add_parser("normalize-nba", help="convert a saved NBA schedule to normalized results")
    normalize.add_argument("--input", type=Path, required=True)
    normalize.add_argument("--output", type=Path, required=True)
    bdl = commands.add_parser("normalize-balldontlie", help="convert saved BALLDONTLIE Games pages")
    bdl.add_argument("--capture", type=Path, required=True)
    bdl.add_argument("--output", type=Path, required=True)
    bdl.add_argument("--date-reconciliation", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            manifest = build_dataset(args.input, args.output, args.season, require_complete=args.require_complete)
            print(f"{manifest['dataset_id']} ({manifest['coverage_status']})")
        else:
            content = (normalize_nba(args.input) if args.command == "normalize-nba"
                       else normalize_balldontlie(args.capture, args.date_reconciliation))
            with args.output.open("x", encoding="utf-8") as stream:
                stream.write(_json(content) + "\n")
    except (OSError, DataError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
