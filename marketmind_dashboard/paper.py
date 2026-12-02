"""Simulated paper-trading ledger over logged pregame observations (NBA-003).

SIMULATION ONLY. This module places no orders and has no account access. A
hypothetical trade buys one YES contract at the observed ask when the model's
probability for that team exceeds ask/100 by at least ``edge``. At most one
trade per game (the larger edge). Trades settle at 100 cents if that team won
the final NBA game and 0 otherwise. Fees, slippage and available ask size are
NOT modeled, so results overstate what a real account would receive.
"""

from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .evaluation import Observation, Outcome, _cell, select_pregame


DEFAULT_EDGE = Decimal("0.05")
HUNDRED = Decimal(100)
LABEL = "Simulated paper trades: no orders placed; fees, slippage and ask size not modeled."


@dataclass(frozen=True)
class PaperTrade:
    game_id: str
    team_code: str
    ticker: str | None
    observed_at: datetime
    model_version: str | None
    model_probability: Decimal
    ask_cents: Decimal
    edge: Decimal
    contracts: int
    winner_code: str | None
    payout_cents: Decimal | None
    pnl_cents: Decimal | None

    @property
    def settled(self) -> bool:
        return self.winner_code is not None


@dataclass(frozen=True)
class PaperSummary:
    edge_threshold: Decimal
    games_considered: int
    trades: int
    settled: int
    open: int
    wins: int
    cost_cents: Decimal
    payout_cents: Decimal
    pnl_cents: Decimal

    def lines(self) -> list[str]:
        roc = f"{self.pnl_cents / self.cost_cents:.1%}" if self.cost_cents else "n/a"
        return [
            LABEL,
            f"Edge threshold: {self.edge_threshold}; games with a forecast and pregame asks: "
            f"{self.games_considered}",
            f"Trades: {self.trades} (settled {self.settled}, open {self.open}); "
            f"settled wins: {self.wins}",
            f"Settled cost {self.cost_cents:f}c, payout {self.payout_cents:f}c, gross P&L "
            f"{self.pnl_cents:f}c, return on cost {roc}",
            "A short sample cannot establish profitability.",
        ]


def _candidate(row: Observation, edge: Decimal) -> tuple[str, str | None, Decimal, Decimal, Decimal] | None:
    sides = (
        (row.home_code, row.home_ticker, row.home_win_probability, row.home_ask_cents),
        (row.away_code, row.away_ticker, row.away_win_probability, row.away_ask_cents),
    )
    best = None
    for code, ticker, probability, ask in sides:
        gap = probability - ask / HUNDRED
        if gap >= edge and (best is None or gap > best[4]):
            best = (code, ticker, probability, ask, gap)
    return best


def simulate(
    observations: Sequence[Observation],
    outcomes: Mapping[str, Outcome],
    *,
    edge: Decimal = DEFAULT_EDGE,
    include_replay: bool = False,
) -> tuple[PaperSummary, list[PaperTrade]]:
    if edge < 0:
        raise ValueError("edge must be nonnegative")
    chosen, _ = select_pregame(observations, include_replay=include_replay)
    trades: list[PaperTrade] = []
    considered = 0
    for game_id in sorted(chosen, key=lambda g: (chosen[g].tipoff, g)):
        row = chosen[game_id]
        if not row.has_forecast:
            continue
        considered += 1
        pick = _candidate(row, edge)
        if pick is None:
            continue
        code, ticker, probability, ask, gap = pick
        outcome = outcomes.get(game_id)
        if outcome and {outcome.away_code, outcome.home_code} != {row.away_code, row.home_code}:
            outcome = None
        winner = outcome.winner_code if outcome else None
        payout = None if winner is None else (HUNDRED if winner == code else Decimal(0))
        trades.append(PaperTrade(
            game_id, code, ticker, row.market_observed_at, row.model_version,
            probability, ask, gap, 1, winner, payout,
            None if payout is None else payout - ask,
        ))

    settled = [t for t in trades if t.settled]
    cost = sum((t.ask_cents for t in settled), Decimal(0))
    payout = sum((t.payout_cents for t in settled), Decimal(0))
    summary = PaperSummary(
        edge_threshold=edge,
        games_considered=considered,
        trades=len(trades),
        settled=len(settled),
        open=len(trades) - len(settled),
        wins=sum(1 for t in settled if t.payout_cents == HUNDRED),
        cost_cents=cost,
        payout_cents=payout,
        pnl_cents=payout - cost,
    )
    return summary, trades


def write_ledger(path: Path, trades: Iterable[PaperTrade]) -> None:
    columns = tuple(f.name for f in fields(PaperTrade))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for trade in trades:
            data = asdict(trade)
            writer.writerow([_cell(data[name]) for name in columns])
