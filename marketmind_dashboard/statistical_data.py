"""Read one season of a pinned MM-901 study bundle without decoding other seasons."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
from math import isclose, isfinite, log
from pathlib import Path

from .elo import MODEL_VERSION, REPLAY_RESULT_BUFFER
from .evaluation import Outcome
from .historical import (
    FEATURE_VERSION, FORECAST_LEAD, LOGIT_CLIP, PROVIDER_DATASET_VERSION, TEAMS, WINDOWS,
)
from .historical_input import (
    PROVIDER_GAME_IDS, PROVIDER_INPUT_VERSION, TEAM_CODES, _match, _nonfinite,
    _timestamp, _unique_object, season_name,
)
from .models import DataError, Game, NBA_SCHEDULED


ELO_KEYS = ("elo_home_win_probability", "elo_away_win_probability", "elo_home_log_odds")
REST_KEYS = ("home_rest_days", "away_rest_days")
FLAG_KEYS = ("home_back_to_back", "away_back_to_back", "venue_is_neutral")
WIN_RATE_KEYS = tuple(f"win_rate_diff_{window}" for window in WINDOWS)
POINT_DIFF_KEYS = tuple(f"point_diff_diff_{window}" for window in WINDOWS)
FEATURE_KEYS = frozenset(ELO_KEYS + REST_KEYS + FLAG_KEYS + WIN_RATE_KEYS + POINT_DIFF_KEYS)


@dataclass(frozen=True)
class Example:
    game: Game
    outcome: Outcome
    season: str
    cutoff: datetime
    values: dict[str, float | bool | None]


def _object(raw: bytes, context: str) -> dict:
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_nonfinite)
    except (ValueError, RecursionError) as exc:
        raise DataError(f"invalid {context}: {exc}") from exc
    if not isinstance(value, dict):
        raise DataError(f"{context} must be a JSON object")
    return value


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise DataError(f"cannot read frozen {path.name}: {exc}") from exc


def _manifest(bundle: Path, expected_id: str) -> dict:
    manifest = _object(_read(bundle / "manifest.json"), "manifest")
    dataset_id = manifest.pop("dataset_id", None)
    try:
        canonical = json.dumps(manifest, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except ValueError as exc:
        raise DataError("manifest contains nonfinite values") from exc
    if dataset_id != expected_id or sha256(canonical).hexdigest() != dataset_id:
        raise DataError("frozen dataset ID does not match the expected manifest digest")
    expected = {
        "dataset_schema_version": PROVIDER_DATASET_VERSION,
        "input_schema_version": PROVIDER_INPUT_VERSION,
        "feature_version": FEATURE_VERSION,
        "elo_model_version": MODEL_VERSION,
        "game_id_namespace": PROVIDER_GAME_IDS,
        "forecast_lead_minutes": int(FORECAST_LEAD.total_seconds() / 60),
        "reconstruction_result_minimum_age_hours": int(REPLAY_RESULT_BUFFER.total_seconds() / 3600),
        "rolling_windows": list(WINDOWS),
        "elo_logit_clip": LOGIT_CLIP,
        "sample_kind": "historical_reconstruction",
        "coverage_status": "complete_seasons",
        "issues": [],
        "skipped_targets": [],
    }
    for key, value in expected.items():
        if manifest.get(key) != value:
            raise DataError(f"unsupported frozen manifest field: {key}")
    return manifest


def _season_rows(bundle: Path, filename: str, season: str, digests: object) -> dict[str, dict]:
    raw = _read(bundle / filename)
    if not isinstance(digests, dict) or sha256(raw).hexdigest() != digests.get(filename):
        raise DataError(f"frozen {filename} does not match the manifest digest")
    # MM-901 emits compact JSONL. Hash all bytes, then decode only the
    # requested season so a development run does not parse holdout labels.
    season_marker = f'"season":"{season}"'.encode("ascii")
    rows = {}
    for line in raw.splitlines():
        if season_marker not in line:
            continue
        row = _object(line, filename)
        if row.get("season") != season:
            raise DataError(f"invalid season in {filename}")
        game_id = row.get("game_id")
        if not isinstance(game_id, str) or game_id in rows:
            raise DataError(f"missing or duplicate game ID in {filename}")
        rows[game_id] = row
    return rows


def _feature_values(row: dict) -> dict[str, float | bool | None]:
    raw = row.get("features")
    if not isinstance(raw, dict) or set(raw) != FEATURE_KEYS:
        raise DataError("feature row does not match the MM-901 allowlist")
    missing = row.get("missing")
    if (not isinstance(missing, dict) or set(missing) != {key for key, value in raw.items() if value is None}
            or any(not isinstance(reason, str) or not reason.strip() for reason in missing.values())):
        raise DataError("feature missingness must match the audit reasons")
    values: dict[str, float | bool | None] = {}
    for key, value in raw.items():
        if value is None:
            values[key] = None
        elif key in FLAG_KEYS and type(value) is bool:
            values[key] = value
        elif key in REST_KEYS and type(value) is int and value >= 0:
            values[key] = _number(key, value)
        elif key not in FLAG_KEYS + REST_KEYS and type(value) in (int, float):
            values[key] = _number(key, value)
        else:
            raise DataError(f"invalid feature value for {key}")
    _check_feature_values(row, values)
    return values


def _number(key: str, value: int | float) -> float:
    try:
        number = float(value)
    except OverflowError as exc:
        raise DataError(f"feature {key} must be finite") from exc
    if not isfinite(number):
        raise DataError(f"feature {key} must be finite")
    return number


def _check_feature_values(row: dict, values: dict[str, float | bool | None]) -> None:
    home, away, logit = (values[key] for key in ELO_KEYS)
    if home is None or away is None or logit is None:
        if any(value is not None for value in (home, away, logit)):
            raise DataError("Elo features have inconsistent availability")
    else:
        if not (0 <= home <= 1 and 0 <= away <= 1 and isclose(home + away, 1, rel_tol=0, abs_tol=1e-8)):
            raise DataError("Elo probabilities must be complementary")
        clipped = min(1 - LOGIT_CLIP, max(LOGIT_CLIP, home))
        if not isclose(logit, log(clipped / (1 - clipped)), rel_tol=0, abs_tol=1e-12):
            raise DataError("Elo log-odds contradict the frozen probability")
    for rate_key, point_key in zip(WIN_RATE_KEYS, POINT_DIFF_KEYS):
        rate, points = values[rate_key], values[point_key]
        if (rate is None) != (points is None) or (rate is not None and not -1 <= rate <= 1):
            raise DataError("rolling features have invalid range or availability")
    for rest_key, flag_key in zip(REST_KEYS, FLAG_KEYS[:2]):
        rest, flag = values[rest_key], values[flag_key]
        expected_flag = None if rest is None else rest == 0
        if flag is not expected_flag:
            raise DataError("rest days contradict the back-to-back flag")
    if row.get("cutoff_basis") == "reconstructed_tipoff" and any(
            values[key] is not None for key in REST_KEYS + FLAG_KEYS):
        raise DataError("reconstructed rows cannot contain unobserved schedule features")


def _example(season: str, row: dict, label: dict, sources: object) -> Example:
    match = _match(row, PROVIDER_GAME_IDS)
    if match.season != season or match != _match(label, PROVIDER_GAME_IDS):
        raise DataError("label and feature matchup identities must agree")
    cutoff = _timestamp(row.get("forecast_cutoff_utc"), "forecast cutoff")
    if cutoff != match.tipoff_utc - FORECAST_LEAD:
        raise DataError("cutoff must be 60 minutes before tipoff")
    if row.get("sample_kind") != "historical_reconstruction":
        raise DataError("expected a historical reconstruction")
    basis, schedule_source = row.get("cutoff_basis"), row.get("schedule_source_id")
    if basis == "archived_schedule":
        if not isinstance(sources, dict) or not isinstance(schedule_source, str) or schedule_source not in sources:
            raise DataError("archived schedule proof is missing")
        schedule = sources[schedule_source]
        if not isinstance(schedule, dict) or _timestamp(schedule.get("observed_at"), "schedule observation") > cutoff:
            raise DataError("archived schedule was observed after cutoff")
    elif basis != "reconstructed_tipoff" or schedule_source is not None:
        raise DataError("invalid forecast cutoff provenance")
    source_ids = row.get("target_source_ids")
    if (not isinstance(sources, dict) or not isinstance(source_ids, list) or not source_ids
            or source_ids != label.get("source_ids")
            or any(not isinstance(key, str) or key not in sources for key in source_ids)):
        raise DataError("label and feature sources must agree with the frozen manifest")
    hs, as_ = label.get("home_score"), label.get("away_score")
    if any(type(score) is not int or score <= 0 for score in (hs, as_)) or hs == as_:
        raise DataError("expected positive, non-tied final scores")
    home_win = label.get("home_win")
    if type(home_win) is not int or home_win != int(hs > as_):
        raise DataError("home-win label contradicts final scores")
    values = _feature_values(row)
    home, away = TEAMS[match.home_team_id], TEAMS[match.away_team_id]
    game = Game(match.game_id, match.schedule_date, match.tipoff_utc,
                NBA_SCHEDULED, "Scheduled", home, away, is_neutral=values["venue_is_neutral"])
    outcome = Outcome(match.game_id, away.code, home.code, home.code if home_win else away.code, as_, hs)
    return Example(game, outcome, season, cutoff, values)


def _verify_coverage(examples: list[Example], season: str, manifest: dict) -> None:
    per_team = 72 if season == "2020-21" else 82
    total = len(TEAM_CODES) * per_team // 2
    coverage = manifest.get("coverage")
    declaration = coverage.get(season) if isinstance(coverage, dict) else None
    counts = Counter(team.code for item in examples for team in (item.game.home, item.game.away))
    team_rows = {
        code: {"nba_team_id": team_id, "expected_games": per_team, "usable_finals": per_team}
        for team_id, code in TEAM_CODES.items()
    }
    if (not isinstance(declaration, dict) or declaration.get("complete") is not True
            or declaration.get("teams") != team_rows
            or any(declaration.get(key) != total for key in ("expected_games", "usable_finals", "feature_rows"))
            or len(examples) != total or counts != {code: per_team for code in TEAM_CODES.values()}):
        raise DataError(f"{season} does not have matching complete regular-season coverage")


def load_season(bundle: Path, season: str, *, expected_dataset_id: str) -> list[Example]:
    """Load matched, validated feature and outcome rows for one frozen season."""
    season = season_name(season)
    manifest = _manifest(bundle, expected_dataset_id)
    digests = manifest.get("artifacts_sha256")
    features = _season_rows(bundle, "features.jsonl", season, digests)
    labels = _season_rows(bundle, "labels.jsonl", season, digests)
    if features.keys() != labels.keys():
        raise DataError(f"{season} features and labels must join one to one")
    examples = []
    for game_id, row in features.items():
        try:
            examples.append(_example(season, row, labels[game_id], manifest.get("sources")))
        except DataError as exc:
            raise DataError(f"{game_id}: {exc}") from exc
    _verify_coverage(examples, season, manifest)
    return sorted(examples, key=lambda item: (item.cutoff, item.game.game_id))
