"""Kalshi public event reads and payload parsers for NBA team-winner markets.

Reads use the unauthenticated public event endpoint verified in
``docs/tasks/NBA-001.md``. Parsing is separated from fetching so tests and
replays run offline.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Mapping
from urllib.parse import quote

from .fetching import Fetcher, fetch_json
from .models import (
    DataError,
    Game,
    MarketEvent,
    Quote,
    Source,
    WinnerRule,
    _aware,
    _cents,
    _text,
)


MONTH_CODES = (
    "JAN",
    "FEB",
    "MAR",
    "APR",
    "MAY",
    "JUN",
    "JUL",
    "AUG",
    "SEP",
    "OCT",
    "NOV",
    "DEC",
)
EVENT_URL_TEMPLATE = "https://external-api.kalshi.com/trade-api/v2/events/{event_ticker}"
MARKET_URL_TEMPLATE = "https://external-api.kalshi.com/trade-api/v2/markets/{market_ticker}"

_WINNER_RULE_RE = re.compile(
    r"^If\s+(?P<yes>.+?)\s+wins\s+the\s+(?P<team_a>.+?)\s+(?:vs\.?|at)\s+"
    r"(?P<team_b>.+?)\s+Pro Basketball game\s+(?:originally\s+)?scheduled\s+for\s+"
    r"(?P<date>[A-Za-z]+\s+\d{1,2},\s+\d{4}),\s+then\s+the\s+market\s+resolves\s+to\s+Yes\.?$",
    re.IGNORECASE,
)


def event_url(event_ticker: str) -> str:
    """Return the public Kalshi event URL for ``event_ticker``."""
    return EVENT_URL_TEMPLATE.format(event_ticker=_text(event_ticker, "event_ticker"))


def market_url(market_ticker: str) -> str:
    """Return the public Kalshi data URL for one contract."""
    return MARKET_URL_TEMPLATE.format(market_ticker=quote(_text(market_ticker, "market_ticker"), safe=""))


def event_ticker_for_game(game: Game) -> str:
    """Build the expected Kalshi ``KXNBAGAME`` event ticker for an NBA game."""
    month = MONTH_CODES[game.schedule_date.month - 1]
    day_code = f"{game.schedule_date.year % 100:02d}{month}{game.schedule_date.day:02d}"
    return f"KXNBAGAME-{day_code}{game.away.code}{game.home.code}"


def parse_winner_rule(text: object) -> WinnerRule | None:
    """Parse Kalshi's ``rules_primary`` team-winner sentence, or return ``None``."""
    if not isinstance(text, str) or not text.strip():
        return None
    raw = text.strip()
    match = _WINNER_RULE_RE.match(raw)
    if not match:
        return None
    date_text = re.sub(r"\s+", " ", match.group("date").strip())
    scheduled_date: date | None = None
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            scheduled_date = datetime.strptime(date_text, fmt).date()
            break
        except ValueError:
            continue
    if scheduled_date is None:
        return None
    return WinnerRule(
        yes_team_name=match.group("yes").strip(),
        team_a=match.group("team_a").strip(),
        team_b=match.group("team_b").strip(),
        scheduled_date=scheduled_date,
        raw=raw,
    )


