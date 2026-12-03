"""Audit downloaded Bill Mill schedule and team logs. No network calls or raw export."""
import argparse
from collections import Counter, defaultdict
from datetime import timedelta
import hashlib
from pathlib import Path
from zoneinfo import ZoneInfo

from pyarrow.parquet import ParquetFile

EASTERN = ZoneInfo("America/New_York")


def read_rows(path):
    print(f"  {path.name}: {hashlib.sha256(path.read_bytes()).hexdigest()}")
    return [
        row
        for row in ParquetFile(path).read().to_pylist()
        if row["game_id"].startswith("002")
    ]


def audit(directory, season):
    schedule = read_rows(directory / f"schedule-{season}.parquet")
    logs = read_rows(directory / f"team_game_logs-{season}.parquet")
    schedule_counts = Counter(row["game_id"] for row in schedule)
    by_game = defaultdict(list)
    for row in logs:
        by_game[row["game_id"]].append(row)
    failures = Counter()
    team_counts = Counter()
    neutral_flags = Counter()
    usable = []
    for game in schedule:
        game_id = game["game_id"]
        teams = (game["home_team_id"], game["away_team_id"])
        date = game["game_date"]
        tipoff = game["start_time"]
        scores = by_game.get(game_id, [])
        if (
            not all((*teams, date, tipoff))
            or teams[0] == teams[1]
            or tipoff.utcoffset() != timedelta()
            or tipoff.astimezone(EASTERN).date() != date
            or game["status"] != "final"
            or not game["arena_name"]
            or not isinstance(game["neutral_site"], bool)
            or schedule_counts[game_id] != 1
        ):
            failures["schedule integrity"] += 1
        elif len(scores) != 2 or {row["team_id"] for row in scores} != set(teams):
            failures["team-log identity"] += 1
        elif any(row["game_date"] != date for row in scores):
            failures["date conflict"] += 1
        elif (
            any(type(row["pts"]) is not int or row["pts"] <= 0 for row in scores)
            or scores[0]["pts"] == scores[1]["pts"]
        ):
            failures["invalid score"] += 1
        else:
            usable.append(game)
            team_counts.update(teams)
            neutral_flags.update([game["neutral_site"]])
    logs_only = by_game.keys() - schedule_counts.keys()
    if logs_only:
        failures["unmatched team-log games"] = len(logs_only)
    if len(usable) != 1230 or len(team_counts) != 30 or set(team_counts.values()) != {82}:
        failures["incomplete regular season"] += 1
    dates = [row["game_date"] for row in usable]
    print(
        f"{season}: {len(usable)} usable of {len(schedule)} schedule rows, "
        f"{len(by_game)} unique team-log games, {len(team_counts)} teams, "
        f"{dict(Counter(team_counts.values()))} games per team, "
        f"{min(dates, default=None)} through {max(dates, default=None)}, "
        f"{neutral_flags[True]} neutrals per archive flag, "
        f"failures={dict(failures)}"
    )
    return not failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    results = [audit(args.directory, season) for season in range(2022, 2027)]
    raise SystemExit(0 if all(results) else 1)
