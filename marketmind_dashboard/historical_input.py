"""Validation and source tracking for frozen NBA regular-season inputs."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from . import nba
from .models import DataError, NBA_FINAL, Source


INPUT_VERSION = "nba-history-input-v1"
PROVIDER_INPUT_VERSION = "nba-history-input-v2"
NBA_GAME_IDS = "nba"
PROVIDER_GAME_IDS = "balldontlie"
NBA_TIMEZONE = ZoneInfo("America/New_York")
# Canonical NBA franchises in ascending NBA team ID order (1610612737–66).
TEAM_CODES = dict(enumerate((
    "ATL", "BOS", "CLE", "NOP", "CHI", "DAL", "DEN", "GSW", "HOU", "LAC",
    "LAL", "MIA", "MIL", "MIN", "BKN", "NYK", "ORL", "IND", "PHI", "PHX",
    "POR", "SAC", "SAS", "OKC", "TOR", "UTA", "MEM", "WAS", "DET", "CHA",
), 1610612737))
TEAM_IDS = {code: team_id for team_id, code in TEAM_CODES.items()}


@dataclass(frozen=True)
class Match:
    game_id: str
    schedule_date: date
    tipoff_utc: datetime
    home_team_id: int
    away_team_id: int
    is_neutral: bool | None

    @property
    def season(self) -> str:
        start = self.schedule_date.year - int(self.schedule_date.month < 7)
        return f"{start}-{(start + 1) % 100:02d}"


@dataclass(frozen=True)
class Final:
    match: Match
    home_score: int
    away_score: int
    source_ids: tuple[str, ...]
    observed_at: datetime
    result_available_at: datetime | None
    result_evidence_url: str | None


@dataclass(frozen=True)
class ScheduleEvidence:
    season: str
    observed_at: datetime
    complete_through: date
    matches: dict[str, Match]
    source_id: str


@dataclass
class HistoricalInput:
    finals: list[Final]
    schedules: list[ScheduleEvidence]
    sources: dict[str, dict]
    issues: list[dict]
    duplicate_counts: Counter[str]
    synthetic: bool = False
    namespace: str = NBA_GAME_IDS


def season_name(value: object) -> str:
    if (not isinstance(value, str) or not re.fullmatch(r"20[2-9][0-9]-[0-9]{2}", value)
            or int(value[-2:]) != (int(value[:4]) + 1) % 100):
        raise DataError("season must be 2020-21 or later, in YYYY-YY form")
    return value


def _timestamp(value: object, field: str) -> datetime:
    parsed = nba._utc(value, field)
    if parsed.utcoffset() != timedelta(0):
        raise DataError(f"{field} must use UTC")
    return parsed.astimezone(timezone.utc)


def _iso_date(value: object) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise DataError("NBA dates must use YYYY-MM-DD")
    return nba._date_from_iso(value)


def _team_id(value: object) -> int:
    if type(value) is not int or value not in TEAM_CODES:
        raise DataError("team IDs must be canonical NBA integers")
    return value


def _match(record: dict, namespace: str = NBA_GAME_IDS) -> Match:
    ident = record.get("game_id")
    if namespace == PROVIDER_GAME_IDS:
        if not isinstance(ident, str) or not re.fullmatch(r"balldontlie:[1-9][0-9]*", ident):
            raise DataError("game_id must be a namespaced BALLDONTLIE ID")
    elif not isinstance(ident, str) or not re.fullmatch(r"002[0-9]{7}", ident):
        raise DataError("game_id must be a 10-digit NBA regular-season ID")
    day = _iso_date(record.get("schedule_date"))
    tipoff = _timestamp(record.get("tipoff_utc"), "tipoff_utc")
    home, away = _team_id(record.get("home_team_id")), _team_id(record.get("away_team_id"))
    if home == away:
        raise DataError("home and away teams must differ")
    if tipoff.astimezone(NBA_TIMEZONE).date() != day:
        raise DataError("schedule_date must match the tipoff's NBA Eastern date")
    neutral = record.get("is_neutral")
    if neutral is not None and type(neutral) is not bool:
        raise DataError("is_neutral must be boolean or null")
    match = Match(ident, day, tipoff, home, away, neutral)
    season_name(match.season)
    if namespace == NBA_GAME_IDS and ident[3:5] != match.season[2:4]:
        raise DataError("game_id season contradicts schedule_date")
    return match


def _final(record: dict, source: Source, source_id: str, namespace: str = NBA_GAME_IDS) -> Final:
    match = _match(record, namespace)
    home, away = record.get("home_score"), record.get("away_score")
    if any(type(score) is not int or score <= 0 for score in (home, away)) or home == away:
        raise DataError("final scores must be distinct positive integers")
    if source.observed_at <= match.tipoff_utc:
        raise DataError("final source observation must follow tipoff")
    available, evidence_url = record.get("result_available_at"), record.get("result_evidence_url")
    if (available is None) != (evidence_url is None):
        raise DataError("result_available_at and result_evidence_url must be supplied together")
    if available is not None:
        available = _timestamp(available, "result_available_at")
        Source(evidence_url, available)
        if not match.tipoff_utc < available <= source.observed_at:
            raise DataError("result availability must follow tipoff and precede or match its observation")
    return Final(match, home, away, (source_id,), source.observed_at, available, evidence_url)


def _simultaneous_games(matches: Iterable[Match]) -> dict[tuple[int, datetime], list[str]]:
    slots = defaultdict(list)
    for match in matches:
        for team_id in (match.home_team_id, match.away_team_id):
            slots[team_id, match.tipoff_utc].append(match.game_id)
    return {key: sorted(game_ids) for key, game_ids in slots.items() if len(game_ids) > 1}


def _schedule(record: object, source: Source, source_id: str, namespace: str) -> ScheduleEvidence:
    record = nba._mapping(record, "schedule")
    season = season_name(record.get("season"))
    through = _iso_date(record.get("complete_through"))
    if through > source.observed_at.astimezone(NBA_TIMEZONE).date():
        raise DataError("schedule complete_through cannot follow its observation date")
    matches = {}
    for row in nba._sequence(record.get("games"), "schedule games"):
        match = _match(nba._mapping(row, "scheduled game"), namespace)
        if match.season != season or match.game_id in matches:
            raise DataError("schedule games must be unique and belong to its declared season")
        matches[match.game_id] = match
    if not matches:
        raise DataError("schedule games cannot be empty")
    conflicts = _simultaneous_games(matches.values())
    if conflicts:
        ids = sorted({game_id for game_ids in conflicts.values() for game_id in game_ids})
        raise DataError("schedule has simultaneous same-team game IDs: " + ", ".join(ids))
    return ScheduleEvidence(season, source.observed_at, through, matches, source_id)


def _merge_finals(candidates: list[Final]) -> Final | None:
    first = candidates[0]
    venue = {item.match.is_neutral for item in candidates if item.match.is_neutral is not None}
    identities = {
        (replace(item.match, is_neutral=None), item.home_score, item.away_score)
        for item in candidates
    }
    if len(identities) > 1 or len(venue) > 1:
        return None
    # Multiple precise timestamps can denote different publications. Keep the
    # latest supplied evidence as the conservative eligibility bound.
    exact = [item for item in candidates if item.result_available_at is not None]
    evidence = max(exact, key=lambda item: (item.result_available_at, item.result_evidence_url)) if exact else first
    return replace(
        first,
        match=replace(first.match, is_neutral=next(iter(venue), None)),
        source_ids=tuple(sorted({sid for item in candidates for sid in item.source_ids})),
        observed_at=min(item.observed_at for item in candidates),
        result_available_at=evidence.result_available_at,
        result_evidence_url=evidence.result_evidence_url,
    )


def _unique_object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise DataError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _nonfinite(token: str) -> None:
    raise DataError(f"nonfinite JSON number: {token}")


def _source_artifacts(value: object) -> list[dict]:
    artifacts = []
    for item in nba._sequence(value, "source artifacts"):
        record = nba._mapping(item, "source artifact")
        stamp = _timestamp(record.get("observed_at"), "source artifact observed_at")
        source = Source(record.get("url"), stamp)
        kind = record.get("kind")
        digest = record.get("sha256")
        if not isinstance(kind, str) or not kind.strip():
            raise DataError("source artifact kind must be nonempty")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise DataError("source artifact sha256 must use 64 lowercase hexadecimal digits")
        artifacts.append({"kind": kind, "url": source.url, "observed_at": stamp.isoformat(), "sha256": digest})
    return artifacts


def _reconciliation(value: object) -> dict:
    record = nba._mapping(value, "source reconciliation")
    duplicates = record.get("cross_stream_duplicates")
    if type(duplicates) is not int or duplicates < 0:
        raise DataError("cross_stream_duplicates must be a nonnegative integer")
    excluded = []
    for item in nba._sequence(record.get("exclusions"), "source exclusions"):
        entry = nba._mapping(item, "source exclusion")
        game_id = entry.get("game_id")
        if not isinstance(game_id, str) or not re.fullmatch(r"balldontlie:[1-9][0-9]*", game_id):
            raise DataError("source exclusions require a namespaced BALLDONTLIE game ID")
        url = entry.get("evidence_url")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise DataError("source exclusion evidence_url must use HTTPS")
        if entry.get("reason") != "nba_cup_championship":
            raise DataError("unsupported source exclusion reason")
        excluded.append({"game_id": game_id, "reason": entry["reason"], "evidence_url": url})
    reconciliation = {"cross_stream_duplicates": duplicates, "exclusions": excluded}
    if "date_repairs" in record:
        repairs = []
        seen = set()
        for item in nba._sequence(record["date_repairs"], "source date repairs"):
            repair = nba._mapping(item, "source date repair")
            game_id = repair.get("game_id")
            if not isinstance(game_id, str) or not re.fullmatch(r"balldontlie:[1-9][0-9]*", game_id):
                raise DataError("source date repairs require a namespaced BALLDONTLIE game ID")
            if game_id in seen:
                raise DataError(f"duplicate source date repair for {game_id}")
            seen.add(game_id)
            provider_day = _iso_date(repair.get("provider_schedule_date"))
            corrected_day = _iso_date(repair.get("corrected_schedule_date"))
            tipoff = _timestamp(repair.get("tipoff_utc"), "date repair tipoff_utc")
            evidence = Source(repair.get("evidence_url"), tipoff)
            if corrected_day != tipoff.astimezone(NBA_TIMEZONE).date() or provider_day == corrected_day:
                raise DataError(f"{game_id}: source date repair must correct an Eastern date disagreement")
            repairs.append({
                "game_id": game_id,
                "provider_schedule_date": provider_day.isoformat(),
                "corrected_schedule_date": corrected_day.isoformat(),
                "tipoff_utc": tipoff.isoformat(),
                "evidence_url": evidence.url,
            })
        reconciliation["date_repairs"] = repairs
    return reconciliation


def load_inputs(paths: list[Path]) -> HistoricalInput:
    candidates = defaultdict(list)
    rejected_ids = set()
    result = HistoricalInput([], [], {}, [], Counter())
    for path in paths:
        try:
            raw = path.read_bytes()
            payload = nba._mapping(
                json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_nonfinite),
                "history input",
            )
            version = payload.get("schema_version")
            namespace = payload.get("game_id_namespace", NBA_GAME_IDS)
            if (version, namespace) not in (
                (INPUT_VERSION, NBA_GAME_IDS), (PROVIDER_INPUT_VERSION, PROVIDER_GAME_IDS),
            ):
                raise DataError("unsupported historical schema_version and game_id_namespace combination")
            if result.sources and result.namespace != namespace:
                raise DataError("historical game ID namespaces cannot share a dataset")
            result.namespace = namespace
            metadata = nba._mapping(payload.get("source"), "source")
            source = Source(metadata.get("url"), _timestamp(metadata.get("observed_at"), "source.observed_at"))
            artifacts = _source_artifacts(metadata["artifacts"]) if "artifacts" in metadata else None
            reconciliation = _reconciliation(metadata["reconciliation"]) if "reconciliation" in metadata else None
            games = nba._sequence(payload.get("games"), "games")
            synthetic = payload.get("synthetic", False)
            if type(synthetic) is not bool:
                raise DataError("synthetic must be boolean")
            if result.sources and result.synthetic != synthetic:
                raise DataError("synthetic and historical inputs cannot share a dataset")
            result.synthetic = synthetic
        except (OSError, ValueError, TypeError) as exc:
            raise DataError(f"cannot read {path}: {exc}") from exc
        source_id = sha256(raw).hexdigest()
        if source_id in result.sources:
            continue
        result.sources[source_id] = {
            "url": source.url,
            "observed_at": source.observed_at.isoformat(),
            "rows": len(games),
        }
        if artifacts is not None:
            result.sources[source_id]["artifacts"] = artifacts
        if reconciliation is not None:
            result.sources[source_id]["reconciliation"] = reconciliation
        for row_index, entry in enumerate(games, 1):
            ident = entry.get("game_id") if isinstance(entry, dict) else None
            try:
                row = _final(nba._mapping(entry, "final"), source, source_id, namespace)
                candidates[row.match.game_id].append(row)
            except (DataError, TypeError) as exc:
                result.issues.append({"kind": "invalid_final", "source_id": source_id,
                                      "row": row_index, "game_id": ident, "reason": str(exc)})
                if isinstance(ident, str):
                    rejected_ids.add(ident)
        if payload.get("schedule") is not None:
            try:
                result.schedules.append(_schedule(payload["schedule"], source, source_id, namespace))
            except (DataError, TypeError) as exc:
                result.issues.append({"kind": "invalid_schedule", "source_id": source_id, "reason": str(exc)})

    for ident, rows in sorted(candidates.items()):
        final = _merge_finals(rows)
        if final is None or ident in rejected_ids:
            result.issues.append({"kind": "conflicting_final" if final is None else "ambiguous_final",
                                  "game_id": ident,
                                  "source_ids": sorted({sid for row in rows for sid in row.source_ids})})
        else:
            result.finals.append(final)
            result.duplicate_counts[final.match.season] += len(rows) - 1
    simultaneous = _simultaneous_games(item.match for item in result.finals)
    if simultaneous:
        invalid = set()
        for (team_id, tipoff), game_ids in sorted(simultaneous.items()):
            invalid.update(game_ids)
            result.issues.append({"kind": "simultaneous_team_games", "team_id": team_id,
                                  "tipoff_utc": tipoff.isoformat(), "game_ids": game_ids})
        result.finals = [item for item in result.finals if item.match.game_id not in invalid]
    result.finals.sort(key=lambda final: (final.match.tipoff_utc, final.match.game_id))
    result.issues.sort(key=lambda issue: json.dumps(issue, sort_keys=True))
    result.schedules.sort(key=lambda snapshot: (snapshot.observed_at, snapshot.source_id))
    return result


def normalize_nba(path: Path) -> dict:
    """Normalize the existing saved NBA schedule with its original capture time."""
    schedule = nba.load_saved_schedule(path)
    def team_id(team: nba.Team) -> int | None:
        mapped = TEAM_IDS.get(team.code)
        if team.team_id is not None and team.team_id != mapped:
            raise DataError(f"saved NBA team ID contradicts tricode {team.code}")
        return mapped

    games = [
        {
            "game_id": game.game_id,
            "schedule_date": game.schedule_date.isoformat(),
            "tipoff_utc": game.tipoff.astimezone(timezone.utc).isoformat(),
            "home_team_id": team_id(game.home),
            "away_team_id": team_id(game.away),
            "home_score": game.home_score,
            "away_score": game.away_score,
            "is_neutral": game.is_neutral,
        }
        for game in schedule.games
        if game.status == NBA_FINAL and game.game_id.startswith("002")
    ]
    return {
        "schema_version": INPUT_VERSION,
        "source": {"url": schedule.source.url, "observed_at": schedule.source.observed_at.isoformat()},
        "games": games,
    }