def _mapping(value: object, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise DataError(f"{field_name} must be a JSON object")
    return value


def _optional_timestamp(value: object, field_name: str) -> datetime | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    text = _text(value, field_name)
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError as exc:
        raise DataError(f"{field_name} must be an ISO timestamp") from exc
    return _aware(stamp, field_name)


def _ask_cents(market: Mapping[str, Any], status: str) -> Decimal | None:
    """Extract executable YES ask in cents; return ``None`` if absent or non-active."""
    if status.lower() != "active":
        return None

    # Older replay snapshots omit size. When it is supplied, require a positive ask size.
    raw_size = market.get("yes_ask_size_fp")
    if raw_size is not None:
        try:
            size = Decimal(str(raw_size))
        except InvalidOperation:
            return None
        if not size.is_finite() or size <= 0:
            return None

    dollars = market.get("yes_ask_dollars")
    if dollars is not None and not (isinstance(dollars, str) and not dollars.strip()):
        try:
            number = dollars if isinstance(dollars, Decimal) else Decimal(str(dollars).strip())
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise DataError("yes_ask_dollars must be a number") from exc
        if not number.is_finite():
            raise DataError("yes_ask_dollars must be finite")
        return _cents(number * Decimal(100), "yes_ask_dollars")

    cents = market.get("yes_ask")
    if cents is None or (isinstance(cents, str) and not cents.strip()):
        return None
    return _cents(cents, "yes_ask")


def _ask_size(market: Mapping[str, Any]) -> Decimal | None:
    """The reported YES ask size, or ``None`` when absent or unusable (liquidity unverified)."""
    raw_size = market.get("yes_ask_size_fp")
    if raw_size is None or (isinstance(raw_size, str) and not raw_size.strip()):
        return None
    try:
        size = Decimal(str(raw_size).strip())
    except InvalidOperation:
        return None
    return size if size.is_finite() and size > 0 else None


def _team_code_from_ticker(ticker: str) -> str:
    if "-" in ticker:
        suffix = ticker.rsplit("-", 1)[-1].strip()
        if suffix:
            return suffix
    return ticker


def parse_event(
    payload: Mapping[str, Any], *, source_url: str, observed_at: datetime
) -> MarketEvent:
    """Parse a Kalshi public event JSON payload into a :class:`MarketEvent`."""
    document = _mapping(payload, "payload")
    event_data = _mapping(document.get("event"), "event")
    markets_raw = document.get("markets")
    if not isinstance(markets_raw, list):
        raise DataError("markets must be a JSON array")

    source = Source(source_url, observed_at)
    event_ticker = _text(event_data.get("event_ticker"), "event_ticker")
    series_ticker = _text(event_data.get("series_ticker"), "series_ticker")
    title = _text(event_data.get("title"), "event title")
    sub_title = _text(event_data.get("sub_title"), "event sub_title")

    quotes: dict[str, Quote] = {}
    seen_tickers: set[str] = set()
    for item in markets_raw:
        try:
            market = _mapping(item, "kalshi market")
            ticker = _text(market.get("ticker"), "market ticker")
        except DataError:
            continue
        if ticker in seen_tickers:
            raise DataError(f"Duplicate market ticker {ticker!r} in event {event_ticker!r}")
        seen_tickers.add(ticker)
        if market.get("event_ticker", event_ticker) != event_ticker:
            continue
        try:
            yes_team_name = _text(market.get("yes_sub_title"), "yes_sub_title")
            close_time = _optional_timestamp(market.get("close_time"), "close_time")
        except DataError:
            continue
        status = str(market.get("status") or "").strip()
        rule = parse_winner_rule(market.get("rules_primary"))
        try:
            ask_cents = _ask_cents(market, status)
        except DataError:
            # A malformed price makes this side unavailable; other prices can still be used.
            ask_cents = None
        quotes[ticker] = Quote(
            ticker=ticker,
            team_code=_team_code_from_ticker(ticker),
            yes_team_name=yes_team_name,
            ask_cents=ask_cents,
            observed_at=source.observed_at,
            status=status,
            close_time=close_time,
            rule=rule,
            ask_size=_ask_size(market) if ask_cents is not None else None,
        )

    return MarketEvent(
        event_ticker=event_ticker,
        series_ticker=series_ticker,
        title=title,
        sub_title=sub_title,
        source=source,
        quotes=quotes,
    )


def fetch_event(
    event_ticker: str, *, timeout: float = 20.0, fetch: Fetcher = fetch_json
) -> MarketEvent:
    """Fetch and parse one Kalshi event by ticker."""
    url = event_url(event_ticker)
    payload, observed_at = fetch(url, timeout=timeout)
    return parse_event(payload, source_url=url, observed_at=observed_at)


def fetch_event_for_game(
    game: Game, *, timeout: float = 20.0, fetch: Fetcher = fetch_json
) -> MarketEvent:
    """Fetch and parse the Kalshi ``KXNBAGAME`` event expected for ``game``."""
    return fetch_event(event_ticker_for_game(game), timeout=timeout, fetch=fetch)
