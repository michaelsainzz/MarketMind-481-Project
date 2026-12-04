"""Command line for the NBA-003 observation log, evaluation and paper ledger.

    python -m marketmind_dashboard.cli snapshot            # log today's live slate
    python -m marketmind_dashboard.cli snapshot --replay   # log the saved Dec 1 replay
    python -m marketmind_dashboard.cli evaluate            # score logged games vs NBA finals
    python -m marketmind_dashboard.cli paper --edge 0.05   # simulated paper trades

All network reads are public, read-only GETs. ``--schedule-file`` takes a saved
JSON object ``{"source_url": ..., "observed_at": ..., "payload": <schedule>}``
for offline evaluation.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import os
from pathlib import Path
import sys
from typing import Sequence

from . import evaluation, experimental, live, paper, replay
from .models import DataError
from .nba import fetch_schedule, load_saved_schedule


DEFAULT_LOG = Path("data/observations.csv")


def _ask(value: Decimal | None) -> str:
    return "unavailable" if value is None else f"{value.normalize():f}c"


def _snapshot(args: argparse.Namespace) -> int:
    started_at = datetime.now(timezone.utc)
    frozen, frozen_reason = experimental.configured_model()
    pilots: dict[str, experimental.ExperimentalForecast] = {}
    if args.replay:
        matchup, schedule = replay.load_replay_with_history(
            replay.DEFAULT_SNAPSHOT, history_path=replay.DEFAULT_HISTORY)
        matchups, mode, notes = [matchup], "replay", {}
        if matchup.forecast_issue:
            notes[matchup.game.game_id] = f"forecast unavailable: {matchup.forecast_issue}"
        if frozen is not None:
            result, issue = experimental.for_game(
                frozen, matchup.game, schedule, matchup.forecast,
                backtest=True)
            if result is not None:
                pilots[matchup.game.game_id] = result
            elif issue:
                game_id = matchup.game.game_id
                notes[game_id] = "; ".join(filter(None, (notes.get(game_id), f"experimental: {issue}")))
    else:
        slate = live.load_live_slate(schedule_loader=fetch_schedule, experimental_model=frozen)
        matchups, mode, notes = list(slate.matchups), "live", dict(slate.errors)
        pilots = dict(slate.experimental)
        for game_id, issue in slate.experimental_issues.items():
            notes[game_id] = "; ".join(filter(None, (notes.get(game_id), f"experimental {issue}")))
    # Recorded after every read, so logged_at bounds all observation times.
    logged_at = datetime.now(timezone.utc)
    rows = [evaluation.observation_from_matchup(m, logged_at=logged_at, mode=mode,
                                                collection_started_at=started_at,
                                                experimental=pilots.get(m.game.game_id))
            for m in matchups]
    evaluation.append_observations(args.log, rows)
    print(f"Logged {len(rows)} {mode} observation(s) to {args.log} at {logged_at.isoformat()}")
    if frozen is None:
        print(f"Experimental forecast not logged: {frozen_reason}")
    for row in rows:
        asks = f"{row.away_code} {_ask(row.away_ask_cents)} / {row.home_code} {_ask(row.home_ask_cents)}"
        print(f"  {row.game_id} {row.away_code}@{row.home_code}: {row.match_state} ({asks})")
        if row.has_forecast:
            label = "Elo backtest" if mode == "replay" else "Elo"
            print(f"    {label}: {row.away_code} {row.away_win_probability:.1%} / "
                  f"{row.home_code} {row.home_win_probability:.1%} ({row.model_version})")
        if row.has_experimental:
            print(f"    Experimental: {row.away_code} {row.experimental_away_win_probability:.1%} / "
                  f"{row.home_code} {row.experimental_home_win_probability:.1%} "
                  f"({row.experimental_model_version}, freeze {row.experimental_freeze_id[:16]})")
        if row.game_id in notes:
            print(f"    note: {notes[row.game_id]}")
    return 0


def _same_file(first: Path, second: Path) -> bool:
    """True when two paths name one file, including relative and symlink aliases."""
    try:
        if first.exists() and second.exists():
            return os.path.samefile(first, second)
    except OSError:
        pass
    return first.resolve() == second.resolve()


def _check_out(args: argparse.Namespace) -> None:
    if args.out is not None and _same_file(args.out, args.log):
        raise DataError(f"--out {args.out} is the observation log {args.log}; "
                        "choose a separate CSV so the log is not overwritten")


def _resolved(args: argparse.Namespace):
    _check_out(args)
    observations = evaluation.read_observations(args.log)
    schedule = load_saved_schedule(args.schedule_file) if args.schedule_file else fetch_schedule()
    print(f"NBA results: {schedule.source.url} observed {schedule.source.observed_at.isoformat()}")
    return observations, evaluation.outcomes_from_games(schedule.games)


def _evaluate(args: argparse.Namespace) -> int:
    observations, outcomes = _resolved(args)
    summary, results = evaluation.evaluate(observations, outcomes, include_replay=args.include_replay)
    print("\n".join(summary.lines()))
    comparison = evaluation.compare_models(observations, outcomes, include_replay=args.include_replay)
    print("\n".join(comparison.lines()))
    if args.out:
        evaluation.write_results(args.out, results)
        print(f"Per-game results written to {args.out}")
    return 0


def _paper(args: argparse.Namespace) -> int:
    try:
        edge = Decimal(args.edge)
    except InvalidOperation:
        raise DataError("--edge must be a number such as 0.05") from None
    observations, outcomes = _resolved(args)
    summary, trades = paper.simulate(observations, outcomes, edge=edge, include_replay=args.include_replay)
    print("\n".join(summary.lines()))
    if args.out:
        paper.write_ledger(args.out, trades)
        print(f"Paper ledger written to {args.out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="marketmind", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    snap = commands.add_parser("snapshot", help="log the current slate's pregame observations")
    snap.add_argument("--replay", action="store_true", help="log the saved Dec 1 replay instead")
    snap.set_defaults(handler=_snapshot)

    for name, handler, help_text in (
        ("evaluate", _evaluate, "score logged observations against NBA finals"),
        ("paper", _paper, "simulate paper trades on logged observations"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--schedule-file", type=Path, help="saved schedule JSON for offline use")
        command.add_argument("--include-replay", action="store_true",
                             help="include replay rows (not prospective evidence)")
        command.add_argument("--out", type=Path, help="write a per-game CSV here")
        command.set_defaults(handler=handler)
    commands.choices["paper"].add_argument("--edge", default=str(paper.DEFAULT_EDGE),
                                           help="minimum model probability minus ask/100")

    for command in commands.choices.values():
        command.add_argument("--log", type=Path, default=DEFAULT_LOG, help="observation CSV path")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (DataError, replay.ReplayError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
