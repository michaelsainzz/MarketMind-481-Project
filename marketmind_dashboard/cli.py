"""Command line for the NBA-003 observation log, evaluation and paper ledger.

    python -m marketmind_dashboard.cli snapshot            # log today's live slate
    python -m marketmind_dashboard.cli snapshot --replay   # log the saved Dec 1 replay
    python -m marketmind_dashboard.cli evaluate            # score logged games vs NBA finals
    python -m marketmind_dashboard.cli paper --edge 0.05   # simulated paper trades
    python -m marketmind_dashboard.cli snapshot --replay --context-dir data/private/game-context
    python -m marketmind_dashboard.cli context --game 0022600319 --mode replay --schedule-file F
    python -m marketmind_dashboard.cli insight --game 0022600319 --mode replay [--postgame] [--llm]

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

from . import evaluation, experimental, game_context, insights, live, paper, replay
from .local_llm import OllamaClient
from .models import DataError
from .nba import fetch_schedule, load_saved_schedule


DEFAULT_LOG = Path("data/observations.csv")


def _ask(value: Decimal | None) -> str:
    return "unavailable" if value is None else f"{value.normalize():f}c"


def _snapshot(args: argparse.Namespace) -> int:
    started_at = datetime.now(timezone.utc)
    frozen, frozen_reason = experimental.configured_model()
    pilots: dict[str, experimental.ExperimentalForecast] = {}
    pilot_issues: dict[str, str] = {}
    decision_time, decision_issue = None, None
    if args.replay:
        matchup, schedule, (decision_time, decision_issue) = replay.load_replay_bundle(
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
                pilot_issues[game_id] = issue
                notes[game_id] = "; ".join(filter(None, (notes.get(game_id), f"experimental: {issue}")))
    else:
        slate = live.load_live_slate(schedule_loader=fetch_schedule, experimental_model=frozen)
        matchups, mode, notes = list(slate.matchups), "live", dict(slate.errors)
        pilots = dict(slate.experimental)
        pilot_issues = dict(slate.experimental_issues)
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
    if args.context_dir is not None:
        _save_contexts(args.context_dir, matchups, mode=mode, recorded_at=logged_at, pilots=pilots,
                       pilot_issues=pilot_issues, frozen=frozen, decision_time=decision_time,
                       decision_issue=decision_issue)
    return 0


def _save_contexts(root: Path, matchups, *, mode, recorded_at, pilots, pilot_issues, frozen,
                   decision_time, decision_issue) -> None:
    """Save each eligible game's pregame evidence envelope (MM-AI-002)."""
    for matchup in matchups:
        game = matchup.game
        try:
            record = game_context.build_pregame(
                matchup, mode=mode, recorded_at=recorded_at, experimental=pilots.get(game.game_id),
                experimental_issue=pilot_issues.get(game.game_id), frozen=frozen,
                decision_time=decision_time, decision_issue=decision_issue)
            path = game_context.save_snapshot(
                root, record, now=datetime.now(timezone.utc) if mode == "live" else None)
        except game_context.ContextError as exc:
            print(f"  {game.game_id}: game context not saved ({exc})")
            continue
        print(f"Saved game context {record.sha256[:16]} for {game.game_id} to {path}")


def _selected_context(args: argparse.Namespace) -> game_context.ContextRecord:
    records, skipped = game_context.saved_snapshots(args.context_dir, args.game, args.mode)
    record = game_context.select_snapshot(records, game_id=args.game, mode=args.mode)
    if skipped:
        print(f"Skipped {skipped} unreadable or mismatched snapshot file(s)")
    if record is None:
        raise DataError(f"no valid saved game context for {args.game} ({args.mode}) in {args.context_dir}")
    return record


def _context(args: argparse.Namespace) -> int:
    record = _selected_context(args)
    envelope = record.envelope
    game = envelope["game"]
    print(f"Game context {record.sha256} ({envelope['provenance']}, recorded {envelope['recorded_at']})")
    print(f"  {game['game_id']} {game['away']['code']}@{game['home']['code']} tipoff {game['tipoff']}")
    for item in envelope["forecasts"]:
        print(f"  {item['label']}: {game['home']['code']} {item['home_win_probability']} "
              f"at cutoff {item['cutoff']} ({item['model_version']})")
    for quote in envelope["quotes"]:
        print(f"  {quote['team']} YES ask {quote['ask_cents']}c ({quote['label']})")
    for item in envelope["missing"]:
        print(f"  missing {item['field']}: {item['reason']}")
    if args.schedule_file is None and not args.resolve:
        return 0
    schedule = load_saved_schedule(args.schedule_file) if args.schedule_file else fetch_schedule()
    final, reason = game_context.resolve_final(record, schedule.games)
    if final is None:
        print(f"No final recap evidence: {reason}")
        return 0
    path = game_context.save_final(args.context_dir, final)
    result = final.envelope["final"]
    print(f"Final: {game['away']['code']} {result['away_score']} - {game['home']['code']} "
          f"{result['home_score']} (winner {result['winner']}); saved to {path}")
    return 0


def _insight(args: argparse.Namespace) -> int:
    """One explicit insight for the selected saved snapshot; the model runs only with --llm."""
    record = _selected_context(args)
    final = None
    if args.postgame:
        path = args.context_dir / args.game / args.mode / f"{record.sha256}.final.json"
        final = game_context.load_final(path) if path.exists() else None
    client = OllamaClient.from_env() if args.llm else None
    insight = insights.generate_insight(record, recap_type=insights.POSTGAME if args.postgame else insights.PREGAME,
                                        final=final, client=client)
    print(f"{insight.recap_type} insight for {args.game} ({args.mode}), evidence {insight.evidence_sha256[:16]}: "
          f"{insight.source}" + (f" ({insight.model}, {insight.latency_seconds:.1f} s)"
                                 if insight.latency_seconds is not None else f" ({insight.model})"))
    if insight.reason_text:
        print(f"  {insight.reason_text}")
    for number, statement in enumerate(insight.statements, 1):
        print(f"  {number}. {statement.text}")
    for notice in insight.notices:
        print(f"  Note: {notice.text}")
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
    snap.add_argument("--context-dir", type=Path,
                      help=f"also save each game's pregame evidence here (e.g. {game_context.DEFAULT_CONTEXT_DIR})")
    snap.set_defaults(handler=_snapshot)

    context = commands.add_parser("context", help="show a saved game context and resolve its final")
    context.add_argument("--game", required=True, help="official NBA game ID")
    context.add_argument("--mode", choices=evaluation.MODES, default="live")
    context.add_argument("--context-dir", type=Path, default=game_context.DEFAULT_CONTEXT_DIR)
    context.add_argument("--schedule-file", type=Path, help="saved schedule JSON holding the final")
    context.add_argument("--resolve", action="store_true", help="fetch the NBA schedule to resolve the final")
    context.set_defaults(handler=_context)

    insight = commands.add_parser("insight", help="explain a saved game context (pregame) or its saved final")
    insight.add_argument("--game", required=True, help="official NBA game ID")
    insight.add_argument("--mode", choices=evaluation.MODES, default="live")
    insight.add_argument("--context-dir", type=Path, default=game_context.DEFAULT_CONTEXT_DIR)
    insight.add_argument("--postgame", action="store_true", help="recap the saved final (see the context command)")
    insight.add_argument("--llm", action="store_true",
                         help="ask the local Ollama model (needs MARKETMIND_LLM_ENABLED=true); otherwise the "
                              "deterministic summary is shown")
    insight.set_defaults(handler=_insight)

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
