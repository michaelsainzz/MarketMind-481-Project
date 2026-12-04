"""Normalize complete, local BALLDONTLIE Games captures for Phase 1."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from . import nba
from .historical_input import (
    NBA_TIMEZONE, PROVIDER_GAME_IDS, PROVIDER_INPUT_VERSION, TEAM_CODES, TEAM_IDS,
    _final, _iso_date, _nonfinite, _timestamp, _unique_object, season_name,
)
from .models import DataError, Source, _text


CAPTURE_VERSION = "balldontlie-games-capture-v2"
DATE_RECONCILIATION_VERSION = "balldontlie-date-reconciliation-v1"
GAMES_URL = "https://api.balldontlie.io/v1/games"
CUP_CHAMPIONSHIPS = {
    2023: (date(2023, 12, 9), frozenset(("IND", "LAL")), "https://www.nba.com/game/ind-vs-lal-0062300001"),
    2024: (date(2024, 12, 17), frozenset(("MIL", "OKC")), "https://www.nba.com/game/mil-vs-okc-0062400001"),
    2025: (date(2025, 12, 16), frozenset(("SAS", "NYK")), "https://www.nba.com/game/sas-vs-nyk-0062500001"),
}
CUP_RULES = "https://www.nba.com/news/nba-cup-101"


@dataclass(frozen=True)
class DateAssertion:
    provider_schedule_date: date
    tipoff_utc: datetime
    evidence_url: str

    @property
    def corrected_schedule_date(self) -> date:
        return self.tipoff_utc.astimezone(NBA_TIMEZONE).date()


def _load(path: Path, field: str) -> tuple[dict, str]:
    try:
        raw = path.read_bytes()
        payload = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_nonfinite)
        return nba._mapping(payload, field), sha256(raw).hexdigest()
    except (OSError, ValueError) as exc:
        raise DataError(f"cannot read {field} at {path}: {exc}") from exc


def _date_assertions(path: Path, season: int) -> tuple[dict[str, DateAssertion], dict]:
    payload, digest = _load(path, "BALLDONTLIE date reconciliation")
    if payload.get("schema_version") != DATE_RECONCILIATION_VERSION:
        raise DataError(f"date reconciliation schema_version must be {DATE_RECONCILIATION_VERSION}")
    if type(payload.get("season")) is not int or payload["season"] != season:
        raise DataError("date reconciliation season must match the capture")
    record = nba._mapping(payload.get("source"), "date reconciliation source")
    source = Source(record.get("url"), _timestamp(record.get("observed_at"), "date reconciliation observed_at"))
    assertions = {}
    for value in nba._sequence(payload.get("games"), "date reconciliation games"):
        row = nba._mapping(value, "date reconciliation game")
        game_id = row.get("game_id")
        if not isinstance(game_id, str) or not re.fullmatch(r"balldontlie:[1-9][0-9]*", game_id):
            raise DataError("date reconciliation requires a namespaced BALLDONTLIE game ID")
        if game_id in assertions:
            raise DataError(f"duplicate date reconciliation for {game_id}")
        provider_day = _iso_date(row.get("provider_schedule_date"))
        tipoff = _timestamp(row.get("tipoff_utc"), "date reconciliation tipoff_utc")
        evidence = Source(row.get("evidence_url"), source.observed_at)
        assertion = DateAssertion(provider_day, tipoff, evidence.url)
        if assertion.corrected_schedule_date == provider_day:
            raise DataError(f"{game_id}: date reconciliation requires a real Eastern date disagreement")
        assertions[game_id] = assertion
    if not assertions:
        raise DataError("date reconciliation games cannot be empty")
    return assertions, {
        "kind": "balldontlie_date_reconciliation",
        "url": source.url,
        "observed_at": source.observed_at.isoformat(),
        "sha256": digest,
    }


def _positive_int(value: object, field: str) -> int:
    if type(value) is not int or value < 1:
        raise DataError(f"{field} must be a positive integer")
    return value


def _request(url: str, season: int, stream: str) -> tuple[int | None, int]:
    target = urlsplit(url)
    if f"{target.scheme}://{target.netloc}{target.path}" != GAMES_URL or target.fragment:
        raise DataError("capture pages must record the official BALLDONTLIE Games HTTPS endpoint")
    try:
        params = parse_qs(target.query, keep_blank_values=True, strict_parsing=True)
    except ValueError as exc:
        raise DataError("BALLDONTLIE Games request has invalid query parameters") from exc
    if (set(params) - {"seasons[]", "season_type", "per_page", "cursor"}
            or params.get("seasons[]") != [str(season)] or params.get("season_type") != [stream]):
        raise DataError("capture requests must match the season and stream with only pagination parameters")

    def integer(key: str, default: int | None) -> int | None:
        if key not in params:
            return default
        values = params[key]
        if len(values) != 1 or not re.fullmatch(r"[0-9]{1,20}", values[0]):
            raise DataError(f"BALLDONTLIE Games request has invalid {key}")
        return int(values[0])

    cursor, per_page = integer("cursor", None), integer("per_page", 25)
    if not 1 <= per_page <= 100:
        raise DataError("BALLDONTLIE per_page must be between 1 and 100")
    return cursor, per_page


def _provider_team(value: object) -> str:
    team = nba._mapping(value, "BALLDONTLIE team")
    abbreviation = team.get("abbreviation")
    if not isinstance(abbreviation, str) or abbreviation not in TEAM_IDS:
        raise DataError("BALLDONTLIE team requires a canonical NBA tricode")
    return abbreviation


def _cup_evidence(row: dict, season: int, day: date, teams: frozenset[str]) -> str | None:
    known = CUP_CHAMPIONSHIPS.get(season)
    matches_known = known is not None and (day, teams) == known[:2]
    tagged = row.get("ist_stage") == "Championship"
    if tagged and known is not None and not matches_known:
        raise DataError("BALLDONTLIE Cup championship metadata contradicts NBA evidence")
    if matches_known or tagged:
        return known[2] if known is not None else CUP_RULES
    return None


def _game_row(
    row: dict, game_id: str, source: Source, season: int, date_assertion: DateAssertion | None,
) -> tuple[dict, bool]:
    if type(row.get("season")) is not int or row["season"] != season:
        raise DataError("BALLDONTLIE game season contradicts capture request")
    day = _iso_date(row.get("date"))
    if date_assertion is not None:
        tipoff = _timestamp(row.get("datetime"), "tipoff_utc")
        if (day, tipoff) != (date_assertion.provider_schedule_date, date_assertion.tipoff_utc):
            raise DataError("date reconciliation does not match the captured date and UTC tipoff")
        day = date_assertion.corrected_schedule_date
    if day.year - int(day.month < 7) != season:
        raise DataError("BALLDONTLIE game date is outside the captured season")
    home = _provider_team(row.get("home_team"))
    away = _provider_team(row.get("visitor_team"))
    evidence = _cup_evidence(row, season, day, frozenset((home, away)))
    if evidence is not None:
        return {"game_id": game_id, "reason": "nba_cup_championship", "evidence_url": evidence}, True

    if row.get("postseason") is not False:
        raise DataError("BALLDONTLIE regular-season game must be documented as not postseason")
    if row.get("postponed") is not False:
        raise DataError("BALLDONTLIE regular-season game must be documented as not postponed")
    state, status = row.get("status_state"), row.get("status")
    legacy_final = isinstance(status, str) and re.fullmatch(r"Final(?:[/ ](?:[0-9]*OT))?", status)
    if (state is None and not legacy_final) or (state is not None and state != "final"):
        raise DataError("BALLDONTLIE regular-season game must be final")
    normalized = {
        "game_id": game_id,
        "schedule_date": day.isoformat(),
        "tipoff_utc": row.get("datetime"),
        "home_team_id": TEAM_IDS[home],
        "away_team_id": TEAM_IDS[away],
        "home_score": row.get("home_team_score"),
        "away_score": row.get("visitor_team_score"),
        "is_neutral": None,
    }
    final = _final(normalized, source, "", PROVIDER_GAME_IDS)
    normalized["tipoff_utc"] = final.match.tipoff_utc.isoformat()
    return normalized, False


def _stream(
    capture_path: Path, season: int, stream: str, entries: object, assertions: dict[str, DateAssertion],
) -> tuple[dict[str, tuple[dict, bool]], list[dict]]:
    pages = nba._sequence(entries, "BALLDONTLIE capture pages")
    if not pages:
        raise DataError(f"BALLDONTLIE {stream} capture pages cannot be empty")
    games = {}
    artifacts = []
    seen_cursors = set()
    next_cursor = requested_per_page = None
    previous_observation: datetime | None = None
    for index, entry in enumerate(pages):
        page = nba._mapping(entry, "BALLDONTLIE page")
        source = Source(page.get("url"), _timestamp(page.get("observed_at"), "BALLDONTLIE page observed_at"))
        cursor, per_page = _request(source.url, season, stream)
        if (cursor != next_cursor or cursor in seen_cursors
                or (requested_per_page is not None and per_page != requested_per_page)):
            raise DataError("BALLDONTLIE pages do not form a complete, consistent cursor chain")
        if previous_observation is not None and source.observed_at < previous_observation:
            raise DataError("BALLDONTLIE page observations must follow cursor order")
        seen_cursors.add(cursor)
        requested_per_page = per_page
        previous_observation = source.observed_at
        path = capture_path.parent / _text(page.get("path"), "BALLDONTLIE page path")
        payload, digest = _load(path, "BALLDONTLIE Games response")
        artifacts.append({
            "kind": f"balldontlie_{stream}_page", "url": source.url,
            "observed_at": source.observed_at.isoformat(), "sha256": digest,
        })
        meta = nba._mapping(payload.get("meta"), "BALLDONTLIE response meta")
        rows = nba._sequence(payload.get("data"), "BALLDONTLIE response data")
        if type(meta.get("per_page")) is not int or meta["per_page"] != per_page or len(rows) > per_page:
            raise DataError("BALLDONTLIE response per_page contradicts the capture request")
        next_cursor = meta.get("next_cursor")
        if next_cursor is not None:
            _positive_int(next_cursor, "BALLDONTLIE next_cursor")
        if (next_cursor is None) != (index == len(pages) - 1):
            raise DataError("BALLDONTLIE capture must supply every page through the terminal cursor")

        for value in rows:
            row = nba._mapping(value, "BALLDONTLIE game")
            provider_id = _positive_int(row.get("id"), "BALLDONTLIE game ID")
            game_id = f"{PROVIDER_GAME_IDS}:{provider_id}"
            if game_id in games:
                raise DataError(f"duplicate BALLDONTLIE game ID {game_id} in {stream} capture")
            try:
                games[game_id] = _game_row(row, game_id, source, season, assertions.get(game_id))
            except DataError as exc:
                raise DataError(f"{game_id}: {exc}") from exc
    return games, artifacts


def normalize_balldontlie(capture_path: Path, date_reconciliation: Path | None = None) -> dict:
    """Convert authenticated captures supplied locally without making requests."""
    capture, _ = _load(capture_path, "BALLDONTLIE capture")
    if capture.get("schema_version") != CAPTURE_VERSION:
        raise DataError(f"capture schema_version must be {CAPTURE_VERSION}")
    season = _positive_int(capture.get("season"), "capture season")
    season_name(f"{season}-{(season + 1) % 100:02d}")
    synthetic = capture.get("synthetic")
    if type(synthetic) is not bool:
        raise DataError("BALLDONTLIE capture must declare synthetic as a boolean")
    streams = nba._mapping(capture.get("streams"), "BALLDONTLIE capture streams")
    required = ("regular", "ist") if season >= 2023 else ("regular",)
    if set(streams) != set(required):
        raise DataError(f"BALLDONTLIE capture requires exactly these streams: {', '.join(required)}")

    assertions, assertion_artifact = (
        _date_assertions(date_reconciliation, season) if date_reconciliation is not None else ({}, None)
    )
    entries = {}
    artifacts = []
    duplicates = 0
    for stream in required:
        stream_games, stream_artifacts = _stream(capture_path, season, stream, streams[stream], assertions)
        artifacts.extend(stream_artifacts)
        for game_id, entry in stream_games.items():
            if game_id in entries:
                if entry != entries[game_id]:
                    raise DataError(f"{game_id}: conflicting BALLDONTLIE regular and IST records")
                duplicates += 1
            entries[game_id] = entry

    games, exclusions = [], []
    for record, excluded in sorted(entries.values(), key=lambda item: item[0]["game_id"]):
        (exclusions if excluded else games).append(record)
    if len(exclusions) > 1:
        raise DataError("BALLDONTLIE capture has multiple distinct NBA Cup championship records")
    if not games:
        raise DataError("BALLDONTLIE capture has no qualifying NBA regular-season finals")

    expected_per_team = 72 if season == 2020 else 82
    team_counts = Counter(team for game in games for team in (game["home_team_id"], game["away_team_id"]))
    if not synthetic and any(team_counts[team] != expected_per_team for team in TEAM_CODES):
        expected_games = expected_per_team * len(TEAM_CODES) // 2
        deficient = sum(team_counts[team] != expected_per_team for team in TEAM_CODES)
        raise DataError(
            f"BALLDONTLIE season is incomplete or overfull: {len(games)}/{expected_games} finals, "
            f"{deficient} teams differ from {expected_per_team} games"
        )

    reconciliation = {"cross_stream_duplicates": duplicates, "exclusions": exclusions}
    observed_at = max(item["observed_at"] for item in artifacts)
    if assertion_artifact is not None:
        unused = assertions.keys() - {game["game_id"] for game in games}
        if unused:
            raise DataError("unused date reconciliations: " + ", ".join(sorted(unused)))
        artifacts.append(assertion_artifact)
        reconciliation["date_repairs"] = [
            {
                "game_id": game_id,
                "provider_schedule_date": assertion.provider_schedule_date.isoformat(),
                "corrected_schedule_date": assertion.corrected_schedule_date.isoformat(),
                "tipoff_utc": assertion.tipoff_utc.isoformat(),
                "evidence_url": assertion.evidence_url,
            }
            for game_id, assertion in sorted(assertions.items())
        ]
    return {
        "schema_version": PROVIDER_INPUT_VERSION,
        "game_id_namespace": PROVIDER_GAME_IDS,
        "synthetic": synthetic,
        "source": {
            "url": artifacts[0]["url"],
            "observed_at": observed_at,
            "artifacts": artifacts,
            "reconciliation": reconciliation,
        },
        "games": games,
    }
