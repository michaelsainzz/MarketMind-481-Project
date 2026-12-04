"""Shared MarketMind records for NBA games, Kalshi quotes and forecasts.

This module is the NBA-002 data contract. Source adapters return these records
and the matcher consumes them; raw API dictionaries should not cross layers.
All timestamps are timezone-aware. Prices are cents-per-contract; model values
are probabilities in [0, 1]. Prices and probabilities are never mixed.

The record set is deliberately small:

* :class:`Source` pins a public URL and the time we observed it.
* :class:`Team`, :class:`Game` describe one NBA game and its schedule context.
* :class:`WinnerRule`, :class:`Quote`, :class:`MarketEvent` describe the Kalshi
  team-winner contracts attached to that game.
* :class:`Forecast` keeps the model estimate and its cutoff separate from the
  market observation.
* :class:`Matchup` is the joined, gated result the dashboard renders.

See ``docs/DATA_SHAPE.md`` for the field table and matching order.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from types import MappingProxyType
from typing import Mapping
from urllib.parse import urlsplit


NBA_SCHEDULED = 1
NBA_IN_PROGRESS = 2
NBA_FINAL = 3
GAME_STATUSES = (NBA_SCHEDULED, NBA_IN_PROGRESS, NBA_FINAL)


class DataError(ValueError):
    """A source payload or shared record breaks the data contract."""


def _text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DataError(f"{field_name} must be nonempty text")
    return value.strip()


def _aware(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise DataError(f"{field_name} needs a timezone")
    return value


def _date(value: date, field_name: str) -> date:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise DataError(f"{field_name} must be a date")
    return value


def _probability(value: object, field_name: str) -> Decimal:
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise DataError(f"{field_name} must be a number") from exc
    if not number.is_finite() or not Decimal(0) <= number <= Decimal(1):
        raise DataError(f"{field_name} must be a finite probability in [0, 1]")
    return number


def _probability_pair(home: object, away: object) -> tuple[Decimal, Decimal]:
    home_probability = _probability(home, "home_win_probability")
    away_probability = _probability(away, "away_win_probability")
    if abs(home_probability + away_probability - Decimal(1)) > Decimal("0.000001"):
        raise DataError("forecast probabilities must sum to one")
    return home_probability, away_probability


def _cents(value: object, field_name: str) -> Decimal | None:
    if value is None:
        return None
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise DataError(f"{field_name} must be a number") from exc
    if not number.is_finite() or not Decimal(0) < number <= Decimal(100):
        raise DataError(f"{field_name} must be a finite price in (0, 100] cents")
    return number


@dataclass(frozen=True)
class Source:
    """A public source URL and the instant we observed it."""

    url: str
    observed_at: datetime

    def __post_init__(self) -> None:
        target = urlsplit(_text(self.url, "source_url"))
        if target.scheme != "https" or not target.hostname:
            raise DataError("source_url must be an HTTPS URL")
        _aware(self.observed_at, "observed_at")


@dataclass(frozen=True)
class Team:
    """Canonical NBA team identity keyed by the three-letter tricode."""

    code: str
    city: str
    name: str
    team_id: int | None = None

    def __post_init__(self) -> None:
        code = _text(self.code, "team code").upper()
        if len(code) != 3 or not code.isalpha():
            raise DataError("team code must be a three-letter NBA tricode")
        object.__setattr__(self, "code", code)
        _text(self.city, "team city")
        _text(self.name, "team name")
        if self.team_id is not None and (
            not isinstance(self.team_id, int) or isinstance(self.team_id, bool) or self.team_id < 0
        ):
            raise DataError("team_id must be a nonnegative integer")

    @property
    def label(self) -> str:
        return f"{self.city} {self.name}"


@dataclass(frozen=True)
class Game:
    """One NBA game with its schedule date, UTC tipoff and canonical teams."""

    game_id: str
    schedule_date: date
    tipoff: datetime
    status: int
    status_text: str
    home: Team
    away: Team
    home_score: int | None = None
    away_score: int | None = None
    source: Source | None = None
    is_neutral: bool | None = None

    def __post_init__(self) -> None:
        _text(self.game_id, "game_id")
        _date(self.schedule_date, "schedule_date")
        _aware(self.tipoff, "tipoff")
        if self.status not in GAME_STATUSES:
            raise DataError("game status must be 1 (scheduled), 2 (in progress) or 3 (final)")
        _text(self.status_text, "status_text")
        if self.home.code == self.away.code:
            raise DataError("home and away teams must differ")
        for score, name in ((self.home_score, "home_score"), (self.away_score, "away_score")):
            if score is not None and (
                not isinstance(score, int) or isinstance(score, bool) or score < 0
            ):
                raise DataError(f"{name} must be a nonnegative integer")

    @property
    def label(self) -> str:
        return f"{self.away.label} at {self.home.label}"

    @property
    def is_scheduled(self) -> bool:
        return self.status == NBA_SCHEDULED

    def is_pregame(self, observed_at: datetime) -> bool:
        """True only for a scheduled game observed before its UTC tipoff."""
        return self.is_scheduled and _aware(observed_at, "observed_at") < self.tipoff


@dataclass(frozen=True)
class WinnerRule:
    """The team and date parsed from a Kalshi team-winner rule.

    The raw sentence is retained so a reviewer can compare the parse with the
    contract text that Kalshi actually published.
    """

    yes_team_name: str
    team_a: str
    team_b: str
    scheduled_date: date
    raw: str

    def __post_init__(self) -> None:
        _text(self.yes_team_name, "rule YES team")
        _text(self.team_a, "rule team A")
        _text(self.team_b, "rule team B")
        _date(self.scheduled_date, "rule scheduled_date")
        _text(self.raw, "rule text")


@dataclass(frozen=True)
class Quote:
    """One Kalshi team-winner contract observed for a game.

    ``team_code`` is the candidate code encoded in the market ticker. The
    matcher must still confirm it against ``yes_team_name`` and ``rule``.
    ``ask_cents`` is ``None`` when no executable YES ask was observed.
    ``ask_size`` is the contracts offered at that ask when the public response
    reported it, else ``None`` (liquidity unverified). Older records omit it.
    """

    ticker: str
    team_code: str
    yes_team_name: str
    ask_cents: Decimal | None
    observed_at: datetime
    status: str = ""
    close_time: datetime | None = None
    rule: WinnerRule | None = None
    ask_size: Decimal | None = None

    def __post_init__(self) -> None:
        _text(self.ticker, "market ticker")
        _text(self.team_code, "market team code")
        _text(self.yes_team_name, "YES team")
        _aware(self.observed_at, "observed_at")
        if self.close_time is not None:
            _aware(self.close_time, "close_time")
        if self.ask_cents is not None:
            object.__setattr__(self, "ask_cents", _cents(self.ask_cents, "ask_cents"))
        if self.ask_size is not None:
            try:
                size = self.ask_size if isinstance(self.ask_size, Decimal) else Decimal(str(self.ask_size))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise DataError("ask_size must be a number") from exc
            if not size.is_finite() or size <= 0:
                raise DataError("ask_size must be a finite positive contract count")
            object.__setattr__(self, "ask_size", size)


@dataclass(frozen=True)
class MarketEvent:
    """A Kalshi event holding the team-winner contracts for one NBA game."""

    event_ticker: str
    series_ticker: str
    title: str
    sub_title: str
    source: Source
    quotes: Mapping[str, Quote] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _text(self.event_ticker, "event_ticker")
        _text(self.series_ticker, "series_ticker")
        _text(self.title, "event title")
        _text(self.sub_title, "event sub_title")
        quotes = dict(self.quotes)
        for key, quote in quotes.items():
            if key != quote.ticker:
                raise DataError("quotes must be keyed by market ticker")
        object.__setattr__(self, "quotes", MappingProxyType(quotes))


@dataclass(frozen=True)
class Forecast:
    """A model estimate with its own cutoff, kept apart from market quotes.

    Probabilities are decimals in [0, 1] and must sum to one (NBA games cannot
    end in a tie). The cutoff is the information boundary; a cutoff at or after
    tipoff is not a valid pregame forecast.
    """

    game_id: str
    cutoff: datetime
    home_win_probability: Decimal
    away_win_probability: Decimal
    model_version: str
    source: Source | None = None

    def __post_init__(self) -> None:
        _text(self.game_id, "forecast game_id")
        _aware(self.cutoff, "forecast cutoff")
        _text(self.model_version, "model_version")
        home, away = _probability_pair(self.home_win_probability, self.away_win_probability)
        object.__setattr__(self, "home_win_probability", home)
        object.__setattr__(self, "away_win_probability", away)

    def is_pregame(self, game: Game) -> bool:
        return self.game_id == game.game_id and self.cutoff < game.tipoff


class MatchState(str, Enum):
    """Why a matchup is or is not available for a pregame comparison."""

    MATCHED = "matched"
    NO_MARKET = "no_market"
    AMBIGUOUS_MARKET = "ambiguous_market"
    DATE_MISMATCH = "date_mismatch"
    TEAM_MISMATCH = "team_mismatch"
    INVALID_TICKER = "invalid_ticker"
    INVALID_CONTRACT = "invalid_contract"
    NOT_PREGAME = "not_pregame"


@dataclass(frozen=True)
class Matchup:
    """The joined result: an NBA game, its matched quotes and forecast.

    Quotes are keyed by canonical team code and contain only contracts that
    passed the YES-team and winner-rule checks. A missing team entry means the
    market price is unavailable for that team, not zero.
    """

    game: Game
    state: MatchState
    detail: str
    event: MarketEvent | None = None
    quotes: Mapping[str, Quote] = field(default_factory=dict)
    forecast: Forecast | None = None
    forecast_issue: str | None = None

    def __post_init__(self) -> None:
        _text(self.detail, "match detail")
        object.__setattr__(self, "quotes", MappingProxyType(dict(self.quotes)))

    @property
    def market_available(self) -> bool:
        return self.state is MatchState.MATCHED and bool(self.quotes)

    @property
    def forecast_available(self) -> bool:
        return self.forecast is not None

    def quote_for(self, team: Team) -> Quote | None:
        return self.quotes.get(team.code)
