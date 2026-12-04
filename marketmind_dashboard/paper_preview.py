"""Preview one hypothetical paper position in an NBA winner contract (MM-908-B).

This module is pure and read-only. It never saves a position, reserves money,
changes a forecast, places an order or touches the paper ledger. All arithmetic
uses :class:`~decimal.Decimal`; rounding happens only in the display helpers.

For budget ``B`` dollars and a team's eligible YES ask ``A`` dollars (the ask in
cents divided by 100), version 1 buys whole contracts only:

* contracts ``N = floor(B / A)``, capped at the whole-contract quoted size when a
  positive size is known (a known size below one contract gives ``N = 0``);
* cost and amount at risk ``N * A``;
* payout if the team wins ``N`` dollars ($1 per winning contract), profit ``N - cost``;
* if the team loses, payout zero and profit/loss ``-cost``;
* unspent cash ``B - cost``.

The break-even win rate before fees is the ask in cents read as a percentage.
Every figure is before fees and slippage and assumes all ``N`` contracts fill at
the one observed ask, with no assumption about deeper prices.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
import re

from .models import Quote, Team


DEFAULT_BUDGET = "100.00"
MAX_BUDGET = Decimal("1000000.00")
# Plain dollars: digits, optionally a point and one or two digits. No exponents,
# separators, underscores or signs; the text is checked before any conversion.
_BUDGET_TEXT = re.compile(r"\d+(?:\.\d{1,2})?")
BEFORE_FEES = "Before fees"
_CENT = Decimal("0.01")
_HUNDRED = Decimal(100)


class BudgetError(ValueError):
    """The paper budget is not a valid USD amount."""


def parse_budget(text: object) -> Decimal:
    """A USD amount from $0.00 to $1,000,000.00 with at most two decimal places.

    An optional leading ``$`` and surrounding spaces are allowed. Anything else
    that is not plain digits with an optional one- or two-digit cents part is
    rejected before conversion, so ``1__0``, ``1.2E2`` or ``1,000`` never
    become a budget.
    """
    if not isinstance(text, str) or not text.strip():
        raise BudgetError("Enter a paper budget in dollars, such as 100.00.")
    raw = text.strip()
    if raw.startswith("$"):
        raw = raw[1:].strip()
    if raw.startswith("-"):
        raise BudgetError("The paper budget cannot be negative.")
    if raw.lower().lstrip("+") in {"nan", "snan", "inf", "infinity"}:
        raise BudgetError("Enter a finite dollar amount.")
    if re.fullmatch(r"\d+\.\d{3,}", raw):
        raise BudgetError("Use at most two decimal places (whole cents).")
    if not _BUDGET_TEXT.fullmatch(raw):
        raise BudgetError("Enter the budget as a plain dollar amount, such as 100.00.")
    amount = Decimal(raw)
    if amount > MAX_BUDGET:
        raise BudgetError("The paper budget preview is limited to $1,000,000.00.")
    return amount


@dataclass(frozen=True)
class Scenario:
    """One team's preview for the whole budget at that team's own YES ask."""

    team: Team
    ticker: str
    ask_cents: Decimal
    observed_at: datetime
    budget: Decimal
    contracts: int
    affordable: int
    size: Decimal | None

    @property
    def ask_dollars(self) -> Decimal:
        return self.ask_cents / _HUNDRED

    @property
    def cost(self) -> Decimal:
        """Amount at risk: whole contracts times the ask, at full precision."""
        return self.ask_dollars * self.contracts

    @property
    def payout_if_win(self) -> Decimal:
        return Decimal(self.contracts)

    @property
    def profit_if_win(self) -> Decimal:
        return self.payout_if_win - self.cost

    @property
    def loss_if_lose(self) -> Decimal:
        return -self.cost

    @property
    def unspent(self) -> Decimal:
        return self.budget - self.cost

    @property
    def break_even_percent(self) -> Decimal:
        """The win rate needed to break even before fees: the ask in cents, as a percentage."""
        return self.ask_cents

    @property
    def size_known(self) -> bool:
        return self.size is not None

    @property
    def size_limited(self) -> bool:
        """True when the quoted size, not the budget, set the contract count."""
        return self.contracts < self.affordable

    def note(self) -> str:
        """Plain-language limits on this illustration."""
        if self.size is not None and self.size < 1:
            return ("The quoted size is below one contract, so no whole contract is shown "
                    "and the budget stays unspent.")
        if self.affordable == 0:
            return "The budget cannot cover one contract at this ask, so it stays unspent."
        if self.size_limited:
            return (f"The quoted size of {self.size.normalize():f} contracts at this ask limits the "
                    f"illustration to {self.contracts} of the {self.affordable} contracts the "
                    "budget could cover.")
        if self.size is None:
            return (f"Quoted size is unknown: the illustration assumes all {self.contracts} "
                    "contracts fill at this one ask.")
        return f"The quoted size of {self.size.normalize():f} contracts at this ask covers the illustration."


def scenario(budget: Decimal, team: Team, quote: Quote) -> Scenario:
    """Preview ``budget`` committed to ``team``'s YES contract at its observed ask.

    ``quote`` must already be eligible (matched, active, fresh and pregame); the
    caller applies the MM-908-A gates. Raises :class:`ValueError` without an ask.
    """
    if quote.ask_cents is None:
        raise ValueError("an eligible quote must carry a YES ask")
    if budget < 0:
        raise ValueError("budget must be nonnegative")
    if budget > MAX_BUDGET:
        raise ValueError("budget exceeds the preview limit")
    # Exact floor: integer division of cents by cents, with precision to spare
    # (at most 1e8 budget cents over an ask of at least a ten-thousandth of a cent).
    with localcontext() as context:
        context.prec = 50
        affordable = int((budget * _HUNDRED) // quote.ask_cents)
        contracts = affordable
        if quote.ask_size is not None:
            contracts = min(contracts, int(quote.ask_size // 1))
    return Scenario(team, quote.ticker, quote.ask_cents, quote.observed_at, budget,
                    contracts, affordable, quote.ask_size)


# --- Display (rounding happens only here) ---------------------------------------

def format_money(value: Decimal, *, signed: bool = False) -> str:
    """Dollars to the cent with thousands separators; ``signed`` adds +/− for profit and loss."""
    rounded = value.quantize(_CENT, rounding=ROUND_HALF_UP)
    text = f"${abs(rounded):,.2f}"
    if rounded < 0:
        return f"−{text}"
    return f"+{text}" if signed and rounded > 0 else text


def format_percent(value: Decimal) -> str:
    """A percentage as recorded, e.g. 55 → ``55%`` and 54.97 → ``54.97%``."""
    return f"{value.normalize():f}%"
