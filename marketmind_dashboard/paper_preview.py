"""Preview one hypothetical paper position in an NBA winner contract (MM-908-B).

This module is pure and read-only. It never saves a position, reserves money,
changes a forecast, places an order or touches the paper ledger. Inputs and
outputs are :class:`~decimal.Decimal`. The arithmetic is exact for any accepted
budget and quote: values are scaled to integers at a shared decimal exponent,
computed with Python integers, and rebuilt digit for digit, so no Decimal
context precision can round or overflow them. Rounding happens only in the
display helpers.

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
from decimal import ROUND_HALF_UP, Decimal, localcontext
import re

from .models import Quote, Team


DEFAULT_BUDGET = "100.00"
# Plain dollars: digits with an optional one- or two-digit cents part, or cents
# alone such as ".50". No exponents, separators, underscores or signs; the text
# is checked before any conversion.
_BUDGET_TEXT = re.compile(r"\d+(?:\.\d{1,2})?|\.\d{1,2}")
BEFORE_FEES = "Before fees"
_CENT = Decimal("0.01")


class BudgetError(ValueError):
    """The paper budget is not a valid USD amount."""


def parse_budget(text: object) -> Decimal:
    """A nonnegative USD amount with at most two decimal places.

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
    if re.fullmatch(r"\d*\.\d{3,}", raw):
        raise BudgetError("Use at most two decimal places (whole cents).")
    if not _BUDGET_TEXT.fullmatch(raw):
        raise BudgetError("Enter the budget as a plain dollar amount, such as 100.00.")
    return Decimal(raw)


def _exponent(value: Decimal) -> int:
    return value.as_tuple().exponent


def _scaled(value: Decimal, exponent: int) -> int:
    """``value`` as an exact integer count of ``10**exponent`` units (``exponent`` <= value's)."""
    sign, digits, own = value.as_tuple()
    number = int("".join(map(str, digits)) or "0") * 10 ** (own - exponent)
    return -number if sign else number


def _unscaled(number: int, exponent: int) -> Decimal:
    """Rebuild ``number * 10**exponent`` exactly, without any context rounding."""
    return Decimal((1 if number < 0 else 0, tuple(int(d) for d in str(abs(number))), exponent))


def _plain(value: Decimal) -> str:
    """Exact fixed-point text without trailing zeros, e.g. 55.00 → ``55``, 54.970 → ``54.97``."""
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


@dataclass(frozen=True)
class Scenario:
    """One team's preview for the whole budget at that team's own YES ask (exact values)."""

    team: Team
    ticker: str
    ask_cents: Decimal
    observed_at: datetime
    budget: Decimal
    contracts: int
    affordable: int
    size: Decimal | None
    cost: Decimal
    """Amount at risk: whole contracts times the ask."""
    profit_if_win: Decimal
    unspent: Decimal

    @property
    def payout_if_win(self) -> Decimal:
        return Decimal(self.contracts)

    @property
    def loss_if_lose(self) -> Decimal:
        return self.cost.copy_negate()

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
            return (f"The quoted size of {_plain(self.size)} contracts at this ask limits the "
                    f"illustration to {self.contracts} of the {self.affordable} contracts the "
                    "budget could cover.")
        if self.size is None:
            return (f"Quoted size is unknown: the illustration assumes all {self.contracts} "
                    "contracts fill at this one ask.")
        return f"The quoted size of {_plain(self.size)} contracts at this ask covers the illustration."


def scenario(budget: Decimal, team: Team, quote: Quote) -> Scenario:
    """Preview ``budget`` committed to ``team``'s YES contract at its observed ask.

    ``quote`` must already be eligible (matched, active, fresh and pregame); the
    caller applies the MM-908-A gates. Raises :class:`ValueError` without an ask.
    Exact for any finite nonnegative budget and any accepted ask and size.
    """
    if quote.ask_cents is None:
        raise ValueError("an eligible quote must carry a YES ask")
    if not budget.is_finite() or budget < 0:
        raise ValueError("budget must be finite and nonnegative")
    ask_dollars_exponent = _exponent(quote.ask_cents) - 2  # cents → dollars, exactly
    unit = min(_exponent(budget), ask_dollars_exponent, 0)
    budget_units = _scaled(budget, unit)
    ask_units = _scaled(quote.ask_cents, unit + 2)  # the same digits, read as dollars
    affordable = budget_units // ask_units  # exact floor of budget / ask
    contracts = affordable
    if quote.ask_size is not None:
        contracts = min(contracts, int(quote.ask_size))  # int() truncates a positive size exactly
    cost_units = ask_units * contracts
    payout_units = contracts * 10 ** (-unit)
    return Scenario(
        team, quote.ticker, quote.ask_cents, quote.observed_at, budget, contracts, affordable,
        quote.ask_size,
        cost=_unscaled(cost_units, unit),
        profit_if_win=_unscaled(payout_units - cost_units, unit),
        unspent=_unscaled(budget_units - cost_units, unit),
    )


# --- Display (rounding happens only here) ---------------------------------------

OUT_OF_RANGE = ("this budget and ask are outside the range the preview can illustrate, "
                "so this card is withheld")


@dataclass(frozen=True)
class CardText:
    """Every formatted figure for one card, produced before anything is drawn."""

    ask: str
    break_even: str
    contracts: str
    at_risk: str
    payout_if_win: str
    profit_if_win: str
    payout_if_lose: str
    loss_if_lose: str
    unspent: str
    note: str


def card_text(budget: Decimal, team: Team, quote: Quote) -> CardText | None:
    """Compute and format one card, or ``None`` when the inputs exceed what can be shown.

    Accepted budgets and quotes have no upper bound, but Python cannot turn an
    integer of more than its configured digit limit (4,300 by default) into
    text. Rather than let one card abort the page, any arithmetic or conversion
    failure withholds just this card; the caller shows :data:`OUT_OF_RANGE`.
    """
    try:
        preview = scenario(budget, team, quote)
        return CardText(
            ask=f"{_plain(preview.ask_cents)}¢",
            break_even=format_percent(preview.break_even_percent),
            contracts=str(preview.contracts),
            at_risk=format_money(preview.cost),
            payout_if_win=format_money(preview.payout_if_win),
            profit_if_win=format_money(preview.profit_if_win, signed=True),
            payout_if_lose=format_money(Decimal(0)),
            loss_if_lose=format_money(preview.loss_if_lose),
            unspent=format_money(preview.unspent),
            note=preview.note(),
        )
    except (ValueError, ArithmeticError):
        return None


def format_money(value: Decimal, *, signed: bool = False) -> str:
    """Dollars to the cent with thousands separators; ``signed`` adds +/− for profit and loss."""
    with localcontext() as context:
        context.prec = max(28, value.adjusted() + 5)  # enough digits to round any amount to the cent
        rounded = value.quantize(_CENT, rounding=ROUND_HALF_UP)
    text = f"${rounded.copy_abs():,.2f}"
    if rounded < 0:
        return f"−{text}"
    return f"+{text}" if signed and rounded > 0 else text


def format_percent(value: Decimal) -> str:
    """A percentage as recorded, e.g. 55 → ``55%`` and 54.97 → ``54.97%``."""
    return f"{_plain(value)}%"
